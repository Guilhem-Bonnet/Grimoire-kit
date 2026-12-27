"""Espace Exécuter — pilotage humain depuis l'inspecteur (issue #638, lot B).

Sélecteur de priorité, zone de consigne, bouton « Annuler » avec raison
exigée, badge « Ton message sera lu au départ » sur la carte. Chaque geste part en
``api.taskAction`` vers ``TaskService`` — la webview ne touche jamais le
ledger (ADR-007) ; ce que la page affiche ensuite est relu du serveur.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from playwright.sync_api import Page, expect

from grimoire.missions.service import TaskService

TITRE = "Piloter depuis Exécuter"


def _goto(page: Page, space: str) -> None:
    # Ce test vérifie des détails techniques : le réglage est allumé.
    page.evaluate("() => { localStorage.setItem('grimoire.workspace.technical-details', 'on'); document.documentElement.dataset.technical = 'on'; }")
    page.evaluate("(id) => window.GrimoireWorkspace.goto(id)", space)
    page.wait_for_function("(id) => window.GrimoireWorkspace.module === id", arg=space)


def _tache(real_project: Path) -> str:
    """Une tâche neuve, ouverte par le CLI comme ``project_with_task`` le fait."""
    service = TaskService(real_project)
    existing = [t for t in service.list_tasks() if t.title == TITRE]
    if existing:
        return existing[0].id
    subprocess.run(
        [
            sys.executable,
            "-m",
            "grimoire",
            "task",
            "add",
            TITRE,
            "-a",
            "la carte se pilote",
            "--owner",
            "amelia",
            "--project-root",
            str(real_project),
        ],
        check=True,
        capture_output=True,
        text=True, encoding="utf-8", errors="replace",
        cwd=str(real_project),
    )
    return next(t.id for t in TaskService(real_project).list_tasks() if t.title == TITRE)


def test_executer_priorite_consigne_et_annulation_depuis_l_inspecteur(workspace: Page, real_project: Path) -> None:
    from grimoire.core.standard_state import LEDGER_RELPATH

    events_path = real_project.resolve() / LEDGER_RELPATH / "events.jsonl"
    trace_path = events_path.parent.parent / "_debug_trace.log"
    net_log: list[str] = []

    def _on_response(resp: object) -> None:
        url = resp.url  # type: ignore[attr-defined]
        if "/api/workspace/tasks" not in url:
            return
        try:
            body = resp.text()[:500]  # type: ignore[attr-defined]
        except Exception as exc:
            body = f"<unreadable: {exc!r}>"
        net_log.append(f"{resp.request.method} {url} -> {resp.status} body={body}")  # type: ignore[attr-defined]

    workspace.on("response", _on_response)

    def _dump_debug(task_id: str) -> None:
        """Diagnostic jetable (issue de la course résiduelle sur cette suite) :
        imprimé sur stdout, donc capturé par pytest et affiché sur tout échec
        de ce test, quel que soit l'endroit où il se produit."""
        print(f"[DBG] events_path={events_path} exists={events_path.exists()}")
        if trace_path.exists():
            print("[DBG] ---- _debug_trace.log ----")
            for ln in trace_path.read_text(encoding="utf-8").splitlines():
                print(f"[DBG-TRACE] {ln}")
        else:
            print(f"[DBG] no trace file at {trace_path}")
        if events_path.exists():
            raw = events_path.read_text(encoding="utf-8")
            lines = raw.splitlines()
            matching = [i for i, ln in enumerate(lines) if task_id in ln]
            print(f"[DBG] total_lines={len(lines)} total_bytes={len(raw)} lines mentioning {task_id}: {matching}")
            for i in matching:
                print(f"[DBG] line {i}: {lines[i][:400]}")
        print(f"[DBG] ---- network ({len(net_log)} responses to /api/workspace/tasks*) ----")
        for entry in net_log:
            print(f"[DBG-NET] {entry}")

    task_id = _tache(real_project)
    try:
        _goto(workspace, "executer")
        workspace.wait_for_selector(".ex-card")
        inspector = workspace.locator("#inspector-body")
        workspace.locator(".ex-card").filter(has_text=TITRE).first.click()
        inspector.get_by_text(task_id, exact=True).wait_for()

        # Priorité : le sélecteur montre la valeur effective, la changer écrit au ledger.
        # `expect_response` attend la vraie réponse HTTP de la route `prioritize` —
        # jamais un `wait_for_function` sur un prédicat `fetch(...).then(...)` : ce
        # dernier ne s'exécute pas dans un contexte que Playwright ré-évalue tant
        # que la promesse n'est pas résolue, il l'observe une seule fois et la
        # traite comme déjà vraie (la promesse elle-même est « truthy ») — aucune
        # synchronisation réelle, juste une course gagnée la plupart du temps.
        select = inspector.locator("select[data-role='priority']")
        assert select.input_value() == "medium"
        with workspace.expect_response(lambda r: "/prioritize" in r.url) as prioritize_info:
            select.select_option("critical")
        assert prioritize_info.value.ok
        assert TaskService(real_project).require(task_id).priority == "critical"

        # Consigne : posée depuis la zone, elle apparaît « non lue » et la carte porte le badge.
        inspector.locator("textarea[data-role='directive-text']").fill("lis d'abord le test de fait")
        inspector.locator("button[data-role='directive-submit']").click()
        inspector.locator(".ex-directive.unread").filter(has_text="lis d'abord le test de fait").first.wait_for()
        card = workspace.locator(".ex-card").filter(has_text=TITRE).first
        card.locator("[data-role='directive-badge']").wait_for()
        # P74 : fin du jargon « consigne non lue » — le badge dit ce qui se passe : personne n'a encore pris la tâche.
        assert "Ton message sera lu au départ" in card.inner_text()
        assert [d.text for d in TaskService(real_project).require(task_id).directives] == ["lis d'abord le test de fait"]

        # Annuler : inerte sans raison, refusé par le serveur jamais contourné.
        # Même correctif que pour la priorité : on attend la réponse HTTP réelle
        # de `POST .../cancel`, pas un `wait_for_function` sur une promesse qui
        # n'est jamais vraiment attendue (cause de la course #GAO-e-e2e-instab-001 :
        # sans cette synchronisation, la lecture directe de `TaskService` juste
        # après pouvait devancer l'écriture serveur, encore en vol).
        # « Annuler » ne vit que dans le menu « ⋯ » de l'inspecteur (P11).
        inspector.locator("button[data-role='more']").click()
        cancel = inspector.locator("button[data-role='cancel-submit']")
        assert cancel.is_disabled()
        inspector.locator("input[data-role='cancel-reason']").fill("doublon d'une autre carte")
        assert cancel.is_enabled()
        with workspace.expect_response(lambda r: "/cancel" in r.url) as cancel_info:
            cancel.click()
        assert cancel_info.value.ok
        task = TaskService(real_project).require(task_id)
        assert task.status.value == "cancelled"
        # Une tâche annulée n'offre plus le bloc « Annuler » — colonne terminale ;
        # `expect` attend le réaffichage de l'inspecteur qui suit l'écriture.
        expect(inspector.locator("button[data-role='cancel-submit']")).to_have_count(0)
        expect(inspector.locator("select[data-role='priority']")).to_have_value("critical")
    except Exception:
        _dump_debug(task_id)
        raise
