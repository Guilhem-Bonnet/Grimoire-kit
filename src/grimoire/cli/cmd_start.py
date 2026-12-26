"""``grimoire start`` : installer si besoin, démarrer le cockpit, ouvrir le projet.

L'installation est celle de ``init`` en mode express, sans Docker ni question de plus ;
le cockpit est celui de ``cockpit start``. Ce module ne fait que les enchaîner.
"""

from __future__ import annotations

import contextlib
import http.client
import io
import json
import os
import subprocess
import sys
import time
import webbrowser
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Any

import typer

from grimoire.cli import cmd_cockpit
from grimoire.cli.cmd_init import run_init
from grimoire.cli.install_files import look, placed_since
from grimoire.cli.install_report import counted
from grimoire.core.command_line import join_command
from grimoire.core.fsio import locked
from grimoire.core.layout import INSTALLING
from grimoire.tools import memory_setup
from grimoire.tools.project_registry import load_registry, slug_for_path, state_file

#: Secondes d'attente derrière un autre ``start`` : le temps d'une installation et d'un démarrage.
_WAIT_S = 180.0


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


def _installed(place: Path) -> bool:
    """Installé, même à moitié : un ``project-context.yaml`` seul peut être celui d'un autre outil."""
    return (place / "project-context.yaml").is_file() and (place / "_grimoire").is_dir()


def _project_root(folder: Path) -> tuple[Path, bool]:
    """La racine du projet, et s'il est déjà installé."""
    # Le dossier personnel, même installé ou suivi par git, n'est pas la racine des projets qu'il contient.
    inside = [p for p in (folder, *folder.parents) if not _too_wide(p)]
    for place in inside:
        if _installed(place):
            return place, not (place / INSTALLING).exists()
    return next((p for p in inside if (p / ".git").exists()), folder), False


def _place(folder: Path) -> str:
    """Le dossier à ajouter à une commande ; rien quand on y est déjà."""
    return "" if folder == Path.cwd() else f" {join_command(str(folder))}"


def _agreed(root: Path, folder: Path, yes: bool) -> bool:
    if _too_wide(root):
        typer.echo("Place-toi dans le dossier de ton projet, puis relance.")
        raise typer.Exit(1)
    if _installed(root):
        typer.echo(f"L'installation de {root} s'était arrêtée avant la fin : je la termine.")
        return True
    if (root / "project-context.yaml").exists():
        typer.echo(f"{root / 'project-context.yaml'} existe déjà, sans le dossier _grimoire/.")
        typer.echo("S'il vient de Grimoire, lance « grimoire up » dans ce dossier. Sinon, renomme-le, puis relance.")
        raise typer.Exit(1)
    typer.echo(f"Grimoire va s'installer dans {root}.")
    typer.echo("Quelques dizaines de petits fichiers seront ajoutés, surtout dans un dossier _grimoire/. Rien n'est supprimé.")
    if yes:
        return True
    typer.echo(f"La liste, sans rien installer : grimoire init{_place(root)} --dry-run")
    if not _has_terminal():
        typer.echo(f"Pour confirmer, tape : grimoire start{_place(folder)} -y")
        raise typer.Exit(1)
    try:
        answer = typer.prompt("Installer Grimoire ici ? [O/n]", default="", show_default=False, prompt_suffix=" ")
    except typer.Abort:  # Ctrl+C ou Ctrl+D
        typer.echo()
        return False
    return answer.strip().lower() in {"", "o", "oui", "y", "yes"}


def _ask(port: int, route: str) -> dict[str, Any]:
    link = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        link.request("GET", route)
        said = json.load(link.getresponse())
    except (OSError, ValueError, http.client.HTTPException):
        return {}
    finally:
        link.close()
    return said if isinstance(said, dict) else {}


def _cockpit_answers(port: int) -> bool:
    """Le cockpit de cette personne répond sur *port* : un autre programme, ou le cockpit d'un autre
    compte, peut occuper le même. Le sien lit le même registre de projets."""
    if _ask(port, "/api/status").get("host") != "cockpit":
        return False
    listed = _ask(port, "/api/projects").get("projects")
    return isinstance(listed, list) and [p.get("path") for p in listed] == [p.get("path") for p in load_registry()]


def _launched(state: dict[str, Any]) -> bool:
    """Le cockpit que ``cockpit stop`` connaît tourne encore, qu'il réponde ou non."""
    if os.name != "posix" or not state:
        return False
    try:
        said = subprocess.run(["ps", "-o", "command=", "-p", str(state.get("pid", 0))], capture_output=True, text=True, check=False)
    except OSError:  # pas de ``ps`` : image minimale
        return False
    return "cockpit serve" in said.stdout


def _answers_soon(port: int) -> bool:
    """Il vient peut-être de partir : il a les 20 s que ``cockpit start`` lui laisse."""
    for _ in range(80):
        if cmd_cockpit._port_alive(port):
            return _cockpit_answers(port)
        time.sleep(0.25)
    return False


def _free_port(port: int) -> int:
    if not cmd_cockpit._port_alive(port):
        return port
    free = cmd_cockpit._suggest_free_port(port)
    if free is None:
        typer.echo(f"Le port {port} et les dix suivants sont pris. Choisis-en un autre, par exemple : grimoire start --port 9000")
        raise typer.Exit(1)
    typer.echo(f"Le port {port} est pris par un autre programme : le cockpit utilise le {free}.")
    return free


