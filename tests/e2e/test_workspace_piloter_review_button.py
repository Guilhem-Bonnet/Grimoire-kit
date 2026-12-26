"""« Demander à l’assistant » sur la fiche de Piloter (issue #520, lot 2).

`grimoire upgrade-flow run` s'arrête, non décidé, au checkpoint `destructive`. La fiche propose alors de poser la
question à l'assistant du projet : le message nomme le run et attend dans le champ de saisie, la personne l'envoie.

Trois projets jetables : rien en attente, une proposition sans run arrêté, et un run `project-upgrade` checkpointé
(fabriqué par ``FlowEngine``, comme dans ``test_workspace_piloter_upgrade_checkpoint_badge.py``).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api", reason="playwright absent — harnais e2e ignoré")

from playwright.sync_api import Browser, Page

_FABRICATE_CHECKPOINTED_RUN = """
import io
import json
import sys
from pathlib import Path

from grimoire.flows.engine import FlowEngine
from grimoire.flows.executor import InteractiveNodeExecutor

root = Path(sys.argv[1])
blueprint = {
    "blueprintVersion": 1,
    "id": "project-upgrade",
    "name": "Project upgrade (doublure de test)",
    "nodes": [
        {
            "id": "backup", "kind": "pattern", "ref": "ORC-01", "label": "Backup",
            "pins": [{"id": "out", "direction": "out", "contract": "c1"}],
        },
        {
            "id": "destructive", "kind": "pattern", "ref": "QUA-04", "label": "Destructif",
            "pins": [{"id": "in", "direction": "in", "contract": "c1"}],
        },
    ],
    "edges": [{"from": "backup.out", "to": "destructive.in", "contract": "c1"}],
}
bp_path = root / "fake-project-upgrade.blueprint.json"
bp_path.write_text(json.dumps(blueprint), encoding="utf-8")

engine = FlowEngine(
    kernel_root=root / "_grimoire-runtime-output" / "runtime",
    flows_root=root / "_grimoire-runtime-output" / "flows",
    project_root=root,
)
wfi, _ = engine.run(bp_path, executor=InteractiveNodeExecutor(stream=io.StringIO()))
engine.resume(wfi.id, output={"pins": {"out": {"contract": "c1"}}})
print(wfi.id)
"""

_WRITE_PENDING_PROPOSAL = """
import sys
from pathlib import Path

from grimoire.proposals import create_manual_proposal

