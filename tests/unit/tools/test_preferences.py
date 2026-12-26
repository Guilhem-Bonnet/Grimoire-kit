"""Les choix de la personne : ils valent pour tous ses projets, et survivent au cockpit qu'on arrête et qu'on relance."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from grimoire.cli.app import app
from grimoire.tools import project_registry as registry
from grimoire.tools import workspace_atelier
from grimoire.voice.settings import personal_choice, set_personal_choice


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("GRIMOIRE_COCKPIT_HOME", str(tmp_path / "cockpit"))
    return tmp_path / "cockpit"


@pytest.mark.parametrize("life", [["stop"], ["status"]])
def test_every_choice_survives_the_server(tmp_path: Path, life: list[str]) -> None:
    (tmp_path / "un").mkdir()
    registry.save_registry([{"slug": "un", "path": str(tmp_path / "un"), "name": "un"}])
    registry.write_state({"pid": 0, "port": 1, "url": "http://127.0.0.1:1/"})  # un serveur qui n'est plus là
    set_personal_choice(True)
    workspace_atelier.set_mascotte_machine(tmp_path / "un", True)
    assert registry.set_selected_slug("un")

    CliRunner().invoke(app, ["cockpit", *life])
    assert registry.read_state() == {}, "l'état du serveur, lui, s'efface"
    registry.write_state({"pid": 0, "port": 2})  # il redémarre

    assert personal_choice() is True
    assert workspace_atelier.machine_pref("mascotte") is True
    assert registry.read_preference("selected_project") == "un"


@pytest.mark.parametrize("content", [b"", b"{", b"[1]", b"\xff\xfe\x00", b'"voice"'])
def test_a_damaged_file_is_no_choice_and_the_next_one_repairs_it(home: Path, content: bytes) -> None:
    home.mkdir()
    registry.preferences_file().write_bytes(content)

    assert personal_choice() is None and registry.read_preference("selected_project") is None

    set_personal_choice(False)
    assert personal_choice() is False


@pytest.mark.parametrize("content", [b"\xff\xfe\x00", b"{", b"3"])
def test_a_damaged_registry_or_state_is_empty_not_a_crash(home: Path, content: bytes) -> None:
    home.mkdir()
    registry.registry_file().write_bytes(content)
    registry.state_file().write_bytes(content)

    assert registry.load_registry() == [] and registry.read_state() == {}


@pytest.mark.parametrize("choice", ["oui", 1, None, [True]])
def test_only_a_yes_or_a_no_is_a_choice_of_voice(choice: Any) -> None:
    registry.write_preference("voice", choice)
    assert personal_choice() is None


def test_forgetting_a_choice_leaves_no_trace_of_it() -> None:
    set_personal_choice(True)
    registry.write_preference("selected_project", "un")
    registry.write_preference("selected_project", None)

    assert json.loads(registry.preferences_file().read_text(encoding="utf-8")) == {"voice": True}


def test_choices_made_at_the_same_time_are_all_kept() -> None:
    names = [f"choix-{n}" for n in range(24)]
    ready = threading.Barrier(len(names))

    def choose(name: str) -> None:
        ready.wait(10)
        registry.write_preference(name, True)

    threads = [threading.Thread(target=choose, args=(name,)) for name in names]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    assert all(registry.read_preference(name) for name in names)
