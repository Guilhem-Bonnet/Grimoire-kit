"""Ce que ``grimoire init`` et ``grimoire up`` répondent : quelques lignes, compréhensibles sans connaître Grimoire."""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console
from typer.testing import CliRunner

from grimoire.cli import install_choices, install_report, up_report
from grimoire.cli.app import app
from grimoire.cli.cmd_up import StepResult, _UpState
from grimoire.cli.env_checks import EnvCheck
from grimoire.cli.install_report import InstallFacts
from grimoire.core.onboarding_panel import MAX_STEPS, next_steps
from grimoire.memory import profiles

runner = CliRunner()

#: Les mots de l'ancien rapport : du jargon, ou de l'anglais.
_OLD_WORDS = (
    "archetype", "backend", "stack:", "project ready", "next steps", "best guess", "done", "skipped", "already",
    "dry-run plan", "profile '", "artifact", "layer", "scaffold",
)


def _printed(render: Any, *args: Any, **kwargs: Any) -> str:
    out = io.StringIO()
    render(*args, console=Console(file=out, width=70), **kwargs)
    return out.getvalue()


def _facts(**changes: Any) -> InstallFacts:
    base: dict[str, Any] = {"name": "demo", "teams": ("stack",), "memory": {"served": "lexical"}}
    return InstallFacts(**{**base, **changes})


def _install(facts: InstallFacts, **kwargs: Any) -> str:
    return _printed(lambda console: install_report.render_install(facts, console, **kwargs))


def _up(state: _UpState, *, checks: list[EnvCheck] | None = None, dry_run: bool = False, **kwargs: Any) -> str:
    return _printed(up_report.render_report, state, checks or [], project_name="demo", dry_run=dry_run, **kwargs)


# ── Après une installation ────────────────────────────────────────────────────


def test_le_rapport_dit_ce_qui_a_ete_compris_et_quoi_faire() -> None:
    text = _install(_facts(recognised=("Python", "Docker"), assistants=("Claude Code",)), control="starter")

    assert text.startswith("\ndemo est prêt.")
    assert "Python, Docker" in text and "Claude Code" in text
    assert "stack (généraliste, pour tous les langages)" in text
    assert "une tâche ne se ferme qu'avec une preuve (niveau starter)" in text
    assert "grimoire start : ouvre le tableau de bord et l'assistant" in text
    assert "supposition" not in text


def test_une_equipe_devinee_est_dite_comme_une_supposition_avec_la_commande_pour_en_changer() -> None:
    text = _install(_facts(team_guessed=True))

    assert "c'est une supposition" in text
    assert "grimoire up -a <équipe>" in text and "grimoire registry list" in text


@pytest.mark.parametrize(
    ("facts", "sentence"),
    [
        (_facts(), "rien encore, le projet est vide"),
        (_facts(existing_code=True), "du code, dans un langage que je ne connais pas encore"),
        (_facts(memory={"served": "complet", "not_started": ["weaviate", "redis"]}), "pas encore démarré : weaviate, redis"),
        (_facts(memory_notes=("Qdrant est démarré.",)), "Qdrant est démarré."),
        (_facts(approver="Ada"), "Ada valide les besoins, d'après git"),
        (_facts(assistants=()), "aucun trouvé"),
        (_facts(teams=("web-app", "infra-ops")), "web-app (applications web, de la page à la base de données) + infra-ops"),
        (_facts(teams=("la-mienne",)), "la-mienne"),
    ],
)
def test_chaque_situation_a_sa_phrase(facts: InstallFacts, sentence: str) -> None:
    assert sentence in _install(facts)


def test_une_commande_n_est_jamais_coupee_en_deux() -> None:
    text = _install(_facts(memory={"served": "lexical", "upgrade_to": "complet"}, existing_code=True, cockpit=False), control="starter")

    assert "grimoire memory up --profile complet --start --apply : donne au projet une mémoire plus complète" in text


def test_un_nom_qui_ressemble_a_une_balise_s_affiche_tel_quel() -> None:
    assert "[bold]x est prêt." in _install(_facts(name="[bold]x"))


# ── Les gestes proposés ───────────────────────────────────────────────────────


