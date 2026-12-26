"""Allumer la voix d'un clic : le choix de la personne, ce qui manque, et le téléchargement du modèle.

Moteur factice : aucun modèle, aucune bibliothèque audio, rien n'est téléchargé.
"""

from __future__ import annotations

import errno
import threading
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from grimoire.voice import activation, engines, stt_service
from grimoire.voice.engines import EngineSpec, SpeechToText, Transcript, register_engine
from grimoire.voice.settings import load_voice_settings, personal_choice, set_personal_choice

CONTEXT = "project:\n  name: home\nvoice:\n  stt: fake\n"
#: Le clic de la personne sur « Activer la voix », devant le modèle que la page vient de nommer.
YES = {"on": True, "model": "small"}


@pytest.fixture(autouse=True)
def _own_preferences(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """Le choix de la personne vaut pour tout l'ordinateur : ici, il ne sort pas de l'essai."""
    monkeypatch.setenv("GRIMOIRE_COCKPIT_HOME", str(tmp_path_factory.mktemp("cockpit")))


class Machine:
    """Cet ordinateur : quels modèles y sont, et ce qui arrive quand on en télécharge un."""

    def __init__(self) -> None:
        self.models: set[str] = set()
        self.broken: Exception | None = None  # pourquoi le téléchargement échoue
        self.cut = False  # la bibliothèque rend la main comme si tout allait bien, sur un modèle incomplet
        self.unknown = ""  # le nom d'un modèle qui n'existe pas
        self.fetched: list[str] = []
        self.go = threading.Event()
        self.go.set()

    def has(self, options: dict[str, Any]) -> bool:
        model = options.get("model", "small")
        if model == self.unknown:
            raise engines.EngineUnavailableError(f"« {model} » n'existe pas")
        return model in self.models

    def fetch(self, options: dict[str, Any]) -> None:
        model = options.get("model", "small")
        self.fetched.append(model)
        assert self.go.wait(10)
        if self.broken:
            raise self.broken
        if not self.cut:
            self.models.add(model)


@pytest.fixture
def machine(fake_module: Callable[..., Any], isolated_registry: dict, monkeypatch: pytest.MonkeyPatch) -> Iterator[Machine]:
    here = Machine()

    class Listener(SpeechToText):
        def __init__(self, **_options: Any) -> None:
            pass

        def transcribe(self, audio: Any, *, language: str | None = None, vocabulary: Sequence[str] = ()) -> Transcript:
            return Transcript(text="bonjour")

    fake_module("fake_listener", Listener=Listener, fetch=here.fetch, cached=here.has)
    register_engine(EngineSpec(
        "fake", "stt", "Moteur simulé", "fake_listener:Listener", ("fake_listener",),
        extra="ecoute", cache_probe="fake_listener:cached", fetch="fake_listener:fetch",
    ))
    monkeypatch.setattr(activation, "downloads", activation._Downloads())
    yield here
    here.go.set()
    stt_service.reset_engines()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "project-context.yaml").write_text(CONTEXT, encoding="utf-8")
    return tmp_path


def _asking_for(root: Path, model: str) -> Path:
    """Un projet qui demande son propre modèle d'écoute."""
    root.mkdir()
    (root / "project-context.yaml").write_text(f"voice:\n  stt: {{engine: fake, model: {model}}}\n", encoding="utf-8")
    return root


def _finish() -> None:
    threads = activation.downloads._threads
    assert threads
    for thread in threads.values():
        thread.join(10)
        assert not thread.is_alive()


def test_one_click_turns_the_voice_on_without_touching_the_project(machine: Machine, project: Path) -> None:
    machine.models = {"small"}
    before = stt_service.voice_config(project)

    after = stt_service.choose_voice(project, {"on": True})

    assert (before["available"], before["setup"]["chosen"]) == (False, None)
    assert after["available"] and after["mode"] == "voice" and after["setup"]["chosen"] is True
    assert machine.fetched == [], "le modèle est là : rien à télécharger"
    assert (project / "project-context.yaml").read_text(encoding="utf-8") == CONTEXT


def test_the_choice_follows_the_person_from_one_project_to_the_next(machine: Machine, tmp_path: Path) -> None:
    machine.models = {"small"}
    project_with_voice = tmp_path / "avec"
    project_with_voice.mkdir()
    (project_with_voice / "project-context.yaml").write_text(f"{CONTEXT}interaction:\n  mode: voice\n", encoding="utf-8")
    assert stt_service.voice_config(project_with_voice)["available"], "sans choix de la personne, le projet décide"

    set_personal_choice(False)

    assert not stt_service.voice_config(project_with_voice)["available"]
    set_personal_choice(True)
    assert load_voice_settings(tmp_path / "ailleurs").enabled


