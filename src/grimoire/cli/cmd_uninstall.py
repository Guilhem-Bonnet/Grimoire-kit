"""``grimoire uninstall`` — retirer Grimoire d'un projet, après un aperçu et une archive."""

from __future__ import annotations

import sys
from collections import Counter
from collections.abc import Iterable, Iterator
from pathlib import Path

import typer
from rich.console import Console
from rich.markup import escape

from grimoire.cli import cmd_task
from grimoire.cli.cmd_migrate import _prune_empty
from grimoire.cli.install_report import counted
from grimoire.cli.uninstall_plan import UninstallPlan, plan_uninstall
from grimoire.cli.updater import uninstall_hint
from grimoire.core.fsio import atomic_write
from grimoire.core.layout import holds_every_project
from grimoire.missions.schemas import ORIGIN_AGENT, ORIGIN_HUMAN
from grimoire.tools.project_registry import forget_selection_if_gone, load_registry, save_registry, slug_for_path
from grimoire.tools.project_upgrade import archive_root, backup_project

__all__ = ["uninstall_command"]

console = Console(highlight=False, soft_wrap=True)

#: Les données de la personne, dans ses mots. Le premier début de chemin qui convient nomme le fichier.
_FAMILIES = (
    ("project-context.yaml", "les réglages du projet"),
    ("_grimoire/cadrage/", "le brief et le cahier des charges"),
    ("_grimoire/_config/custom/", "tes agents maison"),
    ("_grimoire/_memory/", "la mémoire"),
    ("_grimoire/standard/", "les tâches et leurs règles"),
    ("_grimoire-runtime-output/ledger/", "le journal des tâches"),
    ("_grimoire-output/evidence/", "les preuves"),
    ("_grimoire-output/.runs/evidence/", "les preuves"),
    ("_grimoire-output/.runs/", "l'historique des sessions"),
    ("_grimoire-output/planning-artifacts/", "tes plans"),
    ("_grimoire-runtime-output/planning-artifacts/", "tes plans"),
    ("", "d'autres fichiers de travail"),
)


def _top(rel: str) -> str:
    """Le premier dossier de *rel* (« .claude/ »), ou le fichier lui-même à la racine du projet."""
    return rel.split("/")[0] + ("/" if "/" in rel else "")


def _by_folder(leaving: Iterable[str], staying: Iterable[str]) -> Iterator[str]:
    """« .claude/ (20 fichiers) », et « (50 fichiers sur 52) » là où il en reste."""
    left = Counter(map(_top, staying))
    for name, count in sorted(Counter(map(_top, leaving)).items()):
        among = f" sur {count + left[name]}" if left[name] else ""
        yield f"{name} ({counted(count, 'fichier', 'fichiers')}{among})" if name.endswith("/") else name


def _by_family(rels: Iterable[str]) -> Iterator[str]:
    """« la mémoire : _grimoire/_memory/ (3 fichiers) »."""
    places: dict[str, Counter[str]] = {label: Counter() for _, label in _FAMILIES}
    for rel in rels:
        start, label = next(family for family in _FAMILIES if rel.startswith(family[0]))
        places[label][start or _top(rel)] += 1
    for label, found in places.items():
        where = (f"{p} ({counted(n, 'fichier', 'fichiers')})" if p.endswith("/") else p for p, n in found.items())
        if found:
            yield f"{label} : {', '.join(where)}"


def _linked_warning(plan: UninstallPlan) -> None:
    for rel, target in plan.linked.items():
        console.print(f"  [yellow]{escape(rel)} passe par un lien vers {escape(target)} : je n'y touche pas.[/yellow]")
    if plan.linked:
        console.print(
            "  Retire à la main ce qui cite grimoire dans ces fichiers avant d'enlever l'outil, "
            "sinon les hooks qui restent peuvent bloquer ton assistant."
        )


def _preview(plan: UninstallPlan, *, registered: bool) -> None:
    kept = [] if plan.with_data else plan.data
    console.print(f"[bold]Retirer Grimoire de {escape(plan.root.name)}[/bold]")
    console.print("\n[bold]Ce qui part[/bold], après une copie dans _archive/")
    for line in _by_folder(set(plan.remove) - set(plan.data), plan.staying):
        console.print(f"  {escape(line)}")
    for rel in sorted(plan.edit):
        console.print(f"  {escape(rel)} : seulement la part de Grimoire")
    if registered:
        console.print("  ce projet sort de la liste du cockpit")
    if plan.with_data and plan.data:
        console.print("  [yellow]et tes données (--with-data) :[/yellow]")
        for line in _by_family(plan.data):
            console.print(f"    {escape(line)}")
    if kept or plan.keep or plan.linked:
        console.print("\n[bold]Ce qui reste[/bold]")
    for line in _by_family(kept):
        console.print(f"  {escape(line)}")
    if kept:
        console.print("  Pour retirer aussi tes données : grimoire uninstall --with-data")
    for rel, why in sorted(plan.keep.items()):
        console.print(f"  {escape(rel)} : {escape(why)}")
    _linked_warning(plan)


