"""``grimoire chat`` — un message à l'agent de l'hôte, sa réponse imprimée au fil de l'eau.

L'agent de l'hôte tourne en sous-processus dans le dossier du projet ; ses demandes de
permission sont posées dans le terminal. Rien n'est accordé sans réponse.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console

from grimoire.acp import AcpError, AgentClient, PermissionRequest, open_client, runs_claude
from grimoire.core.command_line import split_command
from grimoire.hosts import acp_hosts
from grimoire.hosts.capabilities import profile_for, resolve_host
from grimoire.tools import folder_trust

console = Console(stderr=True)

_ALLOW = ("allow_once", "allow_always")


def ask_in_terminal(request: PermissionRequest) -> str | None:
    """Pose la demande au terminal, avec l'action exacte ; une réponse vide, invalide ou un EOF annule."""
    console.print("\n[bold yellow]Permission demandée[/bold yellow]")
    call = request.tool_call
    console.print(str(call.get("title") or request.tool_call_id), markup=False, highlight=False)
    if given := call.get("rawInput"):
        console.print(json.dumps(given, ensure_ascii=False, indent=2), markup=False, highlight=False)
    for i, option in enumerate(request.options, 1):
        console.print(f"  {i}. {option['name']}", markup=False, highlight=False)
    try:
        raw = input("Choix (numéro, vide = annuler) : ").strip()
    except EOFError:
        return None
    if raw.isdigit() and 1 <= int(raw) <= len(request.options):
        return request.options[int(raw) - 1]["option_id"]
    return None


def _asks_trust(root: Path) -> bool:
    """La question de confiance que Claude Code ne pose plus quand un programme le lance ; un non ou un EOF : non."""
    if folder_trust.is_trusted(root):
        return True
    question = folder_trust.question(root)
    console.print(f"\n{question['title']}", style="bold yellow", markup=False, highlight=False)
    console.print(question["locations"][0]["path"], markup=False, highlight=False)
    console.print(question["content"][0]["content"]["text"], markup=False, highlight=False)
    try:
        yes = input("[o/N] : ").strip().lower() in ("o", "oui", "y", "yes")
    except EOFError:
        yes = False
    if yes:
        folder_trust.trust(root)
    return yes


def chat_command(
    message: Annotated[str, typer.Argument(help="Message à envoyer à l'agent.")],
    host: Annotated[str, typer.Option("--host", help="Hôte : claude, gemini, copilot, cursor, codex, opencode, kimi.")],
    project_root: Annotated[Path, typer.Option("--project-root", help="Dossier de travail de l'agent.")] = Path(),
    resume: Annotated[str | None, typer.Option("--resume", help="Identifiant d'une session à reprendre (session/load).")] = None,
    agent_command: Annotated[
        str | None, typer.Option("--agent-command", help="Remplace la commande ACP du profil d'hôte.", hidden=True)
    ] = None,
) -> None:
    """Envoie MESSAGE à l'agent ACP de l'hôte et imprime le flux de sa réponse."""
    host_id = resolve_host(host)
    if host_id is None:
        console.print(f"[red]Hôte inconnu :[/red] {host}")
        raise typer.Exit(2)
    profile = profile_for(host_id)
    command = split_command(agent_command) if agent_command else acp_hosts.chat_command(profile)
    if not command:
        console.print(f"[red]{profile.display_name} n'a pas de mode ACP connu.[/red]")
        raise typer.Exit(2)
    try:
        with open_client(command, project_root, trusted=runs_claude(command) and _asks_trust(project_root)) as acp:
            session = acp.load_session(resume) if resume else acp.new_session()
            console.print(f"[dim]session {session} · {profile.display_name} · {' '.join(command)}[/dim]")
            _stream(acp, message)
    except AcpError as exc:
        console.print(f"[red]ACP :[/red] {exc}")
        raise typer.Exit(1) from exc


def _stream(acp: AgentClient, message: str) -> None:
    ended_with_newline = True
    try:
        for event in acp.prompt(message, on_permission=ask_in_terminal):
            kind = event["type"]
            if kind == "update" and event["kind"] == "agent_message_chunk" and event["text"] is not None:
                sys.stdout.write(event["text"])
                sys.stdout.flush()
                ended_with_newline = event["text"].endswith("\n")
            elif kind == "update":
                console.print(f"[dim]· {event['kind']}[/dim]")
            elif kind == "permission_resolved":
                console.print(f"[dim]· permission {event['outcome']}[/dim]")
            elif kind == "turn_ended":
                if not ended_with_newline:
                    sys.stdout.write("\n")
                console.print(f"[dim]fin du tour : {event['stop_reason']}[/dim]")
    except KeyboardInterrupt:
        console.print("\n[yellow]Interruption : annulation du tour…[/yellow]")
        acp.cancel()
        acp.drain()
