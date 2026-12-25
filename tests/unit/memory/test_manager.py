"""Tests for grimoire.memory.manager — MemoryManager unified API."""

from __future__ import annotations

import builtins
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import ANY, MagicMock

import pytest

from grimoire.core.config import GrimoireConfig, MemoryConfig
from grimoire.core.exceptions import GrimoireMemoryError
from grimoire.memory.backends.base import BackendStatus, MemoryBackend, MemoryEntry
from grimoire.memory.backends.local import LocalMemoryBackend
from grimoire.memory.embedding import EmbeddingEngineError
from grimoire.memory.manager import MemoryManager, _create_backend, _resolve_auto, store_identity
from grimoire.providers.state import load_state

# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture()
def mock_backend() -> MagicMock:
    """A mock that satisfies MemoryBackend interface."""
    b = MagicMock(spec=MemoryBackend)
    b.store.return_value = MemoryEntry(id="m-1", text="stored", user_id="global")
    b.recall.return_value = MemoryEntry(id="m-1", text="stored", user_id="global")
    b.search.return_value = [MemoryEntry(id="m-1", text="stored", user_id="global", score=0.9)]
    b.get_all.return_value = [MemoryEntry(id="m-1", text="stored", user_id="global")]
    b.count.return_value = 1
    b.health_check.return_value = BackendStatus(backend="mock", healthy=True, entries=1)
    b.consolidate.return_value = 0
    b.delete.return_value = True
    b.update.return_value = MemoryEntry(id="m-1", text="updated", user_id="global")
    b.store_many.return_value = [MemoryEntry(id="m-1", text="a"), MemoryEntry(id="m-2", text="b")]
    return b


def _make_config(backend: str = "local", **overrides: str) -> GrimoireConfig:
    """Build a minimal GrimoireConfig with given memory settings."""
    mem_data: dict[str, Any] = {"backend": backend, **overrides}
    return GrimoireConfig.from_dict({
        "project": {"name": "test-project"},
        "memory": mem_data,
    })


# ── from_backend / delegation ────────────────────────────────────────────────

class TestFromBackend:
    def test_wraps_backend(self, mock_backend: MagicMock) -> None:
        mgr = MemoryManager.from_backend(mock_backend)
        assert mgr.backend is mock_backend

    def test_store_delegates(self, mock_backend: MagicMock) -> None:
        mgr = MemoryManager.from_backend(mock_backend)
        result = mgr.store("hello")
        mock_backend.store.assert_called_once_with("hello", user_id="", tags=(), metadata={"project_name": "grimoire", "source_kind": "memory", "indexed_at": ANY})
        assert result.text == "stored"

    def test_recall_delegates(self, mock_backend: MagicMock) -> None:
        mgr = MemoryManager.from_backend(mock_backend)
        mgr.recall("m-1")
        mock_backend.recall.assert_called_once_with("m-1")

    def test_search_delegates(self, mock_backend: MagicMock) -> None:
        mgr = MemoryManager.from_backend(mock_backend)
        results = mgr.search("query", user_id="alice", limit=3)
        mock_backend.search.assert_called_once_with("query", user_id="alice", limit=3)
        assert len(results) == 1

    def test_get_all_delegates(self, mock_backend: MagicMock) -> None:
        mgr = MemoryManager.from_backend(mock_backend)
        mgr.get_all(user_id="bob")
        mock_backend.get_all.assert_called_once_with(user_id="bob", offset=0, limit=None)

    def test_get_all_pagination_delegates(self, mock_backend: MagicMock) -> None:
        mgr = MemoryManager.from_backend(mock_backend)
        mgr.get_all(offset=10, limit=5, include_superseded=True, include_retracted=True)
        mock_backend.get_all.assert_called_once_with(user_id="", offset=10, limit=5)

    def test_get_all_pages_after_hiding_replaced_and_retracted(self, mock_backend: MagicMock) -> None:
        """Par défaut le filtre précède la pagination : le backend est lu en entier, la page est découpée ensuite."""
        mgr = MemoryManager.from_backend(mock_backend)
        mgr.get_all(offset=10, limit=5)
        mock_backend.get_all.assert_called_once_with(user_id="", offset=0, limit=None)

    def test_count_delegates(self, mock_backend: MagicMock) -> None:
        mgr = MemoryManager.from_backend(mock_backend)
        assert mgr.count() == 1

    def test_health_check_delegates(self, mock_backend: MagicMock) -> None:
        mgr = MemoryManager.from_backend(mock_backend)
        status = mgr.health_check()
        assert status.healthy is True

    def test_consolidate_delegates(self, mock_backend: MagicMock) -> None:
        mgr = MemoryManager.from_backend(mock_backend)
        assert mgr.consolidate() == 0

    def test_delete_delegates(self, mock_backend: MagicMock) -> None:
        mgr = MemoryManager.from_backend(mock_backend)
        assert mgr.delete("m-1") is True
        mock_backend.delete.assert_called_once_with("m-1")

    def test_update_delegates(self, mock_backend: MagicMock) -> None:
        mgr = MemoryManager.from_backend(mock_backend)
        result = mgr.update("m-1", text="new")
        mock_backend.update.assert_called_once_with("m-1", text="new", tags=None, metadata=None)
        assert result is not None
        assert result.text == "updated"

    def test_store_many_delegates(self, mock_backend: MagicMock) -> None:
        """Le lot traverse la frontière de confiance, même sans enrichissement.

        La provenance minimale (``project_name``, ``source_kind``) est posée par
        le manager, pas exigée de l'appelant : c'est ce qui rend l'invariant vrai
        sur tous les chemins sans casser les projections.

        Ce test attendait une délégation brute : ``store_many`` court-circuitait
        la normalisation quand ``auto_enrich`` était faux, ce qui en faisait un
        chemin d'écriture non validé de plus (revue adversariale de la PR #324).
        Le court-circuit a été retiré ; la forme normalisée est ce qui atteint le
        backend.
        """
        mgr = MemoryManager.from_backend(mock_backend)
        items = [{"text": "a"}, {"text": "b"}]
        results = mgr.store_many(items)
        mock_backend.store_many.assert_called_once_with(
            [{"text": "a", "tags": [], "metadata": {"project_name": "grimoire", "source_kind": "memory", "indexed_at": ANY}}, {"text": "b", "tags": [], "metadata": {"project_name": "grimoire", "source_kind": "memory", "indexed_at": ANY}}]
        )
        assert len(results) == 2

    def test_store_with_tags_delegates(self, mock_backend: MagicMock) -> None:
        mgr = MemoryManager.from_backend(mock_backend)
        mgr.store("tagged", tags=("t1", "t2"))
        mock_backend.store.assert_called_once_with("tagged", user_id="", tags=("t1", "t2"), metadata={"project_name": "grimoire", "source_kind": "memory", "indexed_at": ANY})


