"""CLI ``grimoire proposals`` — ce que Grimoire propose de changer dans le projet (issue #395).

Même moteur que le cockpit (:mod:`grimoire.proposals`) et mêmes mots (:mod:`grimoire.proposal_words`) : cette commande
est la voie pour les hôtes sans interface — ``list`` lit les propositions
(rafraîchies depuis le journal des non-choix avant d'être rendues),
``accept`` écrit l'artefact réel via le chemin fixé par #367, ``reject``
marque la proposition refusée. Aucune option ``--auto`` : accepter reste
toujours un geste explicite.
"""

from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.console import Console
from rich.markup import escape

from grimoire.cli._shared import output_format as _get_fmt
from grimoire.proposal_words import proposal_words
from grimoire.proposals import accept_blocker, accept_proposal, list_proposals, reject_proposal
from grimoire.tools._common import find_project_root

proposals_app = typer.Typer(
    help="Ce que Grimoire propose de changer dans ce projet : rien ne se fait sans ta réponse.",
    no_args_is_help=True,
)
console = Console()


def _root() -> Path:
    try:
        return find_project_root()
    except FileNotFoundError:
        console.print("[red]Aucun projet Grimoire dans ce dossier.[/red]")
        raise typer.Exit(1) from None


@proposals_app.command("list")
def proposals_list(ctx: typer.Context) -> None:
    """Montrer les propositions qui attendent ta réponse.

    [dim]Exemples :[/dim]
      [cyan]grimoire proposals list[/cyan]
    """
    root = _root()
    proposals = list_proposals(root)

    if _get_fmt(ctx) == "json":
        typer.echo(json.dumps({"proposals": [p.to_dict() for p in proposals]}, indent=2, ensure_ascii=False))
        return

    waiting = [p for p in proposals if p.status == "pending"]
    if not waiting:
        console.print("Aucune proposition n'attend ta réponse.")
        return
    for proposal in waiting:
        title, what = proposal_words(proposal)
        console.print(f"[bold]{escape(title)}[/bold]")
        console.print(f"  {escape(what)}")
        if accept_blocker(proposal):
            console.print("  Rien ne se fait en un clic : montre-la à ton assistant.")
        else:
            console.print(f"  [cyan]grimoire proposals accept {escape(proposal.slug)}[/cyan]")
        console.print(f"  [dim]grimoire proposals reject {escape(proposal.slug)}[/dim]\n")


@proposals_app.command("accept")
def proposals_accept(
    ctx: typer.Context,
    slug: str = typer.Argument(..., help="Nom de la proposition (voir `grimoire proposals list`)."),
) -> None:
    """Accepter une proposition : le changement est écrit dans le projet."""
    root = _root()
    result = accept_proposal(root, slug)

    if _get_fmt(ctx) == "json":
        typer.echo(json.dumps(result, ensure_ascii=False))
        if not result.get("ok"):
            raise typer.Exit(1)
        return

    if not result.get("ok"):
        console.print(f"[red]{result.get('error', 'échec inconnu')}[/red]")
        raise typer.Exit(1)
    if result.get("status") == "already-resolved":
        console.print(f"Rien à faire : {escape(str(result.get('reason') or 'déjà acceptée'))}.")
        return
    console.print(f"[green]C'est fait :[/green] {escape(str(result.get('path') or slug))}")
    if to_do := result.get("to_do"):
        console.print(escape(str(to_do)))


@proposals_app.command("reject")
def proposals_reject(
    ctx: typer.Context,
    slug: str = typer.Argument(..., help="Nom de la proposition (voir `grimoire proposals list`)."),
) -> None:
    """Refuser une proposition : elle ne revient que si le besoin se répète deux fois plus."""
    root = _root()
    result = reject_proposal(root, slug)

    if _get_fmt(ctx) == "json":
        typer.echo(json.dumps(result, ensure_ascii=False))
        if not result.get("ok"):
            raise typer.Exit(1)
        return

    if not result.get("ok"):
        console.print(f"[red]{result.get('error', 'échec inconnu')}[/red]")
        raise typer.Exit(1)
    console.print(f"Refusée : {escape(slug)}")
