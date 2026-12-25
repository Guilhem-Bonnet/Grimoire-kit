"""Unified memory API — routes to the right backend based on config.

Usage::

    from grimoire.memory.manager import MemoryManager
    from grimoire.core.config import GrimoireConfig

    cfg = GrimoireConfig.from_yaml(Path("project-context.yaml"))
    mgr = MemoryManager.from_config(cfg, project_root=Path("."))
    mgr.store("important fact")
    results = mgr.search("important")
"""

from __future__ import annotations

import contextlib
import logging
import os
import time
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from grimoire.core.config import GrimoireConfig
from grimoire.core.exceptions import GrimoireMemoryError
from grimoire.memory.backends.base import BackendStatus, MemoryBackend, MemoryEntry
from grimoire.memory.gestures import MemoryGesturesMixin
from grimoire.memory.hot import HotMemoryStatus, RedisHotMemory
from grimoire.memory.journal import WriteContext, record_change, resolve_write_context
from grimoire.memory.knowledge import FreshnessState, annotate, order_for_serving, stamp_write
from grimoire.memory.profiles import VECTOR_BACKENDS
from grimoire.memory.retrieval import CooldownGuardedBackend, LiveOnlySearch
from grimoire.memory.sidecar import DiaryRecord, KnowledgeFact, MemorySidecar
from grimoire.memory.supersession import (
    SUPERSEDED_KEY,
    drop_unserved,
    is_retracted,
    search_live,
    supersession_state,
)
from grimoire.memory.taxonomy import build_taxonomy, entry_matches_filters, normalize_palace_metadata
from grimoire.memory.validation import MemoryWritePolicy, ValidatedWrite, validate_memory_write
from grimoire.providers.state import cooling_down_entry, record_failure, record_success

logger = logging.getLogger(__name__)

#: Typed collections of the agent memory protocol (parity with mem0-bridge).
MEMORY_TYPES: tuple[str, ...] = (
    "shared-context",
    "decisions",
    "agent-learnings",
    "failures",
    "stories",
)

# Backend identifiers matching MemoryConfig.backend values
_BACKEND_LOCAL = "local"
_BACKEND_LEXICAL = "lexical"
_BACKEND_TANTIVY = "tantivy-local"
_BACKEND_QDRANT_LOCAL = "qdrant-local"
_BACKEND_QDRANT_SERVER = "qdrant-server"
_BACKEND_WEAVIATE_SERVER = "weaviate-server"
_BACKEND_MEMPALACE = "mempalace"
_BACKEND_OLLAMA = "ollama"
_BACKEND_AUTO = "auto"

#: Backends dont l'indisponibilité paie un vrai délai réseau par appel (5 s
#: Qdrant, 10 s Weaviate — voir leurs clients respectifs) et mérite donc le
#: même refroidissement que la cascade de dispatch LLM
#: (``providers/state.py``, réutilisé tel quel avec un nouvel identifiant
#: ``memory:<kind>``). Qdrant en mode local (fichier embarqué, pas de
#: serveur) n'a pas ce risque — un échec y a une autre cause (verrou de
#: fichier, dimension de collection...) qu'un refroidissement réseau ne
#: doit pas masquer, donc il en est exclu.
_COOLDOWN_BACKEND_KIND: dict[str, str] = {
    _BACKEND_QDRANT_SERVER: "qdrant",
    _BACKEND_WEAVIATE_SERVER: "weaviate",
}

#: Délai maximal accordé à chacune des sondes réseau de
#: :meth:`MemoryManager.health_check` (backend vectoriel, Redis, Neo4j). Voir
#: la docstring de cette méthode pour la justification du chiffre.
DEFAULT_PROBE_TIMEOUT_SECONDS = 0.3

#: Délai maximal accordé à la CONSTRUCTION du graphe Neo4j (``ensure_schema``,
#: plusieurs ``CREATE CONSTRAINT`` — plus qu'un ping). Plus généreux que
#: :data:`DEFAULT_PROBE_TIMEOUT_SECONDS` : un serveur joignable mais qui
#: démarre encore doit avoir le temps de répondre à ce DDL ponctuel.
DEFAULT_GRAPH_INIT_TIMEOUT_SECONDS = 3.0

# Vector backends that benefit from a lexical companion index. Declared in
# grimoire.memory.profiles so the setup and the runtime agree on which
# compositions can actually fuse two rankings.
_VECTOR_BACKENDS = VECTOR_BACKENDS


def _best_local_backend() -> str:
    """FTS5 BM25 when the bundled SQLite supports it, keyword JSON otherwise."""
    from grimoire.memory.backends.lexical import fts5_available

    return _BACKEND_LEXICAL if fts5_available() else _BACKEND_LOCAL


def _resolve_auto(config: GrimoireConfig) -> str:
    """Determine the best backend when ``backend: auto``."""
    mem = config.memory
    if mem.retrieval_mode == "lexical" or not mem.vector_database:
        return _best_local_backend()
    if mem.weaviate_url:
        return _BACKEND_WEAVIATE_SERVER
    if mem.ollama_url:
        return _BACKEND_OLLAMA
    if mem.qdrant_url:
        return _BACKEND_QDRANT_SERVER
    return _best_local_backend()


def _embedding_kwargs(mem: Any) -> dict[str, Any]:
    """Embedding options shared by every engine-backed vector backend."""
    return {
        "embedding_cache_dir": mem.embedding_cache_dir,
        "embedding_model_path": mem.embedding_model_path,
        "embedding_offline": mem.embedding_offline,
    }


def _qdrant_location(url: str, root: Path) -> tuple[str, str]:
    """``("qdrant_url", serveur)`` ou ``("qdrant_path", dossier)`` : où vit le store vectoriel du projet *root*.

    Le dossier s'ouvrait dans ``./qdrant_data`` : une commande lancée d'un sous-dossier trouvait une mémoire
    vide, et les projets d'un même cockpit partageaient la leur. Un store déjà écrit à la racine y reste.
    """
    if url := url or os.environ.get("GRIMOIRE_QDRANT_URL", ""):
        return "qdrant_url", url
    if forced := os.environ.get("GRIMOIRE_QDRANT_PATH", ""):
        return "qdrant_path", str(Path(forced).resolve())
    former = root / "qdrant_data"  # ``meta.json`` : un store local, pas les données d'un serveur Qdrant du projet
    kept = (former / "meta.json").is_file()
    return "qdrant_path", str(former if kept else root / "_grimoire" / "_memory" / "qdrant_data")


def _qdrant_store(url: str, root: Path) -> dict[str, str]:
    """L'argument qui ouvre ce store ; le dossier du projet s'ignore lui-même dans Git, il contient la mémoire."""
    kind, where = _qdrant_location(url, root)
    if kind == "qdrant_path" and not os.environ.get("GRIMOIRE_QDRANT_PATH", ""):
        Path(where).mkdir(parents=True, exist_ok=True)
        ignore = Path(where) / ".gitignore"
        if not ignore.exists():
            ignore.write_text("*\n", encoding="utf-8")
    return {kind: where}