@pytest.mark.parametrize("cockpit", [True, False])
@pytest.mark.parametrize("existing_code", [True, False])
@pytest.mark.parametrize("governed", [True, False])
@pytest.mark.parametrize("memory", ["", "complet"])
def test_jamais_plus_de_trois_gestes_ni_un_geste_deja_fait(
    cockpit: bool, existing_code: bool, governed: bool, memory: str,
) -> None:
    # Une mémoire est soit à démarrer, soit à enrichir.
    richer = "" if memory else "complet"
    steps = next_steps(cockpit=cockpit, existing_code=existing_code, governed=governed, memory_to_start=memory, richer_memory=richer)
    commands = [step.command for step in steps]

    assert 1 <= len(steps) <= MAX_STEPS
    assert len(set(commands)) == len(commands)
    assert ("grimoire start" in commands) is cockpit
    if governed:
        assert "grimoire up" not in commands
    if not existing_code:
        assert "grimoire onboard brownfield" not in commands


def test_chaque_commande_proposee_existe() -> None:
    from typer.main import get_command

    group: Any = get_command(app)
    proposed = {
        step.command
        for governed in (True, False)
        for existing in (True, False)
        for memory in ("", *profiles.PROFILE_ORDER)
        for step in next_steps(governed=governed, existing_code=existing, memory_to_start=memory, cockpit=not memory)
    }
    for command in proposed:
        current = group
        for word in command.split()[1:]:
            if word.startswith("-"):
                assert any(word in getattr(param, "opts", ()) for param in current.params), command
            elif hasattr(current, "get_command") and current.get_command(None, word) is not None:
                current = current.get_command(None, word)


# ── grimoire up ───────────────────────────────────────────────────────────────


def test_rien_a_changer_tient_en_une_ligne() -> None:
    state = _UpState(steps=[StepResult("init", "skipped", "déjà installé"), StepResult("refresh", "done", "déjà à jour")])

    assert _up(state).split() == ["demo", "est", "déjà", "à", "jour.", "Rien", "n'a", "changé."]


def test_une_mise_a_jour_dit_ce_qui_a_change_et_rien_d_autre() -> None:
    state = _UpState(steps=[StepResult("refresh", "done", "…")], actions=["12 fichiers de Grimoire mis à jour"])

    text = _up(state)

    assert "demo est à jour." in text and "12 fichiers de Grimoire mis à jour" in text
    assert "Fichiers de Grimoire" not in text, "le tableau des étapes ne vient qu'avec --details"


def test_un_echec_nomme_l_etape_la_raison_et_le_remede() -> None:
    state = _UpState(steps=[StepResult("host_sync", "failed", "modifiés à la main : CLAUDE.md"), StepResult("refresh", "done")])
    broken = EnvCheck("env_x", passed=False, level="fail", detail="cassé", remedy="grimoire doctor --fix")

    text = _up(state, checks=[broken])

    assert "demo : tout n'est pas en place." in text
    assert "Fichiers des assistants : modifiés à la main : CLAUDE.md" in text
    assert "À faire : grimoire doctor --fix" in text


def test_un_apercu_n_annonce_que_ce_qui_changerait() -> None:
    state = _UpState(steps=[StepResult("refresh", "planned", "3 fichiers à mettre à jour"), StepResult("identity", "skipped", "déjà en place")])

    text = _up(state, dry_run=True)

    assert "Ce que grimoire up ferait dans demo" in text
    assert "Fichiers de Grimoire : 3 fichiers à mettre à jour" in text and "Nom et langue" not in text
    assert "Rien n'a été écrit." in text


def test_un_apercu_sans_rien_a_faire_le_dit() -> None:
    state = _UpState(steps=[StepResult("refresh", "done", "déjà à jour")])

    assert "demo est à jour : grimoire up ne changerait rien." in _up(state, dry_run=True)


def test_ce_qui_merite_un_regard_vient_a_la_fin() -> None:
    state = _UpState(to_watch=["--name ne sert qu'à la première installation."])
    parity = {"line": "Codex : 2 fonctions sur 9 à moitié", "functions": [{"state": "partial"}]}

    text = _up(state, host_parity=parity)

    assert text.count("À savoir :") == 2
    assert "Codex : 2 fonctions sur 9 à moitié" in text


def test_la_preuve_demandee_dit_son_resultat() -> None:
    """``--prove`` fait un vrai essai : sa réponse ne doit pas attendre ``--details``."""
    proved = "se déclenche à l'ouverture d'une session"

    assert f"Vérifié : le contrôle des preuves {proved}" in _up(_UpState(proved=proved))
    assert f"vérifié : il {proved}" in _up(_UpState(proved=proved, control="starter", facts=_facts()))
    assert "érifié" not in _up(_UpState(control="starter", facts=_facts()))


