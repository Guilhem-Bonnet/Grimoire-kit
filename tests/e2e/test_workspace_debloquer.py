"""Donner ce qui manque sur place : la réponse part en consigne, puis la tâche repart.

Chaque test a sa tâche bloquée : le serveur est partagé par le module.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("playwright.sync_api", reason="playwright absent — harnais e2e ignoré")

from playwright.sync_api import Browser, Page, Request, Route, expect

from .conftest import _alive, _free_port, _wait_ready
from .test_workspace_a_traiter_p32 import _block, _grimoire, _init, _task

HOME_NAME, OTHER_NAME = "Atelier Sud", "Studio Est"
TITLES = ["Choisir la photo", "Rédiger le menu", "Fixer les horaires", "Trouver le logo", "Écrire l'accueil"]
OTHER_TITLE, OTHER_CARD = "Valider la carte", "Commander les menus"
FIELD = "Donne ce qui manque"
BUTTON = "Envoyer et débloquer"


@pytest.fixture(scope="module")
def served(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, Any]]:
    base = tmp_path_factory.mktemp("debloquer")
    env = {**os.environ, "GRIMOIRE_COCKPIT_HOME": str(tmp_path_factory.mktemp("cockpit-debloquer")), "NO_COLOR": "1"}
    env.pop("GRIMOIRE_TASK_ID", None)
    home, other = base / HOME_NAME, base / OTHER_NAME
    _init(home, HOME_NAME, env)
    _init(other, OTHER_NAME, env)
    tasks = {}
    for folder, title in [(home, title) for title in TITLES] + [(other, OTHER_TITLE), (other, OTHER_CARD)]:
        tasks[title] = _task(folder, title, env)
        _block(folder, tasks[title], "il manque une information", env)
    for folder in (home, other):
        _grimoire(base, "cockpit", "add", str(folder), env=env)
    registry = json.loads((Path(env["GRIMOIRE_COCKPIT_HOME"]) / "registry.json").read_text(encoding="utf-8"))
    slugs = {Path(entry["path"]).name: str(entry["slug"]) for entry in registry}
    port = _free_port()
    process = subprocess.Popen(
        [sys.executable, "-m", "grimoire", "cockpit", "serve", "--project-root", str(home), "--port", str(port),
         "--no-open", "--no-refresh"],
        cwd=str(home), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        _wait_ready(port, time.monotonic() + 60)
        yield {"url": f"http://127.0.0.1:{port}", "home": slugs[HOME_NAME], "other": slugs[OTHER_NAME], "tasks": tasks,
               "roots": {HOME_NAME: home, OTHER_NAME: other}, "env": env}
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
        assert not _alive(process.pid), f"cockpit survivant : pid {process.pid}"


def _open(browser: Browser, served: dict[str, Any], suffix: str, *, width: int = 1280) -> Page:
    context = browser.new_context(viewport={"width": width, "height": 900}, reduced_motion="reduce")
    page = context.new_page()
    page.goto(f"{served['url']}/workspace/index.html{suffix}", wait_until="domcontentloaded")
    page.wait_for_selector("body[data-ready='1']", timeout=30_000)
    return page


def _writes(page: Page) -> list[tuple[str, str, dict[str, Any]]]:
    """Les gestes partis sur une tâche, dans l'ordre : (geste, adresse, corps)."""
    seen: list[tuple[str, str, dict[str, Any]]] = []

    def note(request: Request) -> None:
        action = request.url.split("?")[0].rsplit("/", 1)[-1]
        if request.method == "POST" and action in ("comment", "move"):
            seen.append((action, request.url, request.post_data_json or {}))

    page.on("request", note)
    return seen


def _pick(page: Page, title: str) -> None:
    page.locator(".at-row", has=page.locator(".at-title", has_text=title)).locator(".at-title").click()
    expect(page.locator("#inspector-body .at-detail h3")).to_have_text(title)


def _capture(page: Page, name: str) -> None:
    folder = os.environ.get("GRIMOIRE_E2E_CAPTURES")
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(folder) / f"{name}.png"), full_page=True)


