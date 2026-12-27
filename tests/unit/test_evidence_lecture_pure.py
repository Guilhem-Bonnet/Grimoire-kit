"""Le panneau Preuves en lecture pure et sous la seconde (I9, GAO-i9-rendre-l-001).

Avant : une ouverture du panneau appelait ``check_evidence_gates`` par tâche,
chaque appel ajoutait un ``gate.checked`` au journal (et rendait un journal
périmé « frais »), et chaque appel relisait le YAML (30 s pour 42 tâches).
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from ruamel.yaml import YAML

from grimoire.core.agentic_standard import (
    check_evidence_gates,
    setup_standard_profile,
    verify_standard_profile,
)
from grimoire.core.request_memo import memoized, request_memo
from grimoire.core.standard_checks import tree_fingerprint
from grimoire.core.standard_checks.runtime_journal_check import (
    CLAIM_EVENT,
    JOURNAL_PATH,
    LEDGER_EVENTS_PATH,
    STALE_GRACE_S,
)
from grimoire.core.standard_task_scaffold import scaffold_task_artifacts
from grimoire.tools import workspace_api as wa

BOARD = Path("_grimoire/standard/task-board.yaml")


def _project(tmp_path: Path, statuses: list[str]) -> Path:
    tmp_path.mkdir(exist_ok=True)
    setup_standard_profile(tmp_path, profile_id="governed", project_name="Demo")
    path = tmp_path / BOARD
    board = yaml.safe_load(path.read_text(encoding="utf-8"))
    board["tasks"] = [
        {"task_id": f"T-{i:03d}", "title": f"Tâche {i}", "status": status}
        for i, status in enumerate(statuses)
    ]
    path.write_text(yaml.safe_dump(board, allow_unicode=True), encoding="utf-8")
    return tmp_path


def _stat(path: Path) -> tuple[int, int]:
    st = path.stat()
    return st.st_size, st.st_mtime_ns


def test_evidence_view_n_ecrit_pas_dans_le_journal(tmp_path: Path) -> None:
    root = _project(tmp_path, ["archived"] * 150 + ["accepted"] * 47 + ["in_progress"] * 3)
    journal = root / JOURNAL_PATH
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text("", encoding="utf-8")
    before = _stat(journal)

    wa.evidence_view(root)
    wa.evidence_view(root, include_all=True)

    assert _stat(journal) == before

    check_evidence_gates(root, task_id="T-199", target_state="in_progress")
    assert _stat(journal)[0] > before[0], "le défaut continue de consigner"


def _yaml_reads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Chaque fichier YAML analysé, quel que soit le module qui le demande.

    Compter les appels d'un seul module ne gardait plus rien : le tableau était relu une fois par tâche par un autre.
    """
    reads: list[str] = []
    load = YAML.load

    def counting(self: YAML, stream: Any) -> Any:
        if isinstance(stream, Path):  # ruamel se rappelle lui-même avec le fichier ouvert : ne le compter qu'une fois
            reads.append(stream.name)
        return load(self, stream)

    monkeypatch.setattr(YAML, "load", counting)
    return reads


def test_le_tableau_est_lu_une_fois_quel_que_soit_le_nombre_de_taches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    petit = _project(tmp_path / "petit", ["in_progress", "review", "archived"])
    grand = _project(tmp_path / "grand", ["in_progress"] * 30 + ["review"] * 30 + ["archived"] * 140)
    reads = _yaml_reads(monkeypatch)

    assert wa.evidence_view(petit, include_all=True, budget=600)["count"] == 3
    few = sorted(reads)
    reads.clear()
    assert wa.evidence_view(grand, include_all=True, budget=600)["count"] == 200

    assert reads.count(BOARD.name) == 1
    assert sorted(reads) == few


def test_un_controle_hors_du_panneau_relit_toujours_le_disque(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path, ["in_progress"])
    wa.evidence_view(root)
    reads = _yaml_reads(monkeypatch)

    for _ in range(2):
        check_evidence_gates(root, task_id="T-000", record=False)

    assert reads.count(BOARD.name) >= 2, "une décision ne reprend rien de ce qu'une page a lu"


def _run_recorded(root: Path, *, ok: bool | None, task_id: str = "T-000") -> None:
    path = root / f"_grimoire-output/evidence/{task_id}/test-run.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "task_id": task_id, "command": "pytest -q", "ok": ok, "exit_code": 0 if ok else 1,
        "recorded_at": "2026-12-26T10:00:00+00:00", "tree_fingerprint": tree_fingerprint.compute_tree_fingerprint(root),
    }), encoding="utf-8")


