"""``grimoire self update`` (l'outil seul) et ``grimoire update`` (l'outil, puis le projet du dossier courant)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Annotated, Any

import typer

_CHANNEL = typer.Option(
    "--channel", help="stable (PyPI, jamais une pré-version) ou preview (pré-versions GitHub incluses).",
)
_CHECK = typer.Option("--check", help="Dire si une mise à jour existe sans rien télécharger ni installer.")
_OFFLINE = typer.Option("--offline", help="Aucune requête réseau (avec --check : rend « offline » ; sinon : exige --from).")
_FROM = typer.Option(
    "--from", help="Bundle hors ligne : un dossier (wheel + SHA256SUMS + dépendances) ou une wheel à côté de son SHA256SUMS.",
)
_JSON = typer.Option("--json", help="Sortie JSON (avec --check).")
_NO_PROJECT = typer.Option("--no-project", help="L'outil seul : le projet du dossier courant n'est pas touché.")
_UNDO = typer.Option("--undo", help="Remettre le projet dans l'état d'avant sa dernière mise à jour.")
_YES = typer.Option("--yes", "-y", help="Avec --undo : répondre oui sans demander.")

#: Une mise à jour complète enchaîne sauvegarde, `up`, contrôles et vérification.
_PROJECT_TIMEOUT_S = 900


def _tool_step(
    channel: str, check: bool, offline: bool, source: Path | None, json_output: bool,
    extra: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """L'outil : ``(version installée à la sortie, phrase à afficher)``."""
    from grimoire.cli import app as cli
    from grimoire.cli.updater import run_update

    if json_output and not check:
        cli.console.print("[red]--json ne va qu'avec --check.[/red]")
        raise typer.Exit(1)
    # Sans réseau demandé, la sonde de connectivité n'est même pas tentée.
    online = False if (offline or source is not None) else cli.is_online()
    return run_update(
        cli.__version__,  # type: ignore[attr-defined]  # ré-exporté par app.py, patché tel quel par les tests
        online=online, console=cli.console, channel=channel, check=check,
        offline=offline, source=source, as_json=json_output, extra=extra,
    )


def self_update_command(
    channel: Annotated[str, _CHANNEL] = "stable",
    check: Annotated[bool, _CHECK] = False,
    offline: Annotated[bool, _OFFLINE] = False,
    source: Annotated[Path | None, _FROM] = None,
    json_output: Annotated[bool, _JSON] = False,
) -> None:
    """Mettre à jour l'outil seul (PyPI, pré-versions GitHub ou bundle), wheel vérifiée avant installation."""
    _, line = _tool_step(channel, check, offline, source, json_output)
    if line:
        typer.echo(line)


def _current_project() -> Path | None:
    """Le projet du dossier courant, s'il est installé (``_grimoire/``)."""
    from grimoire.cli.app import _find_config_quiet

    found = _find_config_quiet(Path.cwd())
    root = found.parent.resolve() if found else None
    return root if root is not None and (root / "_grimoire").is_dir() else None


def _behind(marker: str | None, version: str) -> bool:
    from grimoire.cli.updater import is_newer

    return marker is None or is_newer(version, marker)


def _backup_dir(root: Path, tarball: object) -> str:
    if not isinstance(tarball, str):
        return ""
    folder = Path(tarball).parent
    return f"{folder.relative_to(root).as_posix()}/" if folder.is_relative_to(root) else f"{folder}/"


def _reason(text: str) -> str:
    """La cause en une ligne : l'étape en échec de ``up``, sinon la dernière ligne de l'erreur."""
    text = text.replace("\\n", "\n").strip()
    if "FAIL " in text:
        text = text.split("FAIL ", 1)[1].split("Run grimoire doctor")[0]
    elif text:
        text = text.splitlines()[-1]
    return " ".join(text.split())[:300]


def _update_project(root: Path, version: str, *, tool_failed: bool) -> bool:
    """Mettre le projet au niveau de l'outil installé, avec le nouvel exécutable. Rend ``False`` si ça échoue."""
    from grimoire.cli.cmd_upgrade_flow import set_aside_line
    from grimoire.cli.update_undo import _latest
    from grimoire.tools.project_upgrade import _run_grimoire

    report: dict[str, Any] = {}
    code, error = 1, ""
    try:
        # Un sous-processus : ce processus garde en mémoire le code d'avant la mise à jour.
        done = _run_grimoire(
            ["upgrade-flow", "run", "--project-root", str(root), "--json"], cwd=root, timeout=_PROJECT_TIMEOUT_S
        )
        code, error = done.returncode, (done.stderr or "").strip()
        parsed = json.loads(done.stdout.strip().splitlines()[-1])
        report = parsed if isinstance(parsed, dict) else {}
    except subprocess.TimeoutExpired:
        error = f"délai dépassé ({_PROJECT_TIMEOUT_S} s)"
    except (OSError, ValueError, IndexError) as exc:
        error = error or str(exc) or "aucune réponse"

    backup = _backup_dir(root, report.get("backup_path"))
    where = f" (sauvegarde dans {backup})" if backup else ""
    if code != 0 or not report.get("ok"):
        reason = _reason(str(report.get("error") or error or "raison inconnue"))
        typer.echo(f"Projet {root.name} : la mise à jour a échoué ({reason}).")
        if details := report.get("report_path"):
            path = Path(str(details))
            typer.echo(f"Détail : {path.relative_to(root).as_posix() if path.is_relative_to(root) else path}")
        # Sans réponse du flow, la marque dit s'il avait déjà sauvegardé.
        if not backup and (found := _latest(root)) and found[1].get("to") == version:
            backup = _backup_dir(root, str(found[0]))
        if backup:
            if moved := len(report.get("moved") or []):
                typer.echo(set_aside_line(moved, f"{backup}orphans/"))
            typer.echo(f"Sauvegarde : {backup}")
            typer.echo("Pour revenir en arrière : grimoire update --undo")
        return False
    level = f" au niveau de l'outil installé ({version})" if tool_failed else ""
    typer.echo(f"Projet {root.name} : mis à jour{level}{where}.")
    if moved := len(report.get("moved") or []):
        typer.echo(set_aside_line(moved, f"{backup}orphans/"))
    typer.echo("Pour revenir en arrière : grimoire update --undo")
    if report.get("stopped_at") == "destructive":
        if report.get("removals_error"):
            typer.echo("La liste de ce qui pourrait partir ne peut pas être lue : corrige, puis relance.")
        else:
            count = len(report.get("removals") or [])
            old = f"{count} anciens fichiers peuvent partir" if count > 1 else "1 ancien fichier peut partir"
            typer.echo(f"{old} : pour décider, lance /grimoire-upgrade-review dans Claude Code et réponds toi-même.")
    return True


