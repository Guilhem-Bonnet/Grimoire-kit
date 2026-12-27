"""Typed configuration for Grimoire projects.

Loads and validates ``project-context.yaml`` into typed dataclasses.
Unknown sections are preserved in ``extra`` so downstream tools can
access them without requiring schema changes here.

Usage::

    from grimoire.core.config import GrimoireConfig

    cfg = GrimoireConfig.from_yaml(Path("project-context.yaml"))
    print(cfg.project.name)
    print(cfg.user.language)
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from grimoire.core.error_codes import CONFIG_MISSING_SECTION, CONFIG_NOT_FOUND, CONFIG_PARSE_ERROR
from grimoire.core.exceptions import GrimoireConfigError

__all__ = [
    "AgentsConfig",
    "GrimoireConfig",
    "HostsConfig",
    "MemoryConfig",
    "NeedsConfig",
    "ProjectConfig",
    "RepoConfig",
    "SourceAssistConfig",
    "SourceConfig",
    "UserConfig",
    "badly_written_line",
]


def badly_written_line(exc: GrimoireConfigError) -> int | None:
    """La ligne où ``project-context.yaml`` est mal écrit ; ``None`` quand il se lit mais qu'un réglage est refusé."""
    mark = getattr(exc.__cause__, "problem_mark", None)
    return mark.line + 1 if mark else None


# ── Sub-sections ──────────────────────────────────────────────────────────────

@dataclass(frozen=True, slots=True)
class RepoConfig:
    """A single repository entry."""

    name: str
    path: str = "."
    default_branch: str = "main"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RepoConfig:
        return cls(
            name=str(data.get("name", "")),
            path=str(data.get("path", ".")),
            default_branch=str(data.get("default_branch", "main")),
        )


@dataclass(frozen=True, slots=True)
class ProjectConfig:
    """The ``project:`` section."""

    name: str
    description: str = ""
    type: str = "generic"
    metaphor: str = ""
    stack: tuple[str, ...] = ()
    repos: tuple[RepoConfig, ...] = ()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ProjectConfig:
        raw_stack = data.get("stack") or []
        raw_repos = data.get("repos") or []
        return cls(
            name=str(data.get("name", "")),
            description=str(data.get("description", "")),
            type=str(data.get("type") or "generic"),
            metaphor=str(data.get("metaphor", "")),
            stack=(raw_stack,) if isinstance(raw_stack, str) else tuple(str(s) for s in raw_stack),
            repos=tuple(RepoConfig.from_dict(r) for r in raw_repos),
        )


SKILL_LEVELS = ("beginner", "intermediate", "expert")
#: Les phases d'un projet : les clés de :data:`grimoire.missions.finition.PHASE_FINITION`.
PROJECT_PHASES = ("exploration", "construction", "exploitation")


@dataclass(frozen=True, slots=True)
class UserConfig:
    """The ``user:`` section."""

    name: str = ""
    language: str = "Français"
    document_language: str = "Français"
    skill_level: str = "intermediate"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UserConfig:
        skill = str(data.get("skill_level", "intermediate"))
        if skill not in SKILL_LEVELS:
            raise GrimoireConfigError(
                f"Invalid skill_level '{skill}', expected one of: {sorted(SKILL_LEVELS)}",
                error_code=CONFIG_PARSE_ERROR.code,
            )
        return cls(
            name=str(data.get("name", "")),
            language=str(data.get("language", "Français")),
            document_language=str(data.get("document_language", "Français")),
            skill_level=skill,
        )


MEMORY_BACKENDS = frozenset({
    "auto", "local", "lexical", "tantivy-local", "qdrant-local", "qdrant-server", "weaviate-server", "mempalace", "ollama",
})
SHORT_TERM_BACKENDS = ("sqlite", "redis", "none")
LAYER_MODES = ("disabled", "planned", "sqlite-sidecar", "qdrant", "weaviate", "neo4j", "runtime-dashboard")


