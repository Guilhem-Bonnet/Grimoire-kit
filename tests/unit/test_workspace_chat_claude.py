"""Le chat du cockpit avec Claude Code, sans adaptateur : rien ne tourne sans message, le modèle se change à la volée."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import pytest

from grimoire.hosts import acp_hosts
from grimoire.tools import chat_journal, workspace_chat

from ._fake_claude import FakeClaude, install


@pytest.fixture
def claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeClaude]:
    monkeypatch.delenv(workspace_chat.AGENT_COMMAND_ENV, raising=False)
    monkeypatch.setenv(acp_hosts.HOST_ENV, "claude")
    monkeypatch.setenv("GRIMOIRE_COCKPIT_HOME", str(tmp_path / "ck"))
    acp_hosts.clear_probe_cache()
    yield install(tmp_path, monkeypatch)
    workspace_chat.shutdown_all()
    acp_hosts.clear_probe_cache()


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "projet"
    (path / ".git").mkdir(parents=True)
    return path


class Page:
    """Une page ouverte sur le chat : lit le flux jusqu'à ce qu'on attend."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.events: list[dict[str, Any]] = []
        self._stream = workspace_chat.chat_stream(root, parse_qs("resume=1"))
        self.until(lambda e: e["type"] == "hello")

    def until(self, wanted: Callable[[dict[str, Any]], bool], timeout: float = 15.0) -> dict[str, Any]:
        start, deadline = len(self.events), time.monotonic() + timeout
        while time.monotonic() < deadline:
            for line in next(self._stream).decode().splitlines():
                if line.startswith("data: "):
                    self.events.append(json.loads(line[6:]))
            found = next((e for e in self.events[start:] if wanted(e)), None)
            if found:
                return found
        raise AssertionError(f"événement attendu non reçu : {self.events[start:]}")

    def say(self, text: str) -> list[dict[str, Any]]:
        start = len(self.events)
        workspace_chat.chat_send(self.root, {"text": text})
        self.until(lambda e: e["type"] == "turn_ended")
        return self.events[start:]

    def close(self) -> None:
        self._stream.close()


@pytest.fixture
def page(root: Path, claude: FakeClaude) -> Iterator[Page]:
    opened = Page(root)
    yield opened
    opened.close()


def test_claude_code_installe_suffit_le_chat_repond(page: Page, claude: FakeClaude) -> None:
    assert claude.launches() == [], "ouvrir la page ne lance aucun agent"
    events = page.say("bonjour")
    text = "".join(
        e["update"]["content"]["text"] for e in events
        if e["type"] == "update" and e["update"]["sessionUpdate"] == "agent_message_chunk"
    )
    assert text == "Bonjour, je suis là." and claude.prompts() == ["bonjour"]
    (argv,) = claude.launches()
    assert argv[argv.index("--append-system-prompt") + 1] == workspace_chat.ASSISTANT_BRIEF


def test_la_permission_se_donne_dans_la_page(page: Page, claude: FakeClaude) -> None:
    workspace_chat.chat_send(page.root, {"text": "permission"})
    asked = page.until(lambda e: e["type"] == "permission")
    assert asked["tool_call"]["title"] == "Écrire notes.md"
    workspace_chat.chat_permission(page.root, {"request_id": asked["request_id"], "decision": "allow_always"})
    page.until(lambda e: e["type"] == "turn_ended")
    assert claude.answers()[0]["response"]["updatedPermissions"][0]["rules"][0]["ruleContent"] == "notes.md"


def test_les_modeles_annonces_se_choisissent_et_valent_au_message_suivant(page: Page, claude: FakeClaude) -> None:
    state = workspace_chat.chat_hosts(page.root, {})
    assert [m["id"] for m in state["models"]] == ["default", "petit", "grand"] and (state["model"], state["effort"]) == ("", "")
    page.say("bonjour")
    before = len(claude.launches())
    assert workspace_chat.chat_host(page.root, {"model": "petit"})["model"] == "petit"
    page.say("encore")
    assert [r["model"] for r in claude.requests("set_model")] == ["petit"] and len(claude.launches()) == before

    session = json.loads((page.root / workspace_chat.SESSION_RELPATH).read_text(encoding="utf-8"))["session_id"]
    workspace_chat.chat_host(page.root, {"model": "grand", "effort": "low"})
    page.say("et là ?")
    argv = claude.launches()[-1]
    assert argv[argv.index("--effort") + 1] == "low" and argv[-2:] == ["--resume", session], "la conversation continue"


