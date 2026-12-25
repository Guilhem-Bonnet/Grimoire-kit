"""``grimoire start`` : installer si besoin, démarrer le cockpit, ouvrir le projet.

L'installation est celle de ``init`` en mode express, sans Docker ni question de plus ;
le cockpit est celui de ``cockpit start``. Ce module ne fait que les enchaîner.
"""

from __future__ import annotations

import contextlib
import io
import shlex
import sys
import webbrowser
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated

import typer

from grimoire.cli import cmd_cockpit
from grimoire.cli.cmd_init import run_init
from grimoire.tools import memory_setup
from grimoire.tools.project_registry import slug_for_path


def _has_terminal() -> bool:
    return sys.stdin.isatty()


@contextlib.contextmanager
def _quiet() -> Iterator[None]:
    """Retient ce qui s'affiche, et ne le montre que si la suite échoue."""
    said = io.StringIO()
    try:
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            yield
    except BaseException:
        typer.echo(said.getvalue(), nl=False, err=True)
        raise


def _project_root(folder: Path) -> tuple[Path, bool]:
    """La racine du projet, et s'il est déjà installé."""
    from grimoire.cli.app import _find_config_quiet

    config = _find_config_quiet(folder)
    if config is not None:
        return config.parent, True
    return next((p for p in (folder, *folder.parents) if (p / ".git").exists()), folder), False


def _agreed(root: Path, folder: Path, yes: bool) -> bool:
    home = Path.home().resolve()
    if root == home or root in home.parents or root.parent == root:
        typer.echo("Place-toi dans le dossier de ton projet, puis relance.")
        raise typer.Exit(1)
    typer.echo(f"Grimoire va s'installer dans {root}.")
    typer.echo("Un dossier _grimoire/ et quelques fichiers de réglages seront ajoutés, rien n'est supprimé.")
    if yes:
        return True
    if not _has_terminal():
        where = "" if folder == Path.cwd() else f" {shlex.quote(str(folder))}"
        typer.echo(f"Pour confirmer, tape : grimoire start{where} -y")
        raise typer.Exit(1)
    answer = typer.prompt("Installer Grimoire ici ? [O/n]", default="", show_default=False, prompt_suffix=" ")
    return answer.strip().lower() in {"", "o", "oui", "y", "yes"}


def _open_cockpit(root: Path, port: int) -> str:
    """Démarre le cockpit s'il ne tourne pas, y ajoute le projet, rend l'adresse de sa page."""
    with _quiet(), contextlib.chdir(root):
        state = cmd_cockpit._read_state()
        running = bool(state) and cmd_cockpit._port_alive(int((state or {}).get("port", 0)))
        if not running:
            cmd_cockpit.start(port=port, open_browser=False, with_tests=False)
        cmd_cockpit._select_cwd_project(root)
        if running:
            cmd_cockpit.refresh(with_tests=False)
    slug = slug_for_path(root)
    if slug is None:
        typer.echo("Ce dossier n'a pas été ajouté au cockpit (dossier temporaire ou GRIMOIRE_NO_COCKPIT).")
    query = f"?project={slug}" if slug else ""
    return f"{(cmd_cockpit._read_state() or {})['url']}{query}#assistant"


def start(
    ctx: typer.Context,
    folder: Annotated[
        Path, typer.Argument(metavar="[DOSSIER]", exists=True, file_okay=False, help="Dossier du projet.")
    ] = Path(),
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Installer sans demander.")] = False,
    no_open: Annotated[bool, typer.Option("--no-open", help="Ne pas ouvrir le navigateur.")] = False,
    port: Annotated[int, typer.Option("--port", "-p", help="Port local du cockpit.")] = 8420,
) -> None:
    """Install Grimoire here if needed, then open the cockpit on this project.

    [dim]Examples:[/dim]
      [cyan]grimoire start[/cyan]                Dans le dossier de ton projet
      [cyan]grimoire start ../mon-projet -y[/cyan]  Sans question
    """
    folder = folder.resolve()
    root, installed = _project_root(folder)
    if not installed:
        if not _agreed(root, folder, yes or bool((ctx.obj or {}).get("yes"))):
            typer.echo("Rien n'a été installé.")
            return
        ctx.obj = {**(ctx.obj or {}), "yes": True, "output": "text"}
        with _quiet(), memory_setup.without_docker():
            run_init(ctx, root)
        typer.echo(f"Grimoire est installé dans {root}.")
    url = _open_cockpit(root, port)
    if not no_open:
        webbrowser.open(url)
    typer.echo(f"Cockpit : {url}")
    typer.echo("Pour l'arrêter : grimoire cockpit stop")
