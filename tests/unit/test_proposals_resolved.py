"""Etat « résolu » des propositions du flow de mise à jour (issue #681).

Quatre défauts relevés sur un projet réel : une proposition dont la condition
est satisfaite à la main restait ``pending`` à jamais ; accepter
``hosts-declare-enabled`` écrasait ``hosts.enabled`` ; un second ``accept``
n'était pas un no-op ; un message citait ``grimoire upgrade-flow status``,
commande inexistante.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from grimoire.core import layout
from grimoire.core.override_drift import compute_kit_source_hash
from grimoire.proposals import (
    accept_proposal,
    count_pending,
    create_manual_proposal,
    list_proposals,
)
from grimoire.tools._common import load_yaml


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "project-context.yaml").write_text(
        "project:\n  name: p\n  type: webapp\n"
        "user:\n  name: G\n  language: Français\n  skill_level: expert\n"
        "agents:\n  archetype: minimal\n",
        encoding="utf-8",
    )
    return tmp_path


def _declare_hosts(project: Path, hosts: list[str]) -> None:
    cfg = project / "project-context.yaml"
    cfg.write_text(
        cfg.read_text(encoding="utf-8") + "hosts:\n  enabled: [" + ", ".join(hosts) + "]\n",
        encoding="utf-8",
    )


def _hosts_proposal(project: Path, detected: str) -> None:
    create_manual_proposal(
        project,
        slug="hosts-declare-enabled",
        specialty="hôtes détectés",
        artifact_type="needs-hosts",
        artifact_ref=detected,
    )


def _status(project: Path, slug: str) -> str:
    return next(p.status for p in list_proposals(project) if p.slug == slug)


# ── 1. état « résolu » ───────────────────────────────────────────────────────


def test_override_migration_deja_partielle_devient_resolved_au_listing(project: Path) -> None:
    agents = layout.overrides_dir(project) / layout.AGENTS_SUBDIR
    agents.mkdir(parents=True)
    (agents / "dev.md").write_text("---\nname: dev\nextends: kit\n---\n", encoding="utf-8")
    create_manual_proposal(
        project,
        slug="override-migration-dev",
        specialty="override dev",
        artifact_type="override-migration",
        target_agent="dev",
        carrier_reason="conversion sûre : copie identique",
    )
    listed = {p.slug: p for p in list_proposals(project)}
    resolved = listed["override-migration-dev"]
    assert resolved.status == "resolved"
    assert resolved.resolved_at
    assert "partiel" in resolved.resolved_reason
    assert count_pending(project) == 0


@pytest.mark.parametrize("change", ["Corps.\nMa règle.\n", "Corps.\n"])
def test_une_copie_que_la_personne_a_changee_n_a_plus_rien_a_revoir(project: Path, change: str) -> None:
    """« Accepter » restait proposé, et échouait à chaque fois : la copie est devenue l'agent de la personne."""
    kit = layout.kit_dir(project) / layout.AGENTS_SUBDIR / "dev.md"
    mine = layout.overrides_dir(project) / layout.AGENTS_SUBDIR / "dev.md"
    for folder in (kit.parent, mine.parent):
        folder.mkdir(parents=True)
    kit.write_text("---\nname: dev\n---\nCorps.\n", encoding="utf-8")
    stamp = f'kit_source_hash: "{compute_kit_source_hash(kit)}"\n'
    mine.write_text(f"---\n{stamp}name: dev\n---\nCorps.\n", encoding="utf-8")
    create_manual_proposal(
        project, slug="override-migration-dev", specialty="copie dev", artifact_type="override-migration",
        target_agent="dev", carrier_reason="conversion sûre : copie identique",
    )
    assert _status(project, "override-migration-dev") == "pending"

    mine.write_text(f"---\n{stamp}name: dev\nicon: à moi  # et ce commentaire\n---\n{change}", encoding="utf-8")
    assert _status(project, "override-migration-dev") == "resolved"


def test_des_assistants_deja_declares_referment_la_proposition(project: Path) -> None:
    _declare_hosts(project, ["claude", "codex"])
    _hosts_proposal(project, "claude")
    assert _status(project, "hosts-declare-enabled") == "resolved"


@pytest.mark.parametrize(
    ("slug", "kind", "ref"),
    [
        ("memory-link-decisions-log-md", "memory-link", "_grimoire/_memory/decisions-log.md"),
        ("needs-declare-commands", "needs-hosts", "test-runner"),
    ],
)
def test_une_ancienne_proposition_sans_rien_a_accepter_se_referme(project: Path, slug: str, kind: str, ref: str) -> None:
    """Les mises à jour d'avant en écrivaient quatre par projet neuf, et la seule réponse possible était « Refuser »."""
    create_manual_proposal(project, slug=slug, specialty="s", artifact_type=kind, artifact_ref=ref)
    assert count_pending(project) == 0
    assert _status(project, slug) == "resolved"
    assert accept_proposal(project, slug)["status"] == "already-resolved"