def _tree_reads(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    reads: list[Path] = []
    digest = tree_fingerprint._content_digest
    monkeypatch.setattr(tree_fingerprint, "_content_digest", lambda path: (reads.append(path), digest(path))[1])
    return reads


def _ids(checks: Any) -> list[str]:
    return [check["id"] for check in checks if check["id"].startswith("acceptance.test_run")]


@pytest.mark.parametrize("changed", [False, True])
def test_des_essais_verts_ne_font_pas_relire_le_projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changed: bool) -> None:
    """Vert, il n'y a rien à dire, que les fichiers aient changé depuis ou non : relire 100 Go ne changeait pas la réponse."""
    root = _project(tmp_path, ["in_progress"])
    _run_recorded(root, ok=True)
    if changed:
        (root / "app.py").write_text("print('v2')\n", encoding="utf-8")
    reads = _tree_reads(monkeypatch)

    gate = check_evidence_gates(root, task_id="T-000", record=False)

    assert _ids([{"id": c.id} for c in gate.checks]) == []
    assert reads == []


def test_des_essais_rouges_ferment_toujours_le_controle(tmp_path: Path) -> None:
    root = _project(tmp_path, ["in_progress"])
    _run_recorded(root, ok=False)
    gate = check_evidence_gates(root, task_id="T-000", record=False)
    assert "acceptance.test_run_failed" in [c.id for c in gate.checks]
    assert gate.ok is False

    (root / "app.py").write_text("print('corrigé')\n", encoding="utf-8")
    after = check_evidence_gates(root, task_id="T-000", record=False)
    assert _ids([{"id": c.id} for c in after.checks]) == [], "périmé : corrigé depuis, peut-être"


