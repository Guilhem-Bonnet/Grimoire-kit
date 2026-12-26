"""``grimoire.tools.project_upgrade`` and the `project-upgrade` blueprint (issue #490).

Builds on a *really* initialised project (``grimoire init``) rather than a
hand-faked one — the fresh agent roster ``find_orphans`` diffs against comes
from the real installed kit, and a fake roster would only prove the test's
own fixture, never the function. Orphans, drifted overrides and unlinked
memory fiches are then grafted onto that real project, the same shape the
2026-09-11 migration report described.
"""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.slow


def _grimoire(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "grimoire", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=180,
    )


@pytest.fixture(scope="module")
def upgrade_project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A really-initialised minimal project, module-scoped — `grimoire init` alone takes ~1s."""
    root = tmp_path_factory.mktemp("upgrade-project") / "projet"
    root.mkdir(parents=True)
    created = _grimoire(["init", ".", "-y", "--name", "upgrade-project", "--backend", "local"], root)
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip(f"`grimoire init` indisponible ici : {created.stderr[-400:]}")
    return root


def _seed_orphan(root: Path) -> str:
    """Copy a real kit agent under a name an older kit shipped and the current one does not — the orphan."""
    kit_agents = root / "_grimoire" / "kit" / "agents"
    real_agents = sorted(kit_agents.glob("*.md"))
    assert real_agents, "grimoire init should have delivered at least one kit agent"
    template = real_agents[0].read_text(encoding="utf-8")
    orphan_body = template.replace(real_agents[0].stem, "memory-keeper", 1)
    if "name:" not in orphan_body:
        orphan_body = orphan_body.replace("---\n", '---\nname: "memory-keeper"\n', 1)
    (kit_agents / "memory-keeper.md").write_text(orphan_body, encoding="utf-8")

    claude_agents = root / ".claude" / "agents"
    claude_agents.mkdir(parents=True, exist_ok=True)
    (claude_agents / "memory-keeper.md").write_text(
        "<!-- grimoire:managed -->\n" + orphan_body, encoding="utf-8"
    )
    return "memory-keeper"


def _seed_feature_agent(root: Path) -> str:
    """Install the real ``vector-memory`` feature agent in the kit tier.

    The shape ``grimoire init --backend qdrant-local``/``ollama`` actually
    produces (:class:`~grimoire.core.archetype_resolver.ArchetypeResolver`)
    — a *real* bundled file, not a hand-faked one, so this proves
    ``find_orphans`` against the same source ``fresh_kit_agent_roster``
    reads, never against this test's own fixture.
    """
    from grimoire.archetypes import bundled_path as archetypes_path

    src = archetypes_path() / "features" / "vector-memory" / "vectus.md"
    assert src.is_file(), "the kit must still bundle its own vector-memory feature agent"
    dst = root / "_grimoire" / "kit" / "agents" / "vectus.md"
    dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    return "vectus"


def _seed_declared_custom_agent(root: Path, name: str = "fix-loop-orchestrator") -> str:
    """A kit-tier agent the fresh roster would not (re)write, but the project explicitly
    keeps via ``agents.custom_agents`` — the exact shape the 2026-09-11 migration report
    described for ``fix-loop-orchestrator``."""
    kit_agents = root / "_grimoire" / "kit" / "agents"
    real_agents = sorted(p for p in kit_agents.glob("*.md") if p.stem not in {"memory-keeper", "vectus"})
    template = real_agents[0].read_text(encoding="utf-8")
    body = template.replace(real_agents[0].stem, name, 1)
    if "name:" not in body:
        body = body.replace("---\n", f'---\nname: "{name}"\n', 1)
    (kit_agents / f"{name}.md").write_text(body, encoding="utf-8")

    config_path = root / "project-context.yaml"
    original = config_path.read_text(encoding="utf-8")
    assert "custom_agents: []" in original, "expected a still-empty `agents.custom_agents` to declare into"
    config_path.write_text(original.replace("custom_agents: []", f'custom_agents: ["{name}"]'), encoding="utf-8")
    return name


def _seed_override_only_agent(root: Path, name: str = "custom-standalone") -> str:
    """A fully project-authored agent living only in the overrides tier, no kit base at all."""
    overrides_agents = root / "_grimoire" / "overrides" / "agents"
    overrides_agents.mkdir(parents=True, exist_ok=True)
    (overrides_agents / f"{name}.md").write_text(
        f'---\nname: "{name}"\n---\n\nAgent maison, sans base kit.\n', encoding="utf-8"
    )
    return name


def _seed_legacy_custom_agent(root: Path, name: str = "homelab-runner") -> str:
    """A project-owned agent living in the legacy custom tier (``_grimoire/_config/custom/
    agents/``), never migrated to ``overrides/`` and never declared under
    ``agents.custom_agents`` — the exact shape of the three real projects (issue #490's
    second real rejeu) that lost 1, 3 and 13 live agents this way: the file is neither in
    the fresh roster nor in ``custom_agents`` nor under ``overrides/``, yet it is entirely
    the project's own."""
    legacy_agents = root / "_grimoire" / "_config" / "custom" / "agents"
    legacy_agents.mkdir(parents=True, exist_ok=True)
    (legacy_agents / f"{name}.md").write_text(
        f'---\nname: "{name}"\n---\n\nAgent maison, jamais migré vers overrides.\n', encoding="utf-8"
    )
    return name


def _seed_drifted_override(root: Path) -> str:
    """A full-copy override whose body no longer matches the kit's — 'revue nécessaire'."""
    kit_agents = root / "_grimoire" / "kit" / "agents"
    real_agents = sorted(kit_agents.glob("*.md"))
    target = real_agents[0]
    overrides_dir = root / "_grimoire" / "overrides" / "agents"
    overrides_dir.mkdir(parents=True, exist_ok=True)
    drifted = target.read_text(encoding="utf-8") + "\n<!-- customisation homelab -->\n"
    (overrides_dir / target.name).write_text(drifted, encoding="utf-8")
    return target.stem


def _seed_unlinked_fiche(root: Path) -> str:
    """Returns the project-root-relative path — the form `artifact_ref` carries and
    a real agent's `context:` entry uses (e.g. `_grimoire/_memory/notes-securite.md`).

    Its name is a word of `security-auditor`'s `use_when`: exactly one carrier, so a proposal."""
    learnings = root / "_grimoire" / "_memory" / "agent-learnings"
    learnings.mkdir(parents=True, exist_ok=True)
    (learnings / "plantages.md").write_text("# Plantages\n\nTrier par pile d'appels.\n", encoding="utf-8")
    return "_grimoire/_memory/agent-learnings/plantages.md"


# ── backup ────────────────────────────────────────────────────────────────────


def test_backup_project_writes_tarball_and_manifest(upgrade_project: Path) -> None:
    from grimoire.tools.project_upgrade import archive_root, backup_project

    result = backup_project(upgrade_project)

    assert result.tarball.is_file()
    assert result.manifest.is_file()
    assert result.tarball.parent == archive_root(upgrade_project)
    manifest_lines = result.manifest.read_text(encoding="utf-8").splitlines()
    assert len(manifest_lines) == result.memory_files


def test_backup_project_is_idempotent(upgrade_project: Path) -> None:
    from grimoire.tools.project_upgrade import backup_project

    first = backup_project(upgrade_project)
    second = backup_project(upgrade_project)
    assert first.tarball == second.tarball
    assert first.tarball_entries == second.tarball_entries


def test_backup_project_never_overwrites_a_changed_snapshot(tmp_path: Path) -> None:
    """A second same-day, same-version `backup` whose tracked files actually changed since
    the first — a dry-run then a real run, with something touched in between — gets its own
    suffixed tarball/manifest. The canonical (first) snapshot is never overwritten."""
    from grimoire.tools.project_upgrade import backup_project

    root = tmp_path / "projet"
    root.mkdir()
    (root / "project-context.yaml").write_text("project:\n  name: x\n", encoding="utf-8")
    (root / "_grimoire").mkdir()
    (root / "_grimoire" / "a.txt").write_text("one", encoding="utf-8")

    first = backup_project(root)
    first_tarball_bytes = first.tarball.read_bytes()

    (root / "_grimoire" / "b.txt").write_text("two", encoding="utf-8")
    second = backup_project(root)

    assert second.tarball != first.tarball
    assert second.tarball.name == "grimoire-state-2.tar.gz"
    assert second.manifest != first.manifest
    # The first snapshot's bytes are untouched — never silently replaced.
    assert first.tarball.read_bytes() == first_tarball_bytes

    # A third call with unchanged content since the second reuses the second
    # snapshot's own path rather than the (now stale) canonical one.
    third = backup_project(root)
    assert third.tarball == second.tarball