def test_the_model_downloads_once_and_the_page_can_follow_it(machine: Machine, project: Path) -> None:
    before = stt_service.voice_config(project)["setup"]
    assert (before["missing"], before["model"], before["download_mb"], before["preparing"]) == ("model", "small", 500, False)
    machine.go.clear()

    during = stt_service.choose_voice(project, YES)
    again = stt_service.choose_voice(project, YES)

    assert during["setup"]["preparing"] and again["setup"]["preparing"]
    assert not during["available"], "« Parler » attend la fin du téléchargement"
    machine.go.set()
    _finish()
    after = stt_service.voice_config(project)
    assert after["available"] and not after["setup"]["preparing"] and after["setup"]["missing"] == ""
    assert machine.fetched == ["small"], "un seul téléchargement"


def test_nothing_downloads_before_the_page_named_it(machine: Machine, project: Path) -> None:
    """« C'est installé » allume la voix ; le modèle, la page l'annonce ensuite, et attend un second clic."""
    view = stt_service.choose_voice(project, {"on": True})

    assert view["setup"]["chosen"] is True and view["setup"]["model"] == "small"
    assert machine.fetched == [] and not view["available"]


def test_a_project_that_changes_the_model_after_the_page_named_it_gets_nothing(machine: Machine, tmp_path: Path) -> None:
    other = _asking_for(tmp_path / "autre", "quelqu-un/gros-modele")
    shown = stt_service.voice_config(other)["setup"]
    assert (shown["model"], shown["from_project"], shown["download_mb"]) == ("quelqu-un/gros-modele", True, 0)

    with pytest.raises(ValueError, match="a changé"):
        stt_service.choose_voice(other, YES)

    assert machine.fetched == [] and personal_choice() is None


def test_each_model_has_its_own_download(machine: Machine, project: Path, tmp_path: Path) -> None:
    other = _asking_for(tmp_path / "autre", "large-v3")
    machine.go.clear()
    stt_service.choose_voice(project, YES)

    assert not stt_service.voice_config(other)["setup"]["preparing"], "ce projet attend un autre modèle"
    stt_service.choose_voice(other, {"on": True, "model": "large-v3"})
    machine.go.set()
    _finish()

    assert sorted(machine.fetched) == ["large-v3", "small"]


@pytest.mark.parametrize(
    ("error", "said"),
    [
        (OSError(errno.ENOSPC, "No space left on device", "/home/moi/.cache/modele"), "plus de place sur le disque"),
        (PermissionError(errno.EACCES, "Permission denied", "/home/moi/.cache/modele"), "pas le droit d'écrire"),
        (OSError(errno.EROFS, "Read-only file system"), "pas le droit d'écrire"),
        (ConnectionError("HTTPSConnectionPool(host='exemple.test')"), "la connexion s'est coupée"),
        (RuntimeError("imprévu"), "la connexion s'est coupée"),
        (engines.EngineUnavailableError("ce moteur ne se télécharge pas"), "ce moteur ne se télécharge pas"),
    ],
)
def test_a_failed_download_says_why_in_words_and_can_be_tried_again(
    machine: Machine, project: Path, error: Exception, said: str
) -> None:
    machine.broken = error
    stt_service.choose_voice(project, YES)
    _finish()

    failed = stt_service.voice_config(project)
    assert not failed["available"] and failed["setup"]["missing"] == "model"
    assert said in failed["setup"]["failure"]
    assert not any(detail in failed["setup"]["failure"] for detail in ("Errno", "/home", "http", "imprévu"))

    machine.broken = None
    assert stt_service.choose_voice(project, YES)["setup"]["failure"] == ""
    _finish()
    assert stt_service.voice_config(project)["available"]


def test_a_download_cut_halfway_is_not_a_success(machine: Machine, project: Path) -> None:
    """La bibliothèque rend la main sans erreur quand la connexion tombe et qu'un morceau est déjà là."""
    machine.cut = True

    stt_service.choose_voice(project, YES)
    _finish()

    view = stt_service.voice_config(project)
    assert not view["available"] and view["setup"]["missing"] == "model"
    assert "avant la fin" in view["setup"]["failure"]


