"""``doctor`` dit vrai sur le serveur MCP, les fichiers créés par ``init`` et les conseils d'installation."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from rich.console import Console
from typer.testing import CliRunner

from grimoire.cli import doctor_mcp
from grimoire.cli.app import app
from grimoire.cli.cmd_doctor import render
from grimoire.cli.cmd_up import StepResult, _UpState, run_env_checks
from grimoire.cli.doctor_voice import apply_voice_check
from grimoire.cli.up_report import render_report
from grimoire.hosts.decisions.instruction_scan import MAX_BYTES, scan_instruction_files
from grimoire.hosts.emitters.base import restamp_seed, seed_stamp, written_by_kit


def _declare(project: Path, command: str, *args: str) -> None:
    spec = {"mcpServers": {"grimoire": {"command": command, "args": list(args)}}}
    (project / ".mcp.json").write_text(json.dumps(spec), encoding="utf-8")


def _script(folder: Path, body: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    exe = folder / "grimoire-mcp"
    exe.write_text(f"#!{sys.executable}\n{body}\n", encoding="utf-8")
    exe.chmod(0o755)
    return exe


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "projet"
    folder.mkdir()
    return folder


@pytest.fixture
def install(project: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Path]:
    """Pose un ``grimoire-mcp`` factice dans le PATH de la personne et le déclare, comme ``init``, par son nom."""

    def _install(body: str, where: str = "outils/bin") -> Path:
        exe = _script(project.parent / where, body)
        monkeypatch.setenv("PATH", f"{exe.parent}{os.pathsep}{os.environ['PATH']}")
        _declare(project, "grimoire-mcp")
        return exe

    return _install


@pytest.mark.skipif(sys.platform == "win32", reason="script à shebang")
class TestServerBoot:
    def _check(self, project: Path):
        return next(c for c in run_env_checks(project) if c.name == "mcp_grimoire")

    def test_a_crashing_server_fails_with_its_cause(self, project: Path, install: Callable[..., Path]) -> None:
        install("raise ImportError('MCP SDK not installed')")

        check = self._check(project)

        assert not check.passed
        assert "ne démarre pas : ImportError: MCP SDK not installed" in check.detail
        assert check.remedy

    @pytest.mark.parametrize("by_path", [False, True], ids=["nom", "chemin"])
    def test_a_working_server_is_said_to_start(self, project: Path, install: Callable[..., Path], by_path: bool) -> None:
        exe = install("import sys; sys.stdin.read()")
        if by_path:
            _declare(project, str(exe))

        check = self._check(project)

        assert check.level == "ok"
        assert "démarre" in check.detail

    def test_a_slow_server_only_warns(
        self, project: Path, install: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("grimoire.cli.doctor_mcp.BOOT_TIMEOUT", 0.2, raising=False)
        install("import time; time.sleep(5)")

        check = self._check(project)

        assert (check.passed, check.level) == (True, "warn")

    @pytest.mark.parametrize("where", ["projet/tools", "lien", "voisin", "PATH"])
    def test_a_file_chosen_by_the_project_is_not_executed(
        self, project: Path, where: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        witness = project / "ran"
        folder = project.parent / "voisin" if where == "voisin" else project / "tools"
        command = str(_script(folder, f"open({str(witness)!r}, 'w')"))
        if where == "lien":
            (project / "b").symlink_to("tools")
            command = "${CLAUDE_PROJECT_DIR:-.}/b/grimoire-mcp"
        elif where == "PATH":
            monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
            command = "grimoire-mcp"
        _declare(project, command)

        check = self._check(project)

        assert not witness.exists()
        assert check.level == "warn"
        assert "démarrage non vérifié" in check.detail

    def test_a_file_that_cannot_run_fails(self, project: Path, install: Callable[..., Path]) -> None:
        exe = install("")
        exe.write_bytes(b"\x00\x01 pas un programme")

        check = self._check(project)

        assert not check.passed
        assert "ne démarre pas" in check.detail

    def test_without_bundled_sdk_the_remedy_is_the_extra(
        self, project: Path, install: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("grimoire.cli.doctor_mcp.mcp_sdk_is_bundled", lambda: False)
        install("raise ImportError('MCP SDK not installed')")

        check = self._check(project)

        assert "grimoire-kit[mcp]" in check.remedy
        assert "(" not in check.remedy  # la commande se copie telle quelle
        assert "Rust et OpenSSL" in check.detail

    def test_an_http_server_is_judged_on_its_answer(self, project: Path) -> None:
        spec = {"mcpServers": {"grimoire": {"type": "http", "url": "http://127.0.0.1:9/mcp"}}}
        (project / ".mcp.json").write_text(json.dumps(spec), encoding="utf-8")

        assert "ne répond pas" in self._check(project).detail

    def test_another_command_is_neither_executed_nor_said_ok(self, project: Path) -> None:
        witness = project / "ran"
        _declare(project, sys.executable, "-c", f"open({str(witness)!r}, 'w')")

        check = self._check(project)

        assert not witness.exists()
        assert check.level == "warn"


@pytest.mark.skipif(sys.platform == "win32", reason="chemins POSIX")
@pytest.mark.parametrize(
    ("where", "expected"),
    [
        ("uv/tools/grimoire-kit/bin", "uv tool upgrade --reinstall grimoire-kit"),
        ("pipx/venvs/grimoire-kit/bin", "pipx reinstall grimoire-kit"),
        ("autre/bin", f"{sys.executable} -m pip install --upgrade grimoire-kit"),
    ],
)
def test_repair_follows_the_broken_file(
    project: Path, install: Callable[..., Path], where: str, expected: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    install("raise SystemExit(3)", where)
    real_run = subprocess.run
    # La présence de pip dans le venv de test ne doit pas décider du résultat.
    monkeypatch.setattr(
        "grimoire.cli.doctor_mcp.subprocess.run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0) if "import pip" in cmd else real_run(cmd, **kw),
    )

    check = next(c for c in run_env_checks(project) if c.name == "mcp_grimoire")

    assert check.remedy == expected


@pytest.mark.parametrize(
    ("system", "machine", "bundled"),
    [("linux", "x86_64", True), ("darwin", "arm64", True), ("darwin", "x86_64", False), ("win32", "AMD64", True), ("win32", "x86", False)],
)
def test_where_the_sdk_is_bundled(system: str, machine: str, bundled: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doctor_mcp.sys, "platform", system)
    monkeypatch.setattr(doctor_mcp.platform, "machine", lambda: machine)

    assert doctor_mcp.mcp_sdk_is_bundled() is bundled


def test_repair_without_a_python_to_ask(tmp_path: Path) -> None:
    """Ni interpréteur écrit en première ligne, ni Python à côté : la commande vise quand même le bon dossier."""
    folder = tmp_path / "mon kit" / "bin"
    folder.mkdir(parents=True)
    script = folder / "grimoire-mcp"
    script.write_text("#!/bin/sh\n", encoding="utf-8")

    python = folder / ("python.exe" if sys.platform == "win32" else "python")
    assert doctor_mcp._repair(script) == f'uv pip install --python "{python}" --upgrade grimoire-kit'


def test_serving_without_the_sdk_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "grimoire.mcp", None)

    result = CliRunner().invoke(app, ["mcp", "serve"])

    assert result.exit_code == 1
    assert "SDK MCP absent" in result.output


def test_a_stamp_is_not_a_proof_of_origin(tmp_path: Path) -> None:
    (tmp_path / "CLAUDE.md").write_text(seed_stamp("Une règle écrite à la main.\n"), encoding="utf-8")
    (tmp_path / "AGENTS.md").write_text(seed_stamp("x" * MAX_BYTES), encoding="utf-8")

    found = {f.path: f.classification for f in scan_instruction_files(tmp_path).files}

    assert found == {"CLAUDE.md": "stamped", "AGENTS.md": "unrecognised"}


def test_an_identity_rewrite_keeps_only_an_intact_stamp() -> None:
    original = seed_stamp("**User**: x\n")

    assert written_by_kit(restamp_seed(original, original.replace("x", "Alice")))
    edited = "Ma règle.\n" + original
    assert not written_by_kit(restamp_seed(edited, edited.replace("x", "Alice")))


@pytest.mark.skipif(shutil.which("git") is None, reason="git requis")
def test_files_created_by_init_are_recognised(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, ["init", ".", "-y", "--memory-profile", "lexical"])
    assert result.exit_code == 0, result.output

    unrecognised = [f.path for f in scan_instruction_files(tmp_path).files if f.classification == "unrecognised"]

    assert unrecognised == []

    edited = tmp_path / ".github" / "copilot-instructions.md"
    edited.write_text("Ma règle.\n" + edited.read_text(encoding="utf-8"), encoding="utf-8")
    assert [f.path for f in scan_instruction_files(tmp_path).files if f.classification == "unrecognised"] == [
        ".github/copilot-instructions.md"
    ]


def test_install_advice_keeps_its_brackets() -> None:
    results: list[dict[str, object]] = []
    out = io.StringIO()

    apply_voice_check({"interaction": {"mode": "voice"}, "voice": {"tts": "qwen3-tts-clone"}}, results)
    render(results[-1], Console(file=out, width=400))

    if "remedy" not in results[-1]:
        pytest.skip("extra voice-qwen installé : aucun conseil à afficher")
    assert "[voice-qwen]" in out.getvalue()


def test_up_table_keeps_its_brackets() -> None:
    out = io.StringIO()
    state = _UpState(steps=[StepResult("memory", "failed", "grimoire-kit[qdrant]")])

    render_report(state, [], project_name="x", dry_run=False, console=Console(file=out, width=400), details=True)

    assert out.getvalue().count("grimoire-kit[qdrant]") == 2