def _create_backend(config: GrimoireConfig, project_root: Path | None = None) -> MemoryBackend:
    """Instantiate the right backend from config.

    Parameters
    ----------
    config :
        Validated Grimoire configuration.
    project_root :
        Explicit project root. When ``None``, falls back to cwd (legacy
        behaviour) but this is discouraged — always pass a root.
    """
    mem = config.memory
    backend_id = mem.backend if mem.backend != _BACKEND_AUTO else _resolve_auto(config)
    root = (project_root or Path()).resolve()

    if backend_id == _BACKEND_LOCAL:
        from grimoire.memory.backends.local import LocalMemoryBackend

        memory_dir = root / "_grimoire" / "_memory"
        memory_dir.mkdir(parents=True, exist_ok=True)
        return LocalMemoryBackend(memory_dir / f"{mem.collection_prefix}.json")

    if backend_id == _BACKEND_LEXICAL:
        return _create_lexical_backend(mem.collection_prefix, root)

    if backend_id == _BACKEND_TANTIVY:
        from grimoire.memory.backends.tantivy_local import TantivyMemoryBackend

        memory_dir = root / "_grimoire" / "_memory"
        memory_dir.mkdir(parents=True, exist_ok=True)
        return TantivyMemoryBackend(memory_dir / f"{mem.collection_prefix}_tantivy")

    if backend_id == _BACKEND_QDRANT_LOCAL:
        from grimoire.memory.backends.qdrant import QdrantBackend

        kwargs: dict[str, Any] = {"collection": mem.collection_prefix, **_qdrant_store("", root)}
        if mem.embedding_model:
            kwargs["embedding_model"] = mem.embedding_model
        kwargs.update(_embedding_kwargs(mem))
        return QdrantBackend(**kwargs)

    if backend_id == _BACKEND_QDRANT_SERVER:
        from grimoire.memory.backends.qdrant import QdrantBackend

        kwargs = {
            "collection": mem.collection_prefix,
            "qdrant_url": mem.qdrant_url,
        }
        if mem.embedding_model:
            kwargs["embedding_model"] = mem.embedding_model
        kwargs.update(_embedding_kwargs(mem))
        return QdrantBackend(**kwargs)

    if backend_id == _BACKEND_WEAVIATE_SERVER:
        from grimoire.memory.backends.weaviate import WeaviateBackend

        kwargs = {
            "collection": mem.weaviate_collection or mem.collection_prefix,
            "weaviate_url": mem.weaviate_url,
            "api_key_env": mem.weaviate_api_key_env,
        }
        if mem.embedding_model:
            kwargs["embedding_model"] = mem.embedding_model
        kwargs.update(_embedding_kwargs(mem))
        return WeaviateBackend(**kwargs)

    if backend_id == _BACKEND_MEMPALACE:
        from grimoire.memory.backends.mempalace import MemPalaceBackend

        palace_path = mem.mempalace_path or str(root / "_grimoire" / "_memory" / "mempalace")
        return MemPalaceBackend(palace_path=palace_path)

    if backend_id == _BACKEND_OLLAMA:
        from grimoire.memory.backends.ollama import OllamaBackend

        kwargs = {"collection": mem.collection_prefix, **_qdrant_store(mem.qdrant_url, root)}
        if mem.ollama_url:
            kwargs["ollama_url"] = mem.ollama_url
        if mem.embedding_model:
            kwargs["embedding_model"] = mem.embedding_model
        # OllamaBackend embeds over HTTP: the local-engine options do not apply.
        return OllamaBackend(**kwargs)

    raise GrimoireMemoryError(f"Unknown memory backend: {backend_id}")


def store_identity(config: GrimoireConfig, project_root: Path | None = None) -> tuple[str, str]:
    """Identité ``(emplacement, collection)`` du store que :func:`_create_backend`
    ouvrirait — URL du serveur ou chemin résolu sur disque — sans rien ouvrir.

    Deux projets qui partagent la même identité lisent le même store : un
    agrégat de flotte ne doit compter ses entrées qu'une fois. Suit les mêmes
    replis (variables d'environnement, chemins par défaut) que les backends.
    """
    mem = config.memory
    backend_id = mem.backend if mem.backend != _BACKEND_AUTO else _resolve_auto(config)
    root = (project_root or Path()).resolve()
    memory_dir = root / "_grimoire" / "_memory"
    prefix = mem.collection_prefix

    if backend_id == _BACKEND_LOCAL:
        return str(memory_dir / f"{prefix}.json"), prefix
    if backend_id == _BACKEND_LEXICAL:
        return str(memory_dir / f"{prefix}_lexical.sqlite3"), prefix
    if backend_id == _BACKEND_TANTIVY:
        return str(memory_dir / f"{prefix}_tantivy"), prefix
    if backend_id == _BACKEND_QDRANT_LOCAL:
        return _qdrant_location("", root)[1].rstrip("/"), prefix
    if backend_id in (_BACKEND_QDRANT_SERVER, _BACKEND_OLLAMA):
        return _qdrant_location(mem.qdrant_url, root)[1].rstrip("/"), prefix
    if backend_id == _BACKEND_WEAVIATE_SERVER:
        return mem.weaviate_url.rstrip("/"), mem.weaviate_collection or prefix
    if backend_id == _BACKEND_MEMPALACE:
        palace_path = mem.mempalace_path or str(memory_dir / "mempalace")
        return str(Path(palace_path).expanduser().resolve()), ""
    return f"{backend_id}:{root}", prefix


def _create_lexical_backend(collection_prefix: str, root: Path) -> MemoryBackend:
    """FTS5 lexical backend at the standard path, migrating any legacy JSON store."""
    from grimoire.memory.backends.lexical import LexicalMemoryBackend

    memory_dir = root / "_grimoire" / "_memory"
    memory_dir.mkdir(parents=True, exist_ok=True)
    return LexicalMemoryBackend(
        memory_dir / f"{collection_prefix}_lexical.sqlite3",
        legacy_json=memory_dir / f"{collection_prefix}.json",
    )


def _create_lexical_companion(config: GrimoireConfig, backend_id: str, root: Path) -> MemoryBackend | None:
    """Lexical companion index for hybrid (vector + BM25) retrieval.

    Created for every vector backend when FTS5 is available; the companion
    mirrors writes so :meth:`MemoryManager.hybrid_search` can fuse both
    rankings.  It used to require ``retrieval_mode == "vector"`` exactly,
    which silently excluded every other declared mode — including ``hybrid``,
    the one mode whose entire purpose is to fuse.  Only ``none`` opts out.
    """
    from grimoire.memory.backends.lexical import fts5_available

    if backend_id not in _VECTOR_BACKENDS or config.memory.retrieval_mode == "none":
        return None
    if not fts5_available():
        return None
    try:
        return _create_lexical_backend(config.memory.collection_prefix, root)
    except Exception:
        return None


def _wants_neo4j_graph(config: GrimoireConfig) -> bool:
    mem = config.memory
    return any(
        layer == "neo4j"
        for layer in (
            mem.knowledge_graph,
            mem.memory_graph,
            mem.code_graph,
            mem.task_memory,
        )
    )


def _create_memory_graph(config: GrimoireConfig) -> tuple[Any | None, str]:
    """Create the optional Neo4j graph projection if configured and available."""
    if not _wants_neo4j_graph(config):
        return None, ""
    mem = config.memory
    if not mem.neo4j_uri:
        return None, "Neo4j graph sync disabled: neo4j_uri is empty"
    password = os.environ.get(mem.neo4j_password_env, "")
    if not password:
        return None, f"Neo4j graph sync disabled: {mem.neo4j_password_env} is not set"
    try:
        from grimoire.memory.neo4j_graph import Neo4jMemoryGraph

        return Neo4jMemoryGraph(
            uri=mem.neo4j_uri,
            user=mem.neo4j_user,
            password=password,
            database=mem.neo4j_database,
            project=config.project.name,
        ), ""
    except ImportError as exc:
        return None, f"Neo4j graph sync disabled: {exc}"
    except Exception as exc:
        return None, f"Neo4j graph sync unavailable: {exc}"


