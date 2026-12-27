"""La page « Assistant » ne démarre jamais sur un assistant mort : faux exécutables d'hôtes sur un ``PATH`` maîtrisé.

Deux postes simulés. Le premier : ``copilot`` existe (comme le raccourci de VS Code) mais ne parle pas ACP, et
``opencode`` est un faux agent ACP vivant (``tests/fixtures/acp/chat_agent.py``) : c'est lui qui répond, ``copilot`` est
rangé parmi ceux qui ne sont pas prêts avec sa raison, et le choisir explicitement échoue dans la conversation avec la
cause et le geste de réparation. Le second : aucun assistant, la page le dit et explique comment en avoir un.

Captures : ``GRIMOIRE_E2E_CAPTURES=<dossier>`` ; absent, rien n'est capturé.
"""

from __future__ import annotations

import os
import socket
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, expect

from grimoire.hosts import acp_hosts

from .conftest import throttle_cpu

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


def _exe(folder: Path, name: str, body: str) -> None:
    path = folder / name
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


Serve = Callable[..., str]


@pytest.fixture
def serve(tmp_path: Path) -> Iterator[Serve]:
    """Démarre un cockpit sur un PATH de faux hôtes ; ``alive`` ajoute un ``opencode`` qui parle ACP."""
    started: list[subprocess.Popen[bytes]] = []

    def start(alive: bool, enabled: tuple[str, ...] = ("copilot", "opencode")) -> str:
        bins = tmp_path / "bin"
        bins.mkdir(exist_ok=True)
        # `copilot` existe mais ne parle pas ACP : le raccourci de VS Code répond « non installé » et sort.
        _exe(bins, "copilot", 'echo "Cannot find GitHub Copilot CLI" >&2\nexit 1')
        if alive:
            _exe(bins, "opencode", f'exec "{sys.executable}" "{AGENT}" "{tmp_path / "agent.jsonl"}"')
        else:
            (bins / "opencode").unlink(missing_ok=True)
        root = tmp_path / "projet-hote"
        root.mkdir(exist_ok=True)
        subprocess.run(["git", "init", "-q"], cwd=str(root), check=False, capture_output=True)
        listed = ", ".join(f'"{h}"' for h in enabled)
        (root / "project-context.yaml").write_text(
            f'project:\n  name: "projet-hote"\nhosts:\n  enabled: [{listed}]\n', encoding="utf-8"
        )
        env = dict(os.environ)
        env["PATH"] = f"{bins}:/usr/bin:/bin"  # aucun hôte réel du poste ne doit apparaître
        for name in ("GRIMOIRE_CHAT_AGENT_COMMAND", "GRIMOIRE_CHAT_HOST"):
            env.pop(name, None)
        env["GRIMOIRE_COCKPIT_HOME"] = str(tmp_path / "ck")
        env["GRIMOIRE_CHAT_GRACE_SECONDS"] = "0"
        env["NO_COLOR"] = "1"
        port = _free_port()
        process = subprocess.Popen(
            [sys.executable, "-m", "grimoire", "serve", "--project-root", str(root), "--port", str(port), "--no-open"],
            cwd=str(root), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        started.append(process)
        _wait_ready(port, time.monotonic() + 60)
        return f"http://127.0.0.1:{port}"

    try:
        yield start
    finally:
        for process in started:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)


def _open(browser: Browser, url: str) -> tuple[Page, BrowserContext]:
    context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce", color_scheme="dark")
    page = context.new_page()
    throttle_cpu(page)
    page.goto(f"{url}/workspace/index.html#assistant", wait_until="domcontentloaded")
    page.wait_for_selector("body[data-ready='1']", timeout=30_000)
    return page, context


def _talk(page: Page, text: str) -> None:
    page.locator(".as-input").fill(text)
    page.locator(".as-input").press("Enter")