# ── auto-resolution ──────────────────────────────────────────────────────────

class TestResolveAuto:
    def test_auto_defaults_to_best_local(self) -> None:
        from grimoire.memory.backends.lexical import fts5_available

        cfg = _make_config("auto")
        expected = "lexical" if fts5_available() else "local"
        assert _resolve_auto(cfg) == expected

    def test_auto_with_ollama_url(self) -> None:
        cfg = _make_config("auto", ollama_url="http://gpu:11434")
        assert _resolve_auto(cfg) == "ollama"

    def test_auto_with_qdrant_url(self) -> None:
        cfg = _make_config("auto", qdrant_url="http://qdrant:6333")
        assert _resolve_auto(cfg) == "qdrant-server"

    def test_ollama_takes_priority_over_qdrant(self) -> None:
        cfg = _make_config("auto", ollama_url="http://gpu:11434", qdrant_url="http://q:6333")
        assert _resolve_auto(cfg) == "ollama"

    def test_lexical_retrieval_mode_overrides_server_urls(self) -> None:
        from grimoire.memory.backends.lexical import fts5_available

        if not fts5_available():
            pytest.skip("SQLite build lacks FTS5")
        cfg = _make_config("auto", retrieval_mode="lexical", qdrant_url="http://q:6333")
        assert _resolve_auto(cfg) == "lexical"

    def test_vector_database_false_forces_lexical(self) -> None:
        from grimoire.memory.backends.lexical import fts5_available

        if not fts5_available():
            pytest.skip("SQLite build lacks FTS5")
        cfg = GrimoireConfig.from_dict({
            "project": {"name": "test-project"},
            "memory": {"backend": "auto", "vector_database": False, "weaviate_url": "http://w:8080"},
        })
        assert _resolve_auto(cfg) == "lexical"


# ── from_config with local backend ───────────────────────────────────────────

