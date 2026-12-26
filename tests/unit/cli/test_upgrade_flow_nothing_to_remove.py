"""La mise à jour se termine seule quand il n'y a rien à retirer, et ne s'empile pas.

Les huit nœuds mécaniques sont remplacés par des doublures : seuls le moteur,
la liste des retraits et la commande sont en jeu.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

import grimoire.tools.project_upgrade as project_upgrade
from grimoire.cli.app import app
from grimoire.core.exceptions import GrimoireRuntimeError
from grimoire.core.fsio import locked
from grimoire.flows.engine import FlowEngine
from grimoire.flows.executor import InteractiveNodeExecutor

_MECHANICAL = ["backup", "preview", "orphans", "apply", "overrides", "memory", "needs-hosts", "verify"]


@pytest.fixture
def played(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    def _fake(name: str, result: Any = None) -> Any:
        def _call(*_args: Any, **_kwargs: Any) -> Any:
            calls.append(name)
            if result is not None:
                return result
            return SimpleNamespace(to_dict=lambda: {"ok": True}, ok=True, orphans=[])

        return _call

    for attr, name, result in (
        ("backup_project", "backup", None),
        ("preview_upgrade", "preview", None),
        ("find_orphans", "orphans", None),
        ("archive_orphans", "archive", []),
        ("apply_upgrade", "apply", None),
        ("propose_override_migrations", "overrides", []),
        ("propose_memory_links", "memory", []),
        ("propose_needs_hosts", "needs-hosts", []),
        ("verify_upgrade", "verify", None),
        ("latest_backup_manifest", "manifest", Path("manifeste")),
    ):
        monkeypatch.setattr(project_upgrade, attr, _fake(name, result))
    _removals(monkeypatch, [])
    return calls


def _removals(monkeypatch: pytest.MonkeyPatch, *answers: list[str] | Exception) -> None:
    """Chaque lecture du plan consomme une réponse ; la dernière reste."""
    queue = list(answers)

    def _read(_root: Path) -> list[str]:
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(project_upgrade, "projected_removals", _read)


def _engine(root: Path) -> FlowEngine:
    return FlowEngine(
        kernel_root=root / "_grimoire-runtime-output" / "runtime",
        flows_root=root / "_grimoire-runtime-output" / "flows",
        project_root=root,
    )


def _run(root: Path, *args: str) -> str:
    result = CliRunner().invoke(app, ["upgrade-flow", "run", "--project-root", str(root), *args])
    assert result.exit_code == 0, result.output
    return result.output


def _run_json(root: Path) -> dict[str, Any]:
    payload: dict[str, Any] = json.loads(_run(root, "--json").strip().splitlines()[-1])
    return payload


def _left_open(root: Path) -> str:
    """Une mise à jour interrompue avant son premier nœud."""
    quiet = InteractiveNodeExecutor(json_output=False, stream=io.StringIO())
    wfi, _ = _engine(root).run(project_upgrade.bundled_blueprint_path(), executor=quiet)
    return wfi.id


def _decisions(root: Path, run_id: str) -> list[dict[str, Any]]:
    return list(_engine(root).status(run_id).checkpoint_decisions)


def test_with_nothing_to_remove_the_update_finishes_alone(tmp_path: Path, played: list[str]) -> None:
    payload = _run_json(tmp_path)

    assert payload["stopped_at"] is None
    assert payload["done"] == [*_MECHANICAL, "destructive"]
    assert _engine(tmp_path).status(payload["run_id"]).status == "completed"
    [decision] = _decisions(tmp_path, payload["run_id"])
    assert (decision["decision"], decision["reason"], decision["attestation"]) == (
        "nothing_to_remove", "rien à retirer", "unattested",
    )
    assert "Mise à jour terminée." in _run(tmp_path)


@pytest.mark.parametrize("failing", [None, "apply_upgrade", "verify_upgrade"])
def test_what_was_set_aside_is_said_once_by_the_run_that_did_it(
    tmp_path: Path, played: list[str], monkeypatch: pytest.MonkeyPatch, failing: str | None
) -> None:
    """Rangé puis en échec : la reprise n'aura plus rien à ranger, donc plus rien à en dire."""
    todo = [["_grimoire/kit/agents/ancien.md"]] * 2
    monkeypatch.setattr(project_upgrade, "archive_orphans", lambda *_a: todo.pop() if todo else [])
    works = getattr(project_upgrade, failing) if failing else None

    def refuse(*_a: Any, **_kw: Any) -> Any:
        raise GrimoireRuntimeError("disque plein")

    if failing:
        monkeypatch.setattr(project_upgrade, failing, refuse)
    args = ["upgrade-flow", "run", "--project-root", str(tmp_path)]
    payload = json.loads(CliRunner().invoke(app, [*args, "--json"]).output.strip().splitlines()[-1])
    text = CliRunner().invoke(app, args).output

    assert payload["ok"] is not bool(failing) and payload["moved"] == ["_grimoire/kit/agents/ancien.md"]
    folder = project_upgrade.archive_root(tmp_path).relative_to(tmp_path).as_posix()
    assert f"1 ancien fichier du kit rangé dans {folder}/orphans/" in text, text
    if failing:
        monkeypatch.setattr(project_upgrade, failing, works)
    assert _run_json(tmp_path)["moved"] == [] and "rangé" not in _run(tmp_path)