def _create_memory_graph_bounded(
    config: GrimoireConfig, *, timeout: float = DEFAULT_GRAPH_INIT_TIMEOUT_SECONDS
) -> tuple[Any | None, str]:
    """Bound :func:`_create_memory_graph` — its constructor is not a probe.

    ``Neo4jMemoryGraph.__init__`` ne se connecte plus (le schéma est posé à la
    première écriture, avec un pilote borné à quelques secondes et un
    disjoncteur : après un échec, les écritures suivantes ne repaient pas le
    délai). Cette borne reste le garde-fou d'un constructeur tiers ou d'un
    pilote qui bloquerait : au-delà de *timeout*, l'appelant abandonne et
    rapporte le graphe indisponible, la construction poursuivant sans témoin.
    """
    from concurrent.futures import ThreadPoolExecutor
    from concurrent.futures import TimeoutError as FutureTimeoutError

    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="grimoire-memory-graph-init")
    try:
        future = pool.submit(_create_memory_graph, config)
        try:
            return future.result(timeout=timeout)
        except FutureTimeoutError:
            return None, (
                f"Neo4j graph sync unavailable: construction timed out after {timeout}s "
                "(server unreachable or too slow to answer)"
            )
    finally:
        pool.shutdown(wait=False)


def _redis_namespace(config: GrimoireConfig) -> str:
    """Per-project Redis key prefix, never the shared ``grimoire`` default.

    A Redis instance is routinely shared across projects on the same machine
    (see #527 — a Forge instance found itself sharing ``redis://localhost:
    6379/0`` with an unrelated project's container). ``collection_prefix`` is
    already the per-project slug ``memory up`` writes; the only gap was a
    project that never went through it and kept the dataclass default, which
    would collide with any other project in the same situation.
    """
    prefix = config.memory.collection_prefix
    if prefix and prefix != "grimoire":
        return prefix
    slug = "".join(char if char.isalnum() else "_" for char in (config.project.name or "grimoire").lower()).strip("_")
    return slug or "grimoire"


def _create_hot_memory(config: GrimoireConfig) -> tuple[RedisHotMemory | None, str]:
    """Create optional hot-memory adapter without making it a durable dependency."""
    mem = config.memory
    if mem.short_term_backend != "redis":
        return None, ""
    if not mem.redis_url:
        return None, "Redis hot memory disabled: memory.redis_url is empty"
    try:
        return RedisHotMemory(
            mem.redis_url,
            namespace=_redis_namespace(config),
        ), ""
    except (RuntimeError, ValueError) as exc:
        return None, f"Redis hot memory unavailable: {exc}"


