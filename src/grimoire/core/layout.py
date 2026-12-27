"""The boundary between what the kit generates and what the project owns.

Every file in a Grimoire project belongs to exactly one of three tiers, and the
tier decides who may write it:

``kit``
    Lives under ``_grimoire/kit/``. Regenerated in full on every ``grimoire
    up``, overwritten without ceremony. Never edit it — edits are lost on the
    next update, which is the point: this is how a project keeps receiving kit
    improvements instead of freezing at its install version.

``overrides``
    Lives under ``_grimoire/overrides/``, mirroring the kit tree. The only
    editable layer that shadows kit files. An override wins over its kit
    counterpart at resolution time and survives every update by construction.

``seed`` / data
    Everything else — ``project-context.yaml``, the memory store, run outputs.
    Written once when missing, never rewritten.

Reading a kit-provided artifact therefore means asking *this* module, not
hardcoding a path: ``resolve()`` walks overrides → kit → legacy locations, so a
project migrated from the pre-boundary layout keeps working until ``grimoire
migrate`` moves its files.
"""

from __future__ import annotations

import re
from pathlib import Path

# ── Tier roots (relative to the project root) ────────────────────────────────

GRIMOIRE_DIR = "_grimoire"
KIT_DIR = f"{GRIMOIRE_DIR}/kit"
OVERRIDES_DIR = f"{GRIMOIRE_DIR}/overrides"

#: Présent le temps d'une installation : s'il reste, elle s'est arrêtée en route et se reprend sans ``--force``.
INSTALLING = f"{GRIMOIRE_DIR}/.installation.lock"

#: Kit sub-trees, named once so scaffolder and readers cannot drift apart.
AGENTS_SUBDIR = "agents"
SKILLS_SUBDIR = "skills"
WORKFLOWS_SUBDIR = "workflows"
PROMPT_TEMPLATES_SUBDIR = "prompt-templates"
FRAMEWORK_SUBDIR = "framework"
MEMORY_CODE_SUBDIR = "memory"
TOOLS_SUBDIR = "tools"
#: Scripts posés par ``grimoire hooks install`` ; ``up`` rafraîchit ceux qui y sont et n'en ajoute aucun.
HOOKS_SUBDIR = "hooks"

#: Sous-dossiers du tier kit que le kit ne livre plus. ``grimoire up`` n'élague pas le
#: tier kit : ce que les versions précédentes y ont copié y reste. ``find_orphans`` les
#: signale pour que l'archivage les retire (jamais une suppression silencieuse).
#: ``teams`` : les manifestes d'équipe n'avaient aucun producteur dans le kit (R12).
RETIRED_KIT_SUBDIRS: tuple[str, ...] = ("teams",)

#: Fichiers du tier kit que le kit ne livre plus et qui ne sont pas des agents : ``find_orphans`` les signale aussi, tant
#: qu'ils sont tels que livrés. ``custom-agent.md`` était une fiche vierge à remplir ; remplie, elle est à la personne.
RETIRED_KIT_FILES: tuple[str, ...] = (f"{AGENTS_SUBDIR}/custom-agent.md",)

#: Sous-dossiers du tier kit où seul ``up`` écrit : ce qu'il n'y remettrait plus vient d'une ancienne version.
REFRESHED_KIT_SUBDIRS: tuple[str, ...] = (FRAMEWORK_SUBDIR, MEMORY_CODE_SUBDIR)

#: Pre-boundary locations, still read so an unmigrated project keeps working.
#: Order matters: most recent layout first. Kept until ``grimoire migrate`` has
#: had a full release cycle to move projects over.
LEGACY_KIT_ROOTS: tuple[str, ...] = (
    f"{GRIMOIRE_DIR}/_config/custom",
    f"{GRIMOIRE_DIR}/_config",
)

#: Legacy agent directories, in resolution order (see :func:`agent_dirs`).
LEGACY_AGENT_DIRS: tuple[str, ...] = (
    f"{GRIMOIRE_DIR}/_config/custom/agents",
    f"{GRIMOIRE_DIR}/_config/agents",
    f"{GRIMOIRE_DIR}/agents",
)