def _open_cockpit(root: Path, port: int) -> tuple[str, bool]:
    """Démarre le cockpit s'il ne tourne pas et y ajoute le projet : l'adresse de sa page, et si ``cockpit stop`` l'arrête."""
    state = cmd_cockpit._read_state() or {}
    known = int(state.get("port", 0))
    running = next((p for p in dict.fromkeys((known, port)) if p and _cockpit_answers(p)), None)
    if running is None and _launched(state):  # un second prendrait sa place dans l'état, et ``cockpit stop`` ne le trouverait plus
        typer.echo("Le cockpit est déjà lancé : j'attends qu'il réponde.")
        if not _answers_soon(known):
            typer.echo("Il ne répond pas. Tape « grimoire cockpit stop », puis relance.")
            raise typer.Exit(1)
        running = known
    if running is None:
        port = _free_port(port)
        typer.echo("Je démarre le cockpit…")
    elif running != port:
        typer.echo(f"Le cockpit tourne déjà sur le port {running}.")
    with _quiet(), contextlib.chdir(root):
        if running is None:
            cmd_cockpit._clear_state()  # laissé par un cockpit mort, il ferait croire que celui-ci tourne
            cmd_cockpit.start(port=port, open_browser=False, with_tests=False)
        cmd_cockpit._select_cwd_project(root)
    slug = slug_for_path(root)
    if slug is None:
        typer.echo("Ce dossier n'a pas été ajouté au cockpit (dossier temporaire ou GRIMOIRE_NO_COCKPIT).")
    query = f"?project={slug}" if slug else ""
    return f"http://127.0.0.1:{running or port}/workspace/index.html{query}#assistant", running in (None, known)


@contextlib.contextmanager
def _my_turn() -> Iterator[None]:
    """Un seul ``start`` travaille à la fois ; le suivant dit qu'il attend."""
    place = state_file().with_name("start")
    try:
        with locked(place, timeout=0):
            pass
    except TimeoutError:
        typer.echo("Un autre « grimoire start » travaille : j'attends qu'il finisse.")
    with locked(place, timeout=_WAIT_S):
        yield


def _install_and_open(ctx: typer.Context, root: Path, port: int) -> tuple[str, bool]:
    """Le travail d'un seul ``start`` à la fois : installer s'il le faut encore, puis ouvrir."""
    if not _project_root(root)[1]:  # un autre ``start`` a pu finir pendant la question
        ctx.obj = {**(ctx.obj or {}), "yes": True, "output": "text"}
        with _quiet(), memory_setup.without_docker():
            before = look(root)
            run_init(ctx, root)
        added = counted(len(placed_since(root, before).added), "fichier ajouté", "fichiers ajoutés")
        typer.echo(f"Grimoire est installé dans {root} : {added}. Tout retirer : grimoire uninstall")
    return _open_cockpit(root, port)


def start(
    ctx: typer.Context,
    folder: Annotated[Path, typer.Argument(metavar="[DOSSIER]", help="Dossier du projet.")] = Path(),
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Installer sans demander.")] = False,
    no_open: Annotated[bool, typer.Option("--no-open", help="Ne pas ouvrir le navigateur.")] = False,
    port: Annotated[int, typer.Option("--port", "-p", help="Port local du cockpit.")] = 8420,
) -> None:
    """Installer Grimoire ici si besoin, puis ouvrir le cockpit sur ce projet.

    [cyan]grimoire start[/cyan]                     Dans le dossier de ton projet
    [cyan]grimoire start ../mon-projet -y[/cyan]    Sans question
    """
    folder = folder.expanduser().resolve()
    if not folder.is_dir():
        typer.echo(f"Ce dossier n'existe pas : {folder}")
        raise typer.Exit(1)
    root, installed = _project_root(folder)
    if installed and root != folder:
        where = "." if folder == Path.cwd() else join_command(str(folder))
        typer.echo(f"Ce dossier fait partie du projet {root}. Pour en faire un projet à part : grimoire init {where}")
    if not installed and not _agreed(root, folder, yes or bool((ctx.obj or {}).get("yes"))):
        typer.echo("Rien n'a été installé.")
        return
    try:
        with _my_turn():
            url, stoppable = _install_and_open(ctx, root, port)
    except SystemExit:  # Ctrl+C, tel que le gestionnaire de signaux de la CLI le rend
        typer.echo("Relance la même commande : elle reprendra où elle en était.")
        raise
    except TimeoutError:
        typer.echo("Un autre « grimoire start » travaille encore. Réessaie dans un instant.")
        raise typer.Exit(1) from None
    except PermissionError as exc:
        typer.echo(f"Je n'ai pas le droit d'écrire dans {exc.filename or root}.")
        raise typer.Exit(1) from None
    if not no_open:
        webbrowser.open(url)
    typer.echo(f"Cockpit : {url}")
    typer.echo("Pour l'arrêter : grimoire cockpit stop" if stoppable else "Il tournait déjà : arrête-le là où tu l'as lancé.")
