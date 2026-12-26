"""Le déclencheur de propositions d'artefact (issue #395).

Critère d'arrêt de l'issue, décliné en tests unitaires : deux non-choix sur
la même spécialité produisent une proposition, un seul n'en produit pas ;
`accept` écrit un agent réel dans `overrides`, valide pour la garde de
distinction et visible dans la carte des agents installés ; `reject` retire
la proposition et un troisième non-choix ne la refait pas apparaître (il
faut que le compte double depuis le refus) ; un journal absent ne produit ni
proposition ni erreur.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from grimoire.core.standard_generation import PROPOSALS_DIR, TRACES_DIR
from grimoire.hosts.decisions import record_agent_miss
from grimoire.proposals import (
    _proposal_path,
    _save_proposal,
    accept_proposal,
    count_pending,
    list_proposals,
    reject_proposal,
    sync_proposals,
)
from grimoire.tools.agent_creation import create_agent_file


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Minimal Grimoire project — same shape as ``tests/unit/mcp/test_server.py``."""
    (tmp_path / "project-context.yaml").write_text(
        "project:\n"
        "  name: test-proposals\n"
        "  type: webapp\n"
        "user:\n"
        "  name: Guilhem\n"
        "  language: Français\n"
        "  skill_level: expert\n"
        "agents:\n"
        "  archetype: minimal\n",
        encoding="utf-8",
    )
    return tmp_path


def _miss(project: Path, *, specialty: str, category: str = "infra", fallback: str = "") -> None:
    record_agent_miss(project, category=category, specialty=specialty, fallback_agent=fallback)


# ── Le seuil — jamais au premier non-choix ──────────────────────────────────


def test_a_single_miss_produces_no_proposal(project: Path) -> None:
    _miss(project, specialty="terraform")
    assert list_proposals(project) == []


def test_two_misses_on_the_same_specialty_produce_one_proposal(project: Path) -> None:
    _miss(project, specialty="terraform")
    _miss(project, specialty="terraform")
    proposals = list_proposals(project)
    assert len(proposals) == 1
    assert proposals[0].specialty == "terraform"
    assert proposals[0].status == "pending"
    assert proposals[0].count == 2


def test_an_unnameable_specialty_never_becomes_a_proposal(project: Path) -> None:
    _miss(project, specialty="", category="design")
    _miss(project, specialty="", category="design")
    assert list_proposals(project) == []


def test_the_threshold_is_configurable_but_never_one(project: Path) -> None:
    (project / "project-context.yaml").write_text(
        (project / "project-context.yaml").read_text(encoding="utf-8") + "proposals:\n  threshold: 1\n",
        encoding="utf-8",
    )
    _miss(project, specialty="terraform")
    # threshold: 1 est clampé à 2 — jamais de proposition sur un seul non-choix.
    assert list_proposals(project) == []


def test_a_higher_configured_threshold_delays_the_proposal(project: Path) -> None:
    (project / "project-context.yaml").write_text(
        (project / "project-context.yaml").read_text(encoding="utf-8") + "proposals:\n  threshold: 3\n",
        encoding="utf-8",
    )
    _miss(project, specialty="terraform")
    _miss(project, specialty="terraform")
    assert list_proposals(project) == []
    _miss(project, specialty="terraform")
    assert len(list_proposals(project)) == 1


# ── Type d'artefact — doctrine skill/agent ──────────────────────────────────


def test_no_fallback_agent_ever_observed_proposes_an_agent(project: Path) -> None:
    _miss(project, specialty="terraform")
    _miss(project, specialty="terraform")
    proposal = list_proposals(project)[0]
    assert proposal.artifact_type == "agent"
    assert proposal.slug == "terraform-specialist"


def test_a_fallback_agent_observed_proposes_an_attachable_skill(project: Path) -> None:
    _miss(project, specialty="chaos-engineering", fallback="generic-dev")
    _miss(project, specialty="chaos-engineering", fallback="generic-dev")
    proposal = list_proposals(project)[0]
    assert proposal.artifact_type == "skill"
    assert proposal.target_agent == "generic-dev"


