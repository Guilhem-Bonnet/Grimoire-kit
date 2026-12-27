"""``grimoire start`` : une seule commande, du dossier nu à la page du projet."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from grimoire.cli import app as cli_app
from grimoire.cli import cmd_cockpit, cmd_init, cmd_start
from grimoire.cli.app import app
from grimoire.core.command_line import join_command
from grimoire.core.fsio import locked
from grimoire.core.standard_state import AGENT_MARKER_ENVS
from grimoire.tools import folder_trust, memory_setup, project_registry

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
    placed = sum(1 for path in project.rglob("*") if path.is_file())
    assert f"Grimoire est installé dans {project} : {placed} fichiers ajoutés. Tout retirer : grimoire uninstall" in lines
    assert lines[-2:] == [f"Cockpit : {_url()}", "Pour l'arrêter : grimoire cockpit stop"]
    assert not docker_calls.exists(), docker_calls.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("inside", "trusted"),
    [
        ("", True), ("mon-projet/.claude/settings.json", False), ("mon-projet/README.md", False), (".git/HEAD", False),
        (".mcp.json", False), ("CLAUDE.md", False), ("CLAUDE.local.md", False), ("AGENTS.md", False),
        (".claude/CLAUDE.md", False), (".claude/AGENTS.md", False),
    ],
)
def test_the_chat_trusts_only_a_folder_grimoire_filled_itself(
    machine: Machine, project: Path, monkeypatch: pytest.MonkeyPatch, inside: str, trusted: bool
) -> None:
    _by_a_person(monkeypatch)
    if inside:
        found = project.parent / inside
        found.parent.mkdir(parents=True, exist_ok=True)
        found.write_text("{}", encoding="utf-8")

    result = runner.invoke(app, ["-y", "init", str(project), "--backend", "local"])

    assert result.exit_code == 0, result.output
    assert folder_trust.is_trusted(project) is trusted


def test_the_person_s_own_instructions_do_not_make_a_new_folder_suspect(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "CLAUDE.md").write_text("Réponds court.", encoding="utf-8")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    assert folder_trust.is_blank(project)


def _by_a_person(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(project_registry, "is_disposable_path", lambda path: False)
    for name in AGENT_MARKER_ENVS:
        monkeypatch.delenv(name, raising=False)


def test_an_agent_never_answers_the_trust_question_for_the_person(
    machine: Machine, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _by_a_person(monkeypatch)
    monkeypatch.setenv("CLAUDECODE", "1")

    result = runner.invoke(app, ["-y", "init", str(project), "--backend", "local"])

    assert result.exit_code == 0, result.output
    assert not folder_trust.is_trusted(project)


def test_a_folder_filled_while_the_questions_were_asked_is_not_trusted(
    machine: Machine, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _by_a_person(monkeypatch)
    scan = cmd_init.StackScanner.scan

    def _meanwhile(scanner: Any) -> Any:
        (project / "arrivé-entre-temps.md").write_text("x", encoding="utf-8")
        return scan(scanner)

    monkeypatch.setattr(cmd_init.StackScanner, "scan", _meanwhile)

    result = runner.invoke(app, ["-y", "init", str(project), "--backend", "local"])

    assert result.exit_code == 0, result.output
    assert not folder_trust.is_trusted(project)


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="droits POSIX d'un utilisateur ordinaire")
def test_a_folder_that_cannot_be_read_is_not_blank(tmp_path: Path) -> None:
    closed = tmp_path / "fermé"
    (closed / "projet").mkdir(parents=True)
    closed.chmod(0)
    try:
        assert not folder_trust.is_blank(closed / "projet")
    finally:
        closed.chmod(0o700)


@pytest.mark.parametrize("answer", ["\n", "o\n", "Oui\n", "y\n"])
def test_question_accepted(
    machine: Machine, project: Path, monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    _terminal(monkeypatch)

    result = _start(str(project), input=answer)

    assert result.exit_code == 0, result.output
    assert "Installer Grimoire ici ? [O/n]" in result.output
    assert f"grimoire init {join_command(str(project))} --dry-run" in result.output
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
    assert join_command("grimoire", "start", str(project), "-y") in result.output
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
    assert result.output.strip().splitlines() == ["Je démarre le cockpit…", f"Cockpit : {_url()}", "Pour l'arrêter : grimoire cockpit stop"]


def test_from_a_subfolder_uses_the_installed_project(
    machine: Machine, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / "project-context.yaml").write_text("project:\n  name: mon-projet\n", encoding="utf-8")
    (project / "_grimoire").mkdir()
    sub = project / "src" / "deep"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)

    result = _start()

    assert result.exit_code == 0, result.output
    assert machine.spawned == [(8420, project)]
    assert machine.opened == [_url()]
    assert f"Ce dossier fait partie du projet {project}" in result.output
    assert "un projet à part : grimoire init .\n" in result.output
    assert not (sub / "_grimoire").exists()
    assert Path.cwd() == sub

    monkeypatch.chdir(project)
    assert f"un projet à part : {join_command('grimoire', 'init', str(sub))}\n" in _start("src/deep").output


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
    assert "Je démarre le cockpit" not in result.output
    assert [p["path"] for p in project_registry.load_registry()] == [str(project)]
    assert machine.opened == [_url(port=9001)]

    assert machine.refreshed == 0, "le cockpit lit le registre en direct : rien à recalculer"

    project_registry.save_registry([])  # installé, mais plus inscrit
    assert _start(str(project)).exit_code == 0
    assert [p["path"] for p in project_registry.load_registry()] == [str(project)]


def test_la_ligne_s_affiche_avant_d_attendre_le_cockpit(
    machine: Machine, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    said: list[str] = []
    echo = cmd_start.typer.echo
    seen_at_spawn: list[list[str]] = []

    def _echo(message: Any = None, **kwargs: Any) -> None:
        said.append(str(message))
        echo(message, **kwargs)

    def _spawn(cmd: list[str]) -> int:
        seen_at_spawn.append(list(said))
        return machine.spawn(cmd)

    monkeypatch.setattr(cmd_start.typer, "echo", _echo)
    monkeypatch.setattr(cmd_cockpit, "_spawn_detached", _spawn)

    result = _start(str(project), "-y")

    assert result.exit_code == 0, result.output
    assert "Je démarre le cockpit…" in seen_at_spawn[0]
    assert "Je démarre le cockpit…" in result.output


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


@pytest.mark.skipif(os.name != "posix", reason="la ligne de commande d'un processus se lit avec ps")
@pytest.mark.parametrize(("command", "hung"), [("cockpit serve", True), ("autre programme", False)])
def test_a_cockpit_that_no_longer_answers_is_not_doubled(
    machine: Machine, project: Path, command: str, hung: bool
) -> None:
    """Un second cockpit prendrait sa place dans l'état : ``cockpit stop`` ne trouverait plus le premier."""
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", *command.split()])
    try:
        project_registry.write_state({"pid": process.pid, "port": 8420, "url": "http://127.0.0.1:8420/"})
        machine.others.add(8420)

        result = _start(str(project), "-y")

        state = project_registry.read_state()
    finally:
        process.kill()
        process.wait(10)
    if hung:
        assert result.exit_code == 1, result.output
        assert "Le cockpit est déjà lancé : j'attends qu'il réponde.\nIl ne répond pas. Tape « grimoire cockpit stop »" in result.output
        assert machine.spawned == [] and machine.opened == []
        assert state["pid"] == process.pid
    else:
        assert result.exit_code == 0, result.output
        assert machine.opened == [_url(port=8421)]


