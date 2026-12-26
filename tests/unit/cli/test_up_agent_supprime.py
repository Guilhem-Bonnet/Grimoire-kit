"""Supprimer un agent à soi, puis ``grimoire up`` : sa copie quitte aussi l'assistant.

La copie restait dans ``.claude/agents/``. ``grimoire doctor`` la signalait et conseillait ``grimoire up``, qui
répondait que tout était à jour : la personne tournait en rond.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from grimoire.cli.app import app

runner = CliRunner()

SOURCE = "_grimoire/overrides/agents/relecteur-legal.md"
COPY = ".claude/agents/relecteur-legal.md"


def _run(command: str, target: Path, *options: str) -> Any:
    return runner.invoke(app, [command, str(target), *options])


def _up(target: Path, *options: str) -> str:
    result = _run("up", target, "--backend", "local", "--no-cockpit", *options)
    assert result.exit_code == 0, result.output
    return " ".join(result.output.split())


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Un projet qui a son propre agent, déjà livré à Claude Code."""
    target = tmp_path / "demo"
    (target / "_grimoire/overrides/agents").mkdir(parents=True)
    (target / "CLAUDE.md").write_text("# Demo\n", encoding="utf-8")
    (target / SOURCE).write_text(
        "---\nname: relecteur-legal\ndescription: Relit les mentions légales\ntools: read\n---\n\nTu relis.\n", encoding="utf-8"
    )
    _up(target)
    _up(target)
    assert (target / COPY).is_file()
    return target


def test_la_copie_est_rangee_et_doctor_n_a_plus_rien_a_dire(project: Path) -> None:
    (project / SOURCE).unlink()
    assert "relecteur-legal" in _run("doctor", project).output

    said = _up(project)

    assert "relecteur-legal" in said and "_archive/" in said
    assert not (project / COPY).exists()
    assert list((project / "_archive").rglob("orphans/.claude/agents/relecteur-legal.md"))
    assert "relecteur-legal" not in _run("doctor", project).output
    assert "Rien n'a changé" in _up(project)


def test_un_apercu_l_annonce_sans_y_toucher(project: Path) -> None:
    (project / SOURCE).unlink()

    said = _up(project, "--dry-run")

    assert "relecteur-legal" in said
    assert (project / COPY).is_file()


def test_une_copie_declaree_a_la_personne_reste_en_place_et_doctor_se_tait(project: Path) -> None:
    settings = project / "project-context.yaml"
    text = settings.read_text(encoding="utf-8")
    assert "\nhosts:\n" in text
    settings.write_text(text.replace("\nhosts:\n", f'\nhosts:\n  preserve: ["{COPY}"]\n'), encoding="utf-8")
    (project / SOURCE).unlink()

    _up(project)

    assert (project / COPY).is_file()
    assert "relecteur-legal" not in _run("doctor", project).output


def test_un_rangement_impossible_est_un_echec_dit(project: Path) -> None:
    (project / SOURCE).unlink()
    (project / "_archive").write_text("un fichier à moi\n", encoding="utf-8")

    result = _run("up", project, "--backend", "local", "--no-cockpit")

    assert result.exit_code == 1 and result.exception.__class__ is SystemExit, result.output
    assert "impossible à ranger" in result.output
    assert (project / COPY).is_file()


def test_une_copie_que_la_personne_a_reprise_reste_en_place(project: Path) -> None:
    (project / SOURCE).unlink()
    copy = project / COPY
    copy.write_text(copy.read_text(encoding="utf-8") + "\nMa consigne à moi.\n", encoding="utf-8")

    _up(project)

    assert "Ma consigne à moi." in copy.read_text(encoding="utf-8")
