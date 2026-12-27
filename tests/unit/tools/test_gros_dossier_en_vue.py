"""Un projet au dossier énorme n'empêche plus ses pages de s'ouvrir.

Constat du 2026-12-26, sur un vrai poste : « À traiter » pour « Tous les projets » n'avait toujours pas répondu après 170 s.
Un projet sans git de 113 Go avait une tâche relue, et comparer le dossier à la relecture demandait d'en relire 18,6 Go à
chaque affichage. Une page dit désormais qu'elle n'a pas comparé ; le contrôle qui ferme la tâche, lui, relit toujours tout.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from grimoire.core.standard_checks import tree_fingerprint as tf
from grimoire.missions.review_receipt import ReviewFinding, write_receipt
from grimoire.missions.schemas import TaskState
from grimoire.missions.service import TaskRefusedError, TaskService
from grimoire.tools import workspace_attention as wa
from grimoire.tools.workspace_api import task_view, tasks_view

GATES = """\
$schema: "grimoire-agentic-standard-evidence-gates/v1"
transitions:
  - id: review_to_accepted
    from: review
    to: accepted
    required_evidence: []
profile_strictness:
  starter: advisory
  governed: hard_fail
"""
UNCHECKED = "review.receipt_unchecked"


@pytest.fixture
def projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "projet"
    standard = root / "_grimoire" / "standard"
    standard.mkdir(parents=True)
    (standard / "evidence-gates.yaml").write_text(GATES, encoding="utf-8")
    (standard / "standard-profile.yaml").write_text("profile: governed\n", encoding="utf-8")
    for i in range(6):
        (root / f"photo{i}.txt").write_text("image\n", encoding="utf-8")
    monkeypatch.setattr(wa, "kit_alignment", lambda _root: {})
    return root


def _relue(root: Path, title: str = "Refaire la vitrine", verdict: str = "READY") -> str:
    service = TaskService(root)
    tid = service.add(title, ("revue par un pair validée",), actor="t", owner="guilhem", ready=True).task.id
    service.claim(tid, "agent-a", host="host-claude-code-cli")
    service.transition(tid, TaskState.RUNNING, "agent-a")
    service.transition(tid, TaskState.NEEDS_VERIFICATION, "agent-a")
    findings = [] if verdict == "READY" else [ReviewFinding("le bouton ne marche pas", "pytest tests/test_bouton.py")]
    write_receipt(root, tid, verdict, reviewer_id="relecteur", findings=findings)
    return tid


def _reading(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    read: list[Path] = []
    digest = tf._content_digest
    monkeypatch.setattr(tf, "_content_digest", lambda path: (read.append(path), digest(path))[1])
    return read


def _to_verify(root: Path) -> list[dict[str, Any]]:
    view = wa.attention_view(root, pr_reader=lambda *_a, **_k: [], service_probe=lambda *_a: "online")
    return [item for section in view["sections"] for item in section["items"] if item["kind"] == wa.REVIEW_BLOCKED]


def _condition(card: dict[str, Any]) -> list[str]:
    return [c["gate"] for c in card["next_gate"]["conditions"] if not c["ok"]]


def test_un_gros_dossier_n_est_relu_par_aucune_page(projet: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tid = _relue(projet)
    monkeypatch.setattr(tf, "VIEW_MAX_FILES", 3)
    read = _reading(monkeypatch)

    assert _to_verify(projet) == [], "le tableau dit qu'on ne sait pas, la fermeture relit tout"
    card = next(c for c in tasks_view(projet)["tasks"] if c["id"] == tid)
    sheet = task_view(projet, tid)

    assert read == []
    assert _condition(card) == [UNCHECKED]
    assert _condition(sheet) == [UNCHECKED]
    (unchecked,) = [c for c in sheet["gate_checks"]["accepted"]["conditions"] if not c["ok"]]
    assert unchecked["gate"] == UNCHECKED
    assert "trop gros" in unchecked["reason"]


def test_ce_qui_retient_la_tache_se_dit_meme_dans_un_gros_dossier(projet: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """« Relue, rien à faire » cachait une relecture défavorable et une preuve manquante."""
    refused = _relue(projet, "Relue, à corriger", "NOT-READY")
    ready = _relue(projet, "Relue, sans preuve")
    monkeypatch.setattr(tf, "VIEW_MAX_FILES", 3)
    read = _reading(monkeypatch)

    (item,) = _to_verify(projet)
    assert (item["ref"]["task_id"], [r["evidence"] for r in item["ref"]["refusals"]]) == (refused, ["review.not_ready"])
    assert _condition(next(c for c in tasks_view(projet)["tasks"] if c["id"] == refused)) == ["review.not_ready"]

    gates = projet / "_grimoire" / "standard" / "evidence-gates.yaml"
    gates.write_text(GATES.replace("required_evidence: []", "required_evidence: [evidence_pack]"), encoding="utf-8")
    missing = {i["ref"]["task_id"]: [r["evidence"] for r in i["ref"]["refusals"]] for i in _to_verify(projet)}
    assert missing == {refused: ["review.not_ready", "evidence_pack"], ready: ["evidence_pack"]}
    assert read == []


def test_fermer_la_tache_relit_tout_meme_un_gros_dossier(projet: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tid = _relue(projet)
    monkeypatch.setattr(tf, "VIEW_MAX_FILES", 3)
    service = TaskService(projet)

    (projet / "photo0.txt").write_text("retouchée après la relecture\n", encoding="utf-8")
    _to_verify(projet)  # une page vient de renoncer : la décision qui suit ne doit rien en reprendre
    with pytest.raises(TaskRefusedError) as refused:
        service.transition(tid, TaskState.CLOSED, "agent-a")
    assert refused.value.verdict.refusals[0].evidence == "review.receipt_stale"

    (projet / "photo0.txt").write_text("image\n", encoding="utf-8")
    assert service.transition(tid, TaskState.CLOSED, "agent-a").task.status is TaskState.CLOSED


def test_plusieurs_taches_relues_ne_relisent_le_dossier_qu_une_fois(projet: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ids = [_relue(projet, f"Tâche {n}") for n in range(3)]
    read = _reading(monkeypatch)

    assert _to_verify(projet) == [], "relues et inchangées : rien n'attend"
    once = len(read)
    assert once == len(set(read)) > 0

    read.clear()
    cards = {c["id"]: c for c in tasks_view(projet)["tasks"]}
    assert [_condition(cards[tid]) for tid in ids] == [[], [], []]
    assert len(read) == once

    read.clear()
    task_view(projet, ids[0])
    assert len(read) == once

    (projet / "photo0.txt").write_text("autre\n", encoding="utf-8")
    assert {item["ref"]["refusals"][0]["evidence"] for item in _to_verify(projet)} == {"review.receipt_stale"}