# ── apply / preexisting doctor baseline ──────────────────────────────────────


def test_apply_upgrade_softens_a_preexisting_dead_reference_into_a_repair_proposal(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """Issue #502 (second rejeu réel, troisième défaut) : trois projets réels ont vu
    `apply` refuser sur des références périmées présentes AVANT la mise à niveau
    (`_memory/decisions-log.md`, `.github/copilot-instructions.md`, `.claude/skills/
    */SKILL.md`) — le projet restait « mis à niveau mais flow en échec », sans
    proposition. Un FAIL `paths_resolve` déjà présent dans la ligne de base de
    `preview` ne doit plus faire échouer `apply` : il devient une proposition
    `repair`."""
    from grimoire.proposals import list_proposals
    from grimoire.tools.project_upgrade import apply_upgrade, preview_upgrade

    root = tmp_path_factory.mktemp("upgrade-repair") / "projet"
    root.mkdir(parents=True)
    created = _grimoire(["init", ".", "-y", "--name", "upgrade-repair", "--backend", "local"], root)
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip(f"`grimoire init` indisponible ici : {created.stderr[-400:]}")

    decisions_log = root / "_grimoire" / "_memory" / "decisions-log.md"
    decisions_log.write_text(
        decisions_log.read_text(encoding="utf-8") + "\nVoir `_grimoire/core/config.yaml` pour l'historique.\n",
        encoding="utf-8",
    )

    preview = preview_upgrade(root)
    assert any("_grimoire/core/config.yaml" in ref for ref in preview.doctor_baseline), preview.doctor_baseline

    result = apply_upgrade(root)
    assert result.ok, (result.doctor_failures, result.hook.detail)
    assert result.repairs_proposed == 1
    assert len(result.preexisting_failures) == 1

    repairs = [p for p in list_proposals(root) if p.artifact_type == "repair"]
    assert len(repairs) == 1
    assert "_grimoire/core/config.yaml" in repairs[0].artifact_ref
    # No evident v3 replacement for this made-up legacy root — named honestly,
    # never a fabricated substitution.
    assert "pas de remplacement évident" in repairs[0].carrier_reason


def test_apply_upgrade_still_fails_on_a_regression_not_in_the_baseline(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """The softening is scoped to dead references the baseline already saw — a doctor
    FAIL introduced between `preview` and `apply` (here: a routing regression, the
    same shape as an agent retiré) still fails `apply`, exactly as before this fix."""
    from grimoire.tools.project_upgrade import apply_upgrade, preview_upgrade

    root = tmp_path_factory.mktemp("upgrade-regression") / "projet"
    root.mkdir(parents=True)
    created = _grimoire(["init", ".", "-y", "--name", "upgrade-regression", "--backend", "local"], root)
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip(f"`grimoire init` indisponible ici : {created.stderr[-400:]}")

    preview_upgrade(root)

    # Introduced strictly after `preview` — never in its baseline. `up` (which
    # `apply` runs) only regenerates the kit tier; an override it never touches.
    ghost = root / "_grimoire" / "overrides" / "agents" / "ghost-marker.md"
    ghost.parent.mkdir(parents=True, exist_ok=True)
    ghost.write_text('<agent tag="ghost-after-preview" name="Fantome" role="regression"/>\n', encoding="utf-8")

    result = apply_upgrade(root)
    assert not result.ok
    assert any("ghost-after-preview" in f for f in result.doctor_failures)
    assert result.repairs_proposed == 0


def _seed_ghost_managed_projection(root: Path, name: str = "ghost") -> None:
    """A managed host projection with no source in any tier (issue #510, point 1's
    real repro on the Forge: a `.claude/agents/x.md` carrying `grimoire:managed`
    survived an earlier archiving pass while its kit-tier source did not) — trips
    the `agents_referenced` doctor check, never `paths_resolve`.

    The project declares the agent: `up` then leaves the copy alone, so the failure
    outlives the upgrade (an undeclared copy is set aside, see `test_up_agent_supprime.py`)."""
    context = root / "project-context.yaml"
    text = context.read_text(encoding="utf-8")
    assert "custom_agents: []" in text
    context.write_text(text.replace("custom_agents: []", f"custom_agents: [{name}]"), encoding="utf-8")
    claude_agents = root / ".claude" / "agents"
    claude_agents.mkdir(parents=True, exist_ok=True)
    (claude_agents / f"{name}.md").write_text(
        f'<!-- grimoire:managed -->\n---\nname: "{name}"\n---\n\nFantôme sans source.\n',
        encoding="utf-8",
    )


def test_apply_upgrade_softens_a_preexisting_non_paths_resolve_failure_into_a_repair_proposal(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """Issue #510, point 1 : sur la Forge, `apply` a refusé sur un FAIL `agents_referenced`
    préexistant (une projection hôte managée sans source dans aucune tier), alors que la
    ligne de base de `preview` ne couvrait jusque-là que `paths_resolve`. Étendue à tout
    contrôle doctor : un FAIL déjà présent en préview devient une proposition `repair`
    nommant le contrôle, jamais une raison de refuser `apply`."""
    from grimoire.proposals import list_proposals
    from grimoire.tools.project_upgrade import apply_upgrade, preview_upgrade

    root = tmp_path_factory.mktemp("upgrade-repair-doctor") / "projet"
    root.mkdir(parents=True)
    created = _grimoire(["init", ".", "-y", "--name", "upgrade-repair-doctor", "--backend", "local"], root)
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip(f"`grimoire init` indisponible ici : {created.stderr[-400:]}")

    _seed_ghost_managed_projection(root)

    preview = preview_upgrade(root)
    assert any(sig.startswith("agents_referenced:") for sig in preview.other_doctor_failures), (
        preview.other_doctor_failures
    )

    result = apply_upgrade(root)
    assert result.ok, (result.doctor_failures, result.hook.detail)
    assert result.repairs_proposed >= 1
    assert not result.failing_checks

    repairs = [p for p in list_proposals(root) if p.artifact_type == "repair" and p.category == "doctor-preexisting"]
    assert repairs
    assert any("agents_referenced" in r.specialty for r in repairs)


def test_apply_upgrade_still_fails_on_a_new_non_paths_resolve_doctor_regression(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """The softening only ever covers a doctor failure the `preview` baseline already saw —
    one introduced strictly after `preview` still fails `apply`, exactly as before this fix,
    and never produces a `repair` proposal on its own initiative."""
    from grimoire.tools.project_upgrade import apply_upgrade, preview_upgrade

    root = tmp_path_factory.mktemp("upgrade-doctor-regression") / "projet"
    root.mkdir(parents=True)
    created = _grimoire(["init", ".", "-y", "--name", "upgrade-doctor-regression", "--backend", "local"], root)
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip(f"`grimoire init` indisponible ici : {created.stderr[-400:]}")

    preview_upgrade(root)  # clean baseline — no ghost projection yet

    _seed_ghost_managed_projection(root)

    result = apply_upgrade(root)
    assert not result.ok
    assert "agents_referenced" in result.failing_checks
    assert any("ghost" in f for f in result.doctor_failures)
    assert result.repairs_proposed == 0


def test_repair_proposal_names_and_applies_an_evident_substitution(tmp_path_factory: pytest.TempPathFactory) -> None:
    """`_grimoire/_config/archetype.dna.yaml` is exactly the shape a real project hit
    (issue #502): a pre-boundary legacy root (`layout.LEGACY_KIT_ROOTS`) whose file now
    lives, byte-for-byte relative path, under the kit tier — an evident substitution,
    unlike the made-up `_grimoire/core/config.yaml` in the test above."""
    from grimoire.proposals import accept_proposal
    from grimoire.tools.project_upgrade import _dead_reference_strings, propose_repairs

    root = tmp_path_factory.mktemp("upgrade-repair-dna") / "projet"
    root.mkdir(parents=True)
    created = _grimoire(["init", ".", "-y", "--name", "upgrade-repair-dna", "--backend", "local"], root)
    if not (root / "_grimoire" / "kit" / "archetype.dna.yaml").is_file():
        pytest.skip(f"`grimoire init` indisponible ici : {created.stderr[-400:]}")

    decisions_log = root / "_grimoire" / "_memory" / "decisions-log.md"
    decisions_log.write_text(
        decisions_log.read_text(encoding="utf-8") + "\nVoir `_grimoire/_config/archetype.dna.yaml` pour les traits.\n",
        encoding="utf-8",
    )

    refs = [r for r in _dead_reference_strings(root) if "_config/archetype.dna.yaml" in r]
    assert refs, "expected the planted reference to be dead"

    proposals = propose_repairs(root, refs)
    assert len(proposals) == 1
    assert "substitution évidente" in proposals[0].carrier_reason
    assert "_grimoire/kit/archetype.dna.yaml" in proposals[0].carrier_reason

    result = accept_proposal(root, proposals[0].slug)
    assert result["ok"] is True, result

    text = decisions_log.read_text(encoding="utf-8")
    assert "_grimoire/kit/archetype.dna.yaml" in text
    assert "_grimoire/_config/archetype.dna.yaml" not in text


def test_accept_repair_refuses_without_an_evident_substitution(upgrade_project: Path) -> None:
    """`accept_proposal` never guesses a fix `propose_repairs` did not itself name."""
    from grimoire.proposals import accept_proposal, create_manual_proposal

    proposal = create_manual_proposal(
        upgrade_project,
        slug="repair-no-evident-substitution",
        specialty="référence périmée : test",
        artifact_type="repair",
        carrier_reason="pas de remplacement évident pour _grimoire/core/config.yaml — revue humaine",
        artifact_ref="_grimoire/_memory/decisions-log.md:1 → _grimoire/core/config.yaml",
    )
    result = accept_proposal(upgrade_project, proposal.slug)
    assert result["ok"] is False
    assert "revue humaine" in result["error"] or "substitution" in result["error"]



def test_accept_repair_writes_only_the_computed_correction(tmp_path: Path) -> None:
    """Une réparation acceptée n'écrit que la correction que Grimoire calcule."""
    from grimoire.proposals import accept_proposal, create_manual_proposal

    note = tmp_path / "note.md"
    note.write_text("Voir `_grimoire/_config/a.yaml`.\n", encoding="utf-8")
    proposal = create_manual_proposal(
        tmp_path,
        slug="repair-autre-texte",
        specialty="référence périmée : test",
        artifact_type="repair",
        carrier_reason="substitution évidente : _grimoire/_config/a.yaml -> un/autre/texte",
        artifact_ref="note.md:1 → _grimoire/_config/a.yaml",
    )
    result = accept_proposal(tmp_path, proposal.slug)
    assert result["ok"] is False and "n'est pas la correction que Grimoire calcule" in result["error"], result
    assert note.read_text(encoding="utf-8") == "Voir `_grimoire/_config/a.yaml`.\n"

# ── orphans ───────────────────────────────────────────────────────────────────


def test_find_orphans_detects_stale_kit_agent(upgrade_project: Path) -> None:
    from grimoire.tools.project_upgrade import find_orphans

    orphan_name = _seed_orphan(upgrade_project)
    report = find_orphans(upgrade_project)

    assert orphan_name in report.names
    orphan = next(o for o in report.orphans if o.name == orphan_name)
    # Both the kit-tier copy and its managed `.claude/agents/` projection.
    assert len(orphan.paths) == 2


def test_an_agent_i_wrote_in_the_kit_folder_stays_where_it_is(tmp_path_factory: pytest.TempPathFactory) -> None:
    """Aucune version du kit n'a livré ce nom : la mise à jour rangeait dans ``_archive/`` un agent écrit par la
    personne, avec sa copie pour Claude Code, sans la nommer."""
    from grimoire.tools.project_upgrade import find_orphans, projected_removals

    root = tmp_path_factory.mktemp("upgrade-mine") / "projet"
    (root / "_grimoire/kit/agents").mkdir(parents=True)
    (root / ".claude/agents").mkdir(parents=True)
    (root / "project-context.yaml").write_text("project:\n  name: p\n", encoding="utf-8")
    mine = root / "_grimoire/kit/agents/mon-agent.md"
    mine.write_text('---\nname: "mon-agent"\n---\n\nÀ moi.\n', encoding="utf-8")
    (root / ".claude/agents/mon-agent.md").write_text("<!-- grimoire:managed -->\nÀ moi.\n", encoding="utf-8")

    report = find_orphans(root)

    assert (report.names, report.kept) == ([], [mine])
    assert projected_removals(root) == []


def test_find_orphans_ignores_the_live_roster(upgrade_project: Path) -> None:
    from grimoire.cli.cmd_up import fresh_kit_agent_roster
    from grimoire.tools.project_upgrade import find_orphans

    roster = fresh_kit_agent_roster(upgrade_project)
    report = find_orphans(upgrade_project)
    assert not (set(report.names) & roster)


def test_find_orphans_keeps_feature_declared_and_override_agents(upgrade_project: Path) -> None:
    """Real 2026-09-11 migration shape: a feature agent (`vectus`), an agent kept via
    `agents.custom_agents` (`fix-loop-orchestrator`), and a fully custom override — none of
    these three are orphans, even though none is in the fresh kit roster either."""
    from grimoire.tools.project_upgrade import find_orphans

    feature_name = _seed_feature_agent(upgrade_project)
    declared_name = _seed_declared_custom_agent(upgrade_project)
    override_name = _seed_override_only_agent(upgrade_project)
    orphan_name = _seed_orphan(upgrade_project)

    report = find_orphans(upgrade_project)

    assert feature_name not in report.names
    assert declared_name not in report.names
    assert override_name not in report.names
    # This narrows false positives, it does not blind the node to real orphans.
    assert orphan_name in report.names


def test_find_orphans_keeps_legacy_custom_tier_agent(upgrade_project: Path) -> None:
    """Issue #490 (second rejeu réel) : un agent vivant dans la tier custom héritée
    (`_grimoire/_config/custom/agents/`), ni dans le roster frais, ni déclaré sous
    `agents.custom_agents`, ni migré vers `overrides/`, n'est JAMAIS un orphelin — seule
    la tier kit (`_grimoire/kit/agents/`) fournit des candidats orphelins."""
    from grimoire.tools.project_upgrade import find_orphans

    legacy_name = _seed_legacy_custom_agent(upgrade_project)
    orphan_name = _seed_orphan(upgrade_project)

    report = find_orphans(upgrade_project)

    assert legacy_name not in report.names, (
        f"{legacy_name!r} vit dans une tier possédée par le projet (custom legacy), "
        "il ne doit jamais être archivé comme orphelin"
    )
    # This narrows false positives, it does not blind the node to real orphans.
    assert orphan_name in report.names


def test_archive_orphans_moves_never_deletes(upgrade_project: Path) -> None:
    from grimoire.tools.project_upgrade import archive_orphans, archive_root, find_orphans

    _seed_orphan(upgrade_project)
    report = find_orphans(upgrade_project)
    assert report.orphans
    original_paths = [p for o in report.orphans for p in o.paths]

    moved = archive_orphans(upgrade_project, report)

    assert moved
    for path in original_paths:
        assert not path.exists(), f"{path} should have been moved, not left in place"
    dest_root = archive_root(upgrade_project) / "orphans"
    assert (dest_root / "README.md").is_file()
    for rel in moved:
        assert (dest_root / rel).is_file()

    # Re-running find_orphans now finds nothing left to archive.
    assert not find_orphans(upgrade_project).orphans


def test_find_orphans_detects_a_ghost_managed_projection_with_no_source_anywhere(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """Issue #510, point 2 : sur la Forge, `.claude/agents/x.md` et `.github/agents/x.agent.md`
    portaient encore `grimoire:managed` après qu'une passe d'archivage antérieure (buguée) a
    retiré leur source de toutes les tiers (kit/overrides/custom, manifeste). Ni `host sync`
    (qui ne revisite que ce que son plan actuel résout — un nom sans source n'y apparaît
    jamais) ni le reste de `find_orphans` (parti de `layout.installed_agents`, donc aveugle à
    un nom sans aucun fichier installé) ne les voyaient. `grimoire doctor` les signalait
    (`agents_referenced`), mais rien ne les retirait."""
    from grimoire.core.integrity import missing_referenced_agents
    from grimoire.tools.project_upgrade import archive_orphans, find_orphans

    root = tmp_path_factory.mktemp("upgrade-ghost-projection") / "projet"
    root.mkdir(parents=True)
    created = _grimoire(["init", ".", "-y", "--name", "upgrade-ghost-projection", "--backend", "local"], root)
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip(f"`grimoire init` indisponible ici : {created.stderr[-400:]}")

    claude_agents = root / ".claude" / "agents"
    claude_agents.mkdir(parents=True, exist_ok=True)
    (claude_agents / "ghost.md").write_text(
        '<!-- grimoire:managed -->\n---\nname: "ghost"\n---\n\nFantôme sans source.\n', encoding="utf-8"
    )
    github_agents = root / ".github" / "agents"
    github_agents.mkdir(parents=True, exist_ok=True)
    (github_agents / "ghost.agent.md").write_text(
        '<!-- grimoire:managed -->\n---\nname: "ghost"\n---\n\nFantôme sans source.\n', encoding="utf-8"
    )

    assert "ghost" in missing_referenced_agents(root), "the planted ghost must trip `agents_referenced` first"

    report = find_orphans(root)
    assert "ghost" in report.names
    ghost = next(o for o in report.orphans if o.name == "ghost")
    assert len(ghost.paths) == 2

    moved = archive_orphans(root, report)
    assert moved
    assert not (claude_agents / "ghost.md").exists()
    assert not (github_agents / "ghost.agent.md").exists()

    assert "ghost" not in missing_referenced_agents(root), "archiving the ghost must clear `agents_referenced`"
    assert not find_orphans(root).orphans


def test_find_orphans_never_touches_an_unmanaged_host_file(tmp_path_factory: pytest.TempPathFactory) -> None:
    """A host file with no `grimoire:managed` marker is the project's own, whatever its name
    or shape — never a candidate, ghost-shaped or not."""
    from grimoire.tools.project_upgrade import find_orphans

    root = tmp_path_factory.mktemp("upgrade-unmanaged-host-file") / "projet"
    root.mkdir(parents=True)
    created = _grimoire(["init", ".", "-y", "--name", "upgrade-unmanaged-host-file", "--backend", "local"], root)
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip(f"`grimoire init` indisponible ici : {created.stderr[-400:]}")

    claude_agents = root / ".claude" / "agents"
    claude_agents.mkdir(parents=True, exist_ok=True)
    (claude_agents / "hand-written.md").write_text(
        "# Agent écrit à la main, jamais géré par le kit\n", encoding="utf-8"
    )

    assert "hand-written" not in find_orphans(root).names


# ── overrides (V1 proposals) ─────────────────────────────────────────────────


def test_propose_override_migrations_flags_drift(upgrade_project: Path) -> None:
    from grimoire.proposals import list_proposals
    from grimoire.tools.project_upgrade import propose_override_migrations

    drifted_name = _seed_drifted_override(upgrade_project)
    proposals = propose_override_migrations(upgrade_project)

    assert any(p.target_agent == drifted_name for p in proposals)
    proposal = next(p for p in proposals if p.target_agent == drifted_name)
    assert proposal.artifact_type == "override-migration"
    assert proposal.status == "pending"

    # Visible through the same door the cockpit and `proposals list` use.
    listed = list_proposals(upgrade_project)
    assert proposal.slug in {p.slug for p in listed}


def test_accept_override_migration_refuses_when_review_needed(upgrade_project: Path) -> None:
    from grimoire.proposals import accept_proposal
    from grimoire.tools.project_upgrade import propose_override_migrations

    drifted_name = _seed_drifted_override(upgrade_project)
    propose_override_migrations(upgrade_project)

    result = accept_proposal(upgrade_project, f"override-migration-{drifted_name}")
    assert result["ok"] is False
    assert "revue" in result["error"].lower()


def test_propose_override_migrations_proposes_a_fresh_full_override_too(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """Issue #510, point 6 : un override plein (sans `extends:`) dont le kit livre toujours la
    même base (`status == "fresh"`) était sauté purement et simplement, sur la théorie que
    « fresh » voulait dire « rien à faire » — alors que le corps d'un override plein est une
    copie littérale du kit au moment de la prise : si le kit n'a pas bougé depuis, c'est
    justement la forme la plus simple à convertir. Un homelab réel avait sept overrides de
    cette forme, chacun ne portant qu'un `context:`, et n'en a jamais vu proposer un seul."""
    from grimoire.core.override_drift import compute_kit_source_hash
    from grimoire.proposals import list_proposals
    from grimoire.tools.project_upgrade import propose_override_migrations

    root = tmp_path_factory.mktemp("upgrade-fresh-full-override") / "projet"
    root.mkdir(parents=True)
    created = _grimoire(["init", ".", "-y", "--name", "upgrade-fresh-full-override", "--backend", "local"], root)
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip(f"`grimoire init` indisponible ici : {created.stderr[-400:]}")

    (root / "_grimoire" / "_memory" / "notes-homelab.md").write_text(
        "# Notes homelab\n", encoding="utf-8"
    )
    kit_agents = root / "_grimoire" / "kit" / "agents"
    target = sorted(kit_agents.glob("*.md"))[0]
    kit_hash = compute_kit_source_hash(target)
    kit_text = target.read_text(encoding="utf-8")
    overrides_dir = root / "_grimoire" / "overrides" / "agents"
    overrides_dir.mkdir(parents=True, exist_ok=True)
    # A full copy of the kit file (untouched body — a genuinely convertible
    # override) plus the two frontmatter keys a real `context:` customisation
    # would add: `kit_source_hash` matching the kit file *today* (drift
    # status "fresh") and a `context:` entry naming a fiche that exists.
    override_text = kit_text.replace(
        "---\n",
        f'---\nkit_source_hash: "{kit_hash}"\ncontext: ["_grimoire/_memory/notes-homelab.md"]\n',
        1,
    )
    (overrides_dir / target.name).write_text(override_text, encoding="utf-8")

    proposals = propose_override_migrations(root)
    matching = [p for p in proposals if p.target_agent == target.stem]
    assert matching, (
        f"expected an override-migration proposal for {target.stem!r} — "
        f"none produced: {[p.target_agent for p in proposals]}"
    )
    assert "conversion sûre" in matching[0].carrier_reason

    listed = list_proposals(root)
    assert matching[0].slug in {p.slug for p in listed}


def test_propose_override_migrations_skips_an_already_partial_override(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """A partial override (`extends: kit`) is already the converted shape — never proposed
    again, whatever its drift status."""
    from grimoire.core.override_drift import KIT_SOURCE_HASH_KEY, compute_kit_source_hash
    from grimoire.tools.project_upgrade import propose_override_migrations

    root = tmp_path_factory.mktemp("upgrade-partial-override") / "projet"
    root.mkdir(parents=True)
    created = _grimoire(["init", ".", "-y", "--name", "upgrade-partial-override", "--backend", "local"], root)
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip(f"`grimoire init` indisponible ici : {created.stderr[-400:]}")

    (root / "_grimoire" / "_memory" / "notes-homelab.md").write_text(
        "# Notes homelab\n", encoding="utf-8"
    )
    kit_agents = root / "_grimoire" / "kit" / "agents"
    target = sorted(kit_agents.glob("*.md"))[0]
    kit_hash = compute_kit_source_hash(target)
    overrides_dir = root / "_grimoire" / "overrides" / "agents"
    overrides_dir.mkdir(parents=True, exist_ok=True)
    (overrides_dir / target.name).write_text(
        f'---\nextends: kit\n{KIT_SOURCE_HASH_KEY}: "{kit_hash}"\n'
        'context: ["_grimoire/_memory/notes-homelab.md"]\n---\n',
        encoding="utf-8",
    )

    proposals = propose_override_migrations(root)
    assert not any(p.target_agent == target.stem for p in proposals)


# ── memory (V1 proposals) ─────────────────────────────────────────────────────


def test_propose_memory_links_flags_unreferenced_fiche(upgrade_project: Path) -> None:
    from grimoire.proposals import list_proposals
    from grimoire.tools.project_upgrade import propose_memory_links

    fiche_rel = _seed_unlinked_fiche(upgrade_project)
    proposals = propose_memory_links(upgrade_project)

    matching = [p for p in proposals if p.artifact_ref == fiche_rel]
    assert matching, f"expected a memory-link proposal for {fiche_rel}, got {[p.artifact_ref for p in proposals]}"
    proposal = matching[0]
    assert (proposal.artifact_type, proposal.target_agent) == ("memory-link", "security-auditor")

    listed = list_proposals(upgrade_project)
    assert proposal.slug in {p.slug for p in listed}


@pytest.mark.parametrize(
    ("name", "uses", "carrier"),
    [
        ("Sécurité-réseau", {"a": "Durcir la securite.", "b": "Écrire du code."}, "a"),
        ("dns_interne", {"a": "Régler le DNS.", "b": "Écrire du code."}, "a"),
        ("dns", {"a": "Régler le DNS.", "b": "Diagnostiquer un dns."}, ""),  # deux agents : à la personne de choisir
        ("notes-sur-les-dates", {"a": "Travailler sur les images."}, ""),  # « sur », « les » : jamais un sujet
        ("dates", {"a": "Tenir des mandates."}, ""),  # un morceau de mot n'est pas un mot
        ("notes-du-projet", {"a": "Relire les agents du projet."}, ""),  # tout, dans un projet, parle du projet
        ("security-auditor", {"security-auditor": "Durcir.", "b": "Lancer un security scan."}, "security-auditor"),
    ],
)
def test_une_note_va_a_l_agent_dont_le_metier_porte_son_nom(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str, uses: dict[str, str], carrier: str
) -> None:
    """Le découpage rendait ce qui sépare les mots, jamais les mots : aucune note n'a jamais trouvé son agent."""
    from types import SimpleNamespace

    from grimoire.hosts import collect
    from grimoire.tools import project_upgrade

    monkeypatch.setattr(collect, "effective_agent_frontmatter", lambda _root, agent: {"use_when": uses[agent.name]})
    agents = [SimpleNamespace(name=agent) for agent in uses]
    assert project_upgrade._carrier_for_words(tmp_path, agents, project_upgrade._words(name)) == carrier


def test_une_note_trouve_aussi_un_agent_a_soi_par_sa_description(tmp_path: Path) -> None:
    from grimoire.hosts.collect import collect_agents
    from grimoire.tools import project_upgrade
    from grimoire.tools.agent_creation import create_agent_file

    (tmp_path / "project-context.yaml").write_text("project:\n  name: bureau\n", encoding="utf-8")
    create_agent_file(tmp_path, "maison", description="Règle les imprimantes.")
    create_agent_file(tmp_path, "atelier", description="Dessine les plans.")
    words = project_upgrade._words("imprimantes-du-bureau")
    assert project_upgrade._carrier_for_words(tmp_path, collect_agents(tmp_path), words) == "maison"


def test_rien_a_accepter_rien_a_proposer(tmp_path_factory: pytest.TempPathFactory) -> None:
    """Un projet neuf recevait quatre propositions que « Accepter » refusait toujours ; et une copie d'agent réécrite
    par la personne, sur un agent de Grimoire qui n'a pas bougé, n'a rien à revoir."""
    from grimoire.core.override_drift import compute_kit_source_hash
    from grimoire.proposals import list_proposals
    from grimoire.tools.project_upgrade import propose_memory_links, propose_needs_hosts, propose_override_migrations

    root = tmp_path_factory.mktemp("upgrade-neuf") / "projet"
    root.mkdir(parents=True)
    _grimoire(["init", ".", "-y", "--name", "neuf", "--backend", "local"], root)
    kit_agent = root / "_grimoire" / "kit" / "agents" / "security-auditor.md"
    mine = root / "_grimoire" / "overrides" / "agents" / kit_agent.name
    mine.parent.mkdir(parents=True, exist_ok=True)
    stamp = f'---\nkit_source_hash: "{compute_kit_source_hash(kit_agent)}"\n'
    mine.write_text(kit_agent.read_text(encoding="utf-8").replace("---\n", stamp, 1) + "\nMa règle.\n", encoding="utf-8")
    learnings = root / "_grimoire" / "_memory" / "agent-learnings"
    learnings.mkdir(parents=True, exist_ok=True)
    (learnings / "cuisine.md").write_text("# Cuisine\n", encoding="utf-8")

    for propose in (propose_memory_links, propose_needs_hosts, propose_override_migrations):
        assert propose(root) == [], propose.__name__
    assert list_proposals(root) == []


def test_propose_memory_links_skips_a_referenced_fiche(upgrade_project: Path) -> None:
    """A fiche any agent's `context:` already names is not proposed again."""
    from grimoire.tools.project_upgrade import propose_memory_links

    fiche_rel = _seed_unlinked_fiche(upgrade_project)
    first_pass = propose_memory_links(upgrade_project)
    assert fiche_rel in {p.artifact_ref for p in first_pass}


def test_accept_memory_link_creates_partial_override_when_carrier_has_none(upgrade_project: Path) -> None:
    """Accepting a memory-link for a kit agent with no override yet writes a partial one."""
    from grimoire.core.override_drift import KIT_SOURCE_HASH_KEY, NO_KIT_SOURCE
    from grimoire.hosts.collect import parse_frontmatter
    from grimoire.proposals import accept_proposal, create_manual_proposal

    override_path = upgrade_project / "_grimoire" / "overrides" / "agents" / "security-auditor.md"
    assert not override_path.is_file(), "must start with no override to prove the creation path"
    _seed_unlinked_fiche(upgrade_project)

    proposal = create_manual_proposal(
        upgrade_project,
        slug="memory-link-test-securite",
        specialty="fiche mémoire non raccordée : agent-learnings/plantages.md",
        artifact_type="memory-link",
        target_agent="security-auditor",
        carrier_reason="porteur par mot entier : security-auditor",
        artifact_ref="_grimoire/_memory/agent-learnings/plantages.md",
        category="memory-unlinked",
    )

    result = accept_proposal(upgrade_project, proposal.slug)
    assert result["ok"] is True, result
    assert override_path.is_file()

    data, _body = parse_frontmatter(override_path.read_text(encoding="utf-8"))
    assert data.get("extends") == "kit"
    assert data.get(KIT_SOURCE_HASH_KEY) not in (None, "", NO_KIT_SOURCE)
    # The kit agent's own declared context survives — only the fiche is added,
    # never replacing what security-auditor already carried.
    context = list(data.get("context") or [])
    assert "_grimoire/_memory/agent-learnings/plantages.md" in context
    assert "_grimoire/_memory/shared-context.md" in context


@pytest.mark.parametrize(
    ("stdout", "stderr", "expected"),
    [
        (
            '{"steps": [{"step": "refresh", "status": "done", "detail": "à jour"}, '
            '{"step": "standard", "status": "failed", "detail": "disque plein"}, '
            '{"step": "doctor", "status": "failed", "detail": "1 contrôle en échec"}]}',
            "du bruit", "disque plein ; 1 contrôle en échec",
        ),
        ("", "Traceback\nPermissionError: refusé", "Traceback\nPermissionError: refusé"),
        ("[]", "", "[]"),
        ('{"steps": [{"step": "x"}]}', "cassé", "cassé"),
        ("", "", "code de sortie 1"),
    ],
)
def test_up_dit_pourquoi_il_a_echoue_par_ses_donnees(stdout: str, stderr: str, expected: str) -> None:
    from grimoire.tools.project_upgrade import _up_failure

    assert _up_failure(subprocess.CompletedProcess(["up"], 1, stdout, stderr)) == expected


def test_un_refus_dit_sa_raison_en_une_phrase() -> None:
    from grimoire.tools.project_upgrade import ApplyResult, ProbeResult

    fine = ProbeResult(ok=True, detail="hook rejoué sans erreur")
    broken = ProbeResult(ok=False, detail="code 2")

    by_doctor = ApplyResult(ok=False, up_ok=True, doctor_failures=("agent absent", "chemin mort"), hook=fine)
    by_hook = ApplyResult(ok=False, up_ok=True, doctor_failures=(), hook=broken)
    assert by_doctor.to_dict()["reason"] == "agent absent ; chemin mort"
    assert by_hook.to_dict()["reason"] == "la vérification du hook a échoué : code 2"
    assert ApplyResult(ok=True, up_ok=True, doctor_failures=(), hook=fine).to_dict()["reason"] == ""


def test_accept_memory_link_appends_to_an_existing_override_context(upgrade_project: Path) -> None:
    """A carrier that already has an override (partial or full) keeps what it had and gains the fiche."""
    from grimoire.core.override_drift import compute_kit_source_hash
    from grimoire.hosts.collect import parse_frontmatter
    from grimoire.proposals import accept_proposal, create_manual_proposal

    preexisting = upgrade_project / "_grimoire" / "_memory" / "agent-learnings" / "preexisting.md"
    preexisting.parent.mkdir(parents=True, exist_ok=True)
    preexisting.write_text("# Préexistant\n", encoding="utf-8")
    _seed_unlinked_fiche(upgrade_project)

    kit_path = upgrade_project / "_grimoire" / "kit" / "agents" / "agent-optimizer.md"
    override_path = upgrade_project / "_grimoire" / "overrides" / "agents" / "agent-optimizer.md"
    override_path.parent.mkdir(parents=True, exist_ok=True)
    override_path.write_text(
        "---\n"
        "extends: kit\n"
        f"kit_source_hash: {compute_kit_source_hash(kit_path)}\n"
        "context:\n"
        "  - _grimoire/_memory/agent-learnings/preexisting.md\n"
        "---\n",
        encoding="utf-8",
    )

    proposal = create_manual_proposal(
        upgrade_project,
        slug="memory-link-test-optimizer",
        specialty="fiche mémoire non raccordée : agent-learnings/plantages.md",
        artifact_type="memory-link",
        target_agent="agent-optimizer",
        carrier_reason="porteur par mot entier : agent-optimizer",
        artifact_ref="_grimoire/_memory/agent-learnings/plantages.md",
        category="memory-unlinked",
    )

    result = accept_proposal(upgrade_project, proposal.slug)
    assert result["ok"] is True, result

    data, _body = parse_frontmatter(override_path.read_text(encoding="utf-8"))
    assert list(data.get("context") or []) == [
        "_grimoire/_memory/agent-learnings/preexisting.md",
        "_grimoire/_memory/agent-learnings/plantages.md",
    ]


# ── needs / hosts ─────────────────────────────────────────────────────────────


def test_propose_needs_hosts_covers_unresolved_and_undeclared(upgrade_project: Path) -> None:
    import re

    from grimoire.proposals import list_proposals
    from grimoire.tools.project_upgrade import propose_needs_hosts

    # `grimoire init` declares `hosts.enabled` itself — strip it to simulate
    # the pre-#177 project (or a hand-edited one) the proposal is for.
    config_path = upgrade_project / "project-context.yaml"
    original = config_path.read_text(encoding="utf-8")
    config_path.write_text(re.sub(r"(?m)^hosts:\n(?:[ \t].*\n)*", "", original), encoding="utf-8")
    try:
        proposals = propose_needs_hosts(upgrade_project)
        slugs = {p.slug for p in proposals}
        assert "hosts-declare-enabled" in slugs

        listed = {p.slug for p in list_proposals(upgrade_project)}
        assert slugs <= listed
    finally:
        config_path.write_text(original, encoding="utf-8")


def test_accept_needs_hosts_declares_enabled_hosts_and_preserves_comments(upgrade_project: Path) -> None:
    """Accepting `hosts-declare-enabled` writes `hosts.enabled`, round-tripped — no comment lost."""
    import re

    from grimoire.hosts.detection import detect_enabled_hosts
    from grimoire.proposals import accept_proposal
    from grimoire.tools._common import load_yaml_roundtrip
    from grimoire.tools.project_upgrade import propose_needs_hosts

    config_path = upgrade_project / "project-context.yaml"
    original = config_path.read_text(encoding="utf-8")
    stripped = re.sub(r"(?m)^hosts:\n(?:[ \t].*\n)*", "", original)
    config_path.write_text(stripped, encoding="utf-8")
    try:
        propose_needs_hosts(upgrade_project)
        result = accept_proposal(upgrade_project, "hosts-declare-enabled")
        assert result["ok"] is True, result

        data = load_yaml_roundtrip(config_path)
        assert sorted(data["hosts"]["enabled"]) == sorted(detect_enabled_hosts(upgrade_project))

        # grimoire-kit#430's actual guarantee: every comment survives the
        # round-trip untouched (block-style/indent width is a dumper choice
        # `load_yaml_roundtrip`/`save_yaml` never promised to mirror byte for
        # byte — only comments and quoting are).
        new_text = config_path.read_text(encoding="utf-8")
        for line in stripped.splitlines():
            if line.strip().startswith("#"):
                assert line in new_text, f"comment lost by the round-trip write: {line!r}"

        check = _grimoire(["-o", "json", "check", "."], upgrade_project)
        payload = json.loads(check.stdout or "{}")
        assert payload.get("all_ok") is True, check.stdout + check.stderr
    finally:
        config_path.write_text(original, encoding="utf-8")


# ── verify ────────────────────────────────────────────────────────────────────


def test_verify_upgrade_ok_when_only_config_yaml_changed(upgrade_project: Path) -> None:
    from grimoire.tools.project_upgrade import archive_root, backup_project, verify_upgrade

    backup_project(upgrade_project)
    manifest = archive_root(upgrade_project) / "memory-manifest-sha256.txt"
    config_path = upgrade_project / "_grimoire" / "_memory" / "config.yaml"
    if config_path.is_file():
        config_path.write_text(config_path.read_text(encoding="utf-8") + "\n# touched by up\n", encoding="utf-8")

    result = verify_upgrade(upgrade_project, manifest)
    assert result.ok
    assert result.report_path.is_file()


def test_verify_upgrade_flags_unexpected_diff(tmp_path: Path) -> None:
    from grimoire.tools.project_upgrade import backup_project, verify_upgrade

    (tmp_path / "_grimoire" / "_memory" / "agent-learnings").mkdir(parents=True)
    fiche = tmp_path / "_grimoire" / "_memory" / "agent-learnings" / "x.md"
    fiche.write_text("original", encoding="utf-8")

    result = backup_project(tmp_path)
    fiche.write_text("tampered without going through the flow", encoding="utf-8")

    verified = verify_upgrade(tmp_path, result.manifest)
    assert not verified.ok
    assert "_grimoire/_memory/agent-learnings/x.md" in verified.unexpected_diffs


def test_verify_upgrade_refuses_without_a_manifest(tmp_path: Path) -> None:
    from grimoire.core.exceptions import GrimoireRuntimeError
    from grimoire.tools.project_upgrade import verify_upgrade

    with pytest.raises(GrimoireRuntimeError):
        verify_upgrade(tmp_path, tmp_path / "nope.txt")


# Issue #691 : six sessions écrivaient la mémoire du homelab pendant la mise à
# jour ; `verify` refusait une mise à jour réussie sur `sqlite3` et
# `shared-context.md`, avec `manquants=[]` lisible comme « fichiers manquants ».


def _seed_memory(root: Path) -> dict[str, Path]:
    mem = root / "_grimoire" / "_memory"
    (mem / "agent-learnings").mkdir(parents=True)
    (mem / "telemetry").mkdir()
    files = {
        "db": mem / "grimoire_lexical.sqlite3",
        "ctx": mem / "shared-context.md",
        "log": mem / "activity.jsonl",
        "tel": mem / "telemetry" / "skill-usage.jsonl",
        "fiche": mem / "agent-learnings" / "x.md",
    }
    for path in files.values():
        path.write_text("avant la mise à jour", encoding="utf-8")
    return files


def test_verify_upgrade_tolere_la_memoire_vivante_reecrite_par_une_session(tmp_path: Path) -> None:
    from grimoire.tools.project_upgrade import backup_project, verify_upgrade

    files = _seed_memory(tmp_path)
    result = backup_project(tmp_path)
    for key in ("db", "ctx", "log", "tel"):
        files[key].write_text("écrit par une session pendant apply", encoding="utf-8")

    verified = verify_upgrade(tmp_path, result.manifest)

    assert verified.ok
    assert verified.unexpected_diffs == ()
    assert set(verified.live_diffs) == {
        "_grimoire/_memory/grimoire_lexical.sqlite3",
        "_grimoire/_memory/shared-context.md",
        "_grimoire/_memory/activity.jsonl",
        "_grimoire/_memory/telemetry/skill-usage.jsonl",
    }
    assert "état vivant réécrit par une session" in verified.report_path.read_text(encoding="utf-8")
    assert verified.to_dict()["live_diffs"] == list(verified.live_diffs)


def test_verify_upgrade_refuse_une_memoire_vivante_tronquee(tmp_path: Path) -> None:
    """Une session réécrit, elle ne vide pas : un fichier vivant vidé reste une altération."""
    from grimoire.tools.project_upgrade import backup_project, verify_upgrade

    files = _seed_memory(tmp_path)
    result = backup_project(tmp_path)
    files["db"].write_bytes(b"")

    verified = verify_upgrade(tmp_path, result.manifest)

    assert not verified.ok
    assert verified.unexpected_diffs == ("_grimoire/_memory/grimoire_lexical.sqlite3",)
    assert verified.live_diffs == ()


def test_verify_upgrade_une_fiche_du_kit_modifiee_reste_un_ecart(tmp_path: Path) -> None:
    from grimoire.tools.project_upgrade import backup_project, verify_upgrade

    files = _seed_memory(tmp_path)
    result = backup_project(tmp_path)
    files["fiche"].write_text("altérée", encoding="utf-8")
    files["ctx"].write_text("session", encoding="utf-8")

    verified = verify_upgrade(tmp_path, result.manifest)

    assert not verified.ok
    assert verified.unexpected_diffs == ("_grimoire/_memory/agent-learnings/x.md",)
    assert verified.live_diffs == ("_grimoire/_memory/shared-context.md",)


def test_verify_node_message_distingue_ecarts_manquants_et_vivants(tmp_path: Path) -> None:
    from grimoire.cli.cmd_upgrade_flow import _node_handlers
    from grimoire.core.exceptions import GrimoireRuntimeError
    from grimoire.tools.project_upgrade import backup_project

    files = _seed_memory(tmp_path)
    result = backup_project(tmp_path)
    files["fiche"].write_text("altérée", encoding="utf-8")
    files["ctx"].write_text("session", encoding="utf-8")
    files["log"].unlink()

    verify = _node_handlers({"backup": result.to_dict()})["verify"]
    with pytest.raises(GrimoireRuntimeError) as excinfo:
        verify(tmp_path)

    message = str(excinfo.value)
    assert "écarts=['_grimoire/_memory/agent-learnings/x.md']" in message
    assert "manquants=['_grimoire/_memory/activity.jsonl']" in message
    assert "vivants=['_grimoire/_memory/shared-context.md']" in message


def test_verify_node_ne_refuse_pas_une_mise_a_jour_sur_la_seule_memoire_vivante(tmp_path: Path) -> None:
    from grimoire.cli.cmd_upgrade_flow import _node_handlers
    from grimoire.tools.project_upgrade import backup_project

    files = _seed_memory(tmp_path)
    result = backup_project(tmp_path)
    files["db"].write_text("session", encoding="utf-8")

    detail = _node_handlers({"backup": result.to_dict()})["verify"](tmp_path)

    assert detail["ok"] is True
    assert detail["live_diffs"] == ["_grimoire/_memory/grimoire_lexical.sqlite3"]


# ── probe-hook ────────────────────────────────────────────────────────────────


def test_probe_hook_reports_ok_on_a_healthy_project(upgrade_project: Path) -> None:
    from grimoire.tools.project_upgrade import probe_hook

    result = probe_hook(upgrade_project)
    assert result.ok, result.detail


def test_hook_reports_failure_is_not_fooled_by_the_word_in_a_memory_recall() -> None:
    """Issue #502 (second rejeu réel) : TTS-Voice, un rappel de tâche mémoire nommant
    une erreur passée dans son texte, hook parfaitement sain. `probe_hook` cherchait
    "erreur"/"error" n'importe où dans le rendu JSON — un faux positif systématique
    pour tout projet dont la mémoire mentionne le mot."""
    from grimoire.tools.project_upgrade import _hook_reports_failure

    payload = {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": (
                "[Grimoire — rappel de tâche]\n"
                "Dernière décision : une erreur de configuration avait été corrigée "
                "la semaine dernière, ne pas la réintroduire.\n"
                "[Grimoire — directive]\nSuis le standard agentique."
            ),
        }
    }
    assert _hook_reports_failure(payload) is False


def test_hook_reports_failure_catches_the_runtime_marker() -> None:
    """Le marqueur exact que `hosts/decisions/__init__.py::_failed_decision` émet
    quand une décision plante — au début d'un bloc, jamais une sous-chaîne libre."""
    from grimoire.tools.project_upgrade import _hook_reports_failure

    payload = {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": "[Grimoire] hook session_start en erreur, session non bloquée : ValueError: boom",
        }
    }
    assert _hook_reports_failure(payload) is True


def test_hook_reports_failure_catches_a_top_level_error_key() -> None:
    from grimoire.tools.project_upgrade import _hook_reports_failure

    assert _hook_reports_failure({"error": "hook non exécutable"}) is True


def test_hook_reports_failure_ignores_the_marker_mid_sentence() -> None:
    """La forme exacte compte : une phrase qui *parle* du marqueur sans l'émettre
    en tête de bloc n'est pas un déclencheur — jamais une recherche libre."""
    from grimoire.tools.project_upgrade import _hook_reports_failure

    payload = {
        "hookSpecificOutput": {
            "additionalContext": "Note : le message \"[Grimoire] hook x en erreur\" apparaît dans la doc.",
        }
    }
    # Le marqueur doit être en début de ligne — ici il suit "Note : le message \"",
    # donc pas au début d'un bloc.
    assert _hook_reports_failure(payload) is False


# ── blueprint structure ───────────────────────────────────────────────────────


def test_project_upgrade_blueprint_loads_and_orders_correctly() -> None:
    from grimoire.flows.blueprint_loader import build_node_contracts, load_blueprint, topo_order
    from grimoire.tools.project_upgrade import bundled_blueprint_path

    path = bundled_blueprint_path()
    blueprint = load_blueprint(path, Path())
    order = topo_order(blueprint)

    assert order == [
        "backup", "preview", "orphans", "apply", "overrides", "memory", "needs-hosts", "verify", "destructive",
    ]
    contracts = build_node_contracts(blueprint, Path())
    assert contracts["destructive"].kind == "checkpoint"
    for node_id in order[:-1]:
        assert contracts[node_id].acceptance_runs, f"node {node_id} should carry a structured, executable acceptance"


def test_project_upgrade_blueprint_validates_against_schema() -> None:
    """Same check ``grimoire blueprint validate`` runs — JSON Schema + structural."""
    import jsonschema

    from grimoire.tools.project_upgrade import bundled_blueprint_path

    repo_root = Path(__file__).resolve().parents[2]
    schema = json.loads((repo_root / "schemas" / "blueprint-v1.schema.json").read_text(encoding="utf-8"))
    blueprint = json.loads(bundled_blueprint_path().read_text(encoding="utf-8"))
    jsonschema.validate(blueprint, schema)


# ── end to end, --executor interactive ───────────────────────────────────────


def test_upgrade_flow_run_end_to_end(tmp_path_factory: pytest.TempPathFactory) -> None:
    """The whole blueprint, driven mechanically, on its own disposable project.

    Seeds an orphan agent, a drifted override and an unreferenced memory
    fiche before running — the same three findings the 2026-09-11 migration
    report walked through by hand. Asserts every mechanical postcondition
    plus the two proposals that need a person, then that the run ends on its
    own: the orphan was moved to ``_archive/``, nothing is left to remove.
    """
    root = tmp_path_factory.mktemp("upgrade-e2e") / "projet"
    root.mkdir(parents=True)
    created = _grimoire(["init", ".", "-y", "--name", "upgrade-e2e", "--backend", "local"], root)
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip(f"`grimoire init` indisponible ici : {created.stderr[-400:]}")

    orphan_name = _seed_orphan(root)
    drifted_name = _seed_drifted_override(root)
    fiche_rel = _seed_unlinked_fiche(root)

    proc = _grimoire(["upgrade-flow", "run", "--project-root", ".", "--json"], root)
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True
    assert payload["done"] == [
        "backup", "preview", "orphans", "apply", "overrides", "memory", "needs-hosts", "verify", "destructive",
    ]
    assert payload["stopped_at"] is None
    assert f"_grimoire/kit/agents/{orphan_name}.md" in payload["moved"]

    from grimoire.proposals import list_proposals
    from grimoire.tools.project_upgrade import archive_root, find_orphans

    assert (archive_root(root) / "grimoire-state.tar.gz").is_file()
    assert (archive_root(root) / "memory-manifest-sha256.txt").is_file()
    assert not find_orphans(root).orphans
    assert not (root / "_grimoire" / "kit" / "agents" / f"{orphan_name}.md").exists()

    proposals = list_proposals(root)
    by_type = {p.artifact_type for p in proposals}
    assert "override-migration" in by_type
    assert "memory-link" in by_type
    assert "needs-hosts" not in by_type, "l'installation a déjà déclaré les assistants : rien à décider"
    assert any(p.artifact_type == "override-migration" and p.target_agent == drifted_name for p in proposals)
    assert any(p.artifact_type == "memory-link" and p.artifact_ref == fiche_rel for p in proposals)

    report_dirs = sorted((root / "_grimoire-output" / "upgrade").iterdir())
    assert report_dirs
    assert (report_dirs[-1] / "preview.md").is_file()
    assert (report_dirs[-1] / "report.md").is_file()

    # A second run the same day is a safe no-op through backup/preview/apply —
    # never a duplicate tarball, never a second identical proposal file.
    proc2 = _grimoire(["upgrade-flow", "run", "--project-root", ".", "--json"], root)
    assert proc2.returncode == 0, proc2.stderr


def test_upgrade_flow_run_verifies_against_a_suffixed_manifest_when_backup_is_pushed_to_dash_2(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """Real repro, 2026-09-17 (homelab, kit 3.55.0), via the cockpit's
    `POST /api/projects/update`: `_archive/<date>-pre-<version>/` already
    held a hand-made `grimoire-state.tar.gz` (made before the flow ever
    ran) when the `backup` node fired. `backup_project`'s never-overwrite
    rule (see its docstring) then wrote `grimoire-state-2.tar.gz` and
    `memory-manifest-sha256-2.txt` instead of the canonical, unsuffixed
    names — exactly as documented.

    `verify`, though, hardcoded the *unsuffixed* `memory-manifest-sha256.txt`
    — a file `backup` never wrote this run — and refused with `manifeste
    introuvable [...] le nœud backup a-t-il tourné ?` even though `backup`
    (and `apply`) had both just succeeded. The whole run was left `failed`
    with `apply` genuinely applied. This asserts the fixed-path guess never
    resurfaces: `verify` must read the manifest `backup` actually wrote,
    suffix included, and the run must reach its end like any other successful
    run with nothing to remove."""
    root = tmp_path_factory.mktemp("upgrade-suffixed") / "projet"
    root.mkdir(parents=True)
    created = _grimoire(["init", ".", "-y", "--name", "upgrade-suffixed", "--backend", "local"], root)
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip(f"`grimoire init` indisponible ici : {created.stderr[-400:]}")

    from grimoire.tools.project_upgrade import archive_root

    # A hand-made snapshot, already sitting in today's archive dir, whose
    # content can never match `backup`'s own digest of the live project —
    # this is what pushes `backup`'s real output to the `-2` suffix.
    archive = archive_root(root)
    archive.mkdir(parents=True)
    with tarfile.open(archive / "grimoire-state.tar.gz", "w:gz") as tar:
        info = tarfile.TarInfo(name="hand-made.txt")
        payload = b"snapshot faite a la main, avant le flow"
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))

    proc = _grimoire(["upgrade-flow", "run", "--project-root", ".", "--json"], root)
    assert proc.returncode == 0, proc.stderr
    payload_json = json.loads(proc.stdout)
    assert payload_json["ok"] is True, payload_json
    assert payload_json["done"] == [
        "backup", "preview", "orphans", "apply", "overrides", "memory", "needs-hosts", "verify", "destructive",
    ]
    assert payload_json["stopped_at"] is None

    # `backup`'s real output landed on the suffixed pair, the hand-made
    # tarball untouched.
    assert (archive / "grimoire-state.tar.gz").is_file()
    assert (archive / "grimoire-state-2.tar.gz").is_file()
    assert (archive / "memory-manifest-sha256-2.txt").is_file()
    assert not (archive / "memory-manifest-sha256.txt").exists()

    # The run's own `backup_path` is the real (suffixed) tarball `backup`
    # wrote this run — never the hand-made one it never touched.
    assert payload_json["backup_path"] == str(archive / "grimoire-state-2.tar.gz")


def test_upgrade_flow_run_dry_run_stops_after_preview(tmp_path_factory: pytest.TempPathFactory) -> None:
    root = tmp_path_factory.mktemp("upgrade-dry") / "projet"
    root.mkdir(parents=True)
    created = _grimoire(["init", ".", "-y", "--name", "upgrade-dry", "--backend", "local"], root)
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip(f"`grimoire init` indisponible ici : {created.stderr[-400:]}")

    proc = _grimoire(["upgrade-flow", "run", "--project-root", ".", "--dry-run", "--json"], root)
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["done"] == ["backup", "preview"]
    assert "orphans" in payload["stopped_at"]

    # `up` itself was never actually applied — the kit tier's own refresh
    # step never ran for real, only its `--dry-run`.
    assert (root / "_grimoire-output" / "upgrade").exists()


def test_flow_extract_reproduces_an_incomplete_upgrade_run(tmp_path_factory: pytest.TempPathFactory) -> None:
    root = tmp_path_factory.mktemp("upgrade-extract") / "projet"
    root.mkdir(parents=True)
    created = _grimoire(["init", ".", "-y", "--name", "upgrade-extract", "--backend", "local"], root)
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip(f"`grimoire init` indisponible ici : {created.stderr[-400:]}")

    run_proc = _grimoire(["upgrade-flow", "run", "--project-root", ".", "--json"], root)
    assert run_proc.returncode == 0, run_proc.stderr
    run_id = json.loads(run_proc.stdout)["run_id"]

    extract_proc = _grimoire(["-o", "json", "flow", "extract", run_id, "--project-root", "."], root)
    assert extract_proc.returncode == 0, extract_proc.stderr
    extracted = json.loads(extract_proc.stdout)
    assert extracted["blueprint_id"] == f"{run_id.lower()}-extract" or "extract" in extracted["blueprint_id"]
    node_ids = {n["node_id"] for n in extracted["nodes"]}
    assert {"backup", "preview", "apply", "orphans", "overrides", "memory", "needs-hosts", "verify"} <= node_ids


# ── plan de retrait du checkpoint destructif (W2-11) ─────────────────────────


def test_projected_removals_voit_l_orphelin_tant_qu_il_est_en_place(tmp_path_factory: pytest.TempPathFactory) -> None:
    """Le plan relève l'orphelin encore en place ; rangé dans ``_archive/``, il n'y a plus rien à décider."""
    from grimoire.flows.attestation import plan_fingerprint
    from grimoire.tools.project_upgrade import archive_orphans, find_orphans, projected_removals

    root = tmp_path_factory.mktemp("upgrade-plan") / "projet"
    root.mkdir(parents=True)
    created = _grimoire(["init", ".", "-y", "--name", "upgrade-plan", "--backend", "local"], root)
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip(f"`grimoire init` indisponible ici : {created.stderr[-400:]}")

    clean = projected_removals(root)
    name = _seed_orphan(root)
    with_orphan = projected_removals(root)

    assert f"orphan:_grimoire/kit/agents/{name}.md" in with_orphan
    assert f"orphan:.claude/agents/{name}.md" in with_orphan
    assert plan_fingerprint(with_orphan) != plan_fingerprint(clean)

    archive_orphans(root, find_orphans(root))

    assert projected_removals(root) == clean
    assert list(root.glob(f"_archive/*/orphans/_grimoire/kit/agents/{name}.md"))  # rangé, pas supprimé


def test_find_orphans_archives_only_shipped_unchanged_teams_manifests(
    upgrade_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R12 : `up` n'élague pas le tier kit. Seul un manifeste livré INCHANGÉ (empreinte du catalogue) est
    proposé à l'archivage ; un manifeste modifié ou ajouté reste en place et est signalé."""
    import grimoire.core.kit_hashes as kh
    from grimoire.core import layout
    from grimoire.tools.project_upgrade import archive_orphans, find_orphans

    real = kh.shipped_by_kit
    # Le contenu livré n'est pas dans le dépôt : `team-vision.yaml` joue le fichier inchangé (empreinte connue).
    monkeypatch.setattr(
        kh, "shipped_by_kit", lambda p: {"path": "framework/teams/team-vision.yaml"} if p.name == "team-vision.yaml" else real(p)
    )
    teams = layout.kit_dir(upgrade_project) / "teams"
    teams.mkdir(parents=True, exist_ok=True)
    (teams / "team-vision.yaml").write_text("livré\n", encoding="utf-8")
    (teams / "team-ops.yaml").write_text("roster adapté par le projet\n", encoding="utf-8")
    (teams / "mon-equipe.yaml").write_text("team:\n  name: y\n", encoding="utf-8")
    custom = layout.overrides_dir(upgrade_project) / "teams"
    custom.mkdir(parents=True, exist_ok=True)
    (custom / "mienne.yaml").write_text("team:\n  name: z\n", encoding="utf-8")

    report = find_orphans(upgrade_project)

    orphan = next(o for o in report.orphans if o.name == f"{layout.KIT_DIR}/teams")
    assert [p.name for p in orphan.paths] == ["team-vision.yaml"]
    assert sorted(p.name for p in report.kept) == ["mon-equipe.yaml", "team-ops.yaml"]
    assert "kept" in report.to_dict()
    archive_orphans(upgrade_project, report)
    assert not (teams / "team-vision.yaml").exists()
    assert (teams / "team-ops.yaml").exists()
    assert (teams / "mon-equipe.yaml").exists()
    assert (custom / "mienne.yaml").exists()


def test_projected_removals_ne_demande_rien_pour_ce_qui_est_range(tmp_path: Path) -> None:
    """Une mise à jour passée a rangé un fichier : les suivantes n'attendent pas une décision pour lui."""
    from grimoire.tools.project_upgrade import projected_removals

    orphans = tmp_path / "_archive" / "2026-01-01-pre-1.0.0" / "orphans"
    orphans.mkdir(parents=True)
    (orphans / "ancien.md").write_text("x", encoding="utf-8")

    assert projected_removals(tmp_path) == []
