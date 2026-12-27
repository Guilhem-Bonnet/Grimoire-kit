"""Mechanical steps and V1 proposal builders behind ``grimoire upgrade-flow`` (issue #490).

``grimoire up`` regenerates the kit tier and syncs host surfaces — one step
of a real project migration. A real migration (Terraform-HouseServer,
3.38.0 → 3.44.2, 2026-09-11) also needed: a tarball and a memory manifest
taken *before* anything was touched; a decision about agent/wrapper files a
retired kit version left behind (never delete — archive); a decision about
overrides that a newer kit's shape would otherwise mask entirely; memory
fiches nobody's ``context:`` points at yet; execution needs and hosts the
project never declared; and a final check that nothing beyond what was
expected moved.

Every function here backs one node of ``registry/blueprints/project-upgrade
.blueprint.json``. The V0 ones (``backup_project``, ``preview_upgrade``,
``apply_upgrade``, ``find_orphans``/``archive_orphans``, ``verify_upgrade``)
do real work and their result is mechanically checkable. The V1 ones
(``propose_override_migrations``, ``propose_memory_links``,
``propose_needs_hosts``) only ever call
:func:`grimoire.proposals.create_manual_proposal` — never write an override,
a `context:` entry or a `needs`/`hosts` declaration themselves. That door is
:func:`grimoire.proposals.accept_proposal`, and only a human opens it.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import unicodedata
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from typing import Any

from grimoire.core.exceptions import GrimoireRuntimeError
from grimoire.core.strict_files import files_or_raise

__all__ = [
    "ApplyResult",
    "BackupResult",
    "DoctorBaseline",
    "OrphanAgent",
    "OrphanReport",
    "PreviewResult",
    "ProbeResult",
    "VerifyResult",
    "apply_upgrade",
    "archive_orphans",
    "backup_project",
    "bundled_blueprint_path",
    "find_deleted",
    "find_orphans",
    "is_live_memory_path",
    "latest_backup_manifest",
    "preview_upgrade",
    "probe_hook",
    "propose_doctor_repairs",
    "propose_memory_links",
    "propose_needs_hosts",
    "propose_override_migrations",
    "propose_repairs",
    "verify_upgrade",
    "write_apply_failure_report",
]

_BLUEPRINT_RELPATH = Path("registry") / "blueprints" / "project-upgrade.blueprint.json"


def bundled_blueprint_path() -> Path:
    """Filesystem path to the packaged ``project-upgrade.blueprint.json`` (issue #490).

    Same dual dev/wheel resolution as :func:`grimoire.archetypes.bundled_path`:
    a wheel install force-includes the blueprint under ``grimoire/data/
    registry/blueprints/``; an editable/dev install reads the repository's
    own ``registry/blueprints/`` — never a packaged copy that could drift
    from the one ``grimoire blueprint validate`` and the tests both exercise.
    """
    pkg = Path(str(files("grimoire"))) / "data" / _BLUEPRINT_RELPATH
    if pkg.is_file():
        return pkg
    repo_root = Path(__file__).resolve().parents[3]
    dev = repo_root / _BLUEPRINT_RELPATH
    if dev.is_file():
        return dev
    raise GrimoireRuntimeError(
        f"blueprint project-upgrade introuvable (ni grimoire/data/{_BLUEPRINT_RELPATH.as_posix()}, "
        f"ni {_BLUEPRINT_RELPATH.as_posix()} du dépôt) — installation grimoire-kit incomplète"
    )

#: Project-relative paths a backup captures: project identity and every host
#: surface ``up``/``host sync`` may rewrite (``grimoire update --undo`` restores from it).
BACKUP_PATHS: tuple[str, ...] = (
    "_grimoire", ".claude", ".mcp.json", "project-context.yaml", "AGENTS.md", "CLAUDE.md", "GEMINI.md",
    ".github/agents", ".github/prompts", ".github/instructions", ".github/hooks", ".github/copilot-instructions.md",
    ".github/skills", ".github/workflows/copilot-setup-steps.yml",
    ".agents", ".codex", ".cursor", ".gemini", ".kimi-code", ".opencode", ".vscode", ".zed",
    ".cursorrules", ".rules", "opencode.json", ".gitignore",
)

#: Files a real ``up`` is expected to touch inside ``_grimoire/_memory/`` —
#: any other manifest diff is an anomaly, not an expected side effect.
#: ``config.yaml``: the version header ``up``'s identity step rewrites.
EXPECTED_MEMORY_DIFFS: frozenset[str] = frozenset({"_grimoire/_memory/config.yaml"})

#: Live project state under ``_grimoire/_memory/`` that a running host session
#: writes on its own — memory databases, activity and audit journals, the
#: shared context — and that ``up`` never touches (issue #691: six sessions
#: writing the homelab's memory during a 3.61.1 → 3.62.0 upgrade turned a
#: successful ``apply`` into a ``verify`` refusal). A diff on one of these is
#: reported as *live*, never as an anomaly — unless the file was emptied,
#: which no session does and which ``verify`` still refuses.
LIVE_MEMORY_SUFFIXES: tuple[str, ...] = (
    ".sqlite3",
    ".sqlite3-wal",
    ".sqlite3-shm",
    ".db",
    ".db-wal",
    ".db-shm",
    ".jsonl",
    ".lock",
)
LIVE_MEMORY_NAMES: frozenset[str] = frozenset(
    {"shared-context.md", "session-state.md", "handoff-log.md", "memories.json"}
)
LIVE_MEMORY_DIRS: tuple[str, ...] = ("_grimoire/_memory/qdrant_data/", "_grimoire/_memory/telemetry/")

#: SHA-256 of zero bytes — what a truncated live file hashes to.
_EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()


def is_live_memory_path(rel: str) -> bool:
    """Whether *rel* (POSIX, project-relative) is live session state rather than a kit-owned file."""
    name = rel.rsplit("/", 1)[-1]
    return (
        name in LIVE_MEMORY_NAMES
        or name.endswith(LIVE_MEMORY_SUFFIXES)
        or any(rel.startswith(prefix) for prefix in LIVE_MEMORY_DIRS)
    )

_UPGRADE_OUTPUT_DIR = Path("_grimoire-output") / "upgrade"


def _today() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def _kit_version() -> str:
    try:
        from grimoire import __version__

        return str(__version__)
    except ImportError:  # pragma: no cover - defensive only
        return "unknown"


def archive_root(target: Path, *, version: str | None = None, date: str | None = None) -> Path:
    """``_archive/<date>-pre-<version>/`` under *target* — never written to by anything but this module and the backup/orphans nodes."""
    return target / "_archive" / f"{date or _today()}-pre-{version or _kit_version()}"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


def run_output_dir(target: Path) -> Path:
    out = target / _UPGRADE_OUTPUT_DIR / _today()
    out.mkdir(parents=True, exist_ok=True)
    return out


# ── backup ────────────────────────────────────────────────────────────────────


@dataclass(slots=True)
class BackupResult:
    tarball: Path
    manifest: Path
    tarball_entries: int
    memory_files: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "tarball": str(self.tarball),
            "manifest": str(self.manifest),
            "tarball_entries": self.tarball_entries,
            "memory_files": self.memory_files,
        }


def _iter_memory_files(target: Path) -> list[Path]:
    mem = target / "_grimoire" / "_memory"
    if not mem.is_dir():
        return []
    return sorted(p for p in mem.rglob("*") if p.is_file())


def write_memory_manifest(target: Path, dest: Path) -> int:
    """Write a ``sha256sum -c``-compatible manifest of ``_grimoire/_memory/`` to *dest*."""
    memory_files = _iter_memory_files(target)
    lines = [f"{_sha256(f)}  {f.relative_to(target).as_posix()}" for f in memory_files]
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return len(memory_files)


def left_out(rel: str) -> bool:
    """Les copies de travail de Claude Code et les paquets : ils se refont, et pèsent des centaines de Mo.

    Ni copiés par la sauvegarde, ni relevés, ni remis par ``grimoire update --undo``.
    """
    return "node_modules" in rel.split("/") or f"{rel}/".startswith(".claude/worktrees/")


def _own_files(target: Path, top: str) -> Iterator[str]:
    """Les fichiers sous *top*, relatifs à *target*, sans entrer dans ce que :func:`left_out` écarte."""
    for current, folders, names in os.walk(target / top):
        here = Path(current).relative_to(target).as_posix()
        folders[:] = [name for name in folders if not left_out(f"{here}/{name}")]
        yield from (f"{here}/{name}" for name in names if Path(current, name).is_file())


def _backup_digest(target: Path, paths: tuple[str, ...]) -> str:
    """Content-only SHA-256 over every real file under *paths*.

    Immune to the gzip stream's own embedded timestamp, which makes two
    ``tarfile.open(..., "w:gz")`` writes of byte-identical *input* produce
    different tarball *bytes* — comparing the tarballs themselves could never
    tell "nothing changed" from "something changed" the way this can.
    """
    entries: dict[str, str] = {}
    for rel in paths:
        base = target / rel
        if not base.exists():
            continue
        for name in [rel] if base.is_file() else _own_files(target, rel):
            entries[name] = _sha256(target / name)

    # Sorted by name — matching `_tarball_digest`'s own `sorted(..., key=name)`
    # over the tarball's members, not `BACKUP_PATHS`' declaration order,
    # is what lets the two ever agree on the same input.
    digest = hashlib.sha256()
    for arcname in sorted(entries):
        digest.update(arcname.encode("utf-8"))
        digest.update(entries[arcname].encode("ascii"))
    return digest.hexdigest()


def _tarball_digest(tarball: Path) -> str | None:
    """Recompute :func:`_backup_digest`'s digest from an existing tarball's own members.

    ``None`` on any read failure (missing, truncated, unreadable) — treated
    as "does not match", which routes the caller to write a fresh archive
    rather than trust a corrupt one.
    """
    try:
        with tarfile.open(tarball, "r:gz") as tar:
            digest = hashlib.sha256()
            for member in sorted((m for m in tar.getmembers() if m.isfile()), key=lambda m: m.name):
                extracted = tar.extractfile(member)
                if extracted is None:
                    return None
                digest.update(member.name.encode("utf-8"))
                digest.update(hashlib.sha256(extracted.read()).hexdigest().encode("ascii"))
            return digest.hexdigest()
    except (OSError, tarfile.TarError):
        return None


def backup_project(target: Path, paths: tuple[str, ...] = BACKUP_PATHS) -> BackupResult:
    """Tarball + memory manifest under ``_archive/<date>-pre-<version>/`` — the node's whole job.

    A second ``backup`` run on the same day, at the same kit version, whose
    tracked files (*paths*, by default :data:`BACKUP_PATHS`) have not changed since an earlier
    one is a no-op read of that earlier snapshot — the common case (the
    blueprint's own acceptance re-checking a node's output). One where that
    content genuinely changed since every existing snapshot of the day — a
    dry run, then a real run some time later with something touched in
    between — gets its own ``grimoire-state-2.tar.gz``/
    ``memory-manifest-sha256-2.txt`` (``-3``, …) instead: no existing
    snapshot, canonical or suffixed, is ever overwritten. A real migration
    found the previous, unconditional "tarball exists → skip" guard silently
    reusing a stale first snapshot here (issue #490 follow-up).

    A caller that needs *this* run's manifest back — ``verify``, in
    particular — must not guess the canonical (unsuffixed) name: an
    archive dir that already held unrelated content before this call ever
    ran (a hand-made snapshot, or an earlier dry run whose tracked files
    have since changed) pushes this call's own output onto a suffix
    instead, and a fixed-path guess then finds nothing at all
    (2026-09-17 repro, kit 3.55.0). Use :func:`latest_backup_manifest`, or
    this call's own :attr:`BackupResult.manifest`, never a reconstructed
    path.
    """
    root = archive_root(target)
    root.mkdir(parents=True, exist_ok=True)
    digest = _backup_digest(target, paths)

    suffix, n = "", 2
    while True:
        candidate = root / f"grimoire-state{suffix}.tar.gz"
        if not candidate.is_file():
            break
        if _tarball_digest(candidate) == digest:
            manifest = root / f"memory-manifest-sha256{suffix}.txt"
            with tarfile.open(candidate, "r:gz") as tar:
                entries = len(tar.getnames())
            memory_files = (
                len([ln for ln in manifest.read_text(encoding="utf-8").splitlines() if ln.strip()])
                if manifest.is_file()
                else write_memory_manifest(target, manifest)
            )
            return BackupResult(tarball=candidate, manifest=manifest, tarball_entries=entries, memory_files=memory_files)
        suffix = f"-{n}"
        n += 1

    tarball = root / f"grimoire-state{suffix}.tar.gz"
    manifest = root / f"memory-manifest-sha256{suffix}.txt"
    # La copie prend aussi ce que le .gitignore du projet écarte (jetons compris) : Git ne doit pas la voir.
    if not os.path.lexists(root / ".gitignore"):
        (root / ".gitignore").write_text("grimoire-state*\nmemory-manifest-sha256*\n.gitignore\n", encoding="utf-8")

    with tarfile.open(tarball, "w:gz") as tar:
        for rel in paths:
            path = target / rel
            if not path.exists():
                continue
            tar.add(path, arcname=rel, filter=lambda m: None if left_out(m.name) else m)
    with tarfile.open(tarball, "r:gz") as check:
        entries = len(check.getnames())
    memory_files = write_memory_manifest(target, manifest)
    return BackupResult(tarball=tarball, manifest=manifest, tarball_entries=entries, memory_files=memory_files)


def latest_backup_manifest(target: Path, *, version: str | None = None, date: str | None = None) -> Path:
    """The memory manifest ``backup`` most recently wrote to today's archive dir.

    ``backup_project`` never overwrites an existing snapshot (see its own
    docstring): an archive dir that, before ``backup`` even ran, already
    held a ``grimoire-state.tar.gz`` whose content does not match the live
    project — a hand-made snapshot, or an earlier dry run whose tracked
    files have since changed — pushes ``backup``'s own tarball/manifest
    onto a ``-2``, ``-3``, ... suffix instead of the canonical, unsuffixed
    names. A caller that assumes the canonical name (as ``verify`` used to,
    hardcoding ``memory-manifest-sha256.txt``) then finds nothing at all
    and refuses with "manifeste introuvable [...] le nœud backup a-t-il
    tourné ?" even though ``backup`` (and ``apply``) had both just
    succeeded — the real 2026-09-17 repro, kit 3.55.0.

    Picks the most recently *modified* ``memory-manifest-sha256*.txt`` in
    the archive dir rather than guessing a fixed name: every file in that
    directory comes from this same day's/version's ``backup`` runs, and
    nothing else the blueprint executes between ``backup`` and ``verify``
    writes to its top level — the freshest one is always the manifest
    ``backup`` just wrote or reused this run, suffix included. Falls back
    to the canonical (unsuffixed) path when the directory holds no manifest
    at all, so :func:`verify_upgrade` still raises its own clear "backup
    did not run" error rather than a different one raised here first.
    """
    root = archive_root(target, version=version, date=date)
    candidates = sorted(root.glob("memory-manifest-sha256*.txt"), key=lambda p: p.stat().st_mtime)
    return candidates[-1] if candidates else root / "memory-manifest-sha256.txt"


# ── preview ───────────────────────────────────────────────────────────────────


@dataclass(slots=True)
class DoctorBaseline:
    """What :func:`preview_upgrade` saw failing before `apply` touches anything.

    Two shapes, deliberately not one: ``dead_references`` keeps its own
    granular, per-line identity (:func:`_dead_reference_strings`) — already
    what tells a stale reference that merely moved a line from a brand new
    one. Every *other* failing ``grimoire doctor`` check is coarser: one
    ``"<name>: <detail>"`` signature per check (issue #510, point 1 — `apply`
    refused on the Forge over a preexisting ``agents_referenced`` FAIL,
    because the baseline #502 introduced only ever covered ``paths_resolve``,
    the one check that first rejeu réel had reproduced)."""

    dead_references: tuple[str, ...] = ()
    other_failures: tuple[str, ...] = ()


@dataclass(slots=True)
class PreviewResult:
    report_path: Path
    up_ok: bool
    host_sync_ok: bool
    doctor_baseline: tuple[str, ...] = ()
    """Dead ``_grimoire/...`` references already present *before* `apply`
    touches anything (issue #502, third defect) — see
    :func:`_dead_reference_strings`. Persisted alongside the preview report
    so `apply`, a separate process invocation, can read it back and only
    fail on a reference `up` itself introduced."""
    other_doctor_failures: tuple[str, ...] = ()
    """Every other failing ``grimoire doctor`` check, as ``"<name>: <detail>"``
    signatures (issue #510, point 1) — the baseline `apply` softens against
    for every check but ``paths_resolve``, which keeps its own granular
    ``doctor_baseline`` above."""

    def to_dict(self) -> dict[str, Any]:
        return {
            "report_path": str(self.report_path),
            "up_ok": self.up_ok,
            "host_sync_ok": self.host_sync_ok,
            "doctor_baseline": list(self.doctor_baseline),
            "other_doctor_failures": list(self.other_doctor_failures),
        }


def _run_grimoire(args: list[str], *, cwd: Path, timeout: float = 180.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        # -P : un `types.py` ou un `grimoire/` du projet ne doit ni masquer Python ni s'exécuter.
        [sys.executable, "-P", "-m", "grimoire", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
    )


def _doctor_baseline_path(target: Path) -> Path:
    """Where :func:`preview_upgrade` persists its dead-reference baseline."""
    return run_output_dir(target) / "doctor-baseline.json"


def _dead_reference_strings(target: Path) -> tuple[str, ...]:
    """Every dead ``_grimoire/...`` reference in *target*, as ``DeadReference.__str__``.

    That string form (``"<source>:<line> → <target>"``) is also the exact
    line the ``paths_resolve`` doctor check shows, and the identity a
    reference is compared by between the ``preview`` baseline and `apply`'s
    fresh read — a reference is the same one iff both the citing line and the
    dead target match; a project that moves the same broken mention to a
    different line counts as a new one, never silently carried over.
    """
    from grimoire.core.integrity import dead_path_references

    return tuple(str(ref) for ref in dead_path_references(target))


def _other_doctor_failure_signatures(checks: list[Any]) -> tuple[str, ...]:
    """Every FAILing check in a ``grimoire -o json doctor`` payload, as ``"<name>: <detail>"``.

    ``paths_resolve`` is deliberately excluded: it keeps its own granular,
    per-reference identity (:func:`_dead_reference_strings`) rather than this
    coarser one-signature-per-check form. Shared by :func:`preview_upgrade`
    (which spawns its own ``doctor`` to build the baseline) and
    :func:`apply_upgrade` (which already has a payload from its own
    acceptance run) so neither drifts from the other's notion of "which
    check, which wording" (issue #510, point 1).
    """
    if not isinstance(checks, list):
        return ()
    signatures: list[str] = []
    for check in checks:
        if not isinstance(check, dict) or check.get("passed", True):
            continue
        if check.get("name") == "paths_resolve":
            continue
        signatures.append(f"{check.get('name')}: {check.get('detail') or ''}")
    return tuple(signatures)


def _doctor_checks(target: Path) -> list[Any] | None:
    """Run ``grimoire -o json doctor`` and return its ``checks`` list, or ``None`` if unreadable."""
    proc = _run_grimoire(["-o", "json", "doctor", str(target)], cwd=target)
    try:
        payload = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        return None
    checks = payload.get("checks") if isinstance(payload, dict) else None
    return checks if isinstance(checks, list) else None


def _read_doctor_baseline(target: Path) -> DoctorBaseline:
    """Read back :func:`preview_upgrade`'s baseline, or an empty one if there is none.

    No baseline (``apply`` run without a prior ``preview``, or an older run
    output already cleaned up) means no softening: every doctor failure
    `apply` finds is treated as new, the strict pre-#502 behaviour — this
    node never invents a baseline it did not itself see written. Reading an
    older preview.md that only ever wrote ``dead_references`` (pre-#510)
    still works: ``other_failures`` simply comes back empty, the same "no
    softening" default.
    """
    path = _doctor_baseline_path(target)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return DoctorBaseline()
    if not isinstance(data, dict):
        return DoctorBaseline()
    refs = data.get("dead_references")
    other = data.get("other_failures")
    return DoctorBaseline(
        dead_references=tuple(str(r) for r in refs) if isinstance(refs, list) else (),
        other_failures=tuple(str(r) for r in other) if isinstance(other, list) else (),
    )


def preview_upgrade(target: Path) -> PreviewResult:
    """``up --dry-run`` + ``host sync --dry-run``, diffed into ``_grimoire-output/upgrade/<date>/preview.md``.

    Also captures the doctor baseline (issue #502, third defect; widened to
    every check by issue #510, point 1): three real projects had `apply`
    refuse over ``_grimoire/...`` references that were already stale *before*
    the upgrade — leftovers in ``_memory/decisions-log.md``, ``.github/
    copilot-instructions.md``, ``.claude/skills/*/SKILL.md`` — and the Forge
    itself later hit the same "mis à niveau mais flow en échec" dead end over
    a preexisting ``agents_referenced`` FAIL that baseline never covered. The
    baseline now spans every ``grimoire doctor`` check, so `apply` can tell
    any preexisting defect apart from a regression the upgrade itself just
    introduced.
    """
    up_proc = _run_grimoire(["up", str(target), "--dry-run", "--details"], cwd=target)
    host_proc = _run_grimoire(["host", "sync", "--project-root", str(target), "--dry-run"], cwd=target)
    baseline = _dead_reference_strings(target)
    other_failures = _other_doctor_failure_signatures(_doctor_checks(target) or [])

    report = run_output_dir(target) / "preview.md"
    report.write_text(
        "# Aperçu de mise à niveau\n\n"
        f"Généré le {datetime.now(UTC).isoformat()} par `grimoire upgrade-flow`.\n\n"
        "## `grimoire up --dry-run`\n\n"
        f"```\n{up_proc.stdout}{up_proc.stderr}\n```\n\n"
        "## `grimoire host sync --dry-run`\n\n"
        f"```\n{host_proc.stdout}{host_proc.stderr}\n```\n",
        encoding="utf-8",
    )
    _doctor_baseline_path(target).write_text(
        json.dumps(
            {"dead_references": list(baseline), "other_failures": list(other_failures)},
            ensure_ascii=False, indent=2,
        ),
        encoding="utf-8",
    )
    return PreviewResult(
        report_path=report,
        up_ok=up_proc.returncode == 0,
        host_sync_ok=host_proc.returncode == 0,
        doctor_baseline=baseline,
        other_doctor_failures=other_failures,
    )


# ── probe-hook ────────────────────────────────────────────────────────────────


@dataclass(slots=True)
class ProbeResult:
    ok: bool
    detail: str
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "detail": self.detail, "payload": self.payload}


#: The exact marker :func:`grimoire.hosts.decisions._failed_decision` writes
#: when a decision function crashes (``hosts/decisions/__init__.py``) — the
#: *only* string this probe treats as a genuine hook failure. Anchored at the
#: start of a line (``re.MULTILINE``) because ``additionalContext`` is a
#: newline-joined stack of independent blocks (persona, task recall,
#: standing directive, providers/proposals status —
#: ``decisions/activation.py::decide_activation``): a crashed decision
#: replaces the whole context with just this one block, it is never appended
#: mid-sentence to another block's prose.
_HOOK_FAILURE_MARKER = re.compile(r"(?m)^\[Grimoire\] hook \S+ en erreur\b")


def _hook_rendered_text_blocks(payload: dict[str, Any]) -> list[str]:
    """Every string field :func:`grimoire.hosts.runtime.render` may have set.

    Never the whole payload serialised to text — a project's memory recall
    can legitimately contain the word "erreur" (issue #502, second rejeu
    réel: TTS-Voice, a task recall naming a past error, hook perfectly
    healthy) and a free-text search over the full JSON dump treated that as
    a hook failure. Only these fields ever carry rendered prose for a human
    or an agent to read; a JSON key or value nested anywhere else is never
    scanned.
    """
    blocks: list[str] = []
    specific = payload.get("hookSpecificOutput")
    if isinstance(specific, dict):
        for key in ("additionalContext", "permissionDecisionReason"):
            value = specific.get(key)
            if isinstance(value, str):
                blocks.append(value)
    for key in ("systemMessage", "reason"):
        value = payload.get(key)
        if isinstance(value, str):
            blocks.append(value)
    return blocks


def _hook_reports_failure(payload: dict[str, Any]) -> bool:
    """Structured-only verdict on whether *payload* names a real hook failure.

    Exactly two signals, both structural — never a free substring search
    over rendered prose:

    - a top-level ``error`` key (a hook that could not even render a normal
      decision payload sets this itself, see the crash paths of
      :mod:`grimoire.hosts.runtime`);
    - :data:`_HOOK_FAILURE_MARKER` at the start of a line in one of
      :func:`_hook_rendered_text_blocks` — the runtime's own, one and only
      way of saying a decision crashed.
    """
    if "error" in payload:
        return True
    return any(_HOOK_FAILURE_MARKER.search(block) for block in _hook_rendered_text_blocks(payload))


def probe_hook(target: Path, *, host: str = "claude", event: str = "SessionStart") -> ProbeResult:
    """Replay the lifecycle hook and flag anything that looks like the #423 regression.

    The hook (``grimoire.hosts.runtime.main``) always exits 0 by design — the
    verdict lives in the JSON payload, not the process exit code — so this
    probe reads the payload itself (:func:`_hook_reports_failure`) for a
    structured failure signal — never a free substring search over its
    rendered text, which flagged a project's own memory recall as a hook
    failure the moment it happened to contain the word "erreur" (issue #502).
    """
    try:
        proc = subprocess.run(
            # -P : même raison que `_run_grimoire`, le hook rejoué ne doit pas importer le code du projet.
            [sys.executable, "-P", "-m", "grimoire.hosts.runtime", "--host", host, "--event", event, "--project-root", str(target)],
            input="{}",
            cwd=target,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return ProbeResult(ok=False, detail=f"hook non exécutable : {exc}")

    try:
        payload = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        return ProbeResult(ok=False, detail=f"sortie du hook illisible : {proc.stdout!r}")
    if not isinstance(payload, dict):
        return ProbeResult(ok=False, detail=f"sortie du hook inattendue : {payload!r}")

    has_error = _hook_reports_failure(payload)
    ok = proc.returncode == 0 and not has_error
    rendered = json.dumps(payload, ensure_ascii=False)
    detail = "hook rejoué sans erreur" if ok else f"hook en erreur : {rendered[:400]}"
    return ProbeResult(ok=ok, detail=detail, payload=payload)


# ── apply ─────────────────────────────────────────────────────────────────────


@dataclass(slots=True)
class ApplyResult:
    ok: bool
    up_ok: bool
    doctor_failures: tuple[str, ...]
    hook: ProbeResult
    preexisting_failures: tuple[str, ...] = ()
    """Doctor failures already in the ``preview`` baseline — dead references
    (issue #502) and, since issue #510 (point 1), any other check's
    ``"<name>: <detail>"`` signature. Never a reason `ok` is False on their
    own; see :func:`propose_repairs`/:func:`propose_doctor_repairs`."""
    repairs_proposed: int = 0
    host_drift: tuple[str, ...] = ()
    """Host files still missing or stale on disk after ``up`` (D-07, ``host_sync.ok``
    obligatoire) — the probe's verdict, not ``up``'s own claim."""
    failing_checks: tuple[str, ...] = ()
    """Names of the checks that actually caused ``ok`` to be ``False`` —
    ``"up"`` (the upgrade itself failed), ``"hook"`` (the replayed hook
    reported a failure), ``"paths_resolve"``, or any other doctor check name
    with a genuine regression not in the ``preview`` baseline (issue #510,
    point 3 — the report a refused ``apply`` produces names the control at
    fault, never a bare "refused")."""

    @property
    def reason(self) -> str:
        """Pourquoi la mise à niveau est refusée, en une phrase."""
        return " ; ".join(self.doctor_failures) or f"la vérification du hook a échoué : {self.hook.detail}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "reason": "" if self.ok else self.reason,
            "up_ok": self.up_ok,
            "doctor_failures": list(self.doctor_failures),
            "hook": self.hook.to_dict(),
            "preexisting_failures": list(self.preexisting_failures),
            "repairs_proposed": self.repairs_proposed,
            "host_drift": list(self.host_drift),
            "failing_checks": list(self.failing_checks),
        }


def _up_failure(done: subprocess.CompletedProcess[str]) -> str:
    """Ce qui a arrêté ``up`` : ses étapes en échec, lues dans ses données ; à défaut, ce qu'il a dit."""
    try:
        steps = json.loads(done.stdout)["steps"]
        reasons = [str(step["detail"]) for step in steps if step["status"] == "failed"]
    except (ValueError, KeyError, TypeError):
        reasons = []
    return " ; ".join(reasons) or done.stderr.strip() or done.stdout.strip() or f"code de sortie {done.returncode}"


def _host_drift(target: Path) -> tuple[str, ...]:
    """Fichiers hôtes manquants ou périmés (jamais modifiés à la main) des hôtes activés, lus sur le disque.

    Une panne de la sonde est elle-même un écart : inconnu n'est pas OK.
    """
    from grimoire.hosts.detection import enabled_host_ids
    from grimoire.hosts.probe import probe_hosts

    try:
        enabled = tuple(sorted(enabled_host_ids(target), key=lambda h: h.value))
        return probe_hosts(target, enabled).drift if enabled else ()
    except Exception as exc:
        return (f"sonde d'hôtes en échec ({type(exc).__name__}: {exc})",)


def apply_upgrade(target: Path, *, host: str = "claude") -> ApplyResult:
    """``up`` (kit refresh + host sync), then the two mechanical checks the flow's acceptance runs against.

    A dead ``_grimoire/...`` reference (the ``paths_resolve`` doctor check)
    only fails this node when it is a *regression* — absent from the
    ``preview`` baseline (:func:`_read_doctor_baseline`, issue #502, third
    defect). Three real projects had `apply` refuse over references that
    were stale before the upgrade ever touched them, leaving the project
    upgraded but the flow stuck with no path forward. A pre-existing dead
    reference instead becomes a ``"repair"`` proposal
    (:func:`propose_repairs`) — a real defect, just never this node's to fix
    silently, and never automatically.

    Issue #510 (point 1) widened that same softening to every other doctor
    check: on the Forge, `apply` refused over a preexisting
    ``agents_referenced`` FAIL (a managed host projection with no source
    left in any tier) that had nothing to do with the upgrade just run. Any
    check already failing in the ``preview`` baseline
    (:func:`_other_doctor_failure_signatures`) becomes a ``"repair"``
    proposal too (:func:`propose_doctor_repairs`); only a check that started
    failing *since* preview — a genuine regression — still fails this node.
    """
    up_proc = _run_grimoire(["-o", "json", "up", str(target)], cwd=target)
    if up_proc.returncode != 0:
        return ApplyResult(
            ok=False,
            up_ok=False,
            doctor_failures=(_up_failure(up_proc),),
            hook=ProbeResult(ok=False, detail="non exécuté : up a échoué"),
            failing_checks=("up",),
        )

    checks = _doctor_checks(target)

    failures: list[str] = []
    failing_checks: list[str] = []
    preexisting: tuple[str, ...] = ()
    stale_refs: tuple[str, ...] = ()
    stale_other: tuple[str, ...] = ()
    if checks is None:
        failures.append("doctor : sortie JSON illisible")
        failing_checks.append("doctor")
    else:
        baseline = _read_doctor_baseline(target)
        dead_baseline = set(baseline.dead_references)
        current_refs = _dead_reference_strings(target)
        new_refs = [r for r in current_refs if r not in dead_baseline]
        stale_refs = tuple(r for r in current_refs if r in dead_baseline)

        other_baseline = set(baseline.other_failures)
        current_other = _other_doctor_failure_signatures(checks)
        new_other = [s for s in current_other if s not in other_baseline]
        stale_other = tuple(s for s in current_other if s in other_baseline)

        for check in checks:
            if not isinstance(check, dict) or check.get("passed", True):
                continue
            name = check.get("name")
            if name == "paths_resolve":
                if new_refs:
                    shown = ", ".join(new_refs[:3])
                    more = f" (+{len(new_refs) - 3})" if len(new_refs) > 3 else ""
                    failures.append(f"{len(new_refs)} chemin(s) du kit cité(s) mais absent(s), nouveau(x) : {shown}{more}")
                    failing_checks.append(name)
                continue
            signature = f"{name}: {check.get('detail') or ''}"
            if signature in new_other:
                failures.append(str(check.get("detail") or name))
                failing_checks.append(str(name))
        preexisting = stale_refs + stale_other

    repairs_proposed = 0
    if preexisting:
        repairs_proposed = len(propose_repairs(target, stale_refs))
        repairs_proposed += len(propose_doctor_repairs(target, stale_other))

    hook = probe_hook(target, host=host)
    if not hook.ok:
        failing_checks.append("hook")
    host_drift = _host_drift(target)
    if host_drift:
        failures.append(f"surfaces hôtes absentes ou périmées après `up` : {', '.join(host_drift[:5])}")
        failing_checks.append("host_sync")
    return ApplyResult(
        ok=not failures and hook.ok,
        up_ok=True,
        doctor_failures=tuple(failures),
        hook=hook,
        preexisting_failures=preexisting,
        repairs_proposed=repairs_proposed,
        host_drift=host_drift,
        failing_checks=tuple(failing_checks),
    )


def write_apply_failure_report(
    target: Path, apply_detail: dict[str, Any], *, backup_path: str | None,
) -> Path:
    """Persist ``_grimoire-output/upgrade/<date>/report.md`` when the ``apply`` node refuses (issue #510, point 3).

    Before this, a refused ``apply`` left the flow "mis à niveau mais en
    échec" with no report at all — ``verify`` is the only node that ever
    wrote ``report.md``, and it never runs once ``apply`` has refused. The
    file's very first line is the exact wording a host UI shows verbatim:
    "Mis à niveau, flow en échec sur <contrôle>" — never a bare "refused",
    which used to leave a project's real state (`up` had already run)
    unreported.

    Takes a plain ``dict`` (:meth:`ApplyResult.to_dict`'s shape) rather than
    an :class:`ApplyResult` — the caller (``cli.cmd_upgrade_flow``) already
    has the node's output in that shape, from the same envelope it submits
    to the flow engine, and this avoids a second, divergent reconstruction.
    """
    failing = apply_detail.get("failing_checks") or []
    control = ", ".join(str(f) for f in failing) or "apply"
    hook_detail = ""
    hook = apply_detail.get("hook")
    if isinstance(hook, dict):
        hook_detail = str(hook.get("detail") or "")
    report = run_output_dir(target) / "report.md"
    report.write_text(
        f"Mis à niveau, flow en échec sur {control}.\n\n"
        f"Généré le {datetime.now(UTC).isoformat()} par `grimoire upgrade-flow`.\n\n"
        f"- up exécuté : {'oui' if apply_detail.get('up_ok') else 'non'}\n"
        f"- défauts : {', '.join(str(f) for f in apply_detail.get('doctor_failures') or []) or 'aucun'}\n"
        f"- hook : {hook_detail or 'non exécuté'}\n"
        f"- sauvegarde : {backup_path or 'indisponible'}\n",
        encoding="utf-8",
    )
    return report


# ── orphans ───────────────────────────────────────────────────────────────────


@dataclass(slots=True)
class OrphanAgent:
    name: str
    paths: tuple[Path, ...]

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "paths": [str(p) for p in self.paths]}


@dataclass(slots=True)
class OrphanReport:
    orphans: list[OrphanAgent] = field(default_factory=list)
    #: Fichiers du tier kit que le projet a ajoutés (ou modifiés, dans un sous-dossier retiré du kit) :
    #: laissés en place, jamais archivés, mais signalés.
    kept: list[Path] = field(default_factory=list)

    @property
    def names(self) -> list[str]:
        return [o.name for o in self.orphans]

    def to_dict(self) -> dict[str, Any]:
        return {"orphans": [o.to_dict() for o in self.orphans], "kept": [str(p) for p in self.kept]}


def find_deleted(target: Path, *, known: Collection[str] = ()) -> OrphanReport:
    """Les copies posées chez les assistants pour des agents qui n'existent plus dans aucun tier (issue #510).

    ``host sync`` n'écrit que les agents du moment : la copie d'un agent disparu n'est plus jamais revue, et ``doctor``
    la signale sans fin. Un agent que ``agents.custom_agents`` demande de garder n'en est pas un. *known* : des noms
    dont la source est ailleurs que dans les tiers.
    """
    from grimoire.core import layout
    from grimoire.core.integrity import host_copies

    alive = {*layout.installed_agents(target), *_declared_agents(target), *known}
    copies = sorted(host_copies(target).items())
    return OrphanReport(orphans=[OrphanAgent(name=name, paths=paths) for name, paths in copies if name not in alive])


def _declared_agents(target: Path) -> set[str]:
    """Les agents que ``project-context.yaml`` demande de garder."""
    from grimoire.cli.cmd_up import _load_config_quiet

    cfg = _load_config_quiet(target)
    return set(cfg.agents.custom_agents) if cfg is not None else set()


def find_orphans(target: Path) -> OrphanReport:
    """Ce que le kit a posé ici autrefois et ne livre plus (issue #490) : ``grimoire up`` ne l'élague jamais.

    Un agent n'est rangé que si tout ceci est vrai ; dans le doute, il reste installé :

    - son fichier est dans le tier kit (:func:`~grimoire.core.layout.kit_dir`). Les overrides et l'ancien tier
      custom sont au projet, déclarés ou non : trois projets réels y avaient des agents vivants (2026-09-14) ;
    - :func:`~grimoire.cli.cmd_up.fresh_kit_agent_roster`, le même calcul que ``up``, ne le réécrirait pas ;
    - ``agents.custom_agents`` de ``project-context.yaml`` ne demande pas de le garder ;
    - c'est bien un agent livré par une version du kit (:func:`~grimoire.core.kit_hashes.is_kit_agent`).
      Sinon une personne l'a écrit et s'est trompée de dossier : il marche là où il est, et figure dans ``kept``.

    Ses copies par hôte (``.claude/agents/<nom>.md``…) partent avec lui. L'autre forme (issue #510) est une copie
    marquée « gérée » dont la source a disparu de tous les tiers : voir :func:`find_deleted`.
    """
    from grimoire.cli.cmd_up import fresh_kit_agent_roster
    from grimoire.core import layout
    from grimoire.core.integrity import host_copies
    from grimoire.core.kit_hashes import is_kit_agent, shipped_by_kit

    roster = fresh_kit_agent_roster(target)
    copies = host_copies(target)
    installed = layout.installed_agents(target)
    declared = _declared_agents(target)

    report = OrphanReport()
    for name in sorted(installed):
        if name in roster or name in declared:
            continue
        _, primary_path = installed[name]
        if not primary_path.is_relative_to(layout.kit_dir(target)):
            # Lives in a tier the project owns — overrides, the legacy
            # custom tier, or any other legacy agent directory. Never ours
            # to archive, whether or not it is declared under
            # `agents.custom_agents`: only the kit tier ever produces
            # orphans, by construction.
            continue
        if not is_kit_agent(primary_path):
            report.kept.append(primary_path)
            continue
        report.orphans.append(OrphanAgent(name=name, paths=(primary_path, *copies.get(name, ()))))

    # Sous-dossiers que le kit ne livre plus : copiés par une version précédente, jamais
    # élagués par `up`. Seul le tier kit est candidat, comme pour les agents.
    for subdir in layout.RETIRED_KIT_SUBDIRS:
        # Seul ce qu'une version du kit a livré, inchangé (empreinte du catalogue), est archivé ;
        # un fichier modifié ou ajouté par le projet reste en place et est signalé.
        files = sorted(p for p in (layout.kit_dir(target) / subdir).rglob("*") if p.is_file())
        shipped = [p for p in files if shipped_by_kit(p) is not None]
        report.kept.extend(p for p in files if p not in shipped)
        if shipped:
            report.orphans.append(OrphanAgent(name=f"{layout.KIT_DIR}/{subdir}", paths=tuple(shipped)))
    for name in layout.RETIRED_KIT_FILES:
        if shipped_by_kit(path := layout.kit_dir(target) / name) is not None:
            report.orphans.append(OrphanAgent(name=f"{layout.KIT_DIR}/{name}", paths=(path,)))

    report.orphans.extend(_left_behind(target))
    report.orphans.extend(find_deleted(target, known=roster).orphans)
    # Un dossier lié peut servir à d'autres projets : ce qui vit hors de celui-ci n'est pas à ranger.
    home = target.resolve()
    report.orphans = [old for old in report.orphans if all(path.resolve().is_relative_to(home) for path in old.paths)]
    return report


def _left_behind(target: Path) -> list[OrphanAgent]:
    """Ce qu'une ancienne version a laissé là où seul ``up`` écrit : livré tel quel, et qu'il n'y remettrait plus.

    Un fichier que cite un fichier du projet reste en place : le ranger ferait un lien mort. Les scripts de mémoire
    s'importent entre eux : dès qu'un seul est cité ou modifié, ils restent tous.
    """
    from grimoire.cli.cmd_up import kit_refresh_plan
    from grimoire.core import layout
    from grimoire.core.citations import cited_by_the_project
    from grimoire.core.kit_hashes import shipped_by_kit

    present = [
        path for name in layout.REFRESHED_KIT_SUBDIRS
        for path in sorted((layout.kit_dir(target) / name).rglob("*")) if path.is_file()
    ]
    found = [path for path in present if shipped_by_kit(path) is not None]
    delivered = set(kit_refresh_plan(target).written_among(found, root=target))
    old = {path.relative_to(target).as_posix(): path for path in found if path not in delivered}
    kept = cited_by_the_project(target, old)
    kept |= {path.relative_to(target).as_posix() for path in present if path.suffix == ".py" and path not in found}
    scripts = f"{layout.KIT_DIR}/{layout.MEMORY_CODE_SUBDIR}/"
    if any(name.startswith(scripts) for name in kept):
        kept |= {name for name in old if name.startswith(scripts)}
    return [OrphanAgent(name=name, paths=(path,)) for name, path in old.items() if name not in kept]


def _free_path(path: Path) -> Path:
    """*path*, ou le premier nom libre après lui : ranger deux fois le même jour ne remplace jamais une version."""
    numbered = (path.with_name(f"{path.stem}-{n}{path.suffix}") for n in itertools.count(2))
    return next(name for name in itertools.chain((path,), numbered) if not name.exists())


_TAKE_BACK = (
    "Pour reprendre un agent : copie son fichier de\n"
    "`_grimoire/kit/agents/` dans `_grimoire/overrides/agents/`, puis lance `grimoire up`."
)


def archive_orphans(target: Path, report: OrphanReport, *, why: str = "", take_back: str = _TAKE_BACK) -> list[str]:
    """Move every orphan's files under ``_archive/<date>-pre-<version>/orphans/`` — never delete.

    Idempotent: a path already moved (a second run over the same report, or
    a report recomputed after a partial failure) is skipped rather than
    raising on an already-missing source.

    *why* : ce qui a fait partir ces fichiers, quand ce n'est pas une nouvelle version du kit ; *take_back* : comment
    en reprendre un.
    """
    dest_root = archive_root(target) / "orphans"
    moved: list[str] = []
    for orphan in report.orphans:
        for path in orphan.paths:
            if not path.exists():
                continue
            rel = path.relative_to(target)
            dest = _free_path(dest_root / rel)
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.move(str(path), str(dest))
            except OSError:
                dest.unlink(missing_ok=True)  # la copie faite avant l'échec : l'original, lui, est toujours en place
                raise
            moved.append(rel.as_posix())
    if moved:
        readme = dest_root / "README.md"
        already = readme.read_text(encoding="utf-8", errors="replace") if readme.exists() else ""
        names = ", ".join(sorted({o.name for o in report.orphans}))
        event = f"{why or f'Grimoire {_kit_version()} ne livre plus ces fichiers.'} Rangés : {names}."
        notes = (f"# Fichiers rangés le {_today()}\n\nRien n'est supprimé.", event, take_back)
        with readme.open("a", encoding="utf-8") as log:  # chaque rangement s'y ajoute ; le titre et le mode d'emploi, une fois
            log.writelines(f"{note}\n\n" for note in notes if note is event or note not in already)
    return moved


def projected_removals(target: Path) -> list[str]:
    """La liste projetée des retraits que le checkpoint ``destructive`` engage (W2-11), triée, sans doublon.

    Un dossier ou un fichier illisible lève ``OSError`` : la liste serait incomplète.

    ``orphan:<chemin>`` : un fichier que :func:`find_orphans` ferait encore retirer de son emplacement
    installé, relu sur le disque à chaque appel. Ce que :func:`archive_orphans` a rangé dans ``_archive/``
    n'y est pas : rien ne l'y supprime, il n'y a donc rien à décider.

    Le checkpoint lie la décision humaine à l'empreinte de cette liste : un orphelin apparu entre la
    présentation et la décision donne ``plan_drifted``. Limite : la liste dit ce que ce module sait
    retirer ; elle ne couvre aucun retrait qu'un autre outil ferait.
    """
    from grimoire.core import layout
    from grimoire.core.integrity import HOST_AGENT_DIRS

    # ``find_orphans`` passe sous silence ce qu'il ne peut pas lire : on le vérifie d'abord.
    for directory in (
        *layout.agent_dirs(target),
        *(layout.kit_dir(target) / name for name in (*layout.RETIRED_KIT_SUBDIRS, *layout.REFRESHED_KIT_SUBDIRS)),
        *(target / tree for tree, _ in HOST_AGENT_DIRS),
    ):
        for path in files_or_raise(directory):
            if path.is_file():
                path.open("rb").close()
    return sorted({f"orphan:{p.relative_to(target).as_posix()}" for o in find_orphans(target).orphans for p in o.paths})


# ── repair (V1 proposals) ────────────────────────────────────────────────────


def _suggest_repair_substitution(target: Path, dead_target: str) -> str:
    """An evident v3 replacement for a stale ``_grimoire/...`` reference, or ``""``.

    Never a guess: strips a known legacy root
    (:data:`~grimoire.core.layout.LEGACY_KIT_ROOTS` — the very prefixes
    ``grimoire migrate`` already treats as pre-boundary, see
    ``cli/cmd_migrate.py``) from *dead_target* and checks whether the same
    relative path exists in the kit tier today. A reference this cannot
    resolve this way (e.g. an even older, unrecognised root) gets no
    suggested substitution — :func:`propose_repairs` still proposes the
    repair, just without a carrier reason claiming a fix that is not there.
    """
    from grimoire.core import layout

    for legacy_root in layout.LEGACY_KIT_ROOTS:
        prefix = f"{legacy_root}/"
        if not dead_target.startswith(prefix):
            continue
        relative = dead_target[len(prefix):]
        if relative.strip("/") and (layout.kit_dir(target) / relative).exists():  # jamais un préfixe seul
            return f"{layout.KIT_DIR}/{relative}"
    return ""


def propose_repairs(target: Path, stale_refs: Iterable[str]) -> list[Any]:
    """One ``"repair"`` proposal per pre-existing dead path reference (issue #502).

    *stale_refs* are :func:`_dead_reference_strings`-shaped
    (``"<source>:<line> → <target>"``) references :func:`apply_upgrade`
    found in the ``preview`` baseline too — real defects, present before the
    upgrade touched anything, that this flow never fixes on its own
    initiative. Names an evident v3 substitution
    (:func:`_suggest_repair_substitution`) when one exists; otherwise says so
    plainly and leaves the fix to a human. :func:`grimoire.proposals.
    accept_proposal` is the only door that ever edits the citing file, and
    only when a substitution was actually named.
    """
    from grimoire.proposals import create_manual_proposal

    proposals = []
    for ref in stale_refs:
        source, _, rest = ref.partition(":")
        line, _, dead_target = rest.partition(" → ")
        substitution = _suggest_repair_substitution(target, dead_target)
        carrier_reason = (
            f"substitution évidente : {dead_target} -> {substitution}"
            if substitution
            else f"pas de remplacement évident pour {dead_target} — revue humaine"
        )
        slug_hint = re.sub(r"[^a-z0-9]+", "-", f"{source}-{line}-{dead_target}".lower()).strip("-")
        proposals.append(
            create_manual_proposal(
                target,
                slug=f"repair-{slug_hint}",
                specialty=f"référence périmée : {source}:{line} → {dead_target}",
                artifact_type="repair",
                carrier_reason=carrier_reason,
                artifact_ref=ref,
                category="dead-reference",
            )
        )
    return proposals


def propose_doctor_repairs(target: Path, stale_failures: Iterable[str]) -> list[Any]:
    """One ``"repair"`` proposal per pre-existing ``grimoire doctor`` check failure (issue #510, point 1).

    *stale_failures* are :func:`_other_doctor_failure_signatures`-shaped
    (``"<name>: <detail>"``) signatures :func:`apply_upgrade` found in the
    ``preview`` baseline too — real defects, present before the upgrade
    touched anything, that this flow never fixes on its own initiative.
    Unlike :func:`propose_repairs` (dead ``_grimoire/...`` references, which
    can name an evident substitution), a doctor check failure is always left
    to a human: naming the control and its detail is the whole proposal.
    """
    from grimoire.proposals import create_manual_proposal

    proposals = []
    for signature in stale_failures:
        name, _, detail = signature.partition(": ")
        slug_hint = re.sub(r"[^a-z0-9]+", "-", signature.lower()).strip("-")[:80]
        proposals.append(
            create_manual_proposal(
                target,
                slug=f"repair-doctor-{name}-{slug_hint}",
                specialty=f"contrôle doctor préexistant : {name}",
                artifact_type="repair",
                carrier_reason=f"{detail or name} — revue humaine",
                artifact_ref=signature,
                category="doctor-preexisting",
            )
        )
    return proposals


# ── overrides (V1 proposals) ─────────────────────────────────────────────────


def propose_override_migrations(target: Path) -> list[Any]:
    """One ``"override-migration"`` proposal per convertible **full** override (issues #490, #510 point 6).

    Convertibility is a question for `convert_override`'s own dry run — has
    the override's body already stopped matching the kit's? — never for
    `project_override_drift`'s ``status`` (has the *kit file* moved since
    the override was taken?). Those two questions used to be conflated: a
    full override the kit has not changed since (``status == "fresh"``) was
    skipped outright, on the theory that "fresh" meant "nothing to do" — but
    a full override's body is a literal copy of the kit's at write time, so
    "the kit hasn't moved" is exactly the shape most likely to still be a
    byte-for-byte copy today, i.e. the easiest one to convert. A real
    homelab project had seven such overrides, each carrying only a
    ``context:`` customisation, and never received a single proposal for
    any of them.

    A **partial** override (``extends: kit``) is skipped unconditionally,
    whatever its drift status: it is already the converted shape, nothing
    to propose. Every full override, by contrast, gets a dry-run
    ``convert_override`` regardless of ``status`` — it refuses (naming the
    diverging lines) exactly when the body has genuinely drifted from the
    kit's, and that refusal *is* "revue nécessaire, diff joint" here, never
    re-derived. That refusal is worth a proposal only when the kit's
    agent has moved since the copy was taken: a copy the person rewrote while
    the kit's stayed put is their own agent, with nothing to review.
    """
    from grimoire.core.override_drift import OverrideConversionRefusedError, convert_override, project_override_drift
    from grimoire.proposals import create_manual_proposal

    proposals = []
    for drift in project_override_drift(target):
        if drift.override_kind == "partial":
            continue
        try:
            convert_override(target, drift.name, dry_run=True)
            carrier_reason = (
                "conversion sûre : le corps de l'override est identique à celui du kit — "
                f"`grimoire agent override convert {drift.name}` suffit"
            )
        except OverrideConversionRefusedError as exc:
            if drift.status == "fresh":
                continue  # une proposition d'avant se ferme seule : `nothing_to_review`
            carrier_reason = f"{'réglages à toi' if exc.same_text else 'revue nécessaire'} : {exc}"
        except FileNotFoundError:
            continue
        proposals.append(
            create_manual_proposal(
                target,
                slug=f"override-migration-{drift.name}",
                specialty=f"override en dérive : {drift.name}",
                artifact_type="override-migration",
                target_agent=drift.name,
                carrier_reason=carrier_reason,
                category="override-drift",
            )
        )
    return proposals


# ── memory (V1 proposals) ─────────────────────────────────────────────────────

_EMPTY_WORDS = frozenset({
    "les", "des", "une", "sur", "par", "que", "qui", "pas", "est", "aux", "son", "ses", "pour", "dans", "avec", "sans",
    "avant", "apres", "quand", "and", "the", "for", "with", "when",
    # Dans un projet, tout parle de cela : ces mots ne disent pas quel agent.
    "agent", "agents", "projet", "projets", "project", "note", "notes", "tache", "taches", "travail", "fichier", "fichiers",
})


def _words(text: str) -> set[str]:
    """Whole words of three letters or more, accents dropped, minus the ones every sentence has."""
    plain = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode("ascii")
    return set(re.findall(r"[a-z0-9]{3,}", plain)) - _EMPTY_WORDS


def _carrier_for_words(project_root: Path, agents: list[Any], words: set[str], *, exclude: str = "") -> str:
    """The agent *words* name, else the only one whose employment sentence holds one of them, else ``""``."""
    from grimoire.hosts.collect import employment_of

    if not words:
        return ""
    named = [agent.name for agent in agents if agent.name != exclude and words == _words(agent.name)]
    if len(named) == 1:
        return str(named[0])
    found = [
        agent.name
        for agent in agents
        if agent.name != exclude
        and words & _words(employment_of(project_root, agent))
    ]
    return found[0] if len(found) == 1 else ""


def _referenced_memory_paths(agents: list[Any]) -> set[str]:
    """Every path named in any collected agent's own ``context:`` (:attr:`AgentSpec.context`, already resolved and verified to exist)."""
    referenced: set[str] = set()
    for agent in agents:
        referenced.update(str(entry) for entry in getattr(agent, "context", ()))
    return referenced


def propose_memory_links(target: Path) -> list[Any]:
    """One ``"memory-link"`` proposal per unreferenced memory fiche that has an obvious carrier (issue #490).

    No obvious carrier, no proposal: there would be nothing to accept, and an
    unreferenced fiche is not a defect — every new project has three of them.

    Scope matches the migration report's own list: ``agent-learnings/*.md``,
    ``decisions-log.md``, ``failure-museum.md``, ``network-topology.md`` —
    the fiches an agent's ``context:`` is meant to name. A fiche's path
    counts as referenced the moment *any* agent's effective ``context:``
    names it; nothing here ever edits a fiche's content, only proposes a
    frontmatter addition elsewhere (:func:`grimoire.proposals.
    accept_proposal` is the only writer, on a human's explicit accept).
    """
    from grimoire.hosts.collect import collect_agents
    from grimoire.proposals import create_manual_proposal

    mem_dir = target / "_grimoire" / "_memory"
    if not mem_dir.is_dir():
        return []

    candidates: list[Path] = []
    learnings = mem_dir / "agent-learnings"
    if learnings.is_dir():
        candidates.extend(sorted(learnings.rglob("*.md")))
    for name in ("decisions-log.md", "failure-museum.md", "network-topology.md"):
        p = mem_dir / name
        if p.is_file():
            candidates.append(p)

    try:
        agents = list(collect_agents(target))
    except Exception:
        agents = []
    referenced = _referenced_memory_paths(agents)

    entry_name = ""
    try:
        from grimoire.hosts.collect import entry_agent_name

        entry_name = entry_agent_name(target)
    except Exception:
        entry_name = ""

    proposals = []
    for fiche in candidates:
        mem_rel = fiche.relative_to(mem_dir).as_posix()
        full_rel = fiche.relative_to(target).as_posix()
        if mem_rel in referenced or full_rel in referenced:
            continue
        carrier = _carrier_for_words(target, agents, _words(fiche.stem), exclude=entry_name)
        if not carrier:
            continue
        proposals.append(
            create_manual_proposal(
                target,
                slug=f"memory-link-{re.sub(r'[^a-z0-9]+', '-', mem_rel.lower()).strip('-')}",
                specialty=f"fiche mémoire non raccordée : {mem_rel}",
                artifact_type="memory-link",
                target_agent=carrier,
                carrier_reason=f"porteur par mot entier : {carrier}",
                # Project-root-relative, like every real agent's `context:` entry
                # (e.g. `_grimoire/_memory/notes-securite.md`) — `mem_rel` above is
                # only for the human-readable slug/specialty, never for the value
                # `accept_proposal` writes into an agent's frontmatter, which
                # `collect_agents` validates against `project_root / c`.
                artifact_ref=full_rel,
                category="memory-unlinked",
            )
        )
    return proposals


# ── needs / hosts (V0 + V1 proposal) ─────────────────────────────────────────


def propose_needs_hosts(target: Path) -> list[Any]:
    """Propose to declare the assistants found on disk when the project names none (issue #490).

    A command nobody declared is not proposed: the kit never invents one, so
    there would be nothing to accept. `grimoire needs` lists them, and the
    check that needs one says which.
    """
    from grimoire.core.config import GrimoireConfig
    from grimoire.core.exceptions import GrimoireConfigError
    from grimoire.hosts.detection import detect_enabled_hosts
    from grimoire.proposals import create_manual_proposal

    proposals = []
    try:
        cfg: GrimoireConfig | None = GrimoireConfig.from_yaml(target / "project-context.yaml")
    except (GrimoireConfigError, OSError):
        cfg = None
    if cfg is None or cfg.hosts.enabled is None:
        detected = detect_enabled_hosts(target)
        proposals.append(
            create_manual_proposal(
                target,
                slug="hosts-declare-enabled",
                specialty="hosts.enabled non déclaré",
                artifact_type="needs-hosts",
                carrier_reason=f"déclarer hosts.enabled: [{', '.join(detected)}] (détecté sur le disque)",
                artifact_ref=",".join(detected),
                category="hosts-undeclared",
            )
        )
    return proposals


# ── verify ────────────────────────────────────────────────────────────────────


@dataclass(slots=True)
class VerifyResult:
    ok: bool
    unexpected_diffs: tuple[str, ...]
    expected_diffs: tuple[str, ...]
    missing: tuple[str, ...]
    report_path: Path
    #: Live session state rewritten since ``backup`` (issue #691) — reported, never refused.
    live_diffs: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "unexpected_diffs": list(self.unexpected_diffs),
            "expected_diffs": list(self.expected_diffs),
            "missing": list(self.missing),
            "live_diffs": list(self.live_diffs),
            "report_path": str(self.report_path),
        }

    def summary(self) -> str:
        """``écarts=[…] manquants=[…] vivants=[…]`` — each bucket named, so a refusal is never read as *missing* files."""
        return (
            f"écarts={list(self.unexpected_diffs)} manquants={list(self.missing)}"
            f" vivants={list(self.live_diffs)}"
        )


def verify_upgrade(target: Path, manifest: Path, *, extra_expected: frozenset[str] = frozenset()) -> VerifyResult:
    """Re-compare the pre-upgrade memory manifest; only :data:`EXPECTED_MEMORY_DIFFS` may differ.

    Live session state (:func:`is_live_memory_path`, issue #691) that changed
    since ``backup`` is listed in ``live_diffs`` and does not refuse: a host
    session writing its memory during the upgrade is legitimate, and ``up``
    never writes those files. A live file that is now *empty* while the
    manifest recorded content is a truncation, not a session write — it stays
    an unexpected diff.

    Raises :class:`GrimoireRuntimeError` if *manifest* itself is unreadable —
    a missing manifest means ``backup`` never ran, which is a refusal this
    node makes loudly, not a silent "nothing to verify".
    """
    if not manifest.is_file():
        raise GrimoireRuntimeError(f"manifeste introuvable : {manifest} — le nœud backup a-t-il tourné ?")

    expected = EXPECTED_MEMORY_DIFFS | extra_expected
    unexpected: list[str] = []
    expected_hit: list[str] = []
    missing: list[str] = []
    live: list[str] = []
    for line in manifest.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, _, rel = line.partition("  ")
        path = target / rel
        if not path.is_file():
            missing.append(rel)
            continue
        current = _sha256(path)
        if current == digest:
            continue
        if rel in expected:
            expected_hit.append(rel)
        elif is_live_memory_path(rel) and not (current == _EMPTY_SHA256 and digest != _EMPTY_SHA256):
            live.append(rel)
        else:
            unexpected.append(rel)

    report = run_output_dir(target) / "report.md"
    ok = not unexpected and not missing
    report.write_text(
        "# Rapport de mise à niveau\n\n"
        f"Généré le {datetime.now(UTC).isoformat()} par `grimoire upgrade-flow`.\n\n"
        f"Verdict : {'OK' if ok else 'ANOMALIE'}\n\n"
        f"- écarts attendus (ex. `_memory/config.yaml`) : {', '.join(expected_hit) or 'aucun'}\n"
        f"- écarts inattendus : {', '.join(unexpected) or 'aucun'}\n"
        f"- fichiers manquants : {', '.join(missing) or 'aucun'}\n"
        f"- état vivant réécrit par une session (toléré) : {', '.join(live) or 'aucun'}\n",
        encoding="utf-8",
    )
    return VerifyResult(
        ok=ok,
        unexpected_diffs=tuple(unexpected),
        expected_diffs=tuple(expected_hit),
        missing=tuple(missing),
        report_path=report,
        live_diffs=tuple(live),
    )