# ── Porteur — la persona d'entrée n'est jamais porteuse (issue #402) ────────


def _write_agent(
    project: Path, name: str, *, use_when: str = "", tools: str = "", skills: tuple[str, ...] = ()
) -> None:
    """A declared agent file with an optional employment clause and tools —
    enough for :func:`grimoire.proposals._category_carrier` to see it."""
    dest = project / "_grimoire" / "overrides" / "agents" / f"{name}.md"
    dest.parent.mkdir(parents=True, exist_ok=True)
    lines = ["---", f'name: "{name}"', 'description: "Agent générique de test"']
    if use_when:
        lines.append(f'use_when: "{use_when}"')
    if tools:
        lines.append(f'tools: "{tools}"')
    if skills:
        rendered = ", ".join(f"'{s}'" for s in skills)
        lines.append(f"skills: [{rendered}]")
    lines.append("---")
    lines.append("")
    lines.append("Corps.")
    dest.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_skill(project: Path, slug: str) -> None:
    """A minimal project-tier skill definition, so its slug resolves for
    :func:`grimoire.hosts.collect.collect_skills` (mirrors the scaffolder's
    archetype-shipped skills, issue #375)."""
    dest = project / "_grimoire" / "overrides" / "skills" / f"{slug}.md"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(f"---\nname: {slug}\ndescription: Skill de test {slug}\n---\nCorps.\n", encoding="utf-8")


def test_a_fallback_that_is_the_entry_persona_with_no_carrier_proposes_an_agent(project: Path) -> None:
    # Le concierge (persona d'entrée par défaut) est le repli observé, mais
    # aucun agent déclaré ne couvre la catégorie « infra » — pas de porteur.
    _miss(project, specialty="ansible-homelab", category="infra", fallback="concierge")
    _miss(project, specialty="ansible-homelab", category="infra", fallback="concierge")
    proposal = list_proposals(project)[0]
    assert proposal.artifact_type == "agent"
    assert proposal.fallback_agent == "concierge"  # le fait brut reste enregistré
    assert proposal.carrier_reason == "persona d'entrée exclue, aucun porteur : agent"


def test_a_fallback_that_is_the_entry_persona_with_one_carrier_proposes_a_skill(project: Path) -> None:
    _write_agent(project, "infra-ops", use_when="Une demande infra ou d'exploitation.")
    _miss(project, specialty="ansible-homelab", category="infra", fallback="concierge")
    _miss(project, specialty="ansible-homelab", category="infra", fallback="concierge")
    proposal = list_proposals(project)[0]
    assert proposal.artifact_type == "skill"
    assert proposal.target_agent == "infra-ops"
    assert proposal.fallback_agent == "concierge"
    assert proposal.carrier_reason == "porteur par catégorie : infra-ops"


def test_un_agent_a_soi_est_porteur_par_sa_seule_description(project: Path) -> None:
    """`grimoire add` n'écrit pas de `use_when` : la phrase qui décrit l'agent dit déjà quand l'appeler."""
    create_agent_file(project, "maison", description="S'occupe de toute demande infra de la maison.")
    _miss(project, specialty="ansible-homelab", category="infra", fallback="concierge")
    _miss(project, specialty="ansible-homelab", category="infra", fallback="concierge")
    proposal = list_proposals(project)[0]
    assert (proposal.artifact_type, proposal.target_agent) == ("skill", "maison")


