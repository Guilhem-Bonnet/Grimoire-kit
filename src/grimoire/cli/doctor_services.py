"""Contrôles ``doctor`` des services de mémoire : ceux dont le projet dépend répondent-ils ?

L'adresse sondée est celle que la mémoire ouvrira (``grimoire.memory.manager``), jamais une supposition : un projet en
``backend: auto`` avec un ``qdrant_url`` dépend de ce serveur-là. Un service dont le projet se passe reste une
information.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import urlparse

from grimoire.cli.env_checks import EnvCheck
from grimoire.core.config import GrimoireConfig, MemoryConfig
from grimoire.core.exceptions import GrimoireError

_QDRANT_DEFAULT_URL = "http://localhost:6333"
_OLLAMA_DEFAULT_URL = "http://localhost:11434"
_QDRANT_COMPOSE_FILE = "docker-compose.memory.yml"
_MEMORY_TARGET_COMPOSE_FILE = "docker-compose.memory-target.yml"
_QDRANT_DOCKER_RUN = (
    "docker run -d --name qdrant --restart unless-stopped -p 6333:6333 "
    "-v qdrant_storage:/qdrant/storage qdrant/qdrant:v1.19.1"
)
_WEAVIATE_DOCKER_RUN = (
    "docker run -d --name weaviate --restart unless-stopped -p 8080:8080 semitechnologies/weaviate:1.35.19"
)
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _config(target: Path | None) -> GrimoireConfig | None:
    """La configuration du projet, ou ``None`` : absente ou illisible, un autre contrôle le dit déjà."""
    path = target / "project-context.yaml" if target is not None else None
    if path is None or not path.is_file():
        return None
    try:
        return GrimoireConfig.from_yaml(path)
    except (GrimoireError, OSError):
        return None


def _memory(target: Path | None) -> MemoryConfig | None:
    cfg = _config(target)
    return cfg.memory if cfg is not None else None


def _reachable(url: str, port: int) -> bool:
    from grimoire.cli.cmd_up import _tcp_reachable  # résolu à l'appel : simulable sur cmd_up

    return _tcp_reachable(url, port)


def _set_in(setting: str) -> str:
    return f"{setting} dans project-context.yaml"


def _start_or_check(url: str, set_in: str, start: str, *, only_port: int | None = None) -> str:
    """Démarrer le service s'il est sur ce poste, au port attendu ; ailleurs, seule son adresse peut se vérifier d'ici.

    *only_port* : le seul port que la commande *start* sait servir.
    """
    try:
        where = urlparse(url if "//" in url else f"//{url}")
        port = where.port
    except ValueError:
        return f"corrige cette adresse ({set_in})"
    if where.hostname in _LOCAL_HOSTS and (only_port is None or port in (None, only_port)):
        return re.sub(r"-p \d+:", f"-p {port}:", start) if port else start
    return f"vérifie que ce serveur tourne, et son adresse ({set_in})"


def check_qdrant(target: Path | None = None) -> EnvCheck:
    """Le serveur Qdrant qui garde la mémoire du projet répond-il ? Sinon, y en a-t-il un sur ce poste ?"""
    from grimoire.memory.manager import qdrant_server, resolved_backend

    cfg = _config(target)
    home = qdrant_server(cfg, target) if cfg is not None and target is not None else ""
    variable = os.environ.get("GRIMOIRE_QDRANT_URL", "").strip()
    url = home or variable or _QDRANT_DEFAULT_URL
    if _reachable(url, 6333):
        return EnvCheck("env_qdrant", passed=True, level="ok", detail=f"Qdrant reachable at {url}")
    start = _QDRANT_DOCKER_RUN
    if target is not None and (target / _QDRANT_COMPOSE_FILE).is_file():
        start = f"docker compose -f {_QDRANT_COMPOSE_FILE} up -d"
    if not home:
        detail = f"Qdrant not reachable at {url} (optional, semantic memory)"
        return EnvCheck("env_qdrant", passed=True, level="info", detail=detail, remedy=start)
    # `qdrant-local` ignore le réglage du projet : seule la variable a pu l'envoyer vers un serveur.
    declared = cfg is not None and resolved_backend(cfg) != "qdrant-local" and cfg.memory.qdrant_url.strip()
    set_in = "variable GRIMOIRE_QDRANT_URL" if variable and not declared else _set_in("qdrant_url")
    return EnvCheck(
        "env_qdrant",
        passed=True,
        level="warn",
        detail=f"La mémoire du projet (Qdrant) ne répond pas à {url} : tes souvenirs sont inaccessibles.",
        remedy=_start_or_check(url, set_in, start),
    )


def check_weaviate(target: Path | None = None) -> EnvCheck | None:
    """Le serveur Weaviate déclaré répond-il ? ``None`` quand le projet n'en déclare pas."""
    from grimoire.memory.manager import resolved_backend

    cfg = _config(target)
    if cfg is None or target is None:
        return None
    declared = cfg.memory.weaviate_url.strip()
    holds_memory = resolved_backend(cfg) == "weaviate-server"
    if not declared and not holds_memory:
        return None
    url = declared or "http://localhost:8080"
    if _reachable(url, 8080):
        return EnvCheck("env_weaviate", passed=True, level="ok", detail=f"Weaviate reachable at {url}")
    start = _WEAVIATE_DOCKER_RUN
    if (target / _MEMORY_TARGET_COMPOSE_FILE).is_file():
        start = f"docker compose -f {_MEMORY_TARGET_COMPOSE_FILE} up -d"
    effect = "tes souvenirs sont inaccessibles" if holds_memory else "tes souvenirs restent lisibles sans lui"
    return EnvCheck(
        "env_weaviate",
        passed=True,
        level="warn",
        detail=f"La mémoire du projet (Weaviate) ne répond pas à {url} : {effect}.",
        remedy=_start_or_check(url, _set_in("weaviate_url"), start),
    )


