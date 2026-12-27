"""Des pages simples : Projets, Mémoire, Modèles, Assistant répondent chacune à une question, en mots courants.

Réglage « détails techniques » éteint, le détail ne se voit pas ; allumé, il est là. Un vrai cockpit, un projet avec des
tâches, et pour les Modèles le faux Ollama du harnais. Captures : ``GRIMOIRE_E2E_CAPTURES=<dossier>``.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from grimoire.missions.service import TaskService
from grimoire.providers import direct_use_settings as ds

from .test_workspace_assistant import FAKE_CLAUDE
from .test_workspace_cockpit_simple import _serve
from .test_workspace_modeles_autorises import _key, served_models  # noqa: F401  (fixture)

pytest.importorskip("playwright.sync_api", reason="playwright absent — harnais e2e ignoré")

SETTING = "grimoire.workspace.technical-details"
CAPTURES = os.environ.get("GRIMOIRE_E2E_CAPTURES")


@pytest.fixture(scope="module", autouse=True)
def _claude_installe(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """Un faux ``claude`` dans le ``PATH`` : sans assistant installé, la page Assistant dit autre chose."""
    programs = tmp_path_factory.mktemp("programmes")
    claude = programs / "claude"
    claude.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_CLAUDE}" "$@"\n', encoding="utf-8")
    claude.chmod(0o755)
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("PATH", str(programs), prepend=os.pathsep)
        patch.setenv("FAKE_CLAUDE_LOG", str(programs / "claude.jsonl"))
        yield


@pytest.fixture(scope="module")
def cockpit(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    yield from _serve(tmp_path_factory, "pages-b", atelier=False)


@pytest.fixture(scope="module")
def cockpit_taches(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """Un projet avec une tâche à faire et une en cours."""
    for url in _serve(tmp_path_factory, "pages-b-taches", atelier=False):
        root = _served_root(tmp_path_factory, "pages-b-taches")
        for title in ("Ajouter une recette de soupe", "Corriger la liste de courses"):
            _cli(root, "task", "add", title, "--acceptance", "La liste est relue")
        yield url


#: Ce que fait l'assistant à qui l'on dit « retiens que… », puis trois copies de tâches comme la mémoire en garde.
RETENIR = """
from pathlib import Path
from grimoire.core.config import GrimoireConfig
from grimoire.mcp.server import grimoire_memory_store
from grimoire.memory.manager import MemoryManager
root = Path.cwd()
grimoire_memory_store("Le client préfère le bleu.", project_path=str(root))
memory = MemoryManager.from_config(GrimoireConfig.from_yaml(root / "project-context.yaml"), project_root=root)
for n in range(3):
    memory.store(f"Tâche copiée {n}", metadata={"projection_group": "task_memory", "source_kind": "projection"})
