# ruff: noqa: F811, F401
"""Questions posées à la personne sur la page « Assistant » (#1343 V4), navigateur réel : texte entier, aucune option
d'une question réservée ne part d'un clic.

Le serveur est celui d'ACP4 ; le flux de la conversation est fourni par le test, pour que la question soit exacte.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from playwright.sync_api import Browser, BrowserContext, Page, Route, expect

from .test_workspace_chat_acp4 import pilot_project, pilot_url  # (fixtures de module réutilisées)

LONG = "Faut-il pousser en force ? " + "Détail de la commande. " * 40 + "DERNIÈRE LIGNE DANGEREUSE : tout supprimer."


def _question(reserved: bool) -> dict[str, Any]:
    return {
        "type": "question", "seq": 0, "task_id": "t-1", "question_id": "q-1", "text": LONG, "options": ["Oui", "Non"],
        "recommended": "Non", "kept": "Reste à toi : publication.", "reserved": reserved,
    }


def _open(browser: Browser, url: str, event: dict[str, Any]) -> tuple[Page, BrowserContext, list[dict[str, Any]]]:
    context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
    page = context.new_page()
    sent: list[dict[str, Any]] = []
    events = [{"type": "hello", "state": {"thread": "q", "seq": 0, "busy": False, "running": False}}, event]
    body = "retry: 600000\n\n" + "".join(f"event: chat\ndata: {json.dumps(e)}\n\n" for e in events)

    def chat_send(route: Route) -> None:
        sent.append(json.loads(route.request.post_data or "{}"))
        route.fulfill(content_type="application/json", body=json.dumps({"ok": True, "accepted": True}))

    page.route("**/api/workspace/chat/stream*", lambda r: r.fulfill(content_type="text/event-stream", body=body))
    page.route("**/api/workspace/chat/send*", chat_send)
    page.goto(f"{url}/workspace/index.html#assistant", wait_until="domcontentloaded")
    page.wait_for_selector("body[data-ready='1']", timeout=30_000)
    return page, context, sent


def test_une_longue_question_se_lit_en_entier_et_seul_un_clic_repond(
    browser: Browser, pilot_url: str, pilot_project: tuple[Path, dict[str, str]]
) -> None:
    page, context, sent = _open(browser, pilot_url, _question(False))
    try:
        card = page.locator(".as-ask")
        expect(card.locator("h3")).to_contain_text("DERNIÈRE LIGNE DANGEREUSE", timeout=15_000)
        expect(card.locator("button:disabled")).to_have_count(0)
        page.keyboard.press("Enter")  # la carte a le focus : Entrée ne choisit rien
        page.wait_for_timeout(300)
        assert sent == []
        card.get_by_role("button", name="Non", exact=True).click()
        expect(card.locator("button:disabled").first).to_be_visible()
        assert [(body["text"], body["answer_to"]["question_id"]) for body in sent] == [("Non", "q-1")]
    finally:
        context.close()


def test_une_question_reservee_se_relit_avant_que_la_reponse_parte(
    browser: Browser, pilot_url: str, pilot_project: tuple[Path, dict[str, str]]
) -> None:
    page, context, sent = _open(browser, pilot_url, _question(True))
    try:
        card = page.locator(".as-ask")
        expect(card).to_contain_text("Reste à toi : publication.", timeout=15_000)
        expect(card).to_contain_text("Recommandé : Non")
        card.get_by_role("button", name="Oui", exact=True).click()
        expect(card.get_by_role("heading")).to_have_text("Tu confirmes ta réponse ?")
        expect(card).to_contain_text("DERNIÈRE LIGNE DANGEREUSE")
        card.get_by_role("button", name="Revenir").click()
        assert sent == []
        card.get_by_role("button", name="Oui", exact=True).click()
        card.get_by_role("button", name="Oui, je confirme").click()
        expect(card.locator("button:disabled").first).to_be_visible()
        assert [(body["text"], body["answer_to"]["question_id"]) for body in sent] == [("Oui", "q-1")]
    finally:
        context.close()
