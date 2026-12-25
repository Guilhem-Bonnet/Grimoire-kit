"""Chaque page du cockpit passe l'audit d'accessibilité automatique (WCAG 2.1, niveaux A et AA), en clair et en sombre."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api", reason="playwright absent — harnais e2e ignoré")

from playwright.sync_api import Browser

from ._axe import axe_path, violations

_WCAG = "{runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']}"


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_chaque_page_passe_l_audit(browser: Browser, served_cockpit: tuple[str, str], scheme: str) -> None:
    script = axe_path()
    base, slug = served_cockpit
    context = browser.new_context(
        viewport={"width": 1440, "height": 900}, reduced_motion="reduce", color_scheme=scheme, bypass_csp=True,
    )
    page = context.new_page()
    try:
        page.goto(f"{base}/workspace/index.html?project={slug}", wait_until="domcontentloaded")
        page.wait_for_selector("body[data-ready='1']", timeout=30_000)
        page.add_script_tag(path=str(script))
        sections = page.evaluate("() => Object.values(window.GrimoireWorkspace.sections).flat()")
        assert len(sections) > 6, sections
        found: dict[str, list[str]] = {}
        for section in sections:
            page.evaluate("(id) => { window.GrimoireWorkspace.goto(id); }", section)
            page.wait_for_function("(id) => window.GrimoireWorkspace.section === id", arg=section)
            page.wait_for_timeout(700)  # le contenu arrive après la rubrique
            if relevees := violations(page, _WCAG):
                found[section] = relevees
        assert found == {}
    finally:
        context.close()
