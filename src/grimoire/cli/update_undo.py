"""``grimoire update --undo`` : remettre un projet dans l'état d'avant sa dernière mise à jour.

La sauvegarde de ``backup_project`` dit ce qu'il y avait avant. Une marque posée à côté d'elle dit qu'elle
vient d'une mise à jour, et ce que celle-ci a laissé derrière elle : un fichier encore identique à cela n'a
pas été touché depuis. Dans le doute, il reste et il est nommé.
"""

from __future__ import annotations

import hashlib
import json
import os
import tarfile
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

import typer
from rich.console import Console
from rich.markup import escape

from grimoire.__version__ import __version__
from grimoire.cli.cmd_migrate import _prune_empty
from grimoire.cli.cmd_uninstall import _agreed
from grimoire.cli.uninstall_plan import plan_uninstall
from grimoire.core.fsio import locked
from grimoire.core.layout import KIT_UP_VERSION_MARKER
from grimoire.tools.project_upgrade import BACKUP_PATHS, archive_root, backup_project

__all__ = ["mark_update", "seal_update", "undo_update", "up_version"]

console = Console(highlight=False, soft_wrap=True)

_MARK = ".update.json"
#: Ce que la personne a écrit ou accumulé : une annulation n'y touche jamais.
_DATA = (
    "_grimoire/_memory/", "_grimoire/cadrage/", "_grimoire-output/", "_grimoire-runtime-output/",
    "_grimoire/overrides/", "_grimoire/standard/",
)
#: D'autres copies de travail et des paquets : pas ce projet, jamais relevés ni remis.
_NOT_OURS = frozenset({"worktrees", "node_modules"})
_NOTHING = "Rien à annuler : aucune mise à jour n'a été sauvegardée ici."


def up_version(root: Path) -> str | None:
    """La version de l'outil qui a mis *root* à jour en dernier, ``None`` si rien ne le dit."""
    try:
        return (root / KIT_UP_VERSION_MARKER).read_text(encoding="utf-8").strip() or None
    except (OSError, ValueError):
        return None


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _files(root: Path) -> Iterator[str]:
    """Les fichiers que la sauvegarde couvre et que l'annulation peut toucher ; aucun lien suivi."""
    for top in BACKUP_PATHS:
        start = root / top
        if start.is_file() and not start.is_symlink():
            yield top
        if start.is_symlink():
            continue
        for current, dirs, names in os.walk(start):
            here = Path(current)
            dirs[:] = [d for d in dirs if d not in _NOT_OURS and not (here / d).is_symlink()]
            for name in names:
                path = here / name
                rel = path.relative_to(root).as_posix()
                if not path.is_symlink() and not rel.startswith(_DATA):
                    yield rel


def mark_update(root: Path, tarball: Path) -> Path | None:
    """Noter que *tarball* précède une mise à jour. ``None`` s'il n'y a pas de changement de version."""
    before = up_version(root)
    if before == __version__:  # reprise ou relance : cette sauvegarde n'est pas un « avant »
        return None
    mark = Path(f"{tarball}{_MARK}")
    record = {"at": datetime.now(UTC).isoformat(), "from": before, "to": __version__}
    mark.write_text(json.dumps(record) + "\n", encoding="utf-8")
    return mark


def seal_update(root: Path, mark: Path) -> None:
    """Ajouter à la marque ce que la mise à jour a laissé sur le disque."""
    with suppress(OSError, ValueError):  # sans ce relevé, l'annulation ne croit que les preuves du kit
        record = json.loads(mark.read_text(encoding="utf-8"))
        record["files"] = {rel: _digest(root / rel) for rel in _files(root)}
        mark.write_text(json.dumps(record) + "\n", encoding="utf-8")


def _latest(root: Path) -> tuple[Path, dict[str, Any]] | None:
    """La sauvegarde de la dernière mise à jour : ``(archive, marque)``."""
    base = root / "_archive"
    if base.resolve() != base:
        return None
    found: list[tuple[str, Path, dict[str, Any]]] = []
    for mark in base.glob(f"*/*{_MARK}"):
        tarball = mark.with_name(mark.name.removesuffix(_MARK))
        if tarball.resolve() != tarball or not tarball.is_file():
            continue
        try:
            record = json.loads(mark.read_text(encoding="utf-8"))
            found.append((str(record["at"]), tarball, record))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    if not found:
        return None
    _, tarball, record = max(found, key=lambda item: item[0])
    return tarball, record


def _safe(root: Path, rel: str) -> bool:
    """*rel* reste dans le projet, dans ce que la sauvegarde couvre, sans traverser de lien."""
    pure = PurePosixPath(rel)
    if pure.is_absolute() or ".." in pure.parts or pure.as_posix() != rel or "\\" in rel:
        return False
    if not any(rel == top or rel.startswith(f"{top}/") for top in BACKUP_PATHS):
        return False
    return (root / rel).resolve() == root / rel and not (root / rel).is_dir()


@dataclass
class _Plan:
    restore: list[str] = field(default_factory=list)
    remove: list[str] = field(default_factory=list)
    keep: dict[str, str] = field(default_factory=dict)


