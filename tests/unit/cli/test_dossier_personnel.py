"""Un terminal s'ouvre dans le dossier personnel : Grimoire ne s'y installe pas, et sait en repartir.

Claude Code y lit ses réglages et ses consignes pour tous les projets de la personne. ``grimoire init`` y répondait
« est prêt » après avoir ajouté ses protections à chacun d'eux, et ``grimoire uninstall`` refusait de les retirer.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from grimoire.cli.app import app
from grimoire.cli.cmd_doctor import CHECKS
from grimoire.tools.ext_manager import InstallResult
from grimoire.tools.project_setup import execute_setup_plan


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "personne"
    (folder / ".claude" / "projects").mkdir(parents=True)
    (folder / ".claude" / "settings.json").write_text('{"theme": "dark"}\n', encoding="utf-8")
    (folder / ".claude" / "projects" / "journal.jsonl").write_text("{}\n", encoding="utf-8")
    live_in(folder, monkeypatch)
    monkeypatch.setenv("COLUMNS", "300")
    return folder


def live_in(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(folder))


def content(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


@pytest.mark.parametrize("command", [["init", "-y"], ["init", "--dry-run"], ["up"], ["up", "--dry-run"], ["start", "-y", "--no-open"]])
@pytest.mark.parametrize("place", ["le dossier personnel", "son parent"])
def test_rien_ne_s_installe_la_ou_sont_tous_les_projets(home: Path, command: list[str], place: str) -> None:
    before = content(home.parent)
    folder = home if place == "le dossier personnel" else home.parent
    result = CliRunner().invoke(app, [command[0], str(folder), *command[1:]])
    assert result.exit_code == 1, result.output
    assert "Place-toi dans le dossier de ton projet" in result.output and "mkdir mon-projet" in result.output
    assert content(home.parent) == before


def test_la_sortie_json_le_dit_aussi(home: Path) -> None:
    result = CliRunner().invoke(app, ["-o", "json", "init", str(home), "-y"])
    assert result.exit_code == 1
    assert "Place-toi" in json.loads(result.stdout)["error"]


def test_la_page_nouveau_projet_le_refuse(home: Path) -> None:
    def install(_name: str) -> InstallResult:
        raise AssertionError("rien ne doit s'installer")

    before = content(home)
    with pytest.raises(ValueError, match="Place-toi dans le dossier de ton projet"):
        execute_setup_plan(home, {"archetype": "minimal", "backend": "local"}, install=install)
    assert content(home) == before


def test_un_projet_range_dans_le_dossier_personnel_s_installe(home: Path) -> None:
    (home / "site").mkdir()
    result = CliRunner().invoke(app, ["init", str(home / "site"), "-y", "--backend", "local"])
    assert result.exit_code == 0, result.output
    assert (home / "site" / "project-context.yaml").is_file()


def test_qui_s_y_etait_installe_l_apprend_et_peut_en_repartir(home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = content(home)
    live_in(tmp_path / "ailleurs", monkeypatch)  # une version précédente l'acceptait
    assert CliRunner().invoke(app, ["init", str(home), "-y", "--backend", "local"]).exit_code == 0
    live_in(home, monkeypatch)

    assert "in_a_project" in [check.name for check in CHECKS]
    seen = CliRunner().invoke(app, ["doctor", str(home)]).output
    assert "tous tes projets" in seen and "grimoire uninstall" in seen

    result = CliRunner().invoke(app, ["uninstall", str(home), "--yes", "--with-data"])
    assert result.exit_code == 0, result.output
    after = content(home)
    assert not [name for name in after if name.startswith(("_grimoire/", ".claude/agents/", ".claude/commands/"))]
    assert after[".claude/projects/journal.jsonl"] == before[".claude/projects/journal.jsonl"]
    settings = json.loads(after[".claude/settings.json"])
    assert settings["theme"] == "dark" and "hooks" not in settings


def test_sans_installation_il_n_y_a_rien_a_retirer_du_dossier_personnel(home: Path) -> None:
    result = CliRunner().invoke(app, ["uninstall", str(home), "--yes"])
    assert result.exit_code == 1 and "ni ton dossier personnel" in result.output
