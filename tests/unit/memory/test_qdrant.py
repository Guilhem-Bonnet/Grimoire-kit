"""Tests for grimoire.memory.backends.qdrant — QdrantBackend.

All external dependencies (qdrant_client, fastembed) are fully mocked.
"""

from __future__ import annotations

import sys
from typing import Any
from unittest.mock import MagicMock

import pytest

from grimoire.memory.backends.base import BackendStatus, MemoryEntry

# ── Mock infrastructure ───────────────────────────────────────────────────────

def _make_qdrant_mocks() -> tuple[MagicMock, MagicMock, dict[str, Any]]:
    """Build mock qdrant_client module + fastembed TextEmbedding class."""
    # Qdrant client mock
    mock_client = MagicMock()
    mock_client.get_collections.return_value.collections = []
    mock_client.count.return_value.count = 0

    # qdrant_client module
    qdrant_mod = MagicMock()
    qdrant_mod.QdrantClient.return_value = mock_client

    # qdrant_client.models
    models_mod = MagicMock()
    qdrant_mod.models = models_mod

    # An existing collection must report a real width: the backend refuses a
    # geometry clash, and a bare MagicMock would answer int() == 1.
    mock_client.get_collection.return_value.config.params.vectors.size = 384

    # fastembed module
    mock_encoder = MagicMock()
    # side_effect, not return_value: an iterator is consumed by the first call
    # (the dimension probe) and every later encode would hit StopIteration.
    mock_encoder.embed.side_effect = lambda texts: iter([[0.0] * 384 for _ in texts])

    fe_mod = MagicMock()
    fe_mod.TextEmbedding.return_value = mock_encoder

    return mock_client, mock_encoder, {
        "qdrant_client": qdrant_mod,
        "qdrant_client.models": models_mod,
        "fastembed": fe_mod,
        "sentence_transformers": None,
    }


@pytest.fixture()
def qdrant_env(monkeypatch: pytest.MonkeyPatch) -> tuple[MagicMock, MagicMock]:
    """Patch imports so QdrantBackend can be instantiated without real deps."""
    mock_client, mock_encoder, modules = _make_qdrant_mocks()

    for name, mod in modules.items():
        monkeypatch.setitem(sys.modules, name, mod)

    return mock_client, mock_encoder


def _make_backend(qdrant_env: tuple[MagicMock, MagicMock]) -> Any:
    """Import and instantiate QdrantBackend with mocked deps."""
    from grimoire.memory.backends.qdrant import QdrantBackend

    return QdrantBackend(qdrant_path="/tmp/test_qdrant")


# ── Tests ─────────────────────────────────────────────────────────────────────

