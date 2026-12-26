"""Cockpit simple : six entrées en mots courants, réglages rangés, détails techniques à la demande.

Un vrai cockpit, un projet neuf (sans tâche) avec l'Atelier allumé. Captures : ``GRIMOIRE_E2E_CAPTURES=<dossier>``.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from grimoire.tools import workspace_atelier

from .conftest import _alive, _free_port, _wait_ready

LABELS = ["Assistant", "À traiter", "Travail", "Projets", "Mémoire", "Réglages"]
ADVANCED = ["Agents", "Fichiers", "Parcours", "Outils reliés", "Fournisseurs", "Autonomie", "En test"]


def _serve(tmp_path_factory: pytest.TempPathFactory, label: str, *, atelier: bool) -> Iterator[str]:
    root = tmp_path_factory.mktemp(label) / "Cuisine du soir"
    root.mkdir()
    env = dict(os.environ, GRIMOIRE_COCKPIT_HOME=str(tmp_path_factory.mktemp(f"{label}-home")), GRIMOIRE_NO_COCKPIT="1", NO_COLOR="1")
    run = {"cwd": str(root), "env": env, "capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace", "check": False, "timeout": 180}
    subprocess.run(["git", "init", "-q"], cwd=str(root), check=False, capture_output=True)
    subprocess.run([sys.executable, "-m", "grimoire", "init", ".", "-y", "--name", root.name, "--backend", "local"], **run)
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip("`grimoire init` indisponible ici")
    subprocess.run([sys.executable, "-m", "grimoire", "cockpit", "add", str(root)], **run)
    if atelier:
        workspace_atelier.set_atelier(root, True)
    port = _free_port()
    process = subprocess.Popen(
        [sys.executable, "-m", "grimoire", "cockpit", "serve", "--project-root", str(root), "--port", str(port), "--no-open", "--no-refresh"],
        cwd=str(root), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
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
        assert not _alive(process.pid), f"cockpit survivant : pid {process.pid}"


@pytest.fixture(scope="module")
def cockpit(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    yield from _serve(tmp_path_factory, "simple", atelier=False)


@pytest.fixture(scope="module")
def cockpit_atelier(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    yield from _serve(tmp_path_factory, "simple-atelier", atelier=True)


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce", color_scheme="light")
    tab = context.new_page()
    try:
        yield tab
    finally:
        context.close()


def _open(page: Page, url: str, hash_: str) -> None:
    page.goto("about:blank")
    page.goto(f"{url}/workspace/index.html{hash_}", wait_until="domcontentloaded")
    page.wait_for_selector("body[data-ready='1']", timeout=30_000)


def _where(page: Page) -> list[str]:
    return page.evaluate("() => [window.GrimoireWorkspace.space, document.querySelector('#section-tabs [aria-selected=true]')?.dataset.section]")


def _tabs(page: Page) -> list[str]:
    return [t.strip().split("\n")[0] for t in page.locator("#section-tabs [role='tab']:visible").all_inner_texts()]


def _capture(page: Page, name: str) -> None:
    target = os.environ.get("GRIMOIRE_E2E_CAPTURES")
    if target:
        Path(target).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(target) / f"{name}.png"))


def test_six_entrees_en_mots_courants_et_les_rubriques(page: Page, cockpit: str) -> None:
    _open(page, cockpit, "#a-traiter")
    assert [t.strip() for t in page.locator("#spaces [role='tab'] .tab-lbl").all_inner_texts()] == LABELS
    page.locator("#tab-space-flotte").click()
    expect(page.locator("#section-tabs [role='tab']")).to_have_text(["Vue d'ensemble", "En direct", "Gérer les projets"])
    page.locator("#tab-space-savoir").click()
    page.get_by_role("button", name="Avancé").click()
    expect(page.locator("#section-tabs [role='tab']")).to_have_text(["Recherche", "Santé", "Rappel", "Carte 3D", "Journal"])
    page.get_by_role("button", name="Avancé").click()


def test_en_direct_se_lit_et_ses_boutons_tiennent_dans_leur_cadre(page: Page, cockpit: str) -> None:
    _open(page, cockpit, "#en-direct")
    canvas = page.locator("#canvas")
    expect(canvas).to_contain_text("Aucun assistant n’a travaillé depuis 4 h.")
    expect(canvas).to_contain_text("Chaque assistant apparaît ici dès qu’il travaille.")
    for group in canvas.locator(".seg").all():
        frame = group.bounding_box()
        for button in group.get_by_role("button").all():
            box = button.bounding_box()
            assert frame and box and box["height"] <= frame["height"], button.inner_text()


def test_reglages_arrive_sur_modeles_et_avance_replie_se_souvient(page: Page, cockpit: str) -> None:
    _open(page, cockpit, "#assistant")
    page.locator("#tab-space-configuration").click()
    page.wait_for_function("() => window.GrimoireWorkspace.space === 'configuration'")
    assert _where(page) == ["configuration", "modeles"]
    toggle = page.get_by_role("button", name="Avancé")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    assert _tabs(page) == ["Modèles", "Dépenses", "Apparence"]
    toggle.focus()
    page.keyboard.press("Enter")
    expect(toggle).to_have_attribute("aria-expanded", "true")
    assert _tabs(page) == ["Modèles", "Dépenses", "Apparence", *ADVANCED]
    _capture(page, "reglages-ouvert")
    _open(page, cockpit, "#configuration")
    expect(page.get_by_role("button", name="Avancé")).to_have_attribute("aria-expanded", "true")
    page.get_by_role("button", name="Avancé").click()
    _open(page, cockpit, "#configuration")
    expect(page.get_by_role("button", name="Avancé")).to_have_attribute("aria-expanded", "false")


@pytest.mark.parametrize(
    ("hash_", "space", "section", "tab"),
    [
        ("#flotte", "flotte", "flotte", "Vue d'ensemble"),
        ("#hotes", "configuration", "hotes", "Outils reliés"),
        ("#configuration/hotes", "configuration", "hotes", "Outils reliés"),
        ("#projets", "flotte", "projets", "Gérer les projets"),
        ("#configuration/projets", "flotte", "projets", "Gérer les projets"),
    ],
)
def test_un_ancien_lien_ouvre_toujours_la_bonne_page(page: Page, cockpit: str, hash_: str, space: str, section: str, tab: str) -> None:
    _open(page, cockpit, hash_)
    assert _where(page) == [space, section]
    expect(page.locator(f"#section-tabs [data-section='{section}']")).to_be_visible()
    assert page.locator(f"#section-tabs [data-section='{section}'] .tab-lbl").inner_text() == tab


def test_le_changement_de_page_s_annonce(page: Page, cockpit: str) -> None:
    _open(page, cockpit, "#a-traiter")
    page.locator("#tab-space-travail").click()
    expect(page.locator("#page-live")).to_have_text("Page Travail")
    page.locator("#tab-space-savoir").click()
    expect(page.locator("#page-live")).to_have_text("Page Mémoire, Recherche")


def test_details_techniques_eteints_puis_allumes(page: Page, cockpit: str) -> None:
    _open(page, cockpit, "#a-traiter")
    expect(page.locator("#statusbar > :visible:not(.sr-only)")).to_have_count(1)
    expect(page.locator("#st-theme")).to_be_visible()
    expect(page.locator(".space-head .at-formula")).to_be_hidden()
    _open(page, cockpit, "#configuration/preferences")
    box = page.get_by_role("checkbox", name="Afficher les détails techniques")
    expect(box).not_to_be_checked()
    # Ce que seule la barre du bas offrait reste atteignable ici.
    expect(page.locator("#canvas [data-pref='notify']")).to_be_visible()
    expect(page.locator("#canvas [data-pref='panels']")).to_be_visible()
    box.check()
    _open(page, cockpit, "#a-traiter")
    expect(page.locator(".space-head .at-formula")).to_be_visible()
    expect(page.locator("#st-kit")).to_be_visible()
    expect(page.locator("#st-density")).to_be_visible()
    _open(page, cockpit, "#configuration/preferences")
    page.get_by_role("checkbox", name="Afficher les détails techniques").uncheck()
    expect(page.locator("#st-kit")).to_be_hidden()


@pytest.mark.parametrize("width", [901, 1024, 1280, 1366, 1440, 1600])
@pytest.mark.parametrize("atelier", [False, True])
def test_rien_ne_se_chevauche_dans_la_barre_du_haut(page: Page, request: pytest.FixtureRequest, width: int, atelier: bool) -> None:
    url = request.getfixturevalue("cockpit_atelier" if atelier else "cockpit")
    page.set_viewport_size({"width": width, "height": 800})
    _open(page, url, "#configuration")
    if atelier:
        page.wait_for_selector("#tab-space-atelier")
    page.wait_for_timeout(600)  # le pouls et les compteurs ont posé leur texte
    overlaps = page.evaluate(
        """() => {
          const items = [...document.querySelectorAll('#brand, #project-chip, #autopilot-switch, #spaces .tab, #top-live, #palette-open')]
            .filter((el) => el.getClientRects().length)
            .map((el) => [el.id || el.textContent.trim(), el.getBoundingClientRect()]);
          const out = [];
          items.forEach(([a, r], i) => {
            if (r.left < -0.5 || r.right > innerWidth + 0.5) out.push(`${a} hors écran`);
            items.slice(i + 1).forEach(([b, s]) => {
              if (r.left < s.right - 0.5 && s.left < r.right - 0.5 && r.top < s.bottom - 0.5 && s.top < r.bottom - 0.5) out.push(`${a} / ${b}`);
            });
          });
          return out;
        }"""
    )
    _capture(page, f"barre-{width}-{'atelier' if atelier else 'sans'}")
    assert overlaps == []
    if width >= 1440:
        assert _hidden_names(page) == 0, "des noms d'entrées ont disparu"
    elif _hidden_names(page):
        # Un nom ne disparaît que s'il ne tient pas : au cran d'avant, la barre déborde.
        assert page.evaluate(
            """() => { const bar = document.getElementById('appbar'); const nav = bar.querySelector('.spaces-nav'); bar.dataset.fit = '2';
              return nav.scrollWidth > nav.clientWidth + 0.5 || bar.scrollWidth > bar.clientWidth + 0.5; }"""
        ), "des noms sont cachés alors qu'ils tiennent"
    names = page.locator("#spaces [role='tab']").evaluate_all("(tabs) => tabs.map((t) => t.getAttribute('aria-label'))")
    assert names[-1] == "Réglages" and all(names)


def _hidden_names(page: Page) -> int:
    return page.locator("#spaces [role='tab']").count() - page.locator("#spaces .tab .tab-lbl:visible").count()


@pytest.mark.parametrize("width", [1024, 1280])
def test_sans_atelier_ni_pilote_tous_les_noms_tiennent(page: Page, cockpit: str, width: int) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    _open(page, cockpit, "#assistant")
    page.evaluate("() => { document.getElementById('autopilot-switch').hidden = true; }")
    page.wait_for_timeout(600)
    _capture(page, f"noms-{width}")
    assert _hidden_names(page) == 0, "des noms d'entrées ont disparu alors que la place est libre"
    assert page.evaluate("() => { const b = document.getElementById('appbar'); return b.scrollWidth <= b.clientWidth + 0.5; }")


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (1280, 800), (1024, 768), (390, 844)])
@pytest.mark.parametrize("technical", ["off", "on"])
def test_le_selecteur_de_theme_se_voit_en_entier(page: Page, cockpit: str, width: int, height: int, technical: str) -> None:
    page.set_viewport_size({"width": width, "height": height})
    page.add_init_script(f"localStorage.setItem('grimoire.workspace.technical-details', '{technical}')")
    _open(page, cockpit, "#assistant")
    theme, bar = page.locator("#st-theme").bounding_box(), page.locator("#statusbar").bounding_box()
    assert theme and bar
    assert theme["y"] >= bar["y"] and theme["y"] + theme["height"] <= min(height, bar["y"] + bar["height"]), (theme, bar)


@pytest.mark.parametrize("atelier", [False, True])
def test_au_telephone_les_six_entrees_sont_visibles_et_nommees(page: Page, request: pytest.FixtureRequest, atelier: bool) -> None:
    url = request.getfixturevalue("cockpit_atelier" if atelier else "cockpit")
    page.set_viewport_size({"width": 390, "height": 844})
    _open(page, url, "#travail")
    if atelier:
        page.wait_for_selector("#tab-space-atelier")
    for label in LABELS:
        tab = page.locator(f"#spaces [role='tab'][aria-label^='{label}']")
        box = tab.bounding_box()
        assert box and box["x"] >= 0 and box["x"] + box["width"] <= 390.5, f"{label} hors écran : {box}"
        expect(tab.locator(".tab-lbl")).to_be_visible()
        assert tab.locator(".tab-lbl").evaluate("(el) => el.scrollWidth <= el.clientWidth + 1"), f"{label} tronqué"
    for button in page.locator("#rail .rail-btn:visible").all():
        assert button.locator(".rail-lbl").is_visible(), button.get_attribute("aria-label")
    _capture(page, f"telephone-travail-{'atelier' if atelier else 'sans'}")
    _open(page, url, "#assistant")
    expect(page.locator("#rail")).to_be_hidden()
    assert page.evaluate("() => document.documentElement.scrollWidth <= 390")


def test_un_etat_vide_dit_quoi_faire(page: Page, cockpit: str) -> None:
    _open(page, cockpit, "#a-traiter")
    expect(page.locator("#canvas")).to_contain_text("Rien à décider.")
    _open(page, cockpit, "#travail")
    expect(page.locator("#canvas")).to_contain_text("Aucune tâche.")
    expect(page.locator("#canvas")).to_contain_text("Dis à l'assistant ce que tu veux faire")
    _capture(page, "vide-travail")
    page.locator("#canvas [data-empty-action]", has_text="Parler à l'assistant").click()
    page.wait_for_function("() => window.GrimoireWorkspace.space === 'assistant'")
