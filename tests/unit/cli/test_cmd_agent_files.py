"""``grimoire add`` et ``grimoire remove`` : un agent se crée en une phrase, et se retire sans rien perdre."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from grimoire.cli import cmd_agent_files
from grimoire.cli.app import app

runner = CliRunner()
PHRASE = "Relit les pages du site pour le référencement, quand un texte change"
FICHE = "_grimoire/overrides/agents/relecteur-seo.md"
CONCIERGE = "_grimoire/kit/agents/concierge.md"


@pytest.fixture(scope="module")
def installed(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("installe") / "boutique"
    (root / ".claude").mkdir(parents=True)
    result = runner.invoke(app, ["init", str(root), "--name", "boutique", "--archetype", "web-app", "--backend", "local"])
    assert result.exit_code == 0, result.output
    return root


@pytest.fixture()
def project(installed: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(installed, tmp_path / "boutique"))


def _run(*args: str, code: int = 0) -> str:
    result = runner.invoke(app, list(args))
    assert result.exit_code == code, result.output
    return " ".join(result.output.split())


def _json(*args: str, code: int = 0) -> dict[str, Any]:
    result = runner.invoke(app, ["-o", "json", *args])
    assert result.exit_code == code, result.output
    payload: dict[str, Any] = json.loads(result.stdout)
    return payload


# ── add ───────────────────────────────────────────────────────────────────────


def test_un_agent_cree_est_complet_et_deja_connu_de_l_assistant(project: Path) -> None:
    said = _run("add", "Relecteur SEO", str(project), "-d", PHRASE)

    assert "Agent créé : relecteur-seo" in said
    assert "Connu de Claude Code dès sa prochaine session." in said
    assert f"modifie {FICHE}, puis lance grimoire up" in said
    card = (project / FICHE).read_text(encoding="utf-8")
    assert "{{" not in card, "une fiche à trous n'est pas un agent"
    assert f'description: "{PHRASE}"' in card
    assert PHRASE in (project / ".claude/agents/relecteur-seo.md").read_text(encoding="utf-8")
    assert '<agent tag="relecteur-seo"' in (project / CONCIERGE).read_text(encoding="utf-8")


def test_sous_copilot_l_agent_de_la_personne_est_dans_la_liste_des_agents(project: Path) -> None:
    config = project / "project-context.yaml"
    config.write_text(config.read_text(encoding="utf-8").replace('enabled: ["claude"]', 'enabled: ["claude", "copilot"]'), encoding="utf-8")
    assert "Connu de Claude Code et GitHub Copilot (VS Code) dès leur prochaine session." in _run(
        "add", "relecteur-seo", str(project), "-d", PHRASE
    )
    agents = project / ".github/agents"
    assert "user-invocable: true" in (agents / "relecteur-seo.agent.md").read_text(encoding="utf-8")
    assert "user-invocable: false" in (agents / "security-auditor.agent.md").read_text(encoding="utf-8")


def test_sans_phrase_la_commande_dit_quoi_taper_et_n_ecrit_rien(project: Path) -> None:
    said = _run("add", "relecteur-seo", str(project), code=1)
    assert "Il manque une phrase" in said and 'grimoire add relecteur-seo -d "' in said
    assert not (project / FICHE).exists()


def test_dans_un_terminal_la_phrase_est_demandee(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cmd_agent_files, "sys", SimpleNamespace(stdin=SimpleNamespace(isatty=lambda: True)))
    result = runner.invoke(app, ["add", "relecteur-seo", str(project)], input=f"{PHRASE}\n")
    assert result.exit_code == 0, result.output
    assert "que fait cet agent, et quand l'appeler ?" in result.output
    assert PHRASE in (project / FICHE).read_text(encoding="utf-8")


def test_un_nom_deja_pris_est_montre_et_reste_intact(project: Path) -> None:
    _run("add", "relecteur-seo", str(project), "-d", PHRASE)
    before = (project / FICHE).read_text(encoding="utf-8")
    said = _run("add", "relecteur-seo", str(project), "-d", "autre chose")
    assert f"existe déjà : {FICHE}" in said and "Pour le changer, modifie ce fichier, puis lance grimoire up." in said
    assert (project / FICHE).read_text(encoding="utf-8") == before


def test_un_agent_de_grimoire_ne_se_change_pas_dans_un_fichier_que_grimoire_recrit(project: Path) -> None:
    said = _run("add", "concierge", str(project), "-d", "x")
    assert "donne un autre nom au tien" in said and "modifie ce fichier" not in said
    assert "crée _grimoire/overrides/agents/concierge.md avec « extends: kit »" in said
    assert _json("add", "concierge", str(project), "-d", "x")["status"] == "already_exists"


@pytest.mark.parametrize("name", ["../evil", "a/b", "..", "🙂"])
def test_un_nom_impossible_est_refuse(project: Path, name: str) -> None:
    assert "Nom d'agent impossible" in _run("add", name, str(project), "-d", PHRASE, code=1)
    assert "Nom d'agent impossible" in _run("add", name, str(project), code=1), "avant de demander une phrase"
    assert not list(project.parent.glob("evil*"))


def test_les_droits_se_limitent_et_un_droit_inconnu_est_explique(project: Path) -> None:
    refused = _run("add", "relecteur-seo", str(project), "-d", PHRASE, "--tools", "lire", code=1)
    assert "Droit inconnu : lire. Au choix : read, search, edit, execute, web." in refused
    assert not (project / FICHE).exists()

    _run("add", "relecteur-seo", str(project), "-d", PHRASE, "--tools", "read,search")
    delivered = (project / ".claude/agents/relecteur-seo.md").read_text(encoding="utf-8")
    assert "tools: 'Read, Glob, Grep'" in delivered


def test_une_phrase_avec_guillemets_reste_lisible_par_l_assistant(project: Path) -> None:
    phrase = 'Relit les textes "à la une" : style, fautes\\accents #seo'
    _run("add", "relecteur-seo", str(project), "-d", phrase)
    from grimoire.hosts.collect import collect_agents

    assert next(a for a in collect_agents(project) if a.name == "relecteur-seo").description == phrase


def test_l_apercu_n_ecrit_rien(project: Path) -> None:
    assert FICHE in _run("add", "relecteur-seo", str(project), "-d", PHRASE, "--dry-run")
    assert _json("add", "relecteur-seo", str(project), "-d", PHRASE, "--dry-run")["dry_run"] is True
    assert not (project / FICHE).exists()


@pytest.mark.parametrize(
    ("args", "why"),
    [
        (["../x"], "Nom d'agent impossible"),
        (["!!!"], "Nom d'agent impossible"),
        (["relecteur-seo", "--tools", "bidon"], "Droit inconnu : bidon"),
        (["relecteur-seo", "--tools", ","], "Au choix : read"),
    ],
)
def test_l_apercu_refuse_ce_que_la_creation_refuse(project: Path, args: list[str], why: str) -> None:
    command = ["add", args[0], str(project), "-d", PHRASE, *args[1:]]
    assert why in _run(*command, "--dry-run", code=1)
    assert why in _run(*command, code=1)
    assert why in _json(*command, code=1)["error"]


@pytest.mark.parametrize("content", ['---\nname: "beta"\ndescription: "d"\n---\nMON TRAVAIL\n', "---\nname: [oops\n---\nMON TRAVAIL\n"])
def test_un_fichier_deja_la_n_est_jamais_ecrase(project: Path, content: str) -> None:
    (project / FICHE).parent.mkdir(parents=True, exist_ok=True)
    (project / FICHE).write_text(content, encoding="utf-8")
    for option in (["--dry-run"], []):
        assert f"{FICHE} existe déjà" in _run("add", "relecteur-seo", str(project), "-d", PHRASE, *option, code=1)
    assert (project / FICHE).read_text(encoding="utf-8") == content


@pytest.mark.parametrize("there", [True, False], ids=["fichier", "lien-casse"])
def test_un_lien_n_est_jamais_suivi_hors_du_projet(project: Path, tmp_path: Path, there: bool) -> None:
    outside = tmp_path / "ailleurs.md"
    if there:
        outside.write_text("à moi\n", encoding="utf-8")
    (project / FICHE).parent.mkdir(parents=True, exist_ok=True)
    try:
        (project / FICHE).symlink_to(outside)
    except OSError:
        pytest.skip("liens symboliques refusés sur cette machine")
    _run("add", "relecteur-seo", str(project), "-d", PHRASE, code=1)
    assert outside.read_text(encoding="utf-8") == "à moi\n" if there else not outside.exists()


def test_une_phrase_illisible_ne_laisse_pas_de_fichier_vide(project: Path) -> None:
    from grimoire.tools.agent_creation import AgentCreationError, create_agent_file

    with pytest.raises(AgentCreationError, match="caractère illisible"):
        create_agent_file(project, "relecteur-seo", description="a\udc9bb")
    assert not (project / FICHE).exists()


def test_une_ecriture_interrompue_ne_laisse_pas_de_fiche_a_moitie(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from grimoire.core import fsio
    from grimoire.tools.agent_creation import AgentCreationError, create_agent_file

    def full(_fd: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(fsio.os, "fsync", full)
    with pytest.raises(AgentCreationError, match="No space left"):
        create_agent_file(project, "relecteur-seo", description=PHRASE)
    monkeypatch.undo()
    assert not list((project / FICHE).parent.glob("*relecteur-seo*"))


def test_un_dossier_d_agents_en_lien_est_refuse(project: Path, tmp_path: Path) -> None:
    """Les assistants ne lisent pas à travers un lien : un agent créé là ne serait connu de personne."""
    outside = tmp_path / "partage"
    outside.mkdir()
    folder = (project / FICHE).parent
    if folder.is_dir():
        shutil.rmtree(folder)
    try:
        folder.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("liens symboliques refusés sur cette machine")
    assert "_grimoire/overrides/agents mène hors du projet" in _run("add", "relecteur-seo", str(project), "-d", PHRASE, code=1)
    assert not list(outside.iterdir())


def test_la_reponse_pour_un_programme(project: Path) -> None:
    said = _json("add", "relecteur-seo", str(project), "-d", PHRASE)
    assert said["ok"] is True and said["action"] == "add" and said["agent"] == "relecteur-seo" and said["path"] == FICHE
    assert ".claude/agents/relecteur-seo.md" in said["hosts"]["written"]
    refused = _json("add", "autre", str(project), code=1)
    assert refused["ok"] is False and refused["status"] == "missing_description"


@pytest.mark.parametrize("args", [["add", "x", "-d", "y"], ["remove", "x"]])
def test_hors_d_un_projet_la_commande_dit_comment_en_installer_un(tmp_path: Path, args: list[str]) -> None:
    assert "grimoire init" in _run(args[0], args[1], str(tmp_path), *args[2:], code=1)
    assert _json(args[0], args[1], str(tmp_path), *args[2:], code=1)["status"] == "no_project"


def test_un_projet_bloque_ailleurs_garde_l_agent_et_dit_quoi_lancer(project: Path) -> None:
    broken = project / "_grimoire/overrides/agents/casse.md"
    broken.parent.mkdir(parents=True, exist_ok=True)
    broken.write_text('---\nname: "casse"\ndescription: "x"\nskills: [introuvable]\n---\n\nCorps.\n', encoding="utf-8")
    said = _run("add", "relecteur-seo", str(project), "-d", PHRASE)
    assert "Tes assistants ne sont pas encore au courant : lance grimoire up." in said and "Connu de" not in said
    assert (project / FICHE).is_file()


def test_une_liste_illisible_garde_l_agent_et_dit_quoi_lancer(project: Path) -> None:
    (project / CONCIERGE).write_bytes(b"<agents>\n\xff\n</agents>\n")
    assert "Tes assistants ne sont pas encore au courant : lance grimoire up." in _run("add", "relecteur-seo", str(project), "-d", PHRASE)
    assert (project / FICHE).is_file()


def test_la_liste_ne_nomme_que_des_agents_installes(project: Path) -> None:
    """Un projet en retard d'une version n'a pas les nouveaux agents : les annoncer ferait échouer ``doctor``."""
    (project / "_grimoire/kit/agents/security-auditor.md").unlink()
    _run("add", "relecteur-seo", str(project), "-d", PHRASE)
    listed = (project / CONCIERGE).read_text(encoding="utf-8")
    assert 'tag="security-auditor"' not in listed and 'tag="relecteur-seo"' in listed


@pytest.mark.parametrize("before_3_142", [False, True])
def test_une_version_personnalisee_du_concierge_reste_a_jour_apres_un_ajout(project: Path, before_3_142: bool) -> None:
    from grimoire.core.override_drift import compute_kit_source_hash, project_override_drift

    kit = project / CONCIERGE
    mine = project / "_grimoire/overrides/agents/concierge.md"
    mine.parent.mkdir(parents=True, exist_ok=True)
    # Avant la 3.142, l'empreinte comptait aussi la liste des agents.
    stamp = hashlib.sha256(kit.read_bytes()).hexdigest()[:16] if before_3_142 else compute_kit_source_hash(kit)
    mine.write_text(kit.read_text(encoding="utf-8").replace("---\n", f'---\nkit_source_hash: "{stamp}"\n', 1), encoding="utf-8")

    _run("add", "relecteur-seo", str(project), "-d", PHRASE)
    assert [(d.name, d.status) for d in project_override_drift(project) if d.name == "concierge"] == [("concierge", "fresh")]

    kit.write_text(kit.read_text(encoding="utf-8") + "\nUne règle de plus.\n", encoding="utf-8")
    drift = next(d for d in project_override_drift(project) if d.name == "concierge")
    assert (drift.status, drift.body_line_delta) == ("stale", 2), "un vrai changement de Grimoire se voit toujours"


def test_un_agent_ajoute_a_la_main_ne_fait_pas_passer_une_ancienne_copie_pour_perimee(project: Path) -> None:
    """``grimoire up`` change la même liste : l'empreinte d'avant la 3.142 est réécrite avant, tant qu'elle vaut encore."""
    from grimoire.cli.cmd_up import refresh_kit_tier
    from grimoire.core.override_drift import project_override_drift

    kit = project / CONCIERGE
    mine = project / "_grimoire/overrides/agents/concierge.md"
    mine.parent.mkdir(parents=True, exist_ok=True)
    mine.write_text(f'---\nextends: kit\nkit_source_hash: "{hashlib.sha256(kit.read_bytes()).hexdigest()[:16]}"\nmodel: opus\n---\n', encoding="utf-8")
    (project / FICHE).write_text(f'---\nname: "relecteur-seo"\ndescription: "{PHRASE}"\n---\n\nCorps.\n', encoding="utf-8")

    refresh_kit_tier(project)
    assert 'tag="relecteur-seo"' in kit.read_text(encoding="utf-8")
    assert [d.status for d in project_override_drift(project) if d.name == "concierge"] == ["fresh"]


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_la_liste_d_une_copie_du_concierge_suit_aussi_et_garde_ses_lignes(project: Path, newline: str) -> None:
    mine = project / "_grimoire/overrides/agents/concierge.md"
    mine.parent.mkdir(parents=True, exist_ok=True)
    text = re.sub(r'(tag="security-auditor" name="[^"]*" role=)"[^"]*"', r'\1"À appeler avant chaque livraison"', (project / CONCIERGE).read_text(encoding="utf-8"))
    assert "avant chaque livraison" in text
    mine.write_bytes(text.replace("\n", newline).encode())
    before = mine.read_bytes()

    _run("add", "relecteur-seo", str(project), "-d", PHRASE)
    after = mine.read_text(encoding="utf-8")
    assert 'tag="relecteur-seo"' in after and "avant chaque livraison" in after
    assert 'tag="relecteur-seo"' in (project / ".claude/agents/concierge.md").read_text(encoding="utf-8")

    _run("remove", "relecteur-seo", str(project))
    assert mine.read_bytes() == before
    assert "relecteur-seo" not in (project / ".claude/agents/concierge.md").read_text(encoding="utf-8")


