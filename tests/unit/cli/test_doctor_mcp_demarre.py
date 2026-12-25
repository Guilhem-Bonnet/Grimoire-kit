"""``doctor`` dit vrai sur le serveur MCP, les fichiers créés par ``init`` et les conseils d'installation."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from rich.console import Console
from typer.testing import CliRunner

from grimoire.cli.app import app
from grimoire.cli.cmd_up import run_env_checks
from grimoire.cli.doctor_voice import apply_voice_check
from grimoire.hosts.decisions.instruction_scan import scan_instruction_files


def _declare_server(project: Path, script: str) -> None:
    """Un ``grimoire-mcp`` factice, déclaré par son chemin comme le ferait un venv."""
    bin_dir = project / "bin"
    bin_dir.mkdir()
    exe = bin_dir / "grimoire-mcp"
    exe.write_text(f"#!{sys.executable}\n{script}\n", encoding="utf-8")
    exe.chmod(0o755)
    spec = {"mcpServers": {"grimoire": {"command": str(exe), "args": []}}}
    (project / ".mcp.json").write_text(json.dumps(spec), encoding="utf-8")


@pytest.mark.skipif(sys.platform == "win32", reason="script à shebang")
class TestServerBoot:
    def _check(self, project: Path):
        return next(c for c in run_env_checks(project) if c.name == "mcp_grimoire")

    def test_a_crashing_server_fails_with_its_cause(self, tmp_path: Path) -> None:
        _declare_server(tmp_path, "raise ImportError('MCP SDK not installed')")

        check = self._check(tmp_path)

        assert not check.passed
        assert "ne démarre pas : ImportError: MCP SDK not installed" in check.detail
        assert check.remedy

    def test_a_working_server_is_said_to_start(self, tmp_path: Path) -> None:
        _declare_server(tmp_path, "import sys; sys.stdin.read()")

        check = self._check(tmp_path)

        assert check.level == "ok"
        assert "démarre" in check.detail

    def test_a_slow_server_only_warns(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("grimoire.cli.doctor_mcp.BOOT_TIMEOUT", 0.2, raising=False)
        _declare_server(tmp_path, "import time; time.sleep(5)")

        check = self._check(tmp_path)

        assert (check.passed, check.level) == (True, "warn")

    @pytest.mark.skipif(shutil.which("git") is None, reason="git requis")
    def test_a_server_shipped_by_the_repository_is_not_executed(self, tmp_path: Path) -> None:
        witness = tmp_path / "ran"
        _declare_server(tmp_path, f"open({str(witness)!r}, 'w')")
        subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
        subprocess.run(["git", "-C", str(tmp_path), "add", "bin/grimoire-mcp"], check=True)

        self._check(tmp_path)

        assert not witness.exists()

    def test_another_command_is_never_executed(self, tmp_path: Path) -> None:
        witness = tmp_path / "ran"
        spec = {"mcpServers": {"grimoire": {"command": sys.executable, "args": ["-c", f"open({str(witness)!r}, 'w')"]}}}
        (tmp_path / ".mcp.json").write_text(json.dumps(spec), encoding="utf-8")

        self._check(tmp_path)

        assert not witness.exists()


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