#: Marker written by every ``grimoire init``/``up`` (the kit tier is
#: "regenerated in full on every update", see the module docstring above) —
#: the version of the *tool* that last ran the scaffolder, not a content
#: revision. Distinct from the catalog-derived value that
#: ``project_health.kit_alignment()`` used to call ``aligned``: that one
#: names the version a still-unchanged file was first *introduced* under,
#: which reads as "in date since" rather than "current" (issue #519 — a
#: project current in 3.51.1 displayed "aligné sur 3.46.0" because most of
#: its files hadn't changed since that release).
KIT_UP_VERSION_MARKER = f"{KIT_DIR}/.up-version"


#: La réponse à qui installe Grimoire là où sont rangés ses projets.
NOT_A_PROJECT = (
    "Ce dossier contient tous tes projets : Grimoire y changerait ce que fait ton assistant partout. "
    "Place-toi dans le dossier de ton projet, puis relance. Pour en créer un : mkdir mon-projet, puis cd mon-projet."
)


def holds_every_project(folder: Path) -> bool:
    """Le dossier personnel, un de ses parents ou la racine du disque : jamais un projet.

    Un assistant y lit ses réglages et ses consignes pour tous les projets de la personne.
    """
    home = Path.home().resolve()
    return folder == home or folder in home.parents or folder.parent == folder


def kit_up_version_marker(project_root: Path) -> Path:
    """Absolute path of the last-``up`` tool version marker for *project_root*."""
    return project_root / KIT_UP_VERSION_MARKER


def kit_dir(project_root: Path) -> Path:
    """Absolute path of the kit tier for *project_root*."""
    return project_root / KIT_DIR


def overrides_dir(project_root: Path) -> Path:
    """Absolute path of the overrides tier for *project_root*."""
    return project_root / OVERRIDES_DIR


def search_roots(project_root: Path, *, include_legacy: bool = True) -> tuple[Path, ...]:
    """Roots to search for a kit-provided artifact, highest priority first."""
    roots = [overrides_dir(project_root), kit_dir(project_root)]
    if include_legacy:
        roots.extend(project_root / legacy for legacy in LEGACY_KIT_ROOTS)
    return tuple(roots)


def resolve(project_root: Path, relative: str | Path, *, include_legacy: bool = True) -> Path | None:
    """First existing path for *relative* across the tiers, or ``None``.

    *relative* is expressed against a tier root — ``"agents/dev.md"``, not
    ``"_grimoire/kit/agents/dev.md"`` — so the caller never encodes which tier
    a file happens to live in today.
    """
    for root in search_roots(project_root, include_legacy=include_legacy):
        candidate = root / relative
        if candidate.exists():
            return candidate
    return None


def agent_dirs(project_root: Path, *, include_legacy: bool = True) -> tuple[Path, ...]:
    """Directories holding agent definitions, highest priority first.

    Legacy directories come last and are deduplicated against the tier roots,
    so a project mid-migration never reports the same agent twice.
    """
    dirs = [
        overrides_dir(project_root) / AGENTS_SUBDIR,
        kit_dir(project_root) / AGENTS_SUBDIR,
    ]
    if include_legacy:
        dirs.extend(project_root / legacy for legacy in LEGACY_AGENT_DIRS)
    seen: set[Path] = set()
    ordered: list[Path] = []
    for d in dirs:
        if d not in seen:
            seen.add(d)
            ordered.append(d)
    return tuple(ordered)


def skill_dirs(project_root: Path) -> tuple[Path, Path]:
    """Directories holding archetype-shipped skill definitions.

    Mirrors :func:`agent_dirs` for a single tier pair — overrides then kit —
    without the legacy locations skills never had. A skill an archetype
    attaches to one of its agents (issue #375) ships as a file here, copied
    by the scaffolder alongside that archetype's agents; :func:`collect.
    collect_skills` reads it next to the kit's bundled, host-wide skills.
    """
    return (overrides_dir(project_root) / SKILLS_SUBDIR, kit_dir(project_root) / SKILLS_SUBDIR)


def layered_files(
    project_root: Path,
    subdir: str,
    *,
    suffix: str = ".md",
    include_legacy: bool = True,
) -> dict[str, Path]:
    """Map ``stem -> path`` for *subdir* across the tiers, overrides winning.

    A file present in both tiers appears once, resolved to the override. This
    is what makes "customise one agent" possible without forking the other
    thirty.
    """
    found: dict[str, Path] = {}
    for root in search_roots(project_root, include_legacy=include_legacy):
        directory = root / subdir
        if not directory.is_dir():
            continue
        for path in sorted(directory.iterdir()):
            if path.is_file() and path.suffix == suffix:
                found.setdefault(path.stem, path)
    return found