def _own_concierge(project: Path, text: str = "") -> Path:
    mine = project / "_grimoire/overrides/agents/concierge.md"
    mine.parent.mkdir(parents=True, exist_ok=True)
    mine.write_text(text or (project / CONCIERGE).read_text(encoding="utf-8"), encoding="utf-8")
    return mine


def test_une_copie_en_lien_n_est_jamais_recrite(project: Path, tmp_path: Path) -> None:
    from grimoire.cli.cmd_up import refresh_kit_tier

    outside = tmp_path / "ailleurs.md"
    old = f'---\nkit_source_hash: "{hashlib.sha256((project / CONCIERGE).read_bytes()).hexdigest()[:16]}"\n'
    outside.write_text((project / CONCIERGE).read_text(encoding="utf-8").replace("---\n", old, 1), encoding="utf-8")
    before = outside.read_bytes()
    mine = _own_concierge(project)
    mine.unlink()
    try:
        mine.symlink_to(outside)
    except OSError:
        pytest.skip("liens symboliques refusés sur cette machine")
    assert "Ajoute" not in _run("add", "relecteur-seo", str(project), "-d", PHRASE)
    refresh_kit_tier(project)
    assert outside.read_bytes() == before


def test_une_copie_protegee_ne_bloque_pas_la_livraison(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mine = _own_concierge(project, '---\nextends: kit\ntools: "read, search"\n---\n')
    real = Path.write_bytes

    def refused(path: Path, data: bytes) -> int:
        if path == mine:
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, data)

    monkeypatch.setattr(Path, "write_bytes", refused)
    said = _run("add", "relecteur-seo", str(project), "-d", PHRASE)
    assert "Connu de Claude Code" in said and "Ajoute" not in said, "une version partielle n'a pas de liste à suivre"

    _run("remove", "relecteur-seo", str(project))
    _own_concierge(project)
    said = _run("add", "relecteur-seo", str(project), "-d", PHRASE)
    assert "Connu de Claude Code" in said
    assert "Ajoute relecteur-seo à la liste des agents de _grimoire/overrides/agents/concierge.md" in said


