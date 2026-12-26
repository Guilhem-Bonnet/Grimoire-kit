"""Décider une proposition depuis Piloter, pour chacun des six ``artifact_type``.

Contexte : la matrice de couverture (``docs/cockpit-coverage-matrix.md``,
PR docs(cockpit)) a confronté ``grimoire.proposals`` (six types depuis
l'issue #490 : ``agent``, ``skill``, ``repair``, ``override-migration``,
``memory-link``, ``needs-hosts``) aux tests existants. ``tests/e2e/
test_workspace_proposals.py`` et ``tests/unit/cli/test_cmd_cockpit_
proposals.py`` n'exercent que le type ``agent`` (celui du déclencheur de
non-choix) à travers le cockpit ; les cinq autres n'étaient prouvés qu'au
niveau moteur (``tests/unit/test_project_upgrade.py``, qui appelle
``accept_proposal`` directement) — jamais via un vrai clic dans Piloter, la
route ``POST /api/workspace/proposals/<slug>/accept`` incluse.

Chaque test ci-dessous écrit une proposition avec
``grimoire.proposals.create_manual_proposal`` (la même porte que les nœuds de
jugement du flow d'upgrade utilisent, jamais un YAML à la main qui pourrait
diverger du format réel), puis clique dans l'interface — même doctrine que
``test_workspace_proposals.py``.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from playwright.sync_api import Page

pytest.importorskip("playwright.sync_api", reason="playwright absent — harnais e2e ignoré")

# Spécialités/slugs synthétiques : jamais de collision avec un agent ou un
# skill livré par l'archétype de `real_project`, ni avec les spécialités
# utilisées par les autres modules e2e (`geospatial-indexing`,
# `quantum-annealing-ops` — déjà prises par test_workspace_proposals.py).
SKILL_SLUG = "orbital-mechanics-tuning"
TARGET_AGENT = "security-auditor"  # agent réel de l'archétype, déjà ciblé sans risque par test_workspace_agents.py
NEEDS_HOSTS_SLUG = "hosts-declare-enabled"  # slug fixe imposé par project_upgrade.py — jamais un autre
OVERRIDE_MIGRATION_SPECIALTY = "override-migration-e2e-review-needed"
MEMORY_LINK_SPECIALTY = "memory-link-e2e-no-carrier"
MEMORY_LINK_GONE_SPECIALTY = "memory-link-e2e-carrier-gone"
REPAIR_NO_SUB_SPECIALTY = "repair-e2e-no-substitution"
REPAIR_WITH_SUB_SPECIALTY = "repair-e2e-with-substitution"


def _goto(page: Page, space: str) -> None:
    page.evaluate("(id) => window.GrimoireWorkspace.goto(id)", space)
    page.wait_for_function("(id) => window.GrimoireWorkspace.module === id", arg=space)


def _proposals_section(page: Page):
    return page.locator(".pl-section", has=page.locator("h3", has_text="Propositions"))


def _open_piloter(page: Page) -> None:
    """Recharge puis va sur Piloter — un simple `goto` sur l'espace déjà actif
    est un no-op (`shell.js::goto`), il faut relire le disque à jour."""
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("body[data-ready='1']")
    _goto(page, "piloter")
    page.wait_for_selector(".pl-sheet")


def _row(page: Page, slug: str):
    section = _proposals_section(page)
    section.wait_for()
    return section.locator(f".pl-prop-row[data-proposal='{slug}']")


def _gone(page: Page, slug: str) -> None:
    page.locator(f".pl-prop-row[data-proposal='{slug}']").wait_for(state="detached")


def test_accepter_une_proposition_type_skill_cree_le_fichier_et_l_attache(
    workspace: Page, real_project: Path
) -> None:
    from grimoire.proposals import create_manual_proposal

    dest = real_project / "_grimoire" / "overrides" / "skills" / f"{SKILL_SLUG}.md"
    assert not dest.is_file(), "le skill ne doit pas déjà exister avant ce test"

    create_manual_proposal(
        real_project,
        slug=SKILL_SLUG,
        specialty=SKILL_SLUG,
        artifact_type="skill",
        target_agent=TARGET_AGENT,
        carrier_reason=f"proposé pour {TARGET_AGENT}",
    )

    _open_piloter(workspace)
    row = _row(workspace, SKILL_SLUG)
    row.wait_for()
    assert "savoir-faire" in row.inner_text().lower()
    row.get_by_role("button", name="Accepter").click()

    _gone(workspace, SKILL_SLUG)
    assert dest.is_file(), "accepter un type « skill » doit écrire le fichier skill réel"

    from grimoire.hosts.collect import collect_agents, effective_agent_frontmatter

    agents = list(collect_agents(real_project))
    agent = next(a for a in agents if a.name == TARGET_AGENT)
    skills = effective_agent_frontmatter(real_project, agent).get("skills") or []
    assert SKILL_SLUG in skills, "le skill accepté doit être attaché à l'agent porteur"


def test_accepter_une_proposition_type_needs_hosts_declare_les_hotes_actives(
    workspace: Page, real_project: Path
) -> None:
    """`real_project` est une fixture de session partagée par toute la suite
    e2e (voir la mise en garde de `served_empty`, `conftest.py`) : déclarer
    `hosts.enabled` dessus retentit sur des tests bien plus tard dans la même
    session (`grimoire status`/`grimoire doctor` jugent alors ce projet à
    l'aune de hôtes qu'il n'a jamais vraiment équipés — constaté : la config
    invalide a fait échouer un test de `test_workspace_source.py`, la config
    valide en a fait échouer un autre, « doctor vert » attendu). La route et
    l'UI sont donc bien exercées ci-dessus, mais `project-context.yaml` est
    restauré à l'identique en sortie, quoi qu'il arrive."""
    config_path = real_project / "project-context.yaml"
    original = config_path.read_text(encoding="utf-8")
    try:
        from grimoire.proposals import create_manual_proposal

        create_manual_proposal(
            real_project,
            slug=NEEDS_HOSTS_SLUG,
            specialty=NEEDS_HOSTS_SLUG,
            artifact_type="needs-hosts",
            artifact_ref="claude,copilot",
        )

        _open_piloter(workspace)
        row = _row(workspace, NEEDS_HOSTS_SLUG)
        row.wait_for()
        assert "assistants" in row.inner_text().lower()
        row.get_by_role("button", name="Accepter").click()

        _gone(workspace, NEEDS_HOSTS_SLUG)

        from grimoire.tools._common import load_yaml_roundtrip

        data = load_yaml_roundtrip(config_path)
        assert set(data.get("hosts", {}).get("enabled", [])) >= {"claude", "copilot"}
    finally:
        config_path.write_text(original, encoding="utf-8")


def test_une_proposition_repair_sans_substitution_n_offre_pas_accepter(
    workspace: Page, real_project: Path
) -> None:
    """Une réparation sans substitution évidente serait toujours refusée : la fiche n'offre pas
    « Accepter » ; « Ignorer » la referme."""
    from grimoire.proposals import create_manual_proposal, list_proposals

    create_manual_proposal(
        real_project,
        slug="repair-e2e-no-sub",
        specialty=REPAIR_NO_SUB_SPECIALTY,
        artifact_type="repair",
        carrier_reason="revue nécessaire : aucun remplacement évident trouvé",
        artifact_ref="docs/does-not-matter.md:1 → dead-target",
    )

    _open_piloter(workspace)
    row = _row(workspace, "repair-e2e-no-sub")
    row.wait_for()
    assert row.get_by_role("button", name="Accepter").count() == 0, (
        "une réparation sans substitution évidente ne doit jamais offrir « Accepter »"
    )
    row.get_by_role("button", name="Ignorer").click()
    _gone(workspace, "repair-e2e-no-sub")
    proposals = {p.slug: p for p in list_proposals(real_project, sync=False)}
    assert proposals["repair-e2e-no-sub"].status == "rejected"


def test_accepter_une_proposition_repair_avec_substitution_corrige_le_fichier(
    workspace: Page, real_project: Path
) -> None:
    from grimoire.core import layout
    from grimoire.proposals import create_manual_proposal

    # Un vrai fichier du kit, cité à son ancienne place : la seule correction que Grimoire accepte d'écrire.
    kit = layout.kit_dir(real_project)
    moved = min(kit.rglob("*.md")).relative_to(kit).as_posix()
    old, new = f"{layout.LEGACY_KIT_ROOTS[0]}/{moved}", f"{layout.KIT_DIR}/{moved}"
    fixture = real_project / "docs" / "_coverage_repair_fixture_e2e.md"
    fixture.parent.mkdir(parents=True, exist_ok=True)
    fixture.write_text(f"Voir {old} pour le détail.\n", encoding="utf-8")

    create_manual_proposal(
        real_project,
        slug="repair-e2e-with-sub",
        specialty=REPAIR_WITH_SUB_SPECIALTY,
        artifact_type="repair",
        carrier_reason=f"substitution évidente : {old} -> {new}",
        artifact_ref=f"docs/_coverage_repair_fixture_e2e.md:1 → {old}",
    )

    _open_piloter(workspace)
    row = _row(workspace, "repair-e2e-with-sub")
    row.wait_for()
    row.get_by_role("button", name="Accepter").click()

    _gone(workspace, "repair-e2e-with-sub")
    assert fixture.read_text(encoding="utf-8") == f"Voir {new} pour le détail.\n"


def test_une_migration_override_en_revue_passe_par_l_assistant(
    workspace: Page, real_project: Path
) -> None:
    """Sans « conversion sûre » dans `carrier_reason`, l'acceptation serait toujours refusée : la ligne dit ce
    qu'il y a à comparer et « Demander à l’assistant » prépare la question dans la conversation."""
    from grimoire.core import layout
    from grimoire.proposals import create_manual_proposal, list_proposals

    # Précondition réelle d'une migration en revue : un override COMPLET (non
    # partiel) existe. Depuis #681 une proposition dont l'override est déjà
    # `extends: kit` est « résolue » — or `real_project` est partagé et le test
    # d'attache de skill écrit un override partiel pour TARGET_AGENT. On dédie
    # donc un agent à ce scénario plutôt que de dépendre de l'ordre des tests.
    migration_agent = "e2e-migration-review"
    override = layout.overrides_dir(real_project) / layout.AGENTS_SUBDIR / f"{migration_agent}.md"
    override.parent.mkdir(parents=True, exist_ok=True)
    override.write_text(f'---\nname: "{migration_agent}"\n---\n\nCorps complet divergent.\n', encoding="utf-8")

    slug = "override-migration-e2e"
    create_manual_proposal(
        real_project,
        slug=slug,
        specialty=OVERRIDE_MIGRATION_SPECIALTY,
        artifact_type="override-migration",
        target_agent=migration_agent,
        carrier_reason="revue nécessaire : divergence non triviale",
    )

    _open_piloter(workspace)
    row = _row(workspace, slug)
    row.wait_for()
    assert row.get_by_role("button", name="Accepter").count() == 0
    assert "les deux sont à comparer" in row.inner_text()
    row.get_by_role("button", name="Demander à l’assistant").click()
    workspace.wait_for_function("() => window.GrimoireWorkspace.module === 'assistant'")
    workspace.wait_for_function(
        "(slug) => document.querySelector('#as-input')?.value.includes(`(Proposition ${slug})`)", arg=slug
    )

    _goto(workspace, "piloter")
    row = _row(workspace, slug)
    row.get_by_role("button", name="Ignorer").click()
    _gone(workspace, slug)
    proposals = {p.slug: p for p in list_proposals(real_project, sync=False)}
    assert proposals[slug].status == "rejected"
    override.unlink(missing_ok=True)


