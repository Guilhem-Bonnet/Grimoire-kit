"""Le bouton « Mettre à jour » depuis le cockpit lance le flow, pas `up` seul (#490).

Refs #490. La route ``POST /api/projects/update`` appelle désormais
``grimoire upgrade-flow run`` (``src/grimoire/tools/project_update.py``) :
aperçu par défaut (rapport ``preview.md`` renvoyé et affiché dans la fiche
projet de Piloter), ``confirm: true`` pour le flow complet (nœuds de
jugement mécaniques, checkpoint final laissé à l'humain). Ce module prouve
le seul chemin qui compte pour un utilisateur — un vrai navigateur, les deux
clics du bouton — et que ce que le flow complet propose (issue #490 : une
fiche mémoire non raccordée) apparaît bien dans la section Propositions de
Piloter, sans recharger la page à la main.

``tests/e2e/test_workspace_cockpit_update_route.py`` couvre déjà l'aperçu
seul (régression #358, query string). Ce module-ci ajoute la confirmation et
la proposition qui doit en sortir — la partie de l'issue #490 que l'aperçu
seul ne peut pas prouver.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from playwright.sync_api import Page

from .details_techniques import avec_details_techniques

pytest.importorskip("playwright.sync_api", reason="playwright absent — harnais e2e ignoré")


@pytest.fixture
def cockpit_upgrade_workspace(cockpit_upgrade_workspace: Page) -> Page:
    return avec_details_techniques(cockpit_upgrade_workspace)


#: Un fichier que le kit ne livre plus revient pendant la mise à jour : elle attend alors une décision.
_COMES_BACK = """
import sys
from grimoire.tools import project_upgrade
project_upgrade.projected_removals = lambda _root: ["orphan:.claude/agents/revenant.md"]
from grimoire.cli.app import cli
sys.argv = ["grimoire", "upgrade-flow", "run", "--json"]
cli()
"""


@pytest.fixture(scope="module")
def waiting_upgrade(served_cockpit_upgrade: tuple[str, str, Path]) -> tuple[str, str, Path]:
    done = subprocess.run(
        [sys.executable, "-c", _COMES_BACK], cwd=served_cockpit_upgrade[2], env={**os.environ, "GRIMOIRE_NO_COCKPIT": "1"},
        capture_output=True, text=True, encoding="utf-8", check=False, timeout=180,
    )
    assert json.loads(done.stdout.strip().splitlines()[-1])["stopped_at"] == "destructive", done.stderr
    return served_cockpit_upgrade


def _goto(page: Page, space: str) -> None:
    page.evaluate("(id) => window.GrimoireWorkspace.goto(id)", space)
    page.wait_for_function("(id) => window.GrimoireWorkspace.module === id", arg=space)


def _proposals_section(page: Page):
    return page.locator(".pl-section", has=page.locator("h3", has_text="Propositions"))


def test_confirmer_depuis_piloter_fait_apparaitre_une_proposition(
    cockpit_upgrade_workspace: Page, served_cockpit_upgrade: tuple[str, str, Path]
) -> None:
    workspace = cockpit_upgrade_workspace
    learnings = served_cockpit_upgrade[2] / "_grimoire" / "_memory" / "agent-learnings"
    (learnings / "plantages.md").write_text("# Plantages\n\nLe service tombe la nuit.\n", encoding="utf-8")
    _goto(workspace, "piloter")

    # Portée « ce projet » (P31) : la Flotte ouvre directement sa fiche.

    update_button = workspace.locator("button", has_text="Voir la mise à jour")
    update_button.wait_for(state="visible", timeout=15_000)
    update_button.click()

    preview = workspace.locator(".pl-preview")
    preview.wait_for(state="visible", timeout=30_000)
    preview_text = preview.inner_text()
    assert "L’aperçu a échoué" not in preview_text, f"l'aperçu a échoué : {preview_text!r}"
    assert "404" not in preview_text, f"la route a répondu 404 : {preview_text!r}"

    confirm_button = preview.get_by_role("button", name="Mettre à jour maintenant")
    confirm_button.wait_for(state="visible", timeout=15_000)
    confirm_button.click()

    # Le déroulé nœud par nœud doit apparaître ET rester affiché — issue #506 :
    # le constat terrain (« l'Inspecteur revient silencieusement à l'état
    # initial ») venait de `options.refresh()`, appelé juste après avoir
    # montré le résultat, qui redessinait toute la fiche et l'effaçait. Le
    # correctif retire cet appel du chemin de confirmation ; ce test vérifie
    # maintenant l'état stable ET le message transitoire, plutôt que
    # d'esquiver ce dernier comme avant.
    workspace.wait_for_function(
        "() => document.body.innerText.includes('plantages.md')",
        timeout=90_000,
    )
    section = _proposals_section(workspace)
    section.wait_for(state="visible", timeout=15_000)
    assert "plantages.md" in section.inner_text(), (
        "la fiche mémoire non raccordée doit apparaître comme proposition dans Piloter"
    )

    preview_text = preview.inner_text()
    assert "C’est fait : Grimoire est à jour dans ce projet." in preview_text, (
        "le message de confirmation doit rester affiché, pas disparaître au refresh des propositions"
    )
    for node_label in ("Sauvegarde", "Aperçu", "Nouveaux fichiers", "Fichiers à retirer"):
        assert node_label in preview_text, f"le déroulé nœud par nœud doit nommer « {node_label} »"
    # L'agent que le kit ne livre plus est rangé, pas supprimé : l'écran le dit, il n'y a rien à décider.
    assert "1 ancien fichier de Grimoire rangé avec la sauvegarde." in preview_text
    assert "1 proposition t’attend plus bas." in preview_text
    root = served_cockpit_upgrade[2]
    assert list((root / "_archive").glob("*/orphans/**/memory-keeper.md"))
    assert "une décision t’attend" not in workspace.locator("body").inner_text()
    can_undo = bool(list((root / "_archive").glob("*/*.update.json")))
    assert ("grimoire update --undo" in preview_text) is can_undo, "annuler ne se propose que s'il y a de quoi"

    # Le résultat est une carte au-dessus de la fiche ; la fermer laisse la fiche et ses propositions.
    done = workspace.locator(".pl-update.pl-up-done")
    done.get_by_role("button", name="Fermer").click()
    done.wait_for(state="hidden", timeout=5_000)
    assert section.is_visible()

    # Rouvert dans la même fiche, l'écran parle de l'état d'après.
    update_button.click()
    workspace.get_by_text("Rien à faire : Grimoire est déjà à jour dans ce projet.").wait_for(timeout=90_000)
    assert workspace.locator(".pl-update h2").count() == 1


def _flow_runs(page: Page, served: str, slug: str) -> dict:
    response = page.request.get(f"{served}/api/workspace/flows/runs", params={"project": slug})
    assert response.ok, response.status
    return response.json()


def _open_project_sheet(page: Page) -> None:
    _goto(page, "piloter")
    page.locator("button", has_text="Voir la mise à jour").wait_for(state="visible", timeout=15_000)


def test_un_apercu_apres_un_checkpoint_pendant_garde_le_signal_et_ne_compte_aucun_run(
    cockpit_upgrade_workspace: Page, waiting_upgrade: tuple[str, str, Path]
) -> None:
    """P07 (revue UX B2) : après un run arrêté, non décidé, au checkpoint
    `destructive`, un aperçu créait un run ordinaire qui devenait « le dernier » ;
    la pastille repassait à « aligné » et l'aide à la décision disparaissait au rechargement.
    L'aperçu ne compte plus comme run, son message dit ce qu'il a écrit, et la
    fiche rechargée signale toujours le checkpoint.
    """
    served, slug, root = waiting_upgrade
    before = _flow_runs(cockpit_upgrade_workspace, served, slug)
    assert any(r["status"] == "checkpointed" and r["currentNode"] == "destructive" for r in before["runs"]), before

    workspace = cockpit_upgrade_workspace
    _open_project_sheet(workspace)
    workspace.locator("button", has_text="Voir la mise à jour").click()
    preview = workspace.locator(".pl-preview")
    workspace.wait_for_function(
        "() => { const c = document.querySelector('.pl-changes'); return c && !c.textContent.includes('Je compare'); }",
        timeout=90_000,
    )
    assert "Aucun fichier ne change, mais la mise à jour précédente attend ta réponse." in preview.inner_text()
    assert preview.get_by_role("button", name="La reprendre").is_visible()
    assert "Sauvegarde" in workspace.locator(".pl-up-foot").inner_text(), "l'aperçu dit la sauvegarde qu'il a écrite"

    after = _flow_runs(workspace, served, slug)
    assert after["total"] == before["total"], "un aperçu n'est pas un run de flow compté"
    assert [r["runId"] for r in after["runs"]] == [r["runId"] for r in before["runs"]]
    previews = [
        p for p in (root / "_grimoire-runtime-output" / "flows").glob("*.json")
        if json.loads(p.read_text(encoding="utf-8")).get("preview") is True
    ]
    assert previews, "l'aperçu a bien tourné : son run marqué `preview` est sur disque"

    workspace.reload(wait_until="domcontentloaded")
    workspace.wait_for_selector("body[data-ready='1']", timeout=30_000)
    _open_project_sheet(workspace)
    workspace.get_by_text("à jour, une décision t’attend").first.wait_for(timeout=15_000)
    assert workspace.locator(".pl-actions [data-role='ask-review']").count() == 1

    # Le KPI de la fiche et la liste d'Observer : une seule source.
    kpi = workspace.locator(".kpi-item", has_text="runs de flow")
    assert kpi.locator(".kpi-val").inner_text().strip() == str(after["total"])
    _goto(workspace, "observer")
    workspace.wait_for_selector(".ob-runs", timeout=15_000)
    assert f"· {after['total']}" in workspace.locator(".ob-runs h4").inner_text()
    assert "Aucune trace" not in workspace.locator("#canvas").inner_text()


def test_un_run_plus_recent_non_checkpointe_ne_masque_pas_le_checkpoint_pendant(
    cockpit_upgrade_workspace: Page, waiting_upgrade: tuple[str, str, Path]
) -> None:
    """P07 : le checkpoint `destructive` pendant d'un run ancien reste signalé
    quand un run plus récent n'est pas checkpointé (cas qui régressait quand la
    fiche ne lisait que `upgradeRuns[0]`). Le run récent est une métadonnée sans
    kernel (`status` nul), retirée en fin de test.
    """
    served, slug, root = waiting_upgrade
    newer = root / "_grimoire-runtime-output" / "flows" / "WFI-project-upgrade-recent-sans-checkpoint.json"
    newer.write_text(
        json.dumps({
            "schema_version": "grimoire.flow_run_meta.v1",
            "run_id": "WFI-project-upgrade-recent-sans-checkpoint",
            "blueprint_id": "project-upgrade",
            "blueprint_path": "whatever.yaml",
            "order": ["backup", "preview"],
            "created_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        }),
        encoding="utf-8",
    )
    try:
        after = _flow_runs(cockpit_upgrade_workspace, served, slug)
        assert after["runs"][0]["runId"] == "WFI-project-upgrade-recent-sans-checkpoint"
        assert after["runs"][0]["status"] != "checkpointed"

        workspace = cockpit_upgrade_workspace
        workspace.reload(wait_until="domcontentloaded")
        workspace.wait_for_selector("body[data-ready='1']", timeout=30_000)
        _open_project_sheet(workspace)
        workspace.get_by_text("à jour, une décision t’attend").first.wait_for(timeout=15_000)
        assert workspace.locator(".pl-actions [data-role='ask-review']").count() == 1
    finally:
        newer.unlink(missing_ok=True)


def test_observer_montre_le_run_de_flow_meme_traceledger_vide(
    cockpit_upgrade_workspace: Page, served_cockpit_upgrade: tuple[str, str, Path]
) -> None:
    """Issue #506 : Observer disait « TraceLedger vide » même juste après un
    run réel de `project-upgrade` — vrai du TraceLedger (dispatch/agent-miss),
    trompeur pour qui vient de confirmer une mise à jour depuis Piloter. Ce
    test s'appuie sur le run déjà confirmé par le test précédent dans ce même
    fichier (fixture de session partagée) : sans lui, aucun run n'existerait
    encore et ce test ne prouverait rien.
    """
    workspace = cockpit_upgrade_workspace
    _goto(workspace, "observer")
    workspace.wait_for_selector(".ob-runs", timeout=15_000)
    runs_text = workspace.locator(".ob-runs").inner_text()
    assert "project-upgrade" in runs_text, (
        "un run de project-upgrade existe (test précédent) : Observer doit le nommer, "
        "pas seulement dire le TraceLedger vide"
    )
