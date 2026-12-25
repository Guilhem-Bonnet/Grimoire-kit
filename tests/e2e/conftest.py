"""Harnais Playwright de la vue de travail — un vrai serveur, un vrai navigateur.

Ce qui se mesure ici ne se mesure pas ailleurs : la taille de police *rendue*,
le contraste *calculé sur le DOM*, et les mécaniques au clavier et à la souris
que la spécification exige (§6.3, §6.4).

Ces tests ne sont **pas** dans ``tests/unit/`` : la CI y mesure la couverture et
y exige que tout passe partout, or Playwright et son Chromium ne sont pas des
dépendances du kit. Ici, leur absence est un ``skip`` explicite, jamais un
faux vert.

Trois règles d'hygiène, apprises à la dure :

- port haut tiré au sort par le noyau, jamais 4173 : deux sessions parallèles ne
  doivent pas se marcher dessus ;
- ``GRIMOIRE_COCKPIT_HOME`` détourné vers un répertoire jetable, pour qu'un test
  n'enrôle pas le poste de la personne qui le lance ;
- le processus est tué **et** son extinction vérifiée : un serveur survivant à
  une session est un port occupé et un dossier verrouillé pour la suivante.
"""

from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from ._strict import promote_skip, strict_mode

if strict_mode():
    # En CI le job installe Playwright : son absence est un échec, pas un skip.
    import playwright.sync_api  # noqa: F401
else:
    pytest.importorskip("playwright.sync_api", reason="playwright absent — harnais e2e ignoré")

from playwright.sync_api import Browser, Page, sync_playwright

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext

ROOT = Path(__file__).resolve().parents[2]


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> Iterator[None]:
    """Mode strict (``GRIMOIRE_E2E_STRICT=1``) : un skip d'exécution devient un échec.

    Un test qui échoue, avec ``GRIMOIRE_E2E_FAILURE_DIR`` posée (la CI la pose et dépose le dossier en artefact),
    laisse la capture et le HTML rendu de chacune de ses pages : un échec propre à la CI se lit sur pièce
    (P79, 2026-10-28 : un e2e rouge seulement en CI, sans rien à regarder).
    """
    outcome = yield
    report = outcome.get_result()
    promote_skip(report)
    if report.when == "call" and report.failed:
        _keep_failure_pages(item)


def _keep_failure_pages(item: pytest.Item) -> None:
    target = os.environ.get("GRIMOIRE_E2E_FAILURE_DIR", "").strip()
    if not target:
        return
    pages: list[Page] = []
    for value in getattr(item, "funcargs", {}).values():
        for candidate in value if isinstance(value, tuple) else (value,):
            if isinstance(candidate, Page) and candidate not in pages:
                pages.append(candidate)
    out = Path(target)
    out.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", item.nodeid)[-150:]
    for index, page in enumerate(pages):
        name = f"{stem}-{index}" if len(pages) > 1 else stem
        try:  # une page déjà fermée ou plantée ne doit pas masquer l'échec du test
            page.screenshot(path=str(out / f"{name}.png"), full_page=True)
            (out / f"{name}.html").write_text(page.content(), encoding="utf-8")
        except Exception as exc:
            (out / f"{name}.txt").write_text(f"capture impossible : {exc!r}\n", encoding="utf-8")

#: Le vrai répertoire personnel, capturé à l'import de CE fichier — et non
#: réimporté depuis ``tests/conftest.py``. Sans ``tests/__init__.py``, pytest
#: charge ce dernier comme un module nu ``conftest`` ; un `from tests.conftest
#: import REAL_HOME` ici force Python à le résoudre en plus via le chemin
#: pointé `tests.conftest` (paquet à espace de noms), donc à en réexécuter le
#: code une seconde fois — **après** que `_isolate_user_state` a déjà détourné
#: `HOME`. Le `REAL_HOME` importé vaut alors le faux `HOME`, Playwright
#: cherche Chromium sous un répertoire jetable qui n'existe plus à la fin du
#: test précédent, et le harnais entier se skippe en silence. Le capturer ici,
#: dans le seul module que pytest charge pour ce fichier, ferme le trou.
REAL_HOME = Path.home()


