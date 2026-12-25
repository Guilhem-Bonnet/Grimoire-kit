"""« Dépenses » : ce qui a été consommé aujourd'hui, la limite par jour et l'état des lancements.

Les journaux sont fabriqués sous un dossier personnel isolé ; aucun vrai journal n'est lu. Les gestes sont joués
contre un vrai serveur.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from grimoire.cli import cmd_cockpit
from grimoire.missions import mandate as md
from grimoire.missions.admission import CAPACITY_FILE, QUOTA_CONSUMED_EVENT, load_capacity
from grimoire.missions.breaker import trip
from grimoire.missions.mandate import AuthorityJournal
from grimoire.missions.pause import DRAIN, HOLD, SCOPE_GLOBAL, write_pause
from grimoire.missions.service import TaskService
from grimoire.tools import project_registry, workspace_depenses, workspace_fleet_live
from grimoire.tools.chat_journal import ChatJournal
from grimoire.tools.workspace_routes import GET_ROUTES, POST_ROUTES, PREFIX

from .. import _cockpit_http

DEPENSES = f"{PREFIX}depenses"
LIMITE = f"{PREFIX}depenses/limite"
NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
TODAY = "2026-12-25T00:01:00Z"
YESTERDAY = "2026-12-24T23:59:00Z"
MODEL = "claude-sonnet-4-6"


@pytest.fixture(autouse=True)
def _isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    monkeypatch.setenv("GRIMOIRE_COCKPIT_HOME", str(tmp_path / "ck"))
    monkeypatch.setenv("GRIMOIRE_CONTROL_HOME", str(tmp_path / "ctl"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    workspace_fleet_live.reset_cache()


def _project(tmp_path: Path, name: str) -> Path:
    root = tmp_path / name
    (root / ".git").mkdir(parents=True)
    (root / "_grimoire" / "standard").mkdir(parents=True)
    return root.resolve()


def _folder(root: Path) -> Path:
    folder = workspace_depenses.claude_projects_dir() / workspace_fleet_live._slug_for(root)
    folder.mkdir(parents=True, exist_ok=True)
    assert str(folder).startswith(os.environ["HOME"])  # jamais les vrais journaux
    return folder


def _line(
    mid: str,
    stamp: str = TODAY,
    *,
    tokens_in: int = 100,
    out: int = 10,
    read: int = 0,
    write: int = 0,
    split: bool = True,
    model: str = MODEL,
) -> str:
    usage: dict[str, Any] = {
        "input_tokens": tokens_in,
        "output_tokens": out,
        "cache_read_input_tokens": read,
        "cache_creation_input_tokens": write,
    }
    if split and write:
        usage["cache_creation"] = {"ephemeral_5m_input_tokens": write, "ephemeral_1h_input_tokens": 0}
    message = {"id": mid, "model": model, "usage": usage, "content": []}
    return json.dumps({"type": "assistant", "timestamp": stamp, "entrypoint": "cli", "message": message})


def _write(path: Path, lines: tuple[str, ...], stamp: datetime) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    os.utime(path, (stamp.timestamp(), stamp.timestamp()))
    return path


def _journal(root: Path, session: str, *lines: str, stamp: datetime = NOW) -> Path:
    return _write(_folder(root) / f"{session}.jsonl", lines, stamp)


def _subagent(root: Path, session: str, agent: str, *lines: str) -> Path:
    return _write(_folder(root) / session / "subagents" / f"agent-{agent}.jsonl", lines, NOW)


def _view(root: Path, **kwargs: Any) -> dict[str, Any]:
    kwargs.setdefault("now", NOW)
    kwargs.setdefault("probe", {})
    return workspace_depenses.depenses_view(root, **kwargs)


def _launch(root: Path, session: str, event: str = "task.session_launched") -> None:
    ledger = TaskService(root).ledger
    payload = (
        {"session_id": session}
        if event == "task.session_launched"
        else {"session_sha256": hashlib.sha256(session.encode()).hexdigest()}
    )
    ledger.append_event(event, "tsk-1", "task", "tick", payload)


def _register(*roots: Path) -> None:
    project_registry.save_registry(
        [{"name": root.name.title(), "path": str(root), "slug": root.name} for root in roots]
    )


# ── Compter le jour ──────────────────────────────────────────────────────────


def test_only_the_utc_day_is_counted(tmp_path: Path) -> None:
    root = _project(tmp_path, "alpha")
    _journal(root, "s1", _line("m1", YESTERDAY, tokens_in=999), _line("m2", TODAY))

    view = _view(root)

    assert view["tokens"]["total"] == 110
    assert view["day_start"] == "2026-12-25T00:00:00+00:00"
    assert view["resets_at"] == "2026-12-26T00:00:00+00:00"


def test_a_repeated_message_id_counts_once(tmp_path: Path) -> None:
    root = _project(tmp_path, "alpha")
    _journal(root, "s1", _line("m1", out=5), _line("m1", out=10), _line("m1", out=10))

    assert _view(root)["tokens"] == {"total": 110, "input": 100, "output": 10, "cache_read": 0, "cache_write": 0}


def test_a_subagent_counts_with_its_parent(tmp_path: Path) -> None:
    root = _project(tmp_path, "alpha")
    _journal(root, "s1", _line("m1", YESTERDAY), stamp=NOW - timedelta(days=1))  # parent immobile depuis hier
    _subagent(root, "s1", "a1", _line("x1"))
    _launch(root, "s1")

    assert [(s["id"], s["tokens"], s["sessions"]) for s in _view(root)["sources"]] == [("grimoire", 110, 1)]


def test_three_sources_sorted_and_empty_ones_hidden(tmp_path: Path) -> None:
    root = _project(tmp_path, "alpha")
    _journal(root, "mine", _line("m1", tokens_in=10))
    _journal(root, "chat", _line("m2", tokens_in=500))
    _journal(root, "review", _line("m3", tokens_in=2000))
    ChatJournal(root).session = "chat"
    _launch(root, "review", "task.arbitration_launched")

    assert [s["id"] for s in _view(root)["sources"]] == ["grimoire", "assistant", "conversations"]
    ChatJournal(root).forget()
    assert [s["id"] for s in _view(root)["sources"]] == ["grimoire", "conversations"]


def test_an_unreadable_journal_is_said_not_counted_zero(tmp_path: Path) -> None:
    root = _project(tmp_path, "alpha")
    _journal(root, "ok", _line("m1"))
    target = tmp_path / "ailleurs.jsonl"
    target.write_text(_line("m9") + "\n", encoding="utf-8")
    (_folder(root) / "link.jsonl").symlink_to(target)
    _journal(root, "garbage", "pas du json", "{toujours pas")
    link_time = (_folder(root) / "link.jsonl").lstat().st_mtime
    moment = datetime.fromtimestamp(link_time, UTC)
    for name in ("ok", "garbage"):
        os.utime(_folder(root) / f"{name}.jsonl", (link_time, link_time))

    view = _view(root, now=moment)

    assert view["ignored"] == 2
    assert view["cost_status"] != "exact"


def test_a_folder_that_cannot_be_listed_is_said(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path, "alpha")
    _journal(root, "s1", _line("m1"))
    folder = _folder(root)
    real = os.scandir

    def refused(path: Any) -> Any:
        if Path(path) == folder:
            raise PermissionError("non")
        return real(path)

    monkeypatch.setattr(os, "scandir", refused)

    assert _view(root)["ignored"] == 1


def test_a_linked_session_folder_is_said_and_never_followed(tmp_path: Path) -> None:
    root = _project(tmp_path, "alpha")
    _subagent(root, "s1", "a", _line("m1"))
    outside = tmp_path / "ailleurs"
    _write(outside / "subagents" / "agent-b.jsonl", (_line("m2"),), NOW)
    (_folder(root) / "lien").symlink_to(outside)
    (_folder(root) / "lien-vide").symlink_to(tmp_path)
    (_folder(root) / "s2").mkdir()
    (_folder(root) / "s2" / "subagents").symlink_to(outside / "subagents")
    (_folder(root) / "note.txt").write_text("rien à compter", encoding="utf-8")
    (_folder(root) / "s1" / "subagents" / "autre.jsonl").write_text(_line("m3") + "\n", encoding="utf-8")

    view = _view(root)

    assert (view["tokens"]["total"], view["ignored"]) == (110, 2)


def test_a_journal_gone_or_unreadable_during_the_read_is_said(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path, "alpha")
    kept = _journal(root, "s1", _line("m1"))
    gone = kept.with_name("disparu.jsonl")
    assert workspace_fleet_live.read_day_journal(gone, "2026-12-25").unreadable

    def broken(_path: Path) -> Any:
        raise OSError("lecture interrompue")

    monkeypatch.setattr(workspace_fleet_live, "_state_for", broken)

    assert _view(root)["ignored"] == 1


def test_old_day_summaries_leave_the_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path, "alpha")
    for name in ("s1", "s2", "s3"):
        _journal(root, name, _line(name))
    monkeypatch.setattr(workspace_fleet_live, "MAX_DAY_JOURNALS", 2)

    assert _view(root)["tokens"]["total"] == 330
    assert len(workspace_fleet_live._DAYS) == 2


def test_a_call_without_usable_counters_or_date_is_a_lower_bound(tmp_path: Path) -> None:
    root = _project(tmp_path, "alpha")
    broken = json.dumps(
        {"type": "assistant", "timestamp": TODAY, "message": {"id": "z", "model": MODEL, "usage": {}, "content": []}}
    )
    _journal(root, "s1", _line("m1"), broken)
    assert _view(root)["cost_status"] == "lower_bound"

    _journal(root, "s1", _line("m1"))
    _journal(root, "s2", _line("m2", ""))
    view = _view(root)
    assert view["cost_status"] == "lower_bound" and view["tokens"]["total"] == 110


def test_cost_is_exact_only_when_every_call_has_a_price(tmp_path: Path) -> None:
    root = _project(tmp_path, "alpha")
    _journal(root, "s1", _line("m1", tokens_in=1_000_000, out=0, read=1_000_000, write=1_000_000))
    exact = _view(root)
    assert exact["cost_status"] == "exact"

    _journal(root, "s2", _line("m2", model="modele-inconnu"))
    bounded = _view(root)

    assert bounded["cost_status"] == "lower_bound"
    assert bounded["cost_usd"] == pytest.approx(exact["cost_usd"])


def test_a_price_declared_by_the_project_wins(tmp_path: Path) -> None:
    root = _project(tmp_path, "alpha")
    (root / "_grimoire" / "standard" / "llm-provider-registry.yaml").write_text(
        '$schema: "grimoire-llm-provider-registry/v1"\n'
        "providers:\n"
        '  - id: "maison"\n'
        "    enabled: true\n"
        '    provider_type: "hosted"\n'
        '    currency: "api"\n'
        '    invocation: "x {model} {prompt}"\n'
        "    models:\n"
        '      - id: "maison-1"\n'
        '        tier: "mid"\n'
        "        pricing: {input_per_mtok: 1.0, output_per_mtok: 2.0}\n",
        encoding="utf-8",
    )
    _journal(root, "s1", _line("m1", tokens_in=1_000_000, out=1_000_000, model="maison-1"))

    assert _view(root)["cost_usd"] == pytest.approx(3.0)


def test_no_known_price_gives_no_price(tmp_path: Path) -> None:
    root = _project(tmp_path, "alpha")
    _journal(root, "s1", _line("m1", write=50, split=False))

    view = _view(root)

    assert (view["cost_usd"], view["cost_status"]) == (None, "unknown")


def test_nothing_consumed(tmp_path: Path) -> None:
    view = _view(_project(tmp_path, "alpha"))
    assert view["tokens"]["total"] == 0 and view["sources"] == [] and view["ignored"] == 0
    assert view["notes"] == []


def test_a_second_read_opens_nothing_and_fleet_live_is_unchanged(tmp_path: Path) -> None:
    root = _project(tmp_path, "alpha")
    _journal(root, "s1", _line("m1"), _line("m1", out=20))
    before = workspace_fleet_live.fleet_live_view(root, now=NOW)["sessions"][0]["usage"]
    first = _view(root)
    opened = workspace_fleet_live.stats()["opens"]

    second = _view(root)

    assert second["tokens"] == first["tokens"]
    assert workspace_fleet_live.stats()["opens"] == opened
    assert before == workspace_fleet_live.fleet_live_view(root, now=NOW)["sessions"][0]["usage"]


def test_an_evicted_state_is_not_reread(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path, "alpha")
    for index in range(4):
        _journal(root, f"s{index}", _line(f"m{index}"))
    monkeypatch.setattr(workspace_fleet_live, "MAX_FILE_STATES", 2)
    _view(root)
    opened = workspace_fleet_live.stats()["opens"]

    assert _view(root)["tokens"]["total"] == 440
    assert workspace_fleet_live.stats()["opens"] == opened


def test_a_grown_journal_is_read_again(tmp_path: Path) -> None:
    root = _project(tmp_path, "alpha")
    path = _journal(root, "s1", _line("m1"))
    assert _view(root)["tokens"]["total"] == 110
    with path.open("a", encoding="utf-8") as handle:
        handle.write(_line("m2") + "\n")

    assert _view(root)["tokens"]["total"] == 220


def test_all_projects_one_line_each(tmp_path: Path) -> None:
    alpha, beta = _project(tmp_path, "alpha"), _project(tmp_path, "beta")
    _register(alpha, beta)
    _journal(alpha, "a", _line("m1"))
    _journal(beta, "b", _line("m2", tokens_in=900))
    write_pause(beta, mode=DRAIN, actor="cli")

    view = _view(alpha, project="*")

    assert [(p["slug"], p["tokens"], p["blocked"]) for p in view["projects"]] == [
        ("beta", 910, True),
        ("alpha", 110, False),
    ]
    assert view["tokens"]["total"] == 1020 and view["cap"] is None
    assert view["launches"]["allowed"] is True and view["launches"]["blocked_projects"] == 1


# ── Limite comptée, lancements, sessions en cours ────────────────────────────


def _consumed(root: Path, **payload: Any) -> None:
    TaskService(root).ledger.append_event(QUOTA_CONSUMED_EVENT, "tsk-1", "task", "tick", payload)


def test_cap_is_what_admission_counts(tmp_path: Path) -> None:
    root = _project(tmp_path, "alpha")
    (root / CAPACITY_FILE).write_text("quota:\n  tokens_per_day: 1000\n", encoding="utf-8")
    _journal(root, "s1", _line("m1"))
    _consumed(root, session="s", tokens=1500, status="lower_bound")

    cap = _view(root, now=datetime.now(UTC))["cap"]

    assert cap == {
        "tokens_per_day": 1000,
        "used": 1500,
        "status": "lower_bound",
        "reached": True,
        "holds_on_unknown": False,
        "closed": "",
        "error": "",
    }


def test_cap_unknown_is_said(tmp_path: Path) -> None:
    root = _project(tmp_path, "alpha")
    (root / CAPACITY_FILE).write_text("quota:\n  tokens_per_day: 1000\n", encoding="utf-8")
    _consumed(root, session="s", status="unknown", tokens=None)

    cap = _view(root, now=datetime.now(UTC))["cap"]

    assert cap["status"] == "unknown" and cap["used"] is None and cap["holds_on_unknown"] is True
    assert cap["reached"] is False


def test_an_unreadable_capacity_is_an_error_not_no_limit(tmp_path: Path) -> None:
    root = _project(tmp_path, "alpha")
    (root / CAPACITY_FILE).write_text("quota: [\n", encoding="utf-8")

    cap = _view(root)["cap"]

    assert cap["tokens_per_day"] is None and cap["error"]


@pytest.mark.parametrize(
    ("pause", "expected"),
    [
        (None, (True, "")),
        ("machine", (False, "machine")),
        ("project", (False, "project")),
        ("breaker", (False, "failures")),
    ],
)
def test_launches(tmp_path: Path, pause: str | None, expected: tuple[bool, str]) -> None:
    root = _project(tmp_path, "alpha")
    if pause == "machine":
        write_pause(root, mode=HOLD, scope=SCOPE_GLOBAL, actor="cockpit")
    elif pause == "project":
        write_pause(root, mode=DRAIN, actor="cli")
    elif pause == "breaker":
        trip(root, "trois échecs", source="manual")

    launches = _view(root)["launches"]

    assert (launches["allowed"], launches["blocked_by"]) == expected


@pytest.mark.parametrize(("timed", "said"), [(False, "Rien ne se lance tout seul"), (True, "peut lancer des agents")])
def test_allowed_launches_say_whether_anything_starts_by_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, timed: bool, said: str
) -> None:
    root = _project(tmp_path, "alpha")
    _register(root)
    monkeypatch.setattr(workspace_depenses.workspace_pilotage, "_timer_view", lambda _root: {"installed": timed})

    assert said in _view(root)["launches"]["sentence"]
    assert said in _view(root, project="*")["launches"]["sentence"]


def test_a_timer_whose_tool_cannot_be_counted_says_why_nothing_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path, "alpha")
    _register(root)
    monkeypatch.setattr(workspace_depenses.workspace_pilotage, "_timer_view", lambda _root: {"installed": True})
    standard = root / "_grimoire" / "standard"
    standard.mkdir(parents=True, exist_ok=True)
    worker = "enabled: true, permission_mode: acceptEdits, host: gemini"
    (standard / "orchestration-policy.yaml").write_text(f"orchestrator:\n  roles:\n    worker: {{{worker}}}\n", encoding="utf-8")
    assert "peut lancer des agents" in _view(root)["launches"]["sentence"]
    (standard / "capacity.yaml").write_text("quota:\n  tokens_per_day: 1000\n", encoding="utf-8")
    for project in ("", "*"):
        assert "ne sait pas compter les jetons de gemini" in _view(root, project=project)["launches"]["sentence"]


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="droits POSIX, sans super-utilisateur")
def test_a_closed_project_does_not_take_the_page_of_the_others_down(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    roots = [_project(tmp_path, name) for name in ("alpha", "beta")]
    _register(*roots)
    monkeypatch.setattr(workspace_depenses.workspace_pilotage, "_timer_view", lambda _root: {"installed": True})
    closed = roots[1] / "_grimoire" / "standard"
    closed.mkdir(parents=True, exist_ok=True)
    closed.chmod(0)
    try:
        assert {row["slug"] for row in _view(roots[0], project="*")["projects"]} == {"alpha", "beta"}
    finally:
        closed.chmod(0o755)


def test_running_counts_live_kit_and_claimed_sessions(tmp_path: Path) -> None:
    root = _project(tmp_path, "alpha")
    _journal(root, "live", _line("m1", "2026-12-25T11:59:00Z"))
    _journal(root, "old", _line("m2", "2026-12-25T01:00:00Z"), stamp=NOW - timedelta(hours=11))
    _journal(root, "person", _line("m3", "2026-12-25T11:59:00Z"))
    _launch(root, "live")
    _launch(root, "old")
    _launch(root, "waiting-elsewhere")

    assert _view(root)["running"] == 1
    probe = {"waiting-elsewhere": {"status": "waiting"}, "person": {"status": "busy"}}
    assert _view(root, probe=probe)["running"] == 2


def test_an_unreadable_ledger_is_said(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path, "alpha")
    _journal(root, "s1", _line("m1"))
    _launch(root, "s1")

    def broken(_self: Any) -> Any:
        raise OSError("ledger illisible")

    monkeypatch.setattr(TaskService, "list_tasks", broken)

    view = _view(root)

    assert view["notes"] == [workspace_depenses._LEDGER_NOTE]


def test_copilot_logs_are_said_not_counted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path, "alpha")
    _journal(root, "s1", _line("m1"))
    monkeypatch.setattr(workspace_depenses, "journals_by_root", lambda *_a, **_k: ({0: [object()]}, 0))

    view = _view(root)

    assert any("Copilot" in note for note in view["notes"]) and view["cost_status"] == "lower_bound"


def test_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("grimoire.tools.workspace_routes._host_entries", lambda: None)
    root = _project(tmp_path, "alpha")

    assert GET_ROUTES[DEPENSES](root, {})["projects"][0]["slug"] == "alpha"
    assert POST_ROUTES[LIMITE] is workspace_depenses.set_limit


# ── Écrire la limite ─────────────────────────────────────────────────────────


def _key() -> str:
    return md.ensure_control_key().read_text(encoding="utf-8").strip()


@pytest.fixture
def duo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[int, Path, Path]]:
    alpha, beta = _project(tmp_path, "alpha"), _project(tmp_path, "beta")
    _register(alpha, beta)
    project_registry.set_selected_slug("alpha")
    monkeypatch.setattr(cmd_cockpit, "_OPENING_SLUG", "alpha")
    monkeypatch.setattr(cmd_cockpit, "_OPENING_PATH", alpha)
    cmd_cockpit._API_CACHE.clear()
    httpd = cmd_cockpit.ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(cmd_cockpit._CockpitHandler, directory=str(tmp_path))
    )
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        yield httpd.server_address[1], alpha, beta
    finally:
        httpd.shutdown()
        httpd.server_close()
        cmd_cockpit._API_CACHE.clear()


def _post(
    port: int, slug: str, value: Any, *, key: str | None = None, extra: dict[str, Any] | None = None
) -> tuple[int, Any]:
    body = {"project": slug, "control_key": _key() if key is None else key, "tokens_per_day": value, **(extra or {})}
    return _cockpit_http.post(port, f"{LIMITE}?project={slug}", body)


COMMENTED = """\
# Mon réglage de capacité.
version: 1
quota:
  tokens_per_day: unlimited  # on verra plus tard
  on_unknown: count_known
