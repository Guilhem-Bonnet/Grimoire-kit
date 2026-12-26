"""Ce qu'une proposition dit à la personne : la même phrase dans le cockpit, « À traiter » et le terminal."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from grimoire.cli.app import app
from grimoire.proposal_words import proposal_words
from grimoire.proposals import Proposal, create_manual_proposal

SAFE = "conversion sûre : le corps de l'override est identique à celui du kit"
MOVED = "substitution évidente : _bmad/a.md -> _grimoire/kit/a.md"


def _proposal(**fields: object) -> Proposal:
    base: dict[str, object] = {"slug": "p", "specialty": "terraform", "artifact_type": "agent", "status": "pending", "count": 2}
    return Proposal(**{**base, **fields})  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("fields", "title", "what"),
    [
        ({}, "Un agent pour « terraform »", "2 demandes n'ont trouvé aucun agent fait pour ça. Accepter crée cet agent."),
        ({"artifact_type": "skill", "target_agent": "dev", "count": 1}, "Un savoir-faire « terraform »",
         "1 demande n'a trouvé aucun agent fait pour ça. Accepter l'ajoute à l'agent dev."),
        ({"artifact_type": "skill"}, "Un savoir-faire « terraform »", "Reste à choisir l'agent"),
        ({"artifact_type": "memory-link", "target_agent": "ops", "artifact_ref": "notes/dns.md"},
         "Une note pour l'agent ops", "Accepter ajoute notes/dns.md"),
        ({"artifact_type": "override-migration", "target_agent": "ops", "carrier_reason": SAFE},
         "Ta copie de l'agent ops", "Accepter ne garde que tes réglages"),
        ({"artifact_type": "override-migration", "target_agent": "ops", "carrier_reason": "revue nécessaire : l. 3"},
         "Ta copie de l'agent ops", "les deux sont à comparer"),
        ({"artifact_type": "override-migration", "target_agent": "ops", "carrier_reason": "réglages à toi : perdrait icon"},
         "Ta copie de l'agent ops", "Son texte est encore celui de Grimoire, mais elle porte des réglages"),
        ({"artifact_type": "needs-hosts", "slug": "hosts-declare-enabled", "artifact_ref": "claude,codex,autre"},
         "Tes assistants", "Grimoire a trouvé : Claude Code, Codex, autre."),
        ({"artifact_type": "repair", "artifact_ref": "docs/a.md:3 → _bmad/a.md", "carrier_reason": MOVED},
         "Un lien à corriger dans docs/a.md:3", "Accepter écrit la nouvelle adresse"),
        ({"artifact_type": "repair", "artifact_ref": "docs/a.md:3 → b.md", "carrier_reason": "revue"},
         "Un lien cassé dans docs/a.md:3", "Il mène à b.md, qui n'existe plus."),
        ({"artifact_type": "repair", "artifact_ref": "hooks: cassés", "carrier_reason": "cassés — revue humaine"},
         "Un contrôle en échec : hooks", "Il l'était déjà avant la mise à jour."),
        ({"artifact_type": "memory-correction", "specialty": "Corriger m-1"}, "Corriger m-1", "Accepter corrige la mémoire"),
        ({"artifact_type": "inconnu", "carrier_reason": "raison"}, "terraform", "raison"),
    ],
)
def test_chaque_type_dit_ce_qu_accepter_ferait(fields: dict[str, object], title: str, what: str) -> None:
    said = proposal_words(_proposal(**fields))
    assert said[0] == title
    assert what in said[1]


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "project-context.yaml").write_text("project:\n  name: p\nagents:\n  archetype: minimal\n", encoding="utf-8")
    (tmp_path / "_grimoire").mkdir()
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _repair(project: Path) -> None:
    create_manual_proposal(
        project, slug="repair-a", specialty="s", artifact_type="repair", carrier_reason="revue", artifact_ref="docs/a.md:3 → b.md"
    )


def test_la_liste_dit_quoi_taper_ou_a_qui_demander(project: Path) -> None:
    create_manual_proposal(
        project, slug="hosts-declare-enabled", specialty="s", artifact_type="needs-hosts", artifact_ref="claude"
    )
    _repair(project)
    shown = CliRunner().invoke(app, ["proposals", "list"], terminal_width=300).output
    assert "grimoire proposals accept hosts-declare-enabled" in shown
    assert "Un lien cassé dans docs/a.md:3" in shown and "montre-la à ton assistant" in shown
    assert "accept repair-a" not in shown and "grimoire proposals reject repair-a" in shown


def test_une_liste_vide_et_un_refus_se_lisent(project: Path) -> None:
    runner = CliRunner()
    assert "Aucune proposition n'attend ta réponse." in runner.invoke(app, ["proposals", "list"]).output
    _repair(project)
    assert "Refusée : repair-a" in runner.invoke(app, ["proposals", "reject", "repair-a"]).output
    assert "Aucune proposition n'attend ta réponse." in runner.invoke(app, ["proposals", "list"]).output
    listed = json.loads(runner.invoke(app, ["-o", "json", "proposals", "list"]).output)
    assert [p["status"] for p in listed["proposals"]] == ["rejected"]


def test_accepter_ce_qui_est_deja_regle_dit_pourquoi(project: Path) -> None:
    config = project / "project-context.yaml"
    config.write_text(config.read_text(encoding="utf-8") + "hosts:\n  enabled: [claude]\n", encoding="utf-8")
    create_manual_proposal(
        project, slug="hosts-declare-enabled", specialty="s", artifact_type="needs-hosts", artifact_ref="claude"
    )
    shown = CliRunner().invoke(app, ["proposals", "accept", "hosts-declare-enabled"], terminal_width=300)
    assert shown.exit_code == 0
    assert "Rien à faire : hosts.enabled déclare déjà : claude." in shown.output
