"""Does the kit's own output hold together, once it is on disk?

``grimoire doctor`` checked that its directories existed. It never checked that
the paths written *inside* the files it had just installed led anywhere, nor
that the agents those files routed to were installed. A project could therefore
pass 20/20 while carrying ninety-nine dead path references and a routing map
whose agents did not exist.

Two checks close that gap, and both read only what is on disk:

``dead_path_references``
    Every ``_grimoire/…`` input path a delivered file names must resolve.

``roster_incoherences``
    Every agent a delivered file routes to must be in the manifest, and every
    agent in the manifest should be reachable from a routing map.

Both are deliberately narrow. They answer "is what we shipped self-consistent",
not "is this project healthy" — a check that flags normal usage gets ignored,
and an ignored check is worse than no check.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from grimoire.core import layout

#: Only kit-provided *inputs* are in scope. ``_grimoire-output/`` holds what a
#: run is supposed to produce; naming a file before it exists is the point.
INPUT_PREFIX = "_grimoire/"

#: Written by an agent on first use rather than read at activation. Naming one
#: is a promise to create it, not a claim that it is already there.
WRITTEN_ON_FIRST_USE = frozenset({
    "_grimoire/_memory/agent-changelog.md",
    "_grimoire/_memory/knowledge-digest.md",
    "_grimoire/_memory/mcp-audit.jsonl",
    "_grimoire/_memory/agent-learnings/fix-loop-patterns.md",
    "_grimoire/_memory/agent-learnings/meta-review",
    "_grimoire/overrides/documentation-standards.md",
    # A destination the migration creates when it runs, not an input to read.
    "_grimoire/_memory/migration/weaviate-neo4j",
    # The `agentic-standard` archetype's own trait says it plainly: an
    # external source is declared here "avant usage récurrent" (before
    # *recurring* use) — a project that has not indexed anything yet has
    # nothing to declare. Every reader tolerates its absence already
    # (`_read_yaml_mapping` returns `{}`), and it is only ever written by a
    # standard tier at or above `orchestrated` (issue #295) — never a promise
    # `starter`/`controlled` projects with the archetype declared can honor.
    "_grimoire/standard/knowledge-source-registry.yaml",
})

#: Anchored on the left: ``grimoire-kit/_grimoire/kit/x`` names a path inside
#: another tree, and matching its tail reported it as missing from this one.
#: The slash of ``{project-root}/_grimoire/...`` must still pass — it is the
#: form nearly every persona uses — so only a real directory segment before the
#: slash disqualifies the match.
PATH_RE = re.compile(r"(?<![A-Za-z0-9_.-]/)(?<![A-Za-z0-9_.-])_grimoire/[A-Za-z0-9_./-]+")
AGENT_TAG_RE = re.compile(r'<agent\s+tag="([\w-]+)"')
_READABLE_SUFFIXES = frozenset({".md", ".yaml", ".yml", ".csv", ".json", ".sh", ".py", ".toml"})

#: Directories whose contents are the project's, not the kit's.
#:
#: ``_archived`` is a convention the kit's own migration already honours — see
#: ``_kit_destinations`` in ``cli/cmd_migrate.py``: a file parked there is one
#: the project retired, not one the kit shipped. Its routing map is a record of
#: what used to be true, and reading it as a live one resurrects agents the
#: project deliberately removed.
_SKIPPED_DIRS = frozenset({
    ".git", ".venv", "node_modules", "__pycache__", "_grimoire-output", "_archived",
})

#: Trees the kit writes wholesale. Everything under them is its delivery.
#:
#: The host trees are deliberately almost absent here: their files carry the
#: emitters' marker, which is a better answer than a list — it says who wrote
#: *this* file, not who tends to write in *this* directory. Only the two
#: subtrees the scaffolder fills without marking need naming.
_DELIVERED_TREES = (
    "_grimoire/kit",
    "_grimoire/overrides",
    "_grimoire/_memory",
    # Les seuls que le scaffolder écrit sans marqueur : partout ailleurs sous
    # `.github/` et `.claude/`, ce sont les émetteurs hôtes qui écrivent, et ils
    # marquent. Une liste se périme ; le marqueur, non.
    ".github/prompts",
    ".github/instructions",
)

#: Trees the kit shares with the project: it writes managed files there, the
#: project writes its own beside them — ``.github/hooks/`` and ``.github/
#: workflows/`` are the project's. Only files carrying the marker are in scope.
_SHARED_TREES = (".claude", ".github", ".codex", ".cursor", ".gemini")

#: Single files the kit writes at the project root.
_DELIVERED_FILES = (
    "project-context.yaml",
    ".mcp.json",
    ".pre-commit-config.yaml",
    ".github/copilot-instructions.md",
)


@dataclass(frozen=True, slots=True)
class DeadReference:
    """A path a delivered file names, which does not exist in the project."""

    source: str
    line: int
    target: str

    def __str__(self) -> str:
        return f"{self.source}:{self.line} → {self.target}"


@dataclass(slots=True)
class RosterReport:
    """How a routing map compares with the agents actually installed."""

    routed_but_absent: list[str] = field(default_factory=list)
    installed_but_unrouted: list[str] = field(default_factory=list)
    maps_found: int = 0

    @property
    def coherent(self) -> bool:
        return not self.routed_but_absent


def has_kit_tier(project_root: Path) -> bool:
    """Whether this project was scaffolded by a kit that owns a ``kit/`` tier.

    A hand-made or pre-boundary tree has no ``_grimoire/kit/``: there is nothing
    the kit shipped, so there is nothing to hold to its own promises. Reporting
    drift there would name files the user never asked for — ``grimoire migrate``
    is that project's path forward, not this check.
    """
    return (project_root / "_grimoire" / "kit").is_dir()


def kit_is_missing(project_root: Path) -> bool:
    """Ni agents ni méthodes de Grimoire ici, sous aucune des formes qu'une version a posées."""
    return not has_kit_tier(project_root) and not any((project_root / old).is_dir() for old in layout.LEGACY_KIT_ROOTS)