def test_une_liste_ecrite_autrement_est_signalee(project: Path) -> None:
    """Grimoire ne sait suivre que ses propres lignes : ce qu'il ne peut pas changer, il le dit."""
    _run("add", "relecteur-seo", str(project), "-d", PHRASE)
    text = (project / CONCIERGE).read_text(encoding="utf-8")
    _own_concierge(project, re.sub(r"<agents>.*?</agents>", "<agents>\n- relecteur-seo : relit\n</agents>", text, flags=re.DOTALL))
    gone = _json("remove", "relecteur-seo", str(project))
    assert gone["to_do"] == [
        "Retire relecteur-seo de la liste des agents de _grimoire/overrides/agents/concierge.md, que tu as personnalisé, puis lance grimoire up."
    ]


def test_une_copie_du_concierge_suit_un_changement_d_equipe(project: Path) -> None:
    mine = _own_concierge(project)
    assert 'tag="fullstack-dev"' in mine.read_text(encoding="utf-8")
    result = runner.invoke(app, ["up", str(project), "-a", "infra-ops", "--backend", "local"])
    assert result.exit_code == 0, result.output
    text = mine.read_text(encoding="utf-8")
    assert 'tag="fullstack-dev"' not in text and 'tag="ops-engineer"' in text


def test_un_conflit_sans_rapport_ne_cache_pas_la_confirmation(project: Path) -> None:
    other = project / ".claude/agents/security-auditor.md"
    other.write_text(other.read_text(encoding="utf-8") + "Ma règle.\n", encoding="utf-8")
    said = _json("add", "relecteur-seo", str(project), "-d", PHRASE)
    assert said["to_do"] == [] and said["hosts"]["conflicts"], "le programme voit tout, la personne ce qui parle de son agent"
    assert "Connu de Claude Code" in _run("add", "autre", str(project), "-d", PHRASE)

    entry = project / ".claude/agents/concierge.md"
    entry.write_text(entry.read_text(encoding="utf-8") + "Ma règle.\n", encoding="utf-8")
    said_now = _run("add", "encore", str(project), "-d", PHRASE)
    assert "Connu de Claude Code" in said_now and "Grimoire n'a pas mis à jour .claude/agents/concierge.md, pour" in said_now