def test_un_assistant_complet_ne_dit_rien() -> None:
    assert up_report.parity_gap({"line": "Claude Code : tout", "functions": [{"state": "rich"}]}) == ""
    assert up_report.parity_gap({}) == ""


def test_les_details_montrent_chaque_etape_en_mots() -> None:
    state = _UpState(steps=[StepResult("standard", "warning", "à revoir"), StepResult("inconnue", "étrange", "x")])

    text = _up(state, details=True)

    assert "Contrôle des preuves" in text and "à regarder" in text
    assert "inconnue" in text and "étrange" in text


# ── Sur un vrai projet ────────────────────────────────────────────────────────


@pytest.fixture
def project(tmp_path: Path) -> Path:
    target = tmp_path / "demo"
    target.mkdir()
    (target / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    return target


def _run(*args: str) -> str:
    result = runner.invoke(app, list(args), terminal_width=200)
    assert result.exit_code == 0, result.output
    return result.output


def test_les_rapports_reels_ne_parlent_ni_anglais_ni_jargon(project: Path) -> None:
    reports = [
        _run("init", str(project), "--dry-run", "--backend", "local"),
        _run("up", str(project), "--dry-run", "--backend", "local"),
        _run("init", str(project), "-y", "--backend", "local", "--no-cockpit"),
        _run("up", str(project), "--no-cockpit"),
        _run("up", str(project), "--no-cockpit"),
        _run("up", str(project), "--dry-run", "--no-cockpit"),
        _run("up", str(project), "--no-cockpit", "--backend", "lexical", "--name", "autre"),
    ]
    for report in reports:
        # Les noms de fichiers et les options s'écrivent comme ils s'appellent.
        prose = re.sub(r"--\S+|\S*[/.]\S+", "", report).lower()
        assert [word for word in _OLD_WORDS if word in prose] == [], report
        assert len(report.splitlines()) < 25 or "fichiers ajoutés :" in report, report

    assert "demo est prêt." in reports[2] and "Python" in reports[2]
    assert "contrôle des preuves" in reports[3]
    assert "déjà à jour. Rien n'a changé." in reports[4]
    assert "ne changerait rien" in reports[5]
    assert "--backend ne sert qu'à la première installation" in reports[6]
    assert "--name ne sert qu'à la première installation" in reports[6]


def test_une_deuxieme_installation_dit_quoi_lancer_a_la_place(project: Path) -> None:
    _run("init", str(project), "-y", "--backend", "local", "--no-cockpit")

    result = runner.invoke(app, ["init", str(project), "-y"], terminal_width=200)

    assert result.exit_code == 1
    assert "Grimoire est déjà installé" in result.output and "grimoire up" in result.output


# ── Les choix ─────────────────────────────────────────────────────────────────


def test_un_refus_nomme_l_option_la_faute_et_les_choix() -> None:
    with pytest.raises(ValueError, match=r"Mémoire inconnue \(--backend\) : lexicale\. Tu voulais dire lexical ou local \?") as caught:
        install_choices.check_choices(["web-app"], "lexicale", "inventé")
    assert "Profil de mémoire inconnu (--memory-profile) : inventé." in str(caught.value)
    assert "Équipe" not in str(caught.value)


def test_toutes_les_equipes_et_les_anciens_noms_de_profil_restent_acceptes() -> None:
    for name in ("", *profiles.PROFILE_ORDER, *profiles.ALIASES):
        install_choices.check_choices(install_choices.KNOWN_TEAMS, "auto", name)


def test_la_liste_des_equipes_dit_a_quoi_chacune_sert(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)  # hors de tout projet : on choisit avant d'installer

    text = _run("registry", "list")

    for team in install_choices.TEAMS:
        assert (team.purpose in text) is not team.internal, team.id


def test_une_equipe_ajoutee_au_projet_se_liste_apres_celles_du_kit() -> None:
    offered = install_choices.offered_teams(["maison", "web-app", "meta", "stack"])

    assert [team.id for team in offered] == ["stack", "web-app", "maison"]
    assert offered[-1].purpose == "équipe ajoutée à ce projet"
