"""Tests for ``grimoire memory`` CLI sub-commands."""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

# Les sous-modules de `memory` (shared, ops, projections, bundle...) sont chargés au premier appel de
# `memory ...` ; importés sous un `patch("grimoire.cli.cmd_memory._load_config_context")`, ils lieraient
# le double pour de bon et fausseraient tous les tests suivants du même processus.
import grimoire.cli.cmd_memory_lexical  # noqa: F401
from grimoire.cli.app import app
from grimoire.core.config import GrimoireConfig
from grimoire.core.exceptions import GrimoireMemoryError
from grimoire.memory.backends.base import BackendStatus, MemoryEntry
from grimoire.memory.migration import write_previous_backend_breadcrumb

runner = CliRunner()

# ── Fixtures ──────────────────────────────────────────────────────────────────


def _make_entry(
    id: str = "abc123",
    text: str = "Remember this fact",
    user_id: str = "global",
    tags: tuple[str, ...] = (),
    score: float = 0.0,
    created_at: str = "2026-03-15T10:00:00",
) -> MemoryEntry:
    return MemoryEntry(
        id=id, text=text, user_id=user_id, tags=tags,
        score=score, created_at=created_at,
    )


@pytest.fixture
def mock_manager():
    """Patch _load_manager to return a MagicMock MemoryManager."""
    mgr = MagicMock()
    mgr.health_check.return_value = BackendStatus(
        backend="local", healthy=True, entries=42,
        detail={"path": "/tmp/test.json"},
    )
    mgr.count.return_value = 42
    mgr.search.return_value = [
        _make_entry(id="e1", text="Hello world", score=0.95, tags=("greet",)),
        _make_entry(id="e2", text="Second memory", score=0.80),
    ]
    mgr.search_taxonomy.return_value = list(mgr.search.return_value)
    mgr.get_all.return_value = [
        _make_entry(id="e1", text="Hello world", tags=("greet",)),
        _make_entry(id="e2", text="Second memory"),
    ]
    mgr.get_all_filtered.return_value = list(mgr.get_all.return_value)
    mgr.recall.return_value = _make_entry(id="abc123", text="Important")
    mgr.delete.return_value = True
    mgr.consolidate.return_value = 5
    mgr.store_many.return_value = [_make_entry(id="new1"), _make_entry(id="new2")]
    # No graph wired by default: parity is opt-in, and a MagicMock graph would
    # otherwise fabricate counts.
    mgr.memory_graph = None
    # No lexical companion by default, so `search` stays the read path here.
    # Left as a MagicMock it would be truthy and silently route every search
    # through fusion — see TestMemorySearch for the composed case.
    mgr.prefers_hybrid = False
    mgr.hybrid_search.return_value = list(mgr.search.return_value)

    cfg = GrimoireConfig.from_dict({
        "project": {"name": "test", "type": "generic", "stack": []},
        "memory": {"backend": "local"},
        "agents": {"archetype": "minimal"},
    })

    # Les sous-commandes mémoire sont chargées paresseusement et lient
    # ``_load_manager_context`` à l'import (``from ... import``). Un premier
    # import fait *pendant* le patch figerait le MagicMock dans le module pour
    # toute la session du worker, et un test voisin (cmd_memory_shared) lirait
    # alors « Hello world » au lieu de sa propre mémoire — selon l'ordre.
    for _module in (
        "cmd_memory_shared",
        "cmd_memory_ops",
        "cmd_memory_bundle",
        "cmd_memory_lexical",
        "cmd_memory_projections",
    ):
        importlib.import_module(f"grimoire.cli.{_module}")

    with (
        patch("grimoire.cli.cmd_memory._load_manager", return_value=mgr),
        patch("grimoire.cli.cmd_memory._load_manager_context", return_value=(mgr, cfg, Path.cwd())),
        # ``memory status`` vit dans cmd_memory_ops, qui lie ``_load_config_context``
        # à l'import : patcher cmd_memory ne l'atteindrait pas, et le test
        # lirait la vraie config du dépôt au lieu de la sienne.
        patch("grimoire.cli.cmd_memory_ops._load_config_context", return_value=(cfg, Path.cwd())),
        patch("grimoire.cli.cmd_memory_ops.MemoryManager.from_config", return_value=mgr),
    ):
        yield mgr


# ── grimoire memory status ────────────────────────────────────────────────────


