#!/usr/bin/env python3
"""Écrit les tableaux de ``docs/reference/configuration.md`` d'après ``grimoire.core.schema``.

Usage :
    python3 scripts/gen-config-reference.py            # réécrire la page
    python3 scripts/gen-config-reference.py --check    # échouer si elle n'est plus à jour
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from grimoire.core.schema import OPEN, Node, generate_schema, in_words  # noqa: E402

PAGE = ROOT / "docs" / "reference" / "configuration.md"
START = "<!-- réglages : début. Écrit par scripts/gen-config-reference.py, ne pas modifier à la main. -->"
END = "<!-- réglages : fin -->"


def _settings(node: Node, prefix: str = "") -> Iterator[tuple[str, Node, bool]]:
    """Chaque réglage d'une section : son nom (« repos[].path »), sa description, et s'il est obligatoire."""
    for key, child in node["properties"].items():
        name = f"{prefix}{key}"
        inner = child.get("items", child)
        if "properties" not in inner or isinstance(inner["type"], list):
            yield name, child, key in node.get("required", ())
            continue
        yield name, child, False
        yield from _settings(inner, f"{name}[]." if "items" in child else f"{name}.")


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def _default(node: Node, required: bool) -> str:
    if required:
        return "**obligatoire**"
    value = node.get("default")
    return "" if value in (None, "", []) else f"`{value if isinstance(value, str) else json.dumps(value)}`"


def _accepts(node: Node) -> str:
    choices = node.get("enum") or node.get("items", {}).get("enum") or (node["examples"] if node.get(OPEN) else ())
    if not choices:
        return in_words(node).removeprefix("un ").removeprefix("une ")
    said = ", ".join(f"`{choice}`" for choice in choices)
    return f"{'liste parmi ' if 'items' in node else ''}{said}{' ou autre chose' if node.get(OPEN) else ''}"


def tables() -> str:
    lines: list[str] = []
    alone: list[tuple[str, Node, bool]] = []
    for section, node in generate_schema()["properties"].items():
        if not node.get("properties"):
            alone.append((section, node, False))
            continue
        lines += [f"## `{section}`", "", node["description"], "", *_table(list(_settings(node))), ""]
    lines += ["## Les autres réglages", "", *_table(alone), ""]
    return "\n".join(lines)


def _table(rows: list[tuple[str, Node, bool]]) -> list[str]:
    head = ["| Réglage | Ce qu'il fait | Ce qu'il accepte | Par défaut |", "|---|---|---|---|"]
    return head + [
        f"| `{name}` | {_cell(node['description'])} | {_cell(_accepts(node))} | {_cell(_default(node, required))} |" for name, node, required in rows
    ]


def page(current: str) -> str:
    before, _, rest = current.partition(START)
    _, _, after = rest.partition(END)
    return f"{before}{START}\n\n{tables()}\n{END}{after}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Tableaux de la page des réglages.")
    parser.add_argument("--check", action="store_true", help="échouer si la page n'est plus à jour")
    current = PAGE.read_text(encoding="utf-8")
    wanted = page(current)
    if parser.parse_args().check:
        if current != wanted:
            print("docs/reference/configuration.md n'est plus à jour : lance python3 scripts/gen-config-reference.py", file=sys.stderr)
            return 1
        return 0
    PAGE.write_text(wanted, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