def test_carrier_resolution_survives_a_candidate_with_attached_skills(project: Path) -> None:
    """Régression #423 : le porteur par catégorie ne doit plus se taire

    dès qu'un agent du projet déclare des skills. ``_category_carrier``
    appelle ``collect_agents`` sans lui passer d'inventaire — avant le
    correctif, ``known_skills`` non fourni retombait sur un ensemble vide,
    donc *tout* agent avec un ``skills:`` attaché (même un candidat sans
    rapport avec la catégorie observée) faisait échouer la collecte, que
    ``_category_carrier`` avale en silence (``except Exception: return ""``)
    — perdant le porteur et proposant un agent neuf au lieu d'un skill
    attaché à ``infra-ops``.
    """
    _write_skill(project, "some-attached-skill")
    _write_agent(project, "infra-ops", use_when="Une demande infra ou d'exploitation.", skills=("some-attached-skill",))
    _miss(project, specialty="ansible-homelab", category="infra", fallback="concierge")
    _miss(project, specialty="ansible-homelab", category="infra", fallback="concierge")
    proposal = list_proposals(project)[0]
    assert proposal.artifact_type == "skill"
    assert proposal.target_agent == "infra-ops"
    assert proposal.carrier_reason == "porteur par catégorie : infra-ops"


def test_two_agents_covering_the_category_proposes_an_agent(project: Path) -> None:
    _write_agent(project, "infra-ops", use_when="Une demande infra ou d'exploitation.")
    _write_agent(project, "infra-support", use_when="Support infra de premier niveau.")
    _miss(project, specialty="ansible-homelab", category="infra", fallback="concierge")
    _miss(project, specialty="ansible-homelab", category="infra", fallback="concierge")
    proposal = list_proposals(project)[0]
    assert proposal.artifact_type == "agent"
    assert proposal.carrier_reason == "persona d'entrée exclue, aucun porteur : agent"


def test_category_matching_is_by_whole_word_not_substring(project: Path) -> None:
    # « ci » est une sous-chaîne de « spécifique » — un match par
    # sous-chaîne le prendrait à tort pour un porteur de la catégorie « ci ».
    _write_agent(project, "produit-generaliste", use_when="Une demande spécifique au produit.")
    _miss(project, specialty="pipeline-ci", category="ci", fallback="concierge")
    _miss(project, specialty="pipeline-ci", category="ci", fallback="concierge")
    proposal = list_proposals(project)[0]
    assert proposal.artifact_type == "agent"
    assert proposal.carrier_reason == "persona d'entrée exclue, aucun porteur : agent"


def test_an_ordinary_fallback_agent_is_used_directly_unchanged(project: Path) -> None:
    # Un agent de repli qui n'est pas la persona d'entrée reste utilisé tel
    # quel, même sans use_when déclaré et même si son nom ne matche aucun
    # agent réellement collecté — la règle #402 ne change rien à ce cas.
    _miss(project, specialty="chaos-engineering", category="infra", fallback="generic-dev")
    _miss(project, specialty="chaos-engineering", category="infra", fallback="generic-dev")
    proposal = list_proposals(project)[0]
    assert proposal.artifact_type == "skill"
    assert proposal.target_agent == "generic-dev"
    assert proposal.carrier_reason == "repli observé"


def _write_installed_agent(project: Path, name: str) -> None:
    dest = project / "_grimoire" / "overrides" / "agents" / f"{name}.md"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(
        f'---\nname: "{name}"\ndescription: "Agent générique de test"\n---\n\nCorps.\n',
        encoding="utf-8",
    )


def test_accepting_a_skill_proposal_writes_it_and_attaches_it_to_the_fallback(project: Path) -> None:
    _write_installed_agent(project, "generic-dev")
    _miss(project, specialty="chaos-engineering", fallback="generic-dev")
    _miss(project, specialty="chaos-engineering", fallback="generic-dev")
    proposal = list_proposals(project)[0]

    result = accept_proposal(project, proposal.slug)
    assert result["ok"] is True

    skill_path = project / "_grimoire" / "overrides" / "skills" / "chaos-engineering.md"
    assert skill_path.is_file()

    agent_path = project / "_grimoire" / "overrides" / "agents" / "generic-dev.md"
    assert "skills:" in agent_path.read_text(encoding="utf-8")
    assert "chaos-engineering" in agent_path.read_text(encoding="utf-8")


