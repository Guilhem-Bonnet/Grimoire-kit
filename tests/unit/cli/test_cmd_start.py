"""``grimoire start`` : une seule commande, du dossier nu à la page du projet."""

from __future__ import annotations

import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from grimoire.cli import cmd_cockpit, cmd_start
from grimoire.cli.app import app
from grimoire.tools import memory_setup, project_registry

pytestmark = pytest.mark.covers("cli:start", level="integration")

runner = CliRunner()


class Machine:
    """Le cockpit en arrière-plan et le navigateur, simulés."""

    def __init__(self) -> None:
        self.running: set[int] = set()  # les ports où un cockpit répond
        self.others: set[int] = set()  # ceux qu'un autre programme occupe
        self.spawned: list[tuple[int, Path]] = []
        self.opened: list[str] = []
        self.refreshed = 0

    def spawn(self, cmd: list[str]) -> int:
        port = int(cmd[cmd.index("--port") + 1])
        self.spawned.append((port, Path.cwd()))
        self.running.add(port)
        return 4242


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Machine:
    fake = Machine()

    def _generate(serve_dir: Path, with_tests: bool) -> bool:
        fake.refreshed += 1
        return True

    monkeypatch.delenv("GRIMOIRE_NO_COCKPIT", raising=False)
    monkeypatch.setenv("GRIMOIRE_COCKPIT_HOME", str(tmp_path / "cockpit"))
    monkeypatch.setattr(cmd_cockpit, "_spawn_detached", fake.spawn)
    monkeypatch.setattr(cmd_cockpit, "_port_alive", lambda port: port in fake.running | fake.others)
    monkeypatch.setattr(cmd_cockpit, "_suggest_free_port", lambda port: port + 1)
    monkeypatch.setattr(cmd_start, "_cockpit_answers", lambda port: port in fake.running)
    monkeypatch.setattr(cmd_cockpit, "_sync_site", lambda serve_dir: None)
    monkeypatch.setattr(cmd_cockpit, "_generate_data", _generate)
    monkeypatch.setattr(cmd_start.webbrowser, "open", fake.opened.append)
    return fake


@pytest.fixture
def docker_calls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Un ``docker`` présent sur le PATH, qui note chaque appel."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    witness = tmp_path / "docker-calls"
    fake = bin_dir / "docker"
    fake.write_text(f'#!/bin/sh\necho "$@" >> "{witness}"\necho 27.0\n', encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(memory_setup, "local_embedding_available", lambda *a, **k: True)
    return witness


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "mon-projet"
    root.mkdir()
    return root


def _terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cmd_start, "_has_terminal", lambda: True)


def _start(*args: str, **kwargs: Any) -> Any:
    return runner.invoke(app, ["start", *args], **kwargs)


def _files(root: Path) -> dict[str, tuple[int, bytes]]:
    return {str(p): (p.stat().st_mtime_ns, p.read_bytes()) for p in root.rglob("*") if p.is_file()}


def _url(slug: str = "mon-projet", port: int = 8420) -> str:
    return f"http://127.0.0.1:{port}/workspace/index.html?project={slug}#assistant"


def test_new_folder_with_yes_installs_starts_and_opens(machine: Machine, project: Path, docker_calls: Path) -> None:
    result = _start(str(project), "-y")

    assert result.exit_code == 0, result.output
    assert (project / "project-context.yaml").is_file()
    assert machine.spawned == [(8420, project)]
    assert machine.opened == [_url()]
    lines = result.output.strip().splitlines()
    assert len(lines) <= 8, result.output
    assert f"Grimoire est installé dans {project}" in result.output
    assert lines[-2:] == [f"Cockpit : {_url()}", "Pour l'arrêter : grimoire cockpit stop"]
    assert not docker_calls.exists(), docker_calls.read_text(encoding="utf-8")


