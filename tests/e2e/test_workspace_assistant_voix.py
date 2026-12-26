"""Activer la voix depuis la page « Assistant » : un clic, sans fichier à modifier, et la suite dite quand il manque quelque chose.

Le cockpit et le fil sont les vrais ; ce que le serveur sait de la voix (``voice/config``, ``voice/choice``) est remplacé à sa
porte : aucun moteur vocal, rien ne se télécharge. Captures : ``GRIMOIRE_E2E_CAPTURES=<dossier>``.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, Route, expect

from .test_workspace_assistant import Cockpit, _fresh
from .test_workspace_assistant import cockpit as cockpit  # (fixture réutilisée)
from .test_workspace_chat_acp2 import _capture
from .test_workspace_conversation import FAKE_MIC, FAKE_SPEECH, VOICE_ON, _mic_calls, _mic_closed

WAIT_MS = 15_000
COMMAND = "pipx install --force 'grimoire-kit[ecoute]'"


class Computer:
    """L'ordinateur où tourne Grimoire : ce que la personne a choisi, et ce qui manque pour l'entendre."""

    def __init__(self, missing: str = "") -> None:
        self.chosen: bool | None = None
        self.missing = missing
        self.preparing = False
        self.failure = ""
        self.asked: list[bool] = []

    def config(self) -> dict[str, Any]:
        on = self.chosen is True
        return {
            **VOICE_ON,
            "available": on and not self.missing,
            "mode": "voice" if on else "text",
            "reason": "" if on else "la voix est éteinte",
            "setup": {
                "chosen": self.chosen,
                "missing": self.missing,
                "command": COMMAND if self.missing == "engine" else "",
                "download_mb": 500 if self.missing == "model" else 0,
                "preparing": self.preparing,
                "failure": self.failure,
            },
        }

    def choose(self, on: bool) -> None:
        self.asked.append(on)
        self.chosen = on
        self.failure = ""
        self.preparing = on and self.missing == "model"

    def downloaded(self) -> None:
        self.preparing, self.missing = False, ""

    def answer(self, route: Route) -> None:
        if route.request.method == "POST":
            self.choose(json.loads(route.request.post_data or "{}")["on"])
        route.fulfill(content_type="application/json", body=json.dumps(self.config()))


Opened = Callable[..., tuple[Page, Computer]]


@pytest.fixture
def opened(browser: Browser, cockpit: Cockpit) -> Iterator[Opened]:
    contexts = []

    def opening(missing: str = "", **options: Any) -> tuple[Page, Computer]:
        context = browser.new_context(**{"viewport": {"width": 1440, "height": 900}, "color_scheme": "light", **options})
        contexts.append(context)
        context.add_init_script(FAKE_MIC)
        context.add_init_script(FAKE_SPEECH)
        computer = Computer(missing)
        context.route("**/api/workspace/voice/config*", computer.answer)
        context.route("**/api/workspace/voice/choice*", computer.answer)
        page = context.new_page()
        page.goto(f"{cockpit.url}/workspace/index.html?project=recettes")
        _fresh(page)
        return page, computer

    yield opening
    for context in contexts:
        context.close()


def _speak(page: Page) -> Any:
    return page.locator(".as-talk").get_by_role("button", name="Parler", exact=True)


def _panel(page: Page) -> Any:
    return page.get_by_role("dialog", name="Me parler à voix haute")


def test_parler_active_la_voix_et_ouvre_l_appel_du_meme_clic(opened: Opened) -> None:
    page, computer = opened()

    _speak(page).click()

    expect(page.locator(".as-call-now")).to_have_text("Je t’écoute", timeout=WAIT_MS)
    assert computer.asked == [True]
    expect(_panel(page)).to_be_hidden()


def test_le_modele_se_telecharge_apres_un_accord_qui_dit_son_poids(opened: Opened) -> None:
    page, computer = opened("model")

    _speak(page).click()

    panel = _panel(page)
    expect(panel).to_contain_text("environ 500 Mo, une seule fois")
    assert computer.asked == [], "rien ne se télécharge avant l'accord"
    _capture(page, "voix-1-activer")
    panel.get_by_role("button", name="Activer la voix").click()
    expect(panel).to_contain_text("Je me prépare à t’entendre")
    _capture(page, "voix-2-telechargement")
    computer.downloaded()
    panel.get_by_role("button", name="Parler", exact=True).click(timeout=WAIT_MS)
    expect(page.locator(".as-call-now")).to_have_text("Je t’écoute", timeout=WAIT_MS)
    assert computer.asked == [True]


def test_un_telechargement_rate_se_dit_et_se_relance(opened: Opened) -> None:
    page, computer = opened("model")
    _speak(page).click()
    panel = _panel(page)
    panel.get_by_role("button", name="Activer la voix").click()
    computer.preparing, computer.failure = False, "plus de place sur le disque"

    expect(panel).to_contain_text("plus de place sur le disque", timeout=WAIT_MS)
    panel.get_by_role("button", name="Réessayer").click()

    expect(panel).to_contain_text("Je me prépare")
    assert computer.asked == [True, True]


def test_sans_le_module_la_commande_se_copie(opened: Opened) -> None:
    page, computer = opened("engine", permissions=["clipboard-read", "clipboard-write"])

    _speak(page).click()

    panel = _panel(page)
    expect(panel).to_contain_text(COMMAND)
    _capture(page, "voix-3-module")
    panel.get_by_role("button", name="Copier").click()
    expect(panel).to_contain_text("Copiée")
    assert page.evaluate("() => navigator.clipboard.readText()") == COMMAND
    assert _mic_calls(page) == 0
    computer.missing = ""  # la personne l'a installé
    panel.get_by_role("button", name="C’est installé").click()
    expect(panel.get_by_role("button", name="Parler", exact=True)).to_be_visible()


def test_desactiver_la_voix_retire_parler_et_qui_repond_la_rend(opened: Opened) -> None:
    page, computer = opened()
    page.locator(".as-who").click()
    who = page.get_by_role("dialog", name="Qui répond ?")
    who.get_by_role("button", name="Activer la voix").click()
    expect(who).to_be_hidden()
    panel = _panel(page)
    panel.get_by_role("button", name="Activer la voix").click()

    panel.get_by_role("button", name="Désactiver la voix").click()
    expect(panel.get_by_role("button", name="Activer la voix")).to_be_visible()
    page.keyboard.press("Escape")

    expect(_speak(page)).to_be_hidden()
    _mic_closed(page)
    assert computer.asked == [True, False]
    page.locator(".as-who").click()
    expect(who.get_by_role("button", name="Activer la voix")).to_be_visible()


def test_sur_un_telephone_parler_est_a_portee_de_pouce(opened: Opened) -> None:
    page, _computer = opened("engine", viewport={"width": 390, "height": 844}, color_scheme="dark")
    expect(_speak(page)).to_be_visible()
    _capture(page, "voix-4-telephone")
    _speak(page).click()
    expect(_panel(page)).to_contain_text("sur l’ordinateur où tourne Grimoire")
    box = _panel(page).bounding_box()
    assert box is not None and box["x"] >= 0 and box["x"] + box["width"] <= 390
    _capture(page, "voix-5-telephone-module")
