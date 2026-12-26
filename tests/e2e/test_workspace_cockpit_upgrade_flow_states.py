"""États de `POST /api/projects/update` que Piloter doit distinguer.

`tests/e2e/test_workspace_cockpit_update_route.py` et `tests/e2e/
test_workspace_cockpit_upgrade_flow.py` prouvent déjà le chemin heureux
(aperçu, confirmer → proposition visible). Ce module cible deux états
précis, réels dans le code de `src/grimoire/tools/project_update.py` et
`src/grimoire/cli/cmd_cockpit.py`, restés sans test navigateur :

- un aperçu qui échoue (le bouton se réactive, l'erreur est lisible) ;
- une confirmation dont le run se solde par ``state: "upgraded-but-failed"``
  — un état nommé explicitement par le flow, distinct d'un échec générique,
  et pour lequel le backend joint déjà `report`/`proposals` (voir le
  docstring de ``_run_upgrade_flow``).

Les deux scénarios interceptent la réponse HTTP (``page.route``) plutôt que
de casser réellement le flow `grimoire upgrade-flow run` : plus rapide,
déterministe, et suffisant puisque ce qui est sous test ici est le rendu de
Piloter face à une forme de réponse donnée, pas le moteur du flow lui-même
(déjà couvert par ``tests/unit/test_project_update.py`` et
``tests/unit/test_project_upgrade.py``).
"""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import Page, Route

from .details_techniques import avec_details_techniques

pytest.importorskip("playwright.sync_api", reason="playwright absent — harnais e2e ignoré")


@pytest.fixture
def workspace(workspace: Page) -> Page:
    return avec_details_techniques(workspace)



def _goto(page: Page, space: str) -> None:
    page.evaluate("(id) => window.GrimoireWorkspace.goto(id)", space)
    page.wait_for_function("(id) => window.GrimoireWorkspace.module === id", arg=space)


def _fulfill(route: Route, payload: dict) -> None:
    route.fulfill(status=200, content_type="application/json", body=json.dumps(payload))


def _open_project_level(page: Page) -> None:
    """Attend la fiche rendue : en portée projet (P31), la Flotte l'ouvre seule.

    Issue #850 : cliquer un zoom pendant le premier rendu de la fiche
    relançait `draw()` et vidait l'aperçu de l'Inspecteur. Il n'y a plus de
    zoom Flotte/Projet ; attendre `.pl-sheet` garde l'ordre déterministe.
    """
    page.wait_for_selector(".pl-sheet", timeout=15_000)


def _confirm(page: Page) -> None:
    """Le premier bouton sous l'aperçu : « Mettre à jour maintenant », ou « Relancer quand même » sans rien à écrire."""
    page.locator(".pl-up-do button").first.click()


def test_apercu_en_echec_affiche_l_erreur_et_reactive_le_bouton(workspace: Page) -> None:
    workspace.route(
        "**/api/projects/update*",
        lambda route: _fulfill(
            route,
            {
                "ok": False, "dryRun": True, "path": "/dev/null", "code": 1,
                "state": "failed", "error": "grimoire upgrade-flow a échoué",
                "output": "", "nodes": [], "done": [], "stoppedAt": "orphans",
            },
        ),
    )
    _goto(workspace, "piloter")
    _open_project_level(workspace)

    update_button = workspace.locator("button", has_text="Voir la mise à jour")
    update_button.wait_for(state="visible", timeout=15_000)
    update_button.click()

    preview = workspace.locator(".pl-preview")
    workspace.wait_for_function(
        "() => document.querySelector('.pl-preview')?.textContent.includes('grimoire upgrade-flow a échoué')"
    )
    assert "L’aperçu a échoué : grimoire upgrade-flow a échoué." in preview.inner_text()
    assert workspace.get_by_role("button", name="Mettre à jour maintenant").count() == 0

    workspace.locator(".pl-update").get_by_role("button", name="Retour").click()
    update_button.wait_for(state="visible")
    assert update_button.is_enabled(), "un aperçu en échec doit réactiver le bouton, pas le laisser bloqué"
    assert update_button.inner_text() == "Voir la mise à jour"


def test_confirmer_upgraded_but_failed_devrait_rafraichir_les_propositions(workspace: Page) -> None:
    aperçu_payload = {
        "ok": True, "dryRun": True, "path": "/dev/null", "code": 0,
        "state": "preview-only", "nodes": [], "done": ["backup", "preview"],
        "stoppedAt": "preview", "output": "", "error": None, "preview": "aperçu de test",
    }
    confirm_payload = {
        "ok": False, "dryRun": False, "path": "/dev/null", "code": 1,
        "state": "upgraded-but-failed",
        "error": "apply a refusé après écriture",
        "output": "", "done": ["backup", "preview", "orphans"], "stoppedAt": "apply",
        "nodes": [{"id": "apply", "status": "erreur"}],
        "report": "# Rapport\n\napply a refusé.\n",
        "proposals": [{"slug": "deja-en-attente", "artifactType": "agent", "specialty": "deja-en-attente"}],
    }

    def _route(route: Route) -> None:
        body = json.loads(route.request.post_data or "{}")
        _fulfill(route, confirm_payload if body.get("confirm") else aperçu_payload)

    workspace.route("**/api/projects/update*", _route)
    _goto(workspace, "piloter")
    _open_project_level(workspace)

    update_button = workspace.locator("button", has_text="Voir la mise à jour")
    update_button.wait_for(state="visible", timeout=15_000)
    update_button.click()

    _confirm(workspace)

    workspace.wait_for_function(
        "() => document.querySelector('.pl-preview')?.textContent.includes('La mise à jour n’est pas allée au bout')"
    )
    # Comportement attendu (issue #538) : le nombre de propositions en
    # attente doit être annoncé, exactement comme sur un succès — le champ
    # existe dans la réponse (`confirm_payload.proposals`), seul l'affichage
    # y est aveugle aujourd'hui.
    preview_text = workspace.locator(".pl-preview").inner_text()
    assert "La mise à jour n’est pas allée au bout : apply a refusé après écriture." in preview_text
    assert "1 proposition t’attend plus bas." in preview_text


def test_confirmer_sans_rien_a_retirer_annonce_la_fin_sans_checkpoint(workspace: Page) -> None:
    aperçu_payload = {
        "ok": True, "dryRun": True, "path": "/dev/null", "code": 0,
        "state": "preview-only", "nodes": [], "done": ["backup", "preview"],
        "stoppedAt": "preview", "output": "", "error": None, "preview": "aperçu de test",
    }
    confirm_payload = {
        "ok": True, "dryRun": False, "path": "/dev/null", "code": 0, "runId": "WFI-x",
        "state": "completed", "error": None, "output": "", "done": ["destructive"],
        "stoppedAt": None, "nodes": [], "report": "", "proposals": [], "removals": [],
    }

    def _route(route: Route) -> None:
        body = json.loads(route.request.post_data or "{}")
        _fulfill(route, confirm_payload if body.get("confirm") else aperçu_payload)

    workspace.route("**/api/projects/update*", _route)
    _goto(workspace, "piloter")
    _open_project_level(workspace)
    workspace.locator("button", has_text="Voir la mise à jour").click()
    _confirm(workspace)

    workspace.wait_for_function(
        "() => document.querySelector('.pl-preview')?.textContent.includes('C’est fait : Grimoire est à jour dans ce projet.')"
    )
    assert "une décision t’attend" not in workspace.locator("body").inner_text()
