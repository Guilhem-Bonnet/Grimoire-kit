"""``grimoire doctor`` répond en trois lignes ; ``--all`` garde la liste complète."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from grimoire.__version__ import __version__
from grimoire.cli import cmd_doctor
from grimoire.cli.app import app

runner = CliRunner()


def _fake(*results: dict[str, Any]) -> tuple[cmd_doctor.Check, ...]:
    return (cmd_doctor.Check("faux", lambda ctx: list(results)),)


def _ok(name: str = "a") -> dict[str, Any]:
    return {"name": name, "passed": True, "detail": f"ligne {name}"}


_FAIL = {"name": "f", "passed": False, "detail": "Le dossier x manque.", "remedy": "grimoire doctor --fix"}
_WARN = {"name": "w", "passed": True, "level": "warn", "detail": "Un souci.", "remedy": "grimoire up"}


def _run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, results: list[dict[str, Any]], *args: str) -> Any:
    monkeypatch.setattr(cmd_doctor, "CHECKS", _fake(*results))
    project = tmp_path / "recettes"
    project.mkdir(exist_ok=True)
    return runner.invoke(app, [*args, "doctor", str(project)] if args[:1] == ("-o",) else ["doctor", str(project), *args])


def test_tout_va_bien_en_trois_lignes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    result = _run(monkeypatch, tmp_path, [_ok("a"), _ok("b")])
    assert result.exit_code == 0
    assert result.output.splitlines() == [
        f"Grimoire {__version__}, projet « recettes »",
        "Tout va bien : 2 contrôles passés.",
        "Pour les voir un par un : grimoire doctor --all",
    ]


def test_un_echec_avec_sa_commande(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    result = _run(monkeypatch, tmp_path, [_ok(), _FAIL])
    assert result.exit_code == 1
    assert result.output.splitlines()[1:] == [
        "",
        "À réparer",
        "  Le dossier x manque.",
        "    → grimoire doctor --fix",
        "",
        "1 chose à réparer, 1 contrôle passé. Tout voir : grimoire doctor --all",
    ]


def test_un_avertissement(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    result = _run(monkeypatch, tmp_path, [_ok("a"), _ok("b"), _WARN])
    assert result.exit_code == 0
    assert "À réparer" not in result.output
    assert "À surveiller\n  Un souci.\n    → grimoire up\n" in result.output
    assert "1 à surveiller, 2 contrôles passés." in result.output


def test_les_deux_dans_l_ordre(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    out = _run(monkeypatch, tmp_path, [_WARN, _FAIL, {**_FAIL, "name": "g"}]).output
    assert out.index("À réparer") < out.index("À surveiller")
    assert "2 choses à réparer, 1 à surveiller. Tout voir" in out


def test_une_notification_cassee_se_surveille_mais_garde_le_code_1(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    notify = {"name": "notify_command", "passed": False, "level": "warn", "detail": "Pas d'alerte."}
    result = _run(monkeypatch, tmp_path, [_ok(), notify])
    assert result.exit_code == 1
    assert "À surveiller\n  Pas d'alerte." in result.output
    assert "Tout va bien" not in result.output


def test_sans_projet(tmp_path: Path) -> None:
    empty = tmp_path / "vide"
    empty.mkdir()
    result = runner.invoke(app, ["doctor", str(empty)])
    assert result.exit_code == 1
    assert result.output.splitlines() == [
        f"Grimoire {__version__}, projet « vide »",
        "",
        "À réparer",
        "  Il n'y a pas encore de Grimoire dans ce dossier.",
        "    → grimoire start",
        "",
        "1 chose à réparer. Tout voir : grimoire doctor --all",
    ]


def test_all_montre_la_liste(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    out = _run(monkeypatch, tmp_path, [_ok("a"), _WARN], "--all").output
    assert "Grimoire Doctor" in out and "Project: " in out
    assert "OK  ligne a" in out and "WARN  Un souci." in out and "remedy: grimoire up" in out
    assert "1 à surveiller, 1 contrôle passé." in out
    assert "Tout voir" not in out


def test_le_json_ne_depend_pas_de_all(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    court = _run(monkeypatch, tmp_path, [_ok(), _WARN, _FAIL], "-o", "json")
    complet = runner.invoke(app, ["-o", "json", "doctor", str(tmp_path / "recettes"), "--all"])
    assert court.output == complet.output and court.exit_code == complet.exit_code == 1
    data = json.loads(court.output)
    assert list(data) == ["project", "checks", "passed", "failed", "warnings"]
    assert (data["passed"], data["failed"], data["warnings"]) == (2, 1, 1)


@pytest.mark.parametrize("probe", ["check_uv", "check_docker", "check_qdrant", "check_ollama"])
def test_un_outil_facultatif_absent_reste_une_information(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, probe: str
) -> None:
    from grimoire.cli import cmd_up

    monkeypatch.setattr(cmd_up.shutil, "which", lambda *a, **kw: None)
    monkeypatch.setattr(cmd_up, "_tcp_reachable", lambda *a, **kw: False)
    assert getattr(cmd_up, probe)().level == "info"


@pytest.mark.parametrize(("probe", "backend"), [("check_qdrant", "qdrant-server"), ("check_ollama", "ollama")])
def test_un_service_choisi_par_le_projet_et_absent_avertit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, probe: str, backend: str
) -> None:
    from grimoire.cli import cmd_up

    monkeypatch.setattr(cmd_up, "_tcp_reachable", lambda *a, **kw: False)
    (tmp_path / "project-context.yaml").write_text(
        f'project:\n  name: t\nmemory:\n  backend: "{backend}"\n', encoding="utf-8"
    )
    assert getattr(cmd_up, probe)(tmp_path).level == "warn"
