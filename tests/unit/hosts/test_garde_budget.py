"""La garde avant outil échoue fermé quand son analyse dépasse son budget.

Un hook Claude Code qui dépasse son ``timeout`` ne bloque pas l'outil, sauf
``"onFailure": "block"`` sur son gestionnaire. Deux défenses, testées ici sur
des chaînes (rien n'est exécuté) :

- côté décision : une borne de taille (refus sans analyse) et un budget de
  temps nettement sous le délai émis (refus sans révocation) ;
- côté émetteur : ``onFailure: block`` sur la garde ``PreToolUse`` seule, et
  seulement quand le lanceur du hook est trouvé.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from grimoire.bridges.schemas import HostId
from grimoire.core.agentic_standard import setup_standard_profile
from grimoire.hosts.collect import build_surface
from grimoire.hosts.decisions import HookInput, Outcome, decide_tool_policy, tool_policy
from grimoire.hosts.emitters import emitter_for
from grimoire.hosts.events import HookEvent
from grimoire.hosts.hook_launcher import UNRESOLVED
from grimoire.hosts.runtime import run_hook

pytestmark = pytest.mark.covers("host:claude-code-cli", level="integration")

#: L'enveloppe répétée : chaque mot est banal, la ligne entière ne l'est pas.
_ENVELOPE = "git -C /srv/depot "


@pytest.fixture
def governed(tmp_path: Path) -> Path:
    setup_standard_profile(tmp_path, profile_id="governed", task_id="bootstrap")
    return tmp_path


def _hook(root: Path, command: str) -> HookInput:
    return HookInput(
        event=HookEvent.PRE_TOOL_USE,
        project_root=root,
        tool_name="Bash",
        tool_input={"command": command},
        session_id="session-budget",
    )


@pytest.fixture
def revocations(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    calls: list[tuple[Any, ...]] = []

    def spy(*args: Any, **kwargs: Any) -> None:
        calls.append((args, kwargs))

    monkeypatch.setattr("grimoire.missions.mandate.revoke_every_mandate", spy)
    monkeypatch.setattr("grimoire.missions.mandate.revoke_session_mandates", spy)
    return calls


def test_a_giant_command_line_is_refused_in_bounded_time(governed: Path, revocations: list[tuple[Any, ...]]) -> None:
    command = _ENVELOPE * 20_000 + "status"
    started = time.perf_counter()
    rendered, decision, _ = run_hook(
        {
            "hook_event_name": "PreToolUse",
            "cwd": str(governed),
            "tool_name": "Bash",
            "tool_input": {"command": command},
        },
        host_id=HostId.CLAUDE_CODE_CLI,
    )
    elapsed = time.perf_counter() - started
    assert decision.outcome is Outcome.DENY
    assert rendered["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert decision.detail["policy_budget"] == "oversized"
    # Sur main, l'analyse de cette ligne durait plus de 7 s : le délai du hook (10 s) était à portée.
    assert elapsed < 1.0, f"refus en {elapsed:.2f} s"
    assert not revocations


def test_too_many_words_are_refused_without_analysis(governed: Path) -> None:
    command = "echo" + " a" * (tool_policy.MAX_COMMAND_WORDS + 1)
    assert len(command) <= tool_policy.MAX_COMMAND_CHARS
    decision = decide_tool_policy(_hook(governed, command))
    assert decision.outcome is Outcome.DENY
    assert decision.detail["policy_budget"] == "oversized"


def test_an_ordinary_command_is_still_allowed(governed: Path) -> None:
    decision = decide_tool_policy(_hook(governed, "git -C /srv/depot log --oneline -5"))
    assert decision.outcome is Outcome.ALLOW
    assert "policy_budget" not in decision.detail


def test_a_long_but_real_sized_command_is_still_judged(governed: Path) -> None:
    """Sous les bornes (environ 3 fois la plus longue commande réelle mesurée), la ligne est analysée."""
    command = _ENVELOPE * 1_000 + "status"
    assert len(command) < tool_policy.MAX_COMMAND_CHARS
    decision = decide_tool_policy(_hook(governed, command))
    assert decision.outcome is Outcome.ALLOW


def test_an_exceeded_budget_refuses_without_revoking(
    governed: Path, monkeypatch: pytest.MonkeyPatch, revocations: list[tuple[Any, ...]]
) -> None:
    monkeypatch.setattr(tool_policy, "POLICY_BUDGET_S", 0.01)
    # Sous les bornes de taille, mais assez longue pour que l'analyse réelle dépasse 10 ms.
    command = _ENVELOPE * 2_000 + "status"
    assert len(command) < tool_policy.MAX_COMMAND_CHARS
    started = time.perf_counter()
    decision = decide_tool_policy(_hook(governed, command))
    elapsed = time.perf_counter() - started
    assert decision.outcome is Outcome.DENY
    assert decision.detail["policy_budget"] == "exceeded"
    assert "budget" in decision.reason
    # Le budget posé est de 10 ms : il s'agit de prouver que la garde rend la main sans attendre le budget réel
    # (POLICY_BUDGET_S = 3 s). Les runners Windows partagés ont mesuré 0,68 s ; 2 s reste sous le budget réel.
    assert elapsed < 2.0
    assert not revocations


def test_an_error_inside_the_budgeted_analysis_still_reaches_the_caller(
    governed: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Le fil d'analyse ne doit pas avaler une panne : ``run_decision`` la change en ``ask``, jamais en ``allow``."""
    from grimoire.hosts.decisions import run_decision

    def boom(_hook: HookInput) -> None:
        raise RuntimeError("panne simulée")

    monkeypatch.setattr(tool_policy, "_evaluate_tool_policy", boom)
    decision = run_decision("grimoire.tool-policy", _hook(governed, "git status"))
    assert decision.outcome is Outcome.ASK
    assert "panne simulée" in decision.reason