def test_les_anciennes_propositions_impossibles_a_accepter_ne_sont_plus_montrees(
    workspace: Page, real_project: Path
) -> None:
    """Une note sans agent et des commandes à déclarer à la main : écrites par une ancienne version, elles se
    referment seules et ne sont pas montrées."""
    from grimoire.proposals import create_manual_proposal, list_proposals, reject_proposal

    create_manual_proposal(
        real_project,
        slug="memory-link-e2e",
        specialty=MEMORY_LINK_SPECIALTY,
        artifact_type="memory-link",
        carrier_reason="aucun porteur plausible : à placer à la main",
        artifact_ref="_grimoire/_memory/some-fiche.md",
    )
    create_manual_proposal(
        real_project,
        slug="needs-declare-commands",
        specialty="needs-declare-commands",
        artifact_type="needs-hosts",
        artifact_ref="tests",
    )
    create_manual_proposal(
        real_project, slug="temoin-e2e", specialty="temoin-e2e", artifact_type="skill", target_agent=TARGET_AGENT
    )

    try:
        _open_piloter(workspace)
        _row(workspace, "temoin-e2e").wait_for()
        assert _row(workspace, "memory-link-e2e").count() == 0
        assert _row(workspace, "needs-declare-commands").count() == 0
        statuses = {p.slug: p.status for p in list_proposals(real_project)}
        assert statuses["memory-link-e2e"] == "resolved"
        assert statuses["needs-declare-commands"] == "resolved"
    finally:
        reject_proposal(real_project, "temoin-e2e")


