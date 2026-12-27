"""``grimoire doctor`` : un contrôle qui lève ne fait plus tomber le diagnostic."""

from __future__ import annotations

import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from rich.console import Console
from typer.testing import CliRunner

from grimoire.cli.app import app
from grimoire.cli.cmd_doctor import CHECKS, render
from grimoire.core.exceptions import GrimoireAgentError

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
        "detail": "Ce point n'est pas vérifié, contrôle kit_integrity interrompu : RuntimeError : cassé",
    }
    assert checks["python"]["passed"]


def test_checks_run_in_the_order_of_the_report() -> None:
    assert [check.name for check in CHECKS] == [
        "config_exists", "config_valid", "structure", "archetype", "model_rates_dated", "artifact_fix",
        "agents_discoverable", "kit_integrity", "in_a_project", "tool_version", "trust_level", "host_brake", "notify_command",
        "moa_moe", "override_drift", "policy_budget_guard", "task_unification", "profile_floor", "skill_spec",
        "semantic", "hosts_enabled", "memory_checks", "voice", "dependency_scan", "env_scan", "agent_freshness", "python",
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
        ({"name": "notify_command", "passed": False, "detail": "d", "level": "warn"}, "WARN  d"),
        ({"name": "notify_command", "passed": False, "detail": "interrompu"}, "FAIL  interrompu"),
    ],
)
def test_render_tags_each_result(result: dict[str, object], line: str) -> None:
    out = io.StringIO()
    render(result, Console(file=out, width=200))
    assert out.getvalue().strip() == line


def test_render_shows_the_remedy_only_when_needed() -> None:
    result = {"name": "n", "passed": True, "detail": "d", "level": "warn", "remedy": "grimoire up"}
    shown, hidden = io.StringIO(), io.StringIO()
    render(result, Console(file=shown, width=200))
    render({**result, "level": "ok"}, Console(file=hidden, width=200))
    assert "remedy: grimoire up" in shown.getvalue() and "remedy" not in hidden.getvalue()


def test_rarely_reached_findings_keep_their_shape(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    drifts = [
        SimpleNamespace(name="a", status="fresh"),
        SimpleNamespace(name="b", status="stale", convertible=True),
        SimpleNamespace(name="c", status="stale", convertible=False),
    ]
    monkeypatch.setattr("grimoire.core.override_drift.project_override_drift", lambda _t: drifts)
    monkeypatch.setattr("grimoire.core.override_drift.describe_drift", lambda _d: ("warn", "b a bougé"))
    monkeypatch.setattr("grimoire.tools.cost_model.rate_card_age_warning", lambda _d: "tarifs anciens")
    monkeypatch.setattr("grimoire.core.config.GrimoireConfig.validate", lambda _s: ["clé douteuse"])
    monkeypatch.setattr(
        "grimoire.core.agent_freshness.project_agent_freshness",
        lambda *_a: (_ for _ in ()).throw(GrimoireAgentError("illisible")),
    )

    result = runner.invoke(app, ["doctor", str(project), "-o", "json"])

    checks = {c["name"]: c for c in json.loads(result.stdout)["checks"]}
    assert checks["override_drift_b"] == {"name": "override_drift_b", "passed": True, "detail": "b a bougé", "level": "warn",
                                         "remedy": "grimoire agent override convert b"}
    assert checks["override_drift_c"]["remedy"] == "grimoire agent override keep c"
    assert "override_drift_a" not in checks
    assert checks["model_rates_dated"]["detail"] == "avertissement : tarifs anciens"
    assert checks["semantic"] == {"name": "semantic", "passed": False, "detail": "clé douteuse", "remedy": "grimoire validate"}
    assert checks["agent_freshness"]["detail"] == "Fraîcheur des agents non évaluée : illisible"
    assert checks["agent_freshness"]["level"] == "info"