class MemoryManager(MemoryGesturesMixin):
    """Unified API wrapping whichever backend the project configures.

    Create via :meth:`from_config` or :meth:`from_backend`.
    """

    def __init__(
        self,
        backend: MemoryBackend,
        *,
        project_name: str = "grimoire",
        auto_enrich: bool = False,
        sidecar: MemorySidecar | None = None,
        memory_graph: Any | None = None,
        graph_sync_issue: str = "",
        hot_memory: RedisHotMemory | None = None,
        hot_memory_issue: str = "",
        lexical_companion: MemoryBackend | None = None,
        write_policy: MemoryWritePolicy | None = None,
        project_root: Path | None = None,
        cooldown_backend_kind: str = "",
        backend_id: str = "",
    ) -> None:
        self._backend = backend
        # Identifiant résolu du backend (``auto`` déjà tranché) : c'est lui que
        # porte un statut de sonde expirée, jamais le nom du projet.
        self._backend_id = backend_id
        self._project_name = project_name
        self._auto_enrich = auto_enrich
        self._sidecar = sidecar
        self._memory_graph = memory_graph
        self._graph_sync_issue = graph_sync_issue
        self._hot_memory = hot_memory
        self._hot_memory_issue = hot_memory_issue
        self._lexical_companion = lexical_companion
        #: Extraits « source disparue » écartés au dernier appel de lecture.
        self.hidden_stale = 0
        # Racine du projet, pour invalider le cache de statut mémoire
        # (grimoire.memory.health_cache) sur toute écriture. ``None`` pour un
        # manager construit via ``from_backend`` (pas de notion de projet) —
        # l'invalidation devient alors un no-op, jamais une erreur.
        self._project_root = project_root
        # Défaut sûr : redaction requise, refus du contenu qui se donne pour
        # une consigne. Un manager construit sans politique n'est pas un
        # manager sans frontière.
        self._write_policy = write_policy or MemoryWritePolicy()
        # Identifiant providers.state (``memory:qdrant``, ``memory:weaviate``)
        # pour les backends distants dont l'indisponibilité mérite un
        # refroidissement (voir ``_COOLDOWN_BACKEND_KIND``) — ``None`` sans
        # racine de projet (pas de fichier d'état possible, ``from_backend``)
        # ou pour un backend local/lexical (pas ce risque réseau).
        self._cooldown_provider_id: str | None = (
            f"memory:{cooldown_backend_kind}" if cooldown_backend_kind and project_root is not None else None
        )

    @classmethod
    def from_config(cls, config: GrimoireConfig, *, project_root: Path | None = None) -> MemoryManager:
        """Auto-create the right backend from project config.

        Parameters
        ----------
        config :
            Validated Grimoire configuration.
        project_root :
            Explicit project root directory.  Strongly recommended so
            that the local backend writes to the correct location.
        """
        try:
            backend = _create_backend(config, project_root)
        except ImportError as exc:
            raise GrimoireMemoryError(
                f"Missing dependency for memory backend '{config.memory.backend}': {exc}"
            ) from exc
        except Exception as exc:
            raise GrimoireMemoryError(f"Failed to initialise memory backend: {exc}") from exc
        root = (project_root or Path()).resolve()
        mem = config.memory
        backend_id = mem.backend if mem.backend != _BACKEND_AUTO else _resolve_auto(config)
        sidecar = MemorySidecar(root / "_grimoire" / "_memory" / "palace_sidecar.sqlite3")
        memory_graph, graph_sync_issue = _create_memory_graph_bounded(config)
        hot_memory, hot_memory_issue = _create_hot_memory(config)
        return cls(
            backend,
            project_name=config.project.name,
            auto_enrich=True,
            sidecar=sidecar,
            memory_graph=memory_graph,
            graph_sync_issue=graph_sync_issue,
            hot_memory=hot_memory,
            hot_memory_issue=hot_memory_issue,
            lexical_companion=_create_lexical_companion(config, backend_id, root),
            write_policy=MemoryWritePolicy.from_project(root),
            project_root=root,
            cooldown_backend_kind=_COOLDOWN_BACKEND_KIND.get(backend_id, ""),
            backend_id=backend_id,
        )

    @classmethod
    def from_backend(cls, backend: MemoryBackend) -> MemoryManager:
        """Wrap an already-instantiated backend."""
        return cls(backend)

    # ── Delegated API ─────────────────────────────────────────────────────

    @property
    def backend(self) -> MemoryBackend:
        """The underlying backend instance."""
        return self._backend

    @property
    def sidecar(self) -> MemorySidecar | None:
        """The optional structured-memory sidecar."""
        return self._sidecar

    @property
    def memory_graph(self) -> Any | None:
        """The optional Neo4j graph projection adapter."""
        return self._memory_graph

    @property
    def hot_memory(self) -> RedisHotMemory | None:
        """The optional Redis hot-memory adapter."""
        return self._hot_memory

    def _prepare_metadata(
        self,
        metadata: dict[str, Any] | None,
        *,
        user_id: str,
        tags: tuple[str, ...],
    ) -> dict[str, Any] | None:
        if not self._auto_enrich:
            return metadata
        return normalize_palace_metadata(
            metadata,
            project_name=self._project_name,
            user_id=user_id,
            tags=tags,
        )

    def _validated(
        self,
        text: str,
        *,
        user_id: str,
        tags: tuple[str, ...],
        metadata: dict[str, Any] | None,
        emitter: str = "",
        content_origin: str = "authored",
    ) -> ValidatedWrite:
        """Enrichir puis valider — l'unique porte de tous les chemins d'écriture.

        ``store``, ``remember``, ``upsert``, ``store_many`` et ``update``
        passent tous par ici. La revue adversariale de la PR #324 a montré
        pourquoi : ``store`` validait, ``remember`` non, et ``remember`` est le
        chemin de ``grimoire memory remember`` et de ``missions/recall.py`` — une
        clé AWS et un « ignore all previous instructions » s'y stockaient sans
        refus. Un garde qu'un seul chemin sur cinq traverse n'est pas un garde.
        """
        normalized = self._prepare_metadata(metadata, user_id=user_id, tags=tags)
        # La provenance est une garantie du manager, pas une exigence faite aux
        # appelants : un manager construit par `from_backend` n'enrichit pas, et
        # exiger de lui les champs que l'enrichissement pose reviendrait à
        # refuser les projections légitimes. On les pose donc ici, de sorte que
        # toute écriture passée par le manager porte sa provenance.
        stamped = dict(normalized or {})
        stamped.setdefault("project_name", self._project_name or "grimoire")
        stamped.setdefault("source_kind", "memory")
        stamped = stamp_write(stamped, self._project_root)
        return validate_memory_write(
            text,
            metadata=stamped,
            emitter=emitter,
            policy=self._write_policy,
            content_origin=content_origin,
        )

    def store(
        self,
        text: str,
        *,
        user_id: str = "",
        tags: tuple[str, ...] = (),
        metadata: dict[str, Any] | None = None,
        emitter: str = "",
        content_origin: str = "authored",
        actor: str = "",
        session_id: str = "",
        task_ref: str = "",
        reason: str = "",
    ) -> MemoryEntry:
        """Écrire une mémoire, après la frontière de confiance.

        La validation court **avant** ``backend.store`` : un contenu hors
        schéma, surdimensionné ou qui se donne pour une consigne système ne
        touche jamais le stockage, et le refus est une
        :class:`~grimoire.memory.validation.MemoryWriteRefusedError` nommée. La
        redaction, quand la politique du projet la déclare ``required``,
        s'exécute ici et laisse sa trace dans les métadonnées.
        """
        context = self._write_context(actor, session_id, task_ref)
        validated = self._validated(
            text, user_id=user_id, tags=tags, metadata={**(metadata or {}), **context.as_metadata()},
            emitter=emitter, content_origin=content_origin,
        )
        entry = self._backend.store(
            validated.text, user_id=user_id, tags=tags, metadata=validated.metadata
        )
        self._sync_memory(entry)
        record_change(
            self._project_root, op="store", context=context, after_id=entry.id,
            content=validated.text, reason=reason,
        )
        return entry

    def _write_context(self, actor: str, session_id: str, task_ref: str) -> WriteContext:
        """Provenance de l'écriture : arguments explicites, sinon session et claim actifs."""
        return resolve_write_context(
            self._project_root, actor=actor, session_id=session_id, task_ref=task_ref,
        )

    def recall(self, entry_id: str) -> MemoryEntry | None:
        return self._backend.recall(entry_id)

    def _cooldown_reason(self) -> str | None:
        """``None`` si le backend peut être appelé maintenant, sinon un motif nommé.

        Un seul point de lecture de ``providers.state`` pour :meth:`search` et
        :class:`CooldownGuardedBackend` (chemin hybride) — même
        refroidissement, jamais deux calculs qui pourraient diverger.
        """
        if self._cooldown_provider_id is None or self._project_root is None:
            return None
        entry = cooling_down_entry(self._project_root, self._cooldown_provider_id, now=datetime.now(UTC))
        if entry is None:
            return None
        until = entry.cooldown_until.isoformat(timespec="seconds") if entry.cooldown_until else "?"
        kind = self._cooldown_provider_id.split(":", 1)[-1]
        return f"backend {kind} refroidi jusqu'à {until}"

    def _guarded_backend_search(self, query: str, *, user_id: str = "", limit: int = 5) -> list[MemoryEntry]:
        """L'appel réel à ``self._backend.search``, refroidissement tenu à jour.

        Un backend distant en refroidissement (échecs récents, voir
        ``providers/state.py``) n'est jamais rappelé : dégradé silencieux —
        liste vide, raison nommée dans les logs — jamais une exception qui
        remonterait au cockpit ou au client MCP. Hors refroidissement,
        l'appel réel est tenté ; un échec pose (ou allonge) le
        refroidissement puis se propage tel quel — le tout premier échec
        d'un incident n'est jamais masqué, seuls les suivants, tant que la
        fenêtre est ouverte, le sont.
        """
        reason = self._cooldown_reason()
        if reason is not None:
            logger.warning("recherche mémoire ignorée : %s", reason)
            return []
        if self._cooldown_provider_id is None or self._project_root is None:
            return self._backend.search(query, user_id=user_id, limit=limit)
        try:
            result = self._backend.search(query, user_id=user_id, limit=limit)
        except Exception:
            record_failure(self._project_root, self._cooldown_provider_id, kind="backend_unreachable")
            raise
        record_success(self._project_root, self._cooldown_provider_id)
        return result

    def search(
        self, query: str, *, user_id: str = "", limit: int = 5, include_superseded: bool = False,
        include_stale: bool = False, include_retracted: bool = False,
    ) -> list[MemoryEntry]:
        """Recherche ; les souvenirs remplacés (``superseded_by``) et retirés (``retracted``) sont exclus par défaut."""
        raw = search_live(
            lambda size: self._guarded_backend_search(query, user_id=user_id, limit=size),
            limit,
            self.recall,
            include_superseded=include_superseded,
            include_retracted=include_retracted,
        )
        served = self._serve(raw, limit=limit, include_stale=include_stale)
        self.journal_read("search", query, served, filters={
            "limit": limit, "user_id": user_id, "include_superseded": include_superseded,
            "include_retracted": include_retracted, "include_stale": include_stale,
        })
        return served

    def _serve(self, entries: list[MemoryEntry], *, limit: int, include_stale: bool) -> list[MemoryEntry]:
        """Fiche et fraîcheur calculées à la lecture ; source disparue non servie par défaut.

        ``hidden_stale`` garde le nombre d'extraits écartés au dernier appel :
        un résultat écarté ne disparaît jamais sans que l'appelant puisse le dire.
        """
        served = annotate(entries, self._project_root, project=self._project_name)
        self.hidden_stale = 0
        if not include_stale:
            kept = [e for e in served if e.freshness != FreshnessState.SOURCE_DISPARUE]
            self.hidden_stale = len(served) - len(kept)
            served = kept
        return order_for_serving(served)[:limit]

    # ── Hybrid retrieval (vector + lexical BM25, RRF fusion) ─────────────────

    @property
    def lexical_companion(self) -> MemoryBackend | None:
        """The optional lexical companion index used for hybrid retrieval."""
        return self._lexical_companion

    @property
    def prefers_hybrid(self) -> bool:
        """Whether fusion is the better default read path for this project.

        True exactly when a lexical companion exists — which is to say when
        there are two rankings to fuse.  Read surfaces use this instead of
        defaulting everyone to single-backend search.
        """
        return self._lexical_companion is not None

    def hybrid_search(
        self, query: str, *, user_id: str = "", limit: int = 5, include_superseded: bool = False,
        include_stale: bool = False, include_retracted: bool = False,
    ) -> list[MemoryEntry]:
        """Fuse vector and lexical rankings via RRF.

        Falls back to plain :meth:`search` when no lexical companion is
        configured (local/lexical primaries already are lexical). Les
        souvenirs remplacés sont exclus de chaque classement avant la fusion
        sauf ``include_superseded``, les retirés sauf ``include_retracted``.
        """
        if self._lexical_companion is None:
            return self.search(
                query, user_id=user_id, limit=limit, include_superseded=include_superseded,
                include_stale=include_stale, include_retracted=include_retracted,
            )
        from grimoire.memory.retrieval import HybridRetriever

        # HybridRetriever n'appelle que `.search()` sur chaque entrée — le
        # cast reflète cette interface réduite, pas une vraie implémentation
        # de MemoryBackend (voir CooldownGuardedBackend).
        vector: Any = CooldownGuardedBackend(self)
        lexical: Any = self._lexical_companion
        flags = {"include_superseded": include_superseded, "include_retracted": include_retracted}
        if not (include_superseded and include_retracted):
            vector = LiveOnlySearch(vector, self.recall, **flags)
            lexical = LiveOnlySearch(lexical, self.recall, verify_primary=True, **flags)
        retriever = HybridRetriever([
            ("vector", cast(MemoryBackend, vector)),
            ("lexical", cast(MemoryBackend, lexical)),
        ])
        fused = retriever.search(query, user_id=user_id, limit=limit * 2)
        served = self._serve(fused, limit=limit, include_stale=include_stale)
        self.journal_read(
            "hybrid", query, served, lanes=retriever.lanes,
            filters={"limit": limit, "user_id": user_id, "include_stale": include_stale, **flags},
        )
        return served

    def reindex_lexical_companion(self) -> int:
        """Backfill the lexical companion from the primary backend.

        Returns the number of entries mirrored; 0 when no companion is
        configured.  Use after enabling hybrid retrieval on a project with
        pre-existing memories.
        """
        if self._lexical_companion is None:
            return 0
        mirrored = 0
        for entry in self._backend.get_all():
            self._lexical_companion.upsert(
                entry.id, entry.text, user_id=entry.user_id, tags=entry.tags, metadata=dict(entry.metadata),
            )
            mirrored += 1
        return mirrored

    # ── Typed memory protocol (parity with legacy mem0-bridge, ADR-003) ──────

    def typed_entry_id(self, agent: str, text: str) -> str:
        """Deterministic UUID5 — idempotent upsert key on (project, agent, text[:150]).

        Mirrors the legacy mem0-bridge convention so both paths deduplicate
        the same way during the shell → SDK transition.
        """
        seed = f"grimoire-{self._project_name}:{agent}:{text[:150]}"
        return str(uuid.uuid5(uuid.NAMESPACE_DNS, seed))

    def remember(
        self,
        type_: str,
        agent: str,
        text: str,
        *,
        tags: tuple[str, ...] = (),
        source: str = "",
    ) -> MemoryEntry:
        """Typed, idempotent memory write (agent protocol).

        ``source`` (chemin, ``task:<id>``, ``session:<id>``, ``commit:<sha>``)
        dit d'où vient le fait ; sans lui c'est une saisie libre, jamais ``à jour``.

        Same text from the same agent always maps to the same entry id: backends
        with ``upsert`` replace in place; others fall back to a duplicate lookup
        before storing, so repeated writes never create duplicates.
        """
        if type_ not in MEMORY_TYPES:
            msg = f"Invalid memory type {type_!r}. Valid: {', '.join(MEMORY_TYPES)}"
            raise GrimoireMemoryError(msg)
        entry_id = self.typed_entry_id(agent, text)
        metadata = {"type": type_, "agent": agent, "dedup_key": entry_id}
        if source:
            metadata["source_uri"] = source
        validated = self._validated(text, user_id=agent, tags=tags, metadata=metadata, emitter="agent")
        text, normalized = validated.text, self.carry_state_marks(entry_id, validated.metadata)
        try:
            entry = self._backend.upsert(entry_id, text, user_id=agent, tags=tags, metadata=normalized)
        except NotImplementedError:
            existing = self._find_typed_duplicate(entry_id, text, agent)
            if existing is not None:
                return existing
            entry = self._backend.store(text, user_id=agent, tags=tags, metadata=normalized)
        self._sync_memory(entry)
        return entry

    def _find_typed_duplicate(self, dedup_key: str, text: str, agent: str) -> MemoryEntry | None:
        """Best-effort dedup for backends without ``upsert``."""
        recalled = self._backend.recall(dedup_key)
        if recalled is not None:
            return recalled
        for candidate in self._backend.search(text[:150], user_id=agent, limit=10):
            if candidate.metadata.get("dedup_key") == dedup_key or candidate.text == text:
                return candidate
        return None

    def recall_typed(
        self,
        query: str,
        *,
        type_: str = "",
        agent: str = "",
        limit: int = 5,
        include_superseded: bool = False,
        include_retracted: bool = False,
        task_ref: str = "",
        log_read: bool = True,
    ) -> list[MemoryEntry]:
        """Search memories written via :meth:`remember`, filtered by type/agent.

        Remplacés et retirés sont exclus par défaut. ``log_read=False`` laisse
        l'appelant (le rappel de tâche) écrire lui-même un reçu unique.
        """
        if type_ and type_ not in MEMORY_TYPES:
            msg = f"Invalid memory type {type_!r}. Valid: {', '.join(MEMORY_TYPES)}"
            raise GrimoireMemoryError(msg)
        candidates = drop_unserved(
            self._backend.search(query, user_id=agent, limit=max(limit * 4, limit)), self.recall,
            include_superseded=include_superseded, include_retracted=include_retracted,
        )
        results: list[MemoryEntry] = []
        for entry in candidates:
            if type_ and entry.metadata.get("type") != type_ and entry.metadata.get("memory_type") != type_:
                continue
            results.append(entry)
            if len(results) >= limit:
                break
        if log_read:
            self.journal_read("typed", query, results, task_ref=task_ref, filters={
                "limit": limit, "type": type_, "agent": agent,
                "include_superseded": include_superseded, "include_retracted": include_retracted,
            })
        return results

    def search_taxonomy(
        self,
        query: str,
        *,
        user_id: str = "",
        limit: int = 5,
        wing: str = "",
        hall: str = "",
        room: str = "",
        include_superseded: bool = False,
        include_stale: bool = False,
        include_retracted: bool = False,
    ) -> list[MemoryEntry]:
        filters = {"wing": wing, "hall": hall, "room": room}
        search_filtered = getattr(self._backend, "search_filtered", None)
        if callable(search_filtered):
            def fetch(size: int) -> list[MemoryEntry]:
                return cast(list[MemoryEntry], search_filtered(query, user_id=user_id, limit=size, filters=filters))
        else:
            def fetch(size: int) -> list[MemoryEntry]:
                candidates = self._backend.search(query, user_id=user_id, limit=max(size * 10, size))
                return [
                    entry
                    for entry in candidates
                    if entry_matches_filters(entry, wing=wing, hall=hall, room=room)
                ][:size]
        raw = search_live(
            fetch, limit, self.recall, include_superseded=include_superseded, include_retracted=include_retracted,
        )
        served = self._serve(raw, limit=limit, include_stale=include_stale)
        self.journal_read("taxonomy", query, served, filters={
            "limit": limit, "user_id": user_id, **{k: v for k, v in filters.items() if v},
            "include_superseded": include_superseded, "include_retracted": include_retracted,
            "include_stale": include_stale,
        })
        return served

    def supersede(
        self,
        old_id: str,
        new_id: str,
        *,
        actor: str = "",
        session_id: str = "",
        task_ref: str = "",
        reason: str = "",
        journal_extra: Mapping[str, Any] | None = None,
    ) -> MemoryEntry | None:
        """Marque ``old_id`` comme remplacé par ``new_id`` (métadonnées conservées).

        Refuse un remplaçant inconnu, identique, déjà remplacé lui-même (le
        renvoi doit viser le dernier maillon) ou dont la chaîne revient sur
        ``old_id`` (cycle) : un renvoi de ce genre ferait disparaître le
        souvenir de la recherche sans rien servir à sa place. Renvoie ``None``
        quand ``old_id`` n'existe pas.
        """
        if old_id == new_id:
            raise GrimoireMemoryError("Un souvenir ne peut pas se remplacer lui-même.")
        replacement = self._backend.recall(new_id)
        if replacement is None:
            raise GrimoireMemoryError(f"Remplaçant introuvable : {new_id!r}.")
        self._require_own_project(replacement)
        if is_retracted(replacement):
            raise GrimoireMemoryError(f"Remplaçant retiré : {new_id!r} ; le rétablir ou viser un autre souvenir.")
        self._refuse_cycle_or_replaced(old_id, replacement)
        existing = self._backend.recall(old_id)
        if existing is None:
            return None
        self._require_own_project(existing)
        context = self._write_context(actor, session_id, task_ref)
        updated = self._apply_update(
            old_id, text=None, tags=None, metadata={**existing.metadata, SUPERSEDED_KEY: new_id},
            context=context,
        )
        if updated is not None:
            record_change(
                self._project_root, op="supersede", context=context, before_id=old_id,
                after_id=new_id, content=updated.text, reason=reason, extra=journal_extra,
            )
        return updated

    def _refuse_cycle_or_replaced(self, old_id: str, replacement: MemoryEntry) -> None:
        """Lève si viser ``replacement`` fermerait un cycle ou viserait un souvenir déjà remplacé."""
        visited = {replacement.id}
        current = replacement
        while True:
            target_id = str((current.metadata or {}).get(SUPERSEDED_KEY) or "").strip()
            if not target_id:
                break
            if target_id == old_id:
                raise GrimoireMemoryError(
                    f"Cycle de remplacement : {replacement.id!r} mène déjà à {old_id!r}.",
                )
            if target_id in visited:
                break
            nxt = self._backend.recall(target_id)
            if nxt is None:
                break
            visited.add(target_id)
            current = nxt
        if supersession_state(replacement, self._backend.recall) == "superseded":
            raise GrimoireMemoryError(
                f"Remplaçant déjà remplacé : {replacement.id!r} ; viser son remplaçant.",
            )

    def _only_served(
        self, entries: list[MemoryEntry], *, offset: int, limit: int | None,
        include_superseded: bool, include_retracted: bool,
    ) -> list[MemoryEntry]:
        """Écarte remplacés et retirés AVANT de paginer : une page ne se vide pas à moitié."""
        kept = drop_unserved(
            entries, self.recall, include_superseded=include_superseded, include_retracted=include_retracted,
        )
        return kept[offset:] if limit is None else kept[offset:offset + limit]

    def get_all(
        self, *, user_id: str = "", offset: int = 0, limit: int | None = None,
        include_superseded: bool = False, include_retracted: bool = False,
    ) -> list[MemoryEntry]:
        """Les souvenirs servis ; remplacés et retirés sont exclus sauf demande.

        Les chemins de maintenance (export, migration, projection) passent
        ``**INCLUDE_ALL`` : ils ne doivent rien perdre.
        """
        if include_superseded and include_retracted:
            return self._backend.get_all(user_id=user_id, offset=offset, limit=limit)
        return self._only_served(
            self._backend.get_all(user_id=user_id, offset=0, limit=None), offset=offset, limit=limit,
            include_superseded=include_superseded, include_retracted=include_retracted,
        )

    def get_all_filtered(
        self,
        *,
        user_id: str = "",
        offset: int = 0,
        limit: int | None = None,
        wing: str = "",
        hall: str = "",
        room: str = "",
        include_superseded: bool = False,
        include_retracted: bool = False,
    ) -> list[MemoryEntry]:
        filters = {"wing": wing, "hall": hall, "room": room}
        get_all_filtered = getattr(self._backend, "get_all_filtered", None)
        everything = include_superseded and include_retracted
        if callable(get_all_filtered):
            found = cast(
                list[MemoryEntry],
                get_all_filtered(
                    user_id=user_id, offset=offset if everything else 0,
                    limit=limit if everything else None, filters=filters,
                ),
            )
            if everything:
                return found
            return self._only_served(
                found, offset=offset, limit=limit,
                include_superseded=include_superseded, include_retracted=include_retracted,
            )
        entries = self._backend.get_all(user_id=user_id, offset=0, limit=None)
        filtered = [
            entry
            for entry in entries
            if entry_matches_filters(entry, wing=wing, hall=hall, room=room)
        ]
        return self._only_served(
            filtered, offset=offset, limit=limit,
            include_superseded=include_superseded, include_retracted=include_retracted,
        )

    def taxonomy(
        self,
        *,
        user_id: str = "",
        wing: str = "",
        hall: str = "",
        room: str = "",
        include_superseded: bool = False,
        include_retracted: bool = False,
    ) -> dict[str, Any]:
        filters = {"wing": wing, "hall": hall, "room": room}
        taxonomy_fn = getattr(self._backend, "taxonomy", None)
        if callable(taxonomy_fn) and include_superseded and include_retracted:
            return cast(dict[str, Any], taxonomy_fn(user_id=user_id, filters=filters))
        return build_taxonomy(self.get_all_filtered(
            user_id=user_id, wing=wing, hall=hall, room=room,
            include_superseded=include_superseded, include_retracted=include_retracted,
        ))

    def count(self) -> int:
        return self._backend.count()

    def health_check(self, *, timeout: float = DEFAULT_PROBE_TIMEOUT_SECONDS) -> BackendStatus:
        """Sonde backend + Redis + Neo4j en parallèle, chacune bornée à *timeout*.

        Les trois sondes sont des appels réseau indépendants ; les enchaîner
        séquentiellement fait payer à l'appelant la somme de leurs délais —
        mesuré à 0,88s cumulés quand les trois services sont éteints ou
        absents (cas courant en développement local). Un
        :class:`~concurrent.futures.ThreadPoolExecutor` les lance de front, et
        ``future.result(timeout=)`` borne l'attente de chacune : un service
        injoignable ne fait jamais attendre l'appelant plus que *timeout*,
        même si son client réseau n'a pas lui-même de délai court. Le thread
        qui sonde encore continue en arrière-plan et se termine seul — il ne
        retient jamais le retour de cette méthode.
        """
        from concurrent.futures import ThreadPoolExecutor
        from concurrent.futures import TimeoutError as FutureTimeoutError

        pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="grimoire-memory-probe")
        try:
            backend_future = pool.submit(self._backend.health_check)
            hot_future = (
                pool.submit(self._hot_memory.health_check) if self._hot_memory is not None else None
            )
            graph_future = (
                pool.submit(self._memory_graph.health_check) if self._memory_graph is not None else None
            )

            try:
                status = backend_future.result(timeout=timeout)
            except FutureTimeoutError:
                status = BackendStatus(
                    backend=self._backend_id or type(self._backend).__name__,
                    healthy=False,
                    entries=0,
                    detail={"reason": f"sonde backend expirée après {timeout}s"},
                )
            detail = dict(status.detail)

            if hot_future is not None:
                try:
                    hot_status = hot_future.result(timeout=timeout)
                    detail["hot_memory"] = hot_status.to_dict()
                except FutureTimeoutError:
                    detail["hot_memory"] = HotMemoryStatus(
                        backend="redis",
                        enabled=True,
                        healthy=False,
                        detail={"reason": f"sonde redis expirée après {timeout}s"},
                    ).to_dict()
            elif self._hot_memory_issue:
                detail["hot_memory"] = HotMemoryStatus(
                    backend="redis",
                    enabled=True,
                    healthy=False,
                    detail={"reason": self._hot_memory_issue},
                ).to_dict()

            if self._sidecar is not None:
                detail.update({
                    "palace_sidecar": str(self._sidecar.db_path),
                    **self._sidecar.facts_stats(),
                    **self._sidecar.diary_stats(),
                })

            if graph_future is not None:
                try:
                    graph_status = graph_future.result(timeout=timeout)
                    detail["neo4j_graph_sync"] = "ready" if graph_status.healthy else "error"
                    detail["neo4j_graph_sync_detail"] = graph_status.detail
                except FutureTimeoutError as exc:
                    self._record_graph_sync_issue("health_check", exc)
                    detail["neo4j_graph_sync"] = "error"
                    detail["neo4j_graph_sync_detail"] = {"reason": f"sonde Neo4j expirée après {timeout}s"}
                except Exception as exc:
                    self._record_graph_sync_issue("health_check", exc)
                    detail["neo4j_graph_sync"] = "error"
                    detail["neo4j_graph_sync_detail"] = {"reason": self._graph_sync_issue}
            elif self._graph_sync_issue:
                detail["neo4j_graph_sync"] = "disabled"
                detail["neo4j_graph_sync_detail"] = {"reason": self._graph_sync_issue}
        finally:
            # wait=False : un thread de sonde encore bloqué (ex. connect() sans
            # timeout côté client) ne doit jamais retenir le retour de cette
            # méthode — il se termine seul, hors du chemin de la réponse.
            pool.shutdown(wait=False)

        return BackendStatus(
            backend=status.backend,
            healthy=status.healthy,
            entries=status.entries,
            detail=detail,
        )

    def consolidate(self) -> int:
        return self._backend.consolidate()

    def delete(
        self,
        entry_id: str,
        *,
        actor: str = "",
        session_id: str = "",
        task_ref: str = "",
        reason: str = "",
    ) -> bool:
        # L'empreinte est celle du contenu supprimé : après coup, il n'y a plus rien à hacher.
        before = self._backend.recall(entry_id)
        if before is not None:
            self._require_own_project(before)
        deleted = self._backend.delete(entry_id)
        if deleted:
            self._sync_delete_memory(entry_id)
            record_change(
                self._project_root, op="delete", context=self._write_context(actor, session_id, task_ref),
                before_id=entry_id, content=before.text if before is not None else "", reason=reason,
            )
        return deleted

    def update(
        self,
        entry_id: str,
        *,
        text: str | None = None,
        tags: tuple[str, ...] | None = None,
        metadata: dict[str, Any] | None = None,
        actor: str = "",
        session_id: str = "",
        task_ref: str = "",
        reason: str = "",
        journal_extra: Mapping[str, Any] | None = None,
    ) -> MemoryEntry | None:
        """Modifier une entrée — même frontière que la créer.

        Une écriture qui remplace le texte d'une mémoire existante est une
        écriture : la valider seulement à la création laisserait la porte de
        derrière ouverte.
        """
        context = self._write_context(actor, session_id, task_ref)
        updated = self._apply_update(entry_id, text=text, tags=tags, metadata=metadata, context=context)
        if updated is not None:
            record_change(
                self._project_root, op="update", context=context, before_id=entry_id,
                after_id=updated.id, content=updated.text, reason=reason, extra=journal_extra,
            )
        return updated

    def _apply_update(
        self,
        entry_id: str,
        *,
        text: str | None,
        tags: tuple[str, ...] | None,
        metadata: dict[str, Any] | None,
        context: WriteContext,
    ) -> MemoryEntry | None:
        """Écrire la modification, sans journaliser : ``update`` et ``supersede`` journalisent chacun la leur."""
        provenance = context.as_metadata()
        if provenance:
            base = metadata
            if base is None:
                current = self._backend.recall(entry_id)
                base = dict(current.metadata) if current is not None else {}
            metadata = {**base, **provenance}
        existing = self._backend.recall(entry_id) if (metadata is not None or text is not None) else None
        normalized = metadata
        if self._auto_enrich and metadata is not None:
            merged = dict(existing.metadata) if existing is not None else {}
            merged.update(metadata)
            normalized = self._prepare_metadata(
                merged,
                user_id=existing.user_id if existing is not None else "",
                tags=tags or (existing.tags if existing is not None else ()),
            )
        if text is not None:
            validated = validate_memory_write(
                text, metadata=normalized, policy=self._write_policy,
            )
            text, normalized = validated.text, validated.metadata
        elif normalized is not None:
            validated_meta = validate_memory_write(
                existing.text if existing is not None else "état inchangé",
                metadata=normalized,
                policy=self._write_policy,
                content_origin="derived",
            )
            normalized = validated_meta.metadata
        updated = self._backend.update(entry_id, text=text, tags=tags, metadata=normalized)
        if updated is not None:
            self._sync_memory(updated)
        return updated

    def upsert(
        self,
        entry_id: str,
        text: str,
        *,
        user_id: str = "",
        tags: tuple[str, ...] = (),
        metadata: dict[str, Any] | None = None,
        content_origin: str = "authored",
        created_at: str = "",
    ) -> MemoryEntry:
        validated = self._validated(
            text, user_id=user_id, tags=tags, metadata=metadata, content_origin=content_origin,
        )
        text, normalized = validated.text, self.carry_state_marks(entry_id, validated.metadata)
        extra = {"created_at": created_at} if created_at else {}
        try:
            entry = self._backend.upsert(entry_id, text, user_id=user_id, tags=tags, metadata=normalized, **extra)
        except NotImplementedError as exc:
            raise GrimoireMemoryError(str(exc)) from None
        self._sync_memory(entry)
        return entry

    def store_many(
        self, entries: list[dict[str, Any]], *, content_origin: str = "authored"
    ) -> list[MemoryEntry]:
        """Écriture en lot. Un seul refus arrête le lot entier.

        Valider entrée par entrée puis écrire les survivantes laisserait passer
        un lot à moitié empoisonné en signalant un succès partiel : sur une
        frontière de confiance, tout ou rien.
        """
        normalized_entries: list[dict[str, Any]] = []
        for entry in entries:
            tags = tuple(entry.get("tags", ()))
            user_id = str(entry.get("user_id", ""))
            validated = self._validated(
                str(entry.get("text", "")),
                user_id=user_id,
                tags=tags,
                metadata=entry.get("metadata"),
                content_origin=content_origin,
            )
            normalized_entries.append({
                **entry,
                "text": validated.text,
                "tags": list(tags),
                "metadata": validated.metadata,
            })
        results = self._backend.store_many(normalized_entries)
        self._sync_memories(results)
        return results

    def _require_sidecar(self) -> MemorySidecar:
        if self._sidecar is None:
            raise GrimoireMemoryError("Structured memory sidecar is not available for this manager")
        return self._sidecar

    def add_fact(
        self,
        subject: str,
        predicate: str,
        object_: str,
        *,
        valid_from: str = "",
        confidence: float = 1.0,
        source_memory_id: str = "",
    ) -> KnowledgeFact:
        sidecar = self._require_sidecar()
        wing = hall = room = ""
        if source_memory_id:
            source_entry = self._backend.recall(source_memory_id)
            if source_entry is not None:
                wing = str(source_entry.metadata.get("wing", ""))
                hall = str(source_entry.metadata.get("hall", ""))
                room = str(source_entry.metadata.get("room", ""))
        fact = sidecar.add_fact(
            subject,
            predicate,
            object_,
            valid_from=valid_from,
            confidence=confidence,
            source_memory_id=source_memory_id,
            wing=wing,
            hall=hall,
            room=room,
        )
        self._sync_fact(fact)
        return fact

    def invalidate_fact(
        self,
        subject: str,
        predicate: str,
        object_: str,
        *,
        ended: str = "",
        actor: str = "",
        session_id: str = "",
        task_ref: str = "",
        reason: str = "",
    ) -> int:
        ended_at = ended or time.strftime("%Y-%m-%d")
        count = self._require_sidecar().invalidate_fact(subject, predicate, object_, ended=ended_at)
        if count:
            self._sync_invalidate_fact(subject, predicate, object_, ended=ended_at)
            record_change(
                self._project_root, op="invalidate_fact",
                context=self._write_context(actor, session_id, task_ref),
                content=f"{subject}\x1f{predicate}\x1f{object_}", reason=reason,
                extra={"fact": {"subject": subject, "predicate": predicate, "object": object_},
                       "ended": ended_at, "invalidated": count},
            )
        return count

    def query_facts(self, entity: str, *, as_of: str = "", direction: str = "both") -> list[KnowledgeFact]:
        return self._require_sidecar().query_facts(entity, as_of=as_of, direction=direction)

    def facts_timeline(self, entity: str = "") -> list[KnowledgeFact]:
        return self._require_sidecar().timeline(entity)

    def facts_stats(self) -> dict[str, Any]:
        return self._require_sidecar().facts_stats()

    def write_diary(
        self,
        agent_name: str,
        entry: str,
        *,
        topic: str = "general",
        entry_format: str = "markdown",
        related_memory_id: str = "",
    ) -> DiaryRecord:
        diary = self._require_sidecar().write_diary(
            agent_name,
            entry,
            topic=topic,
            entry_format=entry_format,
            related_memory_id=related_memory_id,
        )
        self._sync_diary(diary)
        return diary

    def read_diary(self, agent_name: str, *, last_n: int = 10) -> list[DiaryRecord]:
        return self._require_sidecar().read_diary(agent_name, last_n=last_n)

    def diary_stats(self) -> dict[str, Any]:
        return self._require_sidecar().diary_stats()

    # ── Optional Neo4j runtime graph projection ───────────────────────

    def _invalidate_health_cache(self) -> None:
        """Toute écriture rend le dernier statut sondé obsolète.

        ``health_cache`` ne sonde jamais lui-même (voir sa docstring) — sans
        cet appel, un cockpit qui vient d'écrire verrait le volume d'entrées
        d'avant l'écriture jusqu'à expiration du TTL. ``project_root`` est
        ``None`` pour un manager construit via ``from_backend`` (pas de projet
        connu) : l'invalidation devient alors un no-op.
        """
        if self._project_root is not None:
            from grimoire.memory import health_cache

            health_cache.invalidate(self._project_root)

    def _sync_memory(self, entry: MemoryEntry) -> None:
        self._invalidate_health_cache()
        self._mirror_to_companion(entry)
        if self._memory_graph is None:
            return
        try:
            self._memory_graph.upsert_memory(entry)
        except Exception as exc:
            self._record_graph_sync_issue("memory", exc)

    def _mirror_to_companion(self, entry: MemoryEntry) -> None:
        """Best-effort write mirror into the lexical companion index."""
        if self._lexical_companion is None:
            return
        # Companion is advisory: the primary write already succeeded.
        with contextlib.suppress(Exception):
            self._lexical_companion.upsert(
                entry.id, entry.text, user_id=entry.user_id, tags=entry.tags, metadata=dict(entry.metadata),
            )

    def _sync_memories(self, entries: list[MemoryEntry]) -> None:
        for entry in entries:
            self._sync_memory(entry)

    def _sync_delete_memory(self, entry_id: str) -> None:
        self._invalidate_health_cache()
        if self._lexical_companion is not None:
            with contextlib.suppress(Exception):
                self._lexical_companion.delete(entry_id)
        if self._memory_graph is None:
            return
        try:
            self._memory_graph.delete_memory(entry_id)
        except Exception as exc:
            self._record_graph_sync_issue("delete", exc)

    def _sync_fact(self, fact: KnowledgeFact) -> None:
        self._invalidate_health_cache()
        if self._memory_graph is None:
            return
        try:
            self._memory_graph.upsert_fact(fact)
        except Exception as exc:
            self._record_graph_sync_issue("fact", exc)

    def _sync_invalidate_fact(self, subject: str, predicate: str, object_: str, *, ended: str) -> None:
        self._invalidate_health_cache()
        if self._memory_graph is None:
            return
        try:
            self._memory_graph.invalidate_fact(subject, predicate, object_, ended=ended)
        except Exception as exc:
            self._record_graph_sync_issue("fact_invalidation", exc)

    def _sync_diary(self, record: DiaryRecord) -> None:
        self._invalidate_health_cache()
        if self._memory_graph is None:
            return
        try:
            self._memory_graph.upsert_diary(record)
        except Exception as exc:
            self._record_graph_sync_issue("diary", exc)

    def _record_graph_sync_issue(self, operation: str, exc: Exception) -> None:
        self._graph_sync_issue = f"Neo4j graph sync failed during {operation}: {exc}"
        logger.warning(self._graph_sync_issue)
