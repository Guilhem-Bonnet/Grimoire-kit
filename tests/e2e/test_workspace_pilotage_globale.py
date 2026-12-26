"""Piloter depuis la vue « Tous les projets » : le pilote d'un projet nommé, et le chat avec une cible choisie.

Un cockpit dédié sert deux projets enrôlés ; le mandat de ``projet-beta`` est accordé, celui d'``projet-alpha`` non. En
portée globale, sans changer de projet : chaque ligne dit son pilote et son mandat, le pilote de beta s'allume derrière
la clé de contrôle (alpha n'est pas touché), et le chat n'écrit à personne tant que la cible n'est pas choisie. Le chat
parle à un faux agent ACP (``tests/fixtures/acp/chat_agent.py``), pas à un banc payant.

Captures : ``GRIMOIRE_E2E_CAPTURES=<dossier>`` les écrit ; absent, rien n'est capturé.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from grimoire.core.chantiers import new_chantier
from grimoire.missions import mandate as md
from grimoire.missions.autopilot import AutopilotStore
from grimoire.missions.mandate import MandateRequest, MandateStore
from grimoire.missions.schemas import ORIGIN_HUMAN
from grimoire.tools import workspace_atelier

from .conftest import open_scope_all

AGENT = Path(__file__).resolve().parents[1] / "fixtures" / "acp" / "chat_agent.py"
FLEET = "[data-panel='pilotage-flotte']"


def _key() -> str:
    md.ensure_control_key()
    return md.control_key_path().read_text(encoding="utf-8").strip()


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_ready(port: int, deadline: float) -> None:
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=2) as resp:
                if resp.status == 200:
                    return
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
            time.sleep(0.2)
    raise TimeoutError(f"`grimoire cockpit serve` n'a pas répondu sur :{port}")


def _capture(page: Page, name: str) -> None:
    target = os.environ.get("GRIMOIRE_E2E_CAPTURES")
    if not target:
        return
    folder = Path(target)
    folder.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(folder / f"{name}.png"), full_page=False)


@pytest.fixture
def served_globale(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, object]]:
    roots = {
        "alpha": tmp_path_factory.mktemp("globale-a") / "projet-alpha",
        "beta": tmp_path_factory.mktemp("globale-b") / "projet-beta",
    }
    for root in roots.values():
        root.mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=str(root), check=False, capture_output=True)
    resolved = {k: v.resolve() for k, v in roots.items()}
    cockpit_home = tmp_path_factory.mktemp("cockpit-home-globale")
    registry = [{"name": r.name, "slug": r.name, "path": str(r)} for r in resolved.values()]
    (cockpit_home / "registry.json").write_text(json.dumps(registry, indent=2) + "\n", encoding="utf-8")
    # Échec fermé : le mandat et le pilote de test ne s'écrivent jamais sous le HOME réel de la personne.
    assert Path.home().resolve().is_relative_to(tmp_path_factory.getbasetemp().resolve().parent), (
        "HOME n'est pas isolé sous le dossier temporaire des tests : rien n'est accordé"
    )
    request = MandateRequest.build(("answer", "resume"), ("implementation",), 10, "+1d")
    MandateStore(resolved["beta"]).grant(request, origin=ORIGIN_HUMAN, via="test")
    agent_log = tmp_path_factory.mktemp("agent-log") / "agent.jsonl"
    env = dict(os.environ)
    env["GRIMOIRE_COCKPIT_HOME"] = str(cockpit_home)
    env["GRIMOIRE_CHAT_AGENT_COMMAND"] = f"{sys.executable} {AGENT} {agent_log}"
    env["GRIMOIRE_NO_COCKPIT"] = "1"
    env["NO_COLOR"] = "1"
    port = _free_port()
    process = subprocess.Popen(
        [sys.executable, "-m", "grimoire", "cockpit", "serve", "--port", str(port), "--no-open", "--no-refresh"],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        _wait_ready(port, time.monotonic() + 60)
        yield {"url": f"http://127.0.0.1:{port}", "roots": resolved, "agent_log": agent_log}
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


@pytest.fixture
def page_globale(browser: Browser, served_globale: dict[str, object]) -> Iterator[Page]:
    context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
    page = context.new_page()
    page.goto(f"{served_globale['url']}/workspace/index.html?project=projet-alpha#a-traiter", wait_until="domcontentloaded")
    page.wait_for_selector("body[data-ready='1']", timeout=30_000)
    try:
        yield page
    finally:
        context.close()


def _row(page: Page, slug: str):  # type: ignore[no-untyped-def]
    return page.locator(f"{FLEET} .pi-row[data-project='{slug}']")


def test_le_pilote_d_un_projet_nomme_s_allume_depuis_la_vue_globale_sans_toucher_aux_autres(
    page_globale: Page, served_globale: dict[str, object]
) -> None:
    page = page_globale
    roots: dict[str, Path] = served_globale["roots"]  # type: ignore[assignment]
    open_scope_all(page, "#flotte")
    page.wait_for_selector(FLEET)
    page.wait_for_selector(f"{FLEET} .pi-row[data-project='projet-beta']")

    expect(_row(page, "projet-beta").locator("[data-role='authority-line']")).to_contain_text("Mandat : actif")
    expect(_row(page, "projet-alpha").locator("[data-role='authority-line']")).to_contain_text("Mandat : inactif")
    # Sans mandat, le pilote d'alpha ne s'allume pas d'ici : bouton désactivé, raison écrite, aucun octroi proposé.
    alpha_button = _row(page, "projet-alpha").locator(".pi-pilot button")
    expect(alpha_button).to_be_disabled()
    expect(_row(page, "projet-alpha").locator(".pi-pilot")).to_contain_text("Aucun mandat actif")
    _capture(page, "pilotage-globale-01-lignes")

    posts: list[str] = []
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    _row(page, "projet-beta").locator(".pi-pilot button").click()
    dialog = page.locator("dialog.pi-dialog")
    expect(dialog).to_contain_text("projet-beta")
    _capture(page, "pilotage-globale-02-dialogue")
    dialog.locator("input[type='password']").fill("pas-la-cle")
    dialog.locator("button[type='submit']").click()
    expect(dialog.locator(".pi-error")).to_contain_text("Clé refusée")
    assert not AutopilotStore(roots["beta"]).state().active

    dialog.locator("input[type='password']").fill(_key())
    dialog.locator("button[type='submit']").click()
    expect(_row(page, "projet-beta").locator("[data-role='authority-line']")).to_contain_text("Pilote automatique : activé")
    _capture(page, "pilotage-globale-03-pilote-allume")

    assert AutopilotStore(roots["beta"]).state().active
    assert not AutopilotStore(roots["alpha"]).state().active
    autopilot_posts = [u for u in posts if "autonomy/autopilot" in u]
    assert autopilot_posts and all("project=projet-beta" in u for u in autopilot_posts), autopilot_posts

    _row(page, "projet-beta").locator(".pi-pilot button").click()
    dialog.locator("input[type='password']").fill(_key())
    dialog.locator("button[type='submit']").click()
    expect(_row(page, "projet-beta").locator("[data-role='authority-line']")).to_contain_text("Pilote automatique : coupé")
    assert not AutopilotStore(roots["beta"]).state().active


def test_la_conversation_de_la_vue_globale_n_ecrit_a_personne_tant_que_le_projet_n_est_pas_choisi(
    page_globale: Page, served_globale: dict[str, object]
) -> None:
    page = page_globale
    open_scope_all(page, "#flotte")
    chat_requests: list[tuple[str, str]] = []
    page.on("request", lambda r: chat_requests.append((r.method, r.url)) if "/chat/" in r.url else None)
    page.evaluate("() => window.GrimoireWorkspace.goto('assistant')")
    expect(page.get_by_role("heading", name="On parle de quel projet ?")).to_be_visible()
    # On peut écrire avant de choisir : ce n'est envoyé à personne.
    page.locator(".as-input").fill("une idée pour plus tard")
    page.locator(".as-input").press("Enter")
    expect(page.get_by_text("Pour quel projet ?", exact=True)).to_be_visible()
    _capture(page, "pilotage-globale-04-assistant-sans-projet")
    page.set_viewport_size({"width": 390, "height": 844})
    page.emulate_media(color_scheme="dark")
    assert page.locator(".as .mascot").bounding_box()["height"] > 100, "sur l'écran de choix aussi, la mascotte se voit"
    _capture(page, "pilotage-globale-04b-assistant-sans-projet-telephone-sombre")
    page.set_viewport_size({"width": 1440, "height": 900})
    page.emulate_media(color_scheme="light")
    assert chat_requests == [], chat_requests

    page.get_by_role("button", name="projet-beta").click()
    expect(page.get_by_role("button", name="Projet : projet-beta")).to_be_visible()
    expect(page.locator(".as-input")).to_have_value("une idée pour plus tard")  # préparée, pas envoyée
    assert not any(m == "POST" and "/chat/send" in u for m, u in chat_requests)
    page.locator(".as-input").fill("bonjour beta")
    page.locator(".as-input").press("Enter")
    expect(page.locator(".as-you")).to_have_text("Toi : bonjour beta")
    expect(page.locator(".as-line").first).to_be_visible(timeout=15_000)
    _capture(page, "pilotage-globale-05-assistant-projet-choisi")
    assert chat_requests and all("project=projet-beta" in u for _m, u in chat_requests), chat_requests
    assert any(m == "POST" and "/chat/send" in u for m, u in chat_requests)


def test_deux_onglets_sur_deux_projets_parlent_chacun_au_sien(
    browser: Browser, served_globale: dict[str, object]
) -> None:
    """Le projet retenu est propre à l'onglet : en changer dans l'un ne détourne pas la conversation de l'autre."""
    context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
    sent: dict[str, list[str]] = {"projet-alpha": [], "projet-beta": []}
    try:
        tabs = {}
        for slug in sent:
            tab = context.new_page()
            tab.on("request", lambda r, mine=slug: sent[mine].append(r.url) if "/chat/send" in r.url else None)
            tab.goto(f"{served_globale['url']}/workspace/index.html?scope=all#assistant", wait_until="domcontentloaded")
            tab.get_by_role("button", name=slug).click()
            expect(tab.get_by_role("button", name=f"Projet : {slug}")).to_be_visible()
            tabs[slug] = tab
        for slug, tab in tabs.items():
            tab.locator(".as-input").fill(f"bonjour {slug}")
            with tab.expect_request(lambda r: "/chat/send" in r.url):
                tab.locator(".as-input").press("Enter")
        for slug, urls in sent.items():
            assert len(urls) == 1 and f"project={slug}" in urls[0], sent
    finally:
        context.close()


