"""``grimoire up -a <équipe>`` sur un projet déjà installé.

L'option n'avait d'effet qu'à la première installation : ensuite, la commande répondait que tout allait bien et ne
changeait rien. Ces essais comparent le projet qui a changé d'équipe à un projet installé directement avec elle.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from grimoire.cli import cmd_up
from grimoire.cli.app import app

runner = CliRunner()


def _try(target: Path, *options: str) -> Any:
    return runner.invoke(app, ["up", str(target), "--backend", "local", "--no-cockpit", *options], terminal_width=300)


def _up(target: Path, *options: str) -> Any:
    result = _try(target, *options)
    assert result.exit_code == 0, result.output
    return result


def _steps(target: Path, *options: str) -> dict[str, str]:
    """Ce que dit chaque étape, par son identifiant."""
    result = runner.invoke(app, ["-o", "json", "up", str(target), "--backend", "local", "--no-cockpit", *options])
    assert result.exit_code == 0, result.output
    return {step["step"]: step["detail"] for step in json.loads(result.stdout)["steps"]}


def _project(root: Path, name: str, team: str, *, python: bool = True) -> Path:
    target = root / name / "demo"
    target.mkdir(parents=True)
    if python:
        (target / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    (target / "CLAUDE.md").write_text("# Demo\n", encoding="utf-8")
    _up(target, "-a", team)
    return target


def _lines(path: Path) -> list[bytes]:
    """Les lignes du fichier, sans la taille du contexte du projet ni l'empreinte qui en dépend.

    Ce contexte (``_memory/shared-context.md``) appartient à la personne : changer d'équipe ne le réécrit pas.
    """
    return [
        line for line in path.read_bytes().splitlines()
        if b"_memory/shared-context.md` (" not in line and not line.startswith(b"<!-- grimoire:managed sha256=")
    ]


def _files(target: Path, *folders: str) -> dict[str, list[bytes]]:
    """Ce que contiennent les dossiers de Grimoire, hors horodatages d'installation."""
    return {
        path.relative_to(target).as_posix(): _lines(path)
        for folder in folders
        for path in sorted((target / folder).rglob("*"))
        if path.is_file() and path.name not in {"_grimoire-sync.json", ".up-version"}
    }


@pytest.mark.parametrize("python", [True, False], ids=["python", "vide"])
@pytest.mark.parametrize(
    ("before", "after"),
    [("stack", "web-app"), ("web-app", "stack"), ("infra-ops", "web-app"), ("web-app", "web-app,infra-ops")],
)
def test_un_changement_d_equipe_laisse_le_projet_comme_une_installation_neuve(
    tmp_path: Path, before: str, after: str, python: bool,
) -> None:
    changed = _project(tmp_path, "avant", before, python=python)
    fresh = _project(tmp_path, "neuf", after, python=python)

    result = _up(changed, "-a", after)

    shown = after.replace(",", ", ")
    assert f"{before} → {shown}" in result.output
    folders = ("_grimoire/kit", ".claude/agents", ".claude/skills")
    assert _files(changed, *folders) == _files(fresh, *folders)


def test_un_savoir_faire_aux_fins_de_ligne_windows_est_range_comme_les_autres(tmp_path: Path) -> None:
    """Git sous Windows réécrit les fichiers du kit : ceux de l'ancienne équipe passaient pour ceux de la personne."""
    target = _project(tmp_path, "a", "web-app")
    skill = target / "_grimoire" / "kit" / "skills" / "web-frontend-ux.md"
    skill.write_bytes(b"\r\n".join(skill.read_bytes().splitlines()) + b"\r\n")

    _up(target, "-a", "stack")

    assert not skill.exists()


def test_les_agents_de_l_ancienne_equipe_sont_ranges_pas_supprimes(tmp_path: Path) -> None:
    target = _project(tmp_path, "a", "infra-ops")
    kit = target / "_grimoire" / "kit" / "agents"
    before = {path.stem: path.read_text(encoding="utf-8") for path in kit.glob("*.md")}

    _up(target, "-a", "web-app")

    gone = set(before) - {path.stem for path in kit.glob("*.md")}
    assert gone, "infra-ops apporte des agents que web-app n'a pas"
    orphans = next((target / "_archive").glob("*/orphans"))
    for name in gone:
        assert (orphans / "_grimoire" / "kit" / "agents" / f"{name}.md").read_text(encoding="utf-8") == before[name]
    readme = (orphans / "README.md").read_text(encoding="utf-8")
    assert "infra-ops → web-app" in readme and "Rien n'est supprimé" in readme


