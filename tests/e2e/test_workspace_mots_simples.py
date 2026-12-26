"""Ce qu'une personne qui découvre Grimoire ne comprenait pas : chaque page dit quoi faire, et ne montre que ce qui sert.

Détails techniques éteints, sauf mention. Un vrai cockpit, un projet avec des tâches à faire, en cours, à vérifier et
bloquée, et un souvenir.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page, expect

from .test_workspace_pages_simples_b import (  # noqa: F401  (fixtures)
    _claude_installe,
    _open,
    _tab,
    cockpit_captures,
    expert,
    page,
)

pytest.importorskip("playwright.sync_api", reason="playwright absent — harnais e2e ignoré")


@pytest.fixture
def phone(browser: Browser) -> Iterator[Page]:
    context = _tab(browser, technical=False, width=390)
    try:
        yield context.new_page()
    finally:
        context.close()


def _choose(page: Page, title: str) -> None:  # noqa: F811
    page.locator(".ex-card").filter(has_text=title).first.click()


def test_la_barre_du_haut_ne_montre_que_ce_qui_sert(page: Page, cockpit_captures: str) -> None:  # noqa: F811
    _open(page, cockpit_captures, "#travail")
    for idle in ("#autopilot-switch", "#autopilot-why", "#top-live"):
        expect(page.locator(idle)).to_be_hidden()
    # Une lecture perdue se dit, même sans les détails.
    page.evaluate("() => { document.getElementById('top-live').dataset.state = 'error'; }")
    expect(page.locator("#top-live")).to_be_visible()


def test_avec_les_details_l_interrupteur_et_le_pouls_sont_la(expert: Page, cockpit_captures: str) -> None:  # noqa: F811
    _open(expert, cockpit_captures, "#travail")
    expect(expert.locator("#autopilot-switch")).to_be_visible()
    expect(expert.locator("#top-live")).to_be_visible()


def test_l_accueil_dit_ou_en_est_le_projet_et_y_mene(page: Page, cockpit_captures: str) -> None:  # noqa: F811
    _open(page, cockpit_captures, "#assistant")
    standing = page.locator("[data-role='standing']")
    expect(standing).to_have_text("Où en est Cuisine du soir : 2 à faire, 1 en cours, 1 bloquée, 1 à vérifier")
    standing.click()
    page.wait_for_function("() => window.GrimoireWorkspace.space === 'travail'")


def test_travail_n_a_qu_un_bouton_pour_ajouter_et_nomme_la_bloquee(page: Page, cockpit_captures: str) -> None:  # noqa: F811
    _open(page, cockpit_captures, "#travail")
    expect(page.locator("[data-role='idea-open']")).to_be_hidden()
    expect(page.get_by_role("button", name="Nouvelle tâche")).to_be_visible()
    blocked = page.locator("[data-role='blocked-count']")
    expect(blocked).to_have_text("Bloquée : Photo du pain")
    assert page.locator(".ex-col[data-group='doing'] .ex-col-title").inner_text().split() == ["En", "cours", "1"], "la bloquée se compte à part"
    blocked.click()
    expect(page.locator("[data-role='blocked-section'] .ex-card")).to_contain_text("Photo du pain")


def test_sans_preuve_la_tache_mene_a_l_assistant_au_lieu_d_un_refus(page: Page, cockpit_captures: str) -> None:  # noqa: F811
    _open(page, cockpit_captures, "#travail")
    _choose(page, "Relire le menu")
    block = page.locator("[data-role='accept-block']")
    expect(block).to_contain_text("Personne n’a encore vérifié ce travail.")
    expect(block.locator("[data-role='accept-open']")).to_have_count(0)
    sent: list[str] = []
    page.on("request", lambda request: sent.append(request.url) if request.method == "POST" else None)
    block.get_by_role("button", name="Demander à l’assistant").click()
    page.wait_for_function("() => window.GrimoireWorkspace.space === 'assistant'")
    # Le message est écrit, la personne le relit : rien n'est parti.
    message = page.locator("textarea:visible")
    expect(message).to_have_value("Vérifie la tâche « Relire le menu » : ce qui est attendu est-il fait ? "
                                  "Dis-le-moi simplement et, si c’est bon, range la preuve pour que je puisse accepter.")
    assert not [url for url in sent if "/chat" in url], sent


def test_une_tache_a_faire_se_confie_a_l_assistant(page: Page, cockpit_captures: str) -> None:  # noqa: F811
    _open(page, cockpit_captures, "#travail")
    _choose(page, "Ajouter une soupe")
    card = page.locator("[data-role='gate-card']")
    expect(card.locator("button:visible")).to_have_text(["Confier à l’assistant"])
    expect(card).not_to_contain_text("aucun passage déclaré", use_inner_text=True)
    card.get_by_role("button", name="Confier à l’assistant").click()
    page.wait_for_function("() => window.GrimoireWorkspace.space === 'assistant'")
    expect(page.locator("textarea:visible")).to_have_value(re.compile(r"^Fais la tâche « Ajouter une soupe »\. Dis-moi d’abord"))
    expect(page.get_by_text("Relis ce message, puis clique sur « Envoyer ».")).to_be_visible()


def test_une_tache_en_cours_n_affiche_pas_de_carte_vide(page: Page, cockpit_captures: str) -> None:  # noqa: F811
    _open(page, cockpit_captures, "#travail")
    _choose(page, "Trier les desserts")
    expect(page.locator("[data-role='gate-card'] button:visible")).to_have_text(["Demander où ça en est"])


def test_a_traiter_compte_et_ne_garde_que_le_geste_utile(page: Page, cockpit_captures: str) -> None:  # noqa: F811
    _open(page, cockpit_captures, "#a-traiter")
    expect(page.locator(".space-sub")).to_have_text("2 choses t’attendent")
    row = page.locator(".at-row").filter(has_text="Relire le menu")
    expect(page.locator(".at-section-head h3")).to_have_text(["À vérifier", "À débloquer"])
    expect(page.locator(".at-tiles")).to_be_hidden()
    expect(row).to_contain_text("Le travail est fini, il reste à vérifier.")
    row.hover()
    expect(row.locator(".row-actions")).to_be_hidden()
    expect(row.get_by_role("link", name="Vérifier")).to_be_visible()
    expect(page.locator(".at-project")).to_have_count(0)


def test_memoire_ne_garde_que_ce_qui_se_comprend(page: Page, cockpit_captures: str) -> None:  # noqa: F811
    _open(page, cockpit_captures, "#memoire")
    entry = page.locator(".kn-res").filter(has_text="On sale la soupe")
    expect(entry.locator(".kn-state")).to_be_hidden()
    expect(entry.locator(".kn-proj")).to_have_count(0)
    entry.click()
    panel = page.locator("#inspector-body")
    expect(panel.locator("dt:visible")).to_have_text(["Décidé le"])
    expect(panel.locator(".kn-actions button:visible")).to_have_text(["Corriger", "Supprimer…"])


def test_depenses_explique_le_jeton(page: Page, cockpit_captures: str) -> None:  # noqa: F811
    _open(page, cockpit_captures, "#depenses")
    expect(page.locator("[data-role='unit']")).to_contain_text("Un jeton est un morceau de mot")
    expect(page.locator(".dp-choices legend")).to_have_text("Choisis une limite, en jetons par jour")


def test_telephone_les_quatre_colonnes_tiennent_et_la_page_se_nomme_une_fois(phone: Page, cockpit_captures: str) -> None:  # noqa: F811
    _open(phone, cockpit_captures, "#travail")
    expect(phone.locator("#breadcrumb")).to_be_hidden()
    tabs = phone.locator(".ex-tabs .ex-tab")
    expect(tabs).to_have_count(4)
    for tab in tabs.all():
        box = tab.bounding_box()
        assert box is not None
        assert box["x"] >= 0
        assert box["x"] + box["width"] <= 390, tab.inner_text()
        assert box["height"] >= 44
    expect(phone.locator(".ex-col-head").first).to_be_hidden()


def test_a_traiter_debloquer_mene_a_un_geste_qui_debloque(page: Page, cockpit_captures: str) -> None:  # noqa: F811
    """En dernier : la tâche bloquée du projet d'essai repart."""
    _open(page, cockpit_captures, "#a-traiter")
    page.locator(".at-row").filter(has_text="Photo du pain").locator(".at-title").click()
    page.locator("#inspector-body").get_by_role("link", name="Voir la tâche").click()
    page.wait_for_function("() => window.GrimoireWorkspace.space === 'travail'")
    card = page.locator("[data-role='gate-card']")
    expect(card.locator("button:visible")).to_have_text(["Envoyer et débloquer", "C’est réglé : débloquer", "En parler à l’assistant"])
    card.get_by_role("button", name="C’est réglé : débloquer").click()
    expect(page.locator(".ex-col[data-group='todo'] .ex-card").filter(has_text="Photo du pain")).to_have_count(1)
    expect(page.locator("[data-role='blocked-count']")).to_have_count(0)
