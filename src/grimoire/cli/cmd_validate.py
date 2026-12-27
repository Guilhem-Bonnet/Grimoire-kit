"""``grimoire validate`` : vérifier ``project-context.yaml``.

``grimoire lint`` et ``grimoire config validate`` en sont les anciens noms : la même commande, sans être affichée.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.markup import escape

__all__ = ["old_name", "validate"]

console = Console(highlight=False, soft_wrap=True)

_NAME = "project-context.yaml"
_Where = Annotated[Path, typer.Argument(metavar="[DOSSIER]", help="Le dossier du projet, ou le fichier de réglages.")]


def validate(ctx: typer.Context, path: _Where = Path()) -> None:
    """Vérifier les réglages du projet, dans project-context.yaml.

    [cyan]grimoire validate[/cyan]            Le projet du dossier courant
    [cyan]grimoire validate -o json .[/cyan]  Pour un programme
    """
    _validate(path, as_json=(ctx.obj or {}).get("output") == "json")


def old_name(
    ctx: typer.Context,
    path: _Where = Path(),
    format_: Annotated[str, typer.Option("--format", "-f", help="« json », pour un programme.")] = "",
) -> None:
    """Ancien nom de grimoire validate."""
    _validate(path, as_json="json" in (format_, (ctx.obj or {}).get("output")))


def _validate(path: Path, *, as_json: bool) -> None:
    from grimoire.cli.install_report import counted
    from grimoire.core.validator import validate_file

    file = _settings_file(path)
    errors = validate_file(file)
    warnings = [] if errors else _warnings(file)
    if as_json:
        said = {
            "file": str(file), "valid": not errors, "count": len(errors), "warnings": warnings,
            "errors": [{"path": e.path, "message": e.message, "suggestion": e.suggestion} for e in errors],
        }
        typer.echo(json.dumps(said, indent=2, ensure_ascii=False))
        raise typer.Exit(1 if errors else 0)

    if not errors:
        console.print(f"[green]{escape(file.name)} est bien écrit.[/green]")
    elif errors[0].path:
        console.print(f"[red]{counted(len(errors), 'chose', 'choses')} à corriger dans {escape(file.name)} :[/red]")
    for error in errors:
        where = f"\n  [bold]{escape(error.path)}[/bold] : " if error.path else "[red]À corriger :[/red] "
        console.print(f"{where}{escape(error.message)}")
        if error.suggestion:
            console.print(f"    {escape(error.suggestion)}")
    for warning in warnings:
        console.print(f"  [yellow]À savoir :[/yellow] {escape(warning)}")
    raise typer.Exit(1 if errors else 0)


def _settings_file(path: Path) -> Path:
    if path.suffix in {".yaml", ".yml"}:
        return path.resolve()
    target = path.resolve()
    # Sans dossier donné, on peut être dans un sous-dossier du projet.
    places = (target, *target.parents) if path == Path() else (target,)
    return next((place / _NAME for place in places if (place / _NAME).is_file()), target / _NAME)


def _warnings(file: Path) -> list[str]:
    """Des réglages bien écrits, mais qui ne vont pas ensemble, ou que Grimoire ne lit pas."""
    from grimoire.cli.install_report import counted
    from grimoire.core.config import GrimoireConfig
    from grimoire.core.validator import own_fields
    from grimoire.tools._common import load_yaml

    warnings = GrimoireConfig.from_yaml(file).validate()
    if own := own_fields(load_yaml(file)):
        fields = counted(len(own), "champ", "champs")
        warnings.append(f"{fields} à toi ({', '.join(own)}). Grimoire ne s'en sert pas, mais tes agents y ont accès.")
    return warnings
