"""La recherche rend des souvenirs : les copies du journal des tâches ne sont plus indexées, et s'en vont."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from typer.testing import CliRunner

from grimoire.cli.app import app
from grimoire.core.config import GrimoireConfig
from grimoire.evidence.schemas import EvidenceItem, EvidenceKind, EvidenceProfile
from grimoire.evidence.service import EvidenceService
from grimoire.memory.backends.base import MemoryBackend
from grimoire.memory.backends.lexical import LexicalMemoryBackend
from grimoire.memory.backends.local import LocalMemoryBackend
from grimoire.memory.manager import MemoryManager
from grimoire.memory.projections import (
    build_task_vector_entries,
    sync_task_vector_projection,
    vector_projection_verify,
)
from grimoire.memory.supersession import INCLUDE_ALL
from grimoire.missions.ledger import MissionLedger

_QUERY = "comment publier une version"
_MEMORIES = (
    "Pour publier une version, on passe par make release depuis main.",
    "On ne publie jamais une version un vendredi soir.",
    "Publier une version exige le changelog assemblé.",
)


def _copy(manager: MemoryManager, entry_id: str, text: str, group: str = "task_memory", **extra: Any) -> None:
    """Une projection telle que les versions précédentes l'écrivaient."""
    manager.upsert(
        entry_id,
        text,
        user_id="system",
        tags=("projection",),
        metadata={"projection_group": group, "source_kind": "projection", "content_hash": "sha256-x", **extra},
        content_origin="derived",
    )


def _ledger(root: Path, events: int = 0) -> MissionLedger:
    ledger = MissionLedger(root / "ledger")
    mission = ledger.create_mission("Livrer", origin="user")
    task = ledger.create_task(mission.id, "Préparer la livraison", acceptance=("livré",))
    for index in range(events):
        ledger.append_event("task.noted", task.id, "task", "agent", {"note": f"{_QUERY} {index}"})
    return ledger


def _ids(manager: MemoryManager) -> set[str]:
    return {entry.id for entry in manager.get_all(**INCLUDE_ALL)}


def test_only_missions_tasks_and_incidents_are_searchable(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path, events=3)
    task = ledger.list_tasks()[0]
    ledger.open_incident(task.mission_id, task.id, kind="ci", summary="CI rouge")
    evidence = EvidenceService(tmp_path / "evidence")
    item = EvidenceItem.from_text("ev-1", EvidenceKind.TEST, "livré", summary="livré")
    pack = evidence.create_pack(task.id, EvidenceProfile.LIGHT, [item], acceptance=task.acceptance)
    evidence.verify(pack, acceptance=task.acceptance)

    entries = build_task_vector_entries(ledger, evidence=evidence)

    assert {e["metadata"]["projection_kind"] for e in entries} == {"mission", "task", "incident"}


def test_search_returns_memories_once_the_copies_are_gone(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path, events=200)
    graph = MagicMock()
    companion = LexicalMemoryBackend(tmp_path / "companion.db")
    manager = MemoryManager(
        LocalMemoryBackend(tmp_path / "memory.json"),
        lexical_companion=companion,
        memory_graph=graph,
        project_root=tmp_path,
    )
    memories = {manager.remember("decisions", "cli", text).id for text in _MEMORIES}
    events = ledger.list_events()
    for event in events:
        _copy(manager, f"ledger-event:{event.id}", f"Ledger event {event.id}: {_QUERY} {event.payload}")
    _copy(manager, "evidence-pack:EP-1", f"Evidence pack {_QUERY}")
    _copy(manager, "verdict:V-1", f"Verification verdict {_QUERY}")
    assert not {e.id for e in manager.hybrid_search(_QUERY, limit=3)} & memories

    before = vector_projection_verify(manager, build_task_vector_entries(ledger), groups={"task_memory"})
    stats = sync_task_vector_projection(manager, ledger=ledger)
    after = vector_projection_verify(manager, build_task_vector_entries(ledger), groups={"task_memory"})

    assert before["extra"]
    assert stats["removed"] == len(events) + 2
    assert after["ok"] is True
    assert after["extra"] == []
    assert {e.id for e in manager.hybrid_search(_QUERY, limit=3)} == memories
    assert not [e for e in companion.get_all() if e.id.startswith(("ledger-event:", "verdict:"))]
    deleted = {call.args[0] for call in graph.delete_memory.call_args_list}
    assert len(deleted) == len(events) + 2
    assert not [c for c in graph.method_calls if "ledger_event" in c[0] or "purge" in c[0]]
    assert sync_task_vector_projection(manager, ledger=ledger)["removed"] == 0


def test_only_the_copies_this_command_wrote_are_removed(tmp_path: Path) -> None:
    manager = MemoryManager(LocalMemoryBackend(tmp_path / "memory.json"), project_name="moi")
    manager.upsert("ledger-event:souvenir", "un souvenir dont l'id ressemble à une copie")
    manager.upsert("verdict:sans-source", "sans source_kind", metadata={"projection_group": "task_memory"})
    _copy(manager, "code:src/app.py", "fiche de code", group="code")
    _copy(manager, "docs:README.md", "fiche de doc", group="docs")
    _copy(manager, "verdict:voisin", "copie d'un autre projet", project_name="voisin")

    stats = sync_task_vector_projection(manager, ledger=MissionLedger(tmp_path / "ledger"))

    assert stats["removed"] == 0
    assert _ids(manager) == {
        "ledger-event:souvenir", "verdict:sans-source", "code:src/app.py", "docs:README.md", "verdict:voisin",
    }


class _NoDelete(LocalMemoryBackend):
    def delete(self, entry_id: str) -> bool:
        return MemoryBackend.delete(self, entry_id)


def test_a_backend_without_delete_still_syncs(tmp_path: Path) -> None:
    manager = MemoryManager.from_backend(_NoDelete(tmp_path / "memory.json"))
    _copy(manager, "verdict:V-1", "vieille copie")

    stats = sync_task_vector_projection(manager, ledger=_ledger(tmp_path))

    assert stats["removed"] == 0
    assert stats["upserted"] == 2
    assert "verdict:V-1" in _ids(manager)


def test_the_command_says_how_many_copies_it_removed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = CliRunner()
    assert runner.invoke(app, ["-y", "init", str(tmp_path), "--backend", "local"]).exit_code == 0
    monkeypatch.chdir(tmp_path)
    manager = MemoryManager.from_config(GrimoireConfig.find_and_load(tmp_path), project_root=tmp_path)
    _copy(manager, "verdict:V-1", "vieille copie")

    result = runner.invoke(app, ["memory", "vector", "sync-tasks"])

    assert result.exit_code == 0, result.output
    assert "Removed        : 1" in result.output
