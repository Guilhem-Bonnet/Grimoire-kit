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

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "src" / "grimoire"

#: Importés dans une fonction, quand on s'en sert : paquet → extra qui l'apporte.
OPTIONAL = {
    "faster_whisper": "voice", "huggingface_hub": "voice", "neo4j": "neo4j", "numpy": "carte", "pocket_tts": "voice",
    "qdrant_client": "qdrant", "qwen_tts": "voice-qwen", "torch": "voice",
}


def _imported(tree: ast.Module) -> tuple[set[str], set[str]]:
    """Paquets tiers importés sans repli : à la lecture du module, puis seulement dans une fonction."""
    guarded: set[ast.AST] = set()
    inner: set[ast.AST] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Try) or (isinstance(node, ast.If) and "TYPE_CHECKING" in ast.unparse(node.test)):
            guarded.update(ast.walk(node))
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            inner.update(ast.walk(node))
    at_once: set[str] = set()
    later: set[str] = set()
    for node in ast.walk(tree):
        if node in guarded:
            continue
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        else:
            continue
        third = {name.split(".")[0] for name in names} - set(sys.stdlib_module_names) - {"grimoire"}
        (later if node in inner else at_once).update(third)
    return at_once, later


def test_a_plain_install_can_import_every_module() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    core = {re.split(r"[^A-Za-z0-9_-]", spec, maxsplit=1)[0].replace("-", "_") for spec in project["dependencies"]}
    missing = []
    for path in sorted(PACKAGE.rglob("*.py")):
        if path.is_relative_to(PACKAGE / "data"):
            continue
        at_once, later = _imported(ast.parse(path.read_text(encoding="utf-8")))
        missing += [f"{path.relative_to(ROOT).as_posix()} : {name}" for name in (at_once - core) | (later - core - set(OPTIONAL))]

    assert not missing, f"paquets absents d'une installation simple (à déclarer, ou à importer avec un repli) : {missing}"
    assert set(OPTIONAL.values()) <= set(project["optional-dependencies"])
