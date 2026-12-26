"""La liste des agents installés, que Grimoire écrit dans la fiche de sa persona d'entrée.

``grimoire up`` la régénère entre ``<agents>`` et ``</agents>``. Elle change dès qu'une personne ajoute un agent : comparer
deux fiches demande donc de la laisser de côté, sinon un ajout passerait pour un changement de Grimoire.
"""

from __future__ import annotations

import re

__all__ = ["follow_agent_map", "with_agent_map", "without_agent_map"]

_MAP = re.compile(r"(<agents>\r?\n).*?(\r?\n[ \t]*</agents>)", re.DOTALL)
#: Une ligne complète de la liste ; une fiche écrite sur plusieurs lignes par une personne n'en est pas une.
_ROW = re.compile(r'''\s*<agent\s+tag="([\w-]+)".*(?:/>|</agent>)\s*''')


def without_agent_map(text: str) -> str:
    """*text* sans les lignes de la liste ; un texte qui n'en a pas ressort tel quel."""
    return _MAP.sub(r"\1\2", text)


def with_agent_map(text: str, rows: str) -> str:
    """*text* avec *rows* pour seule liste."""
    return _MAP.sub(lambda block: f"{block[1]}{rows}{block[2]}", text, count=1)


def _rows(text: str) -> dict[str, str]:
    """Les lignes de la liste, par nom d'agent."""
    return {row[1]: line for line in text.splitlines() if (row := _ROW.fullmatch(line))}


def follow_agent_map(text: str, before: str, after: str) -> str:
    """*text*, une copie de la fiche *before*, quand la liste de celle-ci devient celle de *after*.

    Les agents partis en sortent, les agents arrivés y entrent ; les lignes que la personne a récrites restent.
    """
    was, now = _rows(before), _rows(after)

    def renew(block: re.Match[str]) -> str:
        newline = "\r\n" if block[1].endswith("\r\n") else "\n"
        listed = block[0][len(block[1]) : -len(block[2])]
        gone = [line for tag, line in _rows(listed).items() if tag in was.keys() - now.keys()]
        kept = [line for line in listed.splitlines() if line not in gone]
        kept += [now[tag] for tag in now if tag not in was and tag not in _rows(listed)]
        return f"{block[1]}{newline.join(kept)}{block[2]}"

    return _MAP.sub(renew, text, count=1)