def _apply(plan: UninstallPlan, *, with_data: bool) -> Path | None:
    """Archiver, puis réécrire et supprimer. Rend l'archive, ``None`` s'il n'y avait aucun fichier."""
    root = plan.root
    touched = sorted([*plan.remove, *plan.edit])
    if not touched:
        return None
    if archive_root(root).resolve() != archive_root(root):
        console.print("[red]_archive/ est un lien : je ne copie rien hors du projet, donc je ne retire rien.[/red]")
        raise typer.Exit(1)
    try:
        archive = backup_project(root, tuple(touched)).tarball
    except OSError as exc:
        console.print(f"[red]Copie de sauvegarde impossible : {escape(str(exc))}. Rien n'a été touché.[/red]")
        raise typer.Exit(1) from exc
    try:
        for rel, text in plan.edit.items():
            atomic_write(root / rel, text.encode("utf-8"))
        for rel in plan.remove:
            (root / rel).unlink(missing_ok=True)
    except OSError as exc:
        console.print(f"[red]Retrait interrompu : {escape(str(exc))}. Corrige, puis relance la commande.[/red]")
        console.print(f"Copie de tout ce qui devait partir : {escape(str(archive))}")
        raise typer.Exit(1) from exc
    # Les dossiers que le retrait laisse vides, et ceux que le kit avait créés sans rien y mettre.
    emptied = {(root / rel).parent for rel in plan.remove} | set(plan.directories)
    if with_data:
        for top in ("_grimoire", "_grimoire-output", "_grimoire-runtime-output"):
            emptied.update(d for d in (root / top, *(root / top).rglob("*")) if d.is_dir())
    for directory in sorted(emptied, key=lambda d: len(d.parts), reverse=True):
        # Jamais à travers un lien : un dossier qui ne se résout pas sur lui-même est laissé.
        if directory.is_dir() and directory.resolve() == directory:
            _prune_empty(directory, root)
    return archive


def _agreed(
    root: Path,
    *,
    yes: bool,
    question: str = "\nRetirer Grimoire de ce projet ?",
    gesture: str = "en retirer Grimoire",
    relaunch: str = "retirer",
) -> bool:
    """Le oui de la personne, demandé une seule fois."""
    if (root / "_grimoire" / "standard").is_dir():
        # Projet gouverné : un agent ne retire pas lui-même ses garde-fous, même avec ``--yes``.
        origin = cmd_task._comment_origin(question)
        if origin == ORIGIN_AGENT:
            console.print(
                f"\nRien n'a été touché. Ce projet est sous contrôle : seule une personne peut {gesture}. "
                "Lance cette commande toi-même, dans un terminal."
            )
            raise typer.Exit(1 if yes else 0)
        return origin == ORIGIN_HUMAN
    if yes:
        return True
    if not sys.stdin.isatty():
        console.print(f"\nRien n'a été touché. Relance avec --yes pour {relaunch}.")
        raise typer.Exit
    answer: str = typer.prompt(f"{question} [o/N]", default="n", show_default=False)
    return answer.strip().lower() in ("o", "oui", "y", "yes")


_path_arg = typer.Argument(Path(), help="Dossier du projet.")
_yes_opt = typer.Option(False, "--yes", "-y", help="Répondre oui sans demander.")
_data_opt = typer.Option(
    False, "--with-data", help="Retirer aussi mémoire, preuves, tâches, contexte, cahier des charges, agents et plans."
)


def uninstall_command(
    path: Path = _path_arg,
    yes: bool = _yes_opt,
    with_data: bool = _data_opt,
) -> None:
    """Retirer Grimoire d'un projet : aperçu d'abord, puis oui ou non.

    [cyan]grimoire uninstall[/cyan]              Voir ce qui partirait, puis répondre
    [cyan]grimoire uninstall --yes[/cyan]        Retirer sans demander
    """
    root = path.expanduser().resolve()
    if not root.is_dir() or (holds_every_project(root) and not (root / "project-context.yaml").is_file()):
        console.print("[red]Donne le dossier d'un projet (ni ton dossier personnel, ni la racine du disque).[/red]")
        raise typer.Exit(1)
    plan = plan_uninstall(root, with_data=with_data)
    parent = next((p for p in root.parents if (p / "project-context.yaml").is_file()), None)
    if plan.empty and parent and not (root / "project-context.yaml").is_file():
        console.print(f"Le projet Grimoire est plus haut : grimoire uninstall {escape(str(parent))}")
        return
    registered = slug_for_path(root) is not None
    if plan.empty and not registered:
        console.print("Rien à retirer : je ne trouve rien que le kit ait posé ici.")
        for line in _by_family(plan.data):
            console.print(f"  {escape(line)}")
        if plan.data:
            console.print("Ce sont tes données. Pour les retirer aussi : grimoire uninstall --with-data")
        for rel, why in sorted(plan.keep.items()):
            console.print(f"  {escape(rel)} : {escape(why)}")
        _linked_warning(plan)
        return
    _preview(plan, registered=registered)
    if not _agreed(root, yes=yes):
        console.print("Rien n'a été touché.")
        return
    if plan_uninstall(root, with_data=with_data) != plan:
        console.print("Des fichiers ont changé entre-temps : rien n'a été touché. Relance la commande.")
        raise typer.Exit(1)
    archive = _apply(plan, with_data=with_data)
    plan.linked = plan_uninstall(root).linked  # un lien vers un fichier du projet vient d'être nettoyé
    if registered:
        kept = [p for p in load_registry() if p.get("path") != str(root)]
        save_registry(kept)
        forget_selection_if_gone(kept)
    if plan.linked:
        console.print("\n[yellow]Grimoire n'est pas entièrement retiré de ce projet.[/yellow]")
        _linked_warning(plan)
    else:
        console.print("\n[green]Grimoire est retiré de ce projet.[/green]")
    if archive is not None:
        console.print(f"Copie de ce qui est parti : {escape(str(archive))}")
    if plan.data and not with_data and ".gitignore" in (*plan.edit, *plan.remove):
        console.print("Ton .gitignore n'écarte plus rien de Grimoire : regarde ce qui reste avant ton prochain commit.")
    if plan.linked:
        return
    if others := len(load_registry()):
        console.print(f"Attention : {others} autre(s) projet(s) de la liste du cockpit utilisent encore l'outil.")
    console.print(f"Pour retirer l'outil lui-même : {escape(uninstall_hint())}")