@dataclass(frozen=True, slots=True)
class MemoryConfig:
    """The ``memory:`` section."""

    backend: str = "auto"
    vector_database: bool = True
    retrieval_mode: str = "vector"
    collection_prefix: str = "grimoire"
    embedding_model: str = ""
    embedding_cache_dir: str = ""
    embedding_model_path: str = ""
    embedding_offline: bool = False
    qdrant_url: str = ""
    weaviate_url: str = ""
    weaviate_api_key_env: str = "GRIMOIRE_WEAVIATE_API_KEY"
    weaviate_collection: str = ""
    neo4j_uri: str = ""
    neo4j_user: str = "neo4j"
    neo4j_password_env: str = "GRIMOIRE_NEO4J_PASSWORD"  # noqa: S105 - environment variable name, not a secret.
    neo4j_database: str = "neo4j"
    migration_source_backend: str = ""
    migration_target_backend: str = ""
    migration_bundle_path: str = ""
    mempalace_path: str = ""
    ollama_url: str = ""
    # Memoire transverse : nom de la collection partagee entre projets. Vide =
    # desactivee. Opt-in deliberement : rien ne doit traverser la frontiere
    # d'un projet sans declaration explicite.
    shared_collection: str = ""
    layer_profile: str = "standard"
    short_term_backend: str = "sqlite"
    redis_url: str = ""
    knowledge_graph: str = "sqlite-sidecar"
    memory_graph: str = "sqlite-sidecar"
    code_graph: str = "planned"
    task_memory: str = "planned"
    visualization: str = "runtime-dashboard"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MemoryConfig:
        backend = str(data.get("backend", "auto"))
        if backend not in MEMORY_BACKENDS:
            raise GrimoireConfigError(
                f"Invalid memory backend '{backend}', expected one of: {sorted(MEMORY_BACKENDS)}",
                error_code=CONFIG_PARSE_ERROR.code,
            )
        short_term_backend = str(data.get("short_term_backend", "sqlite"))
        if short_term_backend not in SHORT_TERM_BACKENDS:
            raise GrimoireConfigError(
                f"Invalid short_term_backend '{short_term_backend}', expected one of: {sorted(SHORT_TERM_BACKENDS)}",
                error_code=CONFIG_PARSE_ERROR.code,
            )
        return cls(
            backend=backend,
            vector_database=bool(data.get("vector_database", True)),
            retrieval_mode=str(data.get("retrieval_mode", "vector")),
            collection_prefix=str(data.get("collection_prefix", "grimoire")),
            embedding_model=str(data.get("embedding_model", "")),
            embedding_cache_dir=str(data.get("embedding_cache_dir", "")),
            embedding_model_path=str(data.get("embedding_model_path", "")),
            embedding_offline=bool(data.get("embedding_offline", False)),
            qdrant_url=str(data.get("qdrant_url", "")),
            weaviate_url=str(data.get("weaviate_url", "")),
            weaviate_api_key_env=str(data.get("weaviate_api_key_env", "GRIMOIRE_WEAVIATE_API_KEY")),
            weaviate_collection=str(data.get("weaviate_collection", "")),
            neo4j_uri=str(data.get("neo4j_uri", "")),
            neo4j_user=str(data.get("neo4j_user", "neo4j")),
            neo4j_password_env=str(data.get("neo4j_password_env", "GRIMOIRE_NEO4J_PASSWORD")),
            neo4j_database=str(data.get("neo4j_database", "neo4j")),
            migration_source_backend=str(data.get("migration_source_backend", "")),
            migration_target_backend=str(data.get("migration_target_backend", "")),
            migration_bundle_path=str(data.get("migration_bundle_path", "")),
            mempalace_path=str(data.get("mempalace_path", "")),
            ollama_url=str(data.get("ollama_url", "")),
            shared_collection=str(data.get("shared_collection", "")),
            layer_profile=str(data.get("layer_profile", "standard")),
            short_term_backend=short_term_backend,
            redis_url=str(data.get("redis_url", "")),
            knowledge_graph=str(data.get("knowledge_graph", "sqlite-sidecar")),
            memory_graph=str(data.get("memory_graph", "sqlite-sidecar")),
            code_graph=str(data.get("code_graph", "planned")),
            task_memory=str(data.get("task_memory", "planned")),
            visualization=str(data.get("visualization", "runtime-dashboard")),
        )


DELEGATION_MODES = ("demander", "auto", "jamais")