def check_neo4j(target: Path | None = None) -> EnvCheck | None:
    """Le graphe Neo4j déclaré répond-il, mot de passe posé ? ``None`` quand aucune couche n'y est rattachée.

    Un mot de passe absent se dit même si le serveur répond : chaque écriture échouerait, sans bruit.
    """
    mem = _memory(target)
    if mem is None:
        return None
    routed = mem.neo4j_uri.strip() or any(
        layer == "neo4j" for layer in (mem.knowledge_graph, mem.memory_graph, mem.code_graph, mem.task_memory)
    )
    if not routed:
        return None
    url = mem.neo4j_uri.strip() or "bolt://localhost:7687"
    if not _reachable(url, 7687):
        return EnvCheck(
            "env_neo4j",
            passed=True,
            level="warn",
            detail=f"La carte des liens du projet (Neo4j) ne répond pas à {url} : elle n'est plus mise à jour.",
            remedy=_start_or_check(url, _set_in("neo4j_uri"), f"docker compose -f {_MEMORY_TARGET_COMPOSE_FILE} up -d"),
        )
    password_env = mem.neo4j_password_env or "GRIMOIRE_NEO4J_PASSWORD"
    if not os.environ.get(password_env, "").strip():
        return EnvCheck(
            "env_neo4j",
            passed=True,
            level="warn",
            detail=f"Neo4j répond à {url}, mais son mot de passe ({password_env}) manque : rien n'y sera enregistré.",
            remedy=f"export {password_env}=<mot de passe>",
        )
    return EnvCheck("env_neo4j", passed=True, level="ok", detail=f"Neo4j reachable at {url} (${password_env} set)")


def check_redis(target: Path | None = None) -> EnvCheck | None:
    """La mémoire courte Redis déclarée répond-elle ? ``None`` quand le projet n'en a pas."""
    mem = _memory(target)
    if mem is None or (mem.short_term_backend != "redis" and not mem.redis_url.strip()):
        return None
    from grimoire.tools.memory_setup import _START_COMMANDS

    url = mem.redis_url.strip() or "redis://localhost:6379/0"
    if _reachable(url, 6379):
        return EnvCheck("env_redis", passed=True, level="ok", detail=f"Redis hot memory reachable at {url}")
    return EnvCheck(
        "env_redis",
        passed=True,
        level="warn",
        detail=f"La mémoire courte (Redis) ne répond pas à {url} : le reste de la mémoire marche.",
        remedy=_start_or_check(url, _set_in("redis_url"), _START_COMMANDS["redis"]),
    )


def check_ollama(target: Path | None = None) -> EnvCheck:
    """Ollama répond-il là où le projet l'attend ? Sinon, y en a-t-il un sur ce poste ?"""
    from grimoire.memory.manager import resolved_backend

    cfg = _config(target)
    needed = cfg is not None and resolved_backend(cfg) == "ollama"
    declared = cfg.memory.ollama_url.strip() if cfg is not None and needed else ""
    variable = os.environ.get("GRIMOIRE_OLLAMA_URL", "").strip()  # passe avant le réglage, comme dans la mémoire
    url = variable or declared or _OLLAMA_DEFAULT_URL
    if _reachable(url, 11434):
        return EnvCheck("env_ollama", passed=True, level="ok", detail=f"Ollama reachable at {url}")
    if not needed:
        detail = f"Ollama not reachable at {url} (optional, local embeddings; install: https://ollama.com/download)"
        return EnvCheck("env_ollama", passed=True, level="info", detail=detail, remedy="ollama serve")
    return EnvCheck(
        "env_ollama",
        passed=True,
        level="warn",
        detail=f"Ollama ne répond pas à {url} : la mémoire du projet ne marche pas.",
        remedy=_start_or_check(
            url, "variable GRIMOIRE_OLLAMA_URL" if variable else _set_in("ollama_url"), "ollama serve", only_port=11434
        ),
    )