@pytest.mark.parametrize("answer", ["\n", "o\n", "Oui\n", "y\n"])
def test_question_accepted(
    machine: Machine, project: Path, monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    _terminal(monkeypatch)

    result = _start(str(project), input=answer)

    assert result.exit_code == 0, result.output
    assert "Installer Grimoire ici ? [O/n]" in result.output
    assert (project / "project-context.yaml").is_file()


def test_question_refused_writes_nothing(machine: Machine, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _terminal(monkeypatch)

    result = _start(str(project), input="n\n")

    assert result.exit_code == 0, result.output
    assert "Rien n'a été installé." in result.output
    assert list(project.iterdir()) == []
    assert machine.spawned == [] and machine.opened == []


def test_without_terminal_gives_the_command(machine: Machine, project: Path) -> None:
    result = _start(str(project))

    assert result.exit_code == 1
    assert f"grimoire start {project} -y" in result.output
    assert list(project.iterdir()) == []
    assert machine.spawned == []


def test_without_terminal_in_current_folder(machine: Machine, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(project)

    result = _start()

    assert result.output.rstrip().endswith("grimoire start -y")


def test_global_yes_counts(machine: Machine, project: Path) -> None:
    result = runner.invoke(app, ["-y", "start", str(project)])

    assert result.exit_code == 0, result.output
    assert (project / "project-context.yaml").is_file()


def test_installed_project_is_left_untouched(machine: Machine, project: Path) -> None:
    assert _start(str(project), "-y").exit_code == 0
    before = _files(project)
    machine.running.clear()

    result = _start(str(project))

    assert result.exit_code == 0, result.output
    assert _files(project) == before
    assert result.output.strip().splitlines() == [f"Cockpit : {_url()}", "Pour l'arrêter : grimoire cockpit stop"]


def test_from_a_subfolder_uses_the_installed_project(
    machine: Machine, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / "project-context.yaml").write_text("project:\n  name: mon-projet\n", encoding="utf-8")
    sub = project / "src" / "deep"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)

    result = _start()

    assert result.exit_code == 0, result.output
    assert machine.spawned == [(8420, project)]
    assert machine.opened == [_url()]
    assert not (sub / "_grimoire").exists()
    assert Path.cwd() == sub


def test_new_project_installs_at_the_git_root(machine: Machine, project: Path) -> None:
    (project / ".git").mkdir()
    sub = project / "src"
    sub.mkdir()

    result = _start(str(sub), "-y")

    assert result.exit_code == 0, result.output
    assert (project / "project-context.yaml").is_file()
    assert not (sub / "project-context.yaml").exists()


def test_a_versioned_home_does_not_swallow_its_projects(
    machine: Machine, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    (tmp_path / ".git").mkdir()

    result = _start(str(project), "-y")

    assert result.exit_code == 0, result.output
    assert (project / "project-context.yaml").is_file()


@pytest.mark.parametrize("which", ["home", "parent", "disk"])
def test_refuses_home_and_above(machine: Machine, which: str) -> None:
    home = Path.home()
    target = {"home": home, "parent": home.parent, "disk": Path(home.anchor)}[which]

    result = _start(str(target), "-y")

    assert result.exit_code == 1
    assert "Place-toi dans le dossier de ton projet, puis relance." in result.output
    assert not (target / "project-context.yaml").exists()
    assert machine.spawned == []


def test_running_cockpit_gets_the_project_and_keeps_its_port(machine: Machine, project: Path) -> None:
    project_registry.write_state({"pid": 1, "port": 9001, "url": "http://127.0.0.1:9001/workspace/index.html"})
    machine.running.add(9001)

    result = _start(str(project), "-y", "--port", "9002")

    assert result.exit_code == 0, result.output
    assert machine.spawned == []
    assert machine.refreshed == 1
    assert [p["path"] for p in project_registry.load_registry()] == [str(project)]
    assert machine.opened == [_url(port=9001)]

    assert _start(str(project)).exit_code == 0
    assert machine.refreshed == 1, "un projet déjà connu ne fait pas tout recalculer"


def test_cockpit_started_by_hand_is_reused(machine: Machine, project: Path) -> None:
    machine.running.add(8420)

    result = _start(str(project), "-y")

    assert result.exit_code == 0, result.output
    assert machine.spawned == []
    assert machine.opened == [_url()]
    assert "cockpit stop" not in result.output


def test_port_taken_by_another_program(machine: Machine, project: Path) -> None:
    machine.others.add(8420)

    result = _start(str(project), "-y")

    assert result.exit_code == 0, result.output
    assert "Le port 8420 est pris par un autre programme : le cockpit utilise le 8421." in result.output
    assert machine.opened == [_url(port=8421)]


def test_no_free_port_gives_the_command(machine: Machine, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine.others.add(8420)
    monkeypatch.setattr(cmd_cockpit, "_suggest_free_port", lambda port: None)

    result = _start(str(project), "-y")

    assert result.exit_code == 1
    assert "grimoire start --port 9000" in result.output
    assert machine.spawned == [] and machine.opened == []


def test_a_dead_cockpit_state_is_replaced(machine: Machine, project: Path) -> None:
    """Le port du cockpit mort est maintenant à un autre programme : on n'ouvre pas celui-ci."""
    project_registry.write_state({"pid": 1, "port": 9001, "url": "http://127.0.0.1:9001/workspace/index.html"})
    machine.others.add(9001)

    result = _start(str(project), "-y")

    assert result.exit_code == 0, result.output
    assert machine.opened == [_url()]
    assert project_registry.read_state()["port"] == 8420


@pytest.mark.parametrize(
    ("said", "expected"),
    [(b'{"host": "cockpit"}', True), (b'{"host": "forge"}', False), (b"[]", False), (b"<html>", False), (None, False)],
    ids=["cockpit", "atelier", "liste", "page", "fermé"],
)
def test_only_a_cockpit_is_taken_for_one(said: bytes | None, expected: bool) -> None:
    class Reply(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(said or b"")

        def log_message(self, *args: Any) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Reply)
    port = server.server_port
    thread = threading.Thread(target=server.handle_request)
    if said is None:
        server.server_close()
    else:
        thread.start()

    assert cmd_start._cockpit_answers(port) is expected

    if said is not None:
        thread.join(5)
        server.server_close()


def test_port_option(machine: Machine, project: Path) -> None:
    result = _start(str(project), "-y", "--port", "9003")

    assert result.exit_code == 0, result.output
    assert machine.opened == [_url(port=9003)]


def test_no_open(machine: Machine, project: Path) -> None:
    result = _start(str(project), "-y", "--no-open")

    assert result.exit_code == 0, result.output
    assert machine.opened == []
    assert f"Cockpit : {_url()}" in result.output


def test_project_not_enrolled_is_said(machine: Machine, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GRIMOIRE_NO_COCKPIT", "1")

    result = _start(str(project), "-y")

    assert result.exit_code == 0, result.output
    assert project_registry.load_registry() == []
    assert machine.opened == ["http://127.0.0.1:8420/workspace/index.html#assistant"]
    assert "pas été ajouté au cockpit" in result.output


def test_failed_install_shows_everything(
    machine: Machine, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _boom(ctx: Any, target: Path) -> None:
        print("détail de ce qui a cassé")
        raise OSError("disque plein")

    monkeypatch.setattr(cmd_start, "run_init", _boom)

    result = _start(str(project), "-y")

    assert result.exit_code != 0
    assert "détail de ce qui a cassé" in result.output
    assert isinstance(result.exception, OSError)
    assert machine.spawned == []


def test_cockpit_that_does_not_start_is_shown(
    machine: Machine, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cmd_cockpit, "_spawn_detached", lambda cmd: 1)
    monkeypatch.setattr(cmd_cockpit.time, "sleep", lambda seconds: None)

    result = _start(str(project), "-y")

    assert result.exit_code == 1
    assert "n'a pas démarré" in result.output
    assert machine.opened == []