@dataclass(frozen=True, slots=True)
class AgentsConfig:
    """The ``agents:`` section."""

    archetype: str = "minimal"
    custom_agents: tuple[str, ...] = ()
    #: Persona that answers when a request names no role. ``""`` means the
    #: project brings its own entry point and wants none injected.
    entry: str = "concierge"
    #: Days without an `agent.dispatch` trace entry before `grimoire doctor`
    #: and the cockpit flag a delivered or overridden agent as stale (issue
    #: #396). Signal only — never automatic removal or deprecation.
    freshness_threshold_days: int = 90
    #: Sous-agents en parallèle : ``demander`` (proposer puis attendre le oui), ``auto`` ou ``jamais``.
    delegation: str = "demander"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AgentsConfig:
        raw = data.get("custom_agents") or []
        entry = data.get("entry", "concierge")
        raw_threshold = data.get("freshness_threshold_days", 90)
        try:
            # `bool` is an `int` subclass in Python — reject it explicitly so
            # `freshness_threshold_days: true` doesn't silently become `1`.
            if isinstance(raw_threshold, bool):
                raise TypeError
            freshness_threshold_days = int(raw_threshold)
            if freshness_threshold_days < 1:
                raise ValueError
        except (TypeError, ValueError):
            freshness_threshold_days = 90
        delegation = data.get("delegation")
        return cls(
            delegation=delegation if delegation in DELEGATION_MODES else "demander",
            archetype=str(data.get("archetype", "minimal")),
            custom_agents=tuple(str(a) for a in raw),
            entry="" if entry is None else str(entry).strip(),
            freshness_threshold_days=freshness_threshold_days,
        )


@dataclass(frozen=True, slots=True)
class SourceAssistConfig:
    """The ``source.assist:`` section — issue #280, voie 2.

    Opt-in déclaré, désactivé par défaut : ``model`` vide veut dire
    « aucune suggestion par modèle local », quelle que soit la présence
    d'Ollama sur le poste. Rien ne doit s'activer par simple détection —
    seule une déclaration explicite dans ``project-context.yaml`` engage la
    route ``POST /api/workspace/assist``.

    ``allow_lan`` (faux par défaut) est un second opt-in, distinct du premier :
    la doctrine de cette piste est « aucune donnée hors de la machine » — une
    URL Ollama qui ne pointe pas vers une adresse de bouclage
    (``127.0.0.1``, ``::1``, ``localhost``) est refusée tant que ce champ ne
    l'autorise pas explicitement (:func:`grimoire.tools.source_assist._readiness`).
    """

    model: str = ""
    allow_lan: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SourceAssistConfig:
        return cls(
            model=str(data.get("model", "")).strip(),
            allow_lan=data.get("allow_lan") is True,
        )


@dataclass(frozen=True, slots=True)
class SourceConfig:
    """The ``source:`` section — configuration de l'espace Source."""

    assist: SourceAssistConfig = field(default_factory=SourceAssistConfig)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SourceConfig:
        return cls(assist=SourceAssistConfig.from_dict(data.get("assist") or {}))


KNOWN_HOSTS = frozenset({"claude", "copilot", "codex", "cursor", "gemini", "opencode", "kimi", "zed"})