@pytest.mark.parametrize(("scope", "title"), [("home", TITLES[0]), ("all", OTHER_TITLE)])
def test_a_traiter_envoie_le_message_puis_fait_repartir(browser: Browser, served: dict[str, Any], scope: str, title: str) -> None:
    page = _open(browser, served, f"?project={served['home']}#a-traiter" if scope == "home" else "?scope=all#a-traiter")
    writes = _writes(page)
    page.locator(".at-row", has_text=title).get_by_role("link", name="Débloquer").click()
    detail = page.locator("#inspector-body .at-detail")
    expect(detail.locator("h3")).to_have_text(title)
    expect(detail.get_by_label(FIELD)).to_be_focused()
    expect(detail.get_by_role("link", name="Voir la tâche")).to_have_class("btn at-act")
    _capture(page, f"debloquer-a-traiter-{scope}")
    detail.get_by_label(FIELD).fill("La photo est dans le dossier partagé.")
    detail.get_by_role("button", name=BUTTON).click()
    expect(page.locator("#toast")).to_contain_text("C’est noté : la tâche repart.")
    expect(page.locator(".at-row", has_text=title)).to_have_count(0)  # ni bloquée, ni « consigne à lire » : c'est fait
    assert [action for action, _url, _body in writes] == ["comment", "move"]
    assert writes[0][2]["text"] == "La photo est dans le dossier partagé."
    assert writes[0][2]["kind"] == "directive"
    assert writes[1][2]["to"] == "ready"
    if scope == "all":
        assert all(f"project={served['other']}" in url for _action, url, _body in writes)
    page.context.close()


def test_champ_vide_passage_refuse_second_essai_et_saisie_gardee(browser: Browser, served: dict[str, Any]) -> None:
    title = TITLES[1]
    page = _open(browser, served, f"?project={served['home']}#a-traiter")
    writes = _writes(page)
    _pick(page, title)
    detail = page.locator("#inspector-body .at-detail")
    field, button = detail.get_by_label(FIELD), detail.get_by_role("button", name=BUTTON)

    button.click()
    expect(detail.get_by_role("status")).to_have_text("Écris d’abord ce qui manque.")
    expect(field).to_be_focused()
    assert writes == []

    # Un redessin du pouls (une nouvelle tâche bloquée apparaît) garde le texte et le curseur.
    field.fill("Le menu change le lundi.")
    field.evaluate("el => el.setSelectionRange(3, 3)")
    env, root = served["env"], served["roots"][HOME_NAME]
    _block(root, _task(root, "Arrivée pendant la saisie", env), "rien", env)
    expect(page.locator(".at-row", has_text="Arrivée pendant la saisie")).to_have_count(1, timeout=30_000)
    expect(field).to_have_value("Le menu change le lundi.")
    expect(field).to_be_focused()
    assert field.evaluate("el => el.selectionStart") == 3

    def refuse(route: Route) -> None:
        route.fulfill(json={"blocked": True, "refusals": [{"evidence": "x", "reason": "il manque une relecture"}]})

    page.route("**/move*", refuse)
    button.click()
    expect(detail.get_by_role("status")).to_have_text(
        "Ta réponse est enregistrée, mais la tâche reste bloquée : il manque une relecture."
    )
    page.unroute("**/move*")
    button.click()
    expect(page.locator("#toast")).to_contain_text("C’est noté : la tâche repart.")
    assert [action for action, _url, _body in writes] == ["comment", "move", "move"]
    page.context.close()


def test_sans_reseau_rien_n_est_perdu_et_un_nouvel_essai_envoie_tout(browser: Browser, served: dict[str, Any]) -> None:
    title = TITLES[4]
    page = _open(browser, served, f"?project={served['home']}#a-traiter")
    _pick(page, title)
    detail = page.locator("#inspector-body .at-detail")
    page.route("**/comment*", lambda route: route.abort())
    detail.get_by_label(FIELD).fill("Bienvenue chez nous.")
    detail.get_by_role("button", name=BUTTON).click()
    expect(detail.get_by_role("status")).to_contain_text("Échec")
    expect(detail.get_by_label(FIELD)).to_have_value("Bienvenue chez nous.")
    page.unroute("**/comment*")
    writes = _writes(page)
    detail.get_by_role("button", name=BUTTON).click()
    expect(page.locator("#toast")).to_contain_text("C’est noté : la tâche repart.")
    assert [action for action, _url, _body in writes] == ["comment", "move"]
    page.context.close()