def _claude_hooks(root: Path) -> tuple[dict[str, Any], Any]:
    emitter = emitter_for(HostId.CLAUDE_CODE_CLI)
    assert emitter is not None
    plan = emitter.plan(build_surface(root), root)
    (merge,) = plan.merges
    return merge.merge({})["hooks"], plan


def test_the_claude_emitter_makes_only_the_pretooluse_guard_fail_closed(governed: Path) -> None:
    hooks, _ = _claude_hooks(governed)
    assert "PreToolUse" in hooks
    for event, entries in hooks.items():
        for entry in entries:
            for handler in entry["hooks"]:
                if "--decision grimoire.dispatch-model" in handler["command"]:
                    # Consultatif : imposer un modèle n'a rien à garder, sa panne laisse passer l'appel.
                    assert "onFailure" not in handler, json.dumps(handler)
                elif event == "PreToolUse":
                    assert handler["onFailure"] == "block", json.dumps(handler)
                else:
                    assert "onFailure" not in handler, f"{event} : {json.dumps(handler)}"


def test_the_fail_closed_guard_gets_a_timeout_that_holds_under_load(governed: Path) -> None:
    """Un dépassement vaut refus : 10 s refusaient un ``ls`` sur une machine chargée (3.92.0).

    Le ``timeout`` de Claude Code est en secondes ; les hooks consultatifs gardent le leur.
    """
    from grimoire.hosts.emitters.claude_code import FAIL_CLOSED_TIMEOUT

    assert FAIL_CLOSED_TIMEOUT == 30
    hooks, _ = _claude_hooks(governed)
    handlers = [h for entry in hooks["PreToolUse"] for h in entry["hooks"]]
    guards = [h for h in handlers if h.get("onFailure") == "block"]
    assert guards
    assert all(h["timeout"] == FAIL_CLOSED_TIMEOUT for h in guards), json.dumps(guards)
    # Le conseil de modèle (#1274) n'est pas une garde : il garde son délai court.
    open_handlers = [h for h in handlers if "onFailure" not in h]
    assert all(h["timeout"] < FAIL_CLOSED_TIMEOUT for h in open_handlers), json.dumps(open_handlers)
    advisory = [h for entry in hooks["UserPromptSubmit"] for h in entry["hooks"]]
    assert all(h["timeout"] == 10 for h in advisory), json.dumps(advisory)


