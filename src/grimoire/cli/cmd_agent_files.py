"""``grimoire add`` et ``grimoire remove`` : les agents que la personne crée elle-même.

Tout le travail est dans :mod:`grimoire.tools.agent_creation`, que l'outil MCP et les propositions appellent aussi ; ici,
la question à poser quand il manque une phrase, et la réponse.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, NoReturn

import typer
from rich.console import Console

from grimoire.cli._shared import _log_operation
from grimoire.cli._shared import output_format as _get_fmt

console = Console(stderr=True)

_EXAMPLE = '"Relit les pages du site pour le référencement, quand un texte change"'

_name_arg = typer.Argument(..., metavar="NOM", help="Le nom de l'agent, avec des tirets : relecteur-seo.")
_path_arg = typer.Argument(Path(), help="Dossier du projet.")
_description_opt = typer.Option("", "--description", "-d", help="Une phrase : ce que fait l'agent, et quand l'appeler.")
_tools_opt = typer.Option(
    "", "--tools", "-t", help="Ce qu'il a le droit de faire, parmi read, search, edit, execute, web. Sans cette option : tout."
)
_dry_run_opt = typer.Option(False, "--dry-run", "-n", help="Montrer ce qui serait fait, sans rien écrire.")


def _reply(ctx: typer.Context, payload: dict[str, Any], *lines: str) -> None:
    """La même réponse pour un programme (``-o json``) et pour une personne."""
    if _get_fmt(ctx) == "json":
        typer.echo(json.dumps(payload, ensure_ascii=False))
        return
    for line in lines:
        console.print(line, markup=False, soft_wrap=True)


def _refuse(ctx: typer.Context, payload: dict[str, Any], *lines: str) -> NoReturn:
    _reply(ctx, {"ok": False, "error": lines[0], **payload}, *lines)
    raise typer.Exit(1)


def _project(ctx: typer.Context, path: Path, payload: dict[str, Any]) -> Path:
    from grimoire.tools._common import find_project_root

    try:
        return find_project_root(path.resolve())
    except OSError:
        _refuse(ctx, {**payload, "status": "no_project"}, "Aucun projet Grimoire ici. Pour en installer un : grimoire init")


def _known_by(target: Path) -> str:
    """« Connu de Claude Code et Cursor dès leur prochaine session. », pour les assistants du projet."""
    from grimoire.hosts.capabilities import profile_for
    from grimoire.hosts.sync import selected_host_ids

    names = [profile_for(host).display_name for host in selected_host_ids(target)]
    if not names:
        return "Aucun assistant choisi dans ce projet pour l'instant. Pour en choisir un : grimoire up"
    several = len(names) > 1
    who = f"{', '.join(names[:-1])} et {names[-1]}" if several else names[0]
    return f"Connu de {who} dès {'leur' if several else 'sa'} prochaine session."


def add_agent(
    ctx: typer.Context,
    agent_id: str = _name_arg,
    path: Path = _path_arg,
    description: str = _description_opt,
    tools: str = _tools_opt,
    dry_run: bool = _dry_run_opt,
) -> None:
    """Créer un agent à toi et le faire connaître à tes assistants.

    [dim]Exemples :[/dim]
      [cyan]grimoire add relecteur-seo -d "Relit les pages du site pour le référencement, quand un texte change"[/cyan]
      [cyan]grimoire add relecteur-seo -d "…" --tools read,search[/cyan]    Il lit, mais ne modifie rien
    """
    from grimoire.core import layout
    from grimoire.tools.agent_creation import AgentCreationError, checked_name, create_agent_file, deliver_agents

    payload: dict[str, Any] = {"action": "add", "agent": agent_id}
    target = _project(ctx, path, payload)
    try:
        name = payload["agent"] = checked_name(agent_id)
    except AgentCreationError as exc:
        _refuse(ctx, payload, exc.message)
    own = f"{layout.OVERRIDES_DIR}/{layout.AGENTS_SUBDIR}/{name}.md"
    if known := layout.installed_agents(target).get(name):
        where = known[1].relative_to(target).as_posix()
        change = (
            f"  Il vient avec Grimoire : donne un autre nom au tien. Pour changer celui-ci, crée {own} avec « extends: kit » "
            "et ce qui change, puis lance grimoire up."
            if layout.is_kit_owned(target, known[1])
            else "  Pour le changer, modifie ce fichier, puis lance grimoire up."
        )
        _reply(ctx, {"ok": True, **payload, "status": "already_exists", "path": where}, f"L'agent {name} existe déjà : {where}", change)
        return
    if not description.strip() and _get_fmt(ctx) != "json" and sys.stdin.isatty():
        description = typer.prompt("En une phrase, que fait cet agent, et quand l'appeler ?", err=True)
    if not description.strip():
        _refuse(
            ctx, {**payload, "status": "missing_description"},
            "Il manque une phrase : ce que fait cet agent, et quand l'appeler. Par exemple :",
            f"  grimoire add {name} -d {_EXAMPLE}",
        )
    try:
        create_agent_file(target, agent_id, description=description, tools=tools, dry_run=dry_run)
    except AgentCreationError as exc:
        _refuse(ctx, payload, exc.message)
    if dry_run:
        _reply(ctx, {"ok": True, **payload, "dry_run": True, "path": own}, f"Aperçu (--dry-run) : l'agent {name} irait dans {own}")
        return
    delivery = deliver_agents(target, name)
    _log_operation("add", {"agent": name})
    _reply(
        ctx, {"ok": True, **payload, "path": own, "hosts": delivery.hosts.to_dict(), "to_do": list(delivery.to_do)},
        f"Agent créé : {name}",
        *([f"  {_known_by(target)}"] if delivery.done else []),
        *(f"  {step}" for step in delivery.to_do),
        f"  Pour préciser ses consignes : modifie {own}, puis lance grimoire up.",
    )


def remove_agent(
    ctx: typer.Context,
    agent_id: str = _name_arg,
    path: Path = _path_arg,
    dry_run: bool = _dry_run_opt,
) -> None:
    """Retirer un agent à toi : son fichier est rangé, pas supprimé.

    Si tu avais personnalisé un agent de Grimoire, l'agent reste et reprend sa version d'origine.

    [dim]Exemple :[/dim]
      [cyan]grimoire remove relecteur-seo[/cyan]
    """
    from grimoire.tools import agent_creation
    from grimoire.tools.agent_creation import AgentRemovalError, deliver_agents

    payload: dict[str, Any] = {"action": "remove", "agent": agent_id}
    target = _project(ctx, path, payload)
    try:
        gone = agent_creation.remove_agent(target, agent_id, dry_run=dry_run)
    except AgentRemovalError as exc:
        _refuse(ctx, {**payload, "status": exc.status}, str(exc))
    agent_id = gone.agent_id
    payload |= {"agent": agent_id, "status": gone.status, "moved": list(gone.moved), "left": list(gone.left)}
    if dry_run:
        files = ", ".join(gone.moved) or "son nom dans project-context.yaml"
        _reply(ctx, {"ok": True, **payload, "dry_run": True}, f"Aperçu (--dry-run) : pour retirer {agent_id}, partirait {files}")
        return
    delivery = deliver_agents(target, agent_id)
    _log_operation("remove", {"agent": agent_id})
    done = {
        "removed": f"Agent retiré : {agent_id}. Son fichier est rangé dans _archive/, rien n'est supprimé.",
        "restored": f"L'agent {agent_id} reprend la version de Grimoire. La tienne est rangée dans _archive/.",
        "undeclared": f"{agent_id} n'avait pas de fichier : son nom est retiré de project-context.yaml.",
        "released": f"{agent_id} n'est plus à garder. S'il ne fait pas partie de ton équipe, grimoire up le rangera.",
    }
    still = f"Il reste {', '.join(gone.left)}, que tu as écrit ou modifié : à supprimer pour que ton assistant oublie cet agent."
    lines = [done[gone.status], *([still] if gone.left else []), *delivery.to_do]
    _reply(ctx, {"ok": True, **payload, "hosts": delivery.hosts.to_dict(), "to_do": list(delivery.to_do)}, *lines)
