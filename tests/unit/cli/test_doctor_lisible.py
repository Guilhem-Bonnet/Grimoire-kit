"""``grimoire doctor`` répond en trois lignes ; ``--all`` garde la liste complète."""

from __future__ import annotations

import ast
import json
import re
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


def test_une_erreur_citee_tient_sur_une_ligne(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    result = _run(monkeypatch, tmp_path, [{**_WARN, "detail": "Un outil a échoué :\n  Traceback\n\n    boom"}])
    assert "À surveiller\n  Un outil a échoué : Traceback boom\n    → grimoire up\n" in result.output


def test_sans_reglages_lisibles_le_reste_attend(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Un fichier de réglages cassé faisait aussi sortir des avertissements sur les réglages par défaut."""
    unread = {"name": "config_valid", "passed": False, "detail": "Mal écrit à la ligne 4.", "remedy": "corrige cette ligne"}
    result = _run(monkeypatch, tmp_path, [unread, _WARN, _ok()])
    assert result.exit_code == 1
    assert result.output.splitlines()[1:] == [
        "",
        "À réparer",
        "  Mal écrit à la ligne 4.",
        "    → corrige cette ligne",
        "",
        "Répare ça d'abord : le reste en dépend. Tout voir : grimoire doctor --all",
    ]
    assert "Un souci." in runner.invoke(app, ["doctor", str(tmp_path / "recettes"), "--all"]).output


def _texts(node: ast.expr) -> list[str]:
    """Les textes qu'une expression peut donner : constante, f-string, branches d'un ``if``."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.JoinedStr):
        return ["".join(str(part.value) if isinstance(part, ast.Constant) else "X" for part in node.values)]
    return [*_texts(node.body), *_texts(node.orelse)] if isinstance(node, ast.IfExp) else []


def test_une_commande_proposee_se_copie_telle_quelle() -> None:
    """Après la flèche : une commande seule, ou une phrase. Jamais « commande (ou autre chose, puis…) »."""
    folder = Path(cmd_doctor.__file__).parent
    mixed = []
    for path in [*folder.glob("doctor_*.py"), folder / "cmd_doctor.py", folder / "cmd_up.py"]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            values: list[ast.expr] = []
            if isinstance(node, ast.keyword) and node.arg == "remedy":
                values = [node.value]
            elif isinstance(node, ast.Dict):
                values = [v for k, v in zip(node.keys, node.values, strict=True) if isinstance(k, ast.Constant) and k.value == "remedy"]
            elif isinstance(node, ast.Assign) and "remedy" in ast.unparse(node.targets[0]).lower():
                values = [node.value]
            for text in (t for v in values for t in _texts(v)):
                if re.match(r"(grimoire|uv|pipx|docker|export|ollama) ", text) and re.search(r" \(|, | puis | ou ", text):
                    mixed.append(f"{path.name}: {text}")
    assert mixed == []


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


@pytest.mark.parametrize(
    "written",
    [b"- REQ-001 : la page dit le prix\n", b"La page dit le prix.\n", b"\xff\xfe\x00 prix\n"],
    ids=["numéroté", "sans numéro", "illisible"],
)
def test_la_moa_manquante_se_surveille_des_qu_un_besoin_est_ecrit(neuf: Path, written: bytes) -> None:
    from grimoire.core import cadrage

    folder = neuf / "_grimoire" / "cadrage" / "refonte"
    folder.mkdir(parents=True)
    phase = next(p for p in cadrage.PHASES if p.filename == "04-exigences.md")
    (folder / phase.filename).write_text(cadrage._template(phase, "neuf"), encoding="utf-8")
    assert _named(neuf, "moa_moe")["level"] == "info"  # un gabarit vide n'est pas un besoin
    (folder / phase.filename).write_bytes(written)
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
    assert brake["level"] == "warn" and "payants" in brake["detail"] and brake["remedy"] == "grimoire host status --probe"


def test_des_reglages_d_autonomie_mal_ecrits_se_disent(neuf: Path) -> None:
    """Échec fermé : plus rien ne part tout seul. Sans cette ligne, la personne croit ses réglages en place."""
    from grimoire.missions.orchestrator_policy import ORCHESTRATION_FILE

    policy = neuf / ORCHESTRATION_FILE
    policy.parent.mkdir(parents=True, exist_ok=True)
    policy.write_text("orchestrator: [\n", encoding="utf-8")
    found = _named(neuf, "launch_policy")
    assert found["level"] == "warn" and "ne lance plus rien tout seul" in found["detail"]
    assert found["remedy"] == f"corrige {ORCHESTRATION_FILE}"


def test_un_kit_efface_se_dit(neuf: Path) -> None:
    (neuf / "_grimoire" / "kit").rename(neuf / "ailleurs")
    found = _named(neuf, "kit_installed")
    assert found["level"] == "warn" and found["remedy"] == "grimoire up"


@pytest.mark.parametrize(
    ("text", "said", "remedy"),
    [
        ("project:\n  name: t\nmemory: [\n", "mal écrit à la ligne ", "corrige cette ligne, puis relance grimoire doctor"),
        ("project:\n  name: t\nmemory:\n  backend: inconnu\n", "ne comprend pas un réglage", "grimoire validate"),
    ],
)
def test_des_reglages_illisibles_disent_ou_corriger(neuf: Path, text: str, said: str, remedy: str) -> None:
    (neuf / "project-context.yaml").write_text(text, encoding="utf-8")
    found = _named(neuf, "config_valid")
    assert found["passed"] is False and said in found["detail"] and found["remedy"] == remedy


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


@pytest.fixture
def sondes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Aucun service ne répond ; la liste garde les adresses essayées."""
    from grimoire.cli import cmd_up

    tried: list[str] = []
    monkeypatch.setattr(cmd_up, "_tcp_reachable", lambda url, *_a, **_k: bool(tried.append(url)))
    for name in ("GRIMOIRE_QDRANT_URL", "GRIMOIRE_QDRANT_PATH", "GRIMOIRE_OLLAMA_URL"):
        monkeypatch.delenv(name, raising=False)
    return tried


def _sonde(root: Path, probe: str, **memory: str) -> Any:
    from grimoire.cli import cmd_up

    lines = "".join(f"  {key}: {value}\n" for key, value in memory.items())
    (root / "project-context.yaml").write_text(f"project:\n  name: t\nmemory:\n{lines}", encoding="utf-8")
    return getattr(cmd_up, probe)(root)


@pytest.mark.parametrize(
    ("probe", "backend", "setting", "url"),
    [
        ("check_qdrant", "qdrant-server", "qdrant_url", "http://localhost:7333"),
        ("check_qdrant", "auto", "qdrant_url", "http://localhost:7333"),
        ("check_weaviate", "auto", "weaviate_url", "http://localhost:8181"),
        ("check_ollama", "ollama", "ollama_url", "http://localhost:11999"),
        ("check_neo4j", "local", "neo4j_uri", "bolt://localhost:7999"),
        ("check_redis", "local", "redis_url", "redis://localhost:6390/0"),
    ],
)
def test_le_service_du_projet_en_panne_avertit_a_sa_propre_adresse(
    sondes: list[str], tmp_path: Path, probe: str, backend: str, setting: str, url: str
) -> None:
    found = _sonde(tmp_path, probe, backend=backend, **{setting: url})
    assert found.level == "warn" and url in found.detail
    assert sondes == [url]
    away = _sonde(tmp_path, probe, backend=backend, **{setting: url.replace("localhost", "memoire.example.org")})
    assert away.remedy == f"vérifie que ce serveur tourne, et son adresse ({setting} dans project-context.yaml)"


def test_le_service_se_demarre_au_port_du_projet(sondes: list[str], tmp_path: Path) -> None:
    """Démarré au port habituel, il ne répondrait toujours pas à ce projet."""
    assert "-p 7333:6333" in _sonde(tmp_path, "check_qdrant", backend="auto", qdrant_url="http://localhost:7333").remedy
    assert "-p 6333:6333" in _sonde(tmp_path, "check_qdrant", backend="auto", qdrant_url="http://localhost").remedy


@pytest.mark.parametrize(
    ("probe", "backend", "setting", "variable"),
    [
        ("check_ollama", "ollama", "ollama_url", "GRIMOIRE_OLLAMA_URL"),
        ("check_qdrant", "qdrant-local", "qdrant_url", "GRIMOIRE_QDRANT_URL"),
    ],
)
def test_la_variable_qui_passe_avant_le_reglage_est_sondee_et_nommee(
    sondes: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, probe: str, backend: str, setting: str, variable: str
) -> None:
    """La mémoire ouvre l'adresse de la variable : c'est elle qui doit répondre, et elle qu'il faut corriger."""
    monkeypatch.setenv(variable, "http://memoire.example.org:7000")
    found = _sonde(tmp_path, probe, backend=backend, **{setting: "http://localhost:7333"})
    assert sondes == ["http://memoire.example.org:7000"]
    assert found.level == "warn" and found.remedy.endswith(f"(variable {variable})")


def test_un_port_que_la_commande_ne_sert_pas_ne_la_fait_pas_proposer(sondes: list[str], tmp_path: Path) -> None:
    def remedy(port: str) -> str:
        return str(_sonde(tmp_path, "check_ollama", backend="ollama", ollama_url=f"http://localhost{port}").remedy)

    assert remedy("") == remedy(":11434") == "ollama serve"
    assert remedy(":11999").startswith("vérifie que ce serveur tourne")


def test_une_adresse_mal_ecrite_n_arrete_pas_doctor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()  # la vraie sonde, pas la simulée
    found = _sonde(tmp_path, "check_qdrant", backend="auto", qdrant_url="http://localhost:abc")
    assert found.level == "warn" and "qdrant_url" in found.remedy


def test_une_memoire_dans_un_fichier_n_attend_aucun_serveur(sondes: list[str], tmp_path: Path) -> None:
    assert _sonde(tmp_path, "check_qdrant", backend="qdrant-local").level == "info"
    assert _sonde(tmp_path, "check_qdrant", backend="local", qdrant_url="http://localhost:7333").level == "info"
