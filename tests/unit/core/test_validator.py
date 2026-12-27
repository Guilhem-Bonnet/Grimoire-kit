"""``validate_config`` : ce qui est accepté, ce qui ne l'est pas, et ce qu'on répond."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from grimoire.core.validator import ValidationError, own_fields, validate_config, validate_project


def _with(section: Any = None) -> dict[str, Any]:
    return {"project": {"name": "demo"}, **(section or {})}


def _paths(data: Any) -> list[str]:
    return [error.path for error in validate_config(data)]


def _only(data: Any) -> ValidationError:
    errors = validate_config(data)
    assert len(errors) == 1, errors
    return errors[0]


# ── Ce qui est accepté ────────────────────────────────────────────────────────


@pytest.mark.parametrize("section", [
    {},
    {"project": {"name": "demo", "type": "webapp", "stack": ["python"], "repos": [{"name": "demo", "path": "."}]}},
    {"project": {"name": "demo", "phase": "exploration"}},
    {"phase": "construction"},  # ce que `grimoire phase` écrit
    {"user": {"name": "Ada", "language": "Français", "skill_level": "expert"}},
    {"memory": {"backend": "local", "shared_collection": "equipe", "embedding_offline": True}},
    {"memory": {"embedding_model_path": "/modeles/x", "embedding_cache_dir": "/cache"}},
    {"agents": {"archetype": "minimal", "custom_agents": ["le-mien"], "entry": "", "freshness_threshold_days": 30}},
    {"agents": {"delegation": "auto"}},
    {"hosts": {"enabled": ["claude", "copilot"], "preserve": [".claude/settings.json"], "inline_persona": False}},
    {"hosts": {"enabled": [], "copilot_session_logs": "/journaux"}},
    {"needs": {"commands": {"lint": "ruff check .", "test-runner": "pytest"}}},
    {"governance": {"roles": {"moa": "Ada Lovelace"}, "requirement_gate": "block"}},
    {"proposals": {"threshold": 3}},
    {"source": {"assist": {"model": "un-modele", "allow_lan": True}}},
    {"interaction": {"mode": "voice"}},
    {"voice": {"language": "fr", "stt": {"engine": "browser", "model": "small"}, "tts": "browser", "idle_unload_seconds": 0}},
    {"cockpit": {"atelier_model": {"enabled": True}, "un_reglage_a_venir": 1}},
    {"installed_archetypes": ["minimal", "web-app"]},
    {"agents": {"archetype": "web-app, fix-loop"}},  # ce que Grimoire écrit pour plusieurs équipes
    {"agents": {"archetype": "mon-equipe", "custom_agents": [{"id": "le-mien", "role": "menuisier"}]}},
    {"project": {"name": "Meubles", "type": "atelier", "lieu": "Montréal"}, "user": {"woodworking_level": "débutant"}},
    {"user": None, "memory": None, "agents": {"archetype": None}},  # une clé laissée vide vaut une clé absente
    {"mes_notes": {"a": 1}, "services": []},  # une section à soi : GrimoireConfig la garde
])
def test_ce_qui_est_bien_ecrit_passe(section: dict[str, Any]) -> None:
    assert validate_config(_with(section)) == []


# ── Ce qui ne l'est pas ───────────────────────────────────────────────────────


@pytest.mark.parametrize(("data", "path"), [
    ({}, "project.name"),
    ({"project": None}, "project.name"),
    ({"project": {}}, "project.name"),
    ({"project": {"name": ""}}, "project.name"),
    ({"project": {"name": "  "}}, "project.name"),
    ({"project": "demo"}, "project"),
    (_with({"project": {"name": "x", "stack": "python"}}), "project.stack"),
    (_with({"project": {"name": "x", "stack": [1]}}), "project.stack[0]"),
    (_with({"project": {"name": "x", "repos": "x"}}), "project.repos"),
    (_with({"project": {"name": "x", "repos": ["x"]}}), "project.repos[0]"),
    (_with({"project": {"name": "x", "repos": [{"path": "."}]}}), "project.repos[0].name"),
    (_with({"project": {"name": "x", "repos": [{"name": "x", "default_branch": []}]}}), "project.repos[0].default_branch"),
    (_with({"project": {"name": "x", "type": ["webapp"]}}), "project.type"),
    (_with({"project": {"name": "x", "type": {"webapp"}}}), "project.type"),
    (_with({"project": {"name": "x", "type": True}}), "project.type"),
    (_with({"phase": "vacances"}), "phase"),
    (_with({"user": "Ada"}), "user"),
    (_with({"user": {"name": 123}}), "user.name"),
    (_with({"user": {"language": ["fr"]}}), "user.language"),
    (_with({"user": {"skill_level": "dieu"}}), "user.skill_level"),
    (_with({"memory": ["local"]}), "memory"),
    (_with({"memory": {"backend": "un-inconnu"}}), "memory.backend"),
    (_with({"memory": {"vector_database": "false"}}), "memory.vector_database"),
    (_with({"memory": {"knowledge_graph": ["planned"]}}), "memory.knowledge_graph"),
    (_with({"agents": {"archetype": "fix-loop, web-ap"}}), "agents.archetype"),
    (_with({"project": {"name": "x", "type": "web-app"}}), "project.type"),
    (_with({"agents": {"custom_agents": "le-mien"}}), "agents.custom_agents"),
    (_with({"agents": {"delegation": "parfois"}}), "agents.delegation"),
    (_with({"agents": {"freshness_threshold_days": 0}}), "agents.freshness_threshold_days"),
    (_with({"agents": {"freshness_threshold_days": 1.5}}), "agents.freshness_threshold_days"),
    (_with({"agents": {"freshness_threshold_days": True}}), "agents.freshness_threshold_days"),
    (_with({"proposals": {"threshold": 1}}), "proposals.threshold"),
    (_with({"installed_archetypes": "minimal"}), "installed_archetypes"),
    (_with({"installed_archetypes": [1]}), "installed_archetypes[0]"),
    (_with({"source": {"assist": "x"}}), "source.assist"),
    (_with({"source": {"assist": {"allow_lan": "oui"}}}), "source.assist.allow_lan"),
    (_with({"hosts": {"enabled": "claude"}}), "hosts.enabled"),
    (_with({"hosts": {"enabled": ["pasunhote"]}}), "hosts.enabled[0]"),
    (_with({"hosts": {"preserve": ["C:/x.md"]}}), "hosts.preserve[0]"),
    (_with({"hosts": {"preserve": ["a.md", "../b.md"]}}), "hosts.preserve[1]"),
    (_with({"needs": {"commands": ["ruff"]}}), "needs.commands"),
    (_with({"needs": {"commands": {"lint": ""}}}), "needs.commands.lint"),
    (_with({"needs": {"commands": {"pas-un-besoin": "x"}}}), "needs.commands.pas-un-besoin"),
    (_with({"governance": "x"}), "governance"),
    (_with({"governance": {"roles": {}}}), "governance.roles.moa"),
    (_with({"governance": {"roles": {"moa": "dependabot[bot]"}}}), "governance.roles.moa"),
    (_with({"governance": {"roles": {"moa": "Ada", "moe": ""}}}), "governance.roles.moe"),
    (_with({"governance": {"requirement_gate": "strict"}}), "governance.requirement_gate"),
    (_with({"interaction": {"mode": "chant"}}), "interaction.mode"),
    (_with({"voice": {"stt": 3}}), "voice.stt"),
    (_with({"voice": {"stt": {"model": "small"}}}), "voice.stt.engine"),
    (_with({"voice": {"max_record_seconds": 500}}), "voice.max_record_seconds"),
])
def test_chaque_erreur_dit_ou_elle_est(data: dict[str, Any], path: str) -> None:
    assert _paths(data) == [path]


@pytest.mark.parametrize("data", [None, "texte", ["liste"], 3])
def test_un_fichier_qui_ne_contient_pas_de_reglages(data: Any) -> None:
    assert _only(data).message == "J'attends des réglages, un par ligne."


def test_toutes_les_erreurs_sont_dites_d_un_coup() -> None:
    data = {"project": {"type": "web-app"}, "user": {"skill_level": "dieu"}, "memory": {"backend": "redis"}}

    assert _paths(data) == ["project.name", "project.type", "user.skill_level", "memory.backend"]


# ── Ce qu'on répond ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(("section", "message", "suggestion"), [
    ({"project": {}}, "Ce réglage manque.", 'Par exemple : name: "mon-projet"'),
    ({"project": {"name": ""}}, "Ce réglage est vide.", 'Par exemple : name: "mon-projet"'),
    ({"user": {"name": 123}}, "J'attends un texte. Je lis « 123 ».", 'Mets-le entre guillemets : "123"'),
    ({"user": {"name": date(2026, 1, 2)}}, "J'attends un texte. Je lis « 2026-01-02 ».", 'Mets-le entre guillemets : "2026-01-02"'),
    ({"user": {"language": True}}, "J'attends un texte. Je lis « true ».", 'Mets-le entre guillemets : "true"'),
    ({"hosts": {"preserve": "CLAUDE.md"}}, "J'attends une liste. Je lis « CLAUDE.md ».", "Mets-le entre crochets : [CLAUDE.md]"),
    ({"memory": {"embedding_offline": "yes"}}, "J'attends true ou false. Je lis « yes ».", "Écris true ou false, sans guillemets."),
    ({"proposals": {"threshold": "3"}}, "J'attends un nombre entier, au moins 2. Je lis « 3 ».", "Écris le nombre, sans guillemets."),
    ({"proposals": {"threshold": 1}}, "J'attends un nombre entier, au moins 2. Je lis « 1 ».", ""),
    ({"voice": {"spoken_max_seconds": 1}}, "J'attends un nombre, de 5 à 300. Je lis « 1 ».", ""),
    ({"voice": {"tts": []}}, "J'attends un texte ou un groupe de réglages. Je lis une liste.", ""),
    ({"user": {"skill_level": "exprt"}}, "« exprt » n'est pas un choix possible.",
     "Peut-être « expert » ? Les choix : beginner, intermediate, expert."),
    ({"user": {"skill_level": "dieu"}}, "« dieu » n'est pas un choix possible.", "Les choix : beginner, intermediate, expert."),
    ({"hosts": {"enabled": ["zed", "zed"]}}, "« zed » est écrit deux fois.", "Enlève l'un des deux."),
    ({"hosts": {"preserve": ["/etc/x"]}}, "« /etc/x » ne désigne pas un fichier du projet.",
     "Écris son chemin depuis le dossier du projet."),
    ({"governance": {"roles": {"moa": "orchestrateur"}}},
     "Ce réglage doit nommer une personne, pas un robot ni un compte de service (orchestrateur).", ""),
    ({"agents": {"archetype": "fix-loop, web-ap"}}, "Je ne connais pas « web-ap ».", "Peut-être « web-app » ?"),
])
def test_la_reponse_dit_quoi_ecrire(section: dict[str, Any], message: str, suggestion: str) -> None:
    error = _only(_with(section))

    assert (error.message, error.suggestion) == (message, suggestion)


@pytest.mark.parametrize(("section", "path", "meant"), [
    ({"memry": {}}, "memry", "memory"),
    ({"uesr": {}}, "uesr", "user"),
    ({"project": {"name": "x", "stck": []}}, "project.stck", "stack"),
    ({"user": {"langauge": "fr"}}, "user.langauge", "language"),
    ({"memory": {"retreival_mode": "vector"}}, "memory.retreival_mode", "retrieval_mode"),
    ({"source": {"assist": {"modle": "x"}}}, "source.assist.modle", "model"),
])
def test_un_reglage_mal_nomme_est_dit_avec_le_bon_nom_quand_il_se_devine(section: dict[str, Any], path: str, meant: str) -> None:
    error = _only(_with(section))

    assert error.path == path and error.message.endswith("n'existe pas.")
    assert error.suggestion == f"Peut-être « {meant} » ?"


@pytest.mark.parametrize("name", ["zzzzz", 3])
def test_un_reglage_inconnu_qui_ne_ressemble_a_rien_dit_ceux_qui_existent(name: object) -> None:
    error = _only(_with({"needs": {name: 1}}))

    assert (error.path, error.suggestion) == (f"needs.{name}", "Ici, tu peux écrire : commands.")


def test_les_champs_que_grimoire_ne_lit_pas_sont_nommes() -> None:
    data = _with({"project": {"name": "x", "lieu": "Montréal"}, "user": {"name": "Léa"}, "atelier": {"scie": True}, "phase": "construction"})

    assert _paths(data) == []
    assert own_fields(data) == ["project.lieu"]


def test_une_erreur_s_ecrit_sur_une_ligne() -> None:
    assert str(ValidationError("a.b", "Non.")) == "[a.b] Non."
    assert str(ValidationError("a.b", "Non.", "Plutôt ça.")) == "[a.b] Non.  → Plutôt ça."
    assert str(ValidationError("", "Non.")) == "Non."


# ── Depuis le fichier ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(("text", "said"), [
    (None, "project-context.yaml est absent."),
    ("project: [pas fermé\n", "project-context.yaml est mal écrit à la ligne 2."),
    ("", "J'attends des réglages, un par ligne."),
])
def test_un_fichier_absent_ou_mal_ecrit_se_dit(tmp_path: Path, text: str | None, said: str) -> None:
    if text is not None:
        (tmp_path / "project-context.yaml").write_text(text, encoding="utf-8")

    assert [error.message for error in validate_project(tmp_path)] == [said]
