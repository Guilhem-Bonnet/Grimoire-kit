"""Quel client pour quel agent : Claude Code parle son propre flux JSON, tous les autres parlent ACP.

Le programme lancé fixe le protocole ; l'appelant ne connaît qu'une surface (:data:`AgentClient`).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from grimoire.acp.claude_cli import AgentOffer, ClaudeCliClient
from grimoire.acp.client import AcpClient

__all__ = ["AgentClient", "open_client", "probe_agent", "runs_claude"]

AgentClient = AcpClient | ClaudeCliClient


def runs_claude(command: Sequence[str]) -> bool:
    """*command* lance-t-elle Claude Code, qui parle son propre protocole ?"""
    return bool(command) and Path(command[0]).stem == "claude"


def open_client(
    command: Sequence[str],
    cwd: Path,
    *,
    request_timeout: float = 60.0,
    observer: Callable[[Any], None] | None = None,
    model: str = "",
    effort: str = "",
    brief: str = "",
    trusted: bool = False,
) -> AgentClient:
    """Le client du programme *command*, pas encore démarré.

    ``model``, ``effort``, ``brief`` (consigne ajoutée à celles du projet) et ``trusted`` (les réglages rangés dans
    *cwd* s'appliquent) ne valent que pour Claude Code : ACP ne sait pas les transmettre au lancement.
    """
    if runs_claude(command):
        return ClaudeCliClient(
            command, cwd, request_timeout=request_timeout, observer=observer, model=model, effort=effort, brief=brief,
            trusted=trusted,
        )
    return AcpClient(command, cwd, request_timeout=request_timeout, observer=observer)


def probe_agent(command: Sequence[str], cwd: Path, timeout: float) -> AgentOffer:
    """L'agent répond-il ? Lance, négocie ``initialize``, arrête : ni session ni message, donc aucun jeton.

    Rend ses modèles et son mode de paiement quand son protocole les dit, une offre vide sinon.
    """
    with open_client(command, cwd, request_timeout=timeout) as client:
        if isinstance(client, ClaudeCliClient):
            client.handshake()
            return client.offer
    return AgentOffer()