def test_depuis_un_sous_dossier_l_agent_va_dans_le_projet_et_le_journal_le_note(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / "src").mkdir()
    monkeypatch.chdir(project / "src")
    _run("add", "relecteur-seo", "-d", PHRASE)
    _run("remove", "relecteur-seo")
    journal = (project / "_grimoire/_memory/.grimoire-audit.jsonl").read_text(encoding="utf-8").splitlines()
    assert [(e["cmd"], e["args"]) for e in map(json.loads, journal[-2:])] == [
        ("add", {"agent": "relecteur-seo"}), ("remove", {"agent": "relecteur-seo"}),
    ]


# ── remove ────────────────────────────────────────────────────────────────────


def test_un_agent_retire_est_range_et_personne_ne_le_nomme_plus(project: Path) -> None:
    from grimoire.core.integrity import roster_incoherences

    _run("add", "relecteur-seo", str(project), "-d", PHRASE)
    assert f"partirait {FICHE}, .claude/agents/relecteur-seo.md" in _run("remove", "relecteur-seo", str(project), "--dry-run")
    assert (project / FICHE).is_file()

    said = _run("remove", "relecteur-seo", str(project))
    assert "rangé dans _archive/, rien n'est supprimé" in said
    assert not (project / FICHE).exists() and not (project / ".claude/agents/relecteur-seo.md").exists()
    assert PHRASE in next((project / "_archive").rglob("relecteur-seo.md")).read_text(encoding="utf-8")
    assert "relecteur-seo" not in (project / CONCIERGE).read_text(encoding="utf-8")
    assert not roster_incoherences(project).routed_but_absent


