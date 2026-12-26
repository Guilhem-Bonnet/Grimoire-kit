"""Page « Dépenses » contre un VRAI `grimoire cockpit serve`, sur des journaux fabriqués.

Le dossier personnel du serveur est celui du test : ni vrais journaux, ni vraie pause, ni vraie clé. Deux projets
enrôlés : ``projet-alpha`` a consommé aujourd'hui (une conversation, l'assistant, une session lancée par Grimoire et
son sous-agent), ``projet-beta`` n'a rien consommé.

``GRIMOIRE_E2E_CAPTURES=<dossier>`` écrit les captures de relecture ; sans la variable, aucune capture.
"""

from __future__ import annotations

import json
import os
import random
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, expect

from grimoire.missions import mandate as md
from grimoire.missions.admission import CAPACITY_FILE, QUOTA_CONSUMED_EVENT, load_capacity
from grimoire.missions.pause import HOLD, SCOPE_GLOBAL, global_pause_path, read_flag
from grimoire.missions.service import TaskService
from grimoire.tools.chat_journal import ChatJournal
from grimoire.tools.workspace_fleet_live import _slug_for
from grimoire.tools.workspace_work import claude_projects_dir

from .conftest import _wait_ready, open_scope_all

pytest.importorskip("playwright.sync_api", reason="playwright absent — harnais e2e ignoré")

PAGE = "[data-role='depenses']"


def _port() -> int:
    for port in random.sample(range(47000, 48000), 50):
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError("aucun port libre entre 47000 et 47999")


def _key() -> str:
    md.ensure_control_key()
    return md.control_key_path().read_text(encoding="utf-8").strip()


def _journal(path: Path, mid: str, *, tokens_in: int, out: int, read: int = 0) -> None:
    usage = {
        "input_tokens": tokens_in,
        "output_tokens": out,
        "cache_read_input_tokens": read,
        "cache_creation_input_tokens": 0,
    }
    line = {
        "type": "assistant",
        "timestamp": datetime.now(UTC).isoformat(),
        "entrypoint": "cli",
        "message": {"id": mid, "model": "claude-sonnet-4-6", "usage": usage, "content": []},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(line) + "\n", encoding="utf-8")


