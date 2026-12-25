"""L'heure UTC en texte, telle que le kit l'écrit dans ses journaux."""

from __future__ import annotations

from datetime import UTC, datetime


def now_iso() -> str:
    """Maintenant en ISO 8601, à la microseconde."""
    return datetime.now(UTC).isoformat()


def now_iso_seconds() -> str:
    """Maintenant en ISO 8601, à la seconde."""
    return datetime.now(UTC).isoformat(timespec="seconds")