class TestFromConfigLocal:
    def test_creates_local_backend(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        cfg = _make_config("local")
        mgr = MemoryManager.from_config(cfg, project_root=tmp_path)
        assert mgr.backend is not None
        # Verify it's a LocalMemoryBackend
        from grimoire.memory.backends.local import LocalMemoryBackend

        assert isinstance(mgr.backend, LocalMemoryBackend)

    def test_local_store_and_search(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        cfg = _make_config("local")
        mgr = MemoryManager.from_config(cfg, project_root=tmp_path)
        mgr.store("python is great")
        results = mgr.search("python")
        assert len(results) == 1
        assert "python" in results[0].text.lower()

    def test_auto_resolves_to_lexical_or_local(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        cfg = _make_config("auto")
        mgr = MemoryManager.from_config(cfg, project_root=tmp_path)
        from grimoire.memory.backends.lexical import LexicalMemoryBackend, fts5_available
        from grimoire.memory.backends.local import LocalMemoryBackend

        expected = LexicalMemoryBackend if fts5_available() else LocalMemoryBackend
        assert isinstance(mgr.backend, expected)

    def test_explicit_lexical_backend(self, tmp_path: Path) -> None:
        from grimoire.memory.backends.lexical import LexicalMemoryBackend, fts5_available

        if not fts5_available():
            pytest.skip("SQLite build lacks FTS5")
        cfg = _make_config("lexical")
        mgr = MemoryManager.from_config(cfg, project_root=tmp_path)
        assert isinstance(mgr.backend, LexicalMemoryBackend)
        mgr.store("harmonisation des grimoires")
        results = mgr.search("harmonisation")
        assert len(results) == 1

    def test_lexical_migrates_legacy_local_json(self, tmp_path: Path) -> None:
        from grimoire.memory.backends.lexical import fts5_available

        if not fts5_available():
            pytest.skip("SQLite build lacks FTS5")
        # Seed a legacy local JSON store, then switch the project to lexical.
        legacy_mgr = MemoryManager.from_config(_make_config("local"), project_root=tmp_path)
        legacy_mgr.store("souvenir historique")
        lexical_mgr = MemoryManager.from_config(_make_config("lexical"), project_root=tmp_path)
        assert lexical_mgr.count() == 1
        assert len(lexical_mgr.search("souvenir")) == 1

    def test_falls_back_to_cwd_when_no_project_root(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.chdir(tmp_path)
        cfg = _make_config("local")
        mgr = MemoryManager.from_config(cfg)
        from grimoire.memory.backends.local import LocalMemoryBackend

        assert isinstance(mgr.backend, LocalMemoryBackend)
        assert (tmp_path / "_grimoire" / "_memory").is_dir()


# ── error handling ────────────────────────────────────────────────────────────

class TestFromConfigErrors:
    def test_unknown_backend_after_resolution(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Force an unknown backend through by patching _VALID_BACKENDS."""

        # Manually create a config with a sneaky backend (bypass validation)
        cfg = _make_config("local")
        # Monkey-patch the config's memory backend
        mem = MemoryConfig(backend="unknown-xyz")
        object.__setattr__(cfg, "memory", mem)

        with pytest.raises(GrimoireMemoryError, match="Unknown memory backend"):
            MemoryManager.from_config(cfg)

    def test_import_error_wrapped(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        """Simulate missing qdrant-client → GrimoireMemoryError."""
        monkeypatch.chdir(tmp_path)

        from grimoire.memory import manager as mgr_mod

        def _fake_create(config: GrimoireConfig, project_root: Path | None = None) -> MemoryBackend:
            raise ImportError("No module named 'qdrant_client'")

        monkeypatch.setattr(mgr_mod, "_create_backend", _fake_create)
        cfg = _make_config("qdrant-local")

        with pytest.raises(GrimoireMemoryError, match="Missing dependency"):
            MemoryManager.from_config(cfg)


# ── hybrid retrieval (lexical companion) ──────────────────────────────────────

class TestLexicalCompanionCreation:
    """Which compositions actually get a second ranking to fuse.

    The companion used to be built only when ``retrieval_mode`` was exactly
    ``"vector"``. Every other declared mode — ``hybrid`` included, the one mode
    whose whole purpose is fusion — silently got no companion at all.
    """

    @staticmethod
    def _config(*, backend: str, retrieval_mode: str) -> Any:
        from grimoire.core.config import GrimoireConfig, MemoryConfig, ProjectConfig

        return GrimoireConfig(
            project=ProjectConfig(name="demo"),
            memory=MemoryConfig(backend=backend, retrieval_mode=retrieval_mode),
        )

    @pytest.fixture(autouse=True)
    def _require_fts5(self) -> None:
        from grimoire.memory.backends.lexical import fts5_available

        if not fts5_available():
            pytest.skip("SQLite build lacks FTS5")

    @pytest.mark.parametrize("mode", ["hybrid", "vector"])
    def test_a_vector_backend_gets_a_companion(self, tmp_path: Path, mode: str) -> None:
        from grimoire.memory.manager import _create_lexical_companion

        config = self._config(backend="qdrant-server", retrieval_mode=mode)

        assert _create_lexical_companion(config, "qdrant-server", tmp_path) is not None

    def test_mode_none_opts_out(self, tmp_path: Path) -> None:
        from grimoire.memory.manager import _create_lexical_companion

        config = self._config(backend="qdrant-server", retrieval_mode="none")

        assert _create_lexical_companion(config, "qdrant-server", tmp_path) is None

    def test_a_lexical_primary_gets_no_companion(self, tmp_path: Path) -> None:
        """Fusing a BM25 index with itself buys nothing."""
        from grimoire.memory.manager import _create_lexical_companion

        config = self._config(backend="lexical", retrieval_mode="lexical")

        assert _create_lexical_companion(config, "lexical", tmp_path) is None

    def test_prefers_hybrid_tracks_the_companion(self, mock_backend: MagicMock, tmp_path: Path) -> None:
        from grimoire.memory.backends.lexical import LexicalMemoryBackend

        companion = LexicalMemoryBackend(tmp_path / "companion.sqlite3")

        assert MemoryManager(mock_backend, lexical_companion=companion).prefers_hybrid is True
        assert MemoryManager.from_backend(mock_backend).prefers_hybrid is False


class TestHybridRetrieval:
    @pytest.fixture()
    def companion(self, tmp_path: Path) -> Any:
        from grimoire.memory.backends.lexical import LexicalMemoryBackend, fts5_available

        if not fts5_available():
            pytest.skip("SQLite build lacks FTS5")
        return LexicalMemoryBackend(tmp_path / "companion.sqlite3")

    def test_hybrid_search_falls_back_without_companion(self, mock_backend: MagicMock) -> None:
        mgr = MemoryManager.from_backend(mock_backend)
        results = mgr.hybrid_search("query")
        assert [e.id for e in results] == ["m-1"]
        mock_backend.search.assert_called_once()

    def test_store_mirrors_to_companion(self, mock_backend: MagicMock, companion: Any) -> None:
        mgr = MemoryManager(mock_backend, lexical_companion=companion)
        mgr.store("stored")
        assert companion.count() == 1
        assert companion.recall("m-1") is not None

    def test_delete_mirrors_to_companion(self, mock_backend: MagicMock, companion: Any) -> None:
        mgr = MemoryManager(mock_backend, lexical_companion=companion)
        mgr.store("stored")
        mgr.delete("m-1")
        assert companion.count() == 0

    def test_hybrid_search_fuses_vector_and_lexical(self, mock_backend: MagicMock, companion: Any) -> None:
        companion.upsert("lex-only", "grimoire lexical entry about stored things")
        mock_backend.search.return_value = [MemoryEntry(id="m-1", text="stored", score=0.9)]
        mgr = MemoryManager(mock_backend, lexical_companion=companion)
        results = mgr.hybrid_search("stored")
        assert {e.id for e in results} == {"m-1", "lex-only"}

    def test_hybrid_search_survives_vector_failure(self, mock_backend: MagicMock, companion: Any) -> None:
        companion.upsert("lex-only", "resilient entry")
        mock_backend.search.side_effect = RuntimeError("vector down")
        mgr = MemoryManager(mock_backend, lexical_companion=companion)
        results = mgr.hybrid_search("resilient")
        assert [e.id for e in results] == ["lex-only"]

    def test_reindex_lexical_companion(self, mock_backend: MagicMock, companion: Any) -> None:
        mock_backend.get_all.return_value = [
            MemoryEntry(id="m-1", text="first fact"),
            MemoryEntry(id="m-2", text="second fact"),
        ]
        mgr = MemoryManager(mock_backend, lexical_companion=companion)
        assert mgr.reindex_lexical_companion() == 2
        assert companion.count() == 2

    def test_reindex_without_companion_is_noop(self, mock_backend: MagicMock) -> None:
        mgr = MemoryManager.from_backend(mock_backend)
        assert mgr.reindex_lexical_companion() == 0


# ── Disjoncteur mémoire (#<issue>) : qdrant/weaviate refroidis via providers.state ──
#
# Un backend distant (mode `qdrant-server`/`weaviate-server`) injoignable ne
# doit plus payer son plein timeout réseau (5-10 s) à CHAQUE recherche —
# `providers/state.py` (déjà en production pour la cascade de dispatch LLM)
# est réutilisé tel quel, avec l'identifiant `memory:<kind>`. Une horloge
# injectée remplace `datetime.now(UTC)` dans `manager.py` ET `providers/state.py`
# (le même appel « now » doit être vu par les deux) — jamais un vrai sommeil
# de 5 minutes dans un test.


class _FakeClock:
    """Remplace le nom ``datetime`` d'un module — seul ``.now()`` et
    ``.fromisoformat()`` (utilisé par ``providers.state`` pour relire l'état
    persistant) sont exercés par le code sous test."""

    def __init__(self, start: datetime) -> None:
        self.current = start

    def now(self, tz: Any = None) -> datetime:
        return self.current

    def fromisoformat(self, value: str) -> datetime:
        return datetime.fromisoformat(value)


class TestMemoryBackendCooldown:
    @pytest.fixture()
    def clock(self, monkeypatch: pytest.MonkeyPatch) -> _FakeClock:
        fake = _FakeClock(datetime(2026, 1, 1, tzinfo=UTC))
        monkeypatch.setattr("grimoire.memory.manager.datetime", fake)
        monkeypatch.setattr("grimoire.providers.state.datetime", fake)
        return fake

    def _cooled_manager(self, mock_backend: MagicMock, tmp_path: Path, **kwargs: Any) -> MemoryManager:
        return MemoryManager(
            mock_backend, project_root=tmp_path, cooldown_backend_kind="qdrant", **kwargs
        )

    def test_from_backend_never_activates_cooldown(self, mock_backend: MagicMock) -> None:
        """Sans racine de projet (``from_backend``), pas de fichier d'état
        possible — la recherche reste une délégation directe, comme avant ce
        correctif (voir ``TestFromBackend.test_search_delegates``)."""
        mock_backend.search.side_effect = ConnectionError("down")
        mgr = MemoryManager.from_backend(mock_backend)

        with pytest.raises(ConnectionError):
            mgr.search("q")
        with pytest.raises(ConnectionError):
            mgr.search("q")
        assert mock_backend.search.call_count == 2

    def test_second_call_after_failure_short_circuits(
        self, mock_backend: MagicMock, tmp_path: Path, clock: _FakeClock
    ) -> None:
        mock_backend.search.side_effect = ConnectionError("qdrant down")
        mgr = self._cooled_manager(mock_backend, tmp_path)

        with pytest.raises(ConnectionError):
            mgr.search("q")
        assert mock_backend.search.call_count == 1

        clock.current += timedelta(seconds=10)
        results = mgr.search("q")

        assert results == []
        assert mock_backend.search.call_count == 1  # pas rappelé pendant le refroidissement

    def test_cooldown_reason_is_exposed_in_logs(
        self, mock_backend: MagicMock, tmp_path: Path, clock: _FakeClock, caplog: pytest.LogCaptureFixture
    ) -> None:
        mock_backend.search.side_effect = ConnectionError("qdrant down")
        mgr = self._cooled_manager(mock_backend, tmp_path)
        with pytest.raises(ConnectionError):
            mgr.search("q")
        clock.current += timedelta(seconds=10)

        with caplog.at_level("WARNING"):
            mgr.search("q")

        assert "qdrant" in caplog.text
        assert "refroidi jusqu'à" in caplog.text

    def test_recovers_after_cooldown_expires(
        self, mock_backend: MagicMock, tmp_path: Path, clock: _FakeClock
    ) -> None:
        mock_backend.search.side_effect = [
            ConnectionError("qdrant down"),
            [MemoryEntry(id="m-1", text="ok")],
        ]
        mgr = self._cooled_manager(mock_backend, tmp_path)
        with pytest.raises(ConnectionError):
            mgr.search("q")

        clock.current += timedelta(minutes=6)
        results = mgr.search("q")

        assert [e.id for e in results] == ["m-1"]
        assert mock_backend.search.call_count == 2

    def test_success_resets_failure_state(
        self, mock_backend: MagicMock, tmp_path: Path, clock: _FakeClock
    ) -> None:
        mock_backend.search.side_effect = [
            ConnectionError("qdrant down"),
            [MemoryEntry(id="m-1", text="ok")],
        ]
        mgr = self._cooled_manager(mock_backend, tmp_path)
        with pytest.raises(ConnectionError):
            mgr.search("q")
        clock.current += timedelta(minutes=6)
        mgr.search("q")

        entry = load_state(tmp_path)["memory:qdrant"]
        assert entry.failure_count == 0
        assert entry.cooldown_until is None

    @pytest.mark.parametrize("search", ["search", "hybrid_search"])
    def test_a_model_that_does_not_load_is_said_every_time(
        self, search: str, mock_backend: MagicMock, tmp_path: Path, clock: _FakeClock
    ) -> None:
        """Ce n'est pas une panne du serveur : ni refroidissement, ni moitié lexicale servie comme le tout."""
        mock_backend.load_model.side_effect = EmbeddingEngineError("modèle illisible")
        mgr = self._cooled_manager(
            mock_backend, tmp_path, lexical_companion=LocalMemoryBackend(tmp_path / "companion.json")
        )

        for _ in range(2):
            with pytest.raises(GrimoireMemoryError, match="modèle illisible"):
                getattr(mgr, search)("q")
            clock.current += timedelta(seconds=10)

        mock_backend.search.assert_not_called()
        assert load_state(tmp_path) == {}

    def test_hybrid_search_applies_the_same_cooldown_to_the_vector_backend(
        self, mock_backend: MagicMock, tmp_path: Path, clock: _FakeClock
    ) -> None:
        """La lecture la plus courante (``grimoire_memory_search`` MCP, cockpit)
        passe par ``hybrid_search`` dès qu'un compagnon lexical existe — le
        refroidissement doit s'y appliquer aussi, pas seulement à ``search``
        seule (voir ``_CooldownGuardedBackend``)."""
        from grimoire.memory.backends.lexical import LexicalMemoryBackend, fts5_available

        if not fts5_available():
            pytest.skip("SQLite build lacks FTS5")
        companion = LexicalMemoryBackend(tmp_path / "companion.sqlite3")
        companion.upsert("lex-1", "resilient entry")
        mock_backend.search.side_effect = ConnectionError("qdrant down")
        mgr = self._cooled_manager(mock_backend, tmp_path, lexical_companion=companion)

        first = mgr.hybrid_search("resilient")
        assert [e.id for e in first] == ["lex-1"]
        assert mock_backend.search.call_count == 1

        clock.current += timedelta(seconds=10)
        second = mgr.hybrid_search("resilient")

        assert [e.id for e in second] == ["lex-1"]
        assert mock_backend.search.call_count == 1  # toujours pas rappelé


# ── _create_backend branches ─────────────────────────────────────────────────

_real_import = builtins.__import__

class TestCreateBackendBranches:
    def test_qdrant_local_branch(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Exercise _create_backend qdrant-local path with mock."""
        from unittest.mock import MagicMock

        mock_qdrant_mod = MagicMock()
        mock_backend_instance = MagicMock(spec=MemoryBackend)
        mock_qdrant_mod.QdrantBackend.return_value = mock_backend_instance

        def _mock_import_qdrant(name: str, *args: object, **kwargs: object) -> object:
            if name == "grimoire.memory.backends.qdrant":
                return mock_qdrant_mod
            return _real_import(name, *args, **kwargs)

        cfg = _make_config("qdrant-local")
        monkeypatch.setattr("builtins.__import__", _mock_import_qdrant)
        _create_backend(cfg, tmp_path)
        mock_qdrant_mod.QdrantBackend.assert_called_once()

    def test_qdrant_server_branch(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Exercise _create_backend qdrant-server path with mock."""
        from unittest.mock import MagicMock

        mock_qdrant_mod = MagicMock()
        mock_backend_instance = MagicMock(spec=MemoryBackend)
        mock_qdrant_mod.QdrantBackend.return_value = mock_backend_instance

        def _mock_import(name: str, *args: object, **kwargs: object) -> object:
            if name == "grimoire.memory.backends.qdrant":
                return mock_qdrant_mod
            return _real_import(name, *args, **kwargs)

        cfg = _make_config("qdrant-server", qdrant_url="http://qdrant:6333")
        monkeypatch.setattr("builtins.__import__", _mock_import)
        _create_backend(cfg, tmp_path)
        call_kwargs = mock_qdrant_mod.QdrantBackend.call_args
        assert call_kwargs.kwargs.get("qdrant_url") == "http://qdrant:6333"

    def test_ollama_branch(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Exercise _create_backend ollama path with mock."""
        from unittest.mock import MagicMock

        mock_ollama_mod = MagicMock()
        mock_backend_instance = MagicMock(spec=MemoryBackend)
        mock_ollama_mod.OllamaBackend.return_value = mock_backend_instance

        def _mock_import(name: str, *args: object, **kwargs: object) -> object:
            if name == "grimoire.memory.backends.ollama":
                return mock_ollama_mod
            return _real_import(name, *args, **kwargs)

        cfg = _make_config("ollama", ollama_url="http://gpu:11434")
        monkeypatch.setattr("builtins.__import__", _mock_import)
        _create_backend(cfg, tmp_path)
        call_kwargs = mock_ollama_mod.OllamaBackend.call_args
        assert call_kwargs.kwargs.get("ollama_url") == "http://gpu:11434"

    def test_ollama_with_all_options(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Ollama backend with qdrant_url and embedding_model."""
        from unittest.mock import MagicMock

        mock_ollama_mod = MagicMock()
        mock_ollama_mod.OllamaBackend.return_value = MagicMock(spec=MemoryBackend)

        def _mock_import(name: str, *args: object, **kwargs: object) -> object:
            if name == "grimoire.memory.backends.ollama":
                return mock_ollama_mod
            return _real_import(name, *args, **kwargs)

        cfg = _make_config(
            "ollama",
            ollama_url="http://gpu:11434",
            qdrant_url="http://qdrant:6333",
            embedding_model="nomic-embed-text",
        )
        monkeypatch.setattr("builtins.__import__", _mock_import)
        _create_backend(cfg, tmp_path)
        call_kwargs = mock_ollama_mod.OllamaBackend.call_args
        assert call_kwargs.kwargs.get("qdrant_url") == "http://qdrant:6333"
        assert call_kwargs.kwargs.get("embedding_model") == "nomic-embed-text"

    def test_qdrant_local_with_embedding_model(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Qdrant-local with explicit embedding_model."""
        from unittest.mock import MagicMock

        mock_qdrant_mod = MagicMock()
        mock_qdrant_mod.QdrantBackend.return_value = MagicMock(spec=MemoryBackend)

        def _mock_import(name: str, *args: object, **kwargs: object) -> object:
            if name == "grimoire.memory.backends.qdrant":
                return mock_qdrant_mod
            return _real_import(name, *args, **kwargs)

        cfg = _make_config("qdrant-local", embedding_model="all-MiniLM-L6-v2")
        monkeypatch.setattr("builtins.__import__", _mock_import)
        _create_backend(cfg, tmp_path)
        call_kwargs = mock_qdrant_mod.QdrantBackend.call_args
        assert call_kwargs.kwargs.get("embedding_model") == "all-MiniLM-L6-v2"


def _write_store(folder: Path, collection: str) -> Path:
    """Un stockage Qdrant local, réduit à ce que le kit en lit."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "meta.json").write_text(json.dumps({"collections": {collection: {}}, "aliases": {}}), encoding="utf-8")
    return folder


class TestLocalVectorStoreLocation:
    """Le store vectoriel local est celui du projet, pas celui du dossier d'où part la commande."""

    @pytest.fixture
    def opened(self, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
        from grimoire.memory.backends import ollama, qdrant

        calls: list[dict[str, Any]] = []

        def _open(**kwargs: Any) -> MagicMock:
            calls.append(kwargs)
            if "qdrant_path" in kwargs:
                _write_store(Path(kwargs["qdrant_path"]), kwargs["collection"])
            return MagicMock(spec=MemoryBackend)

        for name in ("GRIMOIRE_QDRANT_URL", "GRIMOIRE_QDRANT_PATH"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setattr(qdrant, "QdrantBackend", _open)
        monkeypatch.setattr(ollama, "OllamaBackend", _open)
        return calls

    @pytest.mark.parametrize("backend", ["qdrant-local", "ollama"])
    def test_two_projects_never_share_a_store(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opened: list[dict[str, Any]], backend: str
    ) -> None:
        """Le cockpit sert plusieurs projets depuis un seul dossier : chacun garde sa mémoire."""
        monkeypatch.chdir(tmp_path)
        cfg = _make_config(backend)
        for name in ("a", "b"):
            _create_backend(cfg, tmp_path / name)

        expected = [str(tmp_path / name / "_grimoire" / "_memory" / "qdrant_data") for name in ("a", "b")]
        assert [call["qdrant_path"] for call in opened] == expected
        assert [store_identity(cfg, tmp_path / name)[0] for name in ("a", "b")] == expected
        assert not (tmp_path / "qdrant_data").exists()

    def test_the_store_is_kept_out_of_git(self, tmp_path: Path, opened: list[dict[str, Any]]) -> None:
        _create_backend(_make_config("qdrant-local"), tmp_path)

        assert (Path(opened[0]["qdrant_path"]) / ".gitignore").read_text(encoding="utf-8") == "*\n"

    def test_a_memory_already_written_at_the_root_is_kept(self, tmp_path: Path, opened: list[dict[str, Any]]) -> None:
        cfg = _make_config("qdrant-local")
        former = _write_store(tmp_path / "qdrant_data", cfg.memory.collection_prefix)

        _create_backend(cfg, tmp_path)

        assert opened[0]["qdrant_path"] == str(former) == store_identity(cfg, tmp_path)[0]

    def test_a_store_that_appears_at_the_root_does_not_hide_the_memory(
        self, tmp_path: Path, opened: list[dict[str, Any]]
    ) -> None:
        """Une ancienne version du kit, ou l'application du projet, ouvre ``qdrant_data`` : la mémoire reste où elle est."""
        cfg = _make_config("qdrant-local")
        _create_backend(cfg, tmp_path)
        _write_store(tmp_path / "qdrant_data", cfg.memory.collection_prefix)
        _create_backend(cfg, tmp_path)

        assert opened[0]["qdrant_path"] == opened[1]["qdrant_path"] == str(tmp_path / "_grimoire" / "_memory" / "qdrant_data")

    @pytest.mark.parametrize("meta", ['{"collections": {"app_catalogue": {}}}', "{}", "pas du JSON", "[]"])
    def test_the_store_of_the_application_is_left_alone(
        self, tmp_path: Path, opened: list[dict[str, Any]], meta: str
    ) -> None:
        theirs = tmp_path / "qdrant_data"
        theirs.mkdir()
        (theirs / "meta.json").write_text(meta, encoding="utf-8")

        _create_backend(_make_config("qdrant-local"), tmp_path)

        assert opened[0]["qdrant_path"] == str(tmp_path / "_grimoire" / "_memory" / "qdrant_data")
        assert [p.name for p in theirs.iterdir()] == ["meta.json"]

    def test_a_memory_left_in_another_folder_is_said(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opened: list[dict[str, Any]], caplog: pytest.LogCaptureFixture
    ) -> None:
        cfg = _make_config("qdrant-local")
        project = tmp_path / "projet"
        left = _write_store(tmp_path / "qdrant_data", cfg.memory.collection_prefix)
        monkeypatch.chdir(tmp_path)

        _create_backend(cfg, project)
        assert f"Une mémoire de ce projet est restée dans {left}." in caplog.text
        assert opened[0]["qdrant_path"] == str(project / "_grimoire" / "_memory" / "qdrant_data")

        caplog.clear()
        _create_backend(cfg, project)
        assert caplog.text == ""  # la mémoire du projet existe maintenant : rien à redire à chaque commande

    def test_a_store_that_does_not_open_leaves_nothing(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Lire la mémoire sans le modèle d'embedding échoue ; cette lecture ne crée pas de dossier."""
        from grimoire.memory.backends import qdrant

        monkeypatch.setattr(qdrant, "QdrantBackend", MagicMock(side_effect=GrimoireMemoryError("modèle absent")))
        with pytest.raises(GrimoireMemoryError):
            _create_backend(_make_config("qdrant-local"), tmp_path)

        assert list(tmp_path.iterdir()) == []

    def test_a_server_without_address_opens_what_the_identity_says(self, tmp_path: Path, opened: list[dict[str, Any]]) -> None:
        cfg = _make_config("qdrant-server")
        _create_backend(cfg, tmp_path)

        assert opened[0]["qdrant_path"] == store_identity(cfg, tmp_path)[0]

    def test_the_folder_of_a_qdrant_server_is_not_a_local_store(self, tmp_path: Path, opened: list[dict[str, Any]]) -> None:
        """Un projet qui lance son propre Qdrant garde souvent ses données dans ``qdrant_data`` : ce n'est pas à nous."""
        server = tmp_path / "qdrant_data"
        (server / "collections").mkdir(parents=True)

        _create_backend(_make_config("qdrant-local"), tmp_path)

        assert opened[0]["qdrant_path"] == str(tmp_path / "_grimoire" / "_memory" / "qdrant_data")
        assert [p.name for p in server.iterdir()] == ["collections"]

    def test_the_environment_still_decides(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opened: list[dict[str, Any]]
    ) -> None:
        cfg = _make_config("qdrant-local")
        monkeypatch.setenv("GRIMOIRE_QDRANT_PATH", str(tmp_path / "ailleurs"))
        _create_backend(cfg, tmp_path)
        monkeypatch.setenv("GRIMOIRE_QDRANT_URL", "http://qdrant:6333/")
        _create_backend(cfg, tmp_path)

        assert opened[0]["qdrant_path"] == str(tmp_path / "ailleurs")
        assert not (tmp_path / "ailleurs" / ".gitignore").exists()  # un dossier choisi par la personne : le kit n'y pose rien
        assert opened[1]["qdrant_url"] == "http://qdrant:6333/" and "qdrant_path" not in opened[1]
        assert store_identity(cfg, tmp_path)[0] == "http://qdrant:6333"


# ── Cache de statut mémoire (health_cache) ─────────────────────────────────

class TestHealthCacheInvalidation:
    """Toute écriture invalide le cache de statut mémoire — sans quoi le
    cockpit verrait un volume d'entrées obsolète jusqu'à expiration du TTL
    après une écriture qu'il vient de faire lui-même (issue de perf du
    cockpit, espace Piloter)."""

    def test_store_invalidates_cached_status(self, mock_backend: MagicMock, tmp_path: Path) -> None:
        from grimoire.memory import health_cache

        mgr = MemoryManager(mock_backend, project_root=tmp_path)
        health_cache.set_status(tmp_path, {"entries": 0})
        assert health_cache.get(tmp_path) is not None

        mgr.store("nouvelle mémoire")

        assert health_cache.get(tmp_path) is None

    def test_delete_invalidates_cached_status(self, mock_backend: MagicMock, tmp_path: Path) -> None:
        from grimoire.memory import health_cache

        mgr = MemoryManager(mock_backend, project_root=tmp_path)
        health_cache.set_status(tmp_path, {"entries": 1})

        mgr.delete("m-1")

        assert health_cache.get(tmp_path) is None

    def test_store_many_invalidates_cached_status(self, mock_backend: MagicMock, tmp_path: Path) -> None:
        from grimoire.memory import health_cache

        mgr = MemoryManager(mock_backend, project_root=tmp_path)
        health_cache.set_status(tmp_path, {"entries": 0})

        mgr.store_many([{"text": "a"}, {"text": "b"}])

        assert health_cache.get(tmp_path) is None

    def test_manager_without_project_root_is_a_noop(self, mock_backend: MagicMock) -> None:
        """``from_backend`` ne connaît aucun projet : l'invalidation ne lève pas."""
        mgr = MemoryManager.from_backend(mock_backend)
        mgr.store("hello")  # ne doit pas lever faute de project_root


class TestHealthCheckParallelTimeout:
    """Les trois sondes réseau (backend, Redis, Neo4j) tournent de front,
    chacune bornée à *timeout* — un service injoignable ne doit jamais faire
    attendre l'appelant plus que ce délai. Avant cette parallélisation,
    trois sondes séquentielles sans timeout mesuraient 0,88s cumulés sur un
    projet dont les services distants sont éteints."""

    def test_unreachable_hot_memory_does_not_block_past_timeout(
        self, mock_backend: MagicMock
    ) -> None:
        import threading
        import time

        # `pool.shutdown(wait=False)` (voir health_check) laisse ce thread de
        # sonde continuer après le timeout — un `Event` qu'on libère nous-mêmes
        # en fin de test le réveille tout de suite au lieu de le laisser
        # dormir plusieurs secondes dans la suite (source de flakiness
        # potentielle sur les tests qui suivent).
        never_set = threading.Event()
        hot = MagicMock()
        hot.health_check.side_effect = lambda: never_set.wait(5)  # jamais atteint sous 0,05s

        mgr = MemoryManager(mock_backend, hot_memory=hot)
        try:
            started = time.perf_counter()
            status = mgr.health_check(timeout=0.05)
            elapsed = time.perf_counter() - started

            assert elapsed < 0.5
            assert status.healthy is True  # le backend, lui, répond tout de suite
            assert status.detail["hot_memory"]["healthy"] is False
            assert "expirée" in status.detail["hot_memory"]["detail"]["reason"]
        finally:
            never_set.set()

    def test_unreachable_backend_does_not_block_past_timeout(self) -> None:
        import threading
        import time

        from grimoire.memory.backends.base import MemoryBackend

        never_set = threading.Event()
        slow_backend = MagicMock(spec=MemoryBackend)
        slow_backend.health_check.side_effect = lambda: never_set.wait(5)

        mgr = MemoryManager(slow_backend)
        try:
            started = time.perf_counter()
            status = mgr.health_check(timeout=0.05)
            elapsed = time.perf_counter() - started

            assert elapsed < 0.5
            assert status.healthy is False
            assert "expirée" in status.detail["reason"]
        finally:
            never_set.set()

    def test_all_three_probes_run_concurrently_not_sequentially(
        self, mock_backend: MagicMock
    ) -> None:
        """Trois sondes à 0,2s chacune : séquentiel ferait ~0,6s, parallèle ~0,2s."""
        import time

        def _slow(seconds: float, result: object) -> object:
            def _call() -> object:
                time.sleep(seconds)
                return result

            return _call

        mock_backend.health_check.side_effect = _slow(
            0.2, BackendStatus(backend="mock", healthy=True, entries=1)
        )
        hot = MagicMock()
        hot.health_check.side_effect = _slow(0.2, MagicMock(to_dict=lambda: {"healthy": True}))
        graph = MagicMock()
        graph.health_check.side_effect = _slow(0.2, MagicMock(healthy=True, detail={}))

        mgr = MemoryManager(mock_backend, hot_memory=hot, memory_graph=graph)

        started = time.perf_counter()
        mgr.health_check(timeout=1.0)
        elapsed = time.perf_counter() - started

        assert elapsed < 0.5  # trois sondes de 0,2s en parallèle (mesure ~0,2 s), pas 0,6s en série


class TestMemoryGraphConstructionTimeout:
    """``Neo4jMemoryGraph.__init__`` appelle ``ensure_schema()`` (un vrai
    aller-retour Cypher) — pas une sonde. Contre un serveur injoignable, le
    driver retente lui-même avec un backoff qui peut durer ~30s, AVANT même
    que le constructeur ne rende la main : le timeout de ``health_check()``
    ne protège pas contre ça, puisqu'il ne s'exécute qu'après construction.
    Trouvé en profilant `MemoryManager.from_config()` sur un projet jetable
    avec un Neo4j réellement injoignable (issue de perf du cockpit) : sans
    ce correctif, la toute première lecture de `/api/memory/status?probe=1`
    (ou tout appel à `from_config`) peut bloquer des dizaines de secondes.
    """

    def _config_wanting_neo4j(self, monkeypatch: pytest.MonkeyPatch) -> GrimoireConfig:
        monkeypatch.setenv("GRIMOIRE_TEST_NEO4J_PASSWORD", "secret")
        return GrimoireConfig.from_dict({
            "project": {"name": "test-project"},
            "memory": {
                "backend": "local",
                "memory_graph": "neo4j",
                "neo4j_uri": "bolt://unreachable:7687",
                "neo4j_password_env": "GRIMOIRE_TEST_NEO4J_PASSWORD",
            },
        })

    def test_slow_construction_does_not_block_past_timeout(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import threading
        import time

        from grimoire.memory import manager as manager_module

        never_set = threading.Event()

        class _SlowNeo4jMemoryGraph:
            def __init__(self, **_kwargs: object) -> None:
                never_set.wait(5)  # jamais atteint sous le timeout de test

        monkeypatch.setattr(
            "grimoire.memory.neo4j_graph.Neo4jMemoryGraph", _SlowNeo4jMemoryGraph
        )
        cfg = self._config_wanting_neo4j(monkeypatch)
        try:
            started = time.perf_counter()
            graph, issue = manager_module._create_memory_graph_bounded(cfg, timeout=0.05)
            elapsed = time.perf_counter() - started

            assert elapsed < 0.5
            assert graph is None
            assert "timed out" in issue
        finally:
            never_set.set()

    def test_fast_construction_still_succeeds(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from grimoire.memory import manager as manager_module

        created = object()

        class _FastNeo4jMemoryGraph:
            def __new__(cls, **_kwargs: object) -> object:
                return created

        monkeypatch.setattr(
            "grimoire.memory.neo4j_graph.Neo4jMemoryGraph", _FastNeo4jMemoryGraph
        )
        cfg = self._config_wanting_neo4j(monkeypatch)

        graph, issue = manager_module._create_memory_graph_bounded(cfg, timeout=1.0)

        assert graph is created
        assert issue == ""


# ── #527 — Redis hot memory namespaced per project ────────────────────────────


class TestRedisNamespace:
    """A shared Redis instance (real case: a Forge project found itself on the
    same `redis://localhost:6379/0` as an unrelated project's container) must
    never let two unconfigured projects collide on the same key prefix."""

    def test_uses_the_configured_collection_prefix(self) -> None:
        from grimoire.memory.manager import _redis_namespace

        cfg = _make_config("weaviate-server", collection_prefix="grimoire_forge")

        assert _redis_namespace(cfg) == "grimoire_forge"

    def test_falls_back_to_the_project_slug_when_prefix_is_the_shared_default(self) -> None:
        from grimoire.memory.manager import _redis_namespace

        cfg = GrimoireConfig.from_dict({
            "project": {"name": "Other Project"},
            "memory": {"backend": "weaviate-server"},
        })
        assert cfg.memory.collection_prefix == "grimoire"  # sanity: the shared default is in play

        namespace = _redis_namespace(cfg)

        assert namespace == "other_project"
        assert namespace != "grimoire"

    def test_create_hot_memory_never_uses_the_generic_namespace(self) -> None:
        from grimoire.memory.manager import _create_hot_memory

        cfg = GrimoireConfig.from_dict({
            "project": {"name": "Other Project"},
            "memory": {
                "backend": "weaviate-server",
                "short_term_backend": "redis",
                "redis_url": "redis://localhost:6379/0",
            },
        })

        hot, issue = _create_hot_memory(cfg)

        assert issue == ""
        assert hot is not None
        assert hot.namespace == "other_project"