#: What a directory is to the nested-repository filter.
#: A vendored clone, a submodule or a worktree checked out inside a project is
#: not something this kit installed here: its paths answer to its own tree. A
#: Forge carrying a clone of the kit reported 345 dead references from it —
#: noise the user cannot act on from ``grimoire doctor``, and a check that
#: reports what nobody can fix is a check people learn to skip.
_CLEAN, _NESTED, _UNREACHABLE = 0, 1, 2


def _directory_state(project_root: Path, directory: Path, memo: dict[Path, int]) -> int:
    """Whether *directory* is, or sits under, a repository nested in *project_root*.

    ``_NESTED`` : it holds a ``.git`` entry itself or under such a directory.
    ``_UNREACHABLE`` : a symbolic link lies on the way down, so a ``.git`` below
    is not seen (a recursive search does not cross links, and this keeps the
    answer the same as the exhaustive search that used to run here).
    ``_CLEAN`` : neither. The project's own ``.git`` never makes it nested.

    One ``lexists`` and one ``is_symlink`` per directory, memoised by *memo*,
    which belongs to one scan: nothing outlives the call that made it.
    """
    if directory == project_root:
        return _CLEAN
    known = memo.get(directory)
    if known is not None:
        return known
    state = _directory_state(project_root, directory.parent, memo)
    if state == _CLEAN:
        if directory.is_symlink():
            state = _UNREACHABLE
        elif os.path.lexists(directory / ".git"):
            state = _NESTED
    memo[directory] = state
    return state