def _late_projects(version: str) -> None:
    """Nommer les projets du cockpit restés en arrière (trois au plus)."""
    from grimoire.cli.update_undo import up_version
    from grimoire.tools.project_registry import load_registry

    late = [
        path.name
        for entry in load_registry()
        if (path := Path(entry.get("path") or "")).is_absolute()
        and (path / "_grimoire").is_dir()
        and _behind(up_version(path), version)
    ]
    if late:
        rest = f" et {len(late) - 3} autres" if len(late) > 3 else ""
        typer.echo(f"Projets en retard : {', '.join(late[:3])}{rest} (lance grimoire update dans leur dossier).")


def update_command(
    channel: Annotated[str, _CHANNEL] = "stable",
    check: Annotated[bool, _CHECK] = False,
    offline: Annotated[bool, _OFFLINE] = False,
    source: Annotated[Path | None, _FROM] = None,
    json_output: Annotated[bool, _JSON] = False,
    no_project: Annotated[bool, _NO_PROJECT] = False,
    undo: Annotated[bool, _UNDO] = False,
    yes: Annotated[bool, _YES] = False,
) -> None:
    """Mettre à jour Grimoire, puis le projet du dossier courant."""
    # Tout ce qui sert après l'installation est chargé avant : elle remplace les fichiers de l'outil.
    from grimoire.cli import app as cli
    from grimoire.cli import update_undo
    from grimoire.cli.cmd_upgrade_flow import unfinished_update
    from grimoire.tools import project_registry, project_upgrade, update_channels  # noqa: F401

    if undo:
        if check or no_project or json_output:
            typer.echo("--undo ne va pas avec --check, --no-project ni --json.")
            raise typer.Exit(1)
        update_undo.undo_update(_current_project(), yes=yes)
        return

    root = None if no_project else _current_project()
    marker = update_undo.up_version(root) if root is not None else None
    installed = str(cli.__version__)  # type: ignore[attr-defined]
    # La marque de version est écrite avant la fin : seule une mise à jour allée au bout compte.
    unfinished = root is not None and unfinished_update(root)

    if check:
        info = None
        if root is not None:
            current = not _behind(marker, installed) and not unfinished
            info = {"path": str(root), "version": marker, "up_to_date": current}
        _tool_step(channel, check, offline, source, json_output, extra={"project": info})
        if info is not None and not json_output and root is not None:
            late = f"en retard ({marker or 'version inconnue'}, outil {installed})"
            if unfinished and not _behind(marker, installed):
                late = "la dernière mise à jour n'a pas fini"
            state = "à jour" if info["up_to_date"] else late
            typer.echo(f"Projet {root.name} : {state}.")
        return

    tool_code = 0
    try:
        version, line = _tool_step(channel, check, offline, source, json_output)
    except typer.Exit as exc:
        if channel not in update_channels.CHANNELS or json_output:
            raise  # erreur de saisie : rien d'autre ne doit bouger
        tool_code, version, line = exc.exit_code, installed, ""

    if root is None:
        if line:
            typer.echo(line)
        if not no_project and not tool_code and version != installed:
            _late_projects(version)
    elif not _behind(marker, version) and not (unfinished and marker == version):
        if marker == version:
            state = f"Projet {root.name} : à jour{" avec l'outil installé" if tool_code else ''}."
        else:
            state = f"Projet {root.name} : posé par une version plus récente ({marker}), je n'y touche pas."
        if line and version == installed:
            typer.echo(f"{line} {state}")
        else:
            typer.echo(f"{line}\n{state}" if line else state)
    else:
        if line:
            typer.echo(line)
        if not _update_project(root, version, tool_failed=bool(tool_code)):
            tool_code = 1
    if tool_code:
        raise typer.Exit(tool_code)


def register_self_update_commands(self_app: typer.Typer) -> None:
    """Branche ``self update`` et ``self bundle`` (sa moitié « construire ») sur le groupe ``self``."""
    from grimoire.cli.cmd_self_bundle import self_bundle_command

    self_app.command("update")(self_update_command)
    self_app.command("bundle")(self_bundle_command)
