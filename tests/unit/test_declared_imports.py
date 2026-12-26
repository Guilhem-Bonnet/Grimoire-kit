"""Le kit n'importe d'office que ce qu'une installation simple apporte.

``grimoire update`` plantait (``No module named 'packaging'``) pour toute personne ayant installé le kit sans extra,
et la carte 3D du cockpit coupait la connexion (``numpy``). La suite était verte : elle tourne avec tous les extras.
"""

from __future__ import annotations

import ast
import re
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "src" / "grimoire"

#: Importés dans une fonction, quand on s'en sert : paquet → extra qui l'apporte.
OPTIONAL = {
    "faster_whisper": "ecoute", "huggingface_hub": "ecoute", "neo4j": "neo4j", "numpy": "carte", "pocket_tts": "voice",
    "qdrant_client": "qdrant", "qwen_tts": "voice-qwen", "torch": "voice",
}
_NOT_THIRD_PARTY = {*sys.stdlib_module_names, "grimoire"}


def _names(node: ast.stmt) -> list[str]:
    """Les modules que cette ligne importe, ``x = importlib.import_module("y")`` compris."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom):
        return [node.module] if node.level == 0 and node.module else []
    call = getattr(node, "value", None)
    if isinstance(call, ast.Call) and getattr(call.func, "attr", "") == "import_module" and call.args:
        return [str(call.args[0].value)] if isinstance(call.args[0], ast.Constant) else []
    return []


def _is_fallback(handler: ast.ExceptHandler) -> bool:
    """Attrape l'import raté pour s'en passer ou dire quoi installer ; un ``raise`` nu ne fait ni l'un ni l'autre."""
    caught = ast.unparse(handler.type) if handler.type else "Exception"
    last = handler.body[-1]
    bare = isinstance(last, ast.Raise) and last.exc is None
    return bool(re.search(r"\b(ImportError|ModuleNotFoundError|Exception)\b", caught)) and not bare


def _imported(tree: ast.Module) -> tuple[set[str], set[str]]:
    """Paquets tiers importés sans repli : à la lecture du module, puis seulement dans une fonction."""
    at_once: set[str] = set()
    later: set[str] = set()

    def visit(nodes: list[ast.stmt], found: set[str], guarded: bool) -> None:
        for node in nodes:
            if not guarded:
                found.update({name.split(".")[0] for name in _names(node)} - _NOT_THIRD_PARTY)
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                visit(node.body, later, False)  # le corps attend qu'on l'appelle, hors du `try` qui l'entoure
                continue
            safe = isinstance(node, ast.Try) and any(map(_is_fallback, node.handlers))
            safe = safe or (isinstance(node, ast.If) and ast.unparse(node.test) in ("TYPE_CHECKING", "typing.TYPE_CHECKING"))
            visit(getattr(node, "body", []), found, guarded or safe)
            for block in (node, *getattr(node, "handlers", []), *getattr(node, "cases", [])):
                rest = [*getattr(block, "orelse", []), *getattr(block, "finalbody", [])]
                visit(rest if block is node else block.body, found, guarded)

    visit(tree.body, at_once, False)
    return at_once, later


def test_a_plain_install_can_import_every_module() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    # Une dépendance à marqueur (`; sys_platform…`) manque sur certaines machines : elle n'est pas acquise.
    always = [spec for spec in project["dependencies"] if ";" not in spec]
    core = {re.split(r"[^A-Za-z0-9_-]", spec, maxsplit=1)[0].replace("-", "_") for spec in always}
    missing = []
    for path in sorted(PACKAGE.rglob("*.py")):
        if path.is_relative_to(PACKAGE / "data"):
            continue
        at_once, later = _imported(ast.parse(path.read_text(encoding="utf-8")))
        allowed = core | ({"mcp"} if path.is_relative_to(PACKAGE / "mcp") else set())  # le serveur MCP lui-même
        missing += [
            f"{path.relative_to(ROOT).as_posix()} : {name}"
            for name in (at_once - allowed) | (later - allowed - set(OPTIONAL))
        ]

    assert not missing, f"paquets absents d'une installation simple (à déclarer, ou à importer avec un repli) : {missing}"
    assert set(OPTIONAL.values()) <= set(project["optional-dependencies"])


@pytest.mark.parametrize(
    ("code", "seen"),
    [
        ("import requests", True),
        ("class A:\n    import requests", True),
        ("try:\n    import requests\nexcept ImportError:\n    requests = None", False),
        ("try:\n    import requests\nexcept ImportError as e:\n    raise ValueError('installe-le') from e", False),
        ("try:\n    import requests\nexcept ImportError:\n    raise", True),
        ("try:\n    import requests\nfinally:\n    pass", True),
        ("try:\n    import requests\nexcept OSError:\n    pass", True),
        ("try:\n    import json\nexcept ImportError:\n    import requests", True),
        ("try:\n    def f():\n        import requests\nexcept ImportError:\n    pass", True),
        ("if TYPE_CHECKING:\n    import requests", False),
        ("if TYPE_CHECKING:\n    pass\nelse:\n    import requests", True),
        ("if not TYPE_CHECKING:\n    import requests", True),
        ("importlib.import_module('requests')", True),
    ],
)
def test_the_guard_sees_an_import_without_a_fallback(code: str, seen: bool) -> None:
    at_once, later = _imported(ast.parse(code))
    assert (at_once | later == {"requests"}) is seen