def _collect_tree(project_root: Path, top: Path, memo: dict[Path, int]) -> Iterator[Path]:
    """Entries under *top* that can still matter, without entering what cannot.

    Does not descend into an excluded directory (``_SKIPPED_DIRS``) nor under a
    nested repository: no file there is ever kept, so listing it only costs.
    Yields file names, not directories (the caller keeps regular files only).
    """
    state = _directory_state(project_root, top, memo)
    if state == _NESTED:
        return
    detect = state == _CLEAN
    for dirpath, dirnames, filenames in os.walk(top):
        here = Path(dirpath)
        if detect and here != top and (".git" in dirnames or ".git" in filenames):
            dirnames.clear()
            continue
        dirnames[:] = [name for name in dirnames if name not in _SKIPPED_DIRS]
        for name in filenames:
            yield here / name


def _still_the_kits(project_root: Path) -> Callable[[Path], bool]:
    """Dit d'un fichier partagé si le kit en répond encore : sa marque y est, et personne ne l'a modifié ni déclaré sien."""
    from grimoire.hosts.detection import preserved_paths
    from grimoire.hosts.emitters.base import left_by_the_kit

    hers = preserved_paths(project_root)
    return lambda path: path.relative_to(project_root).as_posix() not in hers and left_by_the_kit(path)


def _readable_files(project_root: Path) -> list[Path]:
    """The files the kit delivered into this project — and only those.

    Scanning the whole tree read the project's own work as if the kit had
    written it: a vendored clone, an audit that *reports* a broken path, a
    generated log line quoting one, a hook the project wrote by hand. Three
    releases in a row removed one such source of noise; they were symptoms of
    one over-broad scan.

    What the kit ships is knowable, not guessable: whole trees it regenerates,
    plus, in trees it shares with the project, the files it still answers for
    (:func:`_still_the_kits`).
    """
    # Only the delivered and shared trees are listed, once, and never below an
    # excluded directory or a nested repository (worktrees of agents included):
    # the cost follows what the kit delivered, not what the project holds.
    memo: dict[Path, int] = {}

    delivered: set[Path] = set()
    for tree in _DELIVERED_TREES:
        delivered.update(_collect_tree(project_root, project_root / tree, memo))
    for name in _DELIVERED_FILES:
        path = project_root / name
        if _directory_state(project_root, path.parent, memo) != _NESTED:
            delivered.add(path)

    shared: set[Path] = set()
    for tree in _SHARED_TREES:
        shared.update(_collect_tree(project_root, project_root / tree, memo))
    shared -= delivered

    ours = _still_the_kits(project_root)
    files: list[Path] = []
    for path in sorted(delivered | shared):
        if not path.is_file() or path.suffix not in _READABLE_SUFFIXES:
            continue
        if any(part in _SKIPPED_DIRS for part in path.relative_to(project_root).parts):
            continue
        if path in shared and not ours(path):
            continue
        files.append(path)
    return files


def iter_path_targets(line: str) -> Iterator[tuple[str, int, int]]:
    """Kit-input path targets named in *line*, each with its match span.

    Shared by :func:`dead_path_references`, which scans the kit's own
    delivery, and by the Source editor's live diagnostics
    (:mod:`grimoire.tools.workspace_language`), which scans whatever the user
    has open right now — including a draft that was never written to disk.
    Extracted so the second reader cannot drift from what the doctor already
    knows to skip: a bare ``fer-{id}.yaml`` or ``proposal-*.yaml`` prefix is
    completed at run time, not a reference to chase.
    """
    for match in PATH_RE.finditer(line):
        target = match.group(0).rstrip("./,);:`*").removeprefix("./")
        if not target.startswith(INPUT_PREFIX) or "{" in target or "*" in target:
            continue
        if target.endswith("-") or line[match.end():match.end() + 1] in {"{", "*"}:
            continue
        yield target, match.start(), match.end()


def target_is_dead(project_root: Path, target: str) -> bool:
    """Whether kit-input *target* fails to resolve under *project_root*."""
    if target in WRITTEN_ON_FIRST_USE:
        return False
    return not (project_root / target).exists()