def test_accepting_a_skill_proposal_without_the_fallback_agent_installed_is_refused(project: Path) -> None:
    _miss(project, specialty="chaos-engineering", fallback="ghost-agent")
    _miss(project, specialty="chaos-engineering", fallback="ghost-agent")
    proposal = list_proposals(project)[0]

    result = accept_proposal(project, proposal.slug)
    assert result["ok"] is False
    skill_path = project / "_grimoire" / "overrides" / "skills" / "chaos-engineering.md"
    assert not skill_path.is_file(), "un échec d'attachement ne doit pas laisser un fichier orphelin"


# ── Accepter ─────────────────────────────────────────────────────────────────


def test_accepting_an_agent_proposal_writes_a_real_override_file(project: Path) -> None:
    _miss(project, specialty="terraform")
    _miss(project, specialty="terraform")
    proposal = list_proposals(project)[0]

    result = accept_proposal(project, proposal.slug)
    assert result["ok"] is True

    dest = project / "_grimoire" / "overrides" / "agents" / "terraform-specialist.md"
    assert dest.is_file()
    content = dest.read_text(encoding="utf-8")
    assert 'name: "terraform-specialist"' in content
    assert "terraform" in content  # use_when/dont_use_when mentionnent la spécialité

    from grimoire.core.integrity import installed_agent_tags

    assert "terraform-specialist" in installed_agent_tags(project)

    # La proposition ne réapparaît plus comme « en attente ».
    refreshed = list_proposals(project)
    assert next(p for p in refreshed if p.slug == proposal.slug).status == "accepted"
    assert count_pending(project) == 0


def test_un_agent_accepte_est_livre_avec_la_phrase_qui_dit_quand_l_appeler(project: Path) -> None:
    """Il n'existait que dans les fichiers de Grimoire : l'assistant ne pouvait pas l'appeler."""
    config = project / "project-context.yaml"
    config.write_text(config.read_text(encoding="utf-8") + 'hosts:\n  enabled: ["claude"]\n', encoding="utf-8")
    _miss(project, specialty="terraform")
    _miss(project, specialty="terraform")
    assert accept_proposal(project, list_proposals(project)[0].slug)["ok"] is True

    delivered = (project / ".claude" / "agents" / "terraform-specialist.md").read_text(encoding="utf-8")
    assert "Spécialiste de « terraform » (infra). À appeler dès qu'une demande porte sur ce sujet." in delivered


def test_un_type_de_proposition_inconnu_est_refuse(project: Path) -> None:
    """Écrite par une version plus récente, elle créait un agent au hasard."""
    _miss(project, specialty="terraform")
    _miss(project, specialty="terraform")
    newer = replace(list_proposals(project)[0], slug="un-dessin", artifact_type="dessin")
    _save_proposal(_proposal_path(project, "un-dessin"), newer)

    refused = accept_proposal(project, "un-dessin")
    assert refused == {"ok": False, "error": "type de proposition inconnu : dessin"}
    assert not (project / "_grimoire" / "overrides" / "agents").exists()


def test_accepting_twice_is_an_explicit_noop_the_second_time(project: Path) -> None:
    _miss(project, specialty="terraform")
    _miss(project, specialty="terraform")
    proposal = list_proposals(project)[0]
    accept_proposal(project, proposal.slug)
    second = accept_proposal(project, proposal.slug)
    # Idempotent depuis #681 : un no-op explicite, pas une erreur.
    assert second["ok"] is True
    assert second["status"] == "already-resolved"


def test_accepting_an_unknown_slug_is_an_honest_refusal(project: Path) -> None:
    result = accept_proposal(project, "does-not-exist")
    assert result["ok"] is False
    assert "introuvable" in result["error"]


# ── Refuser ──────────────────────────────────────────────────────────────────