"""


@pytest.fixture(scope="module")
def cockpit_retenu(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """Un projet où l'on a demandé à l'assistant de retenir quelque chose."""
    for url in _serve(tmp_path_factory, "pages-b-retenu", atelier=False):
        root = _served_root(tmp_path_factory, "pages-b-retenu")
        env = dict(os.environ, GRIMOIRE_NO_COCKPIT="1", NO_COLOR="1")
        subprocess.run([sys.executable, "-c", RETENIR], cwd=str(root), env=env, check=True, capture_output=True, timeout=120)
        yield url


@pytest.fixture(scope="module")
def cockpit_captures(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """Pour les captures : des tâches à faire, en cours, à vérifier et bloquée, et un souvenir."""
    for url in _serve(tmp_path_factory, "pages-b-captures", atelier=False):
        root = _served_root(tmp_path_factory, "pages-b-captures")
        titles = ("Ajouter une soupe", "Corriger les courses", "Trier les desserts", "Relire le menu", "Photo du pain")
        attendus = ("Une recette pour quatre", "La liste est juste", "Les desserts sont par saison", "Chaque plat a son prix", "La photo est en ligne")
        for title, attendu in zip(titles, attendus, strict=True):
            _cli(root, "task", "add", title, "--acceptance", attendu)
        ids = {task.title: task.id for task in TaskService(root).list_tasks()}
        for title in titles[2:4]:
            _cli(root, "task", "move", ids[title], "--to", "ready")
            _cli(root, "task", "claim", ids[title])
            _cli(root, "task", "move", ids[title], "--to", "running")
        _cli(root, "task", "move", ids[titles[3]], "--to", "needs_verification")
        _cli(root, "task", "move", ids[titles[4]], "--to", "ready")
        _cli(root, "task", "block", ids[titles[4]], "--reason", "Il manque la photo")
        _cli(root, "memory", "remember", "On sale la soupe à la fin.", "--type", "decisions", "--agent", "assistant")
        yield url


def _served_root(tmp_path_factory: pytest.TempPathFactory, name: str) -> Path:
    """Le projet que `_serve` vient de créer : un autre fichier de tests peut en avoir fait un du même nom avant."""
    return max(tmp_path_factory.getbasetemp().glob(f"{name}[0-9]*/Cuisine du soir"), key=lambda found: found.stat().st_mtime_ns)


def _cli(root: Path, *args: str) -> None:
    env = dict(os.environ, GRIMOIRE_NO_COCKPIT="1", NO_COLOR="1")
    subprocess.run([sys.executable, "-m", "grimoire", *args], cwd=str(root), env=env, check=True, capture_output=True, timeout=120)


def _tab(browser: Browser, technical: bool, width: int = 1440, scheme: str = "light"):  # type: ignore[no-untyped-def]
    context = browser.new_context(viewport={"width": width, "height": 900}, reduced_motion="reduce", color_scheme=scheme)
    if technical:
        context.add_init_script(f"localStorage.setItem('{SETTING}', 'on')")
    return context


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    context = _tab(browser, technical=False)
    try:
        yield context.new_page()
    finally:
        context.close()


@pytest.fixture
def expert(browser: Browser) -> Iterator[Page]:
    context = _tab(browser, technical=True)
    try:
        yield context.new_page()
    finally:
        context.close()


def _open(page: Page, url: str, hash_: str) -> None:
    page.goto("about:blank")
    page.goto(f"{url}/workspace/index.html{hash_}", wait_until="domcontentloaded")
    page.wait_for_selector("body[data-ready='1']", timeout=30_000)


# ── Projets ──────────────────────────────────────────────────────────────────


def test_projets_dit_en_une_phrase_si_tout_va_bien(page: Page, cockpit: str) -> None:
    _open(page, cockpit, "#flotte")
    expect(page.locator(".pl-etat")).to_have_text("Tout va bien. Rien ne se lance tout seul : Grimoire attend tes demandes.")
    expect(page.locator(".pl-apercu")).to_contain_text("Aucune tâche pour l’instant.")
    expect(page.locator(".pl-apercu")).to_contain_text("Grimoire est à jour.")
    for hidden in (".kpi", ".cp-panel", "#canvas [data-gesture='drain']", "#canvas [data-gesture='hold']", "#canvas [data-gesture='trip']", "#panel-inspector"):
        expect(page.locator(hidden)).to_be_hidden()
    expect(page.get_by_role("heading", name="Agents")).to_be_hidden()
    expect(page.get_by_role("heading", name="Propositions")).to_have_count(0)


def test_projets_avec_les_details_rien_ne_manque(expert: Page, cockpit: str) -> None:
    _open(expert, cockpit, "#flotte")
    for shown in (".pl-etat", ".kpi", ".cp-panel", "#canvas [data-gesture='hold']", "#canvas [data-gesture='trip']", "#panel-inspector"):
        expect(expert.locator(shown)).to_be_visible()
    expect(expert.get_by_role("heading", name="Agents")).to_be_visible()


def test_projets_les_taches_menent_a_travail(page: Page, cockpit_taches: str) -> None:
    _open(page, cockpit_taches, "#flotte")
    link = page.locator(".pl-taches")
    expect(link).to_have_text("2 à faire")
    link.click()
    page.wait_for_function("() => window.GrimoireWorkspace.space === 'travail'")


def test_projets_tout_arreter_se_montre_quand_quelque_chose_tourne(page: Page, cockpit_captures: str) -> None:
    _open(page, cockpit_captures, "#flotte")
    expect(page.locator("#canvas [data-gesture='hold']")).to_be_visible()
    expect(page.locator("#canvas [data-gesture='trip']")).to_be_hidden()


# ── Mémoire ──────────────────────────────────────────────────────────────────


def test_memoire_vide_dit_quoi_faire_et_range_le_reste(page: Page, cockpit: str) -> None:
    _open(page, cockpit, "#savoir")
    expect(page.locator(".kn-main")).to_contain_text("Ce que Grimoire retient de ce projet : décisions, pièges, habitudes.")
    expect(page.locator(".kn-card")).to_contain_text("Grimoire n’a encore rien retenu ici.")
    expect(page.locator(".kn-summary > :not(.sr-only)")).to_have_count(0)
    expect(page.locator(".kn-filters")).to_be_hidden()
    toggle = page.get_by_role("button", name="Filtrer")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    page.get_by_role("checkbox", name="Inclure les décisions remplacées").check()
    expect(page.get_by_role("button", name="Filtrer (1)")).to_be_visible()
    expect(page.locator("#section-tabs [role='tab']:visible")).to_have_text(["Recherche"])
    advanced = page.get_by_role("button", name="Avancé")
    advanced.click()
    expect(page.locator("#section-tabs [role='tab']:visible")).to_have_text(["Recherche", "Santé", "Rappel", "Carte 3D", "Journal"])
    advanced.click()
    page.locator("#canvas [data-empty-action]", has_text="Parler à l’assistant").click()
    page.wait_for_function("() => window.GrimoireWorkspace.space === 'assistant'")


def test_memoire_compte_des_souvenirs(page: Page, cockpit_taches: str, tmp_path_factory: pytest.TempPathFactory) -> None:
    root = _served_root(tmp_path_factory, "pages-b-taches")
    _cli(root, "memory", "remember", "On sale la soupe à la fin, jamais au début.", "--type", "decisions", "--agent", "assistant")
    _open(page, cockpit_taches, "#savoir")
    expect(page.locator(".kn-summary")).to_contain_text("1 souvenir")
    for detail in page.locator(".kn-summary .tech-only").all():
        expect(detail).to_be_hidden()
    expect(page.locator(".kn-path").first).to_be_hidden()
    page.locator(".kn-res").first.click()
    for label in ("Fraîcheur", "Nature", "Par", "Source", "Projet"):
        expect(page.locator("#inspector-body dt", has_text=label)).to_be_hidden()


def test_memoire_montre_ce_qu_on_a_demande_de_retenir(page: Page, cockpit_retenu: str) -> None:
    """L'outil de l'assistant écrit sans type : la page cachait ce souvenir derrière un filtre que personne n'avait posé."""
    _open(page, cockpit_retenu, "#savoir")
    expect(page.locator(".kn-res")).to_have_count(1)
    expect(page.locator(".kn-res")).to_contain_text("Le client préfère le bleu.")
    expect(page.locator(".kn-res .badge")).to_have_text("Note")
    shown = page.locator(".kn-main").inner_text()
    assert "masqué" not in shown, shown  # les copies de tâches sont rangées à part, sans le dire comme une perte
    page.get_by_role("button", name="Filtrer").click()
    page.locator(".kn-filters fieldset").first.locator("label", has_text="Note").locator("input").uncheck()
    expect(page.locator(".kn-summary")).to_contain_text("masqués par les filtres")