def test_ce_que_la_personne_a_ecrit_ne_bouge_pas(tmp_path: Path) -> None:
    target = _project(tmp_path, "a", "infra-ops")
    kit = target / "_grimoire" / "kit" / "agents"
    of_the_team = sorted({p.stem for p in kit.glob("*.md")} - {"concierge", "agent-optimizer", "security-auditor", "stack-engineer"})[0]
    overrides = target / "_grimoire" / "overrides" / "agents"
    overrides.mkdir(parents=True, exist_ok=True)
    mine = {
        overrides / "mon-agent.md": "---\nname: mon-agent\ndescription: à moi\n---\n# Mon agent\n",
        overrides / f"{of_the_team}.md": (kit / f"{of_the_team}.md").read_text(encoding="utf-8") + "\nUne ligne à moi.\n",
        target / "CLAUDE.md": (target / "CLAUDE.md").read_text(encoding="utf-8") + "\nUne consigne à moi.\n",
    }
    for path, text in mine.items():
        path.write_text(text, encoding="utf-8")

    _up(target, "-a", "web-app")

    for path, text in mine.items():
        assert path.read_text(encoding="utf-8") == text, path


def test_revenir_a_une_equipe_le_meme_jour_ne_perd_aucune_version(tmp_path: Path) -> None:
    """Le rangement du soir remplaçait celui du matin : la modification n'existait plus nulle part."""
    target = _project(tmp_path, "a", "web-app")
    agent = target / "_grimoire/kit/agents/fullstack-dev.md"
    for line in ("Consigne du matin.", "Consigne du soir."):
        agent.write_text(agent.read_text(encoding="utf-8") + f"\n{line}\n", encoding="utf-8")
        _up(target, "-a", "infra-ops")
        assert not agent.exists()
        _up(target, "-a", "web-app")

    (put_away,) = (target / "_archive").glob("*/orphans")
    kept = "\n".join(p.read_text(encoding="utf-8") for p in put_away.rglob("fullstack-dev*.md"))
    assert "Consigne du matin." in kept and "Consigne du soir." in kept
    readme = (put_away / "README.md").read_text(encoding="utf-8")
    assert readme.count("web-app → infra-ops") == 2 and "infra-ops → web-app" in readme


@pytest.mark.parametrize("partial", [False, True], ids=["copie", "extends"])
def test_un_agent_garde_par_la_personne_garde_ses_savoir_faire(tmp_path: Path, partial: bool) -> None:
    """Le savoir-faire partait avec l'équipe : l'agent ne se chargeait plus, et chaque `up` échouait ensuite."""
    target = _project(tmp_path, "a", "web-app")
    agent = target / "_grimoire/kit/agents/fullstack-dev.md"
    mine = target / "_grimoire/overrides/agents/fullstack-dev.md"
    mine.parent.mkdir(parents=True, exist_ok=True)
    mine.write_text(
        "---\nextends: kit\nmax_turns: 12\n---\n" if partial else agent.read_text(encoding="utf-8"), encoding="utf-8"
    )

    _up(target, "-a", "infra-ops")

    assert "web-frontend-ux" in (target / ".claude/agents/fullstack-dev.md").read_text(encoding="utf-8")
    assert (target / "_grimoire/kit/skills/web-frontend-ux.md").is_file()
    assert "Rien n'a changé" in _up(target).output


def test_un_changement_interrompu_laisse_l_equipe_d_avant_et_se_relance(tmp_path: Path) -> None:
    """L'équipe était déjà écrite quand le rangement échouait : la relance répondait « déjà à jour »."""
    target = _project(tmp_path, "a", "web-app")
    in_the_way = target / "_archive"
    in_the_way.write_text("un fichier à moi\n", encoding="utf-8")

    result = _try(target, "-a", "infra-ops")

    assert result.exit_code == 1, result.output
    assert "l'équipe n'a pas changé" in result.output
    assert "infra-ops" not in (target / "project-context.yaml").read_text(encoding="utf-8")
    in_the_way.unlink()
    _up(target, "-a", "infra-ops")
    fresh = _project(tmp_path, "neuf", "infra-ops")
    assert _files(target, "_grimoire/kit") == _files(fresh, "_grimoire/kit")


@pytest.mark.parametrize("agents", ["agents:\n", "agents: {}\n"])
def test_un_projet_sans_reglage_d_equipe_peut_en_changer(tmp_path: Path, agents: str) -> None:
    target = _project(tmp_path, "a", "stack")
    config = target / "project-context.yaml"
    head, rest = config.read_text(encoding="utf-8").split("agents:\n", 1)
    config.write_text(head + agents + rest.split("\n\n", 1)[1], encoding="utf-8")

    _up(target, "-a", "infra-ops")

    assert "infra-ops" in config.read_text(encoding="utf-8")


