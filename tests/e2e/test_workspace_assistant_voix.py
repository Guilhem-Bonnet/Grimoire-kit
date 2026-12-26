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
        self.model = "small"  # celui que ce projet demande
        self.preparing = False
        self.failure = ""
        self.asked: list[bool] = []
        self.silent = False
        self.slow = False
        self.waiting: list[Route] = []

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
                "model": self.model if self.missing == "model" else "",
                "from_project": self.missing == "model" and self.model != "small",
                "download_mb": 500 if self.missing == "model" and self.model == "small" else 0,
                "preparing": self.preparing,
                "failure": self.failure,
            },
        }

    def choose(self, on: bool, announced: str) -> str:
        """Le choix de la personne ; rend pourquoi il est refusé, comme le vrai serveur (``stt_service.choose_voice``)."""
        self.asked.append(on)
        wanted = on and bool(announced) and self.missing == "model"
        if wanted and announced != self.model:
            return "ce qu'il faut télécharger a changé. Relis ce qui s'affiche, puis recommence"
        self.chosen = on
        if wanted:
            self.failure, self.preparing = "", True
        return ""

    def downloaded(self) -> None:
        self.preparing, self.missing = False, ""

    def answer(self, route: Route) -> None:
        if self.silent:
            route.abort()
            return
        if self.slow:
            self.waiting.append(route)
            return
        body = json.loads(route.request.post_data or "{}") if route.request.method == "POST" else None
        refused = "" if body is None else self.choose(body["on"], body["model"])
        reply = {"error": refused} if refused else self.config()
        route.fulfill(status=400 if refused else 200, content_type="application/json", body=json.dumps(reply))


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


def test_un_modele_choisi_par_le_projet_se_nomme_et_ne_change_pas_sous_le_clic(opened: Opened) -> None:
    page, computer = opened("model")
    computer.model = "quelqu-un/gros-modele"
    page.reload()
    _fresh(page)
    _speak(page).click()
    panel = _panel(page)
    expect(panel).to_contain_text("« quelqu-un/gros-modele », que demande ce projet")
    _capture(page, "voix-6-modele-du-projet")

    computer.model = "quelqu-un/autre-modele"
    panel.get_by_role("button", name="Activer la voix").click()

    expect(panel).to_contain_text("a changé")
    expect(panel).to_contain_text("« quelqu-un/autre-modele », que demande ce projet")
    assert not computer.preparing, "rien ne se télécharge sous un autre nom que celui affiché"
    panel.get_by_role("button", name="Activer la voix").click()
    expect(panel).to_contain_text("Je me prépare")


def test_un_serveur_qui_ne_repond_plus_ne_fait_pas_oublier_le_telechargement(opened: Opened) -> None:
    page, computer = opened("model")
    _speak(page).click()
    panel = _panel(page)
    panel.get_by_role("button", name="Activer la voix").click()
    expect(panel).to_contain_text("Je me prépare")
    computer.silent = True
    page.wait_for_timeout(3500)  # une lecture ratée au moins : la page redemande toutes les trois secondes
    expect(panel).to_contain_text("Je me prépare")

    computer.silent = False
    computer.downloaded()

    expect(panel.get_by_role("button", name="Parler", exact=True)).to_be_visible(timeout=WAIT_MS)


def test_une_coupure_pendant_un_clic_n_enleve_aucun_bouton(opened: Opened) -> None:
    """Le serveur redémarre à l'instant du clic : il suffit de recliquer."""
    page, computer = opened("engine")
    _speak(page).click()
    panel = _panel(page)
    computer.silent = True
    panel.get_by_role("button", name="C’est installé").click()
    expect(panel).to_contain_text("Ça n’a pas marché")
    expect(_speak(page)).to_be_attached()

    computer.silent, computer.missing = False, ""
    panel.get_by_role("button", name="C’est installé").click()
    expect(panel).to_contain_text("La voix est activée")
    expect(panel).not_to_contain_text("Ça n’a pas marché")

    computer.silent = True
    panel.get_by_role("button", name="Désactiver la voix").click()
    expect(panel).to_contain_text("Ça n’a pas marché")
    computer.silent = False
    panel.get_by_role("button", name="Désactiver la voix").click()
    expect(panel.get_by_role("button", name="Activer la voix")).to_be_visible()


def test_quitter_la_page_avant_la_reponse_n_ouvre_pas_le_micro(opened: Opened) -> None:
    page, computer = opened()
    computer.slow = True
    with page.expect_request("**/voice/choice*"):
        _speak(page).click()
    page.evaluate("() => window.GrimoireWorkspace.goto('piloter')")
    expect(page.locator(".as-talk")).to_have_count(0, timeout=WAIT_MS)

    computer.slow = False
    for route in computer.waiting:
        computer.answer(route)
    page.wait_for_timeout(500)

    assert computer.asked == [True] and _mic_calls(page) == 0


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
    computer.missing = "model"  # la personne l'a installé ; il reste le modèle, que la page annonce avant de le télécharger
    panel.get_by_role("button", name="C’est installé").click()
    expect(panel).to_contain_text("environ 500 Mo, une seule fois")
    assert not computer.preparing
    panel.get_by_role("button", name="Activer la voix").click()
    expect(panel).to_contain_text("Je me prépare")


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
