"""``grimoire update`` met à jour le Grimoire qui tourne, ou dit pourquoi il ne peut pas et quoi faire."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from grimoire.cli import updater
from grimoire.cli.app import app

from ._fake_release import FakeRelease

runner = CliRunner()

RECEIPTS = [("uv", "uv-receipt.toml"), ("pipx", "pipx_metadata.json")]
IN_PLACE = [sys.executable, "-m", "pip", "install"]


def _machine(
    monkeypatch: pytest.MonkeyPatch, prefix: Path, *, managed: Path | None = None, pip: bool = True, uv: bool = True
) -> list[list[str]]:
    """Un ``grimoire`` qui tourne dans *prefix* ; uv et pipx annoncent *managed*. Rend les commandes lancées."""
    calls: list[list[str]] = []

    def run(argv: list[str], **_kw: Any) -> Any:
        calls.append(list(argv))
        return subprocess.CompletedProcess(argv, 0, f"{managed or ''}\n", "")

    monkeypatch.setattr(sys, "prefix", str(prefix))
    monkeypatch.setattr(updater, "find_spec", lambda _name: object() if pip else None)
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}" if uv else None)
    monkeypatch.setattr(subprocess, "run", run)
    return calls


def _env(folder: Path, receipt: str) -> Path:
    folder.mkdir(parents=True)
    (folder / receipt).write_text("", encoding="utf-8")
    return folder


@pytest.mark.parametrize(("kind", "receipt"), RECEIPTS)
def test_the_tool_that_installed_this_grimoire_updates_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, receipt: str
) -> None:
    _machine(monkeypatch, _env(tmp_path / "outils/grimoire-kit", receipt), managed=tmp_path / "outils")

    assert updater.verified_install_cmd(tmp_path / "g.whl", [])[0] == f"/usr/bin/{kind}"
    assert updater.uninstall_hint().startswith(kind)


@pytest.mark.parametrize(("kind", "receipt"), RECEIPTS)
def test_a_place_the_tool_no_longer_announces_is_updated_in_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, receipt: str
) -> None:
    """Installé avec ``UV_TOOL_DIR``, ``pipx --global`` ou ``--suffix`` : la commande de l'outil en poserait un autre."""
    env = _env(tmp_path / "ailleurs/grimoire-kit", receipt)
    (tmp_path / "outils").mkdir()
    _machine(monkeypatch, env, managed=tmp_path / "outils")

    assert updater.verified_install_cmd(tmp_path / "g.whl", [])[:4] == IN_PLACE, kind


def test_a_project_environment_updates_itself_not_the_other_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _machine(monkeypatch, tmp_path)

    assert updater.verified_install_cmd(tmp_path / "g.whl", [])[:4] == IN_PLACE
    assert updater.detect_update_cmd()[0] == [*IN_PLACE, "--upgrade", "grimoire-kit"]


def test_an_environment_without_pip_goes_through_uv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``uv venv`` ne pose pas ``pip`` : ``python -m pip`` y échoue, dans la commande comme dans le conseil."""
    _machine(monkeypatch, tmp_path, pip=False)

    expected = ["/usr/bin/uv", "pip", "install", "--python", sys.executable]
    assert updater.verified_install_cmd(tmp_path / "g.whl", [])[:5] == expected
    assert updater.extras_install_cmd(["redis"])[0][:5] == expected
    assert updater.extras_install_hint(["carte"]).startswith("/usr/bin/uv pip install --python ")
    assert updater.uninstall_hint().startswith("/usr/bin/uv pip uninstall")


# ── une mise à jour qui ne tiendrait pas ──────────────────────────────────────


def _from_sources(folder: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    origin = {"url": (folder / "clone").as_uri(), "dir_info": {"editable": True}}
    dist = SimpleNamespace(read_text=lambda _name: json.dumps(origin))
    monkeypatch.setattr("grimoire.tools.install_trust.installed_distribution", lambda: dist)
    return folder / "env"


def _locked_by_uv(folder: Path, _monkeypatch: pytest.MonkeyPatch) -> Path:
    (folder / "uv.lock").write_text('[[package]]\nname = "grimoire-kit"\nversion = "3.0.0"\n', encoding="utf-8")
    return folder / ".venv"


def _locked_elsewhere(folder: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """``UV_PROJECT_ENVIRONMENT`` range l'environnement hors du projet."""
    _locked_by_uv(folder, monkeypatch)
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", str(folder / "ailleurs/env"))
    monkeypatch.chdir(folder)
    return folder / "ailleurs/env"