def test_une_acceptation_refusee_affiche_le_motif_sur_la_ligne(
    workspace: Page, real_project: Path
) -> None:
    """Un refus que seul le disque révèle (porteur nommé mais disparu) ne peut
    pas être prédit : « Accepter » reste offert, et son refus s'affiche sur
    la ligne même, visible, dans une zone `role="status"` — plus jamais dans
    la Console que la coque ne montre plus (P62). Le bouton redevient
    utilisable, la proposition reste en attente."""
    from grimoire.proposals import create_manual_proposal, list_proposals

    slug = "memory-link-e2e-porteur-disparu"
    create_manual_proposal(
        real_project,
        slug=slug,
        specialty=MEMORY_LINK_GONE_SPECIALTY,
        artifact_type="memory-link",
        target_agent="agent-disparu-e2e",
        carrier_reason="porteur par mot entier : agent-disparu-e2e",
        artifact_ref="_grimoire/_memory/decisions-log.md",
    )

    _open_piloter(workspace)
    row = _row(workspace, slug)
    row.wait_for()
    accept = row.get_by_role("button", name="Accepter")
    accept.click()

    status = row.locator("[role='status']")
    status.filter(has_text="agent porteur introuvable").wait_for()
    assert status.is_visible(), "le refus doit se lire sur la ligne, pas dans un panneau masqué"
    assert status.get_attribute("aria-live") == "polite"
    assert "Refusé" in status.inner_text()
    assert accept.is_enabled(), "le bouton redevient utilisable après le refus"
    assert accept.inner_text() == "Accepter"

    proposals = {p.slug: p for p in list_proposals(real_project, sync=False)}
    assert proposals[slug].status == "pending", "un refus ne marque jamais la proposition acceptée"
    row.get_by_role("button", name="Refuser").click()
    _gone(workspace, slug)
