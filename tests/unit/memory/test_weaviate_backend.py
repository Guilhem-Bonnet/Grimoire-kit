"""Tests for the Weaviate memory backend reference contract."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from grimoire.memory.backends import weaviate as weaviate_module
from grimoire.memory.backends.weaviate import WeaviateBackend
from grimoire.memory.embedding import EmbeddingEngineError


def _patch_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub the shared embedder: the backend no longer knows about any engine."""
    from grimoire.memory.embedding import Embedder

    def fake_build(model: str = "", **kwargs: Any) -> Embedder:
        return Embedder(
            engine="fake",
            model_name=model or "fake/model",
            dim=2,
            _encode=lambda text: [0.1, 0.2],
        )

    monkeypatch.setattr(weaviate_module, "build_embedder", fake_build)


def test_store_adds_vector_graph_references_and_backfills_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_model(monkeypatch)
    calls: list[tuple[str, str, dict[str, Any] | None]] = []
    fixed_id = uuid.UUID("11111111-1111-4111-8111-111111111111")
    monkeypatch.setattr(weaviate_module.uuid, "uuid4", lambda: fixed_id)

    def fake_request(self: WeaviateBackend, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        calls.append((method, path, payload))
        if method == "GET" and path == "/v1/schema/GrimoireKitMemory":
            return {"properties": [{"name": "memory"}, {"name": "user_id"}]}
        return {}

    monkeypatch.setattr(WeaviateBackend, "_request_json", fake_request)

    backend = WeaviateBackend(weaviate_url="http://localhost:8080", collection="grimoire-kit-memory")
    entry = backend.store("projection contract", user_id="guilhem", tags=("memory",), metadata={"room": "architecture"})

    object_call = next(call for call in calls if call[0] == "POST" and call[1] == "/v1/objects")
    payload = object_call[2] or {}
    props = payload["properties"]
    assert payload["class"] == "GrimoireKitMemory"
    assert payload["id"] == str(fixed_id)
    assert props["source_id"] == str(fixed_id)
    assert props["weaviate_id"] == str(fixed_id)
    assert props["neo4j_memory_id"] == str(fixed_id)
    assert props["vector_backend"] == "weaviate-server"
    assert entry.metadata["weaviate_collection"] == "GrimoireKitMemory"
    assert entry.metadata["weaviate_id"] == str(fixed_id)
    assert entry.metadata["neo4j_memory_id"] == str(fixed_id)

    backfilled = {call[2]["name"] for call in calls if call[0] == "POST" and call[1].endswith("/properties") and call[2]}
    assert {"weaviate_id", "neo4j_memory_id", "vector_backend"}.issubset(backfilled)


def test_recall_prefers_weaviate_reference_properties(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_model(monkeypatch)

    def fake_request(self: WeaviateBackend, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if method == "GET" and path == "/v1/schema/GrimoireMemory":
            return {"properties": [{"name": "memory"}]}
        if method == "GET" and path.startswith("/v1/objects/GrimoireMemory/"):
            return {
                "id": "object-from-additional",
                "properties": {
                    "memory": "remember graph refs",
                    "user_id": "global",
                    "tags": ["memory"],
                    "metadata_json": "{\"room\":\"architecture\"}",
                    "source_id": "mem-1",
                    "source_collection": "qdrant-old",
                    "source_point_id": "point-1",
                    "weaviate_id": "weaviate-top-level",
                    "neo4j_memory_id": "mem-1",
                    "vector_backend": "weaviate-server",
                    "created_at": "2026-05-09T00:00:00",
                },
            }
        return {}

    monkeypatch.setattr(WeaviateBackend, "_request_json", fake_request)

    backend = WeaviateBackend(weaviate_url="http://localhost:8080", collection="GrimoireMemory")
    entry = backend.recall("mem-1")

    assert entry is not None
    assert entry.id == "mem-1"
    assert entry.metadata["weaviate_id"] == "weaviate-top-level"
    assert entry.metadata["neo4j_memory_id"] == "mem-1"
    assert entry.metadata["vector_backend"] == "weaviate-server"
    assert entry.metadata["source_collection"] == "qdrant-old"


def test_upsert_creates_stable_projection_id(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_model(monkeypatch)
    calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def fake_request(self: WeaviateBackend, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        calls.append((method, path, payload))
        if method == "GET" and path == "/v1/schema/GrimoireMemory":
            return {"properties": [{"name": "memory"}]}
        if method == "GET" and path.startswith("/v1/objects/GrimoireMemory/"):
            from urllib import error

            raise error.HTTPError(path, 404, "missing", hdrs=None, fp=None)
        return {}

    monkeypatch.setattr(WeaviateBackend, "_request_json", fake_request)

    backend = WeaviateBackend(weaviate_url="http://localhost:8080", collection="GrimoireMemory")
    entry = backend.upsert(
        "code:src/app.py",
        "code projection",
        user_id="system",
        tags=("projection",),
        metadata={"projection_kind": "code_chunk"},
    )

    object_call = next(call for call in calls if call[0] == "POST" and call[1] == "/v1/objects")
    payload = object_call[2] or {}
    props = payload["properties"]
    assert entry.id == "code:src/app.py"
    assert props["source_id"] == "code:src/app.py"
    assert props["neo4j_memory_id"] == "code:src/app.py"
    assert entry.metadata["projection_kind"] == "code_chunk"


def test_update_replaces_existing_object_with_stable_id(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_model(monkeypatch)
    calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def fake_request(self: WeaviateBackend, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        calls.append((method, path, payload))
        if method == "GET" and path == "/v1/schema/GrimoireMemory":
            return {"properties": [{"name": "memory"}]}
        if method == "GET" and path.startswith("/v1/objects/GrimoireMemory/"):
            return {
                "id": "6d0e5d81-45d4-5cc2-a190-e0b69978b0d7",
                "properties": {
                    "memory": "old",
                    "user_id": "system",
                    "tags": ["projection"],
                    "metadata_json": "{\"projection_kind\":\"code_chunk\"}",
                    "source_id": "code:src/app.py",
                    "created_at": "2026-05-09T00:00:00",
                },
            }
        return {}

    monkeypatch.setattr(WeaviateBackend, "_request_json", fake_request)

    backend = WeaviateBackend(weaviate_url="http://localhost:8080", collection="GrimoireMemory")
    updated = backend.update("code:src/app.py", text="new", tags=("projection",), metadata={"projection_kind": "code_chunk"})

    assert updated is not None
    assert updated.id == "code:src/app.py"
    # Remplacement en place (PUT) : plus de suppression suivie d'une recréation (relecture #932).
    assert not any(call[0] == "DELETE" for call in calls)
    put_call = next(call for call in calls if call[0] == "PUT" and call[1].startswith("/v1/objects/GrimoireMemory/"))
    assert (put_call[2] or {})["properties"]["source_id"] == "code:src/app.py"


class TestUpdateNeverDestroysBeforeItCanRewrite:
    """Relecture #932 : DELETE puis POST avec l'embedding calculé après = souvenir détruit si l'embedding lève."""

    @staticmethod
    def _backend(calls: list[tuple[str, str]], store: dict[str, Any], embed: Any) -> Any:
        from grimoire.memory.backends.base import MemoryEntry
        from grimoire.memory.backends.weaviate import WeaviateBackend

        backend = WeaviateBackend.__new__(WeaviateBackend)
        existing = MemoryEntry(
            id="e1", text="x", user_id="u", tags=("a",), metadata={"k": 1}, created_at="2026-01-01T00:00:00",
        )

        def request(method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
            calls.append((method, path))
            if method == "DELETE":
                store.pop("o", None)
            if method in ("POST", "PUT"):
                store["o"] = payload
            return {}

        backend.recall = lambda _i: existing  # type: ignore[method-assign]
        backend._request_json = request  # type: ignore[method-assign]
        backend._collection = "C"
        backend._object_id = lambda _i: "oid"  # type: ignore[method-assign]
        backend._entry_to_properties = lambda *a, **k: {"metadata_json": "{}"}  # type: ignore[method-assign]
        backend._embed = embed  # type: ignore[method-assign]
        return backend

    def test_a_failing_embedding_leaves_the_object_untouched(self) -> None:
        calls: list[tuple[str, str]] = []
        store: dict[str, Any] = {"o": {"original": True}}

        def boom(_text: str) -> list[float]:
            raise RuntimeError("embedding provider down")

        backend = self._backend(calls, store, boom)
        with pytest.raises(RuntimeError, match="embedding provider down"):
            backend.update("e1", metadata={"retracted": {"at": "x"}})
        assert calls == [], "aucune requête d'écriture ni de suppression avant l'embedding"
        assert store["o"] == {"original": True}

    def test_a_successful_update_replaces_in_place_without_a_deletion_window(self) -> None:
        calls: list[tuple[str, str]] = []
        store: dict[str, Any] = {}
        backend = self._backend(calls, store, lambda _t: [0.1, 0.2])
        backend.update("e1", metadata={"k": 2})
        assert [m for m, _ in calls] == ["PUT"]
        assert store["o"]["vector"] == [0.1, 0.2]


def test_get_all_stops_paging_once_the_requested_page_is_full(monkeypatch: pytest.MonkeyPatch) -> None:
    """P24 : ``get_all(offset, limit)`` ne lit pas la collection au-delà de la page demandée."""
    _patch_model(monkeypatch)
    monkeypatch.setattr(weaviate_module, "_BATCH_SIZE", 2)
    pages: list[str] = []

    def fake_request(self: WeaviateBackend, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if path.startswith("/v1/schema"):
            return {"properties": [{"name": "memory"}]}
        pages.append(path)
        if len(pages) > 3:
            return {"objects": []}  # fin de collection après trois tranches
        start = len(pages) * 2 - 2
        return {"objects": [
            {"id": f"id-{i}", "properties": {"memory": f"m-{i}", "user_id": "global"}} for i in range(start, start + 2)
        ]}

    monkeypatch.setattr(WeaviateBackend, "_request_json", fake_request)
    backend = WeaviateBackend(weaviate_url="http://localhost:8080", collection="grimoire-kit-memory")

    entries = backend.get_all(offset=1, limit=2)

    assert [e.text for e in entries] == ["m-1", "m-2"]
    assert len(pages) == 2, "la collection est lue tranche par tranche, et pas au-delà de la page"


def test_only_a_text_to_encode_needs_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """Compter, lister et relire restent possibles quand le modèle ne se charge pas."""

    def broken(*_a: Any, **_k: Any) -> Any:
        raise EmbeddingEngineError("modèle illisible")

    def fake_request(self: WeaviateBackend, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if path.startswith("/v1/objects?"):
            return {"objects": [{"id": "m-1", "properties": {"memory": "un souvenir"}}]}
        return {}

    monkeypatch.setattr(weaviate_module, "build_embedder", broken)
    monkeypatch.setattr(WeaviateBackend, "_request_json", fake_request)

    backend = WeaviateBackend(weaviate_url="http://localhost:8080")

    assert backend.count() == 1
    assert [entry.text for entry in backend.get_all()] == ["un souvenir"]
    assert backend.health_check().healthy
    for text_needed in (backend.load_model, lambda: backend.search("q"), lambda: backend.store("souvenir")):
        with pytest.raises(EmbeddingEngineError, match="modèle illisible"):
            text_needed()
