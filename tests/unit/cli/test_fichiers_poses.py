"""Ce que l'installation annonce avant d'écrire, et ce qu'elle dit avoir posé, sont exactement ce qui arrive."""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from grimoire.cli import install_files
from grimoire.cli.app import app
from grimoire.cli.install_files import by_place

runner = CliRunner()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "demo"
    root.mkdir()
    (root / "main.py").write_text("print(1)\n", encoding="utf-8")
    return root


def _write(root: Path, rel: str, text: str = "") -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text, encoding="utf-8")


def _init(root: Path, *options: str, output: str = "text") -> Any:
    result = runner.invoke(app, ["-y", "-o", output, "init", str(root), "--backend", "local", "--no-cockpit", *options])
    assert result.exit_code == 0, result.output
    return result


def _announced(root: Path, *options: str) -> tuple[set[str], set[str]]:
    said = json.loads(_init(root, "--dry-run", *options, output="json").stdout)
    return set(said["files_added"]), set(said["files_changed"])


def _content(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def _placed(root: Path, *options: str) -> tuple[set[str], set[str]]:
    """Ce qu'une vraie installation ajoute et modifie, vu du disque."""
    before = _content(root)
    _init(root, *options)
    after = _content(root)
    return after.keys() - before.keys(), {rel for rel in before if after[rel] != before[rel]}


def _nothing(root: Path) -> None:
    pass


def _other_assistants(root: Path) -> None:
    for folder in (".cursor", ".codex", ".opencode", ".kimi-code", ".zed", ".github/agents"):
        (root / folder).mkdir(parents=True)
    _write(root, "GEMINI.md", "# Mes consignes\n")
    _write(root, "AGENTS.md", "# Mes consignes\n")


def _own_settings(root: Path) -> None:
    _write(root, ".gitignore", "node_modules/\n")
    _write(root, "CLAUDE.md", "# Mes consignes\n")
    _write(root, ".mcp.json", '{"mcpServers": {"le-mien": {"command": "outil"}}}\n')
    _write(root, ".claude/settings.json", '{"permissions": {"allow": ["Bash(make:*)"]}}\n')
    _write(root, ".claude/agents/le-mien.md", "---\nname: le-mien\n---\nMon agent.\n")
    _write(root, ".vscode/settings.json", '{"editor.tabSize": 2}\n')


@pytest.mark.parametrize("already_there", [_nothing, _other_assistants, _own_settings])
def test_l_annonce_est_exactement_ce_que_l_installation_pose(project: Path, already_there: Callable[[Path], None]) -> None:
    already_there(project)

    added, changed = _announced(project)

    assert (added, changed) == _placed(project)


def test_reprendre_de_zero_annonce_les_fichiers_remplaces(project: Path) -> None:
    _init(project)
    notes = project / "_grimoire/_memory/shared-context.md"
    notes.write_text("Mes notes.\n", encoding="utf-8")
    _write(project, "_grimoire-output/evidence/T-1/preuve.md", "Ma preuve.\n")

    added, changed = _announced(project, "--force")

    assert "_grimoire/_memory/shared-context.md" in changed
    assert (added, changed) == _placed(project, "--force")


def test_annoncer_n_ecrit_rien_et_ne_laisse_rien_derriere(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _own_settings(project)
    temporary = tmp_path / "temporaire"
    temporary.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))
    before = _content(project)

    text = _init(project, "--dry-run").output

    assert "fichiers ajoutés :" in text and "fichiers modifiés :" in text and "    .claude/settings.json" in text
    assert _content(project) == before
    assert list(temporary.iterdir()) == []


@pytest.mark.skipif(os.name == "nt", reason="créer un lien y demande des droits")
def test_annoncer_n_ecrit_jamais_a_travers_un_lien(project: Path, tmp_path: Path) -> None:
    shared = tmp_path / "partage"
    _write(shared, "settings.json", "{}\n")
    _write(tmp_path, "consignes.md", "# Pour tous mes projets\n")
    (project / ".claude").symlink_to(shared, target_is_directory=True)
    (project / "CLAUDE.md").symlink_to(tmp_path / "consignes.md")
    (project / ".mcp.json").symlink_to(tmp_path / "parti.json")

    _announced(project)

    assert _content(shared) == {"settings.json": b"{}\n"}
    assert (tmp_path / "consignes.md").read_text(encoding="utf-8") == "# Pour tous mes projets\n"
    assert not (tmp_path / "parti.json").exists()


def test_un_dossier_personnel_n_est_pas_recopie(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(install_files, "_MOST", 2)
    for name in ("a", "b", "c"):
        _write(project, f".vscode/extensions/{name}/package.json")

    result = runner.invoke(app, ["-y", "init", str(project), "--backend", "local", "--no-cockpit", "--dry-run"])

    assert result.exit_code == 1
    assert "Place-toi dans celui de ton projet" in result.output


def test_le_travail_deja_fait_n_est_pas_recopie(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(install_files, "_MOST", 2)
    for number in range(5):
        _write(project, f"_grimoire-output/evidence/T-{number}/preuve.md")

    added, changed = _announced(project)

    assert added and not changed


@pytest.mark.parametrize("in_git", [True, False])
def test_le_rapport_compte_les_fichiers_et_dit_s_il_faut_les_enregistrer(project: Path, in_git: bool) -> None:
    if in_git:
        (project / ".git").mkdir()
    _write(project, ".gitignore", "node_modules/\n")
    added, _changed = _announced(project)

    text = _init(project).output

    assert f"Fichiers   {len(added)} ajoutés : _grimoire/ (" in text
    assert "1 modifié : .gitignore" in text
    assert ("à enregistrer dans git avec ton code" in text) is in_git


def test_les_dossiers_les_plus_remplis_d_abord() -> None:
    assert by_place(["b.md", "x/1", "y/1", "y/z/2", "a.md"]) == "y/ (2), a.md, b.md, x/ (1)"
