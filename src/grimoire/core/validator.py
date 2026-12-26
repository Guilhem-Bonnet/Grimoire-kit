"""Schema validation for project-context.yaml.

Validates structure, types, constraints, and references with
actionable error messages.

Usage::

    from grimoire.core.validator import validate_config

    errors = validate_config(data, project_root=Path("."))
    if errors:
        for e in errors:
            print(f"  {e}")
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from grimoire.core.project_types import KNOWN_ARCHETYPES, VALID_PROJECT_TYPES

__all__ = ["ValidationError", "validate_config", "validate_project"]

# ── Validation result ─────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class ValidationError:
    """A single validation problem."""

    path: str  # YAML path like "project.name"
    message: str
    suggestion: str = ""

    def __str__(self) -> str:
        s = f"[{self.path}] {self.message}" if self.path else self.message
        if self.suggestion:
            s += f"  → {self.suggestion}"
        return s


# ── Known enums ───────────────────────────────────────────────────────────────

_VALID_TYPES = frozenset(VALID_PROJECT_TYPES)

_VALID_SKILL_LEVELS = frozenset({"beginner", "intermediate", "expert"})

_VALID_BACKENDS = frozenset({
    "auto", "local", "lexical", "tantivy-local", "qdrant-local", "qdrant-server", "weaviate-server", "mempalace", "ollama",
})
_VALID_SHORT_TERM_BACKENDS = frozenset({"sqlite", "redis", "none"})
_VALID_LAYER_MODES = frozenset({
    "disabled", "planned", "sqlite-sidecar", "qdrant", "weaviate", "neo4j", "runtime-dashboard",
})

_VALID_HOST_ALIASES = frozenset({"claude", "copilot", "codex", "cursor", "gemini", "opencode", "kimi", "zed"})

# Known keys per section for unknown-key detection
_KNOWN_TOP_KEYS = frozenset({
    "project", "user", "memory", "agents", "hosts", "needs", "installed_archetypes", "proposals", "source",
    "cockpit",
    "governance",
})

_KNOWN_PROJECT_KEYS = frozenset({
    "name", "description", "type", "metaphor", "stack", "repos",
})

_KNOWN_USER_KEYS = frozenset({
    "name", "language", "document_language", "skill_level",
})

_KNOWN_MEMORY_KEYS = frozenset({
    "backend", "vector_database", "retrieval_mode", "collection_prefix", "embedding_model", "qdrant_url",
    "weaviate_url", "weaviate_api_key_env", "weaviate_collection",
    "neo4j_uri", "neo4j_user", "neo4j_password_env", "neo4j_database",
    "migration_source_backend", "migration_target_backend", "migration_bundle_path",
    "mempalace_path", "ollama_url",
    "layer_profile", "short_term_backend", "redis_url", "knowledge_graph", "memory_graph", "code_graph",
    "task_memory", "visualization",
})

_KNOWN_AGENTS_KEYS = frozenset({
    "archetype", "custom_agents", "delegation", "entry", "freshness_threshold_days",
})

_KNOWN_HOSTS_KEYS = frozenset({
    "enabled", "preserve", "copilot_session_logs",
})

_VALID_EXECUTION_NEED_IDS = frozenset({
    "test-runner", "lint", "typecheck", "build", "migration-tool", "format",
})

_KNOWN_NEEDS_KEYS = frozenset({
    "commands",
})

_KNOWN_PROPOSALS_KEYS = frozenset({
    "threshold",
})

_KNOWN_SOURCE_KEYS = frozenset({
    "assist",
})

_KNOWN_SOURCE_ASSIST_KEYS = frozenset({
    "model", "allow_lan",
})


def _suggest_key(unknown: str, known: frozenset[str]) -> str:
    """Return 'Did you mean X?' if a close match exists, else ''."""
    matches = difflib.get_close_matches(unknown, sorted(known), n=1, cutoff=0.6)
    return f"Did you mean '{matches[0]}'?" if matches else ""


def _check_unknown_keys(
    section: dict[str, Any],
    known: frozenset[str],
    path: str,
    errors: list[ValidationError],
) -> None:
    """Emit warnings for unrecognised keys in a config section."""
    for key in section:
        if key not in known:
            errors.append(ValidationError(
                path=f"{path}.{key}" if path else key,
                message=f"Unknown key '{key}'.",
                suggestion=_suggest_key(key, known),
            ))


def _check_enum_field(
    value: Any,
    valid: frozenset[str],
    path: str,
    unknown_label: str,
    valid_label: str,
    errors: list[ValidationError],
) -> None:
    """Validate a scalar "string enum" field (``project.type``,
    ``user.skill_level``, ``memory.backend``, the memory layer modes,
    ``agents.archetype``) without crashing on an unhashable value.

    ``value not in valid`` — the plain membership test this replaces —
    raises ``TypeError: unhashable type`` on some container-shaped values
    before the comparison is even attempted. A list or a mapping is reported
    as such; any other exotic value is compared through its ``str()``.
    """
    if isinstance(value, (list, tuple, dict)):
        kind = "a mapping" if isinstance(value, dict) else "a list"
        errors.append(ValidationError(
            path=path,
            message=f"'{path}' must be a string (got {kind}).",
        ))
        return
    rendered = value if isinstance(value, (str, bool, int, float)) else str(value)
    if rendered not in valid:
        errors.append(ValidationError(
            path=path,
            message=f"{unknown_label} '{rendered}'.",
            suggestion=f"{valid_label}: {', '.join(sorted(valid))}",
        ))


# ── Validators ────────────────────────────────────────────────────────────────


def validate_config(
    data: Any,
    *,
    project_root: Path | None = None,
) -> list[ValidationError]:
    """Validate a parsed YAML dict against the Grimoire schema.

    Returns a list of :class:`ValidationError`; empty list means valid.
    """
    errors: list[ValidationError] = []

    if not isinstance(data, dict):
        errors.append(ValidationError(
            path="(root)",
            message="Config must be a YAML mapping.",
            suggestion="Ensure the file starts with key-value pairs.",
        ))
        return errors

    # Required: project section
    if "project" not in data:
        errors.append(ValidationError(
            path="project",
            message="Missing required 'project' section.",
            suggestion="Add: project:\\n  name: \"my-project\"",
        ))
    else:
        _validate_project(data["project"], errors)

    # Optional sections
    if "user" in data:
        _validate_user(data["user"], errors)

    if "memory" in data:
        _validate_memory(data["memory"], errors)

    if "agents" in data:
        _validate_agents(data["agents"], errors)

    if "hosts" in data:
        _validate_hosts(data["hosts"], errors)

    if "needs" in data:
        _validate_needs(data["needs"], errors)

    if "installed_archetypes" in data:
        _validate_installed_archetypes(data["installed_archetypes"], errors)

    if "proposals" in data:
        _validate_proposals(data["proposals"], errors)

    if "source" in data:
        _validate_source(data["source"], errors)

    if "governance" in data:
        _validate_governance(data["governance"], errors)

    # Unknown top-level keys
    _check_unknown_keys(data, _KNOWN_TOP_KEYS, "", errors)

    return errors


def validate_project(project_root: Path) -> list[ValidationError]:
    """Les erreurs de ``project-context.yaml``, fichier absent ou mal écrit compris : jamais une exception."""
    from grimoire.tools._common import load_yaml

    path = project_root / "project-context.yaml"
    if not path.is_file():
        return [ValidationError("", "project-context.yaml est absent.", "Lance grimoire start pour installer Grimoire ici.")]
    try:
        data = load_yaml(path)
    except OSError as exc:
        mark = getattr(exc.__cause__, "problem_mark", None)
        where = f"mal écrit à la ligne {mark.line + 1}" if mark else f"illisible : {exc}"
        return [ValidationError("", f"project-context.yaml est {where}.", "")]
    return validate_config(data, project_root=project_root)


def _validate_project(section: Any, errors: list[ValidationError]) -> None:
    if not isinstance(section, dict):
        errors.append(ValidationError(
            path="project",
            message="'project' must be a mapping.",
        ))
        return

    # project.name required
    name = section.get("name")
    if not name or not isinstance(name, str):
        errors.append(ValidationError(
            path="project.name",
            message="'project.name' is required and must be a non-empty string.",
        ))

    # project.type
    ptype = section.get("type")
    if ptype is not None:
        _check_enum_field(ptype, _VALID_TYPES, "project.type", "Unknown project type", "Valid types", errors)

    # project.stack
    stack = section.get("stack")
    if stack is not None:
        if not isinstance(stack, list):
            errors.append(ValidationError(
                path="project.stack",
                message="'project.stack' must be a list of strings.",
            ))
        elif not all(isinstance(s, str) for s in stack):
            errors.append(ValidationError(
                path="project.stack",
                message="All stack entries must be strings.",
            ))

    # project.repos
    repos = section.get("repos")
    if repos is not None:
        if not isinstance(repos, list):
            errors.append(ValidationError(
                path="project.repos",
                message="'project.repos' must be a list.",
            ))
        else:
            for i, repo in enumerate(repos):
                if not isinstance(repo, dict):
                    errors.append(ValidationError(
                        path=f"project.repos[{i}]",
                        message="Each repo must be a mapping with 'name'.",
                    ))
                    continue
                repo_name = repo.get("name")
                if not repo_name:
                    errors.append(ValidationError(
                        path=f"project.repos[{i}].name",
                        message="Repo must have a 'name' field.",
                    ))
                elif not isinstance(repo_name, str):
                    # Present and truthy but not a string (e.g. `name: 123`) —
                    # schema.py declares `repos[].name` as a string.
                    errors.append(ValidationError(
                        path=f"project.repos[{i}].name",
                        message="Repo 'name' must be a string.",
                    ))
                # schema.py declares `path` and `default_branch` as strings
                # too — checked unconditionally, independent of the `name`
                # outcome above.
                for repo_key, repo_message in (
                    ("path", "Repo 'path' must be a string."),
                    ("default_branch", "Repo 'default_branch' must be a string."),
                ):
                    repo_value = repo.get(repo_key)
                    if repo_value is not None and not isinstance(repo_value, str):
                        errors.append(ValidationError(
                            path=f"project.repos[{i}].{repo_key}",
                            message=repo_message,
                        ))

    _check_unknown_keys(section, _KNOWN_PROJECT_KEYS, "project", errors)


def _validate_user(section: Any, errors: list[ValidationError]) -> None:
    if not isinstance(section, dict):
        errors.append(ValidationError(
            path="user",
            message="'user' must be a mapping.",
        ))
        return

    skill = section.get("skill_level")
    if skill is not None:
        _check_enum_field(skill, _VALID_SKILL_LEVELS, "user.skill_level", "Invalid skill level", "Valid levels", errors)

    # schema.py declares name/language/document_language as strings, but
    # unlike skill_level they were never type-checked at all.
    for key in ("name", "language", "document_language"):
        value = section.get(key)
        if value is not None and not isinstance(value, str):
            errors.append(ValidationError(
                path=f"user.{key}",
                message=f"'user.{key}' must be a string.",
            ))

    _check_unknown_keys(section, _KNOWN_USER_KEYS, "user", errors)


def _validate_memory(section: Any, errors: list[ValidationError]) -> None:
    if not isinstance(section, dict):
        errors.append(ValidationError(
            path="memory",
            message="'memory' must be a mapping.",
        ))
        return

    backend = section.get("backend")
    if backend is not None:
        _check_enum_field(backend, _VALID_BACKENDS, "memory.backend", "Unknown memory backend", "Valid backends", errors)
    short_term_backend = section.get("short_term_backend")
    if short_term_backend is not None:
        _check_enum_field(
            short_term_backend,
            _VALID_SHORT_TERM_BACKENDS,
            "memory.short_term_backend",
            "Unknown short-term memory backend",
            "Valid short-term backends",
            errors,
        )
    for key in ("knowledge_graph", "memory_graph", "code_graph", "task_memory", "visualization"):
        mode = section.get(key)
        if mode is not None:
            _check_enum_field(mode, _VALID_LAYER_MODES, f"memory.{key}", "Unknown memory layer mode", "Valid modes", errors)

    _check_unknown_keys(section, _KNOWN_MEMORY_KEYS, "memory", errors)


def _validate_agents(section: Any, errors: list[ValidationError]) -> None:
    if not isinstance(section, dict):
        errors.append(ValidationError(
            path="agents",
            message="'agents' must be a mapping.",
        ))
        return

    archetype = section.get("archetype")
    if archetype is not None:
        _check_enum_field(
            archetype, KNOWN_ARCHETYPES, "agents.archetype", "Unknown archetype", "Valid archetypes", errors
        )

    custom = section.get("custom_agents")
    if custom is not None:
        if not isinstance(custom, list):
            errors.append(ValidationError(
                path="agents.custom_agents",
                message="'agents.custom_agents' must be a list of strings.",
            ))
        else:
            seen: set[str] = set()
            for i, agent_id in enumerate(custom):
                if not isinstance(agent_id, str):
                    errors.append(ValidationError(
                        path=f"agents.custom_agents[{i}]",
                        message="Agent ID must be a string.",
                    ))
                elif agent_id in seen:
                    errors.append(ValidationError(
                        path=f"agents.custom_agents[{i}]",
                        message=f"Duplicate agent ID '{agent_id}'.",
                        suggestion="Remove the duplicate entry.",
                    ))
                else:
                    seen.add(agent_id)

    threshold = section.get("freshness_threshold_days")
    if threshold is not None and (isinstance(threshold, bool) or not isinstance(threshold, int) or threshold < 1):
        errors.append(ValidationError(
            path="agents.freshness_threshold_days",
            message="'agents.freshness_threshold_days' must be a positive integer (days).",
        ))

    from grimoire.core.config import DELEGATION_MODES

    delegation = section.get("delegation")
    if delegation is not None and delegation not in DELEGATION_MODES:
        errors.append(ValidationError(
            path="agents.delegation",
            message=f"'agents.delegation' must be one of: {', '.join(DELEGATION_MODES)}.",
        ))

    _check_unknown_keys(section, _KNOWN_AGENTS_KEYS, "agents", errors)


def _validate_governance(section: Any, errors: list[ValidationError]) -> None:
    """``governance.roles`` — MOA (humain, obligatoire dès que la section existe) et MOE (défaut : orchestrateur)."""
    if section is None:
        return
    if not isinstance(section, dict):
        errors.append(ValidationError(path="governance", message="'governance' must be a mapping."))
        return
    from grimoire.core.config import REQUIREMENT_GATE_MODES, moa_name_problem

    gate = section.get("requirement_gate")
    if gate is not None and gate not in REQUIREMENT_GATE_MODES:
        errors.append(ValidationError(
            path="governance.requirement_gate",
            message=f"'governance.requirement_gate' must be one of {', '.join(REQUIREMENT_GATE_MODES)}.",
            suggestion="requirement_gate: warn",
        ))
    known = frozenset({"roles", "requirement_gate"})
    roles = section.get("roles")
    if roles is None:
        _check_unknown_keys(section, known, "governance", errors)
        return
    if not isinstance(roles, dict):
        errors.append(ValidationError(path="governance.roles", message="'governance.roles' must be a mapping."))
        return
    for role, required in (("moa", True), ("moe", False)):
        value = roles.get(role)
        path = f"governance.roles.{role}"
        if value is None:
            if required:
                errors.append(ValidationError(
                    path=path,
                    message="'governance.roles.moa' is required: name the human who owns the need.",
                    suggestion='moa: "Prénom Nom"',
                ))
        elif not isinstance(value, str):
            errors.append(ValidationError(path=path, message=f"'{path}' must be a string (a name)."))
        elif not value.strip():
            errors.append(ValidationError(path=path, message=f"'{path}' must not be empty."))
        elif role == "moa" and (problem := moa_name_problem(value)):
            errors.append(ValidationError(path=path, message=f"'{path}' {problem}."))
    _check_unknown_keys(roles, frozenset({"moa", "moe"}), "governance.roles", errors)
    _check_unknown_keys(section, known, "governance", errors)


def _validate_hosts(section: Any, errors: list[ValidationError]) -> None:
    """``hosts.enabled`` — issue #177 (petite version). A declared subset of
    known hosts; absent key means "detect from the repo" (see
    :mod:`grimoire.hosts.detection`)."""
    if not isinstance(section, dict):
        errors.append(ValidationError(
            path="hosts",
            message="'hosts' must be a mapping.",
        ))
        return

    enabled = section.get("enabled")
    if enabled is not None:
        if not isinstance(enabled, list):
            errors.append(ValidationError(
                path="hosts.enabled",
                message="'hosts.enabled' must be a list of host ids.",
            ))
        else:
            seen: set[str] = set()
            for i, host_id in enumerate(enabled):
                if not isinstance(host_id, str):
                    errors.append(ValidationError(
                        path=f"hosts.enabled[{i}]",
                        message="Host id must be a string.",
                    ))
                    continue
                if host_id not in _VALID_HOST_ALIASES:
                    errors.append(ValidationError(
                        path=f"hosts.enabled[{i}]",
                        message=f"Unknown host id '{host_id}'.",
                        suggestion=f"Valid hosts: {', '.join(sorted(_VALID_HOST_ALIASES))}",
                    ))
                elif host_id in seen:
                    errors.append(ValidationError(
                        path=f"hosts.enabled[{i}]",
                        message=f"Duplicate host id '{host_id}'.",
                        suggestion="Remove the duplicate entry.",
                    ))
                else:
                    seen.add(host_id)

    preserve = section.get("preserve")
    if preserve is not None:
        if not isinstance(preserve, list):
            errors.append(ValidationError(
                path="hosts.preserve",
                message="'hosts.preserve' must be a list of relative file paths.",
            ))
        else:
            for i, item in enumerate(preserve):
                if not isinstance(item, str):
                    errors.append(ValidationError(
                        path=f"hosts.preserve[{i}]",
                        message="Preserved path must be a string.",
                    ))
                    continue
                text = item.strip().replace("\\", "/").removeprefix("./")
                if not text or text.startswith("/") or ".." in text.split("/") or (len(text) > 1 and text[1] == ":"):
                    errors.append(ValidationError(
                        path=f"hosts.preserve[{i}]",
                        message=(
                            f"Invalid path '{item}' in 'hosts.preserve': "
                            "expected a path relative to the project root."
                        ),
                    ))

    _check_unknown_keys(section, _KNOWN_HOSTS_KEYS, "hosts", errors)


def _validate_needs(section: Any, errors: list[ValidationError]) -> None:
    """``needs.commands`` — issue #205, lot 2. Lie un besoin d'exécution du
    catalogue (``test-runner``, ``lint``...) à la commande réelle du projet ;
    absent, le besoin retombe sur la détection par marqueurs (voir
    :mod:`grimoire.core.execution_needs`)."""
    if not isinstance(section, dict):
        errors.append(ValidationError(
            path="needs",
            message="'needs' must be a mapping.",
        ))
        return

    commands = section.get("commands")
    if commands is not None:
        if not isinstance(commands, dict):
            errors.append(ValidationError(
                path="needs.commands",
                message="'needs.commands' must be a mapping of need id to command.",
            ))
        else:
            for need_id, command in commands.items():
                if need_id not in _VALID_EXECUTION_NEED_IDS:
                    errors.append(ValidationError(
                        path=f"needs.commands.{need_id}",
                        message=f"Unknown need id '{need_id}'.",
                        suggestion=f"Valid needs: {', '.join(sorted(_VALID_EXECUTION_NEED_IDS))}",
                    ))
                elif not isinstance(command, str) or not command.strip():
                    errors.append(ValidationError(
                        path=f"needs.commands.{need_id}",
                        message=f"'needs.commands.{need_id}' must be a non-empty string.",
                    ))

    _check_unknown_keys(section, _KNOWN_NEEDS_KEYS, "needs", errors)


def _validate_proposals(section: Any, errors: list[ValidationError]) -> None:
    """``proposals.threshold`` — the repetition count the déclencheur (#395) waits for.

    Never 1: a threshold that low would turn a single non-choice into a
    proposal, exactly what the issue refuses. An out-of-range value is a
    config error here, not silently clamped — the runtime clamp in
    :mod:`grimoire.proposals` is a last line of defence, not a substitute
    for telling the author their config does not mean what they wrote.
    """
    if not isinstance(section, dict):
        errors.append(ValidationError(
            path="proposals",
            message="'proposals' must be a mapping.",
        ))
        return

    threshold = section.get("threshold")
    if threshold is not None and (not isinstance(threshold, int) or isinstance(threshold, bool) or threshold < 2):
        errors.append(ValidationError(
            path="proposals.threshold",
            message="'proposals.threshold' must be an integer of at least 2.",
            suggestion="A single non-choice never earns a proposal — pick 2 or higher.",
        ))

    _check_unknown_keys(section, _KNOWN_PROPOSALS_KEYS, "proposals", errors)


def _validate_installed_archetypes(
    section: Any, errors: list[ValidationError]
) -> None:
    if not isinstance(section, list):
        errors.append(ValidationError(
            path="installed_archetypes",
            message="'installed_archetypes' must be a list of strings.",
        ))
        return

    # schema.py declares items as strings, but the container check above
    # never verified them.
    for i, item in enumerate(section):
        if not isinstance(item, str):
            errors.append(ValidationError(
                path=f"installed_archetypes[{i}]",
                message="Archetype identifier must be a string.",
            ))


def _validate_source(section: Any, errors: list[ValidationError]) -> None:
    """``source.assist`` — the Source editor's local-model suggestion opt-in
    (issue #280, voie 2). Mirrors :class:`grimoire.core.config.SourceAssistConfig`:
    ``model`` (string, empty disables the feature) and ``allow_lan`` (boolean,
    second opt-in for a non-loopback Ollama URL)."""
    if not isinstance(section, dict):
        errors.append(ValidationError(
            path="source",
            message="'source' must be a mapping.",
        ))
        return

    assist = section.get("assist")
    if assist is not None:
        if not isinstance(assist, dict):
            errors.append(ValidationError(
                path="source.assist",
                message="'source.assist' must be a mapping.",
            ))
        else:
            model = assist.get("model")
            if model is not None and not isinstance(model, str):
                errors.append(ValidationError(
                    path="source.assist.model",
                    message="'source.assist.model' must be a string.",
                ))

            allow_lan = assist.get("allow_lan")
            if allow_lan is not None and not isinstance(allow_lan, bool):
                errors.append(ValidationError(
                    path="source.assist.allow_lan",
                    message="'source.assist.allow_lan' must be a boolean.",
                ))

            _check_unknown_keys(assist, _KNOWN_SOURCE_ASSIST_KEYS, "source.assist", errors)

    _check_unknown_keys(section, _KNOWN_SOURCE_KEYS, "source", errors)
