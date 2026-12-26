"""Allumer la voix d'un clic : le choix de la personne, ce qui manque, et le téléchargement du modèle.

Moteur factice : aucun modèle, aucune bibliothèque audio, rien n'est téléchargé.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from grimoire.voice import activation, engines, stt_service
from grimoire.voice.engines import EngineSpec, SpeechToText, Transcript, register_engine
from grimoire.voice.settings import load_voice_settings, personal_choice, set_personal_choice

CONTEXT = "project:\n  name: home\nvoice:\n  stt: fake\n"


@pytest.fixture(autouse=True)
def _own_preferences(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """Le choix de la personne vaut pour tout l'ordinateur : ici, il ne sort pas de l'essai."""
    monkeypatch.setenv("GRIMOIRE_COCKPIT_HOME", str(tmp_path_factory.mktemp("cockpit")))


class Machine:
    """Cet ordinateur : le moteur y est-il installé, et son modèle ?"""

    def __init__(self) -> None:
        self.model = False
        self.broken = ""  # pourquoi le téléchargement échoue
        self.fetched = 0
        self.allowed: list[bool] = []
        self.go = threading.Event()
        self.go.set()


@pytest.fixture
def machine(fake_module: Callable[..., Any], isolated_registry: dict, monkeypatch: pytest.MonkeyPatch) -> Iterator[Machine]:
    here = Machine()

    class Listener(SpeechToText):
        def __init__(self, *, allow_download: bool = False, **_options: Any) -> None:
            here.allowed.append(allow_download)
            assert here.go.wait(10)
            if here.broken:
                raise OSError(here.broken)
            here.fetched += 1
            here.model = True

        def transcribe(self, audio: Any, *, language: str | None = None, vocabulary: Sequence[str] = ()) -> Transcript:
            return Transcript(text="bonjour")

    fake_module("fake_listener", Listener=Listener, cached=lambda _options: here.model)
    register_engine(EngineSpec(
        "fake", "stt", "Moteur simulé", "fake_listener:Listener", ("fake_listener",), extra="ecoute", cache_probe="fake_listener:cached",
    ))
    monkeypatch.setattr(activation, "download", activation._Download())
    yield here
    here.go.set()
    stt_service.reset_engines()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "project-context.yaml").write_text(CONTEXT, encoding="utf-8")
    return tmp_path


def _finish() -> None:
    thread = activation.download._thread
    assert thread is not None
    thread.join(10)
    assert not thread.is_alive()


def test_one_click_turns_the_voice_on_without_touching_the_project(machine: Machine, project: Path) -> None:
    machine.model = True
    before = stt_service.voice_config(project)

    after = stt_service.choose_voice(project, {"on": True})

    assert (before["available"], before["setup"]["chosen"]) == (False, None)
    assert after["available"] and after["mode"] == "voice" and after["setup"]["chosen"] is True
    assert machine.fetched == 0, "le modèle est là : rien à télécharger"
    assert (project / "project-context.yaml").read_text(encoding="utf-8") == CONTEXT


def test_the_choice_follows_the_person_from_one_project_to_the_next(machine: Machine, tmp_path: Path) -> None:
    machine.model = True
    project_with_voice = tmp_path / "avec"
    project_with_voice.mkdir()
    (project_with_voice / "project-context.yaml").write_text(f"{CONTEXT}interaction:\n  mode: voice\n", encoding="utf-8")
    assert stt_service.voice_config(project_with_voice)["available"], "sans choix de la personne, le projet décide"

    set_personal_choice(False)

    assert not stt_service.voice_config(project_with_voice)["available"]
    set_personal_choice(True)
    assert load_voice_settings(tmp_path / "ailleurs").enabled


def test_the_model_downloads_once_and_the_page_can_follow_it(machine: Machine, project: Path) -> None:
    before = stt_service.voice_config(project)
    assert (before["setup"]["missing"], before["setup"]["preparing"]) == ("model", False)
    machine.go.clear()

    during = stt_service.choose_voice(project, {"on": True})
    again = stt_service.choose_voice(project, {"on": True})

    assert during["setup"]["preparing"] and again["setup"]["preparing"]
    assert not during["available"], "« Parler » attend la fin du téléchargement"
    machine.go.set()
    _finish()
    after = stt_service.voice_config(project)
    assert after["available"] and not after["setup"]["preparing"] and after["setup"]["missing"] == ""
    assert (machine.fetched, machine.allowed) == (1, [True]), "un seul téléchargement, permis par ce clic"


def test_the_click_allows_the_announced_download_and_no_other(machine: Machine, project: Path) -> None:
    stt_service.choose_voice(project, {"on": True})
    _finish()

    settings = load_voice_settings(project)

    assert settings.enabled and not settings.allow_download, "un autre modèle, ou une voix qui lit, redemande un accord"


def test_a_failed_download_says_why_and_can_be_tried_again(machine: Machine, project: Path) -> None:
    machine.broken = "plus de place sur le disque"
    stt_service.choose_voice(project, {"on": True})
    _finish()

    failed = stt_service.voice_config(project)
    assert not failed["available"]
    assert "plus de place sur le disque" in failed["setup"]["failure"]

    machine.broken = ""
    assert stt_service.choose_voice(project, {"on": True})["setup"]["failure"] == ""
    _finish()
    assert stt_service.voice_config(project)["available"]


def test_turning_the_voice_off_downloads_nothing(machine: Machine, project: Path) -> None:
    off = stt_service.choose_voice(project, {"on": False})

    assert not off["available"] and off["setup"]["chosen"] is False
    assert activation.download._thread is None


def test_a_missing_engine_gives_the_command_and_installs_nothing(
    machine: Machine, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(engines, "_module_installed", lambda _module: False)

    view = stt_service.choose_voice(project, {"on": True})

    assert view["setup"]["missing"] == "engine" and "grimoire-kit[ecoute]" in view["setup"]["command"]
    assert not view["available"] and activation.download._thread is None


def test_an_unknown_engine_is_a_setting_to_fix_not_a_module_to_install(project: Path) -> None:
    (project / "project-context.yaml").write_text("voice:\n  stt: qwen9\n", encoding="utf-8")

    view = stt_service.choose_voice(project, {"on": True})

    assert view["setup"]["missing"] == "" and "inconnu" in view["reason"]


@pytest.mark.parametrize("body", [{}, {"on": "true"}, {"on": 1}, {"on": None}])
def test_the_choice_is_a_yes_or_a_no(project: Path, body: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="true allume la voix"):
        stt_service.choose_voice(project, body)
    assert personal_choice() is None


def test_an_unreadable_choice_leaves_the_project_in_charge(project: Path) -> None:
    from grimoire.tools.project_registry import write_state

    write_state({"voice": "oui"})
    assert personal_choice() is None


def test_the_choice_keeps_the_other_preferences(project: Path) -> None:
    from grimoire.tools.project_registry import read_state, write_state

    write_state({"test_features": {"mascotte": True}})
    set_personal_choice(True)
    assert read_state() == {"test_features": {"mascotte": True}, "voice": True}
