"""``grimoire up`` — one-command project bring-up.

Chains the full onboarding journey behind a single, idempotent command:

    init (express) -> identity propagation -> standard init -> doctor summary

Also hosts the fast environment checks (uv, docker, qdrant, ollama, .mcp.json,
venv) shared with ``grimoire doctor``, plus the artifact repair helper used by
``grimoire doctor --fix`` (agent wrappers + .mcp.json regeneration).

Every probe is designed to be fast and non-blocking: socket connects use a
0.5 s timeout, subprocesses a 2 s timeout, and a missing tool never crashes.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

import typer
from rich.console import Console
from rich.markup import escape

from grimoire.cli import cmd_setup
from grimoire.cli.cmd_up_hosts import step_host_sync as _step_host_sync
from grimoire.cli.cmd_up_identity import set_config_user_name as _set_config_user_name
from grimoire.cli.cmd_up_team import step_team as _step_team
from grimoire.cli.doctor_acp import check_acp_hosts
from grimoire.cli.doctor_codex import check_codex_hooks
from grimoire.cli.doctor_copilot import check_copilot_hooks
from grimoire.cli.doctor_hooks import (
    INSTALL_KIT_REMEDY,
    check_copilot_guard_timeout,
    check_guard_timeout,
    check_hook_commands,
    check_hook_path,
)
from grimoire.cli.doctor_instructions import check_instruction_files
from grimoire.cli.doctor_mcp import (
    check_grimoire_boot,
    check_mcp_processes,
    check_mcp_skills,
    check_mcp_spec_http,
    check_project_sources,
    check_session_weight,
    launcher_name,
)
from grimoire.cli.doctor_services import check_neo4j, check_ollama, check_qdrant, check_redis, check_weaviate
from grimoire.cli.env_checks import EnvCheck
from grimoire.cli.install_choices import KNOWN_BACKENDS, check_choices, split_names
from grimoire.cli.install_report import InstallFacts, counted, say
from grimoire.cli.up_report import render_report
from grimoire.core import layout
from grimoire.core.config import GrimoireConfig, badly_written_line
from grimoire.core.exceptions import GrimoireConfigError, GrimoireError
from grimoire.hosts.hook_launcher import expand_project_dir, path_without_active_venv

if TYPE_CHECKING:
    from grimoire.core.archetype_resolver import ResolvedArchetype

# NOTE (issue #405): cmd_init/core.scaffold/hosts.sync are only needed by the
# actual `up`/`--fix` code paths below, not by `run_env_checks` — which
# `grimoire doctor` imports unconditionally on every run. Importing them here
# at module level meant every `grimoire doctor .` paid for `grimoire init`'s
# full dependency tree (scaffold, memory, missions, hosts.*) just to reach a
# handful of socket probes. They're imported lazily, next to their one use
# each, instead.

console = Console(stderr=True)

# Fast-probe budgets — never blocking.
_SOCKET_TIMEOUT = 0.5
_SUBPROCESS_TIMEOUT = 2.0

# Directories reconciled by ``up`` (mirrors app.py doctor requirements).
_RECONCILE_DIRS = ("_grimoire", "_grimoire-output", "_grimoire/_memory")

_STANDARD_PROFILE_MARKER = Path("_grimoire/standard/standard-profile.yaml")

#: Pourquoi une étape n'a rien pu faire : il n'y a pas (encore) de projet Grimoire ici.
NOT_INSTALLED = "Grimoire n'est pas installé ici"


# ── Environment checks (shared with grimoire doctor) ─────────────────────────


def _tcp_reachable(url: str, default_port: int, *, timeout: float = _SOCKET_TIMEOUT) -> bool:
    """True when a TCP connect to *url* succeeds within *timeout* seconds."""
    raw = url if "//" in url else f"//{url}"
    try:
        parsed = urlparse(raw)
        host = parsed.hostname or "localhost"
        port = parsed.port or default_port
    except ValueError:
        return False
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def check_uv() -> EnvCheck:
    """Optional: is the ``uv`` package manager on PATH?"""
    path = shutil.which("uv")
    if path:
        return EnvCheck("env_uv", passed=True, level="ok", detail=f"uv available ({path})")
    return EnvCheck(
        "env_uv",
        passed=True,
        level="info",
        detail="uv not found on PATH (optional, speeds up Python installs)",
        remedy="curl -LsSf https://astral.sh/uv/install.sh | sh",
    )


def check_docker() -> EnvCheck:
    """Optional: is docker installed and its daemon reachable?"""
    if shutil.which("docker") is None:
        return EnvCheck(
            "env_docker",
            passed=True,
            level="info",
            detail="docker not found on PATH (optional, needed for Qdrant/Weaviate services)",
            remedy="install Docker: https://docs.docker.com/get-docker/",
        )
    try:
        proc = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            timeout=_SUBPROCESS_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        proc = None
    if proc is not None and proc.returncode == 0:
        version = proc.stdout.strip() or "unknown"
        return EnvCheck("env_docker", passed=True, level="ok", detail=f"docker daemon reachable (server {version})")
    return EnvCheck(
        "env_docker",
        passed=True,
        level="info",
        detail="docker CLI present but the daemon is not reachable",
        remedy="start the daemon: sudo systemctl start docker",
    )


def check_embedding_model(target: Path | None = None) -> EnvCheck:
    """Is a local embedding model reachable without going to the network?

    Never downloads and never probes a remote host: it only reads what the
    project declares and looks on disk. A closed site needs to know this before
    the first search, not during it.
    """
    from grimoire.memory.bundle import default_install_root

    cfg = _load_config_quiet(target) if target is not None else None
    mem = cfg.memory if cfg is not None else None

    if mem is not None and (not mem.vector_database or mem.retrieval_mode == "lexical"):
        return EnvCheck(
            "env_embedding_model",
            passed=True,
            level="ok",
            detail="lexical retrieval — no embedding model needed",
        )

    model_path = (mem.embedding_model_path if mem is not None else "").strip()
    if model_path:
        resolved = Path(model_path).expanduser()
        if resolved.is_dir() and any(resolved.iterdir()):
            return EnvCheck(
                "env_embedding_model",
                passed=True,
                level="ok",
                detail=f"embedding model available offline at {resolved}",
            )
        return EnvCheck(
            "env_embedding_model",
            passed=True,
            level="warn",
            detail=f"Le modèle de recherche est introuvable dans {resolved} : la recherche en mémoire ne marchera pas.",
            remedy="grimoire memory bundle install <archive> --configure",
        )

    installed = default_install_root()
    bundles = sorted(p.parent.name for p in installed.glob("*/model") if p.is_dir()) if installed.is_dir() else []
    if bundles:
        return EnvCheck(
            "env_embedding_model",
            passed=True,
            level="info",
            detail=f"bundle(s) installed but not wired in: {', '.join(bundles)}",
            remedy="set memory.embedding_model_path, or re-run bundle install --configure",
        )

    offline = bool(mem.embedding_offline) if mem is not None else False
    if offline:
        return EnvCheck(
            "env_embedding_model",
            passed=True,
            level="warn",
            detail="Le projet est réglé hors ligne, sans modèle de recherche : la recherche en mémoire ne marchera pas.",
            remedy="grimoire memory bundle install <archive> --configure",
        )
    return EnvCheck(
        "env_embedding_model",
        passed=True,
        level="info",
        detail="no local embedding model — the first search will download one",
        remedy="on a closed site: grimoire memory bundle export, then install",
    )


def check_venv() -> EnvCheck:
    """Info: is the interpreter running inside a virtualenv?"""
    in_venv = sys.prefix != sys.base_prefix
    if in_venv:
        return EnvCheck("env_venv", passed=True, level="ok", detail=f"virtualenv active ({sys.prefix})")
    return EnvCheck(
        "env_venv",
        passed=True,
        level="info",
        detail="not running inside a virtualenv (sys.prefix == sys.base_prefix)",
    )


def _looks_like_path(value: str) -> bool:
    """Heuristic: does an .mcp.json argument look like a filesystem path?"""
    if not value or value.startswith("-"):
        return False
    return value.startswith(("/", "./", "../", "~")) or (os.sep in value and Path(value).suffix != "")


# Package-runner launchers: their first non-flag argument is a package spec
# (npm registry name, PyPI name, image ref…), never a local file path, even
# when it happens to contain a "/" and a version-like suffix
# (e.g. "@playwright/mcp@0.0.80"). Matched on the executable's base name so
# an absolute path to the launcher (e.g. "/usr/bin/npx") still counts.
_PACKAGE_LAUNCHERS = frozenset({"npx", "bunx", "uvx", "pipx", "docker", "podman"})


def _resolve_ref(target: Path, value: str) -> bool:
    """True when *value* resolves to an existing file/dir (absolute or project-relative)."""
    p = Path(value).expanduser()
    if p.is_absolute():
        return p.exists()
    return (target / p).exists()


def check_mcp_json(target: Path) -> list[EnvCheck]:
    """Verify that commands/paths referenced by the project ``.mcp.json`` exist.

    Missing ``.mcp.json`` yields no check (``doctor --fix`` can create it);
    a present file with broken references yields a hard FAIL.
    """
    mcp_path = target / ".mcp.json"
    if not mcp_path.is_file():
        return []
    try:
        data = json.loads(mcp_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [EnvCheck(
            "mcp_json",
            passed=False,
            level="fail",
            detail=f"Le fichier .mcp.json est mal écrit, ton assistant n'a pas les outils du projet : {exc}",
            remedy="corrige le fichier, ou supprime-le puis lance grimoire doctor --fix",
            optional=False,
        )]

    servers = data.get("mcpServers")
    if not isinstance(servers, dict) or not servers:
        return [EnvCheck(
            "mcp_json",
            passed=True,
            level="info",
            detail=".mcp.json present but declares no mcpServers",
        )]

    checks: list[EnvCheck] = []
    for server_name, spec in servers.items():
        if not isinstance(spec, dict):
            checks.append(EnvCheck(
                f"mcp_{server_name}",
                passed=False,
                level="fail",
                detail=f"Dans .mcp.json, l'outil '{server_name}' est mal écrit : ton assistant ne l'aura pas.",
                remedy="corrige .mcp.json, ou retire cette entrée puis lance grimoire doctor --fix",
                optional=False,
            ))
            continue
        if (http_check := check_mcp_spec_http(server_name, spec)) is not None:
            checks.append(http_check)
            continue
        broken: list[str] = []
        command = str(spec.get("command", "")).strip()
        launcher = launcher_name(command) if command else ""
        is_package_launcher = launcher in _PACKAGE_LAUNCHERS
        command_ok = True
        if command:
            # Ce que voit l'hôte qui lance le serveur : PATH sans le venv actif (#760).
            command = expand_project_dir(command, target)
            command_ok = shutil.which(command, path=path_without_active_venv()) is not None or _resolve_ref(target, command)
            if not command_ok:
                if is_package_launcher:
                    broken.append(f"programme de lancement '{command}' introuvable")
                else:
                    broken.append(f"programme '{command}' introuvable")
        args = spec.get("args", [])
        package_spec: str | None = None
        if isinstance(args, list):
            for arg in args:
                arg_str = str(arg)
                if is_package_launcher:
                    # The launcher resolves packages itself (npm registry, PyPI,
                    # an image ref…); its first non-flag argument is a package
                    # spec, not a local path, even when it contains "/" and a
                    # version suffix (e.g. "@playwright/mcp@0.0.80").
                    if package_spec is None and arg_str and not arg_str.startswith("-"):
                        package_spec = arg_str
                    continue
                if _looks_like_path(arg_str) and not _resolve_ref(target, arg_str):
                    broken.append(f"fichier '{arg_str}' absent")
        if broken:
            remedy = f"corrige l'entrée '{server_name}' de .mcp.json"
            if not command_ok:
                remedy = INSTALL_KIT_REMEDY if launcher == "grimoire-mcp" else f"installe {launcher}, ou {remedy}"
            checks.append(EnvCheck(
                f"mcp_{server_name}",
                passed=False,
                level="fail",
                detail=f"L'outil '{server_name}' de .mcp.json ne peut pas démarrer, ton assistant ne l'aura pas : {'; '.join(broken)}",
                remedy=remedy,
                optional=False,
            ))
        elif is_package_launcher:
            checks.append(EnvCheck(
                f"mcp_{server_name}",
                passed=True,
                level="info",
                detail=(
                    f".mcp.json server '{server_name}' uses {launcher}"
                    + (f" to run package '{package_spec}'" if package_spec else "")
                    + " (not verified locally, resolved at launch)"
                ),
            ))
        else:
            checks.append(EnvCheck(
                f"mcp_{server_name}",
                passed=True,
                level="ok",
                detail=f".mcp.json server '{server_name}' resolves ({command or 'no command'})",
            ))
    return checks


def run_env_checks(target: Path) -> list[EnvCheck]:
    """Run every fast environment probe for *target*. Never raises.

    The Memory OS probes (Weaviate, Neo4j, Redis) return ``None`` when the
    project does not declare that layer, so they are filtered out here.
    """
    optional_memory = (check_weaviate(target), check_neo4j(target), check_redis(target))
    return [
        check_venv(),
        check_uv(),
        check_docker(),
        check_qdrant(target),
        *[chk for chk in optional_memory if chk is not None],
        check_ollama(target),
        check_embedding_model(target),
        *check_grimoire_boot(target, check_mcp_json(target)),
        check_mcp_processes(),
        check_mcp_skills(target),
        *check_session_weight(target),
        *check_project_sources(target),
        *check_hook_commands(target),
        *check_guard_timeout(target),
        *check_copilot_guard_timeout(target),
        *check_copilot_hooks(target),
        *check_codex_hooks(target),
        *check_hook_path(target),
        *check_acp_hosts(target),
        *check_instruction_files(target),
    ]


# ── Artifact repair (used by grimoire doctor --fix) ──────────────────────────


def repair_project_artifacts(target: Path) -> list[str]:
    """Regenerate missing VS Code agent wrappers and ``.mcp.json``.

    Reuses :class:`ProjectScaffolder` planning logic so the regenerated files
    are byte-identical to what ``grimoire init`` produces. Idempotent: existing
    wrappers and an existing ``.mcp.json`` are never overwritten.

    Returns the list of regenerated labels (relative paths).
    """
    from grimoire.core.archetype_resolver import ResolvedArchetype
    from grimoire.core.scaffold import TIER_SEED, ProjectScaffolder, ScaffoldPlan, write_text_if_changed
    from grimoire.hosts.sync import sync_host_surfaces

    target = target.resolve()
    cfg = _load_config_quiet(target)
    resolved = ResolvedArchetype(
        archetype=(cfg.agents.archetype if cfg else "") or "minimal",
        stack_agents=(),
        feature_agents=(),
        reason="doctor --fix",
        archetypes=(),
    )
    scaffolder = ProjectScaffolder(
        target,
        project_name=(cfg.project.name if cfg else "") or target.name,
        user_name=(cfg.user.name if cfg else "") or "Developer",
        language=(cfg.user.language if cfg else "") or "Français",
        skill_level=(cfg.user.skill_level if cfg else "") or "intermediate",
        scan=None,
        resolved=resolved,
        backend=(cfg.memory.backend if cfg else "") or "local",
    )

    plan = ScaffoldPlan()
    # Intentional reuse of ProjectScaffolder's planning internals so the
    # regenerated artifact stays identical to what `grimoire init` produces.
    # Per-host agent files are not planned here: they belong to the host
    # emitters, and `sync_host_surfaces` below regenerates them.
    scaffolder._plan_mcp_config(plan)

    written: list[str] = []
    for template in plan.templates:
        if template.tier == TIER_SEED and template.dst.exists():
            continue
        # Report only what actually changed, so --fix stays a no-op on a
        # healthy project even though it regenerates everything.
        if write_text_if_changed(template.dst, template.content, newline=template.newline):
            written.append(template.label or template.dst.relative_to(target).as_posix())
    # Les fichiers par hôte appartiennent aux émetteurs : ils sont régénérés
    # ici et nulle part ailleurs, pour qu'un seul écrivain possède le chemin.
    surfaces = sync_host_surfaces(target)
    written.extend(surfaces.written)
    if not surfaces.ok:
        console.print(f"[yellow]![/yellow] {surfaces.warning}")
    return written


def _load_config_quiet(target: Path) -> GrimoireConfig | None:
    """Parse project-context.yaml, returning None on any error."""
    config_path = target / "project-context.yaml"
    if not config_path.is_file():
        return None
    try:
        return GrimoireConfig.from_yaml(config_path)
    except (GrimoireConfigError, GrimoireError, OSError):
        return None


# ── grimoire up ───────────────────────────────────────────────────────────────


@dataclass
class StepResult:
    """Outcome of one ``up`` step."""

    step: str
    status: str  # une clé de grimoire.tools.upgrade_preview.STATUS_LABELS
    detail: str = ""


@dataclass
class _UpState:
    """Mutable context threaded through the up pipeline."""

    steps: list[StepResult] = field(default_factory=list)
    #: Ce qui a vraiment changé, en phrases : vide, le projet était déjà à jour.
    actions: list[str] = field(default_factory=list)
    #: Ce qui mérite un regard sans être un échec.
    to_watch: list[str] = field(default_factory=list)
    #: Ce que l'installation a compris et posé ; ``None`` sur un projet déjà installé.
    facts: InstallFacts | None = None
    #: Le niveau du contrôle des preuves, quand il est en place.
    control: str = ""
    #: Les pages de cadrage posées par ce passage, en mots.
    cadrage: str = ""
    #: Ce que ``--prove`` vient d'établir du contrôle des preuves : la suite d'une phrase.
    proved: str = ""
    #: L'équipe à installer quand ce passage en change ; ``None`` : celle qui est déjà là.
    team: ResolvedArchetype | None = None

    @property
    def failed(self) -> bool:
        return any(s.status == "failed" for s in self.steps)


def _step_init(
    ctx: typer.Context,
    state: _UpState,
    target: Path,
    *,
    name: str,
    archetypes: list[str],
    backend: str,
    interactive: bool,
    dry_run: bool,
    no_cockpit: bool = False,
    no_standard: bool = False,
) -> bool:
    """Run (or skip) express init. Returns True when a config is available after the step."""
    from grimoire.cli.cmd_init import run_init

    config_path = target / "project-context.yaml"
    if config_path.is_file():
        try:
            GrimoireConfig.from_yaml(config_path)
        except GrimoireConfigError as exc:
            line = badly_written_line(exc)
            why = f"est mal écrit à la ligne {line}" if line else f"a un réglage que Grimoire ne comprend pas ({exc.args[0]})"
            what_now = "Rien n'a été fait : corrige ce fichier, puis relance la commande"
            state.steps.append(StepResult("init", "failed", f"project-context.yaml {why}. {what_now}"))
            return False
        state.steps.append(StepResult("init", "skipped", "déjà installé"))
        _say_ignored_options(state, target, name=name, backend=backend)
        return True
    if dry_run:
        state.steps.append(StepResult("init", "planned", "Grimoire serait installé dans ce dossier"))
        return False

    ctx.obj = ctx.obj or {}
    prev_yes = ctx.obj.get("yes", False)
    prev_output = ctx.obj.get("output", "text")
    try:
        # Express by default; --interactive re-enables the init wizard (TTY only).
        ctx.obj["yes"] = prev_yes or not interactive
        # Keep stdout a single JSON document in -o json mode: init reports go
        # to stderr in text mode.
        ctx.obj["output"] = "text"
        state.facts = run_init(
            ctx, target, name=name, archetype=",".join(archetypes), backend=backend,
            force=False, dry_run=False, no_cockpit=no_cockpit, report=False,
        )
    except typer.Abort:
        state.steps.append(StepResult("init", "failed", "installation annulée"))
        return config_path.is_file()
    except typer.Exit as exc:
        code = getattr(exc, "exit_code", 1)
        if code not in (0, None):
            state.steps.append(StepResult("init", "failed", "installation arrêtée, la raison est au-dessus"))
            return config_path.is_file()
    except GrimoireError as exc:
        state.steps.append(StepResult("init", "failed", str(exc)))
        return config_path.is_file()
    finally:
        ctx.obj["yes"] = prev_yes
        ctx.obj["output"] = prev_output

    state.steps.append(StepResult("init", "done", "Grimoire installé"))
    state.actions.append("Grimoire installé")
    return True


def _say_ignored_options(state: _UpState, target: Path, *, name: str, backend: str) -> None:
    """Une option qui ne sert qu'à la première installation n'est jamais ignorée en silence."""
    cfg = _load_config_quiet(target)
    if cfg is None:
        return
    if backend not in ("auto", cfg.memory.backend):
        state.to_watch.append(
            "--backend ne sert qu'à la première installation. Pour changer de mémoire : "
            "grimoire memory up --profile <profil> --apply"
        )
    if name and name != cfg.project.name:
        state.to_watch.append(
            "--name ne sert qu'à la première installation. Pour renommer le projet : project.name, "
            "dans project-context.yaml"
        )


def _infer_resolved(target: Path, cfg: GrimoireConfig | None) -> Any:
    """Reconstruct what was installed, so a refresh regenerates the same set.

    ``installed_archetypes`` carries the declared ones; the stack and feature
    agents are recovered from the agents actually present, since the config
    does not record them. Missing that inference would quietly leave a
    project's stack agents behind at their install version — the exact freeze
    this refresh exists to end.

    Feature agents (``vectus`` for the ``vector-memory`` feature, and any
    other agent living under ``archetypes/features/<feature>/``) used to be
    hard-coded to ``()`` here despite the docstring's promise above — a
    project with a feature installed had that agent silently frozen on every
    refresh, and reported as an orphan by
    :func:`grimoire.tools.project_upgrade.find_orphans` since no fresh roster
    ever named it (issue #490 follow-up).
    """
    from grimoire.archetypes import bundled_path as archetypes_path
    from grimoire.core.archetype_resolver import ResolvedArchetype

    declared = tuple(cfg.installed_archetypes) if cfg else ()
    primary = (cfg.agents.archetype if cfg else "") or "minimal"
    installed = set(layout.layered_files(target, layout.AGENTS_SUBDIR))

    def _available(kind: str) -> tuple[str, ...]:
        d = archetypes_path() / kind / "agents"
        if not d.is_dir():
            return ()
        return tuple(sorted(md.stem for md in d.glob("*.md") if md.stem in installed))

    def _available_features() -> tuple[str, ...]:
        features_dir = archetypes_path() / "features"
        if not features_dir.is_dir():
            return ()
        found: set[str] = set()
        for feature_dir in sorted(p for p in features_dir.iterdir() if p.is_dir()):
            found.update(md.stem for md in feature_dir.glob("*.md") if md.stem in installed)
        return tuple(sorted(found))

    return ResolvedArchetype(
        archetype=primary,
        stack_agents=_available("stack"),
        feature_agents=_available_features(),
        reason="refresh",
        archetypes=declared or (primary,),
    )


def _refresh_scaffolder(target: Path, resolved: ResolvedArchetype | None = None) -> Any:
    """The :class:`~grimoire.core.scaffold.ProjectScaffolder` a kit refresh of *target* would run.

    *resolved*: the team to install instead of the one the project has.

    One construction shared by :func:`refresh_kit_tier` (executes the plan),
    :func:`fresh_kit_agent_roster` and :func:`kit_refresh_plan` (read it
    without writing) — so what the cockpit previews is, by construction, what
    ``up`` writes.
    """
    from grimoire.core.scaffold import ProjectScaffolder

    target = target.resolve()
    cfg = _load_config_quiet(target)
    # Identity comes from the same reader ``_step_identity`` uses. Reading it
    # from the parsed config instead left the two steps disagreeing about
    # `.github/copilot-instructions.md`, so every `up` rewrote it twice and
    # reported phantom work.
    config_path = target / "project-context.yaml"
    try:
        vals = cmd_setup.load_user_values(config_path)
    except OSError:
        vals = cmd_setup.UserValues()
    return ProjectScaffolder(
        target,
        project_name=vals.project_name or (cfg.project.name if cfg else "") or target.name,
        # No invented fallback for identity: a placeholder here would differ
        # from what `_step_identity` writes, and the two steps would overwrite
        # each other on every run. An empty name stays empty.
        user_name=vals.user_name or (cfg.user.name if cfg else ""),
        language=vals.communication_language or (cfg.user.language if cfg else ""),
        skill_level=vals.user_skill_level or (cfg.user.skill_level if cfg else ""),
        scan=None,
        declared=(cfg.project.type, cfg.project.stack) if cfg else ("generic", ()),
        resolved=resolved or _infer_resolved(target, cfg),
        backend=(cfg.memory.backend if cfg else "") or "local",
    )


def refresh_kit_tier(target: Path, resolved: ResolvedArchetype | None = None) -> Any:
    """Regenerate the kit tier of *target* at the installed kit version.

    Returns the :class:`~grimoire.core.scaffold.ScaffoldResult`. Shared by
    ``up`` and ``migrate`` so a migrated project lands on exactly what a normal
    update produces.
    """
    from grimoire.core.override_drift import own_copies_follow

    scaffolder = _refresh_scaffolder(target, resolved)
    plan = scaffolder.plan()
    with own_copies_follow(target):
        return scaffolder.execute(plan)


def kit_refresh_plan(target: Path, resolved: ResolvedArchetype | None = None) -> Any:
    """The :class:`~grimoire.core.scaffold.ScaffoldPlan` a refresh of *target* would execute — nothing written."""
    return _refresh_scaffolder(target, resolved).plan()


def fresh_kit_agent_roster(target: Path) -> set[str]:
    """Agent file stems the installed kit version would deliver for *target*, without writing anything.

    Read-only sibling of :func:`refresh_kit_tier` (issue #490): builds the
    same :class:`~grimoire.core.scaffold.ProjectScaffolder` plan and inspects
    it instead of executing it. The plan already answers "what does this kit
    version, at this project's declared archetype composition, deliver" —
    exactly what ``grimoire upgrade-flow orphans`` diffs against the agent
    files actually on disk to find the ones a prior kit version left behind
    (``refresh_kit_tier`` never prunes; it only writes what still applies).
    """
    plan = kit_refresh_plan(target)
    roster: set[str] = set()
    for copy in plan.copies:
        if copy.dst.suffix == ".md" and copy.dst.parent.name == "agents":
            roster.add(copy.dst.stem)
    for tpl in plan.templates:
        if tpl.dst.suffix == ".md" and tpl.dst.parent.name == "agents":
            roster.add(tpl.dst.stem)
    return roster


def _step_refresh(state: _UpState, target: Path, *, dry_run: bool, blocked: bool) -> None:
    """Regenerate the kit tier at the installed kit version.

    This is what makes ``grimoire up`` an update command rather than a
    first-run command: kit files are rewritten, project files (``seed`` tier)
    are left alone, and ``_grimoire/overrides/`` keeps winning. Writes are
    content-diffed, so a project already at the current version reports
    nothing.
    """
    if blocked:
        state.steps.append(StepResult("refresh", "skipped", NOT_INSTALLED))
        return
    try:
        if dry_run:
            from grimoire.tools.upgrade_changes import pending_count

            pending = pending_count(target, state.team)
        else:
            result = refresh_kit_tier(target, state.team)
    except (OSError, GrimoireError) as exc:
        state.steps.append(StepResult("refresh", "failed", str(exc)))
        return
    if dry_run:
        state.steps.append(
            StepResult("refresh", "planned", counted(pending, "fichier à mettre à jour", "fichiers à mettre à jour"))
            if pending else StepResult("refresh", "done", "déjà à jour")
        )
        return

    changed = len(result.copied_files) + len(result.rendered_files)
    if changed:
        updated = counted(changed, "fichier de Grimoire mis à jour", "fichiers de Grimoire mis à jour")
        kept = counted(len(result.preserved_files), "fichier à toi laissé tel quel", "fichiers à toi laissés tels quels")
        state.steps.append(StepResult("refresh", "done", f"{updated}, {kept}"))
        state.actions.append(updated)
    else:
        state.steps.append(StepResult("refresh", "done", "déjà à jour"))


def _step_override_review(state: _UpState, target: Path, *, blocked: bool) -> None:
    """List overrides to review after the kit refresh — never touch one (issue #427).

    Runs right after :func:`_step_refresh`, once the kit tier is at the
    version this run installs: comparing an override's recorded
    ``kit_source_hash`` against a kit file `up` is about to overwrite would
    compare against the *old* kit, reporting drift that this very run just
    resolved for every override this project doesn't have. Deliberately the
    same in ``--dry-run`` as for real: this step only ever reads and reports,
    the three choices the issue names (keep, convert, remove) all stay the
    operator's to make.
    """
    if blocked:
        state.steps.append(StepResult("override_review", "skipped", NOT_INSTALLED))
        return
    from grimoire.core.override_drift import project_override_drift

    drifts = project_override_drift(target)
    stale = [d.name for d in drifts if d.status == "stale"]
    if not stale:
        undated = [d.name for d in drifts if d.status == "unknown"]
        known = f"version d'origine inconnue pour {', '.join(undated)}" if undated else "aucune à revoir"
        state.steps.append(StepResult("override_review", "done", known))
        return
    names = ", ".join(stale)
    drifted = counted(len(stale), "copie d'agent à toi est en retard", "copies d'agents à toi sont en retard")
    detail = f"{drifted} sur Grimoire ({names}) : grimoire doctor dit quoi faire de chacune"
    state.steps.append(StepResult("override_review", "warning", detail))
    state.to_watch.append(detail)


def _step_structure(state: _UpState, target: Path, *, dry_run: bool) -> None:
    """Reconcile required directories (legacy ``up`` behavior, kept for compat)."""
    for rel in _RECONCILE_DIRS:
        dir_path = target / rel
        if dir_path.is_dir():
            continue
        state.actions.append(f"dossier créé : {rel}/")
        if not dry_run:
            dir_path.mkdir(parents=True, exist_ok=True)


def _step_identity(state: _UpState, target: Path, *, user: str, dry_run: bool, blocked: bool) -> None:
    """Propagate identity values from project-context.yaml (cmd_setup logic)."""
    if blocked:
        state.steps.append(StepResult("identity", "skipped", NOT_INSTALLED))
        return
    config_path = target / "project-context.yaml"
    if not config_path.is_file():
        state.steps.append(StepResult("identity", "skipped", NOT_INSTALLED))
        return

    try:
        if user and not dry_run and _set_config_user_name(config_path, user):
            state.actions.append(f"ton nom : {user}")
        vals = cmd_setup.load_user_values(config_path)
        if user:
            vals.user_name = user
        if dry_run:
            stale = cmd_setup.would_update(target, vals)
            state.steps.append(
                StepResult("identity", "planned", f"recopiés dans {', '.join(stale)}")
                if stale else StepResult("identity", "skipped", "déjà en place")
            )
            return
        result = cmd_setup.apply(target, vals)
        if result.updated_files:
            state.steps.append(StepResult("identity", "done", f"recopiés dans {', '.join(result.updated_files)}"))
            state.actions.append(f"nom et langue recopiés dans {', '.join(result.updated_files)}")
        elif result.skipped_files and not result.diffs:
            state.steps.append(StepResult("identity", "skipped", "rien à recopier (.github/copilot-instructions.md absent)"))
        else:
            state.steps.append(StepResult("identity", "skipped", "déjà en place"))
    except (OSError, GrimoireError) as exc:
        state.steps.append(StepResult("identity", "failed", str(exc)))


def _suggest_needs(state: _UpState, target: Path) -> None:
    """Les besoins qui iraient à ce projet, pour qui veut régler son contrôle des preuves ; n'empêche jamais rien."""
    from grimoire.core.agentic_standard import load_needs_catalog
    from grimoire.core.needs_suggest import suggest_needs
    from grimoire.core.scanner import StackScanner

    try:
        suggestions = suggest_needs(StackScanner(target).scan(), load_needs_catalog())
    except (OSError, ValueError, KeyError):
        return
    for suggestion in suggestions:
        state.steps.append(StepResult("needs", "skipped", f"--needs {suggestion.need_id} : {suggestion.reason}"))


#: Archetypes whose DNA cites artifacts that only a profile above `starter`
#: writes (issue #295): `agentic-standard`'s hard acceptance criteria for
#: `llm-provider-registry.yaml` and `compliance-declaration.md` need at least
#: the `controlled` tier. Defaulting a project that already declares this
#: archetype to the `provider-neutral` need (-> `controlled`) instead of the
#: bare `starter` fallback closes that gap without imposing the much larger
#: `orchestrated` tier (task board, memory policy, decision graph…) that only
#: `knowledge-source-registry.yaml` would otherwise require.
_ARCHETYPE_DEFAULT_NEEDS: dict[str, tuple[str, ...]] = {
    "agentic-standard": ("provider-neutral",),
}


def _default_needs_for_archetypes(declared_archetypes: tuple[str, ...]) -> list[str]:
    """Needs implied by already-declared archetypes, when none were chosen yet."""
    defaults: list[str] = []
    for archetype_id in declared_archetypes:
        for need_id in _ARCHETYPE_DEFAULT_NEEDS.get(archetype_id, ()):
            if need_id not in defaults:
                defaults.append(need_id)
    return defaults


def _step_standard(
    state: _UpState,
    target: Path,
    *,
    no_standard: bool,
    needs: list[str],
    project_name: str,
    dry_run: bool,
    blocked: bool,
    suggest: bool = False,
    declared_archetypes: tuple[str, ...] = (),
) -> None:
    """Initialise the governed agentic standard (cmd_standard logic, defaults)."""
    if no_standard:
        state.steps.append(StepResult("standard", "skipped", "non voulu (--no-standard)"))
        return
    if blocked and not dry_run:
        state.steps.append(StepResult("standard", "skipped", NOT_INSTALLED))
        return
    already_initialized = (target / _STANDARD_PROFILE_MARKER).is_file()
    manifest_path = target / "_grimoire" / "standard" / "install-manifest.yaml"
    explicit_needs = bool(needs)
    if dry_run and not already_initialized:
        label = f"besoins : {', '.join(needs)}" if needs else "niveau starter"
        state.steps.append(StepResult("standard", "planned", f"une tâche ne se fermerait qu'avec une preuve ({label})"))
        return

    try:
        from grimoire.core.agentic_standard import (
            profile_rank,
            resolve_install_plan,
            setup_standard_profile,
        )
        from grimoire.core.standard_profile_manifest import (
            read_install_manifest_needs,
            read_profile,
        )

        effective_needs = list(needs)
        if not effective_needs:
            # #344 — `up` without `--needs` used to hardcode `starter`, which
            # silently dropped every policy a prior `--needs` install had
            # earned. `install-manifest.yaml` already records that selection
            # (written below, once, on first install); read it back instead
            # of forgetting it on every subsequent `up`.
            effective_needs = list(read_install_manifest_needs(manifest_path))
        if not effective_needs and not explicit_needs:
            # #295 — an archetype already declared in `project-context.yaml`
            # (e.g. `agentic-standard`) can cite artifacts the bare `starter`
            # profile never writes. Resolve the needs it implies instead of
            # leaving `doctor` in a permanent FAIL nothing in `up`'s own
            # output explains how to clear.
            effective_needs = _default_needs_for_archetypes(declared_archetypes)

        plan = None
        if effective_needs:
            plan = resolve_install_plan(needs=effective_needs)
            profile_id = plan.profile
            extra_artifacts = list(plan.extra_artifacts)
        else:
            profile_id = "starter"
            extra_artifacts = []
            if suggest and not dry_run:
                _suggest_needs(state, target)

        existing_profile = read_profile(target / _STANDARD_PROFILE_MARKER) if already_initialized else None
        downgrade = (
            existing_profile is not None
            and profile_rank(existing_profile) > profile_rank(profile_id)
        )
        if downgrade and not explicit_needs:
            # Last-resort guard: whatever resolved the target profile (no
            # `--needs` this run, and none — or a smaller one — persisted)
            # covers less than what is already installed. Preserve it rather
            # than silently regress; an explicit `--needs` overrides this.
            state.control = str(existing_profile)
            state.steps.append(StepResult(
                "standard", "skipped", f"niveau {existing_profile} gardé (--needs pour en changer)",
            ))
            return

        result = setup_standard_profile(
            target,
            profile_id=profile_id,
            task_id="bootstrap",
            project_name=project_name,
            extra_artifacts=extra_artifacts,
            force=False,
            # On an initialized project this is an update pass: artifacts the
            # kit generated and nobody edited get the current version;
            # anything the project wrote (waivers, scores, task board) is left
            # untouched.
            refresh=already_initialized,
            dry_run=dry_run,
        )
        if dry_run:
            state.steps.append(_standard_preview(target, result.profile, len(result.written)))
            return
        if plan is not None:
            from grimoire.cli.cmd_standard import _install_manifest_text

            if not manifest_path.exists():
                manifest_path.parent.mkdir(parents=True, exist_ok=True)
                manifest_path.write_text(
                    _install_manifest_text(plan, project_name, "bootstrap"), encoding="utf-8",
                )

        activation_note = ""
        from grimoire.core.claude_activation import ACTIVATION_CONTEXT_RELPATH

        if (target / ACTIVATION_CONTEXT_RELPATH).is_file():
            # Only refresh a project that already opted into the Claude Code
            # hook (`grimoire standard init` writes this file) — `up` never
            # enrolls a project into it on its own. Same refresh contract as
            # the artifacts above: untouched (current or stale-but-known) gets
            # the current wording, a real edit is left and flagged (issue
            # #582, lot G4 — no existing project ever got a corrected
            # directive from `up`/`host sync` before this).
            from grimoire.core.claude_activation import install_claude_activation

            activation = install_claude_activation(target, task_id="bootstrap", refresh=already_initialized)
            if ACTIVATION_CONTEXT_RELPATH in activation.written:
                activation_note = " ; .claude/activation-context.md remis à jour"
            elif activation.context_needs_review:
                activation_note = (
                    " ; .claude/activation-context.md modifié à la main, à revoir "
                    "(grimoire standard init --force le remplace)"
                )

        if result.notices:
            activation_note += " ; " + " ; ".join(result.notices)

        state.control = result.profile
        level = f"niveau {existing_profile} → {result.profile}" if downgrade else f"niveau {result.profile}"
        files = counted(len(result.written), "fichier écrit", "fichiers écrits")
        if result.conflicts:
            # Conflit de sûreté : jamais noyé dans « done » ; la valeur du projet
            # reste, la baisse de profil éventuelle reste dite aussi.
            conflict = (
                f"conflit de sûreté dans tool-registry.yaml, valeur du projet conservée : {' ; '.join(result.conflicts)}. "
                "Pour s'aligner sur le kit : grimoire standard init --force (sauvegarde le registre)"
            )
            state.steps.append(StepResult("standard", "warning", f"{level}, {files}{activation_note} ; {conflict}"))
            state.to_watch.append(conflict)
        elif downgrade:
            # Explicit `--needs` may legitimately shrink the profile — honor
            # it, but never call a scope reduction "done": that word is what
            # let #344 go unnoticed for a whole update cycle.
            state.steps.append(StepResult("standard", "changed", f"{level}, {files}{activation_note}"))
        else:
            state.steps.append(StepResult("standard", "done", f"{level}, {files}{activation_note}"))
        if result.written or downgrade:
            state.actions.append(f"contrôle des preuves : {level}, {files}")
        if activation_note:
            state.actions.append(activation_note.removeprefix(" ; "))
    except (GrimoireError, ValueError, KeyError, OSError) as exc:
        state.steps.append(StepResult("standard", "failed", str(exc)))


def _standard_preview(target: Path, profile: str, pending: int) -> StepResult:
    """Ce que ``up`` remettrait à jour dans le contrôle des preuves, sans rien écrire."""
    from grimoire.core.claude_activation import ACTIVATION_CONTEXT_RELPATH, activation_context_needs_refresh

    todo = [counted(pending, "fichier à mettre à jour", "fichiers à mettre à jour")] if pending else []
    if activation_context_needs_refresh(target):
        todo.append(f"{ACTIVATION_CONTEXT_RELPATH.as_posix()} à remettre à jour")
    if todo:
        return StepResult("standard", "planned", " ; ".join(todo))
    return StepResult("standard", "done", f"déjà à jour (niveau {profile})")


def _step_cadrage(state: _UpState, target: Path, *, needs: list[str], dry_run: bool, blocked: bool) -> None:
    """Scaffold ``_grimoire/cadrage/`` when the ``project-discovery`` need was
    chosen (issue #173).

    The need and the command now talk through code — a direct call to
    :func:`grimoire.core.cadrage.scaffold` — not through the sentence
    ``needs_suggest.py`` used to print as its only link to the CLI.
    Idempotent: ``scaffold()`` never rewrites a phase file that already
    exists, so a later ``up`` with the same need re-selected (or read back
    from ``install-manifest.yaml``) changes nothing here.
    """
    if blocked or "project-discovery" not in needs:
        state.steps.append(StepResult("cadrage", "skipped", "non demandé (--needs project-discovery)"))
        return
    if dry_run:
        state.steps.append(StepResult("cadrage", "planned", "cinq pages à remplir dans _grimoire/cadrage/"))
        return
    from grimoire.core.cadrage import scaffold as cadrage_scaffold

    written = cadrage_scaffold(target, project_name=target.name)
    if written:
        pages = counted(len(written), "page à remplir", "pages à remplir") + " dans _grimoire/cadrage/"
        state.cadrage = pages
        state.steps.append(StepResult("cadrage", "done", pages))
        state.actions.append(f"cadrage du projet : {pages}")
    else:
        state.steps.append(StepResult("cadrage", "skipped", "déjà en place"))


def _step_doctor_summary(state: _UpState, target: Path, *, dry_run: bool, blocked: bool) -> list[EnvCheck]:
    """Short doctor summary reusing the shared environment checks."""
    if dry_run or blocked:
        state.steps.append(StepResult("doctor", "skipped", "grimoire doctor donne le diagnostic complet"))
        return []
    try:
        checks = run_env_checks(target)
    except Exception as exc:  # defensive: env probes must never break `up`
        state.steps.append(StepResult("doctor", "failed", f"vérifications interrompues : {exc}"))
        return []
    failures = [c for c in checks if not c.passed]
    warnings = [c for c in checks if c.passed and c.level == "warn"]
    if failures:
        state.steps.append(StepResult("doctor", "failed", " ; ".join(c.detail for c in failures)))
    else:
        state.steps.append(StepResult(
            "doctor", "done", f"{len(checks) - len(warnings)} sur {len(checks)} passées, {len(warnings)} à surveiller",
        ))
    return checks


_up_path_arg = typer.Argument(Path(), help="Dossier du projet.")
_up_interactive_opt = typer.Option(False, "--interactive", "-i", help="Répondre à des questions plutôt que laisser Grimoire choisir.")
_up_name_opt = typer.Option("", "--name", help="Nom du projet (par défaut, celui du dossier).")
_up_user_opt = typer.Option("", "--user", help="Ton nom, écrit dans project-context.yaml.")
_up_archetype_opt = typer.Option(None, "--archetype", "-a", help="Équipe d'agents. Sur un projet déjà installé, elle remplace la sienne. La liste : grimoire registry list.")
_up_backend_opt = typer.Option("auto", "--backend", "-b", help=f"Où va la mémoire, à la première installation ({', '.join(sorted(KNOWN_BACKENDS))}).")
_up_no_standard_opt = typer.Option(False, "--no-standard", help="Ne pas demander de preuve avant de fermer une tâche.")
_up_needs_opt = typer.Option(None, "--needs", help="Régler le contrôle des preuves d'après un besoin (répétable, ou séparé par des virgules).")
_up_dry_run_opt = typer.Option(False, "--dry-run", help="Dire ce qui changerait, sans rien écrire.")
_up_details_opt = typer.Option(False, "--details", help="Montrer aussi chaque étape.")
_up_prove_opt = typer.Option(False, "--prove", help="Vérifier pour de vrai, sur une tâche jetable, que le contrôle des preuves fonctionne ; code 1 sinon.")
_up_no_cockpit_opt = typer.Option(False, "--no-cockpit", help="Ne pas ajouter ce projet au tableau de bord (comme la variable GRIMOIRE_NO_COCKPIT).")


def validate_up_inputs(archetypes: list[str], backend: str) -> None:
    """Fail-closed guard shared by the CLI and the web wizard (issue #171).

    Raises ``ValueError`` naming the exact cause before anything is written —
    the wizard's ``POST /api/setup`` runs this same check before it calls
    :func:`run_up_pipeline`.
    """
    check_choices(archetypes, backend)


def run_up_pipeline(
    ctx: typer.Context,
    target: Path,
    *,
    name: str = "",
    user: str = "",
    archetypes: list[str] | None = None,
    backend: str = "auto",
    interactive: bool = False,
    no_standard: bool = False,
    needs: list[str] | None = None,
    dry_run: bool = False,
    no_cockpit: bool = False,
    suggest: bool = False,
    change_team: bool = False,
) -> tuple[_UpState, list[EnvCheck], str]:
    """Steps 1-5 of ``grimoire up`` — init, structure, refresh, identity,
    standard, host sync, doctor — with no CLI rendering.

    Extracted from :func:`up` for issue #171: the web wizard's
    ``POST /api/setup`` calls this function directly (same functions, same
    idempotency, same host sync) — never a subprocess wrapping ``grimoire
    up``. ``ctx`` only needs a ``.obj`` mapping (``_step_init``/``run_init``
    read nothing else from it), so a ``types.SimpleNamespace(obj={...})``
    works as well as a real ``typer.Context``.

    Assumes ``archetypes``/``backend`` were already validated with
    :func:`validate_up_inputs` — this function starts writing on step 1, it
    does not refuse anything itself.

    ``change_team``: on an already installed project, *archetypes* replaces the
    team it declares. Only the command asks for it: the web wizard always sends
    a team, chosen or not, and must never swap the one a project already has.
    """
    archetypes = archetypes or []
    needs = needs or []
    state = _UpState()
    target.mkdir(parents=True, exist_ok=True)

    # 1. Init (express unless --interactive) — skipped when already initialized.
    has_config = _step_init(
        ctx, state, target,
        name=name, archetypes=archetypes, backend=backend,
        interactive=interactive, dry_run=dry_run,
        no_cockpit=no_cockpit, no_standard=no_standard,
    )
    blocked = not has_config
    # #888 — the interactive wizard deduced the standard needs from « who works on this
    # project » and announced the profile; an explicit `--needs` still wins.
    needs = needs or [str(n) for n in ((ctx.obj or {}).pop("init_deduced_needs", None) or [])]

    # 2. Structure reconciliation (idempotent).
    if not blocked:
        _step_structure(state, target, dry_run=dry_run)

    # 1bis. Another team for a project that already has one.
    if change_team and state.facts is None:
        _step_team(state, target, archetypes, dry_run=dry_run, blocked=blocked)

    # 2gitignore. Kit lines in the project's `.gitignore` (locks…), before the refresh so the
    # scaffold finds the marker and leaves the file to the shared, byte-safe writer.
    from grimoire.cli.cmd_up_gitignore import step_gitignore

    step_gitignore(state, target, dry_run=dry_run, blocked=blocked)

    # 2bis. Refresh the kit tier — this is how an existing project receives a
    # newer kit. Runs after init so a fresh project simply finds nothing to do.
    _step_refresh(state, target, dry_run=dry_run, blocked=blocked)

    # 2ter. List agent overrides worth a look now that the kit tier is
    # current — never applies anything (issue #427).
    _step_override_review(state, target, blocked=blocked)

    # 3. Identity propagation (cmd_setup logic, non-interactive).
    _step_identity(state, target, user=user, dry_run=dry_run, blocked=blocked)

    # 4. Agentic standard bootstrap.
    cfg = _load_config_quiet(target)
    project_name = (cfg.project.name if cfg else "") or name or target.name
    declared_archetypes = tuple(cfg.installed_archetypes) if cfg and cfg.installed_archetypes else (
        (cfg.agents.archetype,) if cfg and cfg.agents.archetype else ()
    )
    _step_standard(
        state, target,
        no_standard=no_standard, needs=needs,
        project_name=project_name, dry_run=dry_run, blocked=blocked,
        suggest=suggest,
        declared_archetypes=declared_archetypes,
    )

    # 4quater. Task unification (ADR-007, issue #559, cmd_up_task_unification.py —
    # ratchet de taille) — migrate a board scaffolded without a Mission Ledger,
    # independently of `--no-standard`: the project may already be enrolled from
    # an earlier `standard init` this run does not repeat.
    from grimoire.cli.cmd_up_task_unification import step_task_unification

    step_task_unification(state, target, dry_run=dry_run, blocked=blocked)

    # 4ter. Cadrage — scaffold when `project-discovery` was chosen (#173).
    _step_cadrage(state, target, needs=needs, dry_run=dry_run, blocked=blocked)

    # 4bis. Host surface sync — downstream of both the kit refresh and the
    # standard step, so `.claude/`, `.cursor/`, `.codex/` and `.gemini/`
    # reflect what this run just wrote (agents, skills, hooks) rather than
    # what the previous kit version produced (issue #296).
    _step_host_sync(state, target, dry_run=dry_run, blocked=blocked)

    # 5. Short doctor summary.
    checks = _step_doctor_summary(state, target, dry_run=dry_run, blocked=blocked)
    if not (dry_run or state.failed):
        (target / layout.INSTALLING).unlink(missing_ok=True)  # complète, si elle s'était arrêtée en route
    return state, checks, project_name


def up(
    ctx: typer.Context,
    path: Path = _up_path_arg,
    interactive: bool = _up_interactive_opt,
    name: str = _up_name_opt,
    user: str = _up_user_opt,
    archetype: list[str] | None = _up_archetype_opt,
    backend: str = _up_backend_opt,
    no_standard: bool = _up_no_standard_opt,
    needs: list[str] | None = _up_needs_opt,
    dry_run: bool = _up_dry_run_opt,
    no_cockpit: bool = _up_no_cockpit_opt,
    prove: bool = _up_prove_opt,
    details: bool = _up_details_opt,
) -> None:
    """Installer Grimoire dans un projet, ou le remettre à jour. On peut relancer la commande sans risque.

    Tes fichiers ne sont pas touchés : seuls ceux que Grimoire a écrits sont remis à jour.

    [cyan]grimoire up[/cyan]                         Dans le dossier de ton projet
    [cyan]grimoire up . --dry-run[/cyan]             Voir ce qui changerait
    [cyan]grimoire up . --interactive[/cyan]         Choisir en répondant à des questions
    [cyan]grimoire up . -a web-app[/cyan]            Choisir l'équipe d'agents, ou en changer
    [cyan]grimoire up . --needs collab-review[/cyan] Régler le contrôle des preuves
    [cyan]grimoire up . --prove[/cyan]               Vérifier pour de vrai que le contrôle fonctionne
    """
    started = time.monotonic()
    target = path.resolve()
    fmt = (ctx.obj or {}).get("output", "text")

    archetypes = split_names(archetype or [])
    try:
        if layout.holds_every_project(target) and not (target / "project-context.yaml").is_file():
            raise ValueError(layout.NOT_A_PROJECT)
        validate_up_inputs(archetypes, backend)
    except ValueError as exc:
        say(console, f"[red]{escape(str(exc))}[/red]")
        raise typer.Exit(1) from exc

    state, checks, project_name = run_up_pipeline(
        ctx, target,
        name=name, user=user, archetypes=archetypes, backend=backend,
        interactive=interactive, no_standard=no_standard, needs=split_names(needs or []),
        dry_run=dry_run, no_cockpit=no_cockpit, suggest=details, change_team=True,
    )

    proof = None
    if prove:
        from grimoire.cli.cmd_up_prove import run_prove_step

        proof = run_prove_step(state, target, started=started, dry_run=dry_run, no_standard=no_standard)

    from grimoire.hosts.parity import detected_host_parity

    host_parity = detected_host_parity(target)

    # Legacy status info (kept for JSON consumers of the previous `up`).
    agents_count = 0
    directories_missing: list[str] = []
    try:
        from grimoire.core.project import GrimoireProject

        project_status = GrimoireProject(target).status()
        agents_count = project_status.agents_count
        directories_missing = list(project_status.directories_missing)
    except GrimoireError:
        pass

    if fmt == "json":
        from grimoire.core.project_kind import detect_project_kind

        payload: dict[str, Any] = {
            "ok": not state.failed,
            "project": project_name,
            "dry_run": dry_run,
            "actions": state.actions,
            "notes": state.to_watch,
            "steps": [{"step": s.step, "status": s.status, "detail": s.detail} for s in state.steps],
            "agents_count": agents_count,
            "directories_missing": directories_missing,
            "host_parity": host_parity,
            "project_kind": detect_project_kind(target).to_dict(),
            "env": [
                {"name": c.name, "passed": c.passed, "level": c.level, "detail": c.detail, "remedy": c.remedy}
                for c in checks
            ],
            **(proof.to_payload() if proof is not None else {}),
        }
        typer.echo(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        render_report(
            state,
            checks,
            project_name=project_name,
            dry_run=dry_run,
            console=console,
            host_parity=host_parity,
            details=details,
        )

    if state.failed:
        raise typer.Exit(1)


