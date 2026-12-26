"""La Flotte de Piloter ne rebalaye pas tout le registre à chaque changement
de projet (issue #510 point 5), et ne fait plus qu'UN appel réseau pour la
lire (issue #541, suite du backend #542).

Cas réel initial : chaque changement de projet dans le cockpit lançait ``GET
/api/health`` + ``GET /api/memory/status`` pour CHAQUE projet du registre
(34 requêtes pour 17 projets, 20 pour 10, sur les neuf projets réels de
Guilhem). Un premier correctif (issue #510 point 5) avait ajouté un cache
mémoire par slug (60 s) pour absorber les affichages répétés de la Flotte
dans une même session, mais le fan-out lui-même — un appel par projet à
chaque cache froid — restait entier. PR #542 (backend) puis celle-ci
(front) le remplacent par un unique ``GET /api/fleet``
(``grimoire.tools.project_health.fleet_status``) qui calcule les N entrées
en parallèle côté serveur. Sélectionner un projet (cliquer une ligne) continue de n'utiliser que
``loadSheet`` — un seul appel pour ce projet précis, ``GET
/api/health?project=<slug>`` jusqu'à l'issue #548, ``GET
/api/workspace/sheet?project=<slug>`` depuis (l'agrégation qui remplace les
sept appels que ``loadSheet`` faisait un par un pour une fiche projet) —
cette fonction ne touche jamais la Flotte.
"""

from __future__ import annotations

from playwright.sync_api import Browser, Page

from .details_techniques import avec_details_techniques


def _sheet_requests(page: Page) -> list[str]:
    """Écoute et rend la liste live des requêtes `/api/workspace/sheet` observées."""
    seen: list[str] = []
    page.on("request", lambda req: seen.append(req.url) if "/api/workspace/sheet" in req.url else None)
    return seen


def _fleet_requests(page: Page) -> list[str]:
    """Écoute et rend la liste live des requêtes `/api/fleet` observées."""
    seen: list[str] = []
    page.on("request", lambda req: seen.append(req.url) if "/api/fleet" in req.url else None)
    return seen


def test_le_changement_de_projet_n_interroge_que_le_projet_cible(
    browser: Browser, served_cockpit_triple: tuple[str, str, str, str]
) -> None:
    """Critère d'acceptation de l'issue, à la lettre : un registre de 3 projets
    jetables, un changement de projet -> 1 requête `/api/workspace/sheet`, pas 3."""
    served, _slug_a, slug_b, _slug_c = served_cockpit_triple
    context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
    page = context.new_page()
    avec_details_techniques(page)
    try:
        page.goto(f"{served}/workspace/index.html?scope=all#flotte", wait_until="domcontentloaded")
        page.wait_for_selector("body[data-ready='1']", timeout=30_000)
        page.wait_for_function("() => window.GrimoireWorkspace.module === 'piloter'")

        # Portée « Tous les projets » : le chargement initial lit les 3 projets
        # en UN appel `/api/fleet` (#541) — un coût attendu et non mesuré
        # ici, qui n'a rien à voir avec le défaut de l'issue.
        page.wait_for_selector(".tbl tbody tr")
        assert page.locator(".tbl tbody tr").count() == 3

        # Le changement de projet lui-même : cliquer la ligne d'un AUTRE
        # projet change la portée (P31) et ouvre sa fiche. Le compteur
        # n'écoute qu'à partir d'ici, rechargement compris.
        seen = _sheet_requests(page)
        fleet = _fleet_requests(page)
        page.locator(".tbl tbody tr", has_text=slug_b).first.click()
        page.wait_for_url(f"**project={slug_b}**")
        page.wait_for_selector("body[data-ready='1']", timeout=30_000)
        page.wait_for_selector("button:has-text('Voir la mise à jour')")
        assert fleet == [], f"la fiche d'un projet a relu la flotte : {fleet}"

        # Depuis #1243 la fiche se charge par sections : les sous-vues rapides, puis les agents, puis les
        # propositions — trois appels, tous pour CE projet, jamais un par projet de la flotte.
        page.wait_for_load_state("networkidle")
        assert len(seen) == 3 and all(f"project={slug_b}" in url for url in seen), (
            f"changement de projet : {len(seen)} requête(s) /api/workspace/sheet, attendu 3 sections du seul "
            f"projet {slug_b} (pas une par projet) — {seen}"
        )
    finally:
        context.close()


def test_revenir_sur_la_flotte_sert_le_cache_dans_la_fenetre_de_60s(
    browser: Browser, served_cockpit_triple: tuple[str, str, str, str]
) -> None:
    """Un aller-retour Flotte -> autre espace -> Flotte ne doit pas relancer le
    balayage complet tant que le cache (60 s) n'a pas expiré : c'est
    justement ce qui produisait les 34 requêtes constatées sur 17 projets.
    Depuis P31, ouvrir la fiche d'un projet change la portée (rechargement) ;
    l'aller-retour qui reste dans la page est celui entre espaces.
    « Rafraîchir les projets » reste la façon explicite de le court-circuiter —
    en UN appel `/api/fleet` (#541), plus jamais 3 `/api/health` séparés."""
    served = served_cockpit_triple[0]
    context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
    page = context.new_page()
    avec_details_techniques(page)
    try:
        page.goto(f"{served}/workspace/index.html?scope=all#flotte", wait_until="domcontentloaded")
        page.wait_for_selector("body[data-ready='1']", timeout=30_000)
        page.wait_for_function("() => window.GrimoireWorkspace.module === 'piloter'")
        page.wait_for_selector(".tbl tbody tr")

        page.evaluate("() => window.GrimoireWorkspace.goto('travail')")
        page.wait_for_function("() => window.GrimoireWorkspace.module === 'executer'")

        seen = _fleet_requests(page)
        page.evaluate("() => window.GrimoireWorkspace.goto('flotte')")
        page.wait_for_selector(".tbl tbody tr")

        assert seen == [], (
            f"retour sur la Flotte dans la fenêtre de cache : {len(seen)} requête(s) /api/fleet "
            f"inattendue(s) — {seen}"
        )

        # « Rafraîchir les projets » reste la façon explicite de forcer le
        # balayage complet malgré le cache — un seul appel `/api/fleet`
        # (#541), jamais 3 `/api/health`.
        seen_refresh = _fleet_requests(page)
        page.locator("button", has_text="Rafraîchir les projets").click()
        page.wait_for_timeout(500)
        page.wait_for_selector(".tbl tbody tr")

        assert len(seen_refresh) == 1, (
            f"« Rafraîchir les projets » : {len(seen_refresh)} requête(s) /api/fleet, attendu 1 — {seen_refresh}"
        )
    finally:
        context.close()