def test_une_condition_non_satisfaite_reste_pending(project: Path) -> None:
    _declare_hosts(project, ["codex"])
    _hosts_proposal(project, "claude")
    assert _status(project, "hosts-declare-enabled") == "pending"


def test_une_proposition_resolue_se_rouvre_si_le_flow_la_repropose(project: Path) -> None:
    _declare_hosts(project, ["claude"])
    _hosts_proposal(project, "claude")
    assert _status(project, "hosts-declare-enabled") == "resolved"
    cfg = project / "project-context.yaml"
    cfg.write_text(cfg.read_text(encoding="utf-8").replace("hosts:\n  enabled: [claude]\n", ""), encoding="utf-8")
    _hosts_proposal(project, "claude")
    assert _status(project, "hosts-declare-enabled") == "pending"


# ── 2. accept hosts fusionne ─────────────────────────────────────────────────


def test_accept_hosts_ne_retire_pas_un_hote_deja_declare(project: Path) -> None:
    _declare_hosts(project, ["codex"])
    _hosts_proposal(project, "claude,codex")

    result = accept_proposal(project, "hosts-declare-enabled")

    assert result["ok"] is True, result
    assert load_yaml(project / "project-context.yaml")["hosts"]["enabled"] == ["codex", "claude"]


def test_accept_hosts_avec_declaration_superieure_a_la_detection_ne_perd_rien(project: Path) -> None:
    _declare_hosts(project, ["claude", "codex"])
    _hosts_proposal(project, "claude")

    result = accept_proposal(project, "hosts-declare-enabled")

    assert result["ok"] is True, result
    assert load_yaml(project / "project-context.yaml")["hosts"]["enabled"] == ["claude", "codex"]


# ── 3. accept idempotent ─────────────────────────────────────────────────────


def test_second_accept_est_un_noop_explicite(project: Path) -> None:
    _hosts_proposal(project, "claude")
    first = accept_proposal(project, "hosts-declare-enabled")
    assert first["ok"] is True, first
    before = (project / "project-context.yaml").read_text(encoding="utf-8")

    second = accept_proposal(project, "hosts-declare-enabled")

    assert second["ok"] is True
    assert second["status"] == "already-resolved"
    assert (project / "project-context.yaml").read_text(encoding="utf-8") == before


def test_accept_d_une_proposition_resolue_est_already_resolved(project: Path) -> None:
    agents = layout.overrides_dir(project) / layout.AGENTS_SUBDIR
    agents.mkdir(parents=True)
    (agents / "dev.md").write_text("---\nname: dev\nextends: kit\n---\n", encoding="utf-8")
    create_manual_proposal(
        project,
        slug="override-migration-dev",
        specialty="override dev",
        artifact_type="override-migration",
        target_agent="dev",
        carrier_reason="conversion sûre : copie identique",
    )
    result = accept_proposal(project, "override-migration-dev")
    assert result["ok"] is True, result
    assert result["status"] == "already-resolved"


# ── 4. plus de renvoi vers une commande inexistante ──────────────────────────


def test_aucun_fichier_src_ne_cite_upgrade_flow_status() -> None:
    src = Path(__file__).resolve().parents[2] / "src"
    offenders = [
        str(p.relative_to(src))
        for p in src.rglob("*")
        if p.is_file() and p.suffix in {".py", ".md", ".yaml", ".yml", ".txt", ".j2", ".tmpl"}
        and "upgrade-flow status" in p.read_text(encoding="utf-8", errors="ignore")
    ]
    assert offenders == []


# ── réserves de la revue (E2E #683) ──────────────────────────────────────────


def test_override_absent_ne_resout_pas_une_migration_en_revue(project: Path) -> None:
    create_manual_proposal(
        project,
        slug="override-migration-dev",
        specialty="override dev",
        artifact_type="override-migration",
        target_agent="dev",
        carrier_reason="revue nécessaire : divergence non triviale",
    )
    assert _status(project, "override-migration-dev") == "pending"


def test_le_comptage_ne_persiste_rien_mais_le_listing_explicite_oui(project: Path) -> None:
    _declare_hosts(project, ["claude"])
    _hosts_proposal(project, "claude")
    path = project / "_grimoire-output" / "proposals" / "hosts-declare-enabled.yaml"
    before = path.read_text(encoding="utf-8")

    assert count_pending(project) == 0
    assert list_proposals(project, sync=False)[0].status == "resolved"
    assert path.read_text(encoding="utf-8") == before  # lecture : rien d'écrit

    assert list_proposals(project)[0].status == "resolved"
    assert path.read_text(encoding="utf-8") != before  # listing explicite : persisté