def _uvx(folder: Path, _monkeypatch: pytest.MonkeyPatch) -> Path:
    (folder / "CACHEDIR.TAG").touch()
    return folder / "archive-v0/x1"


def _pipx_run(folder: Path, _monkeypatch: pytest.MonkeyPatch) -> Path:
    return _env(folder / "pipx/849fc9e6fa39b97", "pipx_metadata.json")


@pytest.mark.parametrize(
    ("place", "advice"),
    [
        (_from_sources, "git pull"),
        (_locked_by_uv, "uv lock --upgrade-package grimoire-kit"),
        (_locked_elsewhere, "uv lock --upgrade-package grimoire-kit"),
        (_uvx, "uvx --from grimoire-kit@latest grimoire"),
        (_pipx_run, "pipx run --no-cache --spec grimoire-kit grimoire"),
    ],
)
def test_an_update_that_would_not_last_is_refused_with_the_right_gesture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, place: Any, advice: str
) -> None:
    """Sources, projet uv, ``uvx`` : on annonçait « mis à jour », et l'ancienne version revenait au lancement suivant."""
    monkeypatch.setattr("grimoire.tools.install_trust.installed_distribution", lambda: None)
    calls = _machine(monkeypatch, place(tmp_path, monkeypatch))
    monkeypatch.setattr("grimoire.cli.app.is_online", lambda: True)
    monkeypatch.setattr("urllib.request.urlopen", FakeRelease())

    result = runner.invoke(app, ["self", "update"])

    said = " ".join(result.output.split())
    assert result.exit_code == 1 and advice in said and "Rien n'a été installé" in said, said
    assert not any("install" in call for call in calls), calls


def test_neither_pip_nor_uv_says_what_is_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("grimoire.tools.install_trust.installed_distribution", lambda: None)
    calls = _machine(monkeypatch, tmp_path, pip=False, uv=False)
    monkeypatch.setattr("grimoire.cli.app.is_online", lambda: True)
    monkeypatch.setattr("urllib.request.urlopen", FakeRelease())

    result = runner.invoke(app, ["self", "update"])

    assert result.exit_code == 1 and "uv est introuvable" in " ".join(result.output.split()), result.output
    assert not calls
    assert updater.extras_install_hint(["carte"]).startswith("uv pip install")  # jamais un `pip` qui n'est pas là


def _lock_without_grimoire(folder: Path, _monkeypatch: pytest.MonkeyPatch) -> Path:
    (folder / "uv.lock").write_text('[[package]]\nname = "rich"\n', encoding="utf-8")
    return folder / ".venv"


def _second_env(folder: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Un essai à côté du ``.venv`` du projet : uv n'y remet rien."""
    _locked_by_uv(folder, monkeypatch)
    return folder / "essai"


def _tool_left_out_of_backups(folder: Path, _monkeypatch: pytest.MonkeyPatch) -> Path:
    """``CACHEDIR.TAG`` dit seulement aux sauvegardes de sauter un dossier : il ne le rend pas temporaire."""
    (folder / "CACHEDIR.TAG").touch()
    return _env(folder / "tools/grimoire-kit", "uv-receipt.toml")


@pytest.mark.parametrize("place", [_lock_without_grimoire, _second_env, _tool_left_out_of_backups])
def test_an_ordinary_install_is_updated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, place: Any) -> None:
    monkeypatch.setattr("grimoire.tools.install_trust.installed_distribution", lambda: None)
    calls = _machine(monkeypatch, place(tmp_path, monkeypatch))
    monkeypatch.setattr("grimoire.cli.app.is_online", lambda: True)
    monkeypatch.setattr("urllib.request.urlopen", FakeRelease())

    result = runner.invoke(app, ["self", "update"])

    assert result.exit_code == 0, result.output
    assert IN_PLACE in [call[:4] for call in calls]


def test_success_is_said_only_when_the_new_version_answers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Une copie trouvée par ``PYTHONPATH`` n'est pas celle que l'installation remplace."""
    monkeypatch.setattr("grimoire.tools.install_trust.installed_distribution", lambda: None)
    _machine(monkeypatch, tmp_path)
    answer = subprocess.CompletedProcess([], 0, "3.0.0 /opt/kit/grimoire\n", "")
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_kw: answer)
    monkeypatch.setattr("grimoire.cli.app.is_online", lambda: True)
    monkeypatch.setattr("urllib.request.urlopen", FakeRelease())

    result = runner.invoke(app, ["self", "update"])

    said = " ".join(result.output.split())
    assert result.exit_code == 1 and "/opt/kit/grimoire" in said and "outil mis à jour" not in said, said
