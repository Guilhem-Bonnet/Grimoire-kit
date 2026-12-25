"""« Remplace ou complète ? » : à l'écriture, le souvenir proche déjà là est nommé."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from grimoire.cli.app import app
from grimoire.memory.backends.lexical import LexicalMemoryBackend
from grimoire.memory.backends.local import LocalMemoryBackend
from grimoire.memory.manager import MemoryManager
from grimoire.memory.supersession import resembles, similar_memories

runner = CliRunner()

_README = "On garde SQLite tant que le volume tient"

# (ancien, nouveau, proche attendu) : ce sur quoi le seuil a été réglé.
_PAIRS = [
    (_README, "On passe à PostgreSQL, SQLite ne tient plus le volume", True),
    ("Les releases partent de la branche main le mardi", "Les releases partent de la branche main le jeudi", True),
    ("L'API répond en JSON sur le port 8080", "L'API répond en JSON sur le port 9000 désormais", True),
    ("Les tests tournent avec pytest et ruff", "Les tests tournent avec pytest, ruff et mypy", True),
    ("We keep SQLite while the volume allows it", "We drop SQLite, the volume no longer allows it", True),
    ("Le cache Redis expire après une heure", "Le cache Redis expire après dix minutes", True),
    (_README, "Le volume des logs sature le disque", False),
    ("Les releases partent de la branche main le mardi", "La branche de travail porte le nom du ticket", False),
    ("L'API répond en JSON sur le port 8080", "Le worker écrit ses traces en JSON", False),
    ("Les tests tournent avec pytest et ruff", "La documentation se construit avec mkdocs", False),
    ("Le cache Redis expire après une heure", "Redis sert aussi de file pour les tâches de nuit", False),
    ("SQLite tient", "SQLite tient", False),  # moins de trois mots utiles
]


@pytest.mark.parametrize(("old", "new", "close"), _PAIRS)
def test_threshold_on_written_pairs(old: str, new: str, close: bool) -> None:
    assert resembles(old, new) is close


def _manager(tmp_path: Path) -> MemoryManager:
    return MemoryManager(
        LocalMemoryBackend(tmp_path / "memory.json"),
        lexical_companion=LexicalMemoryBackend(tmp_path / "companion.db"),
        project_root=tmp_path,
        project_name="moi",
    )


def _reads(tmp_path: Path) -> int:
    log = tmp_path / "_grimoire-output" / "memory-reads.jsonl"
    return len(log.read_text(encoding="utf-8").splitlines()) if log.is_file() else 0


_NEW = "On garde SQLite tant que le volume tient, vérifié en mars"


def test_two_live_memories_at_most_and_nothing_else(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    old = [manager.remember("decisions", "dev", f"{_README} {suffix}").id for suffix in ("ici", "là", "encore")]
    dead = manager.remember("decisions", "dev", f"{_README} avant")
    manager.backend.update(dead.id, metadata={**dead.metadata, "retracted": {"at": "2026-01-01"}})
    for entry_id, extra in (("task:1", {"source_kind": "projection"}), ("docs:a", {"projection_group": "docs"})):
        manager.upsert(entry_id, _NEW, metadata=extra, content_origin="derived")
    manager.upsert("voisin", _NEW, metadata={"project_name": "voisin"})
    written = manager.remember("shared-context", "cli", _NEW)

    similar = similar_memories(manager, written)

    assert len(similar) == 2
    assert {item["id"] for item in similar} <= set(old)
    assert _reads(tmp_path) == 0
    manager.hybrid_search(_NEW)
    assert _reads(tmp_path) == 1  # témoin : une lecture servie, elle, est journalisée


def test_the_same_memory_written_again_is_not_flagged(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    manager.store(_NEW)

    assert similar_memories(manager, manager.store(_NEW)) == []
    assert similar_memories(manager, manager.remember("shared-context", "cli", _NEW))  # autre auteur


def test_a_failing_search_says_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manager = _manager(tmp_path)
    written = manager.remember("shared-context", "cli", _NEW)

    def _boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("backend injoignable")

    monkeypatch.setattr(manager, "hybrid_search", _boom)

    assert similar_memories(manager, written) == []
    assert manager.journal_reads is True


def test_remember_and_the_mcp_tool_name_the_close_memory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("mcp")
    from grimoire.mcp.server import grimoire_memory_store

    assert runner.invoke(app, ["-y", "init", str(tmp_path), "--backend", "local"]).exit_code == 0
    monkeypatch.chdir(tmp_path)
    first = runner.invoke(app, ["-o", "json", "memory", "remember", _README])
    assert json.loads(first.output)["similar"] == []
    old_id = json.loads(first.output)["id"]
    again = runner.invoke(app, ["memory", "remember", _README])
    assert "Proche" not in again.output

    text = runner.invoke(app, ["memory", "remember", _NEW])
    payload = json.loads(runner.invoke(app, ["-o", "json", "memory", "remember", _NEW]).output)

    assert f"Proche d'un souvenir déjà là : « {_README} »" in text.output
    assert f"grimoire memory supersede {old_id} {payload['id']}" in text.output
    assert payload["similar"] == [{"id": old_id, "text": _README}]

    close = json.loads(grimoire_memory_store(_NEW, project_path=str(tmp_path)))
    assert old_id in {item["id"] for item in close["similar"]}
    assert "grimoire_memory_supersede" in close["similar_hint"]
    alone = grimoire_memory_store("La documentation se construit avec mkdocs", project_path=str(tmp_path))
    assert "similar" not in json.loads(alone)
    twice = grimoire_memory_store("La documentation se construit avec mkdocs", project_path=str(tmp_path))
    assert "similar" not in json.loads(twice)
