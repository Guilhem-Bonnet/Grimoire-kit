"""Un projet installé par un test dans un vrai processus choisit sa mémoire.

Sans ``--backend``, ``init -y`` prend celle de la machine : il démarre Weaviate, Neo4j et Redis si Docker répond (la CI
y perdait des minutes et des chargements de page), et crée des classes dans le vrai Weaviate de qui lance les tests.
Dans le processus des tests, ``conftest._default_no_docker_daemon`` s'en charge ; un sous-processus lui échappe.
"""

from __future__ import annotations

import ast
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]


def _words(node: ast.AST) -> set[str]:
    args = node.elts if isinstance(node, ast.List) else node.args if isinstance(node, ast.Call) else []
    return {arg.value for arg in args if isinstance(arg, ast.Constant) and isinstance(arg.value, str)}


def _undecided(source: str, *, everywhere: bool) -> list[int]:
    """Les lignes d'un ``init -y`` sans mémoire choisie ; hors *everywhere*, seulement ceux d'un sous-processus."""
    wanted = {"init", "-y"} if everywhere else {"-m", "grimoire", "init", "-y"}
    calls = ((node, _words(node)) for node in ast.walk(ast.parse(source)))
    return [node.lineno for node, words in calls if wanted <= words and "--backend" not in words]


def test_every_project_of_a_real_process_picks_its_memory() -> None:
    found = {
        path.relative_to(TESTS).as_posix(): lines
        for path in sorted(TESTS.rglob("*.py"))
        if (lines := _undecided(path.read_text(encoding="utf-8"), everywhere=path.parent.name == "e2e"))
        and path != Path(__file__).resolve()
    }
    assert found == {}, "ajoute « --backend local » (ou la mémoire que le test vise) à ces appels de `grimoire init -y`"


def test_the_guard_sees_an_undecided_project() -> None:
    process = 'run(["-m", "grimoire", "init", ".", "-y"])'
    assert _undecided(process, everywhere=False) == [1]
    assert _undecided('invoke(app, ["init", "-y"])', everywhere=False) == []
    assert _undecided('_grimoire(root, "init", "-y")', everywhere=True) == [1]
    assert _undecided('run(["-m", "grimoire", "init", "-y", "--backend", "local"])', everywhere=True) == []
