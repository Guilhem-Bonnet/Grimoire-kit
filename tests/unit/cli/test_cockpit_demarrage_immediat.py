"""Le cockpit s'ouvre sans régénérer les données des projets : elles se demandent (``--refresh``)."""

from __future__ import annotations

import json
import threading
from functools import partial
from pathlib import Path
from typing import Any
from urllib.request import urlopen

import pytest
from typer.testing import CliRunner

from grimoire.cli import cmd_cockpit
from grimoire.cli.app import app
from grimoire.tools import project_registry

runner = CliRunner()


@pytest.fixture(autouse=True)
def _cockpit_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GRIMOIRE_COCKPIT_HOME", str(tmp_path / "ck"))
    # Hors d'un projet : sinon le cockpit inscrit le dossier courant au registre.
    (tmp_path / "ailleurs").mkdir()
    monkeypatch.chdir(tmp_path / "ailleurs")


def _project(tmp_path: Path, name: str) -> Path:
    path = tmp_path / name
    (path / ".git").mkdir(parents=True)
    return path


class _FakeHTTPD:
    """Un serveur qui s'arrête aussitôt."""

    def __init__(self, addr: tuple[str, int], handler: object) -> None:
        self.addr = addr

    def serve_forever(self) -> None:
        raise KeyboardInterrupt

    def server_close(self) -> None:
        pass


class _Done:
    returncode = 0
    stdout = stderr = ""


@pytest.fixture
def generated(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Les appels à ``gen-site-data.py``, sans les lancer ; aucun serveur ni navigateur n'est ouvert."""
    ran: list[list[str]] = []

    def _run(cmd: list[str], *a: Any, **k: Any) -> _Done:
        ran.extend([cmd] if any("gen-site-data" in str(part) for part in cmd) else [])
        return _Done()

    monkeypatch.setattr(cmd_cockpit.subprocess, "run", _run)
    monkeypatch.setattr(cmd_cockpit, "_spawn_detached", lambda cmd: 4321)
    monkeypatch.setattr(cmd_cockpit, "_port_alive", lambda port: True)
    monkeypatch.setattr(cmd_cockpit.time, "sleep", lambda s: None)
    monkeypatch.setattr(cmd_cockpit, "ThreadingHTTPServer", _FakeHTTPD)
    monkeypatch.setattr(cmd_cockpit, "_sync_site", lambda serve_dir: None)
    return ran


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["cockpit", "start", "--no-open"], 0),
        (["cockpit", "serve", "--no-open"], 0),
        (["serve", "--no-open"], 0),
        (["cockpit", "serve", "--no-open", "--refresh"], 1),
        (["cockpit", "serve", "--no-open", "--with-tests"], 1),
        (["cockpit", "start", "--no-open", "--with-tests"], 1),
    ],
)
def test_les_donnees_ne_se_generent_qu_a_la_demande(
    tmp_path: Path, generated: list[list[str]], argv: list[str], expected: int
) -> None:
    project_registry.register_project(_project(tmp_path, "vivant"))

    res = runner.invoke(app, argv)

    assert res.exit_code == 0, res.output
    assert len(generated) == expected
    assert ("régénéré" in res.output) == bool(expected)


@pytest.mark.parametrize("argv", [["cockpit", "serve", "--no-open"], ["cockpit", "serve", "--no-open", "--refresh"]])
def test_un_registre_vide_se_dit_et_ne_genere_rien(generated: list[list[str]], argv: list[str]) -> None:
    res = runner.invoke(app, argv)

    assert res.exit_code == 0, res.output
    assert "Registre vide" in res.output
    assert generated == []


def test_un_registre_sans_projet_vivant_ne_genere_rien(tmp_path: Path, generated: list[list[str]]) -> None:
    project_registry.save_registry([{"name": "fantome", "path": str(tmp_path / "disparu"), "slug": "fantome"}])

    res = runner.invoke(app, ["cockpit", "serve", "--no-open", "--refresh"])

    assert "chemin disparu" in res.output
    assert generated == []


def test_list_signale_les_chemins_disparus(tmp_path: Path) -> None:
    project_registry.save_registry([{"name": "fantome", "path": str(tmp_path / "disparu"), "slug": "fantome"}])

    res = runner.invoke(app, ["cockpit", "list"])

    assert "1 entrée(s) ignorée(s), chemin disparu" in res.output
    assert "prune" in res.output


def test_un_projet_inscrit_pendant_que_le_cockpit_tourne_sort_de_api_projects(tmp_path: Path) -> None:
    """``grimoire start`` compte là-dessus : il ne régénère rien pour un nouveau projet."""
    handler = partial(cmd_cockpit._CockpitHandler, directory=str(tmp_path))
    httpd = cmd_cockpit.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/api/projects"

    def _paths() -> list[str]:
        with urlopen(url, timeout=10) as said:  # noqa: S310 - boucle locale
            return [p["path"] for p in json.load(said)["projects"]]

    try:
        assert _paths() == []
        project = _project(tmp_path, "nouveau")
        project_registry.register_project(project)
        assert _paths() == [str(project)]
    finally:
        httpd.shutdown()
        httpd.server_close()
