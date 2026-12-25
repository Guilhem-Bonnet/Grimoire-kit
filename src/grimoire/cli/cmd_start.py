"""``grimoire start`` : installer si besoin, démarrer le cockpit, ouvrir le projet.

L'installation est celle de ``init`` en mode express, sans Docker ni question de plus ;
le cockpit est celui de ``cockpit start``. Ce module ne fait que les enchaîner.
"""

from __future__ import annotations

import contextlib
import http.client
import io
import json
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


def _too_wide(folder: Path) -> bool:
    """Le dossier personnel, un de ses parents ou la racine du disque : jamais un projet."""
    home = Path.home().resolve()
    return folder == home or folder in home.parents or folder.parent == folder


def _project_root(folder: Path) -> tuple[Path, bool]:
    """La racine du projet, et s'il est déjà installé."""
    from grimoire.cli.app import _find_config_quiet

    config = _find_config_quiet(folder)
    if config is not None:
        return config.parent, True
    # Un dossier personnel suivi par git n'est pas la racine des projets qu'il contient.
    inside = (p for p in (folder, *folder.parents) if not _too_wide(p))
    return next((p for p in inside if (p / ".git").exists()), folder), False


def _agreed(root: Path, folder: Path, yes: bool) -> bool:
    if _too_wide(root):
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


def _cockpit_answers(port: int) -> bool:
    """Un cockpit répond sur *port* : un autre programme peut occuper le même."""
    link = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        link.request("GET", "/api/status")
        said = json.load(link.getresponse())
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        link.close()
    return isinstance(said, dict) and said.get("host") == "cockpit"


def _free_port(port: int) -> int:
    if not cmd_cockpit._port_alive(port):
        return port
    free = cmd_cockpit._suggest_free_port(port)
    if free is None:
        typer.echo(f"Le port {port} et les dix suivants sont pris. Choisis-en un autre, par exemple : grimoire start --port 9000")
        raise typer.Exit(1)
    typer.echo(f"Le port {port} est pris par un autre programme : le cockpit utilise le {free}.")
    return free


def _open_cockpit(root: Path, port: int, *, listed: bool) -> tuple[str, bool]:
    """Démarre le cockpit s'il ne tourne pas et y ajoute le projet : l'adresse de sa page, et si ``cockpit stop`` l'arrête."""
    known = int((cmd_cockpit._read_state() or {}).get("port", 0))
    running = next((p for p in (known, port) if p and _cockpit_answers(p)), None)
    if running is None:
        port = _free_port(port)
    with _quiet(), contextlib.chdir(root):
        if running is None:
            cmd_cockpit._clear_state()  # laissé par un cockpit mort, il ferait croire que celui-ci tourne
            cmd_cockpit.start(port=port, open_browser=False, with_tests=False)
        cmd_cockpit._select_cwd_project(root)
        if running and not listed:
            cmd_cockpit.refresh(with_tests=False)
    slug = slug_for_path(root)
    if slug is None:
        typer.echo("Ce dossier n'a pas été ajouté au cockpit (dossier temporaire ou GRIMOIRE_NO_COCKPIT).")
    query = f"?project={slug}" if slug else ""
    return f"http://127.0.0.1:{running or port}/workspace/index.html{query}#assistant", running in (None, known)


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
    listed = slug_for_path(root) is not None  # avant l'installation, qui l'inscrit
    if not installed:
        if not _agreed(root, folder, yes or bool((ctx.obj or {}).get("yes"))):
            typer.echo("Rien n'a été installé.")
            return
        ctx.obj = {**(ctx.obj or {}), "yes": True, "output": "text"}
        with _quiet(), memory_setup.without_docker():
            run_init(ctx, root)
        typer.echo(f"Grimoire est installé dans {root}.")
    url, stoppable = _open_cockpit(root, port, listed=listed)
    if not no_open:
        webbrowser.open(url)
    typer.echo(f"Cockpit : {url}")
    typer.echo("Pour l'arrêter : grimoire cockpit stop" if stoppable else "Il tournait déjà : arrête-le là où tu l'as lancé.")
