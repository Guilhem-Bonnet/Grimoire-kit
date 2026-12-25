"""Un seul lecteur du journal : les traces en liste et groupées par tâche, sur les mêmes objets.

Le coût se compte en lignes parsées (``TraceRecord.from_dict``), jamais en durée.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pytest

from grimoire.traces import journal_cache
from grimoire.traces.journal_cache import load_trace_journal
from grimoire.traces.schemas import TokenUsage, TraceOutcome, TraceRecord
from grimoire.traces.task_index import traces_by_task


@pytest.fixture(autouse=True)
def _fresh_cache() -> None:
    journal_cache.clear()


@pytest.fixture
def parsed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    original = TraceRecord.from_dict.__func__  # type: ignore[attr-defined]

    def counting(cls: type[TraceRecord], d: dict[str, object]) -> TraceRecord:
        calls.append(str(d.get("id")))
        return original(cls, d)  # type: ignore[no-any-return]

    monkeypatch.setattr(TraceRecord, "from_dict", classmethod(counting))
    return calls


def _line(task_id: str, trace_id: str, /, **extra: object) -> bytes:
    record = TraceRecord(
        id=trace_id,
        run_id="RUN-commun",
        workflow_instance_id="",
        mission_id="",
        task_id=task_id,
        recipe_id="recipe.test.index",
        outcome=TraceOutcome.SUCCESS,
        started_at="2026-11-07T10:00:00Z",
        tags=("un-tag",),
    )
    return (json.dumps(record.to_dict() | extra) + "\n").encode("utf-8")


def _ids(grouped: dict[str, list[TraceRecord]]) -> dict[str, list[str]]:
    return {task: [t.id for t in traces] for task, traces in grouped.items()}


def test_les_deux_vues_rendent_les_memes_objets_en_une_lecture(tmp_path: Path, parsed: list[str]) -> None:
    path = tmp_path / "traces.jsonl"
    path.write_bytes(_line("T-1", "t0") + _line("", "t1") + _line("T-1", "t2"))

    records = load_trace_journal(path)
    grouped = traces_by_task(path)

    assert parsed == ["t0", "t1", "t2"]
    assert _ids(grouped) == {"T-1": ["t0", "t2"]}  # sans tâche : groupée nulle part
    assert grouped["T-1"][0] is records[0]
    assert grouped["T-1"][1] is records[2]


def test_deux_ecritures_du_meme_chemin_partagent_les_objets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "traces.jsonl"
    path.write_bytes(_line("T-1", "t0"))
    monkeypatch.chdir(tmp_path)

    assert load_trace_journal(Path("traces.jsonl"))[0] is traces_by_task(path)["T-1"][0]


def test_les_valeurs_repetees_sont_partagees(tmp_path: Path) -> None:
    path = tmp_path / "traces.jsonl"
    used = {"prompt_tokens": 3, "total_tokens": 3}
    refs = {"evidence_refs": ["une-preuve"]}
    path.write_bytes(_line("T-1", "t0", **refs) + _line("T-1", "t1", **refs) + _line("T-1", "t2", token_usage=used))

    first, second, third = load_trace_journal(path)

    assert first.run_id is second.run_id
    assert first.task_id is second.task_id
    assert first.tags is second.tags
    assert first.evidence_refs is second.evidence_refs
    assert first.token_usage is second.token_usage
    assert first.token_usage == TokenUsage()
    assert third.token_usage.total_tokens == 3  # un usage chiffré reste le sien


def test_les_listes_rendues_sont_des_copies(tmp_path: Path) -> None:
    path = tmp_path / "traces.jsonl"
    path.write_bytes(_line("T-1", "t0"))
    load_trace_journal(path).clear()
    traces_by_task(path)["T-1"].clear()

    assert len(load_trace_journal(path)) == 1
    assert len(traces_by_task(path)["T-1"]) == 1


@pytest.mark.parametrize(
    "bad",
    [
        b"\x00\xff pas du json",
        b'{"id": "tronque", "run_id"',
        b"[1, 2]",
        b'"texte"',
        _line("T-1", "x", agent=None).rstrip(),
        _line("T-1", "x", stats={"error_count": [1]}).rstrip(),
        _line("T-1", "x", stats={"error_count": float("inf")}).rstrip(),
        _line("T-1", "x", task_id=["T-1"]).rstrip(),
    ],
)
def test_une_ligne_abimee_est_sautee_dans_les_deux_vues(tmp_path: Path, bad: bytes) -> None:
    path = tmp_path / "traces.jsonl"
    path.write_bytes(_line("T-1", "t0") + bad + b"\n\n" + _line("T-1", "t1") + bad)

    assert [t.id for t in load_trace_journal(path)] == ["t0", "t1"]
    assert _ids(traces_by_task(path)) == {"T-1": ["t0", "t1"]}


def test_un_champ_non_texte_ne_fait_pas_perdre_la_trace(tmp_path: Path) -> None:
    path = tmp_path / "traces.jsonl"
    path.write_bytes(_line("T-1", "t0", completed_at=None, agent={"model": None}, tags=[7, {"a": 1}]))

    (record,) = load_trace_journal(path)

    assert record.model is None
    assert record.tags == (7, {"a": 1})


def test_le_regroupement_suit_un_ajout_en_ne_parsant_que_lui(tmp_path: Path, parsed: list[str]) -> None:
    path = tmp_path / "traces.jsonl"
    path.write_bytes(_line("T-1", "t0") + _line("T-2", "t1"))
    traces_by_task(path)

    with open(path, "ab") as fh:
        fh.write(_line("T-1", "t2"))

    assert _ids(traces_by_task(path)) == {"T-1": ["t0", "t2"], "T-2": ["t1"]}
    assert parsed == ["t0", "t1", "t2"]


def test_ligne_en_cours_d_ecriture_listee_mais_pas_encore_groupee(tmp_path: Path) -> None:
    path = tmp_path / "traces.jsonl"
    path.write_bytes(_line("T-1", "t0") + _line("T-1", "t1").rstrip())

    assert [t.id for t in load_trace_journal(path)] == ["t0", "t1"]
    assert _ids(traces_by_task(path)) == {"T-1": ["t0"]}

    with open(path, "ab") as fh:
        fh.write(b"\n")

    assert _ids(traces_by_task(path)) == {"T-1": ["t0", "t1"]}
    assert [t.id for t in load_trace_journal(path)] == ["t0", "t1"]


@pytest.mark.parametrize("rotation", ["tronque", "remplace"])
def test_une_rotation_est_vue_par_les_deux(tmp_path: Path, rotation: str) -> None:
    path = tmp_path / "traces.jsonl"
    path.write_bytes(_line("T-1", "a0") + _line("T-1", "a1"))
    load_trace_journal(path)

    if rotation == "tronque":
        path.write_bytes(_line("T-1", "b0"))
        expected = ["b0"]
    else:
        # Même taille, même mtime_ns : seul l'inode distingue les deux journaux.
        before = path.stat()
        replacement = tmp_path / "replacement.jsonl"
        replacement.write_bytes(_line("T-1", "b0") + _line("T-1", "b1"))
        os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
        replacement.replace(path)
        expected = ["b0", "b1"]

    assert _ids(traces_by_task(path)) == {"T-1": expected}
    assert [t.id for t in load_trace_journal(path)] == expected


def test_un_journal_disparu_est_oublie(tmp_path: Path, parsed: list[str]) -> None:
    path = tmp_path / "traces.jsonl"
    path.write_bytes(_line("T-1", "t0"))
    load_trace_journal(path)
    content = path.read_bytes()
    path.rename(tmp_path / "ailleurs.jsonl")

    assert load_trace_journal(path) == []
    assert traces_by_task(path) == {}

    path.write_bytes(content)
    load_trace_journal(path)
    assert parsed == ["t0", "t0"]


def test_huit_journaux_sont_gardes(tmp_path: Path, parsed: list[str]) -> None:
    paths = [tmp_path / f"p{i}.jsonl" for i in range(9)]
    for i, path in enumerate(paths):
        path.write_bytes(_line("T-1", f"p{i}"))
    for path in paths[:8]:
        load_trace_journal(path)
    load_trace_journal(paths[0])  # le plus récemment lu : p1 devient le plus ancien
    load_trace_journal(paths[8])
    parsed.clear()

    load_trace_journal(paths[0])
    assert parsed == []
    load_trace_journal(paths[1])
    assert parsed == ["p1"]


def test_appels_concurrents_une_seule_lecture(tmp_path: Path, parsed: list[str]) -> None:
    path = tmp_path / "traces.jsonl"
    path.write_bytes(b"".join(_line("T-1", f"t{i}") for i in range(5)))
    barrier = threading.Barrier(8)
    results: list[list[str]] = []

    def read() -> None:
        barrier.wait()
        results.append([t.id for t in traces_by_task(path)["T-1"]])

    threads = [threading.Thread(target=read) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)

    assert results == [[f"t{i}" for i in range(5)]] * 8
    assert len(parsed) == 5


def test_un_journal_en_lecture_ne_bloque_pas_un_autre(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    slow, fast = tmp_path / "lent.jsonl", tmp_path / "vif.jsonl"
    slow.write_bytes(_line("T-1", "lent"))
    fast.write_bytes(_line("T-1", "vif"))
    reading, release = threading.Event(), threading.Event()
    original = TraceRecord.from_dict.__func__  # type: ignore[attr-defined]

    def gated(cls: type[TraceRecord], d: dict[str, object]) -> TraceRecord:
        if d["id"] == "lent":
            reading.set()
            release.wait(5)
        return original(cls, d)  # type: ignore[no-any-return]

    monkeypatch.setattr(TraceRecord, "from_dict", classmethod(gated))
    seen: list[str] = []
    first = threading.Thread(target=load_trace_journal, args=(slow,))
    other = threading.Thread(target=lambda: seen.extend(t.id for t in load_trace_journal(fast)))
    first.start()
    assert reading.wait(5)
    other.start()
    other.join(2)
    finished_while_slow_reads = not other.is_alive()
    release.set()
    first.join(5)
    other.join(5)

    assert finished_while_slow_reads
    assert seen == ["vif"]
