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


def _checks(root: Path) -> list[dict[str, Any]]:
    return json.loads(runner.invoke(app, ["-o", "json", "doctor", str(root)]).output)["checks"]


def _named(root: Path, name: str) -> dict[str, Any]:
    return next(c for c in _checks(root) if c["name"] == name)


@pytest.fixture
def neuf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Un projet mis en place par ``grimoire start``, avec une version de Claude Code jamais essayée."""
    from grimoire.cli import cmd_start
    from grimoire.hosts import contract_probe

    home = tmp_path / "maison"
    root = tmp_path / "neuf"
    home.mkdir()
    root.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(contract_probe, "installed_version", lambda *_a, **_k: "9.9.9")
    monkeypatch.setattr(cmd_start, "_open_cockpit", lambda _root, _port: ("", False))  # aucun serveur dans un test
    done = runner.invoke(app, ["start", str(root), "-y", "--no-open"])
    assert done.exit_code == 0, done.output
    return root


def test_un_projet_neuf_n_a_rien_a_surveiller(neuf: Path) -> None:
    loud = [c["name"] for c in _checks(neuf) if not c["passed"] or c.get("level") == "warn"]
    assert loud == []


def test_la_moa_manquante_se_surveille_des_qu_un_besoin_est_ecrit(neuf: Path) -> None:
    assert _named(neuf, "moa_moe")["level"] == "info"
    folder = neuf / "_grimoire" / "cadrage" / "refonte"
    folder.mkdir(parents=True)
    (folder / "04-exigences.md").write_text("- REQ-001 : la page dit le prix\n", encoding="utf-8")
    found = _named(neuf, "moa_moe")
    assert found["level"] == "warn" and "aucun besoin ne sera validé" in found["detail"]


def test_le_frein_se_surveille_quand_grimoire_lance_des_sessions(neuf: Path) -> None:
    from grimoire.missions.orchestrator_policy import ORCHESTRATION_FILE

    brake = _named(neuf, "host_brake")
    assert brake["level"] == "info" and "remedy" not in brake  # aucun appel payant proposé pour rien
    policy = neuf / ORCHESTRATION_FILE
    policy.parent.mkdir(parents=True, exist_ok=True)
    policy.write_text(
        "orchestrator:\n  roles:\n    worker:\n      enabled: true\n      permission_mode: acceptEdits\n", encoding="utf-8"
    )
    brake = _named(neuf, "host_brake")
    assert brake["level"] == "warn" and "payants" in brake["remedy"]


def test_les_fichiers_modifies_de_l_outil_sont_nommes(monkeypatch: pytest.MonkeyPatch, neuf: Path) -> None:
    from grimoire.tools import install_trust

    problems = tuple(f"modifié : grimoire/{name}.py" for name in ("a", "b", "c", "d"))
    monkeypatch.setattr(install_trust, "local_trust", lambda: install_trust.Verdict("modified", "4 fichier(s)", problems))
    found = _named(neuf, "trust_level")
    assert found["passed"] is False
    assert "grimoire/a.py, grimoire/b.py, grimoire/c.py et d'autres" in found["detail"]
    assert "modifié :" not in found["detail"] and "grimoire/d.py" not in found["detail"]
    assert "grimoire-kit" in found["remedy"]


@pytest.mark.parametrize(
    ("manager", "expected"),
    [
        (("uv", "/u/uv"), "uv tool upgrade --reinstall grimoire-kit"),
        (("pipx", "/u/pipx"), "pipx reinstall grimoire-kit"),
        (("pip", None), f"--force-reinstall --no-deps grimoire-kit=={__version__}"),
    ],
)
def test_reinstaller_suit_la_facon_dont_l_outil_a_ete_installe(
    monkeypatch: pytest.MonkeyPatch, manager: tuple[str, str | None], expected: str
) -> None:
    from grimoire.cli import updater

    monkeypatch.setattr(updater, "_detect_manager", lambda: manager)
    assert updater.reinstall_hint().endswith(expected)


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