def test_deux_equipes_restent_des_reglages_valides(tmp_path: Path) -> None:
    """`archetype: "web-app, infra-ops"` n'est le nom d'aucune équipe : `grimoire validate` le refusait."""
    installed = _project(tmp_path, "neuf", "web-app,infra-ops")
    changed = _project(tmp_path, "change", "stack")
    _up(changed, "-a", "web-app,infra-ops")

    for target in (installed, changed):
        checked = runner.invoke(app, ["validate", str(target)])
        assert checked.exit_code == 0, checked.output


def test_les_reglages_gardent_leurs_commentaires(tmp_path: Path) -> None:
    target = _project(tmp_path, "a", "stack")
    config = target / "project-context.yaml"
    config.write_text(config.read_text(encoding="utf-8") + "\n# Une note de l'équipe.\n", encoding="utf-8")
    comments = [line for line in config.read_text(encoding="utf-8").splitlines() if line.lstrip().startswith("#")]

    _up(target, "-a", "web-app")

    text = config.read_text(encoding="utf-8")
    assert [line for line in text.splitlines() if line.lstrip().startswith("#")] == comments
    assert "web-app" in text


def test_la_meme_equipe_ne_reecrit_rien(tmp_path: Path) -> None:
    target = _project(tmp_path, "a", "web-app")
    before = (target / "project-context.yaml").read_bytes()

    result = _up(target, "-a", "web-app")

    assert "déjà à jour" in result.output
    assert (target / "project-context.yaml").read_bytes() == before
    assert not (target / "_archive").exists()


def test_l_apercu_annonce_le_changement_et_n_ecrit_rien(tmp_path: Path) -> None:
    target = _project(tmp_path, "a", "stack")
    before = {path: path.read_bytes() for path in sorted(target.rglob("*")) if path.is_file()}

    result = _up(target, "-a", "web-app", "--dry-run")

    assert "stack → web-app" in result.output
    assert {path: path.read_bytes() for path in sorted(target.rglob("*")) if path.is_file()} == before


def test_l_apercu_compte_ce_que_le_vrai_passage_ecrit(tmp_path: Path) -> None:
    """L'aperçu lisait encore l'ancienne équipe : « déjà à jour », puis six fichiers changeaient."""
    target = _project(tmp_path, "a", "stack")

    planned = _steps(target, "-a", "web-app", "--dry-run")
    done = _steps(target, "-a", "web-app")

    assert planned["refresh"].split()[0] == done["refresh"].split()[0]
    assert planned["identity"] == done["identity"]
    assert planned["host_sync"].startswith("suivront ceux de Grimoire"), "leur nombre dépend de fichiers pas encore posés"
    assert "de l'ancienne équipe à ranger" in planned["team"]
    assert planned["team"].split(" ; ")[1].split()[0] == done["team"].split(" ; ")[1].split()[0]


def test_la_creation_depuis_le_cockpit_ne_change_jamais_l_equipe_d_un_projet_installe(tmp_path: Path) -> None:
    """Le formulaire envoie toujours une équipe, choisie ou non : seule la commande a le droit de la remplacer."""
    target = _project(tmp_path, "a", "web-app")
    before = (target / "project-context.yaml").read_bytes()
    ctx: Any = SimpleNamespace(obj={"yes": True, "output": "text"})

    state, _checks, _name = cmd_up.run_up_pipeline(
        ctx, target, name="", user="", archetypes=["stack"], backend="auto", no_standard=False, needs=[], dry_run=False,
    )

    assert not state.failed
    assert (target / "project-context.yaml").read_bytes() == before


def test_un_changement_qui_ne_peut_pas_s_ecrire_ne_range_rien(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from grimoire.tools import _common

    target = _project(tmp_path, "a", "web-app")
    before = _files(target, "_grimoire/kit"), _files(target, ".claude/agents")

    def full(*_args: object) -> None:
        raise OSError("disque plein")

    monkeypatch.setattr(_common, "save_yaml", full)
    result = runner.invoke(app, ["up", str(target), "-a", "infra-ops", "--no-cockpit"], terminal_width=300)

    assert result.exit_code == 1
    assert "l'équipe n'a pas changé : disque plein" in result.output
    assert (_files(target, "_grimoire/kit"), _files(target, ".claude/agents")) == before
    assert not (target / "_archive").exists()


def test_une_equipe_inconnue_est_refusee_avant_d_ecrire(tmp_path: Path) -> None:
    result = runner.invoke(app, ["up", str(tmp_path), "-a", "webapp", "--backend", "local"], terminal_width=300)

    assert result.exit_code == 1
    assert "Équipe d'agents inconnue (--archetype) : webapp. Tu voulais dire web-app ?" in result.output
    assert list(tmp_path.iterdir()) == []