root = Path(sys.argv[1])
create_manual_proposal(
    root,
    slug="override-migration-agent-x",
    specialty="override en derive : agent-x",
    artifact_type="override-migration",
    category="override-drift",
)
"""


def _free_port() -> int:
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _alive(pid: int) -> bool:
    return Path(f"/proc/{pid}").exists() if sys.platform == "linux" else True


def _wait_ready(port: int, deadline: float) -> None:
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=2) as resp:
                if resp.status == 200:
                    return
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
            time.sleep(0.2)
    msg = f"`grimoire cockpit serve` n'a pas répondu sur :{port}"
    raise TimeoutError(msg)


def _init_project(root: Path, name: str) -> subprocess.CompletedProcess[str]:
    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=str(root), check=False, capture_output=True)
    env = dict(os.environ)
    env["GRIMOIRE_NO_COCKPIT"] = "1"
    env["NO_COLOR"] = "1"
    return subprocess.run(
        [sys.executable, "-m", "grimoire", "init", ".", "-y", "--name", name, "--backend", "local"],
        cwd=str(root), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=180,
    )


def _serve(root: Path, tmp_path_factory: pytest.TempPathFactory, label: str) -> Iterator[tuple[str, str]]:
    """Enregistre *root* au cockpit et le sert — même patron que le test du badge."""
    env = dict(os.environ)
    env["GRIMOIRE_NO_COCKPIT"] = "1"
    env["NO_COLOR"] = "1"
    port = _free_port()
    cockpit_home = tmp_path_factory.mktemp(f"cockpit-home-{label}")
    env["GRIMOIRE_COCKPIT_HOME"] = str(cockpit_home)
    added = subprocess.run(
        [sys.executable, "-m", "grimoire", "cockpit", "add", str(root)],
        env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=60,
    )
    registry_path = cockpit_home / "registry.json"
    if not registry_path.is_file():
        pytest.skip(f"`grimoire cockpit add` n'a pas peuplé le registre : {added.stderr[-400:]}")
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    slug = next((str(e.get("slug", "")) for e in registry if e.get("path") == str(root)), "")
    if not slug:
        pytest.skip("slug introuvable au registre du cockpit après `add`")

    process = subprocess.Popen(
        [sys.executable, "-m", "grimoire", "cockpit", "serve", "--port", str(port), "--no-open", "--no-refresh"],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        _wait_ready(port, time.monotonic() + 60)
        yield f"http://127.0.0.1:{port}", slug
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
        assert not _alive(process.pid), f"cockpit survivant : pid {process.pid}"


@pytest.fixture(scope="session")
def served_idle_project(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[str, str]]:
    """Un projet neuf, sans run et sans proposition."""
    root = tmp_path_factory.mktemp("review-btn-idle") / "projet-review-idle"
    init = _init_project(root, "projet-review-idle")
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip(f"`grimoire init` indisponible ici : {init.stderr[-400:]}")
    yield from _serve(root, tmp_path_factory, "idle")


@pytest.fixture(scope="session")
def served_pending_proposal_project(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[str, str]]:
    """Un projet avec une seule proposition en attente, aucun checkpoint."""
    root = tmp_path_factory.mktemp("review-btn-proposal") / "projet-review-proposal"
    init = _init_project(root, "projet-review-proposal")
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip(f"`grimoire init` indisponible ici : {init.stderr[-400:]}")
    env = dict(os.environ)
    env["GRIMOIRE_NO_COCKPIT"] = "1"
    write = subprocess.run(
        [sys.executable, "-c", _WRITE_PENDING_PROPOSAL, str(root)],
        cwd=str(root), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=60,
    )
    if write.returncode != 0:
        pytest.skip(f"écriture de la proposition impossible : {write.stderr[-800:]}")
    yield from _serve(root, tmp_path_factory, "proposal")


@pytest.fixture(scope="session")
def served_checkpoint_project(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[str, str]]:
    """Un projet dont le dernier run `project-upgrade` est checkpointé au node `destructive`."""
    root = tmp_path_factory.mktemp("review-btn-checkpoint") / "projet-review-checkpoint"
    init = _init_project(root, "projet-review-checkpoint")
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip(f"`grimoire init` indisponible ici : {init.stderr[-400:]}")
    env = dict(os.environ)
    env["GRIMOIRE_NO_COCKPIT"] = "1"
    fabricate = subprocess.run(
        [sys.executable, "-c", _FABRICATE_CHECKPOINTED_RUN, str(root)],
        cwd=str(root), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=60,
    )
    if fabricate.returncode != 0:
        pytest.skip(f"fabrication du run checkpointé impossible : {fabricate.stderr[-800:]}")
    run_id = fabricate.stdout.strip().splitlines()[-1] if fabricate.stdout.strip() else ""
    yield from _served_with_run_id(root, tmp_path_factory, run_id)


def _served_with_run_id(
    root: Path, tmp_path_factory: pytest.TempPathFactory, run_id: str
) -> Iterator[tuple[str, str, str]]:
    for served, slug in _serve(root, tmp_path_factory, "checkpoint"):
        yield served, slug, run_id


def _open_project(page: Page, served: str, project_name: str) -> None:
    page.goto(f"{served}/workspace/index.html?scope=all#flotte", wait_until="domcontentloaded")
    page.wait_for_selector("body[data-ready='1']", timeout=30_000)
    page.wait_for_function("() => window.GrimoireWorkspace.module === 'piloter'")
    page.wait_for_selector(".tbl-wrap")
    row = page.locator(".tbl tbody tr", has_text=project_name)
    row.wait_for(timeout=15_000)
    # Choisir la ligne change la portée (P31) : la fiche s'ouvre après rechargement.
    row.click()
    page.wait_for_url(lambda url: "project=" in url, timeout=30_000)
    page.wait_for_selector("body[data-ready='1']", timeout=30_000)
    page.wait_for_selector("h2:has-text('" + project_name + "')", timeout=15_000)


def _new_page(browser: Browser) -> Page:
    return browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce").new_page()


def test_sans_travail_en_attente_la_fiche_ne_propose_pas_l_assistant(
    browser: Browser, served_idle_project: tuple[str, str],
) -> None:
    served, _slug = served_idle_project
    page = _new_page(browser)
    try:
        _open_project(page, served, "projet-review-idle")
        page.wait_for_selector(".pl-actions", state="attached")
        assert page.locator("[data-role='ask-review']").count() == 0
    finally:
        page.context.close()


def test_une_proposition_sans_run_arrete_n_ajoute_rien_aux_actions(
    browser: Browser, served_pending_proposal_project: tuple[str, str],
) -> None:
    """La proposition porte sa propre aide, sur sa ligne ; le bloc Actions est réservé à un run arrêté."""
    served, _slug = served_pending_proposal_project
    page = _new_page(browser)
    try:
        _open_project(page, served, "projet-review-proposal")
        page.locator(".pl-prop-row[data-proposal='override-migration-agent-x'] [data-role='ask-review']").wait_for()
        assert page.locator(".pl-actions [data-role='ask-review']").count() == 0
    finally:
        page.context.close()


def test_un_run_arrete_sur_sa_decision_prepare_la_question_sans_l_envoyer(
    browser: Browser, served_checkpoint_project: tuple[str, str, str],
) -> None:
    served, _slug, run_id = served_checkpoint_project
    assert run_id
    page = _new_page(browser)
    sent: list[str] = []
    page.on("request", lambda r: sent.append(r.post_data or "") if r.method == "POST" else None)
    try:
        _open_project(page, served, "projet-review-checkpoint")
        actions = page.locator(".pl-actions")
        button = actions.locator("[data-role='ask-review']")
        button.wait_for(timeout=15_000)
        assert button.inner_text() == "Demander à l’assistant"
        command = actions.locator("code", has_text="grimoire upgrade-flow review")
        assert command.count() == 1 and command.is_hidden(), "la commande est un détail technique"
        button.click()

        page.wait_for_function("() => window.GrimoireWorkspace.module === 'assistant'")
        page.wait_for_function("() => document.querySelector('#as-input')?.value")
        message = page.locator("#as-input").input_value()
        assert f"attend ma décision ({run_id})" in message
        assert "N’applique rien avant ma réponse." in message
        assert not any(run_id in body for body in sent), "le message attend dans le champ, il n'est pas parti"
    finally:
        page.context.close()
