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
    _removals(monkeypatch, ["archived:ancien.md"])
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


@pytest.mark.parametrize("case", ["archive interdite", "archive débranchée", "agent illisible"])
def test_what_cannot_be_read_keeps_the_update_waiting(
    tmp_path: Path, played: list[str], monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    monkeypatch.setattr(project_upgrade, "projected_removals", _REAL_REMOVALS)
    root = tmp_path / "projet"
    root.mkdir()
    locked_path: Path | None = None
    if case == "archive interdite":
        locked_path = root / "_archive" / "2026-01-01-pre-1.0.0" / "orphans"
        locked_path.mkdir(parents=True)
    elif case == "archive débranchée":
        dated = root / "_archive" / "2026-01-01-pre-1.0.0"
        dated.mkdir(parents=True)
        try:
            (dated / "orphans").symlink_to(tmp_path / "disque-absent", target_is_directory=True)
        except OSError:
            pytest.skip("pas de liens symboliques ici")
    else:
        locked_path = root / ".claude" / "agents" / "ancien.md"
        locked_path.parent.mkdir(parents=True)
        locked_path.write_text("x", encoding="utf-8")
    if locked_path is not None:
        _forbidden(locked_path)

    try:
        payload = _run_json(root)
    finally:
        if locked_path is not None:
            locked_path.chmod(0o755)

    assert payload["stopped_at"] == "destructive"
    assert payload["removals_error"]
    assert _decisions(root, payload["run_id"]) == []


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