@pytest.fixture(scope="module")
def served(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, Any]]:
    home = tmp_path_factory.mktemp("home-depenses")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("HOME", str(home))
        patch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
        patch.setenv("GRIMOIRE_CONTROL_HOME", str(home / "controle"))
        patch.setenv("GRIMOIRE_COCKPIT_HOME", str(home / "cockpit"))
        patch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
        roots = {}
        for name in ("projet-alpha", "projet-beta"):
            root = (tmp_path_factory.mktemp(name) / name).resolve()
            (root / "_grimoire" / "standard").mkdir(parents=True)
            subprocess.run(["git", "init", "-q"], cwd=str(root), check=False, capture_output=True)
            roots[name] = root
        (home / "cockpit").mkdir()
        registry = [{"name": n, "slug": n, "path": str(r)} for n, r in roots.items()]
        (home / "cockpit" / "registry.json").write_text(json.dumps(registry), encoding="utf-8")

        alpha = roots["projet-alpha"]
        folder = claude_projects_dir() / _slug_for(alpha)
        assert str(folder).startswith(str(home))  # jamais les vrais journaux
        _journal(folder / "moi.jsonl", "a", tokens_in=20_000, out=60_000, read=2_600_000)
        _journal(folder / "chat.jsonl", "b", tokens_in=5_000, out=15_000, read=380_000)
        _journal(folder / "kit.jsonl", "c", tokens_in=8_000, out=40_000, read=900_000)
        _journal(folder / "kit" / "subagents" / "agent-1.jsonl", "d", tokens_in=2_000, out=10_000, read=200_000)
        ChatJournal(alpha).session = "chat"
        TaskService(alpha).ledger.append_event(
            "task.session_launched", "tsk-1", "task", "tick", {"session_id": "kit"}
        )

        port = _port()
        env = dict(os.environ)
        env["GRIMOIRE_NO_COCKPIT"] = "1"
        env["NO_COLOR"] = "1"
        process = subprocess.Popen(
            [sys.executable, "-m", "grimoire", "cockpit", "serve", "--port", str(port), "--no-open", "--no-refresh"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            _wait_ready(port, time.monotonic() + 60)
            yield {"url": f"http://127.0.0.1:{port}", "roots": roots}
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)


@pytest.fixture(autouse=True)
def _clean(served: dict[str, Any]) -> Iterator[None]:
    """Ni limite ni pause avant chaque test : le serveur est partagé par le module."""

    def wipe() -> None:
        for root in served["roots"].values():
            (root / CAPACITY_FILE).unlink(missing_ok=True)
        flag = global_pause_path()
        if flag is not None:
            flag.unlink(missing_ok=True)

    wipe()
    yield
    wipe()


def _open(browser: Browser, served: dict[str, Any], project: str, *, scheme: str = "light") -> Page:
    context = browser.new_context(
        viewport={"width": 1280, "height": 900},
        reduced_motion="reduce",
        color_scheme=scheme,  # type: ignore[arg-type]
        timezone_id="America/Toronto",
    )
    page = context.new_page()
    page.goto(f"{served['url']}/workspace/index.html?project={project}#a-traiter", wait_until="domcontentloaded")
    page.wait_for_selector("body[data-ready='1']", timeout=30_000)
    page.evaluate("() => window.GrimoireWorkspace.goto('depenses')")
    page.wait_for_selector(f"{PAGE} [data-role='total']", timeout=30_000)
    return page


@pytest.fixture
def alpha(browser: Browser, served: dict[str, Any]) -> Iterator[Page]:
    page = _open(browser, served, "projet-alpha")
    try:
        yield page
    finally:
        page.context.close()


def _capture(page: Page, name: str) -> None:
    """La page entière, clair puis sombre, sur grand écran puis à 390 px."""
    target = os.environ.get("GRIMOIRE_E2E_CAPTURES")
    if not target:
        return
    folder = Path(target)
    folder.mkdir(parents=True, exist_ok=True)
    for width, height in ((1280, 900), (390, 844)):
        page.set_viewport_size({"width": width, "height": height})
        for scheme in ("light", "dark"):
            page.emulate_media(color_scheme=scheme)  # type: ignore[arg-type]
            # La page défile dans son cadre : la hauteur s'ajuste au contenu pour tout voir d'un coup.
            full = page.evaluate("() => document.querySelector('[data-role=depenses]').scrollHeight")
            page.set_viewport_size({"width": width, "height": max(height, int(full) + 260)})
            page.wait_for_timeout(200)
            page.screenshot(path=str(folder / f"{name}-{width}-{scheme}.png"))
            page.set_viewport_size({"width": width, "height": height})
    page.set_viewport_size({"width": 1280, "height": 900})
    page.emulate_media(color_scheme="light")


def _revisit(page: Page) -> None:
    """Quitte la page et y revient : elle se relit."""
    page.evaluate("() => window.GrimoireWorkspace.goto('a-traiter')")
    page.wait_for_function("() => window.GrimoireWorkspace.section === 'a-traiter'")
    page.evaluate("() => window.GrimoireWorkspace.goto('depenses')")


def _confirm(page: Page, key: str) -> None:
    dialog = page.locator("dialog.pi-dialog")
    expect(dialog).to_be_visible()
    dialog.locator("input[type='password']").fill(key)
    dialog.locator("button[type='submit']").click()


def test_la_page_dit_le_total_qui_consomme_et_la_remise_a_zero(alpha: Page) -> None:
    page = alpha
    expect(page.locator(f"{PAGE} [data-role='total']")).to_contain_text("millions de jetons")
    expect(page.locator(f"{PAGE} [data-role='cache']")).to_contain_text("relus en cache, bien moins chers")
    expect(page.locator(f"{PAGE} [data-role='price']")).to_contain_text("Au tarif public : environ")
    rows = page.locator(f"{PAGE} [data-role='sources'] .dp-row-name")
    expect(rows).to_have_text(["Tes conversations", "Agents lancés par Grimoire", "L’assistant du cockpit"])
    meter = page.get_by_role("meter", name="Tes conversations")
    expect(meter).to_have_attribute("aria-valuetext", "2,7 millions de jetons")
    expect(page.locator(f"{PAGE} [data-role='limit']")).to_have_text("Limite pour les agents lancés par Grimoire : aucune")
    expect(page.locator(f"{PAGE} [data-role='effect']")).to_contain_text("Tes conversations continuent.")
    expect(page.locator(f"{PAGE} .space-sub")).to_have_text("Le compteur repart de zéro à 19 h 00")
    expect(page.get_by_role("switch", name="Lancements automatiques")).to_have_attribute("aria-checked", "true")
    text = page.locator(PAGE).inner_text().lower()
    for word in ("quota", "admission", "disjoncteur", "réservoir", "tick", "ledger", "wip", "provider"):
        assert word not in text.split(), word
    _capture(page, "depenses-normale")

    page.get_by_role("button", name="Voir les sessions : Tes conversations").click()
    page.wait_for_function("() => window.GrimoireWorkspace.section === 'travail'")


def test_relire_mesure_a_nouveau(alpha: Page, served: dict[str, Any]) -> None:
    page = alpha
    total = page.locator(f"{PAGE} [data-role='total']")
    expect(page.locator(f"{PAGE} [data-role='measured']")).to_contain_text("Mesuré à")
    before = total.inner_text()
    added = claude_projects_dir() / _slug_for(served["roots"]["projet-alpha"]) / "neuve.jsonl"
    try:
        _journal(added, "z", tokens_in=10_000_000, out=1)
        page.get_by_role("button", name="Actualiser").click()
        expect(total).not_to_have_text(before)
    finally:
        added.unlink()


def test_regler_la_limite_demande_la_cle_puis_dit_quand_elle_est_atteinte(alpha: Page, served: dict[str, Any]) -> None:
    page = alpha
    root: Path = served["roots"]["projet-alpha"]
    limit = page.locator(f"{PAGE} [data-role='limit']")
    save = page.get_by_role("button", name="Enregistrer la limite…")
    expect(save).to_be_disabled()
    page.get_by_role("radio", name="5 millions").check()
    save.click()

    _confirm(page, "fausse-cle")
    expect(page.locator("dialog.pi-dialog .pi-error")).to_contain_text("Clé refusée")
    assert not (root / CAPACITY_FILE).exists()
    _confirm(page, _key())

    expect(page.locator(f"{PAGE} [data-role='status']")).to_contain_text("Limite enregistrée : 5 millions de jetons")
    expect(limit).to_contain_text("5 millions de jetons par jour")
    assert load_capacity(root).tokens_per_day == 5_000_000

    page.get_by_role("radio", name="Autre").check()
    page.get_by_label("Limite, en millions de jetons").fill("2,5")
    save.click()
    _confirm(page, _key())
    expect(limit).to_contain_text("2,5 millions de jetons par jour")
    assert load_capacity(root).tokens_per_day == 2_500_000

    # La consommation que Grimoire a inscrite dépasse la limite : la page le dit au rechargement.
    TaskService(root).ledger.append_event(
        QUOTA_CONSUMED_EVENT, "tsk-1", "task", "tick", {"session": "s", "tokens": 3_000_000, "status": "lower_bound"}
    )
    _revisit(page)
    alert = page.locator(f"{PAGE} [data-role='cap-alert']")
    expect(alert).to_have_text("Limite atteinte : Grimoire ne lance plus rien jusqu’à 19 h 00.")
    _capture(page, "depenses-limite-atteinte")


def test_tout_arreter_confirme_puis_l_interrupteur_rouvre(alpha: Page) -> None:
    page = alpha
    running = page.locator(f"{PAGE} [data-role='running']")
    expect(running).to_have_text("1 session en cours à arrêter.")
    page.get_by_role("button", name="Tout arrêter maintenant").click()
    dialog = page.locator("dialog.pi-dialog")
    expect(dialog).to_contain_text("1 session travaille pour Grimoire en ce moment.")
    expect(dialog).to_contain_text("Tes conversations continuent, sauf celles qui ont pris une tâche")
    _capture(page, "depenses-confirmer-arret")
    dialog.get_by_role("button", name="Annuler").click()
    machine = global_pause_path()
    assert machine is not None and read_flag(machine, SCOPE_GLOBAL) is None

    page.get_by_role("button", name="Tout arrêter maintenant").click()
    _confirm(page, _key())
    expect(page.locator(f"{PAGE} [data-role='status']")).to_contain_text("Arrêt demandé")
    switch = page.get_by_role("switch", name="Lancements automatiques")
    expect(switch).to_have_attribute("aria-checked", "false")
    expect(switch).to_contain_text("Bloqués")
    expect(page.get_by_role("button", name="Déjà arrêté")).to_be_disabled()
    flag = read_flag(machine, SCOPE_GLOBAL)
    assert flag is not None and flag.mode == HOLD
    _capture(page, "depenses-arretee")

    switch.click()
    _confirm(page, _key())
    expect(switch).to_have_attribute("aria-checked", "true")
    assert read_flag(machine, SCOPE_GLOBAL) is None
    switch.click()
    _confirm(page, _key())
    expect(switch).to_have_attribute("aria-checked", "false")
    assert read_flag(machine, SCOPE_GLOBAL).mode == "drain"  # type: ignore[union-attr]


def test_rien_consomme(browser: Browser, served: dict[str, Any]) -> None:
    page = _open(browser, served, "projet-beta")
    try:
        expect(page.locator(f"{PAGE} [data-role='total']")).to_have_text("Rien consommé aujourd’hui.")
        expect(page.locator(f"{PAGE} [data-role='sources']")).to_have_count(0)
        expect(page.locator(f"{PAGE} [data-role='price']")).to_have_count(0)
        _capture(page, "depenses-vide")
    finally:
        page.context.close()


def test_tous_les_projets(alpha: Page) -> None:
    page = alpha
    open_scope_all(page, "#depenses")
    page.wait_for_selector(f"{PAGE} [data-role='total']", timeout=30_000)
    rows = page.locator(f"{PAGE} [data-role='projects'] .dp-row-name")
    expect(rows).to_have_text(["projet-alpha", "projet-beta"])
    expect(page.locator(f"{PAGE} [data-role='pick-project']")).to_have_text("Clique sur un projet pour voir et changer sa limite.")
    expect(rows.locator("use[href$='#chevron']")).to_have_count(2)  # le nom se clique : la flèche le dit
    expect(page.locator(f"{PAGE} [data-role='limit']")).to_have_count(0)
    expect(page.get_by_role("switch", name="Lancements automatiques")).to_be_enabled()
    _capture(page, "depenses-tous-les-projets")
    page.get_by_role("button", name="Tout arrêter maintenant").click()
    _confirm(page, _key())
    expect(page.locator(f"{PAGE} [data-role='status']")).to_contain_text("Arrêt demandé")


def test_tous_les_projets_un_clic_ouvre_la_limite_du_projet(alpha: Page) -> None:
    page = alpha
    open_scope_all(page, "#depenses")
    row = page.locator(f"{PAGE} [data-project='projet-beta']")
    name, spent = row.get_by_role("button", name="projet-beta"), row.locator(".dp-row-value")
    middle = "(n) => { const r = document.createRange(); r.selectNodeContents(n); const b = r.getBoundingClientRect(); return b.top + b.height / 2; }"
    assert abs(name.evaluate(middle) - spent.evaluate(middle)) <= 2, "le nom et son chiffre sont sur la même ligne"
    name.click()
    expect(page.locator(f"{PAGE} [data-role='limit']")).to_be_visible(timeout=30_000)
    assert page.evaluate("() => window.GrimoireWorkspace.scope.project") == "projet-beta"


def test_a_390_px_rien_ne_depasse(alpha: Page) -> None:
    page = alpha
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_timeout(200)
    overflow = page.evaluate(
        """() => {
            const wrap = document.querySelector('[data-role=depenses]');
            const wide = [...wrap.querySelectorAll('*')].filter((n) => n.getBoundingClientRect().right > 390.5);
            return { page: document.documentElement.scrollWidth, wrap: wrap.scrollWidth - wrap.clientWidth,
                     wide: wide.map((n) => n.className) };
        }"""
    )
    assert overflow["page"] <= 390 and overflow["wrap"] <= 0 and overflow["wide"] == [], overflow


def test_serveur_injoignable(alpha: Page) -> None:
    page = alpha
    page.route("**/api/workspace/depenses**", lambda route: route.abort())
    _revisit(page)
    expect(page.locator(PAGE)).to_contain_text("Dépenses injoignables")
    _capture(page, "depenses-injoignable")