def test_aucun_assistant_ne_garde_un_agent_retire(project: Path) -> None:
    """Chaque assistant a son dossier d'agents : un dossier oublié ici, et l'agent retiré y resterait."""
    from grimoire.core.integrity import HOST_AGENT_DIRS
    from grimoire.hosts.collect import build_surface
    from grimoire.hosts.emitters import emitter_for, supported_hosts
    from grimoire.hosts.sync import sync_host_surfaces

    _run("add", "relecteur-seo", str(project), "-d", PHRASE)
    surface = build_surface(project)
    emitted = {
        path
        for host in supported_hosts()
        if (emitter := emitter_for(host))
        for path in emitter.plan(surface, project).labels()
        if "relecteur-seo" in path
    }
    assert emitted == {f"{tree}/relecteur-seo{suffix}" for tree, suffix in HOST_AGENT_DIRS}

    config = project / "project-context.yaml"
    config.write_text(re.sub(r"enabled: \[.*\]", 'enabled: ["claude", "opencode", "codex"]', config.read_text(encoding="utf-8")), encoding="utf-8")
    assert sync_host_surfaces(project).ok
    there = [project / ".opencode/agent/relecteur-seo.md", project / ".codex/agents/relecteur-seo.toml"]
    assert all(path.is_file() for path in there)
    _run("remove", "relecteur-seo", str(project))
    assert not any(path.exists() for path in there)


