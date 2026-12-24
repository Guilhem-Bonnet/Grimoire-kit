"""La conversation du chat, gardée sur le poste : rouvrir le cockpit la montre sans relancer aucun agent.

Un fichier par projet (``_grimoire-runtime-output/cockpit/chat/conversation.jsonl``), lisible par la seule
personne, hors du dépôt (le dossier porte son ``.gitignore``) et borné : au-delà, le début s'efface. Il ne
garde que ce qu'on relit — messages, outils, résultats —, jamais une demande en attente ni un état passager.
C'est un confort d'affichage : illisible ou impossible à écrire, le chat fonctionne sans lui.
"""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
from typing import Any

from grimoire.core.fsio import atomic_write

__all__ = ["CHAT_DIR", "ChatJournal"]

CHAT_DIR = Path("_grimoire-runtime-output") / "cockpit" / "chat"
#: Au-delà de cette taille, seule la seconde moitié du journal est gardée.
MAX_BYTES = 2_000_000

#: ``turn_started`` porte le jeton du message parlé : sans lui, la page relue montrerait sa balise au lieu de la masquer.
_KEPT_EVENTS = frozenset({"user", "turn_started", "update", "error", "turn_ended", "permission_resolved"})
_KEPT_UPDATES = frozenset({"tool_call", "tool_call_update", "plan", "usage_update"})


class ChatJournal:
    """Écrit les événements du fil au fur et à mesure et les rend à la réouverture."""

    def __init__(self, root: Path) -> None:
        self._path = root / CHAT_DIR / "conversation.jsonl"
        self._text: list[str] = []

    def record(self, event: dict[str, Any]) -> None:
        """Garde *event* s'il se relit ; les morceaux d'une réponse ne font qu'une ligne, écrite quand elle s'achève."""
        update = event.get("update") or {}
        if update.get("sessionUpdate") == "agent_message_chunk":
            self._text.append(str((update.get("content") or {}).get("text") or ""))
            return
        if event.get("type") not in _KEPT_EVENTS or (update and update.get("sessionUpdate") not in _KEPT_UPDATES):
            return
        text, self._text = "".join(self._text), []
        spoken = [_agent_text(text)] if text else []
        with contextlib.suppress(OSError):
            self._append([*spoken, event])

    def _append(self, events: list[dict[str, Any]]) -> None:
        folder = self._path.parent
        if not folder.is_dir():
            folder.mkdir(parents=True)
            (folder / ".gitignore").write_text("*\n", encoding="utf-8")
        with open(self._path, "a", encoding="utf-8", opener=_private) as journal:
            journal.writelines(json.dumps(event, ensure_ascii=False) + "\n" for event in events)
            size = journal.tell()
        if size > MAX_BYTES:
            lines = self._path.read_text(encoding="utf-8").splitlines(keepends=True)
            atomic_write(self._path, "".join(lines[len(lines) // 2 :]))

    def read(self) -> list[dict[str, Any]]:
        try:
            lines = self._path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            return []
        events = []
        for line in lines:
            with contextlib.suppress(ValueError):  # une ligne coupée par un arrêt brutal ne cache pas les autres
                event = json.loads(line)
                if isinstance(event, dict) and event.get("type") in _KEPT_EVENTS:
                    events.append(event)
        return events

    def forget(self) -> None:
        """La personne commence une nouvelle conversation : la précédente s'efface du poste."""
        self._text = []
        with contextlib.suppress(OSError):
            self._path.unlink(missing_ok=True)


def _agent_text(text: str) -> dict[str, Any]:
    chunk = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}
    return {"type": "update", "update": chunk}


def _private(path: str, flags: int) -> int:
    return os.open(path, flags, 0o600)
