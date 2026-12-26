"""``grimoire agent`` — inspect and manage a project's own agent overrides.

Two commands: ``agent override convert`` (issue #427), the migration path
``grimoire up`` names but never applies on its own (see
``_step_override_review`` in :mod:`grimoire.cli.cmd_up`), and ``agent override
keep``, for a version the person has read again and wants as it is. Named as its own
top-level group rather than folded into an existing one — ``registry`` reads
the kit's own catalog, ``standard`` is the governed profile — because a
project's agent overrides are neither.
"""

from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console

console = Console(stderr=True)

agent_app = typer.Typer(help="Tes versions personnalisées des agents de Grimoire.")
override_app = typer.Typer(help="Garder ou alléger une version personnalisée quand Grimoire a changé la sienne.")
agent_app.add_typer(override_app, name="override")

_convert_name_arg = typer.Argument(..., help="Agent name (the override file's stem).")
_convert_path_opt = typer.Option(Path(), "--path", help="Project root.")
_convert_dry_run_opt = typer.Option(
    False, "--dry-run", help="Show the resulting partial override without writing it."
)


@override_app.command("convert")
def convert(
    name: str = _convert_name_arg,
    path: Path = _convert_path_opt,
    dry_run: bool = _convert_dry_run_opt,
) -> None:
    """Convert a full-copy override into the equivalent partial one.

    A partial override (``extends: kit``) only redefines the frontmatter
    fields that differ from the kit's own file — the body and every other
    field stay live against future ``grimoire up`` runs. Refuses, naming the
    lines that differ, when the override's body itself diverges from the
    kit's: converting would otherwise silently drop a real customisation, and
    this command never merges text.

    [dim]Examples:[/dim]
      [cyan]grimoire agent override convert ops-engineer --dry-run[/cyan]
      [cyan]grimoire agent override convert ops-engineer[/cyan]
    """
    from grimoire.core.override_drift import OverrideConversionRefusedError, convert_override

    target = path.resolve()
    try:
        result = convert_override(target, name, dry_run=dry_run)
    except FileNotFoundError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc
    except OverrideConversionRefusedError as exc:
        console.print(f"[red]Refus :[/red] {exc}")
        raise typer.Exit(1) from exc

    fields_label = "aucun champ propre — juste `extends: kit`" if not result.fields else ", ".join(result.fields)

    if dry_run:
        console.print(f"[dim]dry-run — rien n'est écrit. Résultat pour « {name} » :[/dim]\n")
        console.print(result.rendered)
        console.print(f"\n[dim]Champs figés :[/dim] {fields_label}")
    else:
        console.print(f"[green]Converti :[/green] {result.override_ref}")
        console.print(f"[dim]Champs figés :[/dim] {fields_label}")
    if result.restored:
        console.print(f"[dim]Repris de Grimoire, absents de ta copie :[/dim] {', '.join(result.restored)}")


@override_app.command("keep")
def keep(name: str = _convert_name_arg, path: Path = _convert_path_opt) -> None:
    """Garder ta version d'un agent, après l'avoir relue.

    [cyan]grimoire doctor[/cyan] n'en parle plus, jusqu'au prochain changement de cet agent dans Grimoire.
    """
    from grimoire.core.override_drift import OverrideConversionRefusedError, keep_override

    try:
        kept = keep_override(path.resolve(), name)
    except (FileNotFoundError, OverrideConversionRefusedError) as exc:
        console.print(str(exc), markup=False)
        raise typer.Exit(1) from exc
    console.print(f"Ta version de « {name} » est gardée : {kept}", markup=False)
