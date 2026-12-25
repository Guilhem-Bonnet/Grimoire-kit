"""Le cockpit parle avec des mots courants : aucun mot de spécialiste dans ce que la page affiche.

Pas de liste d'exceptions : si une phrase en a besoin, on la reformule. Seules les chaînes affichables comptent —
ni les commentaires, ni les noms de champs lus par du code (``msg.tick``), ni les identifiants d'un seul mot.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from html.parser import HTMLParser
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2] / "web" / "workspace"
FORBIDDEN = re.compile(r"\btick|disjoncteur|réservoir|famine|ledger|enrôl|admission", re.IGNORECASE)
#: Une chaîne affichable : deux mots, ou un mot qui commence par une majuscule.
PROSE = re.compile(r"[a-zà-ü]{2,}[’' ]+[a-zà-ü«]|[A-ZÀ-Ü][a-zà-ü]{2,}")
#: Ce qui précède une barre oblique quand elle ouvre une expression régulière, pas une division.
BEFORE_REGEX = "(,=:[!&|?{};+-*%<>~^"


def _strings(source: str) -> Iterator[tuple[int, str]]:
    """Les littéraux d'un module JS : ``(position, texte)``, les ``${…}`` retirés des gabarits et relus à part."""
    i, size, last = 0, len(source), ""
    while i < size:
        char = source[i]
        if source.startswith("//", i):
            i = source.find("\n", i) % (size + 1)
            continue
        if source.startswith("/*", i):
            end = source.find("*/", i + 2)
            i = size if end < 0 else end + 2
            continue
        if char in "'\"":
            end = i + 1
            while end < size and source[end] not in (char, "\n"):
                end += 2 if source[end] == "\\" else 1
            yield i, source[i + 1 : end]
            i, last = end + 1, "a"
            continue
        if char == "`":
            text, end = [], i + 1
            while end < size and source[end] != "`":
                if source.startswith("${", end):
                    depth, start = 1, end + 2
                    end = start
                    while end < size and depth:
                        depth += {"{": 1, "}": -1}.get(source[end], 0)
                        end += 1
                    for position, inner in _strings(source[start : end - 1]):
                        yield start + position, inner
                    text.append(" ")
                    continue
                step = 2 if source[end] == "\\" else 1
                text.append(source[end : end + step])
                end += step
            yield i, "".join(text)
            i, last = end + 1, "a"
            continue
        if char == "/" and (not last or last in BEFORE_REGEX):
            end, in_class = i + 1, False
            while end < size and source[end] != "\n":
                if source[end] == "\\":
                    end += 2
                    continue
                in_class = (in_class or source[end] == "[") and source[end] != "]"
                if source[end] == "/" and not in_class:
                    break
                end += 1
            i, last = end + 1, "a"
            continue
        if not char.isspace():
            last = char
        i += 1


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.found: list[tuple[int, str]] = []

    def handle_data(self, data: str) -> None:
        self.found.append((self.getpos()[0], data))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for name, value in attrs:
            if name in ("title", "aria-label", "placeholder", "alt") and value:
                self.found.append((self.getpos()[0], value))


def _displayed() -> Iterator[tuple[str, int, str]]:
    for path in sorted(WORKSPACE.rglob("*.js")):
        if "vendor" in path.parts:
            continue
        source = path.read_text(encoding="utf-8")
        for position, text in _strings(source):
            yield path.relative_to(WORKSPACE).as_posix(), source.count("\n", 0, position) + 1, " ".join(text.split())
    for path in sorted(WORKSPACE.rglob("*.html")):
        parser = _Text()
        parser.feed(path.read_text(encoding="utf-8"))
        for line, text in parser.found:
            yield path.relative_to(WORKSPACE).as_posix(), line, " ".join(text.split())


def test_l_extraction_voit_les_chaines_et_ignore_le_code() -> None:
    sample = "// le tick\nconst a = `Affinage ${msg.tick}/${n ? 'du disjoncteur' : ''}`; const r = /'/g;\n"
    found = [text for _, text in _strings(sample)]
    assert any("disjoncteur" in text for text in found)
    assert not any("tick" in text for text in found)


def test_aucun_mot_de_specialiste_a_l_ecran() -> None:
    offenders = [
        f"{path}:{line} « {text[:110]} »"
        for path, line, text in _displayed()
        if PROSE.search(text) and FORBIDDEN.search(text)
    ]
    assert not offenders, "mots de spécialiste affichés :\n" + "\n".join(offenders)