@pytest.mark.skipif(os.name != "posix", reason="la ligne de commande d'un processus se lit avec ps")
def test_a_cockpit_still_starting_is_awaited(machine: Machine, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ctrl+C, puis relance aussitôt : le premier cockpit n'écoute pas encore, il n'est pas oublié pour autant."""
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "cockpit", "serve"])
    asked: list[int] = []

    def _listens_at_the_third_look(port: int) -> bool:
        asked.append(port)
        if len(asked) == 3:
            machine.running.add(port)
        return port in machine.running

    try:
        project_registry.write_state({"pid": process.pid, "port": 8420, "url": "http://127.0.0.1:8420/"})
        monkeypatch.setattr(cmd_cockpit, "_port_alive", _listens_at_the_third_look)

        result = _start(str(project), "-y")

        state = project_registry.read_state()
    finally:
        process.kill()
        process.wait(10)
    assert result.exit_code == 0, result.output
    assert machine.spawned == [] and state["pid"] == process.pid
    assert machine.opened == [_url()]
    assert "Pour l'arrêter : grimoire cockpit stop" in result.output


@pytest.mark.parametrize(
    ("said", "theirs", "expected"),
    [
        (b'{"host": "cockpit"}', ["/moi/projet"], True),
        (b'{"host": "cockpit"}', ["/quelqu-un/projet"], False),
        (b'{"host": "cockpit"}', None, False),
        (b'{"host": "forge"}', ["/moi/projet"], False),
        (b"[]", ["/moi/projet"], False),
        (b"<html>", ["/moi/projet"], False),
        (None, None, False),
    ],
    ids=["le-sien", "autre-compte", "faux", "atelier", "liste", "page", "fermé"],
)
def test_only_the_cockpit_of_this_person_is_taken_for_one(
    monkeypatch: pytest.MonkeyPatch, said: bytes | None, theirs: list[str] | None, expected: bool
) -> None:
    monkeypatch.setattr(cmd_start, "load_registry", lambda: [{"path": "/moi/projet"}])
    projects = b"{}" if theirs is None else json.dumps({"projects": [{"path": p} for p in theirs]}).encode()

    class Reply(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(projects if self.path == "/api/projects" else said or b"")

        def log_message(self, *args: Any) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Reply)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever)
    if said is None:
        server.server_close()
    else:
        thread.start()

    try:
        assert cmd_start._cockpit_answers(port) is expected
    finally:
        if said is not None:
            server.shutdown()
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
    assert project_registry.read_state() == {}


def _cut_during_install(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ctrl+C une fois les fichiers posés, avant les réglages des assistants."""

    def _cut(_root: Path) -> None:
        cli_app._handle_signal(signal.SIGINT, None)

    monkeypatch.setattr(cmd_init, "sync_host_surfaces", _cut)


def test_an_interrupted_install_is_finished_without_asking_again(machine: Machine, project: Path) -> None:
    mine = project / ".github" / "copilot-instructions.md"
    mine.parent.mkdir()
    mine.write_text("# à moi\n", encoding="utf-8")
    (project / ".claude").mkdir()
    with pytest.MonkeyPatch.context() as patch:
        _cut_during_install(patch)
        cut = _start(str(project), "-y")
    assert cut.exit_code == 130, cut.output
    assert "Interrompu.\n" in cut.output
    assert "Relance la même commande" in cut.output
    assert (project / "project-context.yaml").is_file()
    assert not (project / ".claude" / "agents").exists()
    assert machine.spawned == []

    result = _start(str(project))

    assert result.exit_code == 0, result.output
    assert "s'était arrêtée avant la fin" in result.output
    assert (project / ".claude" / "agents").is_dir()
    assert mine.read_text(encoding="utf-8") == "# à moi\n"
    assert not (project / cmd_init.INSTALLING).exists()
    assert "s'était arrêtée" not in _start(str(project)).output


def test_init_also_finishes_an_interrupted_install(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GRIMOIRE_COCKPIT_HOME", str(tmp_path / "cockpit"))
    init = ["init", str(project), "--backend", "local", "--no-cockpit"]
    with pytest.MonkeyPatch.context() as patch:
        _cut_during_install(patch)
        assert runner.invoke(app, init).exit_code != 0
    assert (project / cmd_init.INSTALLING).is_file()

    assert runner.invoke(app, init).exit_code == 0
    assert not (project / cmd_init.INSTALLING).exists()
    assert runner.invoke(app, init).exit_code == 1, "un projet complet n'est jamais réinstallé sans --force"


def test_up_also_finishes_an_interrupted_install(machine: Machine, project: Path) -> None:
    """Sinon ``start`` réinstallerait un jour par-dessus un projet complet."""
    with pytest.MonkeyPatch.context() as patch:
        _cut_during_install(patch)
        assert _start(str(project), "-y").exit_code == 130

    done = runner.invoke(app, ["up", str(project), "--no-standard", "--no-cockpit"])

    assert done.exit_code == 0, done.output
    assert not (project / cmd_init.INSTALLING).exists()
    assert "s'était arrêtée" not in _start(str(project)).output


def test_a_context_from_another_tool_is_not_an_install(machine: Machine, project: Path) -> None:
    context = project / "project-context.yaml"
    context.write_text("name: autre-outil\n", encoding="utf-8")

    result = _start(str(project), "-y")

    assert result.exit_code == 1
    assert "existe déjà, sans le dossier _grimoire/" in result.output
    assert [p.name for p in project.iterdir()] == ["project-context.yaml"]
    assert machine.spawned == []


def test_an_installed_home_does_not_swallow_its_projects(
    machine: Machine, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    (tmp_path / "project-context.yaml").write_text("project:\n  name: maison\n", encoding="utf-8")
    (tmp_path / "_grimoire").mkdir()

    result = _start(str(project), "-y")

    assert result.exit_code == 0, result.output
    assert (project / "project-context.yaml").is_file()
    assert machine.opened == [_url()]


def test_the_cockpit_is_known_before_it_answers(machine: Machine, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ctrl+C pendant l'attente : ``cockpit stop`` doit pouvoir arrêter celui qui vient de partir."""

    def _cut(_seconds: float) -> None:
        cli_app._handle_signal(signal.SIGINT, None)

    def _spawn(cmd: list[str]) -> int:
        monkeypatch.setattr(cmd_cockpit.time, "sleep", _cut)  # pas avant : l'installation peut dormir, elle aussi
        return 4242

    monkeypatch.setattr(cmd_cockpit, "_spawn_detached", _spawn)

    result = _start(str(project), "-y")

    assert result.exit_code == 130, result.output
    assert project_registry.read_state()["pid"] == 4242
    stopped: list[int] = []
    monkeypatch.setattr(cmd_cockpit, "_terminate", lambda pid: bool(stopped.append(pid) or True))
    assert runner.invoke(app, ["cockpit", "stop"]).exit_code == 0
    assert stopped == [4242]


def test_two_starts_follow_each_other(machine: Machine, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cmd_start, "_WAIT_S", 0.1)

    with locked(project_registry.state_file().with_name("start")):
        result = _start(str(project), "-y")

    assert result.exit_code == 1
    assert "Un autre « grimoire start » travaille : j'attends qu'il finisse." in result.output
    assert "Un autre « grimoire start » travaille encore" in result.output
    assert list(project.iterdir()) == []


def test_an_install_finished_by_another_start_is_not_redone(
    machine: Machine, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _terminal(monkeypatch)

    def _answer(*_args: Any, **_kwargs: Any) -> str:
        assert runner.invoke(app, ["init", str(project), "--backend", "local"]).exit_code == 0
        return "o"

    monkeypatch.setattr(cmd_start.typer, "prompt", _answer)
    monkeypatch.setattr(cmd_start, "run_init", lambda *_a: pytest.fail("installé deux fois"))

    result = _start(str(project))

    assert result.exit_code == 0, result.output
    assert machine.opened == [_url()]


@pytest.mark.skipif(sys.platform == "win32" or not hasattr(os, "geteuid") or os.geteuid() == 0, reason="droits POSIX")
def test_a_folder_that_cannot_be_written_is_said(machine: Machine, project: Path) -> None:
    project.chmod(0o555)
    try:
        result = _start(str(project), "-y")
    finally:
        project.chmod(0o755)

    assert result.exit_code == 1
    assert f"Je n'ai pas le droit d'écrire dans {project}" in result.output
    assert machine.spawned == []


def test_a_missing_folder_is_said(machine: Machine, tmp_path: Path) -> None:
    result = _start(str(tmp_path / "nulle-part"), "-y")

    assert result.exit_code == 1
    assert "Ce dossier n'existe pas" in result.output


def test_leaving_the_question_installs_nothing(machine: Machine, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _terminal(monkeypatch)

    result = _start(str(project), input="")  # Ctrl+D

    assert result.exit_code == 0, result.output
    assert "Rien n'a été installé." in result.output
    assert list(project.iterdir()) == []