pools:
  ci:
    runners: 2  # deux seulement
"""


def test_the_limit_is_written_without_losing_anything(duo: tuple[int, Path, Path]) -> None:
    port, alpha, beta = duo
    (beta / CAPACITY_FILE).write_text(COMMENTED, encoding="utf-8")

    status, body = _post(port, "beta", 5_000_000)

    assert status == 200, body
    written = (beta / CAPACITY_FILE).read_text(encoding="utf-8")
    # La colonne d'un commentaire est gardée : seul le nombre d'espaces qui le précèdent peut bouger.
    assert re.sub(r" +#", " #", written) == re.sub(r" +#", " #", COMMENTED.replace("unlimited", "5000000"))
    assert body["journaled"] is True and body["tokens_per_day"] == 5_000_000
    assert not (alpha / CAPACITY_FILE).exists()
    last = AuthorityJournal().read()[-1]
    assert (last["gesture"], last["tokens_per_day"], last["previous"]) == ("quota_limit", 5_000_000, "unlimited")

    status, _ = _post(port, "beta", "unlimited")
    assert status == 200 and load_capacity(beta).unlimited


@pytest.mark.parametrize(
    "before",
    [
        None,
        "",
        "# seulement un commentaire\n",
        "version: 1\npools:\n  ci:\n    runners: 2\n",
        "usage_rules:\n    -   {id: gros, scope: day, metric: tokens, threshold: 50, action: pause}\n",
    ],
)
def test_the_limit_is_written_into_a_bare_file(duo: tuple[int, Path, Path], before: str | None) -> None:
    port, alpha, _ = duo
    if before is not None:
        (alpha / CAPACITY_FILE).write_text(before, encoding="utf-8")

    status, body = _post(port, "alpha", 1_000_000)

    assert status == 200, body
    assert load_capacity(alpha).tokens_per_day == 1_000_000
    written = (alpha / CAPACITY_FILE).read_text(encoding="utf-8")
    assert all(line in written for line in (before or "").splitlines())


def test_the_cockpit_serves_all_projects(duo: tuple[int, Path, Path]) -> None:
    port, _alpha, _beta = duo

    status, body = _cockpit_http.get(port, f"{DEPENSES}?all=1")

    assert status == 200, body
    assert sorted(p["slug"] for p in body["projects"]) == ["alpha", "beta"] and body["cap"] is None


def test_without_the_key_nothing_is_written(duo: tuple[int, Path, Path]) -> None:
    port, alpha, _ = duo
    _key()
    for key in ("", "faux"):
        status, _body = _post(port, "alpha", 1000, key=key)
        assert status == 403
    assert not (alpha / CAPACITY_FILE).exists()

    assert _post(port, "alpha", 100)[0] == 200
    before = (alpha / CAPACITY_FILE).read_bytes()
    body = {"project": "alpha", "tokens_per_day": "unlimited"}  # aucune clé, et un réglage déjà là
    status, _body = _cockpit_http.post(port, f"{LIMITE}?project=alpha", body)
    assert (status, (alpha / CAPACITY_FILE).read_bytes()) == (403, before)


def test_an_unconfirmed_project_and_a_dictation_are_refused(duo: tuple[int, Path, Path]) -> None:
    port, alpha, beta = duo
    status, _ = _post(port, "alpha", 1000, extra={"project": "beta"})
    assert status == 400
    with pytest.raises(ValueError, match="projet"):
        workspace_depenses.set_limit(alpha, {"tokens_per_day": 1000, "control_key": _key()})
    dictated = {"project": "alpha", "tokens_per_day": 1000, "control_key": _key(), "dictation": True}
    with pytest.raises(ValueError, match="dicte"):
        workspace_depenses.set_limit(alpha, dictated)
    assert not (alpha / CAPACITY_FILE).exists() and not (beta / CAPACITY_FILE).exists()


@pytest.mark.parametrize("value", [0, -5, True, 1.5, "5000000", None, 10**16])
def test_only_a_positive_integer_or_unlimited(duo: tuple[int, Path, Path], value: Any) -> None:
    port, alpha, _ = duo
    status, _ = _post(port, "alpha", value)
    assert status == 400
    assert not (alpha / CAPACITY_FILE).exists()


@pytest.mark.parametrize(
    "broken", ["quota: [\n", "quota:\n  tokens_per_day: beaucoup\n", "quota:\n", "- liste\n", "bizarre: 1\n"]
)
def test_an_unreadable_capacity_is_not_rewritten(duo: tuple[int, Path, Path], broken: str) -> None:
    port, alpha, _ = duo
    (alpha / CAPACITY_FILE).write_text(broken, encoding="utf-8")

    status, body = _post(port, "alpha", 1000)

    assert status == 400 and "capacity.yaml" in body["error"]
    assert (alpha / CAPACITY_FILE).read_text(encoding="utf-8") == broken
    with pytest.raises(workspace_depenses.CapacityConflictError):
        workspace_depenses.set_limit(alpha, {"project": "alpha", "tokens_per_day": 1000, "control_key": _key()})


def test_a_project_without_grimoire_is_refused(tmp_path: Path) -> None:
    bare = tmp_path / "nu"
    (bare / ".git").mkdir(parents=True)
    _register(bare.resolve())
    with pytest.raises(ValueError, match="Grimoire"):
        workspace_depenses.set_limit(bare.resolve(), {"project": "nu", "tokens_per_day": 1, "control_key": _key()})
    assert not (bare / "_grimoire").exists()


@pytest.mark.parametrize("to_itself", [False, True], ids=["vers un autre fichier", "vers lui-même"])
def test_a_linked_capacity_is_not_replaced(duo: tuple[int, Path, Path], tmp_path: Path, to_itself: bool) -> None:
    port, alpha, _ = duo
    shared = tmp_path / "partage.yaml"
    shared.write_text("version: 1\n", encoding="utf-8")
    (alpha / CAPACITY_FILE).symlink_to(alpha / CAPACITY_FILE if to_itself else shared)

    status, _ = _post(port, "alpha", 1000)

    assert status == 400 and (alpha / CAPACITY_FILE).is_symlink()


def test_a_linked_folder_never_changes_the_limit_of_another_project(duo: tuple[int, Path, Path]) -> None:
    port, alpha, beta = duo
    (beta / CAPACITY_FILE).write_text("quota:\n  tokens_per_day: 5000\n", encoding="utf-8")
    (alpha / CAPACITY_FILE).parent.rmdir()
    (alpha / CAPACITY_FILE).parent.symlink_to((beta / CAPACITY_FILE).parent)

    status, _ = _post(port, "alpha", 900)

    assert (status, load_capacity(beta).tokens_per_day) == (400, 5000)


def test_raising_the_limit_needs_a_readable_journal_lowering_does_not(
    duo: tuple[int, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    port, alpha, _ = duo
    assert _post(port, "alpha", 5000)[0] == 200

    def broken(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("journal rompu")

    monkeypatch.setattr(AuthorityJournal, "read", broken)
    monkeypatch.setattr(AuthorityJournal, "append", broken)

    for value in (9000, "unlimited"):
        status, body = _post(port, "alpha", value)
        assert status == 400 and "journal" in body["error"]
    status, body = _post(port, "alpha", 100)
    assert status == 200 and body["journaled"] is False
    assert load_capacity(alpha).tokens_per_day == 100


def test_the_single_project_server_refuses_an_unreadable_capacity_too(tmp_path: Path) -> None:
    from http.server import ThreadingHTTPServer

    from grimoire.data import web_path
    from grimoire.tools.forge_server import ForgeAPI, make_handler

    root = _project(tmp_path, "solo")
    _register(root)
    (root / CAPACITY_FILE).write_text("quota: [\n", encoding="utf-8")
    api = ForgeAPI(root, Path(__file__).resolve().parents[3], web_path())
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(api))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        body = {"project": "solo", "tokens_per_day": 1, "control_key": _key()}
        status, answer = _cockpit_http.post(httpd.server_address[1], LIMITE, body)
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert status == 400 and "capacity.yaml" in answer["error"], answer


# ── Après relecture : la page ne dit rien de plus que ce qui se passe ─────────


def test_a_pause_on_one_task_does_not_block_the_project(tmp_path: Path) -> None:
    root = _project(tmp_path, "alpha")

    write_pause(root, mode=DRAIN, scope="project", actor="t", origin="human", tasks=("tsk-1",))
    write_pause(root, mode=HOLD, scope=SCOPE_GLOBAL, actor="t", origin="human", tasks=("tsk-2",))

    assert _view(root)["launches"]["allowed"] is True


@pytest.mark.parametrize(
    ("capacity", "start"),
    [
        ("quota:\n  tokens_per_day: 100\n", "Limite du jour atteinte"),
        ("quota:\n  tokens_per_day: 0\n", "Autorisés, mais retenus"),
    ],
    ids=["atteinte", "illisible"],
)
def test_allowed_launches_say_when_the_limit_holds_them(tmp_path: Path, capacity: str, start: str) -> None:
    root = _project(tmp_path, "alpha")
    (root / CAPACITY_FILE).write_text(capacity, encoding="utf-8")
    TaskService(root).ledger.append_event(
        QUOTA_CONSUMED_EVENT, "tsk-1", "task", "tick", {"session": "s", "tokens": 500, "status": "lower_bound"}
    )

    launches = workspace_depenses.depenses_view(root, probe={})["launches"]

    assert launches["allowed"] is True
    assert launches["sentence"].startswith(start)


def test_a_project_whose_name_starts_another_one_keeps_its_own_tokens(tmp_path: Path) -> None:
    app, web = _project(tmp_path, "app"), _project(tmp_path, "app-web")
    project_registry.save_registry(
        [{"name": "A", "path": str(app), "slug": "application"}, {"name": "B", "path": str(web), "slug": "web"}]
    )
    worktree = workspace_depenses.claude_projects_dir() / f"{workspace_fleet_live._slug_for(web)}--claude-worktrees-x"
    _write(worktree / "s.jsonl", (_line("m1"),), NOW)

    assert _view(app)["tokens"]["total"] == 0
    assert _view(app)["notes"] == []
    assert _view(web)["tokens"]["total"] == 110
    everything = _view(app, project="*")
    assert {row["slug"]: row["tokens"] for row in everything["projects"]} == {"application": 0, "web": 110}


def test_a_registered_project_whose_folder_is_gone_is_said(tmp_path: Path) -> None:
    alive, gone = _project(tmp_path, "alive"), (tmp_path / "gone").resolve()
    _register(alive, gone)
    assert _view(alive, project="*")["notes"] == []

    _journal(gone, "s1", _line("m1"))

    assert _view(alive, project="*")["notes"] == [
        "1 projet enregistré n’a plus son dossier : sa consommation n’est pas comptée."
    ]

    other = (tmp_path / "parti").resolve()
    _register(alive, gone, other)
    _journal(other, "s2", _line("m2"))

    assert _view(alive, project="*")["notes"] == [
        "2 projets enregistrés n’ont plus leur dossier : leur consommation n’est pas comptée."
    ]


def test_a_conversation_opened_in_a_subfolder_is_said(tmp_path: Path) -> None:
    root = _project(tmp_path, "app")
    (root / "web" / "ui").mkdir(parents=True)

    _journal(root / "web" / "ui", "s1", _line("m1"))
    view = _view(root)

    assert view["notes"] == ["Des conversations ouvertes dans un sous-dossier ne sont pas comptées."]


def test_damaged_lines_make_the_total_a_minimum(tmp_path: Path) -> None:
    root = _project(tmp_path, "alpha")
    _journal(root, "s1", _line("m1"), "{{{")

    view = _view(root)

    assert view["notes"] == ["Des lignes n’ont pas pu être lues : le total est un minimum."]
    assert view["cost_status"] == "lower_bound"


@pytest.mark.parametrize("how", ["disque plein", "liste"])
def test_a_limit_that_cannot_be_written_is_refused_in_words(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    root = _project(tmp_path, "alpha")
    before = "[]\n" if how == "liste" else "quota:\n  tokens_per_day: 5\n"
    (root / CAPACITY_FILE).write_text(before, encoding="utf-8")
    monkeypatch.setattr(workspace_depenses, "require_human_key", lambda *a: None)
    _register(root)
    if how == "disque plein":

        def full(*args: Any) -> None:
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(workspace_depenses, "atomic_write", full)

    with pytest.raises(workspace_depenses.CapacityConflictError) as refused:
        workspace_depenses.set_limit(root, {"project": "alpha", "tokens_per_day": 7})

    assert str(root) not in str(refused.value)
    assert (root / CAPACITY_FILE).read_text(encoding="utf-8") == before


@pytest.mark.parametrize(("query", "everything"), [("1", True), ("0", False), ("non", False)])
def test_only_all_equals_one_means_every_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, query: str, everything: bool
) -> None:
    root = _project(tmp_path, "alpha")
    monkeypatch.setattr("grimoire.tools.workspace_routes._host_entries", dict)

    view = workspace_depenses.GET_ROUTES[DEPENSES](root, {"all": [query]})

    assert (view["cap"] is None) is everything
