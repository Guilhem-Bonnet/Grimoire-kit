"""``grimoire up`` ne dit pas que tout va bien quand un fichier l'en empêche."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from grimoire.cli.app import app

runner = CliRunner()


def _up(target: Path, *options: str) -> Any:
    return runner.invoke(app, ["up", str(target), "--backend", "local", "--no-cockpit", *options], terminal_width=300)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    target = tmp_path / "demo"
    target.mkdir()
    (target / "CLAUDE.md").write_text("# Demo\n", encoding="utf-8")
    assert _up(target).exit_code == 0
    return target


def _all_files(target: Path) -> dict[Path, bytes]:
    return {path: path.read_bytes() for path in sorted(target.rglob("*")) if path.is_file()}


@pytest.mark.parametrize("options", [(), ("-a", "infra-ops"), ("--dry-run",)], ids=["up", "equipe", "apercu"])
@pytest.mark.parametrize(
    ("broken", "said"),
    [("project:\n  name: [\n", "est mal écrit à la ligne 3"), ("", "ne comprend pas"), ("- une\n- liste\n", "ne comprend pas")],
    ids=["yaml", "vide", "liste"],
)
def test_des_reglages_illisibles_arretent_tout(project: Path, broken: str, said: str, options: tuple[str, ...]) -> None:
    """Sinon la commande installe les réglages par défaut par-dessus, ignore ses options et répond « à jour »."""
    (project / "project-context.yaml").write_text(broken, encoding="utf-8")
    before = _all_files(project)

    result = _up(project, *options)

    assert result.exit_code == 1, result.output
    assert "project-context.yaml" in result.output and said in result.output
    assert _all_files(project) == before


def test_un_apercu_previent_que_la_vraie_commande_echouerait(project: Path) -> None:
    agent = project / ".claude/agents/concierge.md"
    agent.write_text(agent.read_text(encoding="utf-8") + "\nMa consigne.\n", encoding="utf-8")

    preview = _up(project, "--dry-run")
    real = _up(project)

    assert "ne changerait rien" not in preview.output
    assert "finirait en échec" in preview.output and ".claude/agents/concierge.md" in preview.output
    assert real.exit_code == 1