def dead_path_references(project_root: Path, files: Sequence[Path] | None = None) -> list[DeadReference]:
    """Input paths named by delivered files that do not resolve in the project.

    *files* is the list :func:`_readable_files` returned, when the caller already
    holds it (``integrity_checks`` lists the project once for both checks).
    """
    dead: list[DeadReference] = []
    for path in _readable_files(project_root) if files is None else files:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for target, _start, _end in iter_path_targets(line):
                if not target_is_dead(project_root, target):
                    continue
                dead.append(DeadReference(
                    source=path.relative_to(project_root).as_posix(),
                    line=lineno,
                    target=target,
                ))
    return dead


def cited_by_the_project(project_root: Path) -> set[str]:
    """Les chemins ``_grimoire/…`` que nomment les fichiers de la personne : tout ce qui n'est pas dans ``_grimoire/kit/``.

    Ses propres fichiers à côté de ceux du kit (``.github/``, ``.claude/``…) comptent aussi : un script à elle qui
    lance un outil du kit en a besoin.
    """
    kit = layout.kit_dir(project_root)
    memo: dict[Path, int] = {}
    files = {project_root / name for name in _DELIVERED_FILES}
    for tree in (*_DELIVERED_TREES, *_SHARED_TREES):
        if (top := project_root / tree) != kit:
            files.update(_collect_tree(project_root, top, memo))
    cited: set[str] = set()
    for path in files:
        if path.suffix not in _READABLE_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        cited.update(target for line in text.splitlines() for target, _start, _end in iter_path_targets(line))
    return cited


def installed_agent_tags(project_root: Path) -> set[str]:
    """Agent tags actually on disk, across every tier.

    Reads :func:`layout.installed_agents`, which walks ``layout.agent_dirs()`` —
    overrides shadowing kit, deduplicated — the same source every other reader
    of "who is installed" uses. The generated ``agent-manifest.csv`` only ever
    recorded the kit tier's own copies, so an agent placed in
    ``overrides/agents/`` passed unseen and came back ``FAIL — agent routé
    mais non installé`` (issue #345). The manifest still ships, for the
    migration report and the "what did `up` last write" audit trail — it is
    just no longer the authority on who exists.
    """
    return set(layout.installed_agents(project_root))


#: Où chaque assistant lit ses agents, et l'extension de leurs fichiers.
HOST_AGENT_DIRS: tuple[tuple[str, str], ...] = (
    (".claude/agents", ".md"),
    (".cursor/agents", ".md"),
    (".codex/agents", ".toml"),
    (".gemini/agents", ".md"),
    (".github/agents", ".agent.md"),
    (".kimi-code/agents", ".md"),
    (".opencode/agent", ".md"),
)


def host_copies(project_root: Path) -> dict[str, tuple[Path, ...]]:
    """Par nom d'agent, les copies que le kit a posées chez les assistants et dont il répond encore.

    Une copie que la personne a modifiée, ou qu'elle garde pour elle (``hosts.preserve``), est à elle : absente ici.
    ``doctor`` et ``up`` lisent cette même liste, pour que l'un ne signale jamais ce que l'autre laisse en place.
    """
    ours = _still_the_kits(project_root)
    copies: dict[str, tuple[Path, ...]] = {}
    for tree, suffix in HOST_AGENT_DIRS:
        for path in sorted((project_root / tree).glob(f"*{suffix}")):
            if path.is_file() and ours(path):
                name = path.name.removesuffix(suffix)
                copies[name] = (*copies.get(name, ()), path)
    return copies


