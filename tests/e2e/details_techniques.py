"""Allume « Afficher les détails techniques » : les parcours qui vérifient un détail le voient, avant et après navigation."""

from __future__ import annotations

from playwright.sync_api import Page

_ON = "localStorage.setItem('grimoire.workspace.technical-details', 'on')"


def avec_details_techniques(page: Page) -> Page:
    page.add_init_script(f"try {{ {_ON}; }} catch {{}}")
    if page.url.startswith("http"):
        page.evaluate(f"() => {{ {_ON}; document.documentElement.dataset.technical = 'on'; }}")
    return page


def ouvrir_avance(page: Page) -> None:
    """Déplie le groupe « Avancé » des rubriques, comme le ferait une personne."""
    closed = page.locator("#section-advanced[aria-expanded='false']")
    if closed.count():
        closed.click()


def ouvrir_filtres(page: Page) -> None:
    """Déplie les filtres de la Mémoire, comme le ferait une personne."""
    closed = page.locator(".kn-filter-toggle[aria-expanded='false']")
    if closed.count():
        closed.click()
