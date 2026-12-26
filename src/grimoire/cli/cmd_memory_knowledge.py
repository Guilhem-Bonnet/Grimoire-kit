"""``grimoire memory supersede`` et rendu des résultats sourcés (portail E1).

Module voisin de :mod:`grimoire.cli.cmd_memory`, qui est au plafond du cliquet
de lignes. Importer ce module câble ``memory supersede`` sur ``memory_app`` ;
:func:`print_memories` est le rendu texte de ``memory search``, ``list`` et ``recall``.
"""

from __future__ import annotations

import json
from typing import Any

import typer
from rich.markup import escape

from grimoire.cli import cmd_memory
from grimoire.cli.cmd_memory import _get_fmt, console, memory_app
from grimoire.core.exceptions import GrimoireMemoryError
from grimoire.memory.knowledge import label_of

__all__ = ["print_memories"]

_STATE_STYLE = {
    "a_jour": "green",
    "perime": "red",
    "source_disparue": "red",
    "non_verifie": "yellow",
    "hypothese": "dim",
}


def _short_date(fact: dict[str, Any]) -> str:
    when = fact.get("date_source") or fact.get("date_confirmation") or fact.get("date_indexation") or ""
    return str(when)[:10]


def print_memories(entries: list[Any]) -> None:
    """Un souvenir par paragraphe : son texte, puis d'où il vient, sa date, s'il est encore vrai, et son numéro."""
    for entry in entries:
        fact = entry.provenance or {}
        style = _STATE_STYLE.get(entry.freshness, "")  # vide : une simple liste ne vérifie pas la fraîcheur
        cycle = {"remplacé": " (remplacé)", "retiré": " (retiré)"}.get(str(fact.get("cycle")), "")
        text = " ".join(entry.text.split())
        about = [
            escape(entry.source or ""),
            _short_date(fact) or (entry.created_at or "")[:10],
            f"[{style}]{label_of(entry.freshness)}[/{style}]{cycle}" if style else "",
            escape(", ".join(entry.tags)),
            entry.id[:12],
        ]
        console.print(escape(text if len(text) <= 300 else text[:299] + "…"), highlight=False)
        console.print(f"  [dim]{' · '.join(fact for fact in about if fact)}[/dim]", highlight=False)


@memory_app.command("supersede")
def memory_supersede(
    ctx: typer.Context,
    old_id: str = typer.Argument(..., help="ID of the memory being replaced."),
    new_id: str = typer.Argument(..., help="ID of the memory that replaces it (the latest link)."),
    reason: str = typer.Option("", "--reason", "-r", help="Why (traced in the write journal)."),
) -> None:
    """Replace a decision: OLD is no longer served, but stays readable.

    The replaced memory is hidden from `memory search` unless
    --include-superseded is given. Refuses an unknown or already-replaced
    replacement and any cycle.
    """
    mgr = cmd_memory._load_manager()  # résolu à l'appel : simulable sur cmd_memory
    fmt = _get_fmt(ctx)
    try:
        updated = mgr.supersede(old_id, new_id, reason=reason)
    except GrimoireMemoryError as exc:
        if fmt == "json":
            typer.echo(json.dumps({"superseded": False, "old_id": old_id, "new_id": new_id, "error": str(exc)}, indent=2))
        else:
            console.print(f"[red]{escape(str(exc))}[/red]")
        raise typer.Exit(1) from None
    if updated is None:
        if fmt == "json":
            typer.echo(json.dumps({"superseded": False, "old_id": old_id, "new_id": new_id, "error": "not found"}, indent=2))
        else:
            console.print(f"[yellow]Entry not found:[/yellow] {old_id}")
        raise typer.Exit(1)
    if fmt == "json":
        typer.echo(json.dumps({"superseded": True, "old_id": old_id, "new_id": new_id}, indent=2))
        return
    console.print(f"[green]OK[/green] {old_id} remplacé par {new_id} (lisible avec --include-superseded)")