# ── Modèles ──────────────────────────────────────────────────────────────────


def test_modeles_simples_autoriser_autorise_vraiment(page: Page, served_models: tuple[str, Path]) -> None:  # noqa: F811
    url, root = served_models
    ds.settings_path(root).unlink(missing_ok=True)
    _open(page, url, "#configuration")
    expect(page.locator("[data-role='assistant']")).to_contain_text("assistant")
    local = page.locator("[data-role='locals']")
    expect(local).to_contain_text("Rien à payer, et rien ne sort de ta machine.")
    expect(local).not_to_contain_text("fake-strong")
    for hidden in ("[data-role='detected']", "[data-role='usages']", "[data-role='verify-remote']"):
        expect(page.locator(hidden)).to_be_hidden()
    expect(page.get_by_role("button", name="Actualiser")).to_be_visible()

    page.get_by_role("button", name="Autoriser mistral:7b").click()
    dialog = page.locator("dialog.pi-dialog")
    expect(dialog).to_contain_text("conversation (cadrage), brainstorm, rédaction, autres usages")
    dialog.locator("input[type='password']").fill(_key())
    dialog.get_by_role("button", name="Autoriser").click()
    expect(page.get_by_role("button", name="Retirer mistral:7b")).to_be_visible()
    stored = ds.read_settings(root).allowed
    assert all([a.key for a in stored[usage]] == ["ollama:mistral:7b"] for usage in ds.USAGES)


