"""La liste des agents installés, que Grimoire écrit dans la fiche de sa persona d'entrée.

``grimoire up`` la régénère entre ``<agents>`` et ``</agents>``. Elle change dès qu'une personne ajoute un agent : comparer
deux fiches demande donc de la laisser de côté, sinon un ajout passerait pour un changement de Grimoire.
"""

from __future__ import annotations

import re

__all__ = ["follow_agent_map", "with_agent_map", "without_agent_map"]

_MAP = re.compile(r"(<agents>[ \t]*\r?\n)(.*?)([ \t]*</agents>)", re.DOTALL)
_ENTRY = re.compile(r'\s*<agent\s+tag="([\w-]+)"')


def without_agent_map(text: str) -> str:
    """*text* sans les lignes de la liste ; un texte qui n'en a pas ressort tel quel."""
    return _MAP.sub(r"\1\3", text)


def _newline(block: re.Match[str]) -> str:
    return "\r\n" if block[1].endswith("\r\n") else "\n"


def with_agent_map(text: str, rows: str) -> str:
    """*text* avec *rows* pour seule liste."""
    return _MAP.sub(lambda block: f"{block[1]}{rows}{_newline(block)}{block[3]}", text, count=1)


def _entries(listed: str) -> list[tuple[str, str]]:
    """La liste découpée : ``(nom, lignes)`` par agent, même écrit sur plusieurs lignes ; ``("", ligne)`` pour le reste."""
    entries: list[tuple[str, str]] = []
    tag = ""
    for line in listed.splitlines(keepends=True):
        starts = _ENTRY.match(line)
        if tag and not starts:
            entries[-1] = (tag, entries[-1][1] + line)
        else:
            tag = starts[1] if starts else ""
            entries.append((tag, line))
        if line.rstrip().endswith(("/>", "</agent>")):
            tag = ""
    return entries


def _rows(text: str) -> dict[str, str]:
    """Les agents de la liste de *text*, chacun avec ses lignes."""
    block = _MAP.search(text)
    return {tag: lines for tag, lines in _entries(block[2]) if tag} if block else {}


def follow_agent_map(text: str, before: str, after: str) -> str:
    """*text*, une copie de la fiche *before*, quand la liste de celle-ci devient celle de *after*.

    Les agents partis en sortent, les agents arrivés y entrent. Une ligne que la personne a récrite ou retirée le reste.
    """
    was, now = _rows(before), _rows(after)
    if was == now:
        return text

    def renew(block: re.Match[str]) -> str:
        listed = _entries(block[2])
        lines = [
            now[tag] if tag in was and mine.strip() == was[tag].strip() else mine
            for tag, mine in listed
            if tag in now or tag not in was
        ]
        lines += [now[tag] for tag in now if tag not in was and tag not in dict(listed)]
        return "".join((block[1], *(line.rstrip("\r\n") + _newline(block) for line in lines), block[3]))

    return _MAP.sub(renew, text, count=1)