@dataclass(frozen=True, slots=True)
class HostsConfig:
    """The ``hosts:`` section — issue #177 (petite version): which hosts
    ``grimoire host sync`` (and ``up``) are allowed to write to.

    ``enabled`` is ``None`` when the key is absent from the file: callers
    fall back to filesystem detection (:mod:`grimoire.hosts.detection`) so an
    existing project keeps exactly the files it already has. An explicit
    empty list is a deliberate "emit nothing" and is never conflated with
    "undeclared" — the plugin-channel alternative from issue #177 was
    dropped by decision (2026-09-12); this declarative subset is the whole
    feature.
    """

    enabled: tuple[str, ...] | None = None
    #: Fichiers hôtes (chemins relatifs à la racine, ``/``) que le projet garde pour lui : le kit
    #: ne les écrit jamais, ne les compte ni en conflit ni en synchronisés (D-07).
    preserve: tuple[str, ...] = ()
    #: #1179 — intégrer le corps de la fiche de persona dans la définition
    #: d'agent (``true`` par défaut, plafond de 16 Ko), plutôt que d'imposer à
    #: chaque session de sous-agent un tour de lecture. ``false`` restaure le
    #: pointeur seul.
    inline_persona: bool = True
    #: Dossier (chemin absolu) des journaux de session de GitHub Copilot, quand la variable
    #: ``GRIMOIRE_COPILOT_LOGS_DIR`` n'est pas posée. Vide : emplacement non configuré, aucune
    #: lecture ; le dépôt n'établit pas où Copilot écrit ses journaux (non vérifié).
    copilot_session_logs: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HostsConfig:
        preserve = _parse_preserve(data.get("preserve"))
        raw_logs = data.get("copilot_session_logs")
        if raw_logs is not None and not isinstance(raw_logs, str):
            raise GrimoireConfigError(
                "'hosts.copilot_session_logs' must be a string (absolute folder path)",
                error_code=CONFIG_PARSE_ERROR.code,
            )
        logs = (raw_logs or "").strip()
        raw_inline = data.get("inline_persona")
        if raw_inline is not None and not isinstance(raw_inline, bool):
            raise GrimoireConfigError(
                "'hosts.inline_persona' must be a boolean",
                error_code=CONFIG_PARSE_ERROR.code,
            )
        inline_persona = True if raw_inline is None else raw_inline
        if "enabled" not in data or data.get("enabled") is None:
            return cls(enabled=None, preserve=preserve, inline_persona=inline_persona, copilot_session_logs=logs)
        raw = data["enabled"]
        if not isinstance(raw, list):
            raise GrimoireConfigError(
                "'hosts.enabled' must be a list of host ids",
                error_code=CONFIG_PARSE_ERROR.code,
            )
        values = tuple(str(h) for h in raw)
        unknown = sorted(set(values) - KNOWN_HOSTS)
        if unknown:
            raise GrimoireConfigError(
                f"Unknown host id(s) in 'hosts.enabled': {unknown}, "
                f"expected a subset of {sorted(KNOWN_HOSTS)}",
                error_code=CONFIG_PARSE_ERROR.code,
            )
        return cls(enabled=values, preserve=preserve, inline_persona=inline_persona, copilot_session_logs=logs)


def project_relative(raw: str) -> str:
    """Un chemin écrit depuis le dossier du projet, sous sa forme unique ; ``""`` s'il en sort ou ne désigne rien."""
    text = raw.strip().replace("\\", "/").removeprefix("./")
    outside = text.startswith("/") or ".." in text.split("/") or text[1:2] == ":"
    return "" if outside else text


def _parse_preserve(raw: Any) -> tuple[str, ...]:
    """``hosts.preserve`` : liste de chemins relatifs, sans ``..`` ; une entrée invalide est refusée, pas ignorée."""
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise GrimoireConfigError("'hosts.preserve' must be a list of relative file paths", error_code=CONFIG_PARSE_ERROR.code)
    out: list[str] = []
    for item in raw:
        text = project_relative(str(item))
        if not text:
            raise GrimoireConfigError(
                f"Invalid path in 'hosts.preserve': {item!r}, expected a path relative to the project root",
                error_code=CONFIG_PARSE_ERROR.code,
            )
        if text not in out:
            out.append(text)
    return tuple(out)


DEFAULT_MOE = "orchestrateur"
REQUIREMENT_GATE_BLOCK = "block"
REQUIREMENT_GATE_WARN = "warn"
REQUIREMENT_GATE_MODES = (REQUIREMENT_GATE_BLOCK, REQUIREMENT_GATE_WARN)


