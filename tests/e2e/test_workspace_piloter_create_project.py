"""« Nouveau projet » depuis le portefeuille — parcours complet (issue #172).

Volet restant de #172 (le point 1, API réelle de lecture, est livré depuis
#143) : un bouton qui ouvre le wizard de #171 sur un chemin choisi,
enregistre le projet à la fin, et le sélecteur de projets (le tableau
Flotte) le montre sans redémarrer le cockpit.

`tests/unit/cli/test_cmd_cockpit_create_project.py` couvre déjà
``POST /api/projects/create`` en isolation (scaffold, refus nommés) ; ce
module prouve que le formulaire de la page Projets déclenche la même
exécution, sans demander autre chose qu'un nom et un dossier, puis ouvre
l'assistant du projet créé et le montre dans la liste.

Un cockpit sans AUCUN projet enregistré ne répond même pas à ``/api/status``
(aucune racine à servir) : le harnais enregistre un premier projet jetable
pour que le cockpit ait un état — ce n'est pas la cible du test, seulement sa
condition de démarrage.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("playwright.sync_api", reason="playwright absent — harnais e2e ignoré")

from playwright.sync_api import Browser, Locator, Page, Route, expect

from .conftest import open_scope_all


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _alive(pid: int) -> bool:
    return Path(f"/proc/{pid}").exists() if sys.platform == "linux" else True


def _wait_ready(port: int, deadline: float) -> None:
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=2) as resp:
                if resp.status == 200:
                    return
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
            time.sleep(0.2)
    msg = f"`grimoire cockpit serve` n'a pas répondu sur :{port}"
    raise TimeoutError(msg)


@pytest.fixture
def served_fleet(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[str, Path]]:
    """Un cockpit avec un premier projet déjà enregistré, prêt pour la création.

    ``HOME`` est détourné vers un dossier jetable pour toute la durée du
    process serveur : c'est ce qui rend ``resolve_within_allowed`` capable
    d'accepter le nouveau chemin (sous ``$HOME``) sans toucher la machine
    réelle, et c'est aussi ce qui laisse ``_select_cwd_project`` enrôler
    silencieusement le cwd du process sans effet — le cwd choisi ici
    (``fake_home``) ne porte aucun marqueur Grimoire.
    """
    root = tmp_path_factory.mktemp("cockpit-create") / "fake-home"
    root.mkdir(parents=True)
    existing = root / "projet-existant"
    port = _free_port()
    env = dict(os.environ)
    env["HOME"] = str(root)
    env["GRIMOIRE_COCKPIT_HOME"] = str(root / ".grimoire" / "cockpit")
    env["NO_COLOR"] = "1"
    env_init = dict(env)
    env_init["GRIMOIRE_NO_COCKPIT"] = "1"
    subprocess.run(
        [sys.executable, "-m", "grimoire", "init", str(existing), "-y", "--backend", "local"],
        env=env_init, capture_output=True, text=True, timeout=180, encoding="utf-8",
    )
    subprocess.run(
        [sys.executable, "-m", "grimoire", "cockpit", "add", str(existing)],
        env=env_init, capture_output=True, text=True, timeout=60, encoding="utf-8",
    )
    process = subprocess.Popen(
        [
            sys.executable, "-m", "grimoire", "cockpit", "serve",
            "--port", str(port), "--no-open", "--no-refresh",
        ],
        cwd=str(root), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        _wait_ready(port, time.monotonic() + 60)
        yield f"http://127.0.0.1:{port}", root
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
        assert not _alive(process.pid), f"cockpit survivant : pid {process.pid}"


@pytest.fixture
def fleet_workspace(browser: Browser, served_fleet: tuple[str, Path]) -> Iterator[Page]:
    served, _root = served_fleet
    context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
    page = context.new_page()
    page.goto(f"{served}/workspace/index.html#a-traiter", wait_until="domcontentloaded")
    page.wait_for_selector("body[data-ready='1']", timeout=30_000)
    try:
        yield page
    finally:
        context.close()


def _capture(page: Page, name: str) -> None:
    folder = os.environ.get("GRIMOIRE_E2E_CAPTURES")
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(folder) / f"{name}.png"), full_page=True)


def _open_form(page: Page) -> Locator:
    open_scope_all(page)
    page.wait_for_function("() => window.GrimoireWorkspace.module === 'piloter'")
    page.get_by_role("button", name="Nouveau projet").click()
    return page.get_by_role("form", name="Nouveau projet")


def test_un_nom_suffit_et_l_assistant_du_projet_s_ouvre(fleet_workspace: Page, served_fleet: tuple[str, Path]) -> None:
    _served, root = served_fleet
    page = fleet_workspace
    form = _open_form(page)
    name, folder = form.get_by_label("Comment s’appelle ton projet ?"), form.get_by_label("Où le ranger sur cet ordinateur ?")
    sentence = form.locator("[data-role='new-project-where']")
    expect(name).to_be_focused()
    expect(folder).to_be_hidden()
    expect(sentence).to_contain_text(f"Il sera rangé dans « {root.name} ».")
    assert [field.is_visible() for field in form.locator("select, input[type='checkbox']").all()].count(True) == 0, "aucun choix technique"

    form.get_by_role("button", name="Créer le projet").click()
    expect(form.get_by_role("status")).to_have_text("Donne-lui d’abord un nom.")

    # Rangé avec les autres, sous un nom sans surprise ; ce que la personne écrit elle-même n'est plus changé.
    name.fill("Site de la boulangerie")
    target = root / "site-de-la-boulangerie"
    expect(folder).to_have_value(str(target))
    expect(sentence).to_contain_text(f"Il sera rangé dans « {root.name} », dossier « site-de-la-boulangerie ».")
    expect(sentence.get_by_text(str(target))).to_be_hidden()  # le chemin n'est qu'un détail technique
    page.evaluate("() => { document.documentElement.dataset.technical = 'on'; }")
    expect(sentence.get_by_text(str(target))).to_be_visible()
    page.evaluate("() => { document.documentElement.dataset.technical = 'off'; }")
    page.set_viewport_size({"width": 1280, "height": 900})
    _capture(page, "nouveau-projet")
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("() => document.documentElement.scrollWidth") <= 390
    _capture(page, "nouveau-projet-390")
    page.set_viewport_size({"width": 1440, "height": 900})
    form.get_by_role("button", name="Changer").click()
    expect(folder).to_be_focused()
    expect(sentence).to_be_hidden()
    folder.fill(str(root / "ailleurs"))
    name.fill("Site de la boulangerie d’été")
    expect(folder).to_have_value(str(root / "ailleurs"))
    folder.fill(str(target))

    form.get_by_role("button", name="Créer le projet").click()
    page.wait_for_url(lambda url: "project=" in url, wait_until="commit", timeout=60_000)
    page.wait_for_selector("body[data-ready='1']", timeout=30_000)
    assert page.evaluate("() => window.GrimoireWorkspace.space") == "assistant"
    assert (target / "project-context.yaml").is_file(), "le projet est vraiment créé"

    # La liste le montre, sans redémarrer le cockpit.
    open_scope_all(page)
    expect(page.locator(".pl-fleet .tbl-wrap .pl-name", has_text="Site de la boulangerie d’été")).to_be_visible()


@pytest.mark.parametrize("failed", ["standard", "doctor"])
def test_une_etape_ratee_se_dit_et_rien_n_est_coche_en_silence(fleet_workspace: Page, failed: str) -> None:
    page = fleet_workspace
    sent: list[dict[str, Any]] = []

    def unfinished(route: Route) -> None:
        sent.append(route.request.post_data_json)
        steps = [{"step": "init", "status": "done", "detail": ""}, {"step": failed, "status": "failed", "detail": "écriture refusée"}]
        route.fulfill(json={"slug": "demi", "run": {"ok": False, "steps": steps}})

    # Les suggestions portent sur le projet ouvert dans le cockpit, pas sur celui qui n'existe pas encore.
    needs = {"needs": [{"id": "ci", "label": "CI"}], "suggested": [{"id": "ci", "reason": "vu dans le projet ouvert"}]}
    page.route("**/api/needs*", lambda route: route.fulfill(json=needs))
    page.route("**/api/projects/create", unfinished)
    form = _open_form(page)
    form.get_by_label("Comment s’appelle ton projet ?").fill("Demi")
    form.get_by_role("button", name="Créer le projet").click()
    if failed == "standard":  # `doctor` ne crée rien : ce qu'il signale se lit dans le projet
        expect(form.get_by_role("status")).to_have_text("Le projet est créé, mais une étape a échoué : écriture refusée.")
        assert "scope=all" in page.url
        form.get_by_role("button", name="Ouvrir le projet").click()
    page.wait_for_url(lambda url: "project=demi" in url, wait_until="commit")
    assert sent[0]["needs"] == []


def test_un_dossier_deja_pris_s_ouvre_sans_rien_perdre(fleet_workspace: Page, served_fleet: tuple[str, Path]) -> None:
    _served, root = served_fleet
    # Un code qui existe déjà, mais que le cockpit ne connaît pas : la liste ne le montre pas.
    (root / "vieux-code" / ".git").mkdir(parents=True)
    form = _open_form(fleet_workspace)
    expect(form.get_by_role("button", name="Ouvrir ce projet")).to_be_hidden()
    form.get_by_label("Comment s’appelle ton projet ?").fill("Vieux code")
    form.get_by_role("button", name="Créer le projet").click()
    expect(form.get_by_role("status")).to_contain_text("Il y a déjà un projet dans ce dossier")
    # Ce qui est refusé se montre : on ne corrige pas ce qu'on ne voit pas.
    expect(form.get_by_label("Où le ranger sur cet ordinateur ?")).to_be_visible()
    expect(form.get_by_label("Où le ranger sur cet ordinateur ?")).to_have_value(str(root / "vieux-code"))
    expect(form.get_by_role("button", name="Créer le projet")).to_be_enabled()
    form.get_by_role("button", name="Ouvrir ce projet").click()
    fleet_workspace.wait_for_url(lambda url: "project=vieux-code" in url, wait_until="commit")
    fleet_workspace.wait_for_selector("body[data-ready='1']", timeout=30_000)
    expect(fleet_workspace.locator("#canvas")).to_contain_text("Grimoire")  # la suite : l'installer dans ce dossier