def test_un_hote_mort_detecte_n_est_pas_le_defaut_et_l_hote_vivant_repond(browser: Browser, serve: Serve) -> None:
    page, context = _open(browser, serve(True))
    try:
        pill = page.locator(".as-who")
        pill.click()  # ce choix essaie les assistants installés ; regarder la page n'en lance aucun
        expect(pill).to_contain_text("opencode", ignore_case=True, timeout=60_000)
        missing = page.locator("details.as-missing")
        missing.locator("summary").click()
        expect(missing).to_contain_text("ne répond pas")
        expect(page.locator(".as-option[aria-pressed='true']").first).to_contain_text("opencode", ignore_case=True)
        _capture(page, "chat-hote-01-defaut-vivant")
        page.keyboard.press("Escape")

        _talk(page, "bonjour")
        expect(page.locator(".as-line")).to_contain_text("orchestrateur", timeout=60_000)
    finally:
        context.close()


def test_un_hote_mort_choisi_explicitement_echoue_dans_le_fil_avec_la_cause_et_la_reparation(
    browser: Browser, serve: Serve, tmp_path: Path
) -> None:
    page, context = _open(browser, serve(True))
    try:
        expect(page.locator(".as-who")).to_have_attribute("data-state", "ready", timeout=60_000)
        # La feuille ne propose pas l'assistant mort ; un réglage déjà posé (le fichier du projet) reste respecté.
        setting = tmp_path / "projet-hote" / acp_hosts.SETTING_RELPATH
        setting.parent.mkdir(parents=True, exist_ok=True)
        setting.write_text('{"host": "copilot"}\n', encoding="utf-8")
        _talk(page, "bonjour")

        note = page.locator(".as-remark[data-kind='error']").filter(has_text="npm install -g @github/copilot")
        expect(note.first).to_contain_text("choisis un autre assistant", timeout=60_000)
        expect(page.get_by_role("button", name="Arrêter", exact=True)).to_be_hidden()
        _capture(page, "chat-hote-02-echec-demarrage")
    finally:
        context.close()


def test_sans_aucun_assistant_la_page_le_dit_et_propose_de_laisser_le_message_pour_plus_tard(
    browser: Browser, serve: Serve
) -> None:
    page, context = _open(browser, serve(False))
    try:
        _talk(page, "bonjour")  # c'est ce message qui essaie les assistants installés : aucun ne répond, il n'est pas parti
        expect(page.get_by_role("heading", name="Je n’ai personne pour te répondre ici.")).to_be_visible(timeout=60_000)
        expect(page.locator(".as-talk")).to_be_hidden()
        page.get_by_role("button", name="Pourquoi ?").click()
        missing = page.locator("details.as-missing")
        missing.locator("summary").click()
        expect(missing).to_contain_text("ne répond pas")
        expect(missing).to_contain_text("introuvable")
        expect(missing).to_contain_text("npm install -g")
        _capture(page, "chat-hote-03-aucun-hote")
        page.locator(".as-option", has_text="Laisser un message").click()  # le choix explicite : le champ revient, avec le message
        expect(page.locator(".as-input")).to_be_visible(timeout=60_000)
        expect(page.locator(".as-input")).to_have_value("bonjour")
    finally:
        context.close()


def test_un_agent_seulement_installe_sur_la_machine_est_propose_jamais_pris_d_office(browser: Browser, serve: Serve) -> None:
    """Le projet déclare Claude Code (sans adaptateur ACP) ; opencode répond mais n'est pas l'assistant du projet."""
    page, context = _open(browser, serve(True, ("claude",)))
    try:
        offer = page.get_by_role("button", name="Parler avec opencode")
        expect(offer).to_be_visible(timeout=60_000)
        expect(page.locator(".as-talk")).to_be_hidden()  # rien n'est pris d'office
        _capture(page, "chat-hote-05-proposition-d-un-autre-hote")

        offer.click()  # le choix explicite, fait par la personne
        expect(page.locator(".as-who")).to_contain_text("opencode", ignore_case=True, timeout=60_000)
        _talk(page, "bonjour")
        expect(page.locator(".as-line")).to_contain_text("orchestrateur", timeout=60_000)
    finally:
        context.close()