def test_un_projet_trop_gros_ne_passe_pas_pour_vert(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Des essais rouges qu'une page n'a pas le temps de dater restent un avertissement ; le contrôle, lui, relit tout."""
    root = _project(tmp_path, ["in_progress"])
    _run_recorded(root, ok=False)
    monkeypatch.setattr(tree_fingerprint, "VIEW_MAX_FILES", 1)
    reads = _tree_reads(monkeypatch)

    (entry,) = wa.evidence_view(root)["tasks"]

    assert reads == []
    assert _ids(entry["gates"]["checks"]) == ["acceptance.test_run_unchecked"]
    assert entry["gates"]["ok"] is False
    gate = check_evidence_gates(root, task_id="T-000", record=False)
    assert _ids([{"id": c.id} for c in gate.checks]) == ["acceptance.test_run_failed"]


@pytest.mark.parametrize("state", ["in_progress", "review"])
@pytest.mark.parametrize("justified", [True, False])
def test_rien_a_tester_la_page_n_est_pas_plus_severe_que_le_controle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, justified: bool, state: str,
) -> None:
    """« sans test : » écrit au dossier : rien à dire, comme au contrôle. Sinon, la même gravité que lui."""
    root = _project(tmp_path, [state])
    _run_recorded(root, ok=None)
    if justified:
        record = root / "_grimoire-output/evidence/T-000/acceptance-record.md"
        record.write_text("sans test : seule la documentation change\n", encoding="utf-8")
    gate = check_evidence_gates(root, task_id="T-000", record=False)
    decided = [c.severity for c in gate.checks if c.id == "acceptance.no_tests_collected"]
    monkeypatch.setattr(tree_fingerprint, "VIEW_MAX_FILES", 1)

    (entry,) = wa.evidence_view(root)["tasks"]

    shown = [c["severity"] for c in entry["gates"]["checks"] if c["id"] == "acceptance.test_run_unchecked"]
    assert shown == decided
    assert len(shown) == (0 if justified else 1)


def test_un_run_perime_ne_fait_pas_lire_le_dossier_de_la_tache(tmp_path: Path) -> None:
    """Un dossier illisible (ici, pas en UTF-8) n'arrête un contrôle que s'il compte pour sa réponse."""
    root = _project(tmp_path, ["in_progress"])
    _run_recorded(root, ok=None)
    (root / "_grimoire-output/evidence/T-000/acceptance-record.md").write_bytes("accepté\n".encode("latin-1"))
    (root / "neuf.py").write_text("x = 1\n", encoding="utf-8")
    checks = check_evidence_gates(root, task_id="T-000", record=False).checks
    assert not [c.id for c in checks if c.id.startswith("acceptance.")]


def test_un_critere_passe_dans_un_projet_trop_gros_le_dit_sans_casser_la_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _project(tmp_path, ["review"])
    (root / "project-context.yaml").write_text(
        'project:\n  name: demo\nneeds:\n  commands:\n    test-runner: "true"\n', encoding="utf-8"
    )
    scaffold_task_artifacts(root, task_id="T-000")
    record = root / "_grimoire-output/evidence/T-000/acceptance-record.md"
    text = record.read_text(encoding="utf-8")
    blank = "| AC-001 |  |  | à vérifier |"
    assert blank in text
    record.write_text(text.replace(blank, "| AC-001 | Les essais passent | pytest | passé |"), encoding="utf-8")
    _run_recorded(root, ok=True)
    monkeypatch.setattr(tree_fingerprint, "VIEW_MAX_FILES", 1)

    (entry,) = wa.evidence_view(root)["tasks"]

    assert _ids(entry["gates"]["checks"]) == ["acceptance.test_run_unchecked"]
    assert "acceptance.test_run_unchecked" not in [c.id for c in check_evidence_gates(root, task_id="T-000", record=False).checks]


def test_deux_fonctions_du_meme_nom_ne_partagent_pas_leur_reponse() -> None:
    def ailleurs(value: str) -> Any:
        def lire(arg: str) -> str:
            return value + arg

        return memoized(lire)

    un, deux = ailleurs("un "), ailleurs("deux ")
    with request_memo():
        assert (un("x"), deux("x")) == ("un x", "deux x")


def test_parite_des_gates_des_taches_actives_et_decompte_terminal(tmp_path: Path) -> None:
    statuses = ["proposed", "ready", "in_progress", "review", "blocked", "accepted", "archived", "archived"]
    root = _project(tmp_path, statuses)

    payload = wa.evidence_view(root)

    assert payload["terminal"] == {"accepted": 1, "archived": 2}
    assert payload["truncated"] is False
    assert [t["status"] for t in payload["tasks"]] == statuses[:5]
    for entry in payload["tasks"]:
        gate = check_evidence_gates(root, task_id=entry["task_id"], target_state=entry["status"], record=False)
        assert entry["gates"]["ok"] == gate.ok
        assert entry["gates"]["missing"] == list(gate.missing)
        assert [c["id"] for c in entry["gates"]["checks"]] == [c.id for c in gate.checks]

    full = wa.evidence_view(root, include_all=True, budget=600)
    assert full["count"] == len(statuses)


def test_all_rend_les_283_entrees(tmp_path: Path) -> None:
    root = _project(tmp_path, ["archived"] * 200 + ["accepted"] * 80 + ["in_progress"] * 3)
    assert wa.evidence_view(root, include_all=True, budget=600)["count"] == 283
    assert wa.evidence_view(root)["count"] == 3


def test_une_borne_depassee_le_dit_au_lieu_de_rendre_tout_vert(tmp_path: Path) -> None:
    root = _project(tmp_path, ["in_progress"] * 20 + ["archived"] * 5)
    payload = wa.evidence_view(root, budget=-1.0)
    assert payload["truncated"] is True
    assert payload["terminal"] == {"archived": 5}


def test_journal_stale_reste_leve_apres_evidence_view(tmp_path: Path) -> None:
    root = _project(tmp_path, ["in_progress"] * 5)
    now = datetime.now(UTC)
    journal = root / JOURNAL_PATH
    journal.parent.mkdir(parents=True, exist_ok=True)
    old = now - timedelta(seconds=STALE_GRACE_S + 60)
    journal.write_text(json.dumps({
        "schema": "grimoire-agentic-standard-runtime-event/v1", "event_type": "context.built",
        "task_id": "T-000", "profile": "governed", "timestamp": old.isoformat(), "details": {},
    }) + "\n", encoding="utf-8")
    ledger = root / LEDGER_EVENTS_PATH
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text(json.dumps({"event_type": CLAIM_EVENT, "entity_id": "GAO-1", "created_at": now.isoformat()}) + "\n", encoding="utf-8")

    wa.evidence_view(root)

    assert "journal.stale" in [c.id for c in verify_standard_profile(root).checks]


@pytest.mark.perf
def test_283_taches_servies_sous_1_5_s(tmp_path: Path) -> None:
    """``pytest -m perf tests/unit/test_evidence_lecture_pure.py`` ; avant : > 30 s."""
    root = _project(tmp_path, ["archived"] * 200 + ["accepted"] * 80 + ["in_progress"] * 3)
    start = time.perf_counter()
    payload = wa.evidence_view(root)
    elapsed = time.perf_counter() - start
    assert payload["truncated"] is False
    assert elapsed < 1.5, f"{elapsed:.2f} s"
