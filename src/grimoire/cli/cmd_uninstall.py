"""``grimoire uninstall`` — retirer Grimoire d'un projet, après un aperçu et une archive."""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

import typer
from rich.console import Console
from rich.markup import escape

from grimoire.cli.cmd_migrate import _prune_empty
from grimoire.cli.uninstall_plan import UninstallPlan, plan_uninstall
from grimoire.cli.updater import uninstall_hint
from grimoire.core.fsio import atomic_write
from grimoire.tools.project_registry import forget_selection_if_gone, load_registry, save_registry, slug_for_path
from grimoire.tools.project_upgrade import archive_root, backup_project

__all__ = ["uninstall_command"]

console = Console(highlight=False, soft_wrap=True)


def _preview(plan: UninstallPlan, *, with_data: bool, registered: bool) -> None:
    console.print(f"[bold]Retirer Grimoire de {escape(plan.root.name)}[/bold]")
    console.print("\n[bold]Ce qui part[/bold]")
    groups = Counter(rel.split("/")[0] + ("/" if "/" in rel else "") for rel in plan.remove)
    for name, count in sorted(groups.items()):
        console.print(f"  {escape(name)}" + (f" ({count} fichiers)" if name.endswith("/") else ""))
    for rel in sorted(plan.edit):
        console.print(f"  {escape(rel)} : seule la part de Grimoire, le reste ne bouge pas")
    if registered:
        console.print("  ce projet sort de la liste du cockpit")
    if with_data:
        console.print("  [yellow]tes données aussi (--with-data) : mémoire, preuves, tâches, project-context.yaml[/yellow]")
    console.print("  Tout est d'abord copié dans _archive/.")
    if plan.data or plan.keep:
        console.print("\n[bold]Ce qui reste[/bold]")
    if plan.data:
        tops = sorted({rel.split("/")[0] + ("/" if "/" in rel else "") for rel in plan.data})
        console.print(f"  {escape(', '.join(tops))} : tes données (--with-data pour les retirer aussi)")
    for rel, why in sorted(plan.keep.items()):
        console.print(f"  {escape(rel)} : {why}")


def _apply(plan: UninstallPlan, *, with_data: bool) -> Path | None:
    """Archiver, puis réécrire et supprimer. Rend l'archive, ``None`` s'il n'y avait aucun fichier."""
    root = plan.root
    touched = sorted([*plan.remove, *plan.edit])
    if not touched:
        return None
    if archive_root(root).resolve() != archive_root(root):
        console.print("[red]_archive/ est un lien : je ne copie rien hors du projet, donc je ne retire rien.[/red]")
        raise typer.Exit(1)
    archive = backup_project(root, tuple(touched)).tarball
    for rel, text in plan.edit.items():
        atomic_write(root / rel, text.encode("utf-8"))
    for rel in plan.remove:
        (root / rel).unlink(missing_ok=True)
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


_path_arg = typer.Argument(Path(), help="Dossier du projet.")
_yes_opt = typer.Option(False, "--yes", "-y", help="Répondre oui sans demander.")
_data_opt = typer.Option(False, "--with-data", help="Retirer aussi mémoire, preuves, tâches et contexte.")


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
    if not root.is_dir() or root in (Path.home().resolve(), Path(root.anchor)):
        console.print("[red]Donne le dossier d'un projet (ni ton dossier personnel, ni la racine du disque).[/red]")
        raise typer.Exit(1)
    plan = plan_uninstall(root, with_data=with_data)
    registered = slug_for_path(root) is not None
    if plan.empty and not registered:
        console.print("Rien à retirer : je ne trouve rien que le kit ait posé ici.")
        if plan.data:
            console.print("Il reste tes données : --with-data pour les retirer aussi.")
        for rel, why in sorted(plan.keep.items()):
            console.print(f"  {escape(rel)} : {why}")
        return
    _preview(plan, with_data=with_data, registered=registered)
    if not yes:
        if not sys.stdin.isatty():
            console.print("\nRien n'a été touché. Relance avec --yes pour retirer.")
            return
        if not typer.confirm("\nRetirer ?", default=False):
            console.print("Rien n'a été touché.")
            return
    archive = _apply(plan, with_data=with_data)
    if registered:
        kept = [p for p in load_registry() if p.get("path") != str(root)]
        save_registry(kept)
        forget_selection_if_gone(kept)
    console.print("\n[green]Grimoire est retiré de ce projet.[/green]")
    if archive is not None:
        console.print(f"Copie de ce qui est parti : {escape(str(archive))}")
    console.print(f"Pour retirer l'outil lui-même : {escape(uninstall_hint())}")