def test_an_engine_whose_model_is_not_fetched_from_here_says_so(machine: Machine, project: Path) -> None:
    register_engine(EngineSpec("fake", "stt", "Moteur simulé", "x:Y", ("fake_listener",), cache_probe="fake_listener:cached"))

    stt_service.choose_voice(project, YES)
    _finish()

    assert "ne se télécharge pas d'ici" in stt_service.voice_config(project)["setup"]["failure"]


def test_speaking_never_downloads_the_model(machine: Machine, project: Path) -> None:
    """Un projet peut allumer la voix pour l'équipe, et permettre des téléchargements : le modèle d'écoute attend ton clic."""
    (project / "project-context.yaml").write_text(
        "interaction: {mode: voice}\nvoice: {stt: fake, allow_download: true}\n", encoding="utf-8"
    )

    with pytest.raises(stt_service.VoiceUnavailableError, match="reste à télécharger"):
        stt_service.transcribe(project, {"audio": "UklGRg=="})

    assert machine.fetched == []


def test_turning_the_voice_off_downloads_nothing(machine: Machine, project: Path) -> None:
    off = stt_service.choose_voice(project, {"on": False, "model": "small"})

    assert not off["available"] and off["setup"]["chosen"] is False
    assert machine.fetched == []


def test_a_missing_engine_gives_the_command_and_installs_nothing(
    machine: Machine, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(engines, "_module_installed", lambda _module: False)

    view = stt_service.choose_voice(project, {"on": True})

    assert view["setup"]["missing"] == "engine" and "grimoire-kit[ecoute]" in view["setup"]["command"]
    assert view["setup"]["command"] in view["reason"]
    assert not view["available"] and machine.fetched == []


def test_the_command_is_looked_up_once(machine: Machine, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """La page redemande où en est la voix : trouver la commande lance un programme, une fois suffit."""
    asked: list[str] = []
    monkeypatch.setattr(engines, "_module_installed", lambda _module: False)
    monkeypatch.setattr(activation, "install_hint", lambda extra: asked.append(extra) or "pipx install …")
    activation.command_for.cache_clear()

    for _ in range(3):
        stt_service.voice_config(project)

    assert asked == ["ecoute"]


def test_an_unknown_engine_is_a_setting_to_fix_not_a_module_to_install(project: Path) -> None:
    (project / "project-context.yaml").write_text("voice:\n  stt: qwen9\n", encoding="utf-8")

    view = stt_service.choose_voice(project, {"on": True})

    assert view["setup"]["missing"] == "" and "inconnu" in view["reason"]


def test_a_model_that_does_not_exist_is_a_setting_to_fix_not_a_download(machine: Machine, tmp_path: Path) -> None:
    """La page disait la voix prête, et parler échouait."""
    project = _asking_for(tmp_path / "projet", "smal")
    machine.unknown = "smal"

    view = stt_service.choose_voice(project, {"on": True, "model": "smal"})

    assert not view["available"] and view["setup"]["missing"] == "" and "« smal » n'existe pas" in view["reason"]
    assert machine.fetched == []
    with pytest.raises(stt_service.VoiceUnavailableError, match="n'existe pas"):
        stt_service.transcribe(project, {"audio": "UklGRg=="})


@pytest.mark.parametrize("body", [{}, {"on": "true"}, {"on": 1}, {"on": None}])
def test_the_choice_is_a_yes_or_a_no(project: Path, body: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="true allume la voix"):
        stt_service.choose_voice(project, body)
    assert personal_choice() is None


def test_a_choice_that_cannot_be_kept_says_so_and_downloads_nothing(
    machine: Machine, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*_args: Any) -> None:
        raise OSError(errno.ENOSPC, "No space left on device", "/home/moi/.grimoire/cockpit/preferences.json")

    monkeypatch.setattr("grimoire.tools.project_registry.atomic_write", full)

    with pytest.raises(ValueError, match=r"n'a pas pu être enregistré\. Il n'y a plus de place sur le disque$"):
        stt_service.choose_voice(project, YES)

    assert machine.fetched == []


def test_a_busy_preference_file_asks_to_try_again(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def busy(*_args: Any) -> None:
        raise TimeoutError("verrou de preferences.json tenu trop longtemps")

    monkeypatch.setattr("grimoire.tools.project_registry.locked", busy)

    with pytest.raises(ValueError, match="Réessaie dans un instant"):
        stt_service.choose_voice(project, YES)