@pytest.mark.parametrize(
    ("answer", "shown"),
    [
        ([f"orphan:dossier/fichier-{i}.md" for i in range(25)], "dossier/fichier-24.md"),
        (OSError("disque illisible"), "corrige ce qui empêche la lecture"),
    ],
    ids=["plan non vide", "plan en erreur"],
)
def test_otherwise_it_stops_and_says_why(
    tmp_path: Path, played: list[str], monkeypatch: pytest.MonkeyPatch, answer: Any, shown: str
) -> None:
    _removals(monkeypatch, answer)

    output = _run(tmp_path)

    assert shown in output
    assert ("/grimoire-upgrade-review" in output) is isinstance(answer, list)
    assert "Mise à jour terminée." not in output
    [run_id] = _engine(tmp_path).list_run_ids()
    assert _engine(tmp_path).status(run_id).current_node == "destructive"
    assert _decisions(tmp_path, run_id) == []


def test_the_plan_is_read_again_when_crossing(
    tmp_path: Path, played: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Vide à la présentation du checkpoint, non vide au moment de le franchir : on demande."""
    _removals(monkeypatch, [], ["orphan:apparu.md"])

    payload = _run_json(tmp_path)

    assert payload["stopped_at"] == "destructive"
    assert payload["removals"] == ["orphan:apparu.md"]
    assert _decisions(tmp_path, payload["run_id"]) == []


def test_a_waiting_update_is_resumed_and_still_applied(
    tmp_path: Path, played: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _removals(monkeypatch, ["orphan:ancien.md"])
    first = _run_json(tmp_path)
    played.clear()

    second = _run_json(tmp_path)

    assert second["run_id"] == first["run_id"]
    assert second["stopped_at"] == "destructive"
    assert "apply" in played and "backup" in played
    assert _engine(tmp_path).list_run_ids() == [first["run_id"]]


def test_several_waiting_updates_resume_the_latest_and_replace_the_others(
    tmp_path: Path, played: list[str]
) -> None:
    older, latest = _left_open(tmp_path), _left_open(tmp_path)

    payload = _run_json(tmp_path)

    assert payload["run_id"] == latest
    assert payload["stopped_at"] is None
    assert _engine(tmp_path).status(older).status == "aborted"
    events = _engine(tmp_path).kernel_export(older)
    assert "remplacée" in json.dumps(events, ensure_ascii=False)


@pytest.mark.parametrize("answer", [["orphan:a.md"], OSError("illisible")], ids=["plan non vide", "plan en erreur"])
def test_waiting_updates_stay_open_while_something_is_to_decide(
    tmp_path: Path, played: list[str], monkeypatch: pytest.MonkeyPatch, answer: Any
) -> None:
    older, latest = _left_open(tmp_path), _left_open(tmp_path)
    _removals(monkeypatch, answer)

    assert _run_json(tmp_path)["run_id"] == latest
    assert _engine(tmp_path).status(older).current_node == "backup"


def test_a_preview_leaves_nothing_waiting(tmp_path: Path, played: list[str]) -> None:
    payload = json.loads(_run(tmp_path, "--dry-run", "--json").strip().splitlines()[-1])

    assert _engine(tmp_path).status(payload["run_id"]).current_node is None
    assert "Aperçu terminé : rien n'a été mis à jour." in _run(tmp_path, "--dry-run")


@pytest.mark.parametrize("change", ["contrat modifié", "fichier disparu"])
def test_an_update_left_by_another_kit_version_is_replaced_not_resumed(
    tmp_path: Path, played: list[str], monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    _removals(monkeypatch, ["orphan:a.md"])
    old = _run_json(tmp_path)["run_id"]  # arrêtée au checkpoint, des nœuds déjà franchis
    _removals(monkeypatch, [])
    meta_path = tmp_path / "_grimoire-runtime-output" / "flows" / f"{old}.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if change == "contrat modifié":
        meta["node_digests"] = dict.fromkeys(meta["node_digests"], "0" * 64)
    else:
        meta["blueprint_path"] = str(tmp_path / "parti.blueprint.json")
    meta_path.write_text(json.dumps(meta), encoding="utf-8")

    payload = _run_json(tmp_path)

    assert payload["run_id"] != old
    assert payload["stopped_at"] is None
    assert _engine(tmp_path).status(old, include_contract=False).status == "aborted"


# ── Sans doublure de la liste : ce que le disque laisse vraiment lire ─────────

_REAL_REMOVALS = project_upgrade.projected_removals


def _forbidden(path: Path) -> None:
    path.chmod(0)
    if os.access(path, os.R_OK):  # root, ou Windows : le droit n'est pas retiré
        path.chmod(0o755)
        pytest.skip("impossible de rendre le chemin illisible ici")


def test_what_cannot_be_read_keeps_the_update_waiting(
    tmp_path: Path, played: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(project_upgrade, "projected_removals", _REAL_REMOVALS)
    root = tmp_path / "projet"
    locked_path = root / ".claude" / "agents" / "ancien.md"
    locked_path.parent.mkdir(parents=True)
    locked_path.write_text("x", encoding="utf-8")
    _forbidden(locked_path)

    try:
        payload = _run_json(root)
    finally:
        locked_path.chmod(0o755)

    assert payload["stopped_at"] == "destructive"
    assert payload["removals_error"]
    assert _decisions(root, payload["run_id"]) == []


def test_files_an_earlier_update_set_aside_never_hold_the_next_one(
    tmp_path: Path, played: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """La Forge en gardait vingt-deux ouvertes : la question revenait tant que le dossier rangé existait."""
    monkeypatch.setattr(project_upgrade, "projected_removals", _REAL_REMOVALS)
    aside = tmp_path / "_archive" / "2026-01-01-pre-1.0.0" / "orphans" / "ancien.md"
    aside.parent.mkdir(parents=True)
    aside.write_text("x", encoding="utf-8")
    older, latest = _left_open(tmp_path), _left_open(tmp_path)

    payload = _run_json(tmp_path)

    assert payload["run_id"] == latest and payload["stopped_at"] is None
    assert _engine(tmp_path).status(older).status == "aborted"
    assert aside.is_file()


@pytest.mark.parametrize("removals", [[], ["orphan:a.md"]], ids=["liste vide", "liste pleine"])
def test_a_hold_stops_a_waiting_update_before_anything_runs(
    tmp_path: Path, played: list[str], monkeypatch: pytest.MonkeyPatch, removals: list[str]
) -> None:
    _removals(monkeypatch, ["orphan:a.md"])
    _run(tmp_path)  # arrêtée au checkpoint : la relance rejouerait les nodes franchis
    _removals(monkeypatch, removals)
    played.clear()
    monkeypatch.setattr(FlowEngine, "_hold_in_force", lambda self, wfi: "pause hold en vigueur")

    result = CliRunner().invoke(app, ["upgrade-flow", "run", "--project-root", str(tmp_path)])

    assert result.exit_code == 1, result.output
    assert "pause hold en vigueur" in result.output
    assert played == []


def test_a_second_launch_leaves_the_running_update_alone(tmp_path: Path, played: list[str]) -> None:
    waiting = _left_open(tmp_path)

    with locked(tmp_path / "_grimoire-runtime-output" / "flows" / "upgrade-flow"):
        result = CliRunner().invoke(app, ["upgrade-flow", "run", "--project-root", str(tmp_path)])

    assert result.exit_code == 1, result.output
    assert "déjà en cours" in result.output
    assert played == []
    assert _engine(tmp_path).status(waiting).current_node == "backup"
    _run(tmp_path)  # le verrou rendu, la commande repart


def test_review_finds_the_waiting_update_behind_a_finished_one(
    tmp_path: Path, played: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _removals(monkeypatch, ["orphan:a.md"])
    waiting = _run_json(tmp_path)["run_id"]
    newer = _left_open(tmp_path)
    _engine(tmp_path).abort(newer, reason="terminée ailleurs")

    result = CliRunner().invoke(app, ["upgrade-flow", "review", "--project-root", str(tmp_path), "--json"])

    payload = json.loads(result.output.strip().splitlines()[-1])
    assert payload["checkpoint_pending"] is True
    assert payload["last_run"]["runId"] == waiting
    assert payload["checkpoint_plan"]["items"] == ["orphan:a.md"]


def test_the_end_says_when_proposals_are_waiting(
    tmp_path: Path, played: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("grimoire.proposals.list_proposals", lambda *_a, **_k: [SimpleNamespace(status="pending")])

    output = _run(tmp_path)

    assert "Mise à jour terminée." in output
    assert "grimoire proposals list" in output


def test_what_was_listed_then_vanished_stays_named_in_the_journal(
    tmp_path: Path, played: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _removals(monkeypatch, ["orphan:a.md"])
    run_id = _run_json(tmp_path)["run_id"]
    _removals(monkeypatch, [])

    _run(tmp_path)

    assert _decisions(tmp_path, run_id)[-1]["reason"] == "rien à retirer (plus présents : orphan:a.md)"


# ── Ce qui survient pendant la mise à jour ────────────────────────────────────


def _cli(root: Path, *args: str) -> Any:
    return CliRunner().invoke(app, ["upgrade-flow", "run", "--project-root", str(root), *args])


def _pause(root: Path, run_id: str) -> None:
    engine = _engine(root)
    wfi = engine._kernel.get_instance(run_id)
    assert wfi is not None
    engine._kernel.pause(run_id, engine._ctx_for(wfi), reason="pause hold")


def test_an_unreadable_old_run_does_not_block_the_update(tmp_path: Path, played: list[str]) -> None:
    broken = _left_open(tmp_path)
    meta_path = tmp_path / "_grimoire-runtime-output" / "flows" / f"{broken}.json"
    meta_path.write_text("{", encoding="utf-8")

    payload = _run_json(tmp_path)

    assert payload["run_id"] != broken
    assert payload["stopped_at"] is None
    assert meta_path.read_text(encoding="utf-8") == "{"


def test_an_old_run_that_cannot_be_closed_is_named(
    tmp_path: Path, played: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    older, _latest = _left_open(tmp_path), _left_open(tmp_path)

    def _refuse(*_args: Any, **_kwargs: Any) -> None:
        raise GrimoireRuntimeError("journal verrouillé")

    monkeypatch.setattr(FlowEngine, "abort", _refuse)

    output = _run(tmp_path)

    assert "non fermée" in output and older in output and "journal verrouillé" in output
    assert "Mise à jour terminée." in output


def test_a_pause_landing_between_two_reads_runs_nothing(
    tmp_path: Path, played: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    waiting = _left_open(tmp_path)
    _pause(tmp_path, waiting)
    monkeypatch.setattr(FlowEngine, "hold_reason", lambda self, run_id: "")
    monkeypatch.setattr(FlowEngine, "_hold_in_force", lambda self, wfi: "pause hold")

    result = _cli(tmp_path)

    assert result.exit_code == 1, result.output
    assert "en pause" in result.output
    assert played == []


def test_a_hold_posed_during_the_replay_stops_before_the_next_step(
    tmp_path: Path, played: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _removals(monkeypatch, ["orphan:a.md"])
    waiting = _run_json(tmp_path)["run_id"]
    played.clear()
    monkeypatch.setattr(FlowEngine, "hold_reason", lambda self, run_id: "pause hold" if "preview" in played else "")

    result = _cli(tmp_path, "--json")

    payload = json.loads(result.output.strip().splitlines()[-1])
    assert result.exit_code == 1, result.output
    assert "pause hold" in payload["error"]
    assert payload["run_id"] == waiting
    assert payload["done"] == ["backup", "preview"] == played


def test_a_failed_closing_is_reported_with_the_backup(
    tmp_path: Path, played: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def _refuse(*_args: Any, **_kwargs: Any) -> None:
        raise GrimoireRuntimeError("journal illisible")

    monkeypatch.setattr(FlowEngine, "close_if_nothing_to_remove", _refuse)

    result = _cli(tmp_path, "--json")

    payload = json.loads(result.output.strip().splitlines()[-1])
    assert result.exit_code == 1, result.output
    assert payload["error"] == "journal illisible"
    assert payload["done"] == _MECHANICAL


@pytest.mark.parametrize("why", ["pause hold", "node sans checkpoint"])
def test_the_engine_closes_nothing_outside_a_free_checkpoint(
    tmp_path: Path, played: list[str], monkeypatch: pytest.MonkeyPatch, why: str
) -> None:
    run_id = _left_open(tmp_path)  # arrêtée sur `backup`, qui n'est pas un checkpoint
    if why == "pause hold":
        monkeypatch.setattr(FlowEngine, "_hold_in_force", lambda self, wfi: why)

    assert _engine(tmp_path).close_if_nothing_to_remove(run_id) == (False, None)
    assert _decisions(tmp_path, run_id) == []
    assert _engine(tmp_path).status(run_id, include_contract=False).current_node == "backup"


def test_a_pause_lifted_on_the_checkpoint_lets_it_close(
    tmp_path: Path, played: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _removals(monkeypatch, ["orphan:a.md"])
    run_id = _run_json(tmp_path)["run_id"]
    _pause(tmp_path, run_id)
    _removals(monkeypatch, [])

    closed, _plan = _engine(tmp_path).close_if_nothing_to_remove(run_id)

    assert closed
    assert _engine(tmp_path).status(run_id).status == "completed"