def _talk_to(page: Page, slug: str) -> None:
    page.evaluate("() => window.GrimoireWorkspace.goto('assistant')")
    choice, current = page.locator(".as-starters").get_by_role("button", name=slug), page.get_by_role("button", name="Projet : ")
    expect(choice.or_(current)).to_be_visible()
    if current.is_visible():
        current.click()
    choice.click()
    expect(page.get_by_role("button", name=f"Projet : {slug}")).to_be_visible()


def test_ce_qui_est_ecrit_pour_un_projet_ne_passe_pas_a_l_autre(page_globale: Page) -> None:
    page = page_globale
    open_scope_all(page, "#flotte")
    _talk_to(page, "projet-alpha")
    page.locator(".as-input").fill("pour alpha seulement")
    _talk_to(page, "projet-beta")
    expect(page.locator(".as-input")).to_have_value("")
    _talk_to(page, "projet-alpha")
    expect(page.locator(".as-input")).to_have_value("pour alpha seulement")


def test_le_chantier_de_l_atelier_n_est_pas_prete_a_un_autre_projet(
    page_globale: Page, served_globale: dict[str, object]
) -> None:
    """En vue globale, l'Atelier demande d'abord le projet : son chantier ne se dit ni ne part à un autre."""
    roots = served_globale["roots"]
    for name in ("alpha", "beta"):
        context = roots[name] / "project-context.yaml"  # type: ignore[index]
        context.write_text(f"project:\n  name: {name}\n", encoding="utf-8")
        workspace_atelier.set_atelier(roots[name], True)  # type: ignore[index]
    slug = new_chantier(roots["alpha"], "Refaire la page des photos").slug  # type: ignore[index]
    page = page_globale
    open_scope_all(page, "#flotte")
    _talk_to(page, "projet-beta")
    page.evaluate("(slug) => window.GrimoireWorkspace.goto('atelier', { chantier: slug })", slug)
    page.locator("[data-role='project-question']").get_by_role("button", name="projet-alpha").click()
    expect(page.locator("#canvas")).to_contain_text("Refaire la page des photos", timeout=15_000)
    page.evaluate("() => window.GrimoireWorkspace.goto('assistant')")
    expect(page.locator(".as-about")).to_contain_text("Refaire la page des photos")
    page.locator(".as-input").fill("rends-la plus rapide")
    with page.expect_request(lambda r: "/chat/send" in r.url) as sent:
        page.locator(".as-input").press("Enter")
    assert "project=projet-alpha" in sent.value.url
    assert sent.value.post_data_json["chantier"]["slug"] == slug
    open_scope_all(page, "#flotte")
    _talk_to(page, "projet-beta")
    expect(page.locator(".as-about")).to_be_hidden()