class TestMemoryStatus:
    def test_status_text(self, mock_manager: MagicMock) -> None:
        result = runner.invoke(app, ["memory", "status"])
        assert result.exit_code == 0
        assert "42 souvenirs, tout va bien." in result.output
        assert "Backend" not in result.output

    @pytest.mark.parametrize(("total", "said"), [(0, "aucun souvenir pour l'instant"), (1, "1 souvenir, tout va bien")])
    def test_status_counts_like_a_person(self, total: int, said: str, mock_manager: MagicMock) -> None:
        mock_manager.count.return_value = total
        assert said in runner.invoke(app, ["memory", "status"]).output

    def test_status_details_keep_the_technical_view(self, mock_manager: MagicMock) -> None:
        output = runner.invoke(app, ["memory", "status", "--details"]).output
        assert "Backend: local" in output
        assert "Memory OS layers" in output

    def test_status_says_which_part_is_stopped_and_how_to_start_it(
        self, mock_manager: MagicMock, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr("grimoire.tools.memory_setup.unreached_configured_services", lambda _memory: ["neo4j"])
        output = runner.invoke(app, ["memory", "status"], terminal_width=200).output
        assert "42 souvenirs, mais une partie est arrêtée." in output
        assert "Cause : neo4j ne répond pas" in output
        assert "--start --apply" in output
        assert "tout va bien" not in output

    def test_status_says_when_the_graph_lags(self, mock_manager: MagicMock) -> None:
        mock_manager.memory_graph = MagicMock()
        mock_manager.memory_graph.stats.return_value = {"memories": 40, "weaviate_objects": 40}
        output = runner.invoke(app, ["memory", "status"], terminal_width=200).output
        assert "grimoire memory graph sync-memories" in output

    def test_status_json(self, mock_manager: MagicMock) -> None:
        result = runner.invoke(app, ["-o", "json", "memory", "status"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert data["backend"] == "local"
        assert data["healthy"] is True
        assert data["entries"] == 42

    def test_status_unhealthy(self, mock_manager: MagicMock) -> None:
        mock_manager.health_check.return_value = BackendStatus(
            backend="qdrant", healthy=False, entries=0,
        )
        result = runner.invoke(app, ["memory", "status"])
        assert result.exit_code == 0
        assert "elle ne répond pas" in result.output
        assert "Cause : qdrant ne répond pas" in result.output
        assert "grimoire memory doctor" in result.output

    def test_status_reports_layers_when_backend_cannot_start(self) -> None:
        """A diagnostic that dies with its subject is worthless.

        When the backend cannot even be instantiated (missing extra, server
        down), ``status`` must still exit 0 and print the layer contract plus
        the reason — that is precisely when the operator needs it.
        """
        cfg = GrimoireConfig.from_dict({
            "project": {"name": "test", "type": "generic", "stack": []},
            "memory": {"backend": "weaviate-server", "weaviate_url": "http://localhost:8080"},
            "agents": {"archetype": "minimal"},
        })
        with (
            patch("grimoire.cli.cmd_memory_ops._load_config_context", return_value=(cfg, Path.cwd())),
            patch(
                "grimoire.cli.cmd_memory_ops.MemoryManager.from_config",
                side_effect=GrimoireMemoryError("sentence-transformers is not installed"),
            ),
        ):
            result = runner.invoke(app, ["-o", "json", "memory", "status"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert data["healthy"] is False
        # Prouve que la config patchée est bien celle qui a été lue : le nom du
        # backend ne peut venir que d'elle quand le manager n'existe pas.
        assert data["backend"] == "weaviate-server"
        assert "sentence-transformers" in data["error"]
        # The contract is config-derived, so it survives a dead backend.
        assert len(data["architecture"]["layers"]) == 7
        # The reason lives in ``error`` only — never duplicated into ``detail``.
        assert data["detail"] == {}

    @pytest.mark.parametrize(("command", "field"), [("status", "error"), ("doctor", "backend_error")])
    def test_a_model_that_does_not_load_is_diagnosed(
        self, command: str, field: str, mock_manager: MagicMock, tmp_path: Path
    ) -> None:
        """Le serveur répond, mais aucune recherche n'aboutirait : le diagnostic le dit."""
        cfg = GrimoireConfig.from_dict({
            "project": {"name": "test", "type": "generic", "stack": []},
            "memory": {"backend": "weaviate-server", "weaviate_url": "http://localhost:8080"},
            "agents": {"archetype": "minimal"},
        })
        mock_manager.backend.load_model.side_effect = GrimoireMemoryError("modèle illisible")
        with (
            patch("grimoire.cli.cmd_memory_ops._load_config_context", return_value=(cfg, tmp_path)),
            patch("grimoire.cli.cmd_memory_ops.MemoryManager.from_config", return_value=mock_manager),
        ):
            result = runner.invoke(app, ["-o", "json", "memory", command])
        assert "modèle illisible" in json.loads(result.output)[field]

    def test_status_reports_projection_drift(self, mock_manager: MagicMock) -> None:
        """Store/graph/vector counts that disagree are a broken link."""
        graph = MagicMock()
        graph.stats.return_value = {"memories": 3700, "weaviate_objects": 3700}
        mock_manager.memory_graph = graph
        mock_manager.count.return_value = 3701

        result = runner.invoke(app, ["-o", "json", "memory", "status"])
        assert result.exit_code == 0
        parity = json.loads(result.output)["parity"]
        assert parity["ok"] is False
        assert parity["drift"] == 1
        assert parity["store_entries"] == 3701
        assert parity["graph_memories"] == 3700

    def test_status_parity_ok_when_aligned(self, mock_manager: MagicMock) -> None:
        graph = MagicMock()
        graph.stats.return_value = {"memories": 42, "weaviate_objects": 42}
        mock_manager.memory_graph = graph

        parity = json.loads(runner.invoke(app, ["-o", "json", "memory", "status"]).output)["parity"]
        assert parity["ok"] is True
        assert parity["drift"] == 0

    def test_status_parity_absent_without_graph(self, mock_manager: MagicMock) -> None:
        """No graph is not drift — the section stays empty rather than alarming."""
        parity = json.loads(runner.invoke(app, ["-o", "json", "memory", "status"]).output)["parity"]
        assert parity == {}

    def test_status_survives_unreachable_graph(self, mock_manager: MagicMock) -> None:
        graph = MagicMock()
        graph.stats.side_effect = RuntimeError("connection refused")
        mock_manager.memory_graph = graph

        result = runner.invoke(app, ["-o", "json", "memory", "status"])
        assert result.exit_code == 0
        assert "connection refused" in json.loads(result.output)["parity"]["error"]


# ── grimoire memory search ────────────────────────────────────────────────────


class TestMemorySearch:
    def test_search_text(self, mock_manager: MagicMock) -> None:
        result = runner.invoke(app, ["memory", "search", "hello"])
        assert result.exit_code == 0
        assert "Hello world" in result.output
        mock_manager.search_taxonomy.assert_called_once_with("hello", user_id="", limit=10, wing="", hall="", room="", include_superseded=False)

    def test_search_fuses_by_default_when_the_project_composes(self, mock_manager: MagicMock) -> None:
        """A project with both rankings reads from both without asking.

        Fusion used to sit behind ``--hybrid``, a flag no agent and no default
        invocation ever passed: the companion index was written on every store
        and queried by nobody.
        """
        mock_manager.prefers_hybrid = True

        result = runner.invoke(app, ["memory", "search", "hello"])

        assert result.exit_code == 0
        mock_manager.hybrid_search.assert_called_once()
        mock_manager.search_taxonomy.assert_not_called()

    def test_no_hybrid_forces_the_single_backend_path(self, mock_manager: MagicMock) -> None:
        mock_manager.prefers_hybrid = True

        result = runner.invoke(app, ["memory", "search", "hello", "--no-hybrid"])

        assert result.exit_code == 0
        mock_manager.hybrid_search.assert_not_called()
        mock_manager.search_taxonomy.assert_called_once()

    def test_search_json(self, mock_manager: MagicMock) -> None:
        result = runner.invoke(app, ["-o", "json", "memory", "search", "hello"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert len(data) == 2
        assert data[0]["text"] == "Hello world"

    def test_search_with_limit(self, mock_manager: MagicMock) -> None:
        result = runner.invoke(app, ["memory", "search", "hello", "-n", "3"])
        assert result.exit_code == 0
        mock_manager.search_taxonomy.assert_called_once_with("hello", user_id="", limit=3, wing="", hall="", room="", include_superseded=False)

    def test_search_with_user(self, mock_manager: MagicMock) -> None:
        result = runner.invoke(app, ["memory", "search", "hello", "-u", "bob"])
        assert result.exit_code == 0
        mock_manager.search_taxonomy.assert_called_once_with("hello", user_id="bob", limit=10, wing="", hall="", room="", include_superseded=False)

    def test_search_no_results(self, mock_manager: MagicMock) -> None:
        mock_manager.search_taxonomy.return_value = []
        result = runner.invoke(app, ["memory", "search", "nonexist"])
        assert result.exit_code == 0
        assert "Aucun souvenir ne correspond à « nonexist »" in result.output


# ── grimoire memory remember / recall ─────────────────────────────────────────


class TestMemoryRemember:
    def test_remember_text(self, mock_manager: MagicMock) -> None:
        mock_manager.remember.return_value = _make_entry(id="typed1", text="fait important")
        result = runner.invoke(app, ["memory", "remember", "fait important", "-t", "decisions", "-a", "dev"])
        assert result.exit_code == 0
        assert "C'est noté" in result.output
        mock_manager.remember.assert_called_once_with("decisions", "dev", "fait important", tags=())

    def test_remember_json(self, mock_manager: MagicMock) -> None:
        mock_manager.remember.return_value = _make_entry(id="typed1", text="fait")
        result = runner.invoke(app, ["-o", "json", "memory", "remember", "fait", "-t", "failures", "-a", "qa"])
        assert result.exit_code == 0
        assert json.loads(result.output)["id"] == "typed1"

    def test_remember_tags(self, mock_manager: MagicMock) -> None:
        mock_manager.remember.return_value = _make_entry(id="typed1")
        runner.invoke(app, ["memory", "remember", "x", "-t", "decisions", "-a", "dev", "--tags", "infra, db"])
        mock_manager.remember.assert_called_once_with("decisions", "dev", "x", tags=("infra", "db"))

    def test_remember_invalid_type_exits(self, mock_manager: MagicMock) -> None:
        from grimoire.core.exceptions import GrimoireMemoryError

        mock_manager.remember.side_effect = GrimoireMemoryError("Invalid memory type 'gossip'")
        result = runner.invoke(app, ["memory", "remember", "x", "-t", "gossip", "-a", "dev"])
        assert result.exit_code == 1


class TestMemoryRecall:
    def test_recall_text(self, mock_manager: MagicMock) -> None:
        mock_manager.recall_typed.return_value = [_make_entry(id="e1", text="Hello world")]
        result = runner.invoke(app, ["memory", "recall", "hello"])
        assert result.exit_code == 0
        assert "Hello world" in result.output

    def test_recall_filters_forwarded(self, mock_manager: MagicMock) -> None:
        mock_manager.recall_typed.return_value = []
        runner.invoke(app, ["memory", "recall", "q", "-t", "failures", "-a", "dev", "-n", "3"])
        mock_manager.recall_typed.assert_called_once_with(
            "q", type_="failures", agent="dev", limit=3, include_superseded=False, include_retracted=False,
        )

    def test_recall_json(self, mock_manager: MagicMock) -> None:
        mock_manager.recall_typed.return_value = [_make_entry(id="e1")]
        result = runner.invoke(app, ["-o", "json", "memory", "recall", "q"])
        assert result.exit_code == 0
        assert json.loads(result.output)[0]["id"] == "e1"

    def test_recall_empty(self, mock_manager: MagicMock) -> None:
        mock_manager.recall_typed.return_value = []
        result = runner.invoke(app, ["memory", "recall", "nonexist"])
        assert result.exit_code == 0
        assert "Aucun souvenir ne correspond à « nonexist »" in result.output


# ── grimoire memory list ──────────────────────────────────────────────────────


class TestMemoryList:
    def test_list_text(self, mock_manager: MagicMock) -> None:
        result = runner.invoke(app, ["memory", "list"])
        assert result.exit_code == 0
        assert "Hello world" in result.output

    def test_list_json(self, mock_manager: MagicMock) -> None:
        result = runner.invoke(app, ["-o", "json", "memory", "list"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert data["total"] == 2
        assert data["offset"] == 0
        assert len(data["entries"]) == 2

    def test_list_with_pagination(self, mock_manager: MagicMock) -> None:
        result = runner.invoke(app, ["memory", "list", "--offset", "10", "-n", "5"])
        assert result.exit_code == 0
        mock_manager.get_all_filtered.assert_any_call(
            user_id="", offset=10, limit=5, wing="", hall="", room="",
            include_superseded=False, include_retracted=False,
        )

    def test_list_empty(self, mock_manager: MagicMock) -> None:
        mock_manager.get_all_filtered.return_value = []
        result = runner.invoke(app, ["memory", "list"])
        assert result.exit_code == 0
        assert "Aucun souvenir pour l'instant" in result.output

    def test_list_says_how_to_see_the_rest(self, mock_manager: MagicMock) -> None:
        entries = mock_manager.get_all_filtered.return_value
        mock_manager.get_all_filtered.side_effect = lambda **kw: entries[: kw.get("limit", len(entries))]
        output = runner.invoke(app, ["memory", "list", "-n", "1"], terminal_width=200).output
        assert "Souvenirs 1 à 1 sur 2. Pour la suite : --offset 1" in output


# ── grimoire memory export ────────────────────────────────────────────────────


class TestMemoryExport:
    def test_export_stdout(self, mock_manager: MagicMock) -> None:
        result = runner.invoke(app, ["memory", "export"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert data["version"] == 1
        assert data["count"] == 2
        assert len(data["entries"]) == 2

    def test_export_to_file(self, mock_manager: MagicMock, tmp_path: Path) -> None:
        out = tmp_path / "export.json"
        result = runner.invoke(app, ["memory", "export", "-f", str(out)])
        assert result.exit_code == 0
        assert out.exists()
        data = json.loads(out.read_text(encoding="utf-8"))
        assert data["count"] == 2

    def test_export_with_user_filter(self, mock_manager: MagicMock) -> None:
        runner.invoke(app, ["memory", "export", "-u", "alice"])
        # Un export est une sauvegarde : il garde les souvenirs remplacés et retirés.
        mock_manager.get_all.assert_called_once_with(user_id="alice", include_superseded=True, include_retracted=True)


# ── grimoire memory import ────────────────────────────────────────────────────


class TestMemoryImport:
    def _write_export(self, path: Path, entries: list[dict]) -> None:
        data = {"version": 1, "count": len(entries), "entries": entries}
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_import_success(self, mock_manager: MagicMock, tmp_path: Path) -> None:
        f = tmp_path / "import.json"
        self._write_export(f, [{"text": "A"}, {"text": "B"}])
        result = runner.invoke(app, ["memory", "import", str(f)])
        assert result.exit_code == 0
        assert "Imported" in result.output
        assert "2" in result.output
        mock_manager.store_many.assert_called_once()

    def test_import_json_output(self, mock_manager: MagicMock, tmp_path: Path) -> None:
        f = tmp_path / "import.json"
        self._write_export(f, [{"text": "A"}])
        result = runner.invoke(app, ["-o", "json", "memory", "import", str(f)])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert data["imported"] == 2  # mock returns 2

    def test_import_dry_run(self, mock_manager: MagicMock, tmp_path: Path) -> None:
        f = tmp_path / "import.json"
        self._write_export(f, [{"text": "A"}, {"text": "B"}, {"text": "C"}])
        result = runner.invoke(app, ["memory", "import", str(f), "--dry-run"])
        assert result.exit_code == 0
        assert "3" in result.output
        assert "entries" in result.output
        mock_manager.store_many.assert_not_called()

    def test_import_invalid_json(self, tmp_path: Path) -> None:
        f = tmp_path / "bad.json"
        f.write_text("not json", encoding="utf-8")
        with patch("grimoire.cli.cmd_memory._load_manager"):
            result = runner.invoke(app, ["memory", "import", str(f)])
        assert result.exit_code == 1

    def test_import_missing_text_field(self, tmp_path: Path) -> None:
        f = tmp_path / "bad.json"
        f.write_text(json.dumps({"entries": [{"no_text": True}]}), encoding="utf-8")
        with patch("grimoire.cli.cmd_memory._load_manager"):
            result = runner.invoke(app, ["memory", "import", str(f)])
        assert result.exit_code == 1

    def test_import_missing_entries_key(self, tmp_path: Path) -> None:
        f = tmp_path / "bad.json"
        f.write_text(json.dumps({"no_entries": []}), encoding="utf-8")
        with patch("grimoire.cli.cmd_memory._load_manager"):
            result = runner.invoke(app, ["memory", "import", str(f)])
        assert result.exit_code == 1


# ── grimoire memory gc ────────────────────────────────────────────────────────


class TestMemoryGc:
    def test_gc_text(self, mock_manager: MagicMock) -> None:
        result = runner.invoke(app, ["memory", "gc"])
        assert result.exit_code == 0
        assert "Consolidated" in result.output
        assert "5" in result.output

    def test_gc_json(self, mock_manager: MagicMock) -> None:
        result = runner.invoke(app, ["-o", "json", "memory", "gc"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert data["consolidated"] == 5

    def test_gc_nothing(self, mock_manager: MagicMock) -> None:
        mock_manager.consolidate.return_value = 0
        result = runner.invoke(app, ["memory", "gc"])
        assert result.exit_code == 0
        assert "Nothing to consolidate" in result.output


# ── grimoire memory delete ────────────────────────────────────────────────────


class TestMemoryDelete:
    def test_delete_with_yes(self, mock_manager: MagicMock) -> None:
        result = runner.invoke(app, ["memory", "delete", "abc123", "--yes"])
        assert result.exit_code == 0
        assert "Deleted" in result.output
        mock_manager.delete.assert_called_once_with("abc123")

    def test_delete_json(self, mock_manager: MagicMock) -> None:
        result = runner.invoke(app, ["-o", "json", "memory", "delete", "abc123"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert data["deleted"] is True

    def test_delete_not_found(self, mock_manager: MagicMock) -> None:
        mock_manager.recall.return_value = None
        result = runner.invoke(app, ["memory", "delete", "missing", "--yes"])
        assert result.exit_code == 1
        assert "not found" in result.output.lower()

    def test_delete_confirm_abort(self, mock_manager: MagicMock) -> None:
        result = runner.invoke(app, ["memory", "delete", "abc123"], input="n\n")
        assert result.exit_code == 0
        mock_manager.delete.assert_not_called()


# ── grimoire memory migrate plan/run (#527) ───────────────────────────────────


def _migrate_cfg(backend: str = "weaviate-server", migration_source_backend: str = "") -> GrimoireConfig:
    mem: dict[str, Any] = {"backend": backend}
    if migration_source_backend:
        mem["migration_source_backend"] = migration_source_backend
    return GrimoireConfig.from_dict({
        "project": {"name": "test", "type": "generic", "stack": []},
        "memory": mem,
        "agents": {"archetype": "minimal"},
    })


class TestMigratePlanSourceDetection:
    """``plan`` used to fall back to the *current* backend and call it the
    source — a plan can never claim to migrate a backend into itself (#527)."""

    def test_falls_back_to_current_backend_and_says_so_when_nothing_is_known(self, tmp_path: Path) -> None:
        with patch("grimoire.cli.cmd_memory._load_config_context", return_value=(_migrate_cfg(), tmp_path)):
            result = runner.invoke(app, ["-o", "json", "memory", "migrate", "plan"])
        assert result.exit_code == 0, result.output
        data = json.loads(result.output)
        assert data["source_backend"] == "weaviate-server"
        assert data["source_known"] is False

    def test_reads_the_previous_backend_from_the_breadcrumb(self, tmp_path: Path) -> None:
        write_previous_backend_breadcrumb(tmp_path, "lexical")
        with patch("grimoire.cli.cmd_memory._load_config_context", return_value=(_migrate_cfg(), tmp_path)):
            result = runner.invoke(app, ["-o", "json", "memory", "migrate", "plan"])
        assert result.exit_code == 0, result.output
        data = json.loads(result.output)
        assert data["source_backend"] == "lexical"
        assert data["source_known"] is True

    def test_explicit_migration_source_backend_wins_over_the_breadcrumb(self, tmp_path: Path) -> None:
        write_previous_backend_breadcrumb(tmp_path, "lexical")
        cfg = _migrate_cfg(migration_source_backend="qdrant-server")
        with patch("grimoire.cli.cmd_memory._load_config_context", return_value=(cfg, tmp_path)):
            result = runner.invoke(app, ["-o", "json", "memory", "migrate", "plan"])
        data = json.loads(result.output)
        assert data["source_backend"] == "qdrant-server"

    def test_text_output_flags_an_unknown_source(self, tmp_path: Path) -> None:
        with patch("grimoire.cli.cmd_memory._load_config_context", return_value=(_migrate_cfg(), tmp_path)):
            result = runner.invoke(app, ["memory", "migrate", "plan"])
        assert "inconnu" in result.output


class TestMigrateRun:
    """Replaces the manual ``memory export`` + ``memory import`` two-step for a
    lexical -> vector move (#527) — no bundle, no intermediate JSON file."""

    @pytest.fixture(autouse=True)
    def _stores_unknown(self) -> Any:
        """Les stores sont des doubles : la sonde d'existence ne sait rien (``None``), elle ne refuse pas."""
        with patch("grimoire.memory.store_probe.store_exists", return_value=None):
            yield

    def test_dry_run_reports_without_writing(self, tmp_path: Path) -> None:
        write_previous_backend_breadcrumb(tmp_path, "lexical")
        cfg = _migrate_cfg()
        source_mgr = MagicMock()
        source_mgr.get_all.return_value = [MemoryEntry(id="e1", text="a", user_id="g"), MemoryEntry(id="e2", text="b", user_id="g")]
        with (
            patch("grimoire.cli.cmd_memory_ops._load_config_context", return_value=(cfg, tmp_path)),
            patch("grimoire.cli.cmd_memory.MemoryManager.from_config", return_value=source_mgr),
            patch("grimoire.cli.cmd_memory_ops._load_manager_context", return_value=(MagicMock(**{"recall.return_value": None}), cfg, tmp_path)),
        ):
            result = runner.invoke(app, ["-o", "json", "memory", "migrate", "run"])
        assert result.exit_code == 0, result.output
        data = json.loads(result.output)
        assert data["entries"] == 2
        assert data["imported"] == 0
        assert data["dryRun"] is True

    def test_apply_writes_through_upsert_keeping_ids(self, tmp_path: Path) -> None:
        write_previous_backend_breadcrumb(tmp_path, "lexical")
        cfg = _migrate_cfg()
        source_mgr = MagicMock()
        source_mgr.get_all.return_value = [MemoryEntry(id="e1", text="a", user_id="g")]
        target_mgr = MagicMock()
        target_mgr.recall.return_value = None  # l'identifiant est absent de la cible
        with (
            patch("grimoire.cli.cmd_memory_ops._load_config_context", return_value=(cfg, tmp_path)),
            patch("grimoire.cli.cmd_memory.MemoryManager.from_config", return_value=source_mgr),
            patch("grimoire.cli.cmd_memory_ops._load_manager_context", return_value=(target_mgr, cfg, tmp_path)),
        ):
            result = runner.invoke(app, ["-o", "json", "memory", "migrate", "run", "--apply"])
        assert result.exit_code == 0, result.output
        data = json.loads(result.output)
        assert data["imported"] == 1
        target_mgr.store_many.assert_not_called()
        target_mgr.upsert.assert_called_once()
        assert target_mgr.upsert.call_args.args[:2] == ("e1", "a")

    def test_no_known_source_is_a_clear_error(self, tmp_path: Path) -> None:
        with patch("grimoire.cli.cmd_memory_ops._load_config_context", return_value=(_migrate_cfg(), tmp_path)):
            result = runner.invoke(app, ["memory", "migrate", "run"])
        assert result.exit_code == 2
        assert "--source" in result.output

    def test_source_equal_to_target_is_a_no_op(self, tmp_path: Path) -> None:
        with patch("grimoire.cli.cmd_memory_ops._load_config_context", return_value=(_migrate_cfg(), tmp_path)):
            result = runner.invoke(app, ["memory", "migrate", "run", "--source", "weaviate-server"])
        assert result.exit_code == 0
        assert "rien à migrer" in result.output.lower()

    def test_explicit_source_overrides_the_breadcrumb(self, tmp_path: Path) -> None:
        write_previous_backend_breadcrumb(tmp_path, "lexical")
        source_mgr = MagicMock()
        source_mgr.get_all.return_value = []
        with (
            patch("grimoire.cli.cmd_memory_ops._load_config_context", return_value=(_migrate_cfg(), tmp_path)),
            patch("grimoire.cli.cmd_memory.MemoryManager.from_config", return_value=source_mgr) as from_config,
        ):
            runner.invoke(app, ["memory", "migrate", "run", "--source", "qdrant-server"])
        called_cfg = from_config.call_args_list[0][0][0]  # la source, avant la cible
        assert called_cfg.memory.backend == "qdrant-server"
