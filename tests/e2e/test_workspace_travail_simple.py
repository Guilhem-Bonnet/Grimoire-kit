"""Travail, page simple : où en est ce que j'ai demandé ?

Détails techniques éteints (défaut), la page dit en mots simples ; allumés, tout le reste revient. Un vrai
``grimoire serve`` sur un projet qui porte des tâches dans chaque état.
Captures : ``GRIMOIRE_E2E_CAPTURES=<dossier>``.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from .conftest import _alive, _free_port, _wait_ready

TECH = "localStorage.setItem('grimoire.workspace.technical-details', 'on')"
def _seed(root: Path) -> None:
    from grimoire.missions.lease import LeaseFile, lease_path, write_lease
    from grimoire.missions.schemas import TaskState
    from grimoire.missions.service import TaskService

    service = TaskService(root)
    now = datetime.now(UTC)

    def add(title: str, *, owner: str = "guilhem", ready: bool = True) -> str:
        return service.add(title, ("La liste se coche d'un doigt", "Elle reste après fermeture"), owner=owner, actor="t", ready=ready).task.id

    def held(title: str, renewed_ago_s: int, session: str) -> str:
        tid = add(title)
        service.claim(tid, "kit-dev", host="host-claude-code-cli")
        service.attach_session(tid, session, session_host="claude-code-cli", actor="kit-dev")
        task = service.ledger.get_task(tid)
        assert task is not None and task.claim is not None
        renewed = (now - timedelta(seconds=renewed_ago_s)).isoformat()
        write_lease(lease_path(service.ledger._root, tid), LeaseFile(tid, task.claim.lease_epoch, renewed, ttl_seconds=1200))
        return tid

    add("Ajouter la liste de courses", ready=False)
    add("Corriger le minuteur de cuisson", owner="")
    held("Ranger les recettes par saison", 120, "aaaaaaaa-0000-4000-8000-00000000000a")
    held("Imprimer le menu de la semaine", 720, "bbbbbbbb-0000-4000-8000-00000000000b")
    blocked = add("Envoyer la liste par courriel")
    service.ledger.transition_task(blocked, TaskState.BLOCKED, reason="il manque l'adresse")
    asked = held("Choisir les couleurs du livret", 60, "cccccccc-0000-4000-8000-00000000000c")
    service.ask(asked, "Plutôt vert ou plutôt orange ?", "kit-dev", options=("Vert", "Orange"))
    review = held("Calculer les quantités pour six", 30, "dddddddd-0000-4000-8000-00000000000d")
    service.ledger.transition_task(review, TaskState.RUNNING)
    service.ledger.transition_task(review, TaskState.NEEDS_VERIFICATION)


@pytest.fixture(scope="module")
def url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    root = tmp_path_factory.mktemp("travail-simple") / "Cuisine du soir"
    root.mkdir()
    env = dict(os.environ, GRIMOIRE_COCKPIT_HOME=str(tmp_path_factory.mktemp("travail-simple-home")), NO_COLOR="1")
    subprocess.run(["git", "init", "-q"], cwd=str(root), check=False, capture_output=True)
    subprocess.run(
        [sys.executable, "-m", "grimoire", "init", ".", "-y", "--name", root.name, "--backend", "local"],
        cwd=str(root), env=env, check=False, capture_output=True, timeout=180,
    )
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip("`grimoire init` indisponible ici")
    _seed(root)
    port = _free_port()
    process = subprocess.Popen(
        [sys.executable, "-m", "grimoire", "serve", "--project-root", str(root), "--port", str(port), "--no-open"],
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
        assert not _alive(process.pid)


def _open(browser: Browser, url: str, *, technical: bool = False, hash_: str = "#travail", scheme: str = "light", width: int = 1440) -> Page:
    context = browser.new_context(viewport={"width": width, "height": 900 if width > 500 else 844}, reduced_motion="reduce", color_scheme=scheme)  # type: ignore[arg-type]
    if technical:
        context.add_init_script(TECH)
    page = context.new_page()
    page.goto(f"{url}/workspace/index.html{hash_}", wait_until="domcontentloaded")
    page.wait_for_selector("body[data-ready='1']", timeout=30_000)
    page.wait_for_selector(".ex-card, .ex-list tbody tr", timeout=20_000)
    return page


@pytest.fixture
def opened(browser: Browser, url: str) -> Iterator:  # type: ignore[type-arg]
    pages: list[Page] = []

    def make(**options: object) -> Page:
        pages.append(_open(browser, url, **options))  # type: ignore[arg-type]
        return pages[-1]

    yield make
    for page in pages:
        page.context.close()


def _capture(page: Page, name: str) -> None:
    target = os.environ.get("GRIMOIRE_E2E_CAPTURES")
    if target:
        Path(target).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(target) / f"{name}.png"))


def _card(page: Page, title: str):  # type: ignore[no-untyped-def]
    return page.locator(".ex-card", has_text=title)


def _tabs(page: Page) -> list[str]:
    return [t.split("\n")[0] for t in page.locator("#view-seg button:visible").all_inner_texts()]


def test_l_en_tete_et_les_colonnes_en_mots_simples(opened) -> None:  # type: ignore[no-untyped-def]
    page = opened()
    assert _tabs(page) == ["Tableau", "Liste"]
    expect(page.locator("[data-role='presence-filter']")).to_be_hidden()
    expect(page.locator("[data-role='ask-me']")).to_contain_text("Attend ma réponse")
    expect(page.locator(".ex-col-title > span:nth-child(2)")).to_have_text(["À faire", "En cours", "À vérifier", "Fait"])
    expect(page.locator(".ex-col-gate:visible")).to_have_count(0)
    expect(page.locator(".ex-col[data-group='done']")).to_contain_text("Rien ici")
    assert page.locator(".ex-col[data-group='done'] .ex-col-title").inner_text().strip() == "Fait"
    colors = page.locator(".ex-col[data-group='todo'] .ex-col-title").evaluate(
        "(t) => [getComputedStyle(t.querySelector('.mono')).color, getComputedStyle(document.documentElement).getPropertyValue('--rub')]"
    )
    assert colors[0] != "rgb(180, 35, 24)" and colors[0]


def test_un_lien_ouvre_une_vue_de_specialiste_et_son_onglet_se_voit(opened) -> None:  # type: ignore[no-untyped-def]
    page = opened(hash_="#travail?view=board8")
    assert _tabs(page) == ["Tableau", "Huit colonnes", "Liste"]


def test_la_carte_dit_le_titre_qui_et_ce_qui_se_passe(opened) -> None:  # type: ignore[no-untyped-def]
    page = opened()
    card = _card(page, "Ajouter la liste de courses")
    expect(card.locator("[data-role='owner']")).to_contain_text("Demandée par guilhem, ")
    expect(card.locator("[data-role='presence']")).to_have_text("Personne n’y travaille")
    for hidden in (".ex-card-top", "[data-role='next-moves']", ".ex-card-meta", "[data-role='card-age']"):
        expect(card.locator(hidden)).to_be_hidden()
    assert card.locator(":scope > :visible").first.inner_text() == "Ajouter la liste de courses"
    expect(_card(page, "minuteur").locator("[data-role='owner']")).to_contain_text("Demandée ")
    expect(_card(page, "recettes par saison").locator("[data-role='presence']")).to_contain_text("En cours, dernier signe il y a 2 min")
    expect(_card(page, "menu de la semaine").locator("[data-role='presence']")).to_have_text("Sans nouvelles depuis 12 min")
    expect(_card(page, "couleurs du livret").locator("[data-role='waiting']")).to_have_text("Attend ta réponse : Plutôt vert ou plutôt orange ?")
    expect(_card(page, "quantités pour six").locator("[data-role='presence']")).to_have_text("Travail fini, à vérifier")
    expect(_card(page, "quantités pour six").locator("[data-role='missing-condition']")).to_contain_text("Il manque")
    page.locator("[data-role='blocked-count']").click()
    expect(_card(page, "par courriel").locator("[data-role='blocked']")).to_have_text("Bloquée : il manque l'adresse")
    clipped = page.locator(".ex-card *").evaluate_all(
        "(nodes) => nodes.filter((n) => n.offsetParent && n.scrollWidth > n.clientWidth + 1 && getComputedStyle(n).overflow !== 'visible').map((n) => n.textContent)"
    )
    assert clipped == []


@pytest.mark.parametrize("title", ["Ajouter la liste de courses", "quantités pour six", "recettes par saison"])
def test_le_detail_se_lit_sans_defiler(opened, title: str) -> None:  # type: ignore[no-untyped-def]
    page = opened()
    _card(page, title).click()
    body = page.locator("#inspector-body")
    expect(body.locator("[data-role='acceptance-block']")).to_contain_text("La liste se coche d'un doigt")
    for role in ("gates", "evidence-block", "session-block", "last-events", "task-ages"):
        for node in body.locator(f"[data-role='{role}']").all():
            expect(node).to_be_hidden()
    expect(body.locator("[data-role='priority']")).to_be_hidden()
    assert body.evaluate("(el) => el.scrollHeight - el.clientHeight") <= 1
    _capture(page, f"eteint-detail-{title.split()[0].lower()}")


def test_la_liste_montre_quatre_colonnes(opened) -> None:  # type: ignore[no-untyped-def]
    page = opened(hash_="#travail?view=liste")
    assert [h for h in page.locator(".ex-list th:visible").all_inner_texts() if h] == ["Tâche", "État", "Demandée par", "Depuis"]
    assert page.locator(".ex-list tbody tr").first.locator("td:visible").count() == 5  # les quatre et les actions


def test_les_details_techniques_allumes_montrent_tout(opened) -> None:  # type: ignore[no-untyped-def]
    page = opened(technical=True)
    assert _tabs(page) == ["Tableau", "Huit colonnes", "Liste", "Sessions", "Chronologie", "Décisions"]
    expect(page.locator("[data-role='presence-filter']")).to_be_visible()
    expect(page.locator(".ex-col-gate").first).to_be_visible()
    card = _card(page, "Ajouter la liste de courses")
    for shown in (".ex-card-top", "[data-role='next-moves']", ".ex-card-meta", "[data-role='card-age']"):
        expect(card.locator(shown)).to_be_visible()
    expect(card.locator("[data-role='presence']")).to_have_text("Personne n’y travaille")
    card.click()
    for role in ("gates", "evidence-block", "session-block", "last-events"):
        expect(page.locator(f"#inspector-body [data-role='{role}']")).to_be_visible()


def test_au_telephone_le_rail_ne_propose_que_ce_qui_a_quelque_chose_a_montrer(opened) -> None:  # type: ignore[no-untyped-def]
    page = opened(width=390)
    expect(page.locator("#rail")).to_be_hidden()
    _card(page, "Ajouter la liste de courses").click()
    expect(page.locator("#rail .rail-btn[data-panel='inspector']")).to_be_visible()
    for panel in ("evidence", "dock"):
        expect(page.locator(f"#rail .rail-btn[data-panel='{panel}']")).to_be_hidden()
    full = opened(width=390, technical=True)
    for panel in ("evidence", "inspector", "dock"):
        expect(full.locator(f"#rail .rail-btn[data-panel='{panel}']")).to_be_visible()


@pytest.mark.parametrize("technical", [False, True])
@pytest.mark.parametrize(("scheme", "width"), [("light", 1440), ("dark", 1440), ("light", 390)])
def test_captures(opened, scheme: str, width: int, technical: bool) -> None:  # type: ignore[no-untyped-def]
    prefix = f"{'allume' if technical else 'eteint'}-{scheme}-{width}"
    page = opened(scheme=scheme, width=width, technical=technical)
    assert page.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 1
    _capture(page, f"{prefix}-tableau")
    _card(page, "Calculer les quantités" if width > 500 else "Ajouter la liste").dispatch_event("click")
    expect(page.locator("#inspector-body [data-role='acceptance-block']")).to_be_attached()
    if width <= 500 and not page.locator("#inspector-body [data-role='acceptance-block']").is_visible():
        page.locator("#rail .rail-btn[data-panel='inspector']").click()
    _capture(page, f"{prefix}-detail")
    page.goto("about:blank")
    liste = opened(scheme=scheme, width=width, technical=technical, hash_="#travail?view=liste")
    _capture(liste, f"{prefix}-liste")


def test_l_etat_garde_le_mot_du_tableau_et_les_details_ajoutent_la_colonne_fine(opened) -> None:  # type: ignore[no-untyped-def]
    for technical, proposed in ((False, "À faire"), (True, "À faire · Proposée")):
        liste = opened(technical=technical, hash_="#travail?view=liste")
        row = liste.locator(".ex-list tbody tr", has_text="Ajouter la liste de courses")
        expect(row.locator("td").nth(1)).to_have_text(proposed, use_inner_text=True)
        liste.goto("about:blank")
        page = opened(technical=technical)
        _card(page, "Ajouter la liste de courses").click()
        expect(page.locator("#inspector-body .ex-insp-head .badge")).to_have_text(proposed, use_inner_text=True)
        page.goto("about:blank")


def test_les_pastilles_de_presence_parlent_comme_les_cartes(opened) -> None:  # type: ignore[no-untyped-def]
    page = opened(technical=True)
    words = [c.split("\n")[0].strip() for c in page.locator("[data-role='presence-filter'] button.chip").all_inner_texts()]
    assert [w.rstrip("0123456789 ") for w in words] == ["Dernier signe récent", "Sans nouvelles", "Interrompue", "Bloquée", "Personne n’y travaille"]


def test_un_passage_declare_donne_son_bouton_reglage_eteint(opened) -> None:  # type: ignore[no-untyped-def]
    # `grimoire init` ne déclare aucune porte : on rend au détail le passage qu'un projet au standard déclare.
    page = opened()

    def declared(route) -> None:  # type: ignore[no-untyped-def]
        response = route.fetch()
        route.fulfill(response=response, json={**response.json(), "next_moves_require": {"ready": ["acceptance_criteria"]}})

    page.route(re.compile(r".*/api/workspace/tasks/GAO-ajouter[^/?]*(\?.*)?$"), declared)
    _card(page, "Ajouter la liste de courses").click()
    body = page.locator("#inspector-body")
    expect(body.get_by_role("button", name="Marquer prête")).to_be_visible()
    expect(body.locator("[data-role='gates']")).to_be_hidden()
    assert body.evaluate("(el) => el.scrollHeight - el.clientHeight") <= 1
    _capture(page, "eteint-detail-bouton")
