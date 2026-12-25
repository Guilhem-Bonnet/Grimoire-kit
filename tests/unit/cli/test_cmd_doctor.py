"""``grimoire doctor`` : un contrôle qui lève ne fait plus tomber le diagnostic."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from rich.console import Console
from typer.testing import CliRunner

from grimoire.cli.app import app
from grimoire.cli.cmd_doctor import CHECKS, render

runner = CliRunner()


def _boom(*_args: object, **_kwargs: object) -> None:
    raise RuntimeError("cassé")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "project-context.yaml").write_text(
        'project:\n  name: "p"\nmemory:\n  backend: "auto"\nagents:\n  archetype: "minimal"\n', encoding="utf-8"
    )
    return tmp_path


def test_a_crashing_check_is_reported_by_name_and_the_others_still_run(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("grimoire.core.integrity.integrity_checks", _boom)

    result = runner.invoke(app, ["doctor", str(project), "-o", "json"])

    assert result.exit_code == 1
    checks = {c["name"]: c for c in json.loads(result.stdout)["checks"]}
    assert checks["kit_integrity"] == {
        "name": "kit_integrity",
        "passed": False,
        "detail": "contrôle kit_integrity interrompu : RuntimeError : cassé",
    }
    assert checks["python"]["passed"]


def test_checks_run_in_the_order_of_the_report() -> None:
    assert [check.name for check in CHECKS] == [
        "config_exists", "config_valid", "structure", "archetype", "model_rates_dated", "artifact_fix",
        "agents_discoverable", "kit_integrity", "tool_version", "trust_level", "host_brake", "override_drift",
        "policy_budget_guard", "task_unification", "profile_floor", "skill_spec", "semantic", "hosts_enabled",
        "memory_checks", "voice", "dependency_scan", "env_scan", "agent_freshness", "python",
    ]


@pytest.mark.parametrize(
    ("result", "line"),
    [
        ({"name": "n", "passed": True, "detail": "d"}, "OK  d"),
        ({"name": "n", "passed": True, "detail": "d", "level": "warn"}, "WARN  d"),
        ({"name": "n", "passed": True, "detail": "d", "optional": True}, "○  d"),
        ({"name": "n", "passed": True, "detail": "d", "level": "ok", "optional": True}, "OK  d"),
        ({"name": "n", "passed": False, "detail": "", "level": "warn"}, "FAIL  n"),
        ({"name": "n", "passed": True, "detail": "extra[voice]"}, "OK  extra[voice]"),
    ],
)
def test_render_tags_each_result(result: dict[str, object], line: str) -> None:
    out = io.StringIO()
    render(result, Console(file=out, width=200))
    assert out.getvalue().strip() == line


def test_render_shows_the_remedy_only_when_asked_and_needed() -> None:
    result = {"name": "n", "passed": True, "detail": "d", "level": "warn", "remedy": "grimoire up"}
    shown, hidden = io.StringIO(), io.StringIO()
    render(result, Console(file=shown, width=200), remedy=True)
    render(result, Console(file=hidden, width=200))
    assert "remedy: grimoire up" in shown.getvalue() and "remedy" not in hidden.getvalue()