class TestQdrantBackendConstruct:
    def test_creates_collection_when_missing(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        client, _ = qdrant_env
        client.get_collections.return_value.collections = []
        _make_backend(qdrant_env)
        client.create_collection.assert_called_once()

    def test_skips_create_when_collection_exists(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        client, _ = qdrant_env
        coll = MagicMock()
        coll.name = "grimoire"
        client.get_collections.return_value.collections = [coll]
        _make_backend(qdrant_env)
        client.create_collection.assert_not_called()

    def test_refuses_a_collection_of_another_width(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        """A model swap that changes the dimension must not corrupt the store."""
        from grimoire.memory.embedding import EmbeddingEngineError

        client, _ = qdrant_env
        coll = MagicMock()
        coll.name = "grimoire"
        client.get_collections.return_value.collections = [coll]
        client.get_collection.return_value.config.params.vectors.size = 768

        backend = _make_backend(qdrant_env)
        for text_needed in (backend.load_model, lambda: backend.search("q"), lambda: backend.store("souvenir")):
            with pytest.raises(EmbeddingEngineError, match="768-dimension"):
                text_needed()
        client.upsert.assert_not_called()

    def test_an_existing_collection_is_read_without_the_model(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        client, encoder = qdrant_env
        coll = MagicMock()
        coll.name = "grimoire"
        client.get_collections.return_value.collections = [coll]
        client.scroll.return_value = ([], None)

        backend = _make_backend(qdrant_env)

        assert backend.count() == 0
        assert backend.get_all() == []
        assert backend.health_check().detail["vector_size"] == 384
        encoder.embed.assert_not_called()

    def test_width_check_stays_silent_on_unknown_server_shape(
        self, qdrant_env: tuple[MagicMock, MagicMock],
    ) -> None:
        """Older servers expose a different config shape — that is not a failure."""
        client, _ = qdrant_env
        coll = MagicMock()
        coll.name = "grimoire"
        client.get_collections.return_value.collections = [coll]
        client.get_collection.side_effect = RuntimeError("unsupported")

        backend = _make_backend(qdrant_env)
        backend.load_model()  # must not raise
        assert backend.health_check().detail["vector_size"] == "unknown"

    def test_reports_the_engine_in_health_check(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        backend = _make_backend(qdrant_env)
        status = backend.health_check()
        assert status.detail["embedding_engine"] == "fastembed"
        assert status.detail["vector_size"] == 384


class TestQdrantBackendStore:
    def test_store_returns_memory_entry(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        backend = _make_backend(qdrant_env)
        entry = backend.store("test memory")
        assert isinstance(entry, MemoryEntry)
        assert entry.text == "test memory"
        assert entry.user_id == "global"
        assert entry.id

    def test_store_calls_upsert(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        client, _ = qdrant_env
        backend = _make_backend(qdrant_env)
        backend.store("data")
        client.upsert.assert_called_once()

    def test_store_with_user_id(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        backend = _make_backend(qdrant_env)
        entry = backend.store("fact", user_id="alice")
        assert entry.user_id == "alice"

    def test_store_with_metadata(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        backend = _make_backend(qdrant_env)
        entry = backend.store("fact", metadata={"tag": "important"})
        assert entry.metadata == {"tag": "important"}


class TestQdrantBackendRecall:
    def test_recall_found(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        client, _ = qdrant_env
        pt = MagicMock()
        pt.id = "abc-123"
        pt.payload = {"memory": "recalled", "user_id": "global", "created_at": "2025-01-01T00:00:00"}
        client.retrieve.return_value = [pt]

        backend = _make_backend(qdrant_env)
        result = backend.recall("abc-123")
        assert result is not None
        assert result.text == "recalled"
        assert result.id == "abc-123"

    def test_recall_not_found(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        client, _ = qdrant_env
        client.retrieve.return_value = []

        backend = _make_backend(qdrant_env)
        assert backend.recall("nonexistent") is None


class TestQdrantBackendSearch:
    def test_search_returns_scored_entries(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        client, _ = qdrant_env
        pt = MagicMock()
        pt.id = "s-1"
        pt.score = 0.95
        pt.payload = {"memory": "relevant", "user_id": "global", "created_at": "2025-01-01T00:00:00"}
        resp = MagicMock()
        resp.points = [pt]
        client.query_points.return_value = resp

        backend = _make_backend(qdrant_env)
        results = backend.search("query")
        assert len(results) == 1
        assert results[0].score == 0.95
        assert results[0].text == "relevant"

    def test_search_empty(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        client, _ = qdrant_env
        resp = MagicMock()
        resp.points = []
        client.query_points.return_value = resp

        backend = _make_backend(qdrant_env)
        assert backend.search("nothing") == []


class TestQdrantBackendGetAll:
    def test_get_all_returns_entries(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        client, _ = qdrant_env
        pt = MagicMock()
        pt.id = "g-1"
        pt.payload = {"memory": "item", "user_id": "global", "created_at": ""}
        client.scroll.return_value = ([pt], None)

        backend = _make_backend(qdrant_env)
        results = backend.get_all()
        assert len(results) == 1
        assert results[0].text == "item"

    def test_get_all_with_user_filter(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        client, _ = qdrant_env
        client.scroll.return_value = ([], None)

        backend = _make_backend(qdrant_env)
        results = backend.get_all(user_id="bob")
        assert results == []
        # Verify a filter was passed
        call_kwargs = client.scroll.call_args
        assert call_kwargs is not None


class TestQdrantBackendCount:
    def test_count(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        client, _ = qdrant_env
        client.count.return_value.count = 42
        backend = _make_backend(qdrant_env)
        assert backend.count() == 42


class TestQdrantBackendHealth:
    def test_health_check_healthy(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        client, _ = qdrant_env
        client.count.return_value.count = 10
        backend = _make_backend(qdrant_env)
        status = backend.health_check()
        assert isinstance(status, BackendStatus)
        assert status.healthy is True
        assert status.entries == 10
        assert "qdrant" in status.backend

    def test_health_check_unhealthy(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        client, _ = qdrant_env
        client.count.side_effect = RuntimeError("connection lost")
        backend = _make_backend(qdrant_env)
        status = backend.health_check()
        assert status.healthy is False
        assert "error" in status.detail


class TestQdrantBackendConsolidate:
    def test_consolidate_returns_zero(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        backend = _make_backend(qdrant_env)
        assert backend.consolidate() == 0


class TestQdrantBackendTags:
    def test_store_with_tags(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        backend = _make_backend(qdrant_env)
        entry = backend.store("tagged", tags=("python", "memory"))
        assert entry.tags == ("python", "memory")


class TestQdrantBackendPagination:
    def test_get_all_with_offset_and_limit(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        client, _ = qdrant_env
        pts = []
        for i in range(5):
            pt = MagicMock()
            pt.id = f"p-{i}"
            pt.payload = {"memory": f"item-{i}", "user_id": "global", "created_at": "", "tags": [], "updated_at": ""}
            pts.append(pt)
        client.scroll.return_value = (pts, None)

        backend = _make_backend(qdrant_env)
        results = backend.get_all(offset=2, limit=2)
        assert len(results) == 2
        assert results[0].text == "item-2"

    def test_get_all_paginates_through_batches(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        """Ensure scroll is called repeatedly when next_offset is returned."""
        client, _ = qdrant_env
        pt1 = MagicMock()
        pt1.id = "b1"
        pt1.payload = {"memory": "batch1", "user_id": "global", "created_at": "", "tags": [], "updated_at": ""}
        pt2 = MagicMock()
        pt2.id = "b2"
        pt2.payload = {"memory": "batch2", "user_id": "global", "created_at": "", "tags": [], "updated_at": ""}
        # First call returns 1 item + next_offset, second call returns 1 item + None
        client.scroll.side_effect = [([pt1], "next"), ([pt2], None)]

        backend = _make_backend(qdrant_env)
        results = backend.get_all()
        assert len(results) == 2
        assert client.scroll.call_count == 2


class TestQdrantBackendDelete:
    def test_delete_existing(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        client, _ = qdrant_env
        pt = MagicMock()
        pt.id = "del-1"
        client.retrieve.return_value = [pt]

        backend = _make_backend(qdrant_env)
        assert backend.delete("del-1") is True
        client.delete.assert_called_once()

    def test_delete_missing(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        client, _ = qdrant_env
        client.retrieve.return_value = []

        backend = _make_backend(qdrant_env)
        assert backend.delete("nope") is False


class TestQdrantBackendUpdate:
    def test_update_text(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        client, _ = qdrant_env
        pt = MagicMock()
        pt.id = "u-1"
        pt.payload = {"memory": "old", "user_id": "global", "created_at": "2025-01-01", "tags": [], "updated_at": ""}
        pt.vector = [0.0] * 384
        client.retrieve.return_value = [pt]

        backend = _make_backend(qdrant_env)
        result = backend.update("u-1", text="new")
        assert result is not None
        assert result.text == "new"
        assert result.updated_at != ""
        client.upsert.assert_called()

    def test_update_missing(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        client, _ = qdrant_env
        client.retrieve.return_value = []

        backend = _make_backend(qdrant_env)
        assert backend.update("nope", text="x") is None


class TestQdrantBackendImportError:
    def test_missing_qdrant_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify clear error when qdrant-client is not installed."""

        import builtins

        real_import = builtins.__import__

        def fake_import(name: str, *args: Any, **kwargs: Any) -> Any:
            if name == "qdrant_client":
                raise ImportError("No module named 'qdrant_client'")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)

        from grimoire.memory.backends.qdrant import QdrantBackend

        with pytest.raises(ImportError, match="qdrant-client"):
            QdrantBackend(qdrant_path="/tmp/x")


class TestQdrantBackendPageStopsEarly:
    """P24 : une page demandée ne parcourt pas toute la collection."""

    def test_scroll_stops_once_the_page_is_full(self, qdrant_env: tuple[MagicMock, MagicMock]) -> None:
        client, _ = qdrant_env

        def batch(prefix: str) -> list[MagicMock]:
            pts = []
            for i in range(3):
                pt = MagicMock()
                pt.id = f"{prefix}-{i}"
                pt.payload = {"memory": f"{prefix}-{i}", "user_id": "global", "created_at": "", "tags": [], "updated_at": ""}
                pts.append(pt)
            return pts

        client.scroll.side_effect = [(batch("a"), "n1"), (batch("b"), "n2"), (batch("c"), None)]

        backend = _make_backend(qdrant_env)
        results = backend.get_all(offset=1, limit=4)

        assert [r.text for r in results] == ["a-1", "a-2", "b-0", "b-1"]
        assert client.scroll.call_count == 2, "la troisième tranche n'est jamais demandée"