@dataclass(frozen=True, slots=True)
class GovernanceConfig:
    """La section ``governance:`` — qui porte le besoin et qui réalise (#1342, lot M1).

    ``moa`` (maîtrise d'ouvrage) : l'humain qui porte le besoin, valide les exigences et prononce la
    recette. ``moe`` (maîtrise d'œuvre) : l'orchestrateur et ses workers. ``declared`` vaut ``False``
    quand la section est absente : un projet existant n'est pas cassé, ``grimoire doctor`` avertit.
    """

    moa: str = ""
    moe: str = DEFAULT_MOE
    declared: bool = False
    #: La bascule du gate « exigence validée » (#1342, lot M3) : ``block`` ou ``warn`` ; vide (absente) vaut ``warn``.
    requirement_gate: str = ""

    @property
    def requirement_mode(self) -> str:
        """Le mode effectif du gate ``proposed → ready`` : ``block`` seulement si la MOA est nommée **et** la bascule
        déclarée ``block`` ; sinon ``warn`` — un projet sans ``governance.roles`` n'est jamais bloqué."""
        return REQUIREMENT_GATE_BLOCK if self.declared and self.requirement_gate == REQUIREMENT_GATE_BLOCK else (
            REQUIREMENT_GATE_WARN
        )

    @classmethod
    def from_dict(cls, data: Any) -> GovernanceConfig:
        if data is None:
            return cls()
        if not isinstance(data, dict):
            raise GrimoireConfigError("'governance' must be a mapping", error_code=CONFIG_PARSE_ERROR.code)
        gate = data.get("requirement_gate")
        if gate is not None and gate not in REQUIREMENT_GATE_MODES:
            raise GrimoireConfigError(
                f"'governance.requirement_gate' must be one of {', '.join(REQUIREMENT_GATE_MODES)}, got {gate!r}",
                error_code=CONFIG_PARSE_ERROR.code,
            )
        roles = data.get("roles")
        if roles is None:
            return cls(requirement_gate=gate or "")
        if not isinstance(roles, dict):
            raise GrimoireConfigError("'governance.roles' must be a mapping", error_code=CONFIG_PARSE_ERROR.code)
        moa = _role_name(roles.get("moa"), "moa", required=True)
        moe = _role_name(roles.get("moe"), "moe", required=False) or DEFAULT_MOE
        problem = moa_name_problem(moa)
        if problem:
            raise GrimoireConfigError(f"'governance.roles.moa' {problem}", error_code=CONFIG_PARSE_ERROR.code)
        return cls(moa=moa, moe=moe, declared=True, requirement_gate=gate or "")


#: Des comptes de service, pas des humains : jamais MOA (#1342, relecture de M1).
_BOT_NAMES = frozenset({
    "github-actions", "dependabot", "renovate", "renovate-bot", "copilot", "orchestrateur", "orchestrator",
})


def moa_name_problem(name: str) -> str:
    """Pourquoi *name* ne peut pas être la MOA (``""`` s'il le peut) : la MOA est un humain, nommé sur une ligne.

    Refusés : un nom sur plusieurs lignes, un compte de bot (``…[bot]``, ``github-actions``…) ou le nom de la MOE
    par défaut — l'orchestrateur ne valide pas ses propres exigences.
    """
    if "\n" in name or "\r" in name:
        return "doit tenir sur une ligne : le nom d'une seule personne"
    folded = name.strip().casefold()
    if folded.endswith("[bot]") or folded in _BOT_NAMES or folded.startswith("github-actions"):
        return f"doit nommer une personne, pas un robot ni un compte de service ({name.strip()})"
    return ""


def _role_name(raw: Any, role: str, *, required: bool) -> str:
    """Nom d'un rôle : une chaîne non vide ; ``moe`` absent prend son défaut, ``moa`` absent est refusé."""
    if raw is None:
        if required:
            raise GrimoireConfigError(
                f"'governance.roles.{role}' is required: name the human who owns the need",
                error_code=CONFIG_PARSE_ERROR.code,
            )
        return ""
    if not isinstance(raw, str):
        raise GrimoireConfigError(
            f"'governance.roles.{role}' must be a string (a name), got {type(raw).__name__}",
            error_code=CONFIG_PARSE_ERROR.code,
        )
    if not raw.strip():
        raise GrimoireConfigError(f"'governance.roles.{role}' must not be empty", error_code=CONFIG_PARSE_ERROR.code)
    return raw.strip()


EXECUTION_NEEDS = ("test-runner", "lint", "typecheck", "build", "migration-tool", "format")