def test_la_fiche_en_vue_tous_les_projets_ecrit_dans_le_bon_projet(browser: Browser, served: dict[str, Any]) -> None:
    page = _open(browser, served, "?scope=all#a-traiter")
    writes = _writes(page)
    _pick(page, OTHER_CARD)
    page.locator("#inspector-body").get_by_role("link", name="Voir la tâche").click()
    card = page.locator("[data-role='gate-card']")
    card.get_by_label(FIELD).fill("Vingt exemplaires.")
    card.get_by_role("button", name=BUTTON).click()
    expect(page.locator("#toast")).to_contain_text("C’est noté : la tâche repart.")
    assert [action for action, _url, _body in writes] == ["comment", "move"]
    assert all(f"project={served['other']}" in url for _action, url, _body in writes)
    assert page.evaluate("() => window.GrimoireWorkspace.scope.all") is True
    page.context.close()


def test_la_fiche_a_le_formulaire_en_premier_et_un_double_clic_n_envoie_qu_une_fois(
    browser: Browser, served: dict[str, Any]
) -> None:
    task = served["tasks"][TITLES[2]]
    page = _open(browser, served, f"?project={served['home']}#travail?task={task}")
    writes = _writes(page)
    card = page.locator("[data-role='gate-card']")
    expect(card.locator("button:visible")).to_have_text([BUTTON, "C’est réglé : débloquer", "En parler à l’assistant"])
    expect(card.locator("button.pri:visible")).to_have_text([BUTTON])
    _capture(page, "debloquer-fiche")
    card.get_by_label(FIELD).fill("Ouvert de 8 h à 19 h.")
    card.get_by_role("button", name=BUTTON).dblclick()
    expect(page.locator("#toast")).to_contain_text("C’est noté : la tâche repart.")
    expect(card.get_by_label(FIELD)).to_have_count(0)
    assert [action for action, _url, _body in writes] == ["comment", "move"]
    page.context.close()


def test_sur_un_telephone_le_formulaire_s_atteint_et_tient(browser: Browser, served: dict[str, Any]) -> None:
    title = TITLES[3]
    page = _open(browser, served, f"?project={served['home']}#a-traiter", width=390)
    page.locator(".at-row", has_text=title).get_by_role("link", name="Débloquer").click()
    detail = page.locator("#inspector-body")
    field = detail.get_by_label(FIELD)
    expect(field).to_be_focused()

    def fits() -> None:
        expect(field).to_be_in_viewport()
        assert page.evaluate("() => document.documentElement.scrollWidth") <= 390
        box = field.bounding_box()
        assert box is not None
        assert box["x"] >= 0
        assert box["x"] + box["width"] <= 390
        assert detail.get_by_role("button", name=BUTTON).bounding_box()["height"] >= 44
        assert field.evaluate("el => el.clientHeight >= 2 * parseFloat(getComputedStyle(el).lineHeight)"), "deux lignes"
        # Le bouton suit le champ, et le reste du détail suit le bouton : pas de vide au milieu.
        gap = field.evaluate(
            "el => el.closest('form').getBoundingClientRect().bottom - el.closest('form').querySelector('[type=submit]').getBoundingClientRect().bottom"
        )
        assert gap < 60

    fits()
    _capture(page, "debloquer-a-traiter-390")
    page.goto(f"{served['url']}/workspace/index.html?project={served['home']}#travail?task={served['tasks'][title]}")
    page.get_by_role("button", name="Détail").click()
    fits()
    _capture(page, "debloquer-fiche-390")
    page.context.close()
