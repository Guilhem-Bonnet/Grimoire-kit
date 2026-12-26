# ruff: noqa: F811
"""La page Projets en vue « Tous les projets », dans un vrai navigateur.

Le cockpit est ouvert sur « Atelier Nord » (voir ``test_workspace_a_traiter_p32``) ;
le registre porte trois autres projets : « Studio Pixel » (une tâche bloquée),
« Calme » (rien n'y attend) et « Banc d'essai » (dossier disparu).
Le retard de kit de « Studio Pixel » est posé en interceptant ``/api/fleet`` —
aucun projet frais n'est en retard, et c'est la forme de la réponse qu'on
éprouve ici, pas le calcul du retard (``test_project_health``).

Ce que chaque test prouve :

- par défaut, l'essentiel en mots simples : qui attend quelque chose de toi, où
  en est Grimoire, et rien d'autre ;
- un dossier disparu se dit comme tel, ne s'ouvre pas et se retire ;
- avec les détails techniques : chemin, version et écart, sessions, dernier
  signe, commande, segments et recherche ;
- un filtre en service reste visible, même sans les détails techniques ;
- la page reste lisible à 390 px sans défilement horizontal.

Avec ``GRIMOIRE_E2E_CAPTURES=<dossier>``, le dernier test écrit les captures
(clair, 1440x900 en portée « Tous les projets », et 390 px) ; sans la variable
il ne fait rien (il ne se skippe pas : le mode strict de la CI promeut tout
skip en échec).
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from .details_techniques import avec_details_techniques
from .test_workspace_a_traiter_p32 import (  # noqa: F401  (fixture de session partagée)
    CALM,
    HOME_NAME,
    MISSING,
    STUDIO,
    served_inbox,
)

BEHIND = 24


def _late_kit(route) -> None:  # type: ignore[no-untyped-def]
    response = route.fetch()
    payload = response.json()
    for entry in payload["projects"]:
        if entry["name"] == STUDIO and isinstance(entry.get("health"), dict):
            entry["health"]["kit"] = {
                **entry["health"]["kit"],
                "scaffolded": True, "upToDate": False, "behind": BEHIND, "catalogAvailable": True,
                "aligned": "3.62.0",
            }
    route.fulfill(response=response, body=json.dumps(payload))


def _open(page: Page, served: dict[str, str], *, technique: bool = False) -> None:
    if technique:
        avec_details_techniques(page)
    page.route("**/api/fleet*", _late_kit)
    page.goto(f"{served['url']}/workspace/index.html?scope=all#flotte", wait_until="domcontentloaded")
    page.wait_for_selector("body[data-ready='1']", timeout=30_000)
    page.wait_for_function("() => window.GrimoireWorkspace.space === 'flotte'")
    page.wait_for_selector(".pl-fleet .tbl tbody tr", timeout=30_000)


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    context = browser.new_context(viewport={"width": 1440, "height": 900}, color_scheme="light", reduced_motion="reduce")
    shot = context.new_page()
    try:
        yield shot
    finally:
        context.close()


def _row(page: Page, name: str) -> Locator:
    return page.locator(".pl-fleet .tbl tbody tr", has=page.locator(".pl-name", has_text=name))


def _names(page: Page) -> list[str]:
    return page.locator(".pl-fleet .tbl tbody tr .pl-name").all_inner_texts()


def _settled_names(page: Page, expected: list[str]) -> list[str]:
    """Attend que la table affiche exactement ``expected`` (ordre libre), puis la relit.

    Un segment ou le filtre texte redessine la table après le clic ; la lire tout
    de suite voit parfois l'état d'avant (CI chargée). On attend l'état observable.
    """
    page.wait_for_function(
        """(want) => {
            const got = [...document.querySelectorAll('.pl-fleet .tbl tbody tr .pl-name')]
                .map((e) => e.textContent.trim()).sort();
            return JSON.stringify(got) === JSON.stringify([...want].sort());
        }""",
        arg=expected,
        timeout=30_000,
    )
    return _names(page)


def test_l_essentiel_en_mots_simples(page: Page, served_inbox: dict[str, str]) -> None:
    _open(page, served_inbox)
    title = page.locator(".pl-fleet .space-title")
    assert title.inner_text() == "Projets"
    assert title.evaluate("e => getComputedStyle(e).fontSize") == "32px"
    # Atelier Nord, Studio Pixel et le dossier disparu.
    expect(page.locator(".pl-fleet .space-sub")).to_have_text("4 projets. 3 attendent quelque chose de toi.", use_inner_text=True)
    expect(page.get_by_role("button", name="Nouveau projet")).to_be_visible()

    heads = [head for head in page.locator(".pl-fleet .tbl thead th").all() if head.is_visible()]
    assert [head.inner_text().strip() for head in heads] == ["Projet", "À faire de ton côté", "Grimoire", ""]
    assert sorted(_names(page)) == sorted([HOME_NAME, STUDIO, CALM, MISSING])
    for technique in (".pl-refresh", ".pl-formula", ".pl-viewseg", ".pl-filterbar"):
        expect(page.locator(f".pl-fleet {technique}")).to_be_hidden()

    home = _row(page, HOME_NAME)
    expect(home.locator(".pl-path")).to_be_hidden()
    badges = home.locator("td").nth(1).locator(".badge").all_inner_texts()
    assert any("tâche bloquée" in b for b in badges)
    assert any("proposition" in b for b in badges)
    assert any("question" in b for b in badges)
    assert home.locator(".pl-open use").get_attribute("href").startswith("icons.svg#"), "aucun emoji : un symbole du sprite"
    home.hover()
    home.locator("[data-role='row-more']").click()
    expect(home.locator(".more-item", has_text=f"Voir le Travail de {HOME_NAME}")).to_be_visible()
    page.keyboard.press("Escape")
    assert _row(page, STUDIO).locator("td").nth(2).inner_text().strip() == "mise à jour disponible"
    assert _row(page, CALM).locator("td").nth(1).inner_text().strip() == "rien"
    assert _row(page, CALM).locator("td").nth(2).inner_text().strip() == "à jour"


def test_un_dossier_disparu_ne_s_ouvre_pas_et_se_retire(page: Page, served_inbox: dict[str, str]) -> None:
    _open(page, served_inbox)
    missing = _row(page, MISSING)
    expect(missing).to_contain_text("dossier introuvable")
    expect(missing.locator(".pl-path")).to_be_visible()  # où il était : le seul moyen de le retrouver
    expect(missing.locator(".pl-open")).to_have_count(0)
    expect(missing).to_contain_text("Déplacé ou supprimé. Le retirer de la liste n’efface rien.")
    missing.locator(".pl-name").click()
    assert "scope=all" in page.url, "rien à ouvrir"
    # Le retrait ne s'annule pas (le dossier n'est plus là) : il mène à la confirmation, qu'on n'accepte pas ici.
    missing.get_by_role("button", name="Retirer de la liste").click()
    expect(page.locator("[data-role='registry-remove-confirm']")).to_contain_text(MISSING)
    # Au retour, la liste est relue : elle ne montre pas un projet qu'on vient de retirer.
    with page.expect_request("**/api/fleet*"):
        page.evaluate("() => { location.hash = '#flotte'; }")


def test_on_revient_a_la_liste_depuis_gerer_les_projets(page: Page, served_inbox: dict[str, str]) -> None:
    _open(page, served_inbox)
    tabs = page.locator("#section-tabs")
    for back in (lambda: tabs.get_by_role("tab", name="Vue d'ensemble").click(), page.go_back):
        tabs.get_by_role("tab", name="Gérer les projets").click()
        expect(page.locator("[data-role='registry-open-add']")).to_be_visible()
        back()
        expect(page.locator(".pl-fleet")).to_be_visible()


def test_une_tache_se_cree_ailleurs_quand_le_projet_filtre_a_disparu(page: Page, served_inbox: dict[str, str]) -> None:
    page.goto(f"{served_inbox['url']}/workspace/index.html?scope=all#travail", wait_until="domcontentloaded")
    page.wait_for_selector("body[data-ready='1']", timeout=30_000)
    where = page.locator("[data-role='new-task-project']")
    for name, chosen in ((MISSING, "Choisis un projet"), (STUDIO, STUDIO)):
        page.locator("select[data-role='project']").select_option(label=name)
        if not where.count():
            page.locator("[data-role='new-task']").click()
        expect(where.locator("option:checked")).to_have_text(chosen)
        options = where.locator("option").all_inner_texts()
        assert HOME_NAME in options and MISSING not in options


def test_les_details_techniques_ajoutent_chemin_version_sessions_et_dernier_signe(page: Page, served_inbox: dict[str, str]) -> None:
    _open(page, served_inbox, technique=True)
    heads = page.locator(".pl-fleet .tbl thead th").all_inner_texts()
    assert [h.strip() for h in heads[:5]] == ["Projet", "À faire de ton côté", "Grimoire", "Sessions", "Dernier signe"]
    assert _row(page, HOME_NAME).locator(".pl-path").inner_text().endswith(HOME_NAME)
    kit = _row(page, STUDIO).locator("td").nth(2).inner_text()
    assert "3.62.0" in kit and f"{BEHIND} fichiers d’écart" in kit
    assert page.locator(".pl-fleet .pl-formula").inner_text().replace("\n", "").strip() == "›grimoire cockpit list"
    expect(page.get_by_role("button", name="Rafraîchir les projets")).to_be_visible()


def test_les_segments_et_la_recherche_reduisent_la_table(page: Page, served_inbox: dict[str, str]) -> None:
    _open(page, served_inbox, technique=True)
    seg = page.locator(".pl-fleet .pl-filterbar .seg")
    assert [b.get_attribute("aria-pressed") for b in seg.locator("button").all()] == ["true", "false", "false"]

    seg.get_by_role("button", name="Mise à jour disponible").click()
    assert _settled_names(page, [STUDIO]) == [STUDIO]
    seg.get_by_role("button", name="À faire de ton côté").click()
    assert sorted(_settled_names(page, [HOME_NAME, STUDIO, MISSING])) == sorted([HOME_NAME, STUDIO, MISSING])
    seg.get_by_role("button", name="Tous").click()
    assert len(_settled_names(page, [HOME_NAME, STUDIO, CALM, MISSING])) == 4

    page.get_by_label("Chercher un projet").fill("calme")
    assert _settled_names(page, [CALM]) == [CALM]
    # Sans les détails techniques, la recherche en cours reste là : une liste raccourcie doit pouvoir s'expliquer.
    page.evaluate("() => { document.documentElement.dataset.technical = 'off'; }")
    expect(page.locator(".pl-fleet .pl-filterbar")).to_be_visible()
    page.get_by_label("Chercher un projet").fill("zzz-introuvable")
    page.wait_for_selector(".pl-none", state="visible", timeout=30_000)
    page.wait_for_selector(".pl-fleet .tbl-wrap", state="hidden", timeout=30_000)
    page.get_by_label("Chercher un projet").fill("")
    expect(page.locator(".pl-fleet .pl-filterbar")).to_be_hidden()


def test_ouvrir_une_ligne_change_la_portee_vers_le_projet(page: Page, served_inbox: dict[str, str]) -> None:
    _open(page, served_inbox)
    page.get_by_role("button", name=f"Ouvrir {STUDIO}").click()
    # « Ouvrir » recharge la page entière (``location.assign``) : on attend la
    # navigation (``commit``), pas son événement ``load``, puis l'état prêt de la coque.
    page.wait_for_url(lambda url: f"project={served_inbox['studio']}" in url, wait_until="commit", timeout=30_000)
    page.wait_for_selector("body[data-ready='1']", timeout=60_000)
    page.wait_for_function("() => window.GrimoireWorkspace.scope.project !== null")


def test_pas_de_selection_multiple_ni_d_action_groupee(page: Page, served_inbox: dict[str, str]) -> None:
    """Ni l'aperçu groupé ni « Masquer » n'existent : la maquette les montre, la page non."""
    _open(page, served_inbox)
    assert page.locator(".pl-fleet input[type='checkbox']").count() == 0
    text = page.locator("#canvas").inner_text()
    assert "Retirer du registre" not in text
    assert "Aperçu groupé" not in text


@pytest.mark.parametrize("technique", [False, True], ids=["simple", "technique"])
@pytest.mark.parametrize("doigt", [False, True], ids=["souris", "doigt"])
def test_les_boutons_de_la_ligne_ne_sont_pas_coupes_par_le_bord(
    browser: Browser, served_inbox: dict[str, str], doigt: bool, technique: bool
) -> None:
    context = browser.new_context(viewport={"width": 1280, "height": 800}, reduced_motion="reduce", has_touch=doigt, is_mobile=doigt)
    page = context.new_page()
    try:
        _open(page, served_inbox, technique=technique)
        bord = page.locator(".pl-fleet .tbl-wrap").bounding_box()
        boutons = [b for b in page.locator(".pl-fleet .pl-open-cell button").all() if b.is_visible()]
        assert bord and len(boutons) > 4
        directs = page.locator(".pl-fleet .pl-open-cell .row-act").first
        assert directs.is_visible() is (technique and not doigt), "sinon, le menu « … » nomme seul les actions"
        assert page.locator(".pl-fleet .tbl thead th").first.bounding_box()["width"] >= 150, "le nom du projet garde sa place"
        for bouton in boutons:
            box = bouton.bounding_box()
            assert box and box["x"] + box["width"] <= bord["x"] + bord["width"] - 8, bouton.get_attribute("aria-label")
    finally:
        context.close()


def test_a_390_px_la_flotte_tient_sans_defilement_horizontal(browser: Browser, served_inbox: dict[str, str]) -> None:
    context = browser.new_context(viewport={"width": 390, "height": 844}, reduced_motion="reduce")
    mobile = context.new_page()
    try:
        mobile.route("**/api/fleet*", _late_kit)
        mobile.goto(f"{served_inbox['url']}/workspace/index.html?scope=all#flotte", wait_until="domcontentloaded")
        mobile.wait_for_selector("body[data-ready='1']", timeout=30_000)
        mobile.wait_for_selector(".pl-fleet .pl-card", timeout=30_000)
        assert mobile.locator(".pl-fleet .pl-card").count() == 4
        assert mobile.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        # Les actions, cachées tant qu'on ne survole pas, sont à côté du nom : aucun vide en bas de la carte.
        card = mobile.locator(".pl-fleet .pl-card", has=mobile.locator(".pl-name", has_text=HOME_NAME))
        name, actions = card.locator(".pl-name").bounding_box(), card.locator(".row-actions").bounding_box()
        assert name and actions and abs((name["y"] + name["height"] / 2) - (actions["y"] + actions["height"] / 2)) < 8
    finally:
        context.close()


@pytest.mark.parametrize("page_", ["modeles", "blueprints"])
def test_a_390_px_la_question_du_projet_ne_colle_pas_au_bord(browser: Browser, served_inbox: dict[str, str], page_: str) -> None:
    context = browser.new_context(viewport={"width": 390, "height": 844}, reduced_motion="reduce")
    mobile = context.new_page()
    try:
        mobile.goto(f"{served_inbox['url']}/workspace/index.html?scope=all#{page_}", wait_until="domcontentloaded")
        question = mobile.locator("[data-role='project-question']")
        question.wait_for(timeout=30_000)
        box = question.bounding_box()
        assert box and box["x"] >= 12 and box["x"] + box["width"] <= 390 - 12
    finally:
        context.close()


def test_captures_de_relecture(browser: Browser, served_inbox: dict[str, str]) -> None:
    target = os.environ.get("GRIMOIRE_E2E_CAPTURES")
    if not target:
        return
    out = Path(target)
    out.mkdir(parents=True, exist_ok=True)
    for name, size in (("p65-flotte-tous-clair", (1440, 900)), ("p65-flotte-mobile", (390, 844))):
        context = browser.new_context(viewport={"width": size[0], "height": size[1]}, color_scheme="light", reduced_motion="reduce")
        shot = context.new_page()
        try:
            shot.route("**/api/fleet*", _late_kit)
            shot.goto(f"{served_inbox['url']}/workspace/index.html?scope=all#flotte", wait_until="domcontentloaded")
            shot.wait_for_selector("body[data-ready='1']", timeout=30_000)
            shot.evaluate("() => document.querySelector(`#st-theme [data-theme-pref='light']`).click()")
            shot.wait_for_selector(".pl-fleet .pl-badges", state="attached", timeout=30_000)
            shot.screenshot(path=str(out / f"{name}.png"), full_page=False)
        finally:
            context.close()
    assert len(list(out.glob("p65-flotte-*.png"))) == 2