@dataclass(frozen=True, slots=True)
class NeedsConfig:
    """The ``needs:`` section (issue #205, lot 2) : besoins d'exécution déclarés.

    ``commands`` lie un besoin du catalogue (``test-runner``, ``lint``...) à
    la commande réelle du projet — la source qui l'emporte toujours sur la
    détection par marqueurs de :mod:`grimoire.core.execution_needs`. Vide par
    défaut : rien n'est déclaré, tout retombe sur la détection ou reste non
    résolu. Sans lien avec le ``needs`` de gouvernance de
    ``framework/agentic-standard/needs-catalog.yaml`` (profils/patterns à
    installer) — même mot, deux concepts distincts, l'un exécute une
    commande, l'autre installe une gouvernance.
    """

    commands: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> NeedsConfig:
        raw = data.get("commands")
        if raw is None:
            return cls(commands={})
        if not isinstance(raw, dict):
            raise GrimoireConfigError(
                "'needs.commands' must be a mapping of need id to command",
                error_code=CONFIG_PARSE_ERROR.code,
            )
        unknown = sorted(set(raw) - set(EXECUTION_NEEDS))
        if unknown:
            raise GrimoireConfigError(
                f"Unknown need id(s) in 'needs.commands': {unknown}, "
                f"expected a subset of {sorted(EXECUTION_NEEDS)}",
                error_code=CONFIG_PARSE_ERROR.code,
            )
        commands: dict[str, str] = {}
        for need_id, command in raw.items():
            if not isinstance(command, str) or not command.strip():
                raise GrimoireConfigError(
                    f"'needs.commands.{need_id}' must be a non-empty string",
                    error_code=CONFIG_PARSE_ERROR.code,
                )
            commands[str(need_id)] = command
        return cls(commands=commands)


# ── Root Config ───────────────────────────────────────────────────────────────

_KNOWN_TOP_KEYS = frozenset({
    "project", "user", "memory", "agents", "hosts", "needs", "installed_archetypes", "source", "cockpit", "governance",
})