def test_un_retrait_accepte_le_nom_tel_qu_il_a_ete_donne(project: Path) -> None:
    _run("add", "Relecteur SEO", str(project), "-d", PHRASE)
    assert "Agent retiré : relecteur-seo." in _run("remove", "Relecteur SEO", str(project))


def test_un_ancien_agent_garde_son_nom_a_majuscules(project: Path) -> None:
    card = project / "_grimoire/overrides/agents/Relecteur.md"
    card.parent.mkdir(parents=True, exist_ok=True)
    card.write_text('---\nname: "Relecteur"\ndescription: "d"\n---\n\nCorps.\n', encoding="utf-8")
    assert "Agent retiré : Relecteur." in _run("remove", "Relecteur", str(project))
    assert not card.exists()


@pytest.mark.parametrize("stuck", [FICHE, ".claude/agents/relecteur-seo.md"])
def test_un_retrait_interrompu_se_reprend_avec_la_meme_commande(
    project: Path, monkeypatch: pytest.MonkeyPatch, stuck: str
) -> None:
    _run("add", "relecteur-seo", str(project), "-d", PHRASE)
    real = shutil.move

    def move(source: str, dest: str) -> Any:
        if Path(source) == project / stuck:
            shutil.copy2(source, dest)  # ce que fait shutil.move quand il ne peut pas retirer l'original
            raise PermissionError(13, "Permission denied", source)
        return real(source, dest)

    monkeypatch.setattr(shutil, "move", move)
    refused = _json("remove", "relecteur-seo", str(project), code=1)
    assert refused["ok"] is False and refused["status"] == "unfinished"
    assert stuck in refused["error"] and "relance grimoire remove relecteur-seo" in refused["error"]
    assert (project / stuck).is_file()
    assert not [p for p in (project / "_archive").rglob("*.md") if p.as_posix().endswith(stuck)], "pas de double de ce qui est resté"

    monkeypatch.undo()
    assert _json("remove", "relecteur-seo", str(project))["status"] == "removed"
    assert not (project / FICHE).exists() and not (project / ".claude/agents/relecteur-seo.md").exists()
    assert "relecteur-seo" not in (project / CONCIERGE).read_text(encoding="utf-8")


