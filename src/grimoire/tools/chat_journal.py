"""La conversation du chat, gardée sur le poste : rouvrir le cockpit la montre sans relancer aucun agent.

Elle vit dans le dossier du cockpit de la personne, jamais dans le dépôt : un dépôt cloné ne peut ni fournir une fausse
conversation, ni faire écrire ailleurs par un lien. Un dossier par projet, lisible par la seule personne : le fil, borné
(au-delà, le début s'efface), et la session de l'agent à reprendre. Le fil ne garde que ce qu'on relit — messages, outils,
résultats —, jamais une demande en attente ni un état passager. C'est un confort : illisible ou impossible à écrire, le
chat fonctionne sans lui.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from grimoire.core.fsio import atomic_write
from grimoire.tools.project_registry import registry_home, slugify

__all__ = ["ChatJournal"]

#: Au-delà de cette taille, seule la seconde moitié du journal est gardée.
MAX_BYTES = 2_000_000

#: ``turn_started`` porte le jeton du message parlé : sans lui, la page relue montrerait sa balise au lieu de la masquer.
_KEPT_EVENTS = frozenset({"user", "turn_started", "update", "error", "notice", "turn_ended", "permission_resolved"})
_KEPT_UPDATES = frozenset({"tool_call", "tool_call_update", "plan", "usage_update"})


class ChatJournal:
    """Écrit les événements du fil au fur et à mesure et les rend à la réouverture."""

    def __init__(self, root: Path) -> None:
        real = root.resolve()
        key = hashlib.sha256(os.fsencode(real)).hexdigest()[:12]
        self._folder = registry_home() / "chat" / f"{slugify(real.name)[:60]}-{key}"
        self._thread = self._folder / "conversation.jsonl"
        self._session = self._folder / "session"
        self._text: list[str] = []
        self._forgotten = False

    # ── la session de l'agent ────────────────────────────────────────────

    @property
    def session(self) -> str:
        """L'identifiant de la session à reprendre ; vide s'il n'y en a pas."""
        try:
            return self._session.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            return ""

    @session.setter
    def session(self, session_id: str) -> None:
        with contextlib.suppress(OSError):
            self._write(self._session, "w", [session_id])

    # ── le fil ───────────────────────────────────────────────────────────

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
            size = self._write(self._thread, "a", [json.dumps(e, ensure_ascii=False) for e in (*spoken, event)])
            if size > MAX_BYTES:
                lines = self._thread.read_text(encoding="utf-8").splitlines(keepends=True)
                atomic_write(self._thread, "".join(lines[len(lines) // 2 :]))

    def _write(self, path: Path, mode: str, lines: list[str]) -> int:
        if self._forgotten:
            return 0
        self._folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        with open(path, mode, encoding="utf-8", opener=_private) as target:
            target.writelines(f"{line}\n" for line in lines)
            return target.tell()

    def read(self) -> list[dict[str, Any]]:
        try:
            lines = self._thread.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
        events = []
        for line in lines:
            with contextlib.suppress(ValueError):  # une ligne coupée par un arrêt brutal ne cache pas les autres
                event = json.loads(line)
                if isinstance(event, dict) and isinstance(event.get("type"), str) and event["type"] in _KEPT_EVENTS:
                    events.append(event)
        return events

    def forget(self) -> None:
        """La personne commence une nouvelle conversation : celle-ci s'efface du poste, et ne s'y réécrit plus."""
        self._forgotten = True
        for path in (self._thread, self._session):
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)


def _agent_text(text: str) -> dict[str, Any]:
    chunk = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}
    return {"type": "update", "update": chunk}


def _private(path: str, flags: int) -> int:
    return os.open(path, flags, 0o600)