def test_an_open_guard_keeps_its_declared_timeout(governed: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Sans ``onFailure: block`` un dépassement laisse passer : rien à rallonger."""
    monkeypatch.setattr("grimoire.hosts.emitters.claude_code.resolve_hook_launcher", lambda _root: UNRESOLVED)
    hooks, _ = _claude_hooks(governed)
    guards = [h for entry in hooks["PreToolUse"] for h in entry["hooks"] if "--decision" not in h["command"]]
    assert guards
    assert all(h["timeout"] == 10 for h in guards), json.dumps(guards)


def _settings_with_guard(root: Path, timeout: object, name: str = "settings.json") -> None:
    settings = root / ".claude" / name
    settings.parent.mkdir(parents=True, exist_ok=True)
    handler = {
        "type": "command",
        "command": "grimoire-hook --host claude --event PreToolUse",
        "timeout": timeout,
        "onFailure": "block",
    }
    settings.write_text(
        json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [handler]}]}}), encoding="utf-8"
    )


def test_doctor_warns_about_a_short_fail_closed_timeout(tmp_path: Path) -> None:
    from grimoire.cli.doctor_hooks import check_guard_timeout

    _settings_with_guard(tmp_path, 10)
    (check,) = check_guard_timeout(tmp_path)
    assert (check.name, check.passed, check.level) == ("hook_timeout", False, "warn")
    assert "10 s" in check.detail
    assert "grimoire up" in check.remedy

    _settings_with_guard(tmp_path, 30)
    (check,) = check_guard_timeout(tmp_path)
    assert check.passed


def test_doctor_reads_settings_local_json_which_wins(tmp_path: Path) -> None:
    """Le délai de ``settings.local.json`` prime sur celui de ``settings.json`` (#1277)."""
    from grimoire.cli.doctor_hooks import check_guard_timeout

    _settings_with_guard(tmp_path, 30)
    _settings_with_guard(tmp_path, 10, name="settings.local.json")
    (check,) = check_guard_timeout(tmp_path)
    assert (check.passed, check.level) == (False, "warn")
    assert ".claude/settings.local.json: 10 s" in check.detail
    assert "settings.local.json" in check.remedy

    _settings_with_guard(tmp_path, 10)
    _settings_with_guard(tmp_path, 45, name="settings.local.json")
    (check,) = check_guard_timeout(tmp_path)
    assert check.passed, check.detail


def test_doctor_sees_a_guard_declared_only_in_settings_local_json(tmp_path: Path) -> None:
    from grimoire.cli.doctor_hooks import check_guard_timeout

    _settings_with_guard(tmp_path, 5, name="settings.local.json")
    (check,) = check_guard_timeout(tmp_path)
    assert not check.passed
    assert "5 s" in check.detail


@pytest.mark.parametrize("timeout", [True, False, "30"])
def test_doctor_flags_a_non_numeric_timeout_as_invalid(tmp_path: Path, timeout: object) -> None:
    """``bool`` sous-classe ``int`` : ``true`` n'est pas un délai de 1 s, il est invalide."""
    from grimoire.cli.doctor_hooks import check_guard_timeout

    _settings_with_guard(tmp_path, timeout)
    (check,) = check_guard_timeout(tmp_path)
    assert (check.name, check.passed, check.level) == ("hook_timeout", False, "warn")
    assert "n'est pas un nombre de secondes" in check.detail
    assert json.dumps(timeout) in check.detail


def test_hook_timeout_surfaces_in_grimoire_doctor(tmp_path: Path) -> None:
    """Le contrôle remonte dans ``grimoire doctor``, pas seulement dans ``up``."""
    from typer.testing import CliRunner

    from grimoire.cli.app import app

    runner = CliRunner()
    runner.invoke(app, ["init", str(tmp_path), "--name", "hook-timeout"])
    _settings_with_guard(tmp_path, True, name="settings.local.json")
    result = runner.invoke(app, ["-o", "json", "doctor", str(tmp_path)])
    checks = {c["name"]: c for c in json.loads(result.output)["checks"]}
    assert "hook_timeout" in checks, sorted(checks)
    assert checks["hook_timeout"]["passed"] is False
    assert "n'est pas un nombre de secondes" in checks["hook_timeout"]["detail"]


def test_doctor_says_nothing_without_a_fail_closed_guard(tmp_path: Path) -> None:
    from grimoire.cli.doctor_hooks import check_guard_timeout

    assert check_guard_timeout(tmp_path) == []


def test_an_unresolved_launcher_keeps_the_guard_open_and_says_so(
    governed: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un ``grimoire-hook`` introuvable en échec fermé refuserait chaque appel d'outil gardé."""
    monkeypatch.setattr("grimoire.hosts.emitters.claude_code.resolve_hook_launcher", lambda _root: UNRESOLVED)
    hooks, plan = _claude_hooks(governed)
    handlers = [h for entry in hooks["PreToolUse"] for h in entry["hooks"]]
    assert handlers
    assert all("onFailure" not in h for h in handlers)
    assert "hook onFailure" in {d.surface for d in plan.degradations}


def test_the_guard_still_refuses_in_time_when_the_trace_ledger_stays_locked(tmp_path: Path) -> None:
    """Le journal de traces tenu par un autre hook coûte au plus le délai court, jamais le refus.

    Avant, ``_record_decision`` attendait le verrou jusqu'à 30 s : la garde dépassait son
    ``timeout`` et l'hôte refusait même un ``ls``. Retirer le ``lock_timeout`` du runtime
    fait échouer la borne de temps ci-dessous.
    """
    from grimoire.core.fsio import locked

    (tmp_path / "_grimoire").mkdir()
    traces = tmp_path / "_grimoire-output" / "traces" / "traces.jsonl"
    traces.parent.mkdir(parents=True)
    payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": "git push --force origin main"},
        "cwd": str(tmp_path),
    }
    with locked(traces):
        started = time.perf_counter()
        rendered, _decision, _hook = run_hook(payload, host_id=HostId.CLAUDE_CODE_CLI, project_root=tmp_path)
        elapsed = time.perf_counter() - started
    assert rendered["hookSpecificOutput"]["permissionDecision"] == "deny", json.dumps(rendered)
    assert elapsed < 10, f"la garde a attendu le verrou {elapsed:.1f} s"
    assert not traces.exists() or traces.read_text(encoding="utf-8") == ""
