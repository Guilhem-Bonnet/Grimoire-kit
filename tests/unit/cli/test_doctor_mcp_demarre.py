"""``doctor`` dit vrai sur le serveur MCP, les fichiers créés par ``init`` et les conseils d'installation."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from rich.console import Console
from typer.testing import CliRunner

from grimoire.cli.app import app
from grimoire.cli.cmd_up import run_env_checks
from grimoire.cli.doctor_voice import apply_voice_check
from grimoire.cli.up_report import render_report
from grimoire.core.exceptions import GrimoireMemoryError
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


def _declare_server(project: Path, body: str) -> None:
    """Un ``grimoire-mcp`` factice installé hors du projet, déclaré par son chemin."""
    _declare(project, str(_script(project.parent / f"{project.name}-kit" / "bin", body)))


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "projet"
    folder.mkdir()
    return folder


@pytest.mark.skipif(sys.platform == "win32", reason="script à shebang")
class TestServerBoot:
    def _check(self, project: Path):
        return next(c for c in run_env_checks(project) if c.name == "mcp_grimoire")

    def test_a_crashing_server_fails_with_its_cause(self, project: Path) -> None:
        _declare_server(project, "raise ImportError('MCP SDK not installed')")

        check = self._check(project)

        assert not check.passed
        assert "ne démarre pas : ImportError: MCP SDK not installed" in check.detail
        assert check.remedy

    def test_a_working_server_is_said_to_start(self, project: Path) -> None:
        _declare_server(project, "import sys; sys.stdin.read()")

        check = self._check(project)

        assert check.level == "ok"
        assert "démarre" in check.detail

    def test_a_slow_server_only_warns(self, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("grimoire.cli.doctor_mcp.BOOT_TIMEOUT", 0.2, raising=False)
        _declare_server(project, "import time; time.sleep(5)")

        check = self._check(project)

        assert (check.passed, check.level) == (True, "warn")

    @pytest.mark.parametrize("link", [False, True], ids=["fichier", "lien"])
    def test_a_file_from_the_project_is_not_executed(self, project: Path, link: bool) -> None:
        witness = project / "ran"
        exe = _script(project / "tools", f"open({str(witness)!r}, 'w')")
        if link:
            (project / "b").symlink_to("tools")
            exe = project / "b" / "grimoire-mcp"
        _declare(project, str(exe))

        check = self._check(project)

        assert not witness.exists()
        assert check.level == "warn"
        assert "démarrage non vérifié" in check.detail

    @pytest.mark.skipif(shutil.which("git") is None, reason="git requis")
    def test_a_tracked_file_beside_the_project_is_not_executed(self, project: Path) -> None:
        witness = project / "ran"
        exe = _script(project.parent / "tools", f"open({str(witness)!r}, 'w')")
        subprocess.run(["git", "init", "-q", str(project.parent)], check=True)
        subprocess.run(["git", "-C", str(project.parent), "add", "tools"], check=True)
        _declare(project, str(exe))

        check = self._check(project)

        assert not witness.exists()
        assert check.level == "warn"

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
def test_repair_follows_the_broken_file(tmp_path: Path, where: str, expected: str, monkeypatch: pytest.MonkeyPatch) -> None:
    project = tmp_path / "projet"
    project.mkdir()
    _declare(project, str(_script(tmp_path / where, "raise SystemExit(3)")))
    real_run = subprocess.run
    # La présence de pip dans le venv de test ne doit pas décider du résultat.
    monkeypatch.setattr(
        "grimoire.cli.doctor_mcp.subprocess.run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0) if "import pip" in cmd else real_run(cmd, **kw),
    )

    check = next(c for c in run_env_checks(project) if c.name == "mcp_grimoire")

    assert check.remedy == expected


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


@pytest.mark.parametrize("args", [["memory", "search", "x"], ["memory", "status"]])
def test_memory_advice_keeps_its_brackets(args: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(*_a: object, **_kw: object) -> None:
        raise GrimoireMemoryError("pip install grimoire-kit[qdrant]")

    (tmp_path / "project-context.yaml").write_text("project:\n  name: x\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("grimoire.memory.manager.MemoryManager.from_config", missing)

    result = CliRunner().invoke(app, args)

    assert "grimoire-kit[qdrant]" in result.output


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

    apply_voice_check({}, results, fmt="text", console=Console(file=out, width=400))

    if "[voice]" not in str(results[0]["detail"]):
        pytest.skip("extra voice installé : aucun conseil à afficher")
    assert "[voice]" in out.getvalue()


def test_up_table_keeps_its_brackets() -> None:
    out = io.StringIO()
    state = SimpleNamespace(steps=[SimpleNamespace(step="memory", status="failed", detail="grimoire-kit[qdrant]")])

    render_report(state, [], project_name="x", dry_run=False, console=Console(file=out, width=400))

    assert out.getvalue().count("grimoire-kit[qdrant]") == 2
