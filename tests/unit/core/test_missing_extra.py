"""Le conseil d'installation d'un complément suit la façon dont Grimoire a été installé."""

from __future__ import annotations

import ast
import builtins
import importlib
import os
from pathlib import Path
from typing import Any

import pytest

from grimoire.cli import updater
from grimoire.core.missing_extra import missing_extra

SRC = Path(__file__).parents[3] / "src" / "grimoire"

#: Le serveur MCP a son propre remède dans ``doctor`` ; l'autre s'écrit dans un fichier de CI, où ``pip`` est le bon outil.
ALLOWED = {"mcp/server.py", "hosts/emitters/copilot_setup.py", "tools/memory_link.py"}


#: L'invite de commandes de Windows ne connaît que les guillemets doubles.
QUOTED = '"grimoire-kit[neo4j]"' if os.name == "nt" else "'grimoire-kit[neo4j]'"


@pytest.mark.parametrize(
    ("manager", "expected"),
    [
        (("pipx", "/u/pipx"), f"pipx install --force {QUOTED}"),
        (("uv", None), f"uv tool install --force {QUOTED}"),
    ],
    ids=["pipx", "uv"],
)
def test_the_command_follows_the_installation(
    monkeypatch: pytest.MonkeyPatch, manager: tuple[str, str | None], expected: str
) -> None:
    from grimoire.tools import install_trust

    monkeypatch.setattr(updater, "_detect_manager", lambda: manager)
    monkeypatch.setattr(install_trust, "installed_extras", list)
    assert missing_extra("neo4j", "neo4j") == f"Il manque neo4j. Pour l'ajouter : {expected}"


@pytest.mark.parametrize(
    ("module", "function", "package"),
    [
        ("grimoire.memory.backends.qdrant", "_require_qdrant", "qdrant_client"),
        ("grimoire.memory.backends.mempalace", "_require_chromadb", "chromadb"),
        ("grimoire.memory.backends.tantivy_local", "_require_tantivy", "tantivy"),
    ],
)
def test_a_missing_package_says_how_to_add_it(
    monkeypatch: pytest.MonkeyPatch, module: str, function: str, package: str
) -> None:
    require = getattr(importlib.import_module(module), function)
    real = builtins.__import__

    def without(name: str, *args: Any, **kwargs: Any) -> Any:
        if name.split(".")[0] == package:
            raise ImportError(name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", without)
    with pytest.raises(ImportError, match=r"Il manque .* Pour l'ajouter : .*grimoire-kit"):
        require()


def test_no_other_message_advises_a_bare_pip() -> None:
    """``pip install`` échoue ou vise un autre environnement quand l'outil vient de ``pipx`` ou de ``uv tool``."""
    found = []
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docstrings = {
            id(node.body[0].value)
            for node in ast.walk(tree)
            if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
            and node.body and isinstance(node.body[0], ast.Expr)
        }
        texts = [
            node.value for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings
        ]
        if any("pip install" in text and "grimoire-kit" in text for text in texts):
            found.append(path.relative_to(SRC).as_posix())
    assert set(found) <= ALLOWED, sorted(set(found) - ALLOWED)
