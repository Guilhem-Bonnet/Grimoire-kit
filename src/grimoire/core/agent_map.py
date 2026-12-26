"""La liste des agents installés, que Grimoire écrit dans la fiche de sa persona d'entrée.

``grimoire up`` la régénère entre ``<agents>`` et ``</agents>``. Elle change dès qu'une personne ajoute un agent : comparer
deux fiches demande donc de la laisser de côté, sinon un ajout passerait pour un changement de Grimoire.
"""

from __future__ import annotations

import re

__all__ = ["with_agent_map", "without_agent_map"]

_MAP = re.compile(r"(<agents>\r?\n).*?(\r?\n[ \t]*</agents>)", re.DOTALL)


def without_agent_map(text: str) -> str:
    """*text* sans les lignes de la liste ; un texte qui n'en a pas ressort tel quel."""
    return _MAP.sub(r"\1\2", text)


def with_agent_map(text: str, rows: str) -> str:
    """*text* avec *rows* pour seule liste."""
    return _MAP.sub(lambda block: f"{block[1]}{rows}{block[2]}", text, count=1)
