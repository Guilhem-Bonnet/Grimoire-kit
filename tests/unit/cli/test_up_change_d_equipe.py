"""``grimoire up -a <équipe>`` sur un projet déjà installé.

L'option n'avait d'effet qu'à la première installation : ensuite, la commande répondait que tout allait bien et ne
changeait rien. Ces essais comparent le projet qui a changé d'équipe à un projet installé directement avec elle.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from grimoire.cli import cmd_up
from grimoire.cli.app import app

runner = CliRunner()


def _up(target: Path, *options: str) -> Any:
    result = runner.invoke(app, ["up", str(target), "--backend", "local", "--no-cockpit", *options])
    assert result.exit_code == 0, result.output
    return result


def _project(root: Path, name: str, team: str) -> Path:
    target = root / name / "demo"
    target.mkdir(parents=True)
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


@pytest.mark.parametrize(
    ("before", "after"),
    [("stack", "web-app"), ("web-app", "stack"), ("infra-ops", "web-app"), ("web-app", "web-app,infra-ops")],
)
def test_un_changement_d_equipe_laisse_le_projet_comme_une_installation_neuve(
    tmp_path: Path, before: str, after: str,
) -> None:
    changed = _project(tmp_path, "avant", before)
    fresh = _project(tmp_path, "neuf", after)

    result = _up(changed, "-a", after)

    shown = after.replace(",", ", ")
    assert f"{before} → {shown}" in result.output
    folders = ("_grimoire/kit", ".claude/agents", ".claude/skills")
    assert _files(changed, *folders) == _files(fresh, *folders)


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


def test_un_changement_qui_ne_peut_pas_s_ecrire_est_un_echec_dit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from grimoire.cli import cmd_up_team

    target = _project(tmp_path, "a", "stack")

    def full(*_args: object) -> None:
        raise OSError("disque plein")

    monkeypatch.setattr(cmd_up_team, "_write_teams", full)
    result = runner.invoke(app, ["up", str(target), "-a", "web-app", "--no-cockpit"])

    assert result.exit_code == 1
    assert "changement d'équipe interrompu : disque plein" in result.output


def test_une_equipe_inconnue_est_refusee_avant_d_ecrire(tmp_path: Path) -> None:
    result = runner.invoke(app, ["up", str(tmp_path), "-a", "webapp", "--backend", "local"], terminal_width=300)

    assert result.exit_code == 1
    assert "Équipe d'agents inconnue (--archetype) : webapp. Tu voulais dire web-app ?" in result.output
    assert list(tmp_path.iterdir()) == []