def test_modeles_changer_ouvre_le_choix_de_l_assistant(page: Page, served_models: tuple[str, Path]) -> None:  # noqa: F811
    _open(page, served_models[0], "#configuration")
    page.locator("[data-role='assistant']").get_by_role("button", name="Changer d’assistant ou de modèle").click()
    expect(page.get_by_role("dialog", name="Qui répond ?")).to_be_visible()


def test_modeles_avec_les_details_le_registre_est_la(expert: Page, served_models: tuple[str, Path]) -> None:  # noqa: F811
    _open(expert, served_models[0], "#configuration")
    for shown in ("[data-role='detected']", "[data-role='usages']", "[data-role='verify-remote']", "[data-role='locals']"):
        expect(expert.locator(shown)).to_be_visible()


# ── Assistant ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("tokens", "said"), [(12400, "Aujourd’hui : 12\u202f400 jetons."), (0, None)])
def test_assistant_dit_ce_que_la_journee_a_coute(page: Page, cockpit: str, tokens: int, said: str | None) -> None:
    calls: list[str] = []

    def spent(route) -> None:  # type: ignore[no-untyped-def]
        calls.append(route.request.url)
        route.fulfill(json={"tokens": {"total": tokens}})

    page.route("**/api/workspace/depenses*", spent)
    _open(page, cockpit, "#assistant")
    foot = page.locator(".as-foot")
    expect(foot).to_contain_text("Je ne démarre que quand tu m’écris")
    if said:
        expect(foot).to_contain_text(said)
        foot.get_by_role("button", name="Voir les dépenses").click()
        page.wait_for_function("() => location.hash.includes('depenses')")
    else:
        expect(foot).not_to_contain_text("jetons")
        page.wait_for_timeout(1500)
        assert len(calls) == 1, "lu une fois à l'arrivée, jamais en boucle"


def test_assistant_sans_chiffre_si_la_lecture_echoue(page: Page, cockpit: str) -> None:
    page.route("**/api/workspace/depenses*", lambda route: route.fulfill(status=500, body="non"))
    _open(page, cockpit, "#assistant")
    expect(page.locator(".as-foot")).to_contain_text("Je ne démarre que quand tu m’écris")
    expect(page.locator(".as-foot")).not_to_contain_text("jetons")


# ── Captures ─────────────────────────────────────────────────────────────────


if CAPTURES:  # un outil de relecture, pas un test : sans la variable, rien à jouer (un saut serait un échec en CI)

    @pytest.mark.parametrize(("scheme", "width"), [("light", 1440), ("dark", 1440), ("light", 390)])
    @pytest.mark.parametrize("technical", [False, True])
    def test_captures(browser: Browser, cockpit_captures: str, served_models: tuple[str, Path], scheme: str, width: int, technical: bool) -> None:
        out = Path(CAPTURES)
        out.mkdir(parents=True, exist_ok=True)
        name = f"{'tel' if width < 500 else {'light': 'clair', 'dark': 'sombre'}[scheme]}-{'details' if technical else 'simple'}"
        context = _tab(browser, technical, width, scheme)
        try:
            tab = context.new_page()
            for label, url, hash_, ready in (
                ("projets", cockpit_captures, "#flotte", ".pl-etat"),
                ("memoire", cockpit_captures, "#savoir", ".kn-res, .kn-card .empty"),
                ("modeles", served_models[0], "#configuration", "[data-role='locals'] .ma-row"),
                ("assistant", cockpit_captures, "#assistant", ".as-foot span"),
            ):
                _open(tab, url, hash_)
                tab.wait_for_selector(ready, timeout=30_000)
                tab.wait_for_timeout(900)
                tab.screenshot(path=str(out / f"{name}-{label}.png"))
        finally:
            context.close()
