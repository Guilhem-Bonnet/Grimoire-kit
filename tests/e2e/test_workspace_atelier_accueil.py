"""Atelier : un document où rien n'est écrit s'ouvre sur la conversation ; ses cases vides se montrent sur demande.

``GRIMOIRE_E2E_CAPTURES=<dossier>`` écrit les captures ; sans la variable, elles sont ignorées.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api", reason="playwright absent — harnais e2e ignoré")

from playwright.sync_api import Browser, expect

from grimoire.core.chantiers import new_chantier

from .test_workspace_atelier_assistant import AGENT, APPEAR_MS, _capture, _init, _open, _serve

WELCOME = "[data-role='atelier-accueil']"


@pytest.fixture(scope="module", params=[True, False], ids=["avec-agent", "sans-agent"])
def atelier(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[str, Path]]:
    from grimoire.hosts.acp_hosts import HOST_ENV, KANBAN

    root, _ = _init(tmp_path_factory, f"accueil-{request.param_index}", flag=True)
    log = tmp_path_factory.mktemp("agent") / "log.jsonl"
    env = {"GRIMOIRE_CHAT_AGENT_COMMAND": f"{sys.executable} {AGENT} {log}"} if request.param else {
        HOST_ENV: KANBAN, "GRIMOIRE_CHAT_AGENT_COMMAND": ""}
    for url in _serve(root, tmp_path_factory, env):
        yield url, root


def test_un_document_vide_s_ouvre_sur_la_conversation(browser: Browser, atelier: tuple[str, Path]) -> None:
    url, root = atelier
    slug = new_chantier(root, "Partager mes recettes").slug
    for page in _open(browser, url, f"#atelier?chantier={slug}"):
        welcome = page.locator(WELCOME)
        expect(welcome.get_by_role("heading", name="Partager mes recettes")).to_be_visible(timeout=APPEAR_MS)
        expect(page.get_by_text("Il manque")).to_have_count(0)
        expect(page.locator("[data-role='atelier-barre']")).to_have_count(0)
        _capture(page, "atelier-accueil")

        welcome.get_by_role("button", name="En parler avec l’assistant").click()
        expect(page).to_have_url(re.compile(r"#assistant$"))
        expect(page.get_by_text("On parle de : Partager mes recettes")).to_be_visible(timeout=APPEAR_MS)
        expect(page.locator("textarea").first).to_have_value(re.compile("Partager mes recettes"))


def test_l_accueil_tient_sur_un_telephone(browser: Browser, atelier: tuple[str, Path]) -> None:
    url, root = atelier
    slug = new_chantier(root, "Sur un téléphone").slug
    for page in _open(browser, url, f"#atelier?chantier={slug}", (390, 844)):
        for name in ("En parler avec l’assistant", "Répondre à des questions, sans IA", "Voir le document vide"):
            expect(page.locator(WELCOME).get_by_role("button", name=name)).to_be_in_viewport(ratio=1, timeout=APPEAR_MS)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        _capture(page, "atelier-accueil-telephone")


def test_le_document_vide_se_montre_quand_on_le_demande_et_y_reste(browser: Browser, atelier: tuple[str, Path]) -> None:
    url, root = atelier
    slug = new_chantier(root, "Voir les cases").slug
    for page in _open(browser, url, f"#atelier?chantier={slug}"):
        page.get_by_role("button", name="Voir le document vide").click()
        expect(page.locator("[data-role='atelier-barre']")).to_be_visible(timeout=APPEAR_MS)
        page.reload(wait_until="domcontentloaded")
        expect(page.locator("[data-role='atelier-barre']")).to_be_visible(timeout=APPEAR_MS)


def test_les_questions_sans_ia_commencent_tout_de_suite(browser: Browser, atelier: tuple[str, Path]) -> None:
    url, root = atelier
    slug = new_chantier(root, "Répondre aux questions").slug
    for page in _open(browser, url, f"#atelier?chantier={slug}"):
        page.get_by_role("button", name="Répondre à des questions, sans IA").click()
        panel = page.locator("[data-role='assistant']")
        area = panel.locator("textarea")
        expect(area).to_be_visible(timeout=APPEAR_MS)
        expect(panel.get_by_text("Questions guidées, sans IA")).to_be_visible()
        expect(page.locator("[data-role='document-rail']")).to_be_visible()  # une question à la fois, le document replié
        _capture(page, "atelier-questions")
        area.fill("Mes amis, le dimanche, quand ils cherchent une idée de plat.")
        panel.get_by_role("button", name="Répondre", exact=True).click()
        expect(panel.get_by_role("button", name="Question précédente")).to_be_enabled(timeout=APPEAR_MS)

        # Une réponse est écrite : ce document a quelque chose à montrer, il s'ouvre directement.
        page.evaluate("(h) => { location.hash = h; }", "#atelier")
        page.locator(f"[data-slug='{slug}']").click()
        expect(page.locator("[data-role='atelier-barre']")).to_be_visible(timeout=APPEAR_MS)
        expect(page.locator(WELCOME)).to_have_count(0)