def test_une_copie_modifiee_a_la_main_est_laissee_et_nommee(project: Path) -> None:
    _run("add", "relecteur-seo", str(project), "-d", PHRASE)
    copy = project / ".claude/agents/relecteur-seo.md"
    copy.write_text(copy.read_text(encoding="utf-8") + "Ma règle.\n", encoding="utf-8")

    said = _run("remove", "relecteur-seo", str(project))
    assert "Agent retiré" in said and "Il reste .claude/agents/relecteur-seo.md, que tu as écrit ou modifié" in said
    assert "Ma règle." in copy.read_text(encoding="utf-8")

    said = _run("add", "relecteur-seo", str(project), "-d", "Une nouvelle phrase")
    assert "Grimoire n'a pas mis à jour .claude/agents/relecteur-seo.md" in said and "Connu de" not in said
    gone = _json("remove", "relecteur-seo", str(project))
    assert gone["left"] == [".claude/agents/relecteur-seo.md"] and gone["hosts"]["ok"] is True


def test_la_note_de_l_archive_ne_se_repete_pas(project: Path) -> None:
    for name in ("un", "deux", "un"):
        _run("add", name, str(project), "-d", PHRASE)
        _run("remove", name, str(project))
    note = next((project / "_archive").rglob("README.md")).read_text(encoding="utf-8")
    assert "fichiers du kit" not in note
    assert [note.count(words) for words in ("# ", "Rien n'est supprimé", "Pour en reprendre un", "Rangés : deux.")] == [1] * 4
    assert note.count("Rangés : un.") == 2, "chaque rangement est noté"


def test_retirer_sa_version_d_un_agent_de_grimoire_rend_celle_de_grimoire(project: Path) -> None:
    delivered = project / ".claude/agents/security-auditor.md"
    before = delivered.read_text(encoding="utf-8")
    mine = project / "_grimoire/overrides/agents/security-auditor.md"
    mine.parent.mkdir(parents=True, exist_ok=True)
    mine.write_text('---\nextends: kit\ndescription: "Le mien"\n---\n', encoding="utf-8")
    from grimoire.tools.agent_creation import deliver_agents

    deliver_agents(project, "security-auditor")
    assert "Le mien" in delivered.read_text(encoding="utf-8")

    assert "reprend la version de Grimoire" in _run("remove", "security-auditor", str(project))
    assert not mine.exists() and delivered.read_text(encoding="utf-8") == before


def test_un_agent_de_l_equipe_et_un_inconnu_sont_refuses(project: Path) -> None:
    assert "vient avec l'équipe d'agents du projet" in _run("remove", "concierge", str(project), code=1)
    assert (project / CONCIERGE).is_file()
    assert "Aucun agent fantome dans ce projet." in _run("remove", "fantome", str(project), code=1)
    assert _json("remove", "fantome", str(project), code=1)["status"] == "not_found"


def test_un_nom_reste_dans_la_configuration_se_retire_aussi(project: Path) -> None:
    config = project / "project-context.yaml"
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace("custom_agents: []", 'custom_agents: ["fantome", "concierge"]'), encoding="utf-8")

    assert "son nom dans project-context.yaml" in _run("remove", "fantome", str(project), "--dry-run")
    assert "fantome" in config.read_text(encoding="utf-8")
    assert "son nom est retiré" in _run("remove", "fantome", str(project))
    assert "n'est plus à garder" in _run("remove", "concierge", str(project))
    assert (project / CONCIERGE).is_file(), "un agent de Grimoire n'est jamais retiré à la main"
    after = config.read_text(encoding="utf-8")
    assert "custom_agents: []" in after
    assert [line for line in text.splitlines() if "#" in line] == [line for line in after.splitlines() if "#" in line]


def test_status_compte_les_agents_de_la_personne(project: Path) -> None:
    from grimoire.core.project import GrimoireProject

    _run("add", "relecteur-seo", str(project), "-d", PHRASE)
    status = GrimoireProject(project).status()
    assert status.custom_agents_count == 1
    assert status.agents_count == len(list((project / "_grimoire/kit/agents").glob("*.md"))) + 1
    assert _json("status", str(project))["agents"]["custom_agents"] == ["relecteur-seo"]