def _plan(root: Path, tarball: Path, record: dict[str, Any]) -> _Plan:
    """Lire et décider, fichier par fichier ; n'écrit rien."""
    plan = _Plan()
    after: dict[str, str] | None = record.get("files")
    intact = set(plan_uninstall(root).remove)  # « vient du kit et personne n'y a touché »
    archived: set[str] = set()
    with tarfile.open(tarball, "r:gz") as tar:
        for member in tar:
            rel = member.name
            if member.isdir() or rel.startswith(_DATA) or _NOT_OURS.intersection(rel.split("/")):
                continue
            archived.add(rel)
            path = root / rel
            if member.issym() and path.is_symlink() and str(path.readlink()) == member.linkname:
                continue
            if not member.isfile() or not _safe(root, rel):
                plan.keep[rel] = "lien ou chemin refusé, je n'y touche pas"
                continue
            source = tar.extractfile(member)
            assert source is not None  # un membre régulier a toujours un contenu
            old = source.read()
            if not path.is_file():
                if after is not None and rel in after:
                    plan.keep[rel] = "tu l'as supprimé depuis la mise à jour"
                else:
                    plan.restore.append(rel)
            elif path.read_bytes() != old:
                if (rel in intact) if after is None else after.get(rel) == _digest(path):
                    plan.restore.append(rel)
                else:
                    plan.keep[rel] = "modifié depuis la mise à jour"
    for rel, digest in sorted((after or {}).items()):
        path = root / rel
        if rel in archived or rel.startswith(_DATA) or not os.path.lexists(path):
            continue
        if not (_safe(root, rel) and path.is_file() and _digest(path) == digest):
            plan.keep[rel] = "créé par la mise à jour puis modifié"
        elif rel in intact:
            plan.remove.append(rel)
        else:  # apparu pendant la mise à jour, mais rien ne dit que c'est le kit qui l'a écrit
            plan.keep[rel] = "apparu pendant la mise à jour, je ne sais pas si c'est le kit"
    return plan


def _apply(root: Path, tarball: Path, plan: _Plan) -> None:
    wanted = set(plan.restore)
    with tarfile.open(tarball, "r:gz") as tar:
        for member in tar:
            # Revérifié au moment d'écrire : un dossier a pu devenir un lien depuis l'aperçu.
            if member.name in wanted and member.isfile() and _safe(root, member.name):
                (root / member.name).parent.mkdir(parents=True, exist_ok=True)
                (root / member.name).unlink(missing_ok=True)  # jamais à travers un lien physique
                tar.extract(member, root, filter="data")
    for rel in plan.remove:
        if _safe(root, rel):
            (root / rel).unlink(missing_ok=True)
            _prune_empty((root / rel).parent, root)


def undo_update(root: Path | None, *, yes: bool) -> None:
    """Aperçu, puis oui ou non, puis retour à l'état d'avant la dernière mise à jour."""
    found = _latest(root) if root is not None else None
    if root is None or found is None:
        console.print(_NOTHING)
        return
    tarball, record = found
    try:
        plan = _plan(root, tarball, record)
    except (OSError, tarfile.TarError) as exc:
        console.print(f"[red]Sauvegarde illisible : {escape(str(exc))}. Rien n'a été touché.[/red]")
        raise typer.Exit(1) from exc
    before = record.get("from") or "une version ancienne"
    console.print(f"[bold]Annuler la mise à jour de {escape(root.name)}[/bold] (revenir à {escape(str(before))})")
    console.print(f"  {len(plan.restore)} fichier(s) reviennent, {len(plan.remove)} partent.")
    if plan.keep:
        console.print("  Restent tels quels :")
        for rel, why in sorted(plan.keep.items()):
            console.print(f"    {escape(rel)} : {why}")
    console.print("  Ta mémoire, tes preuves, tes personnalisations et ton cahier des charges ne bougent pas.")
    if not plan.restore and not plan.remove:
        console.print("Rien à annuler : il n'y a plus de fichier à remettre.")
        return
    agreed = _agreed(
        root, yes=yes, question="\nAnnuler cette mise à jour ?", gesture="revenir à une version plus ancienne",
        relaunch="annuler",
    )
    if not agreed:
        console.print("Rien n'a été touché.")
        return
    saved: Path | None = None
    try:
        with locked(root / "_grimoire-runtime-output" / "flows" / "upgrade-flow", timeout=0, keepalive=True):
            if _plan(root, tarball, record) != plan:
                console.print("Des fichiers ont changé entre-temps : rien n'a été touché. Relance la commande.")
                raise typer.Exit(1)
            if archive_root(root).resolve() != archive_root(root):
                raise OSError("_archive/ passe par un lien")
            saved = backup_project(root).tarball
            _apply(root, tarball, plan)
    except TimeoutError as exc:
        console.print("Une mise à jour est en cours sur ce projet : attends qu'elle finisse. Rien n'a été touché.")
        raise typer.Exit(1) from exc
    except (OSError, tarfile.TarError) as exc:
        hint = f" Copie de l'état d'avant : {saved}" if saved else " Rien n'a été touché."
        console.print(f"[red]Annulation impossible : {escape(str(exc))}.{escape(hint)}[/red]")
        raise typer.Exit(1) from exc
    console.print(f"\n[green]Fait : le projet est revenu à {escape(str(before))}.[/green]")
    console.print(f"Copie de l'état d'avant l'annulation : {escape(saved.relative_to(root).as_posix())}")
    console.print("Le prochain grimoire update le remettra à jour.")