@dataclass(frozen=True, slots=True)
class GrimoireConfig:
    """Root Grimoire project configuration.

    Immutable after construction.  Unrecognised top-level keys are stored
    in ``extra`` so tools can access them without schema changes.
    """

    project: ProjectConfig
    user: UserConfig = field(default_factory=UserConfig)
    memory: MemoryConfig = field(default_factory=MemoryConfig)
    agents: AgentsConfig = field(default_factory=AgentsConfig)
    hosts: HostsConfig = field(default_factory=HostsConfig)
    needs: NeedsConfig = field(default_factory=NeedsConfig)
    source: SourceConfig = field(default_factory=SourceConfig)
    governance: GovernanceConfig = field(default_factory=GovernanceConfig)
    installed_archetypes: tuple[str, ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)

    # ── Validation ────────────────────────────────────────────────────

    def validate(self) -> list[str]:
        """Return a list of config warnings (empty means valid).

        Checks semantic consistency that goes beyond parse-time validation.
        """
        issues: list[str] = []

        if self.memory.backend == "qdrant-server" and not self.memory.qdrant_url:
            issues.append("La mémoire est réglée sur un serveur Qdrant sans son adresse (qdrant_url) : tes souvenirs vont dans un fichier du projet.")
        if self.memory.backend == "weaviate-server" and not self.memory.weaviate_url:
            issues.append("La mémoire est réglée sur Weaviate sans adresse (weaviate_url) : elle ne marchera pas.")
        if self.memory.backend == "ollama" and not self.memory.ollama_url:
            issues.append("La mémoire est réglée sur Ollama sans son adresse (ollama_url) : Grimoire prend celui de cette machine.")
        if self.memory.short_term_backend == "redis" and not self.memory.redis_url:
            issues.append("La mémoire courte est réglée sur Redis sans adresse (redis_url) : elle ne marchera pas.")
        if any(layer == "neo4j" for layer in (
            self.memory.knowledge_graph,
            self.memory.memory_graph,
            self.memory.code_graph,
            self.memory.task_memory,
        )) and not self.memory.neo4j_uri:
            issues.append("La mémoire utilise Neo4j sans adresse (neo4j_uri) : cette partie ne marchera pas.")
        if not self.project.name.strip():
            issues.append("Le projet n'a pas de nom (project.name dans project-context.yaml).")

        return issues

    # ── Factory methods ───────────────────────────────────────────────

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GrimoireConfig:
        """Build a :class:`GrimoireConfig` from a parsed YAML dict.

        Raises :class:`GrimoireConfigError` on validation failures.
        """
        if not isinstance(data, dict):
            raise GrimoireConfigError("Config root must be a YAML mapping", error_code=CONFIG_PARSE_ERROR.code)

        raw_project = data.get("project")
        if not isinstance(raw_project, dict) or not raw_project.get("name"):
            raise GrimoireConfigError(
                "Config must contain a 'project' section with a 'name' field",
                error_code=CONFIG_MISSING_SECTION.code,
            )

        raw_archetypes = data.get("installed_archetypes") or []
        extra = {k: v for k, v in data.items() if k not in _KNOWN_TOP_KEYS}

        return cls(
            project=ProjectConfig.from_dict(raw_project),
            user=UserConfig.from_dict(data.get("user") or {}),
            memory=MemoryConfig.from_dict(data.get("memory") or {}),
            agents=AgentsConfig.from_dict(data.get("agents") or {}),
            hosts=HostsConfig.from_dict(data.get("hosts") or {}),
            needs=NeedsConfig.from_dict(data.get("needs") or {}),
            source=SourceConfig.from_dict(data.get("source") or {}),
            governance=GovernanceConfig.from_dict(data.get("governance")),
            installed_archetypes=tuple(str(a) for a in raw_archetypes),
            extra=extra,
        )

    @classmethod
    def from_yaml(cls, path: Path) -> GrimoireConfig:
        """Load config from a YAML file.

        Raises :class:`GrimoireConfigError` if the file is missing, unreadable,
        or contains invalid YAML.
        """
        if not path.is_file():
            raise GrimoireConfigError(f"Config file not found: {path}", error_code=CONFIG_NOT_FOUND.code)

        try:
            from ruamel.yaml import YAML

            yaml = YAML(typ="safe")
            raw = yaml.load(path)
        except ImportError:
            # Fallback to PyYAML if ruamel not available
            try:
                import yaml as pyyaml  # type: ignore[import-untyped]

                with open(path) as fh:
                    raw = pyyaml.safe_load(fh)
            except Exception as exc:
                raise GrimoireConfigError(f"Cannot parse '{path}': {exc}", error_code=CONFIG_PARSE_ERROR.code) from exc
        except Exception as exc:
            raise GrimoireConfigError(f"Cannot parse '{path}': {exc}", error_code=CONFIG_PARSE_ERROR.code) from exc

        if raw is None:
            raise GrimoireConfigError(f"Config file is empty: {path}", error_code=CONFIG_PARSE_ERROR.code)

        return cls.from_dict(raw)

    @classmethod
    def find_and_load(cls, start: Path | None = None) -> GrimoireConfig:
        """Walk up the directory tree to find ``project-context.yaml``.

        Starts from *start* (default: cwd) and searches upward.
        Raises :class:`GrimoireConfigError` if no config file is found.
        """
        current = (start or Path.cwd()).resolve()
        for parent in [current, *current.parents]:
            candidate = parent / "project-context.yaml"
            if candidate.is_file():
                return cls.from_yaml(candidate)
        raise GrimoireConfigError(
            f"No 'project-context.yaml' found in {current} or any parent directory",
            error_code=CONFIG_NOT_FOUND.code,
        )


def governance_block(moa: str, *, confirmed: bool = False) -> str:
    """La section ``governance`` (#1342) ; vide quand aucune MOA humaine n'est nommée : le doctor avertira.

    *confirmed* : un humain a nommé la MOA (l'assistant interactif) — le gate d'exigence (lot M3) part en ``block``.
    Sinon (``init -y``, nom git deviné), la section est écrite mais le gate reste en ``warn`` : un nom deviné ne
    bloque personne tant qu'un humain ne l'a pas confirmé en passant ``requirement_gate`` à ``block``.
    """
    if not moa or moa_name_problem(moa):
        return ""
    quoted = json.dumps(moa, ensure_ascii=False)
    gate = "block" if confirmed else "warn"
    note = "" if confirmed else (
        "  # MOA déduite du nom git, non confirmée : vérifie-la, puis passe requirement_gate à block\n"
    )
    return (
        f"\ngovernance:\n{note}  roles:\n    moa: {quoted}\n    moe: \"orchestrateur\"\n"
        f"  requirement_gate: {gate}\n"
    )