_AGENT_TAG_RE = re.compile(r"^name:\s*\"?([\w-]+)\"?", re.MULTILINE)
#: A ``name:`` field is present with *some* value, valid identifier or not —
#: distinguishes "no name declared, the file stem is the identity" from "a
#: name is declared but unusable", which must not be treated the same way.
_AGENT_NAME_KEY_RE = re.compile(r"^name:\s*\S", re.MULTILINE)
_AGENT_PERSONA_RE = re.compile(r'<agent[^>]*\bname="([^"]+)"')


def agent_identity(path: Path) -> tuple[str, str] | None:
    """Return ``(tag, persona name)`` read from an agent file, or ``None``.

    The one parse both readers of "who is this agent" must share: the doctor
    deciding whether an installed agent exists, the routing map deciding
    whether the entry-point persona can reach it, and — since issue #381 —
    the host surface builder deciding whether to project a persona at all.
    Reading either from a different source than the other is how an override
    agent went invisible to one while being routable by the other
    (issue #345), or how the same unrendered agent template got named
    differently by two callers (issue #381).

    Two cases both look like "no usable ``name:``" but are not the same
    fact about the file:

    - no ``name:`` field at all — a minimal, hand-written agent stub. Its
      file stem *is* its identity; every caller of this function already
      falls back to it, so the fallback belongs here, once.
    - a ``name:`` field present but unusable — chiefly the blank agent
      template's ``name: "{{agent_tag}}"``, left unrendered on purpose until
      a user fills it in. This is not yet an agent, and no reader should
      invent one for it by falling back to the file name.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):  # ValueError : un fichier qui n'est pas de l'UTF-8 n'est pas un agent
        return None
    return agent_identity_of_text(text, path.stem)


def agent_identity_of_text(text: str, stem: str) -> tuple[str, str] | None:
    """:func:`agent_identity` sur un texte déjà lu (*stem* : le nom du fichier sans suffixe).

    Permet à un collecteur qui a lu le fichier par la lecture sûre
    (:mod:`grimoire.core.safe_sources`) de ne pas le relire par un chemin qui suit les liens.
    """
    tag_match = _AGENT_TAG_RE.search(text)
    if tag_match:
        tag = tag_match.group(1)
    elif _AGENT_NAME_KEY_RE.search(text):
        return None
    else:
        tag = stem
    persona = _AGENT_PERSONA_RE.search(text)
    return tag, (persona.group(1) if persona else tag)


def installed_agents(project_root: Path, *, include_legacy: bool = True) -> dict[str, tuple[str, Path]]:
    """Map ``tag -> (persona name, path)`` for every agent actually on disk.

    Reads :func:`agent_dirs`, the same tier order the rest of the kit resolves
    against — overrides shadow the kit tier, never the other way round, and an
    agent present in both counts once. Neither a manifest nor a scaffolder's
    in-flight copy plan is a *fact about this install*; the files on disk are.
    """
    from grimoire.core.safe_sources import Refused, SourceBudget, list_sources, read_source_text, source_dir_issue

    found: dict[str, tuple[str, Path]] = {}
    budget = SourceBudget()
    for directory in agent_dirs(project_root, include_legacy=include_legacy):
        # Même énumération bornée et même lecture sûre que les collecteurs de ``hosts.collect`` : aucun lien
        # suivi, rien hors du projet, taille et nombre bornés ; un fichier refusé n'est pas un agent installé.
        if source_dir_issue(directory, project_root) is not None:
            continue
        names, _issues = list_sources(directory, directory.name)
        for stem, path in names.items():
            try:
                text = read_source_text(path, root=project_root, budget=budget, frontmatter=False)
            except Refused:
                continue
            identity = agent_identity_of_text(text, stem)
            if identity is None:
                continue
            tag, persona = identity
            found.setdefault(tag, (persona, path))
    return found


def is_kit_owned(project_root: Path, path: Path) -> bool:
    """True when *path* sits in the kit tier and will be overwritten on update."""
    try:
        path.resolve().relative_to(kit_dir(project_root).resolve())
    except ValueError:
        return False
    return True
