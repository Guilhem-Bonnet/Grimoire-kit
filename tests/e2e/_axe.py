"""axe-core pour les tests navigateur : où le trouver, et ce qu'il relève sur une page."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from playwright.sync_api import Page

_CACHES = (
    ".bun/install/cache/axe-core@*/axe.min.js",
    ".bun/install/cache/axe-core@*/axe.js",
    ".nvm/versions/node/*/lib/node_modules/**/axe-core/axe.min.js",
)


def axe_path() -> Path:
    """Le script axe-core du poste ou de la CI ; le test est sauté s'il n'y en a pas."""
    candidates = [Path(os.environ.get("GRIMOIRE_AXE_JS") or "-")]
    candidates += [found for pattern in _CACHES for found in Path.home().glob(pattern)]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    pytest.skip("axe-core introuvable : renseigne GRIMOIRE_AXE_JS")


def violations(page: Page, options: str, target: str = "document") -> list[str]:
    """Ce qu'axe-core relève sur *target*, une ligne par règle ; la page doit déjà porter le script."""
    found: list[str] = page.evaluate(
        f"async () => (await axe.run({target}, {options}))"
        ".violations.map(v => v.id + ' : ' + v.nodes.map(n => n.target.join(' ')).join(' | '))"
    )
    return found