def test_rejecting_removes_it_from_the_pending_count(project: Path) -> None:
    _miss(project, specialty="terraform")
    _miss(project, specialty="terraform")
    proposal = list_proposals(project)[0]

    result = reject_proposal(project, proposal.slug)
    assert result["ok"] is True
    assert count_pending(project) == 0


def test_a_third_miss_right_after_a_reject_does_not_resurrect_it(project: Path) -> None:
    _miss(project, specialty="terraform")
    _miss(project, specialty="terraform")
    proposal = list_proposals(project)[0]
    reject_proposal(project, proposal.slug)

    _miss(project, specialty="terraform")  # troisième non-choix
    proposals = sync_proposals(project)
    assert len(proposals) == 1
    assert proposals[0].status == "rejected"
    assert count_pending(project) == 0


def _proposal_mtimes(project: Path) -> dict[str, int]:
    proposals_dir = project / PROPOSALS_DIR
    if not proposals_dir.is_dir():
        return {}
    return {p.name: p.stat().st_mtime_ns for p in proposals_dir.glob("*.yaml")}


def test_a_second_sync_with_nothing_new_does_not_touch_proposal_files(project: Path) -> None:
    """Issue #548 — ``sync_proposals`` réécrivait chaque fichier de
    proposition en attente ou rejetée à CHAQUE appel, même quand rien
    n'avait changé (branches ``refresh_pending`` et ``keep_rejected``). Cette
    écriture systématique bouge la mtime du dossier de propositions, or
    c'est exactement ce que surveille la signature de ``proposals_view``
    (:mod:`grimoire.tools.view_cache`) : le cache s'auto-invalide à chaque
    lecture et ne peut jamais faire hit — mesuré en conditions réelles à
    0,46s puis 0,52s puis 0,49s, jamais caché. Une seconde synchronisation
    sans nouveau non-choix entre les deux doit laisser les fichiers
    identiques, mtime comprise.
    """
    _miss(project, specialty="terraform")
    _miss(project, specialty="terraform")
    sync_proposals(project)  # première synchronisation — crée le fichier pending
    before = _proposal_mtimes(project)
    assert before  # le fichier a bien été créé

    sync_proposals(project)  # rien de nouveau dans le journal entre les deux appels
    after = _proposal_mtimes(project)
    assert after == before


def test_a_second_sync_of_a_rejected_proposal_with_nothing_new_does_not_touch_it(project: Path) -> None:
    """Même garde que ci-dessus, branche ``keep_rejected``."""
    _miss(project, specialty="terraform")
    _miss(project, specialty="terraform")
    proposal = list_proposals(project)[0]
    reject_proposal(project, proposal.slug)

    before = _proposal_mtimes(project)
    assert before

    sync_proposals(project)  # aucun non-choix supplémentaire depuis le refus
    after = _proposal_mtimes(project)
    assert after == before


def test_doubling_the_count_since_the_reject_brings_it_back(project: Path) -> None:
    _miss(project, specialty="terraform")
    _miss(project, specialty="terraform")
    proposal = list_proposals(project)[0]
    reject_proposal(project, proposal.slug)  # rejeté au compte 2 — il faut 4 pour réapparaître

    _miss(project, specialty="terraform")  # 3
    _miss(project, specialty="terraform")  # 4
    proposals = sync_proposals(project)
    assert len(proposals) == 1
    assert proposals[0].status == "pending"
    assert count_pending(project) == 1


# ── Absence de journal ───────────────────────────────────────────────────────


def test_an_absent_ledger_produces_neither_proposal_nor_error(project: Path) -> None:
    assert list_proposals(project) == []
    assert count_pending(project) == 0


def test_an_unwritable_ledger_never_breaks_the_read(project: Path) -> None:
    traces_dir = project / TRACES_DIR
    traces_dir.parent.mkdir(parents=True, exist_ok=True)
    traces_dir.write_text("pas un dossier", encoding="utf-8")
    assert sync_proposals(project) == []  # ne lève pas
