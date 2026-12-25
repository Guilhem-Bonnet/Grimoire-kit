"""``grimoire memory remember "texte"`` suffit, et ce qu'on a retenu se retrouve."""

from __future__ import annotations

import json
import shlex
from pathlib import Path

import pytest
from typer.testing import CliRunner

from grimoire.cli.app import app
from grimoire.core.config import GrimoireConfig
from grimoire.memory.manager import MemoryManager
from grimoire.missions.recall import task_recall_entries
from grimoire.tools.workspace_memory import memory_search

_REPO_ROOT = Path(__file__).resolve().parents[3]
runner = CliRunner()


def _readme_command(name: str) -> list[str]:
    lines = (_REPO_ROOT / name).read_text(encoding="utf-8").splitlines()
    found = [line for line in lines if line.startswith("grimoire memory remember")]
    assert len(found) == 1, found
    return shlex.split(found[0], comments=True)[1:]


def _project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result = runner.invoke(app, ["-y", "init", str(tmp_path), "--backend", "local"])
    assert result.exit_code == 0, result.output
    assert 'backend: "local"' in (tmp_path / "project-context.yaml").read_text(encoding="utf-8")
    monkeypatch.chdir(tmp_path)


@pytest.mark.parametrize("readme", ["README.md", "README.fr.md"])
def test_the_readme_command_works_in_a_new_project(
    readme: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    command = _readme_command(readme)
    _project(tmp_path, monkeypatch)

    result = runner.invoke(app, command)

    assert result.exit_code == 0, result.output
    assert "OK remembered [shared-context]" in result.output
    text = command[-1]
    recalled = runner.invoke(app, ["-o", "json", "memory", "recall", "SQLite volume"])
    assert [(e["text"], e["metadata"]["type"], e["metadata"]["agent"]) for e in json.loads(recalled.output)] == [
        (text, "shared-context", "cli"),
    ]
    manager = MemoryManager.from_config(GrimoireConfig.find_and_load(tmp_path), project_root=tmp_path)
    assert [(t, e.text) for t, e in task_recall_entries(manager, "SQLite volume", limit=3)] == [
        ("shared-context", text),
    ]
    # La recherche mémoire du cockpit (`GET /api/workspace/memory/search`).
    cockpit = memory_search(tmp_path, "SQLite volume", None)
    assert cockpit["count"] == 1
    assert text in json.dumps(cockpit["results"], ensure_ascii=False)


def test_explicit_type_and_agent_still_win(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _project(tmp_path, monkeypatch)

    result = runner.invoke(app, ["-o", "json", "memory", "remember", "Un fait", "-t", "decisions", "-a", "dev"])

    metadata = json.loads(result.output)["metadata"]
    assert (metadata["type"], metadata["agent"]) == ("decisions", "dev")
