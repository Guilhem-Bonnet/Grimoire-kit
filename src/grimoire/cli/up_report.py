"""Ce que ``grimoire up`` répond : ce qui a changé, ce qui a raté, ce qui mérite un regard.

Séparé de :mod:`grimoire.cli.cmd_up`, sous cliquet de taille. Le tableau étape par étape n'apparaît qu'avec
``--details`` : la mise à jour du cockpit le lit (:mod:`grimoire.tools.upgrade_preview`), qui en donne aussi les mots.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from grimoire.cli.install_report import render_install, say
from grimoire.tools.upgrade_preview import STATUS_LABELS, STEP_LABELS

if TYPE_CHECKING:
    from grimoire.cli.cmd_up import _UpState
    from grimoire.cli.env_checks import EnvCheck

__all__ = ["parity_gap", "render_report"]

_STATUS_STYLE = {
    "done": "green", "changed": "cyan", "planned": "cyan", "skipped": "dim", "warning": "yellow", "failed": "red",
}


def parity_gap(host_parity: dict[str, Any]) -> str:
    """Ce que l'assistant du projet ne sait pas faire, ou à moitié ; ``""`` s'il sait tout faire."""
    if all(f.get("state") == "rich" for f in host_parity.get("functions", ())):
        return ""
    return str(host_parity.get("line", ""))


def _details(state: _UpState, console: Console) -> None:
    table = Table(title="Étape par étape", show_header=True, padding=(0, 2))
    table.add_column("Étape", style="bold", no_wrap=True)
    table.add_column("État", no_wrap=True)
    table.add_column("Détail")
    for step in state.steps:
        style = _STATUS_STYLE.get(step.status, "")
        word = STATUS_LABELS.get(step.status, (step.status, ""))[0]
        table.add_row(STEP_LABELS.get(step.step, step.step), f"[{style}]{word}[/{style}]" if style else word, escape(step.detail))
    console.print(table)


def _failure(state: _UpState, checks: list[EnvCheck], project_name: str, console: Console) -> None:
    say(console, f"\n[bold red]{escape(project_name)} : tout n'est pas en place.[/bold red]\n")
    for step in state.steps:
        if step.status == "failed":
            say(console, f"  [red]{STEP_LABELS.get(step.step, step.step)}[/red] : {escape(step.detail)}")
    for check in checks:
        if not check.passed and check.remedy:
            say(console, f"  À faire : [cyan]{escape(check.remedy)}[/cyan]")
    say(console, "\nLe diagnostic complet : [cyan]grimoire doctor[/cyan]")


def _preview(state: _UpState, project_name: str, console: Console) -> None:
    planned = [s for s in state.steps if s.status == "planned"]
    if not planned:
        up_to_date = f"{escape(project_name)} est à jour : [cyan]grimoire up[/cyan] ne changerait rien."
        say(console, "\nRien à mettre à jour, mais regarde ceci." if state.to_watch else f"\n{up_to_date}")
        return
    say(console, f"\n[bold]Ce que grimoire up ferait dans {escape(project_name)}[/bold]\n")
    for step in planned:
        say(console, f"  {STEP_LABELS.get(step.step, step.step)} : {escape(step.detail)}")
    say(console, "\nRien n'a été écrit. Pour le faire : la même commande, sans [cyan]--dry-run[/cyan].")


def _update(state: _UpState, project_name: str, console: Console) -> None:
    name = escape(project_name)
    if not state.actions:
        say(console, f"\n[bold green]{name} est déjà à jour.[/bold green] Rien n'a changé.")
        return
    say(console, f"\n[bold green]{name} est à jour.[/bold green]\n")
    for action in state.actions:
        say(console, f"  {escape(action)}")


def render_report(
    state: _UpState,
    checks: list[EnvCheck],
    *,
    project_name: str,
    dry_run: bool,
    console: Console,
    host_parity: dict[str, Any] | None = None,
    details: bool = False,
) -> None:
    """Quelques lignes ; avec *details*, le tableau de toutes les étapes d'abord."""
    if details:
        _details(state, console)
    to_watch = [*state.to_watch, *filter(None, [parity_gap(host_parity or {})])]
    if state.failed:
        _failure(state, checks, project_name, console)
    elif dry_run:
        _preview(state, project_name, console)
    elif state.facts is not None:
        render_install(
            state.facts, console,
            control=state.control, proved=state.proved, cadrage=state.cadrage, to_watch=to_watch,
        )
        return
    else:
        _update(state, project_name, console)
    if to_watch or state.proved:
        say(console)
    if state.proved:
        say(console, f"  [green]Vérifié :[/green] le contrôle des preuves {state.proved}")
    for line in to_watch:
        say(console, f"  [yellow]À savoir :[/yellow] {escape(line)}")