def _free_port() -> int:
    """Un port haut libre, choisi par le noyau — pas par une constante optimiste."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])
    return port


def _alive(pid: int) -> bool:
    return Path(f"/proc/{pid}").exists() if sys.platform == "linux" else True


def _wait_ready(port: int, deadline: float) -> None:
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/status", timeout=2
            ) as resp:
                if resp.status == 200:
                    return
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
            time.sleep(0.2)
    raise TimeoutError(f"`grimoire serve` n'a pas répondu sur :{port}")


@pytest.fixture(scope="session")
def served(real_project: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """`grimoire serve` sur un port haut, cockpit détourné, tué à la fin."""
    port = _free_port()
    env = dict(os.environ)
    env["GRIMOIRE_COCKPIT_HOME"] = str(tmp_path_factory.mktemp("cockpit-home"))
    env["NO_COLOR"] = "1"
    process = subprocess.Popen(
        [
            sys.executable, "-m", "grimoire", "serve",
            "--project-root", str(real_project),
            "--port", str(port),
            "--no-open",
        ],
        cwd=str(real_project),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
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
        # Vérification, pas espoir : /proc dit si le processus est parti.
        assert not _alive(process.pid), f"serveur survivant : pid {process.pid}"


def _serve_empty_project(
    tmp_path_factory: pytest.TempPathFactory, label: str, roots: list[Path] | None = None
) -> Iterator[str]:
    """Un projet `init` + `standard init`, ledger retiré, servi par `grimoire serve`.

    *roots*, s'il est donné, reçoit la racine du projet (pour les tests qui y écrivent).
    """
    root = tmp_path_factory.mktemp(label) / "projet-vide"
    root.mkdir(parents=True)
    if roots is not None:
        roots.append(root)
    subprocess.run(["git", "init", "-q"], cwd=str(root), check=False, capture_output=True)
    created = subprocess.run(
        [sys.executable, "-m", "grimoire", "init", ".", "-y", "--name", "projet-vide", "--backend", "local"],
        cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=180,
    )
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip(f"`grimoire init` indisponible ici : {created.stderr[-400:]}")
    subprocess.run(
        [sys.executable, "-m", "grimoire", "standard", "init", "--profile", "governed"],
        cwd=str(root), check=False, capture_output=True, timeout=180,
    )
    # ADR-007 (issue #559, lot 4.1) : `standard init` ouvre désormais un
    # Mission Ledger dès l'init (la tâche `bootstrap`) — retiré ici pour que
    # cette fixture continue de représenter l'état qu'elle documente (aucun
    # ledger). C'est, depuis ADR-007, exactement l'état d'un projet enrôlé
    # jamais migré : `test_workspace_controls.py` s'appuie dessus pour l'état
    # vide d'Exécuter, `test_workspace_controls.py` (lot 4.1, 3/3) pour le
    # bouton « Migrer les tâches ».
    shutil.rmtree(root / "_grimoire-runtime-output" / "ledger", ignore_errors=True)

    port = _free_port()
    env = dict(os.environ)
    env["GRIMOIRE_COCKPIT_HOME"] = str(tmp_path_factory.mktemp(f"cockpit-home-{label}"))
    env["NO_COLOR"] = "1"
    process = subprocess.Popen(
        [
            sys.executable, "-m", "grimoire", "serve",
            "--project-root", str(root),
            "--port", str(port),
            "--no-open",
        ],
        cwd=str(root),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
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
        assert not _alive(process.pid), f"serveur survivant : pid {process.pid}"


@pytest.fixture(scope="session")
def served_empty(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """Un projet fraîchement scaffoldé, jamais touché après `grimoire init` :
    ni Mission Ledger (aucun `task add`), ni blueprint (aucun `blueprint
    new`) — les deux états vides que Concevoir et Exécuter doivent savoir
    montrer utilement (commande réelle affichée, boutons de vue rendus mais
    désactivés plutôt qu'absents).

    Depuis ADR-007 (issue #559, lot 4.1), `standard init` ouvre un Mission
    Ledger dès l'init : le ledger fraîchement créé est retiré ci-dessous pour
    que ce projet reste "sans ledger" comme documenté — ce qui en fait aussi,
    sans rien y ajouter, le projet "enrôlé mais jamais migré" qu'utilise le
    test du bouton « Migrer les tâches ».

    Un projet DÉDIÉ, pas `real_project` : ce dernier est une fixture de
    portée session partagée par toute la suite e2e, et plusieurs fixtures
    ailleurs (`project_with_task`, `project_with_blueprint`,
    `served_cockpit`) lui ajoutent une tâche ou un blueprint dès qu'elles
    sont sollicitées — l'ordre de collecte des tests déciderait alors
    silencieusement si `real_project` est encore vide au moment de ce test.
    """
    yield from _serve_empty_project(tmp_path_factory, "workspace-empty")


@pytest.fixture(scope="session")
def served_untouched(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """Le même projet vide que :func:`served_empty`, mais qu'aucun test n'écrit.

    `served_empty` reçoit un Mission Ledger dès que le test du bouton « Migrer
    les tâches » a tourné : un état vide qui doit dire « Aucune trace » (P07 :
    Observer lit aussi le ledger) a besoin d'un projet que rien ne modifie.
    """
    yield from _serve_empty_project(tmp_path_factory, "workspace-untouched")


@pytest.fixture
def untouched_workspace(browser: Browser, served_untouched: str) -> Iterator[Page]:
    """La coque, chargée et prête, sur le projet de :func:`served_untouched`."""
    context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce", color_scheme="dark")
    page = context.new_page()
    page.goto(f"{served_untouched}/workspace/index.html#a-traiter", wait_until="domcontentloaded")
    page.wait_for_selector("body[data-ready='1']", timeout=30_000)
    try:
        yield page
    finally:
        context.close()


@pytest.fixture
def empty_workspace(browser: Browser, served_empty: str) -> Iterator[Page]:
    """La coque, chargée et prête, sur le projet vide de :func:`served_empty`."""
    context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce", color_scheme="dark")
    page = context.new_page()
    page.goto(f"{served_empty}/workspace/index.html#a-traiter", wait_until="domcontentloaded")
    page.wait_for_selector("body[data-ready='1']", timeout=30_000)
    try:
        yield page
    finally:
        context.close()


#: Gates minimales pour amener une tâche jusqu'à la porte « review » sans
#: dépendre du template `governed` du standard (qui exige un context bundle et
#: un fournisseur activé dès `ready -> in_progress` — voir `served_cockpit`) :
#: seule la porte qui nous intéresse est déclarée, les autres passent libres.
#: Même forme que `tests/unit/cli/test_cmd_task_write.py::GATES`.
_REVIEW_GATE_YAML = """\
$schema: "grimoire-agentic-standard-evidence-gates/v1"
transitions:
  - id: proposed_to_ready
    from: proposed
    to: ready
    required_evidence: ["acceptance_criteria", "owner_or_agent_role"]
  - id: in_progress_to_review
    from: in_progress
    to: review
    required_evidence: ["evidence_pack"]
  - id: review_to_accepted
    from: review
    to: accepted
    required_evidence: ["review_gate"]
profile_strictness:
  governed: hard_fail
"""


@pytest.fixture(scope="session")
def served_review_gate(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[str, str]]:
    """`grimoire serve` sur un projet dédié, une tâche déjà amenée en
    ``running`` (``in_progress`` côté board) — la porte suivante, ``review``,
    exige un evidence pack qu'aucune commande n'a produit ici.

    Un projet à part, pas ``real_project`` : les gates du template `governed`
    y bloquent déjà `ready -> in_progress` faute de context bundle et de
    fournisseur (voir le commentaire de
    `test_executer_un_move_reussi_deplace_la_carte_puis_un_claim_est_refuse`),
    donc aucune tâche n'y atteint jamais `running`. Le critère d'acceptation
    de #140 nomme `review` précisément : ce harnais amène la tâche jusqu'à
    cette porte par CLI (même mécanique que `TaskService`, aucun raccourci qui
    contournerait le gate), pour que seul le dernier geste — cliquer
    « Réaliser » vers Revue — soit observé dans le navigateur.
    """
    root = tmp_path_factory.mktemp("review-gate") / "projet-review-gate"
    root.mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=str(root), check=False, capture_output=True)
    subprocess.run(
        [sys.executable, "-m", "grimoire", "init", ".", "-y", "--name", "projet-review-gate", "--backend", "local"],
        cwd=str(root), check=False, capture_output=True, timeout=180,
    )
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip("`grimoire init` indisponible ici")
    subprocess.run(
        [sys.executable, "-m", "grimoire", "standard", "init", "--profile", "governed"],
        cwd=str(root), check=False, capture_output=True, timeout=180,
    )
    # ADR-007 (issue #559, lot 4.1) : `standard init` ouvre désormais un
    # Mission Ledger dès l'init (la tâche `bootstrap`) — retiré ici pour que
    # ce projet dédié ne porte QUE la tâche que ce harnais crée juste après.
    # `test_executer_review_sans_evidence_pack_est_refuse_et_nomme_l_artefact`
    # clique `.ex-card` par POSITION (`.first`), pas par texte : une seconde
    # carte "bootstrap" (colonne "proposée", donc triée avant "en cours")
    # serait cliquée à sa place.
    shutil.rmtree(root / "_grimoire-runtime-output" / "ledger", ignore_errors=True)
    gates_path = root / "_grimoire" / "standard" / "evidence-gates.yaml"
    gates_path.parent.mkdir(parents=True, exist_ok=True)
    gates_path.write_text(_REVIEW_GATE_YAML, encoding="utf-8")

    added = subprocess.run(
        [
            sys.executable, "-m", "grimoire", "task", "add", "Faire une revue sans preuve",
            "-a", "un critère observable", "--owner", "winston",
        ],
        cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=180,
    )
    match = re.search(r"(GAO-[a-zA-Z0-9-]+)", added.stdout + added.stderr)
    if not match:
        pytest.skip(f"`grimoire task add` n'a pas ouvert de tâche ici : {added.stderr[-400:]}")
    task_id = match.group(1)
    for step in (
        ["task", "move", task_id, "--to", "ready"],
        ["task", "claim", task_id],
        ["task", "move", task_id, "--to", "running"],
    ):
        outcome = subprocess.run(
            [sys.executable, "-m", "grimoire", *step],
            cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=180,
        )
        if outcome.returncode != 0:
            pytest.skip(f"préparation de la tâche interrompue à {step} : {outcome.stderr[-400:]}")

    port = _free_port()
    env = dict(os.environ)
    env["GRIMOIRE_COCKPIT_HOME"] = str(tmp_path_factory.mktemp("cockpit-home-review"))
    env["NO_COLOR"] = "1"
    process = subprocess.Popen(
        [
            sys.executable, "-m", "grimoire", "serve",
            "--project-root", str(root), "--port", str(port), "--no-open",
        ],
        cwd=str(root), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        _wait_ready(port, time.monotonic() + 60)
        yield f"http://127.0.0.1:{port}", task_id
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
        assert not _alive(process.pid), f"serveur survivant : pid {process.pid}"


@pytest.fixture
def review_gate_workspace(browser: Browser, served_review_gate: tuple[str, str]) -> Iterator[Page]:
    """La coque, chargée sur le projet dédié de :func:`served_review_gate`."""
    served, _task_id = served_review_gate
    context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce", color_scheme="dark")
    page = context.new_page()
    page.goto(f"{served}/workspace/index.html#a-traiter", wait_until="domcontentloaded")
    page.wait_for_selector("body[data-ready='1']", timeout=30_000)
    try:
        yield page
    finally:
        context.close()


@pytest.fixture(scope="session")
def served_timeline(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[str, str]]:
    """Un projet dédié (#139) : une tâche avec un dispatch d'agent et une
    transition refusée déjà journalisés au TraceLedger avant que le
    navigateur n'ouvre quoi que ce soit — même mécanique que
    :func:`served_review_gate`, pour que le harnais observe seulement, sans
    dépendre de l'ordre des tests sur un projet partagé.
    """
    root = tmp_path_factory.mktemp("timeline") / "projet-timeline"
    root.mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=str(root), check=False, capture_output=True)
    subprocess.run(
        [sys.executable, "-m", "grimoire", "init", ".", "-y", "--name", "projet-timeline", "--backend", "local"],
        cwd=str(root), check=False, capture_output=True, timeout=180,
    )
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip("`grimoire init` indisponible ici")
    subprocess.run(
        [sys.executable, "-m", "grimoire", "standard", "init", "--profile", "governed"],
        cwd=str(root), check=False, capture_output=True, timeout=180,
    )
    # ADR-007 (issue #559, lot 4.1) : `standard init` ouvre désormais un
    # Mission Ledger dès l'init (la tâche `bootstrap`) — retiré ici pour que
    # ce projet dédié ne porte QUE la tâche que ce harnais crée juste après.
    # `test_executer_timeline_montre_dispatch_et_refus_et_se_filtre_par_source`
    # clique `.ex-card` par POSITION (`.first`), pas par texte.
    shutil.rmtree(root / "_grimoire-runtime-output" / "ledger", ignore_errors=True)

    added = subprocess.run(
        [
            sys.executable, "-m", "grimoire", "task", "add", "Tracer la timeline",
            "-a", "un critère observable", "--owner", "winston",
        ],
        cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=180,
    )
    match = re.search(r"(GAO-[a-zA-Z0-9-]+)", added.stdout + added.stderr)
    if not match:
        pytest.skip(f"`grimoire task add` n'a pas ouvert de tâche ici : {added.stderr[-400:]}")
    task_id = match.group(1)

    subprocess.run(
        [sys.executable, "-m", "grimoire", "task", "move", task_id, "--to", "ready"],
        cwd=str(root), check=False, capture_output=True, timeout=180,
    )
    # Refus attendu du profil `governed` (pas de context bundle, aucun
    # fournisseur activé au registre) : c'est la transition refusée que le
    # test observe, la même mécanique que
    # `test_executer_un_move_reussi_deplace_la_carte_puis_un_claim_est_refuse`.
    subprocess.run(
        [sys.executable, "-m", "grimoire", "task", "claim", task_id],
        cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=180,
    )
    # Dispatch d'agent (#366/#389) : écrit par `hosts.decisions.activation` à
    # l'activation d'une session, hors du chemin CLI d'une tâche — reproduit
    # ici directement, comme le ferait un hook `SessionStart`.
    subprocess.run(
        [
            sys.executable, "-c",
            "import sys\n"
            "from pathlib import Path\n"
            "from grimoire.hosts.decisions.record import _record_agent_dispatch\n"
            "_record_agent_dispatch(Path(sys.argv[1]), 'grimoire-master', sys.argv[2])\n",
            str(root), task_id,
        ],
        cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=60,
    )

    port = _free_port()
    env = dict(os.environ)
    env["GRIMOIRE_COCKPIT_HOME"] = str(tmp_path_factory.mktemp("cockpit-home-timeline"))
    env["NO_COLOR"] = "1"
    process = subprocess.Popen(
        [
            sys.executable, "-m", "grimoire", "serve",
            "--project-root", str(root), "--port", str(port), "--no-open",
        ],
        cwd=str(root), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        _wait_ready(port, time.monotonic() + 60)
        yield f"http://127.0.0.1:{port}", task_id
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
        assert not _alive(process.pid), f"serveur survivant : pid {process.pid}"


@pytest.fixture
def timeline_workspace(browser: Browser, served_timeline: tuple[str, str]) -> Iterator[Page]:
    """La coque, chargée sur le projet dédié de :func:`served_timeline`."""
    served, _task_id = served_timeline
    context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce", color_scheme="dark")
    page = context.new_page()
    page.goto(f"{served}/workspace/index.html#a-traiter", wait_until="domcontentloaded")
    page.wait_for_selector("body[data-ready='1']", timeout=30_000)
    try:
        yield page
    finally:
        context.close()


@pytest.fixture(scope="session")
def served_cockpit(
    real_project: Path, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[tuple[str, str]]:
    """`grimoire cockpit serve` sur un port haut, avec le projet réel enrôlé.

    Lot 4 : Piloter a un niveau Flotte, et « écritures désactivées » (spec §5,
    « une interface partagée … prouve, par un test, que chaque route honore la
    cible ») n'a jamais été couvert côté cockpit avant ce lot. `--no-refresh`
    évite `gen-site-data.py` : la vue de travail lit `/api/health` et
    `/api/workspace/…`, jamais `data/projects.json`, donc rien n'a besoin
    d'être généré pour ce harnais.

    Dépend de `real_project` (portée session), pas de `project_with_task`
    (portée fonction) : une fixture session ne peut pas requérir une fixture
    plus étroite. La tâche est donc ouverte ici, idempotente comme le fait
    `project_with_task`.
    """
    from grimoire.missions.service import TaskService

    # Titre délibérément distinct de celui de `project_with_task` ("Vérifier
    # la vue de travail") — même préfixe, même 12 premiers caractères que
    # `ledger.create_task` utilise pour dériver le slug de l'identifiant
    # (`GAO-{slug}-{seq}`), les deux fixtures partagent `real_project` et se
    # seraient vu attribuer une séquence commune : `.filter(has_text=...)`
    # d'un test matche par sous-chaîne, donc les DEUX cartes auraient répondu
    # au même filtre, la sélection `.first` tombant sur celle des deux dont
    # l'identifiant ne correspondait pas à ce que la fixture attendait.
    cockpit_title = "Tâche du cockpit pour Piloter"
    # Idempotence par titre, pas par `has_ledger` (ADR-007, issue #559) :
    # `standard init` ouvre désormais un ledger dès l'init (tâche
    # `bootstrap`), donc `has_ledger` est vrai avant même que ce fixture ne
    # tourne — la commande ci-dessous ne se serait alors plus jamais exécutée.
    if not any(t.title == cockpit_title for t in TaskService(real_project).list_tasks()):
        subprocess.run(
            [
                sys.executable, "-m", "grimoire", "task", "add",
                cockpit_title,
                "-a", "Les six espaces s'ouvrent", "-a", "Aucune couleur hors tokens",
                "--owner", "winston",
            ],
            cwd=str(real_project), capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=180,
        )
    project_root = real_project
    port = _free_port()
    cockpit_home = tmp_path_factory.mktemp("cockpit-home-flotte")
    env = dict(os.environ)
    env["GRIMOIRE_COCKPIT_HOME"] = str(cockpit_home)
    # Le cockpit adopte le projet du répertoire courant (#351). Ici le
    # répertoire courant est le dépôt du kit lui-même, qui est un projet
    # Grimoire : sans cette variable, il prendrait la place du projet que ce
    # harnais enrôle et veut afficher. L'adoption a ses propres tests.
    env["GRIMOIRE_NO_COCKPIT"] = "1"
    env["NO_COLOR"] = "1"
    added = subprocess.run(
        [sys.executable, "-m", "grimoire", "cockpit", "add", str(project_root)],
        env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=60,
    )
    registry_path = cockpit_home / "registry.json"
    if not registry_path.is_file():
        pytest.skip(f"`grimoire cockpit add` n'a pas peuplé le registre : {added.stderr[-400:]}")
    import json

    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    slug = next((str(e.get("slug", "")) for e in registry if e.get("path") == str(project_root)), "")
    if not slug:
        pytest.skip("slug introuvable au registre du cockpit après `add`")

    process = subprocess.Popen(
        [
            sys.executable, "-m", "grimoire", "cockpit", "serve",
            "--port", str(port), "--no-open", "--no-refresh",
        ],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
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
def served_cockpit_multi(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[tuple[str, str, str]]:
    """Un cockpit qui sert DEUX projets réels, chacun sa tâche reconnaissable.

    Issue #140, critère d'acceptation : « le board change quand on change de
    projet ». `served_cockpit` ne prouve qu'une route répond 200 pour le
    projet demandé (lot 4) ; aucun harnais n'avait encore deux boards
    distincts à comparer.

    Deux projets **dédiés** — pas ``real_project``/``second_project`` : ces
    fixtures de session sont partagées avec `project_with_task` (ailleurs
    dans ce lot), qui prend la première tâche du ledger par position. Y
    ajouter une tâche ici déciderait silencieusement laquelle est « la
    première » pour tous les autres tests de la suite qui la lisent par
    contenu (« Vérifier la vue de travail »).
    """
    import json

    projects: dict[Path, str] = {
        tmp_path_factory.mktemp("board-switch-a") / "projet-board-a": "Tâche du projet A — visible seulement ici (#140)",
        tmp_path_factory.mktemp("board-switch-b") / "projet-board-b": "Tâche du projet B — visible seulement ici (#140)",
    }
    for root, title in projects.items():
        root.mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=str(root), check=False, capture_output=True)
        subprocess.run(
            [sys.executable, "-m", "grimoire", "init", ".", "-y", "--name", root.name, "--backend", "local"],
            cwd=str(root), check=False, capture_output=True, timeout=180,
        )
        if not (root / "_grimoire" / "kit").is_dir():
            pytest.skip("`grimoire init` indisponible ici")
        subprocess.run(
            [
                sys.executable, "-m", "grimoire", "task", "add", title,
                "-a", "distincte du board de l'autre projet", "--owner", "winston",
            ],
            cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=180,
        )

    project_a, project_b = projects.keys()
    port = _free_port()
    cockpit_home = tmp_path_factory.mktemp("cockpit-home-multi")
    env = dict(os.environ)
    env["GRIMOIRE_COCKPIT_HOME"] = str(cockpit_home)
    # Comme `served_cockpit` : le cwd de ce harnais est le dépôt du kit
    # lui-même, un projet Grimoire qu'on ne veut pas voir adopté à la place
    # des deux projets qu'on enrôle explicitement ci-dessous.
    env["GRIMOIRE_NO_COCKPIT"] = "1"
    env["NO_COLOR"] = "1"
    for root in (project_a, project_b):
        subprocess.run(
            [sys.executable, "-m", "grimoire", "cockpit", "add", str(root)],
            env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=60,
        )
    registry_path = cockpit_home / "registry.json"
    if not registry_path.is_file():
        pytest.skip("`grimoire cockpit add` n'a pas peuplé le registre")
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    slug_a = next((str(e.get("slug", "")) for e in registry if e.get("path") == str(project_a)), "")
    slug_b = next((str(e.get("slug", "")) for e in registry if e.get("path") == str(project_b)), "")
    if not slug_a or not slug_b:
        pytest.skip("slugs introuvables au registre du cockpit après `add`")

    process = subprocess.Popen(
        [
            sys.executable, "-m", "grimoire", "cockpit", "serve",
            "--port", str(port), "--no-open", "--no-refresh",
        ],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_ready(port, time.monotonic() + 60)
        yield f"http://127.0.0.1:{port}", slug_a, slug_b
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
        assert not _alive(process.pid), f"cockpit survivant : pid {process.pid}"


@pytest.fixture(scope="session")
def served_cockpit_triple(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[tuple[str, str, str, str]]:
    """Un cockpit qui sert TROIS projets réels — issue #510 point 5.

    Le fan-out de la Flotte (``GET /api/health`` + ``GET /api/memory/status``
    par projet du registre) ne se voit qu'à partir de plusieurs projets ; ni
    ``served_cockpit`` (un seul) ni ``served_cockpit_multi`` (deux, dédiée au
    board #140) n'en portent trois. Pas de tâche créée ici : ce harnais ne
    regarde que le comptage de requêtes réseau, jamais le contenu d'un board.
    """
    import json

    roots = [
        tmp_path_factory.mktemp(f"fleet-fanout-{letter}") / f"projet-flotte-{letter}"
        for letter in ("a", "b", "c")
    ]
    for root in roots:
        root.mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=str(root), check=False, capture_output=True)
        subprocess.run(
            [sys.executable, "-m", "grimoire", "init", ".", "-y", "--name", root.name, "--backend", "local"],
            cwd=str(root), check=False, capture_output=True, timeout=180,
        )
        if not (root / "_grimoire" / "kit").is_dir():
            pytest.skip("`grimoire init` indisponible ici")

    port = _free_port()
    cockpit_home = tmp_path_factory.mktemp("cockpit-home-triple")
    env = dict(os.environ)
    env["GRIMOIRE_COCKPIT_HOME"] = str(cockpit_home)
    # Comme `served_cockpit`/`served_cockpit_multi` : le cwd de ce harnais est
    # le dépôt du kit lui-même, un projet Grimoire qu'on ne veut pas voir
    # adopté à la place des trois projets enrôlés explicitement ci-dessous.
    env["GRIMOIRE_NO_COCKPIT"] = "1"
    env["NO_COLOR"] = "1"
    for root in roots:
        subprocess.run(
            [sys.executable, "-m", "grimoire", "cockpit", "add", str(root)],
            env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=60,
        )
    registry_path = cockpit_home / "registry.json"
    if not registry_path.is_file():
        pytest.skip("`grimoire cockpit add` n'a pas peuplé le registre")
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    slugs = [
        next((str(e.get("slug", "")) for e in registry if e.get("path") == str(root)), "")
        for root in roots
    ]
    if not all(slugs):
        pytest.skip("slugs introuvables au registre du cockpit après `add`")

    process = subprocess.Popen(
        [
            sys.executable, "-m", "grimoire", "cockpit", "serve",
            "--port", str(port), "--no-open", "--no-refresh",
        ],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_ready(port, time.monotonic() + 60)
        yield (f"http://127.0.0.1:{port}", *slugs)
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
        assert not _alive(process.pid), f"cockpit survivant : pid {process.pid}"


@pytest.fixture
def cockpit_workspace(browser: Browser, served_cockpit: tuple[str, str]) -> Iterator[Page]:
    """La coque, chargée sur le cockpit et ciblée sur le projet enrôlé."""
    served, slug = served_cockpit
    context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce", color_scheme="dark")
    page = context.new_page()
    page.goto(f"{served}/workspace/index.html?project={slug}#a-traiter", wait_until="domcontentloaded")
    page.wait_for_selector("body[data-ready='1']", timeout=30_000)
    try:
        yield page
    finally:
        context.close()


@pytest.fixture(scope="module")
def served_cockpit_upgrade(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[tuple[str, str, Path]]:
    """Un cockpit dédié, sur un projet jetable prêt à produire une proposition (#490).

    Portée « module » : le test qui applique le flow (`test_workspace_cockpit_upgrade_flow`) laisse le projet à
    jour, et l'écran de mise à jour (`..._update_screen_p44`) y trouverait « rien à écrire » s'il passait derrière
    lui dans la même part de CI. Un projet par fichier de tests coupe cette dépendance d'ordre.

    Dédié plutôt que ``served_cockpit``/``real_project`` (partagés par toute
    la session) : le flow complet que ce lot branche sur le bouton (``apply``
    = un vrai ``grimoire up``, ``verify`` qui recompare le manifeste mémoire)
    écrit dans le projet servi. Mutualiser ce coût avec les tests qui lisent
    ``real_project`` en continu aurait fait retomber son état sous leurs
    pieds — même piège que le clone kit partagé, à l'échelle d'un projet e2e.

    La fiche mémoire non raccordée, semée avant l'enrôlement, donne au nœud
    ``memory`` du flow quelque chose de concret à proposer : sans elle, un
    projet fraîchement scaffoldé n'a la plupart du temps ni override en
    dérive, ni besoin non résolu, ni fiche non raccordée — et le test ne
    prouverait rien sur « les propositions apparaissent dans Piloter ».
    """
    root = tmp_path_factory.mktemp("cockpit-upgrade") / "projet"
    root.mkdir(parents=True)
    created = subprocess.run(
        [sys.executable, "-m", "grimoire", "init", ".", "-y", "--name", "cockpit-upgrade", "--backend", "local"],
        cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=180,
    )
    if not (root / "_grimoire" / "kit").is_dir():
        pytest.skip(f"`grimoire init` indisponible ici : {created.stderr[-400:]}")

    learnings = root / "_grimoire" / "_memory" / "agent-learnings"
    learnings.mkdir(parents=True, exist_ok=True)
    (learnings / "monitoring.md").write_text(
        "# Monitoring\n\nSurveiller les métriques clés.\n", encoding="utf-8"
    )
    # Un projet à jour n'a rien à écrire (#908) : ce manifeste d'une version passée donne à `up` un vrai changement.
    manifest = root / "_grimoire" / "kit" / "agent-manifest.csv"
    manifest.write_text(manifest.read_text(encoding="utf-8") + "ancien-agent,ancien-agent.md,meta,retiré,\n", encoding="utf-8")
    # Un agent que le kit ne livre plus : sans rien à retirer, le flow se terminerait seul.
    agents = root / "_grimoire" / "kit" / "agents"
    template = sorted(agents.glob("*.md"))[0]
    (agents / "retired-specialist.md").write_text(
        template.read_text(encoding="utf-8").replace(template.stem, "retired-specialist"), encoding="utf-8"
    )

    port = _free_port()
    cockpit_home = tmp_path_factory.mktemp("cockpit-upgrade-home")
    env = dict(os.environ)
    env["GRIMOIRE_COCKPIT_HOME"] = str(cockpit_home)
    env["GRIMOIRE_NO_COCKPIT"] = "1"
    env["NO_COLOR"] = "1"
    added = subprocess.run(
        [sys.executable, "-m", "grimoire", "cockpit", "add", str(root)],
        env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=60,
    )
    registry_path = cockpit_home / "registry.json"
    if not registry_path.is_file():
        pytest.skip(f"`grimoire cockpit add` n'a pas peuplé le registre : {added.stderr[-400:]}")
    import json

    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    slug = next((str(e.get("slug", "")) for e in registry if e.get("path") == str(root)), "")
    if not slug:
        pytest.skip("slug introuvable au registre du cockpit après `add`")

    process = subprocess.Popen(
        [
            sys.executable, "-m", "grimoire", "cockpit", "serve",
            "--port", str(port), "--no-open", "--no-refresh",
        ],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_ready(port, time.monotonic() + 60)
        yield f"http://127.0.0.1:{port}", slug, root
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
        assert not _alive(process.pid), f"cockpit survivant : pid {process.pid}"


@pytest.fixture
def cockpit_upgrade_workspace(
    browser: Browser, served_cockpit_upgrade: tuple[str, str, Path]
) -> Iterator[Page]:
    """La coque, chargée sur le cockpit dédié et ciblée sur le projet jetable."""
    served, slug, _root = served_cockpit_upgrade
    context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce", color_scheme="dark")
    page = context.new_page()
    page.goto(f"{served}/workspace/index.html?project={slug}#a-traiter", wait_until="domcontentloaded")
    page.wait_for_selector("body[data-ready='1']", timeout=30_000)
    try:
        yield page
    finally:
        context.close()


@pytest.fixture(scope="session")
def browser() -> Iterator[Browser]:
    """Chromium, cherché là où il est réellement installé.

    ``tests/conftest.py`` détourne ``HOME`` pour qu'aucun test ne touche l'état
    réel du poste — et Playwright range ses navigateurs sous ``HOME``. Sans
    cette ligne, le harnais se skippe tout seul en annonçant « Chromium
    absent » alors qu'il est là : un faux vert de plus, exactement le mode de
    panne que ce dépôt traque.
    """
    os.environ.setdefault(
        "PLAYWRIGHT_BROWSERS_PATH", str(REAL_HOME / ".cache" / "ms-playwright")
    )
    with sync_playwright() as playwright:
        # `else` plutôt qu'un `yield` à la suite du `except` : `pytest.skip`
        # lève, mais rien dans sa signature ne le dit, et une analyse statique
        # lit donc `instance` comme possiblement non initialisée. La forme
        # ci-dessous rend l'affectation certaine pour un lecteur comme pour un
        # analyseur.
        try:
            instance = playwright.chromium.launch()
        except Exception as exc:  # pragma: no cover — navigateur non installé
            pytest.skip(f"Chromium absent : {exc} — `playwright install chromium`")
        else:
            _throttle_every_page(instance)
            try:
                yield instance
            finally:
                instance.close()


def _throttle_every_page(instance: Browser) -> None:
    """Applique ``GRIMOIRE_E2E_CPU_THROTTLE`` à toute page ouverte par ``instance``, sans que chaque fichier s'en charge.

    Les fichiers qui ouvrent leur propre contexte (l'Atelier, la mascotte) n'appellent pas ``throttle_cpu`` : on
    enveloppe ``new_context`` puis ``new_page`` pour que le ralentissement soit le même partout. Sans la variable,
    rien n'est enveloppé.
    """
    if float(os.environ.get("GRIMOIRE_E2E_CPU_THROTTLE", "1")) <= 1:
        return
    open_context = instance.new_context

    def new_context(*args: Any, **kwargs: Any) -> BrowserContext:
        context = open_context(*args, **kwargs)
        open_page = context.new_page

        def new_page() -> Page:
            page = open_page()
            throttle_cpu(page)
            return page

        context.new_page = new_page  # type: ignore[method-assign]
        return context

    instance.new_context = new_context  # type: ignore[method-assign]


@pytest.fixture
def workspace(browser: Browser, served: str) -> Iterator[Page]:
    """La coque, chargée et prête, sur « À traiter » : l'accueil (« Assistant ») a ses propres tests, et son champ de saisie
    prendrait les raccourcis clavier. `data-ready` dit que l'amorçage est fini.

    ``reduced_motion="reduce"`` n'est pas une commodité : la coque déclare des
    transitions de 120 ms sur ``color``, et ``getComputedStyle`` pendant une
    transition rend la valeur **interpolée**. Mesurer le contraste juste après
    un changement de thème donnait alors des encres sombres sur des surfaces
    claires — un échec fabriqué par le harnais. La feuille honore déjà
    ``prefers-reduced-motion`` ; le test s'en sert pour mesurer un état stable,
    et couvre au passage le chemin d'accessibilité.
    """
    context = browser.new_context(
        viewport={"width": 1440, "height": 900}, reduced_motion="reduce", color_scheme="dark"
    )
    page = context.new_page()
    throttle_cpu(page)
    page.goto(f"{served}/workspace/index.html#a-traiter", wait_until="domcontentloaded")
    page.wait_for_selector("body[data-ready='1']", timeout=30_000)
    try:
        yield page
    finally:
        context.close()


def throttle_cpu(page: Page) -> None:
    """Ralentit le processeur du navigateur si ``GRIMOIRE_E2E_CPU_THROTTLE`` > 1 (CDP, ``Emulation.setCPUThrottlingRate``).

    Reproduit un runner de CI chargé : un test qui ne tient que sur un poste rapide (attente non synchronisée, seuil
    de temps fixe) échoue alors à coup sûr au lieu de « passer à la relance ». Sans la variable, rien ne change.
    """
    slow = float(os.environ.get("GRIMOIRE_E2E_CPU_THROTTLE", "1"))
    if slow > 1:
        page.context.new_cdp_session(page).send("Emulation.setCPUThrottlingRate", {"rate": slow})


def open_scope_all(page: Page, hash_: str = "#flotte") -> None:
    """Rouvre la coque en portée « Tous les projets » (P31), sur *hash_*.

    La portée est la seule sélection de la coque et vit dans l'URL : la table
    de la Flotte, le portefeuille de Travail ou la recherche mémoire de tous
    les projets s'atteignent par ``?scope=all``, plus par un zoom propre à
    chaque espace.
    """
    base = page.url.split("?")[0].split("#")[0]
    page.goto(f"{base}?scope=all{hash_}", wait_until="domcontentloaded")
    page.wait_for_selector("body[data-ready='1']", timeout=30_000)


def open_atelier(page: Page, on: bool = True) -> None:
    """Rouvre (ou referme) les panneaux d'atelier de la coque (P62).

    Par défaut la coque ne montre que la barre du haut, le contenu et le panneau
    de détail. Rail, explorateur, inspecteur permanent, preuves et dock se
    rouvrent par la bascule ``setAtelier`` — la même que ⇧⌘L, la palette et le
    bouton « Panneaux » du pied de page. Un test qui mesure l'un d'eux l'ouvre ici
    plutôt que de supposer qu'il est là.
    """
    page.evaluate("(on) => window.GrimoireWorkspace.setAtelier(on)", on)
    page.wait_for_function(
        "(on) => document.documentElement.dataset.atelier === (on ? 'on' : 'off')", arg=on
    )


def open_tree_space(page: Page) -> None:
    """Se place dans Configuration › Fichiers, le seul espace qui remplit
    l'Explorateur de la coque (P78) : ailleurs le panneau et son bouton de rail
    n'existent pas."""
    page.evaluate("() => window.GrimoireWorkspace.goto('fichiers')")
    page.wait_for_selector("#explorer-body .sr-tree-file", state="attached", timeout=30_000)