def referenced_agent_names(project_root: Path) -> set[str]:
    """Agent names the project's own records claim to have installed.

    Two sources, neither of them "who is installed" (that is
    :func:`installed_agent_tags`) — both are *claims*, made when the agent
    was last written, that can go stale the moment its source file moves or
    is deleted without either record being updated:

    - ``_grimoire/kit/agent-manifest.csv``, written by the scaffolder on
      every ``up``/``init``;
    - the per-host copies the kit still answers for (:func:`host_copies`).

    A second real upgrade-flow rejeu (three projects, 2026-09-14) found
    ``grimoire doctor`` reporting 25/25 on a project whose manifest still
    named 13 agents an earlier, buggy orphan-archiving pass had just moved
    out from under it — nothing here compared the manifest or the host
    projections against what was actually left on disk.
    """
    names = set(host_copies(project_root))

    manifest = project_root / layout.KIT_DIR / "agent-manifest.csv"
    if manifest.is_file():
        try:
            lines = manifest.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        for line in lines[1:]:  # skip the "name,file,category,description,icon" header
            if not line.strip():
                continue
            name = line.split(",", 1)[0].strip()
            if name:
                names.add(name)

    return names


def missing_referenced_agents(project_root: Path) -> list[str]:
    """Names :func:`referenced_agent_names` claims are installed, but are not.

    Deliberately does not require ``has_kit_tier`` on its own — callers that
    care about scope (:func:`integrity_checks`) already gate on it — so it
    stays a plain, composable fact about the two record sources vs. disk.
    """
    referenced = referenced_agent_names(project_root)
    if not referenced:
        return []
    return sorted(referenced - installed_agent_tags(project_root))


def roster_incoherences(project_root: Path, files: Sequence[Path] | None = None) -> RosterReport:
    """Compare every routing map in the project against the installed roster.

    *files* : see :func:`dead_path_references`.
    """
    report = RosterReport()
    installed = installed_agent_tags(project_root)
    if not installed:
        return report

    routed: set[str] = set()
    for path in _readable_files(project_root) if files is None else files:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        tags = set(AGENT_TAG_RE.findall(text))
        if tags:
            report.maps_found += 1
            routed |= tags

    if not routed:
        return report
    report.routed_but_absent = sorted(routed - installed)
    report.installed_but_unrouted = sorted(installed - routed)
    return report


def integrity_checks(project_root: Path) -> list[tuple[str, bool, str]]:
    """The two checks as ``(name, passed, detail)``, ready for any reporter.

    Rendering lives here rather than in the CLI: ``cli/app.py`` is under a
    size ratchet that only lets it shrink, and a check's wording belongs with
    the check anyway.
    """
    if not has_kit_tier(project_root):
        return []  # rien à tenir : un projet d'avant le kit, ou un kit effacé (`kit_is_missing`)

    records: list[tuple[str, bool, str]] = []

    files = _readable_files(project_root)  # une seule fois pour les deux contrôles
    dead = dead_path_references(project_root, files)
    if dead:
        shown = ", ".join(str(ref) for ref in dead[:3])
        more = f" (+{len(dead) - 3})" if len(dead) > 3 else ""
        records.append((
            "paths_resolve", False,
            f"{len(dead)} fichier(s) de Grimoire cité(s) mais absent(s), tes agents vont buter dessus : {shown}{more}",
        ))
    else:
        records.append(("paths_resolve", True, "tous les chemins du kit cités se résolvent"))

    roster = roster_incoherences(project_root, files)
    if roster.routed_but_absent:
        records.append((
            "roster_coherent", False,
            f"{len(roster.routed_but_absent)} agent(s) prévu(s) pour répondre mais non installé(s), ces demandes resteront sans réponse : "
            + ", ".join(roster.routed_but_absent),
        ))
    elif roster.maps_found:
        records.append((
            "roster_coherent", True,
            f"carte de routage cohérente avec le manifeste ({roster.maps_found} carte(s))",
        ))

    missing = missing_referenced_agents(project_root)
    if missing:
        shown = ", ".join(missing[:5])
        more = f" (+{len(missing) - 5})" if len(missing) > 5 else ""
        records.append((
            "agents_referenced", False,
            f"{len(missing)} agent(s) annoncé(s) par le projet mais absent(s), tu ne pourras pas les appeler : {shown}{more}",
        ))
    elif referenced_agent_names(project_root):
        records.append((
            "agents_referenced", True,
            "tous les agents référencés (manifeste, projections hôte) sont installés",
        ))
    return records