@pytest.mark.parametrize("body", [{"model": "--dangereux"}, {"model": "petit", "effort": "low"}, {"effort": "low"}, {}])
def test_un_modele_ou_un_effort_non_annonce_est_refuse(root: Path, claude: FakeClaude, body: dict[str, str]) -> None:
    workspace_chat.chat_hosts(root, {})
    with pytest.raises(ValueError, match=r"inconnu|requis"):
        workspace_chat.chat_host(root, body)
    assert acp_hosts.chosen_model(root) == ("", "")


def test_changer_d_agent_remet_le_modele_par_defaut(root: Path, claude: FakeClaude) -> None:
    workspace_chat.chat_hosts(root, {})
    workspace_chat.chat_host(root, {"model": "petit"})
    assert acp_hosts.chosen_model(root) == ("petit", "")
    workspace_chat.chat_host(root, {"host": "claude"})
    assert acp_hosts.chosen_model(root) == ("", "")


def test_sans_message_l_agent_s_arrete_page_ouverte_puis_reprend(
    page: Page, claude: FakeClaude, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(workspace_chat, "IDLE_SECONDS", 0.2)
    page.say("bonjour")
    page.until(lambda e: e.get("state") == "asleep")
    assert workspace_chat.chat_state(page.root, {})["running"] is False
    events = page.say("toujours là ?")
    assert next(e for e in events if e["type"] == "ready")["resumed"] is True
    assert "--resume" in claude.launches()[-1]


def test_une_session_perdue_repart_a_neuf_et_le_dit(root: Path, claude: FakeClaude) -> None:
    workspace_chat._conversation(root)._store_session("session-perdue")
    page = Page(root)
    try:
        events = page.say("bonjour")
    finally:
        page.close()
    assert next(e for e in events if e["type"] == "ready")["resumed"] is False
    assert "--session-id" in claude.launches()[-1]


# ── Le journal ──────────────────────────────────────────────────────────────


def _chunk(text: str) -> dict[str, Any]:
    return {"type": "update", "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}}


def test_le_journal_garde_ce_qui_se_relit_et_regroupe_la_reponse(tmp_path: Path) -> None:
    journal = chat_journal.ChatJournal(tmp_path)
    for event in (
        {"type": "user", "text": "salut"}, {"type": "status", "state": "starting"}, _chunk("Bon"), _chunk("jour"),
        {"type": "permission", "request_id": "1"}, {"type": "update", "update": {"sessionUpdate": "limits_update"}},
        {"type": "turn_ended", "stop_reason": "end_turn"},
    ):
        journal.record(event)
    kept = chat_journal.ChatJournal(tmp_path).read()
    assert kept == [{"type": "user", "text": "salut"}, _chunk("Bonjour"), {"type": "turn_ended", "stop_reason": "end_turn"}]
    folder = tmp_path / chat_journal.CHAT_DIR
    assert (folder / ".gitignore").read_text(encoding="utf-8") == "*\n"


def test_le_journal_est_borne_et_survit_a_une_ligne_coupee(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chat_journal, "MAX_BYTES", 400)
    journal = chat_journal.ChatJournal(tmp_path)
    for number in range(40):
        journal.record({"type": "user", "text": f"message {number}"})
    path = tmp_path / chat_journal.CHAT_DIR / "conversation.jsonl"
    assert path.stat().st_size <= 500 and journal.read()[-1]["text"] == "message 39"
    with path.open("a", encoding="utf-8") as fh:
        fh.write('{"type": "user", "te')
    assert journal.read()[-1]["text"] == "message 39"


def test_un_journal_impossible_a_ecrire_n_arrete_pas_le_chat(tmp_path: Path) -> None:
    (tmp_path / "_grimoire-runtime-output").write_text("un fichier à la place du dossier", encoding="utf-8")
    journal = chat_journal.ChatJournal(tmp_path)
    journal.record({"type": "user", "text": "salut"})
    journal.forget()
    assert journal.read() == []
