"""Ce que le ledger dit d'une session : qui l'a lancée, pour quelle tâche, avec quelle PR."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from grimoire.missions.admission import ORCHESTRATION_FILE
from grimoire.missions.schemas import TaskClaim, TaskState
from grimoire.missions.service import TaskService
from grimoire.tools.workspace_fleet_ledger import _Ledger


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "_grimoire" / "standard").mkdir(parents=True)
    (tmp_path / ORCHESTRATION_FILE).write_text("ci:\n  repository: org/depot\n", encoding="utf-8")
    return tmp_path


def _task(root: Path, **fields: Any) -> str:
    ledger = TaskService(root).ledger
    missions = ledger.list_missions()
    mission = missions[0] if missions else ledger.create_mission("Mission", origin="test")
    return ledger.create_task(mission.id, "Une tâche", acceptance=("un critère",), **fields).id


def _event(root: Path, kind: str, task_id: str, payload: Any) -> None:
    TaskService(root).ledger.append_event(kind, task_id, "task", "tick", payload)


def _sha(session: str) -> dict[str, str]:
    return {"session_sha256": hashlib.sha256(session.encode()).hexdigest()}


def test_who_launched_a_session(project: Path) -> None:
    task_id = _task(project)
    _event(project, "task.session_launched", task_id, {"session_id": "ouvrier", "model": "m"})
    _event(project, "task.session_launched", task_id, {"session_id": ""})
    _event(project, "task.review_launched", task_id, _sha("relecteur"))
    _event(project, "task.review_launched", task_id, {})
    _event(project, "orchestrator.session_launched", task_id, _sha("chef"))
    _event(project, "task.arbitration_launched", task_id, _sha("arbitre"))
    ledger = TaskService(project).ledger
    ledger.transition_task(task_id, TaskState.READY, actor_id="t")
    claim = replace(TaskClaim.new(actor_id="moi", host_id="local"), session_id="la-mienne")
    ledger.transition_task(task_id, TaskState.CLAIMED, actor_id="moi", claim=claim)

    seen = _Ledger(project)

    def role(session: str) -> tuple[str | None, str | None]:
        who, task = seen.role_and_task(session)
        return who, task.id if task is not None else None

    assert role("ouvrier") == ("worker", task_id)
    assert role("relecteur") == ("reviewer", task_id)
    assert role("chef") == ("orchestrator", task_id)
    assert role("la-mienne") == (None, task_id)
    assert role("inconnue") == (None, None)
    launched = [s for s in ("ouvrier", "relecteur", "chef", "arbitre", "la-mienne") if seen.launched_by_kit(s)]
    assert launched == ["ouvrier", "relecteur", "chef", "arbitre"]
    assert seen.launch_payload(task_id)["model"] == "m"
    assert seen.launch_payload("autre") == seen.launch_payload(None) == {}


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"extra": {"pr": 12}}, {"number": 12, "url": "https://github.com/org/depot/pull/12"}),
        ({"extra": {"pr": " 34 "}}, {"number": 34, "url": "https://github.com/org/depot/pull/34"}),
        ({"extra": {"pr_url": "https://exemple.test/pull/5"}}, {"number": None, "url": "https://exemple.test/pull/5"}),
        ({"extra": {"pr": "bientôt"}}, None),
        (
            {"description": "d'abord github.com/a/b/pull/7, puis https://github.com/a/b/pull/8"},
            {"number": 8, "url": "https://github.com/a/b/pull/8"},
        ),
        ({}, None),
    ],
)
def test_the_pr_of_a_task(project: Path, fields: dict[str, Any], expected: dict[str, Any] | None) -> None:
    task_id = _task(project, **fields)

    seen = _Ledger(project)

    assert seen.pr_of(seen.tasks[task_id]) == expected
    assert seen.pr_of(seen.tasks[task_id]) == expected  # le dépôt n'est cherché qu'une fois
    assert seen.pr_of(None) is None


def test_a_merge_gives_the_pr_and_a_bad_number_is_ignored(project: Path) -> None:
    merged, noted, odd = _task(project), _task(project), _task(project)
    _event(project, "task.merged", merged, {"pr": 99})
    for bad in (True, 0, "99", None):
        _event(project, "task.merged", odd, {"pr": bad})
    TaskService(project).ledger.add_directive(noted, "voir github.com/a/b/pull/3", actor_id="g", kind="comment")

    seen = _Ledger(project)

    assert seen.pr_of(seen.tasks[merged]) == {"number": 99, "url": "https://github.com/org/depot/pull/99"}
    assert seen.pr_of(seen.tasks[noted]) == {"number": 3, "url": "https://github.com/a/b/pull/3"}
    assert seen.pr_of(seen.tasks[odd]) is None


def test_a_pr_without_a_known_repository_has_no_link(project: Path) -> None:
    (project / ORCHESTRATION_FILE).write_text("ci:\n  repository: 3\n", encoding="utf-8")
    task_id = _task(project, extra={"pr": 12})

    seen = _Ledger(project)

    assert seen.pr_of(seen.tasks[task_id]) == {"number": 12, "url": None}
