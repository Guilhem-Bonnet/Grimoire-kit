"""Le tableau des tâches voyage avec git, le registre non : aucun poste n'efface ce qu'un autre a fait.

Avant, chaque écriture récrivait le tableau depuis le seul registre du poste. Dans un clone, la première tâche
ajoutée faisait disparaître toutes les autres, sans rien dire.
"""

from __future__ import annotations

import logging
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from ruamel.yaml import YAML
from typer.testing import CliRunner

from grimoire.cli.app import app
from grimoire.core.exceptions import GrimoireMissionError
from grimoire.core.standard_state import resolve_active_task
from grimoire.core.task_board_ledger import ensure_task_board_via_ledger
from grimoire.missions import task_unification
from grimoire.missions.board import write_board
from grimoire.missions.ledger import MissionLedger
from grimoire.missions.schemas import TaskState
from grimoire.missions.service import DEFAULT_LEDGER_RELPATH, TaskService
from grimoire.missions.task_unification import migrate_standard_tasks

BOARD = Path("_grimoire/standard/task-board.yaml")
JOURNAL = Path(DEFAULT_LEDGER_RELPATH) / "events.jsonl"


def cards(root: Path) -> dict[str, dict[str, object]]:
    return {str(t["task_id"]): t for t in YAML(typ="safe").load(root / BOARD)["tasks"]}


def card(task_id: str, status: str, **fields: object) -> dict[str, object]:
    return {"task_id": task_id, "title": f"Tâche {task_id}", "status": status, "acceptance_criteria": ["ok"], **fields}


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """Un projet cloné : le tableau de l'équipe est là, aucun registre."""
    tasks = [card("a-1", "in_progress"), card("a-2", "accepted", covers=["EX-1"]), card("a-3", "released")]
    write_board(tmp_path / BOARD, {"tasks": tasks})
    return tmp_path


def test_la_premiere_tache_d_un_clone_n_efface_pas_les_autres(clone: Path) -> None:
    before = cards(clone)
    mine = TaskService(clone).add("Ma première tâche", ("un critère",)).task.id
    after = cards(clone)
    assert {tid: after[tid] for tid in before} == before, "rendues telles quelles"
    assert set(after) == {*before, mine}


def test_une_tache_d_un_autre_poste_n_entre_pas_au_registre(clone: Path) -> None:
    """Un état « acceptée » ne s'importe pas d'un fichier que n'importe qui peut écrire (ADR-005)."""
    service = TaskService(clone)
    mine = service.add("La mienne", ("ok",)).task.id
    assert [t.id for t in service.list_tasks()] == [mine]


def test_un_identifiant_deja_au_tableau_n_est_pas_redonne(tmp_path: Path) -> None:
    """Deux tâches au même identifiant partageraient leur dossier de preuve."""
    first = TaskService(tmp_path / "ailleurs").add("Livrer une carte", ("ok",)).task.id
    write_board(tmp_path / BOARD, {"tasks": [card(first, "accepted")]})
    second = TaskService(tmp_path).add("Livrer une carte", ("ok",)).task.id
    assert second != first
    assert set(cards(tmp_path)) == {first, second}


def test_un_identifiant_libere_par_un_trou_n_est_pas_redonne(tmp_path: Path) -> None:
    """Compter les tâches ne suffit pas : après l'import de la seule -002, le compte redonnait -002."""
    service = TaskService(tmp_path)
    mission = service.ledger.create_mission(title="m", origin="t").id
    service.ledger.create_task(mission, "Livrer", acceptance=("ok",), task_id="GAO-livrer-002")
    assert service.ledger.create_task(mission, "Livrer", acceptance=("ok",)).id == "GAO-livrer-003"


def test_deux_ajouts_au_meme_instant_font_deux_taches(tmp_path: Path) -> None:
    """Chaque appel ouvre son registre, comme deux commandes lancées en même temps."""
    (tmp_path / BOARD).parent.mkdir(parents=True)
    first = TaskService(tmp_path).add("La première", ("ok",)).task.id
    with ThreadPoolExecutor(8) as pool:
        added = set(pool.map(lambda n: TaskService(tmp_path).add(f"Livrer la page {n}", ("ok",)).task.id, range(24)))
    assert len(added) == 24
    assert {task.id for task in TaskService(tmp_path).list_tasks()} == {first, *added} == set(cards(tmp_path))


def test_une_tache_existante_n_est_jamais_remplacee(tmp_path: Path) -> None:
    service = TaskService(tmp_path)
    added = service.add("La mienne", ("ok",), ready=True)
    with pytest.raises(GrimoireMissionError, match="existe déjà"):
        service.ledger.create_task(added.mission_id, "Une autre", acceptance=("ok",), task_id=added.task.id)
    assert service.require(added.task.id).status is TaskState.READY


def git(root: Path, *args: str, ok: bool = True) -> None:
    identity = ("-c", "user.name=essai", "-c", "user.email=essai@example.invalid", "-c", "core.autocrlf=false")
    subprocess.run(["git", *identity, *args], cwd=root, check=ok, capture_output=True, timeout=60)


@pytest.fixture
def postes(tmp_path: Path) -> tuple[Path, Path]:
    """Deux clones du même dépôt, chacun son registre ; seul le tableau est suivi par git."""
    origin, alice, bob = tmp_path / "origine.git", tmp_path / "alice" / "projet", tmp_path / "bob" / "projet"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    git(tmp_path, "clone", "-q", str(origin), str(alice))
    write_board(alice / BOARD, {"tasks": []})
    TaskService(alice).add("Commune", ("ok",))
    share(alice, "départ")
    git(tmp_path, "clone", "-q", str(origin), str(bob))
    return alice, bob


def keep(root: Path, message: str, *files: Path | str) -> None:
    git(root, "add", *map(str, files or (BOARD,)))
    git(root, "commit", "-q", "-m", message)


def share(root: Path, message: str, *files: Path | str) -> None:
    keep(root, message, *files)
    git(root, "push", "-q", "origin", "HEAD:main")


def receive(root: Path, *, ok: bool = True) -> None:
    git(root, "pull", "-q", "--no-rebase", "origin", "main", ok=ok)


def test_deux_postes_se_partagent_le_tableau_par_git(postes: tuple[Path, Path]) -> None:
    alice, bob = postes
    hers = TaskService(alice).add("Celle d'Alice", ("ok",)).task.id
    share(alice, "alice")
    his = TaskService(bob).add("Celle de Bob", ("ok",)).task.id
    git(bob, "add", str(BOARD))
    git(bob, "commit", "-q", "-m", "bob")
    git(bob, "pull", "-q", "--no-rebase", "origin", "main", ok=False)
    assert "<<<<<<<" in (bob / BOARD).read_text(encoding="utf-8"), "deux ajouts au même endroit : git laisse un conflit"

    TaskService(bob).transition(his, TaskState.READY, "bob")  # le geste suivant règle le conflit
    assert {hers, his} < set(cards(bob))
    assert cards(bob)[his]["status"] == "ready"
    share(bob, "les deux")

    git(alice, "pull", "-q", "--no-rebase", "origin", "main")
    TaskService(alice).transition(hers, TaskState.READY, "alice")
    assert cards(alice)[his]["status"] == "ready", "l'avancée de Bob arrive chez Alice et y reste"
    share(alice, "alice avance")

    git(bob, "pull", "-q", "--no-rebase", "origin", "main")
    received = (bob / BOARD).read_text(encoding="utf-8")
    TaskService(bob).project_board()
    assert (bob / BOARD).read_text(encoding="utf-8") == received, "récrire sans rien changer ne crée aucun diff"


def test_deux_postes_ne_donnent_pas_le_meme_identifiant(postes: tuple[Path, Path], tmp_path: Path) -> None:
    """Chacun compte de son côté : deux tâches de même titre n'en feraient plus qu'une au tableau."""
    alice, bob = (TaskService(root).add("Livrer une carte", ("ok",)).task.id for root in postes)
    assert alice != bob
    alone = TaskService(tmp_path / "seul").add("Livrer une carte", ("ok",)).task.id
    assert alone.endswith("-001"), "sans dépôt distant, on compte"


def test_une_equipe_peut_versionner_le_journal(postes: tuple[Path, Path]) -> None:
    """La ligne que le guide conseille : git garde les lignes des deux postes, chaque tâche reste au registre."""
    alice, bob = postes
    (alice / ".gitattributes").write_text("_grimoire-runtime-output/ledger/*.jsonl merge=union\n", encoding="utf-8")
    share(alice, "le journal aussi", ".gitattributes", JOURNAL)
    git(bob, "pull", "-q", "--no-rebase", "origin", "main")

    hers = TaskService(alice).add("Livrer une carte", ("ok",)).task.id
    share(alice, "alice", BOARD, JOURNAL)
    his = TaskService(bob).add("Livrer une carte", ("ok",)).task.id
    keep(bob, "bob", BOARD, JOURNAL)
    git(bob, "pull", "-q", "--no-rebase", "origin", "main", ok=False)

    assert hers != his and "<<<<<<<" not in (bob / JOURNAL).read_text(encoding="utf-8")
    TaskService(bob).transition(his, TaskState.READY, "bob")
    assert {hers, his} < {task.id for task in TaskService(bob).list_tasks()}
    assert {hers, his} < set(cards(bob))


def test_une_tache_reprise_suit_son_auteur_tant_que_personne_n_y_touche_ici(postes: tuple[Path, Path]) -> None:
    alice, bob = postes
    [shared] = cards(alice)
    received = cards(bob)
    assert migrate_standard_tasks(bob).tasks_imported == 1  # « grimoire up » dans le clone
    assert cards(bob) == received, "reprendre une tâche ne change pas sa carte"
    TaskService(alice).transition(shared, TaskState.READY, "alice")
    share(alice, "alice avance")
    receive(bob)

    TaskService(bob).add("La mienne", ("ok",))
    assert cards(bob)[shared]["status"] == "ready", "le registre de Bob la croit encore proposée"

    TaskService(bob).transition(shared, TaskState.READY, "bob")
    TaskService(bob).claim(shared, "bob", "poste-de-bob")
    assert cards(bob)[shared]["status"] == "in_progress", "Bob s'en charge : sa carte est la plus récente"


def test_ce_qu_un_autre_poste_a_fait_de_ma_tache_reste_au_tableau(postes: tuple[Path, Path]) -> None:
    """Alice crée la tâche, Bob la prend. Le geste suivant d'Alice sur une autre tâche la remettait à « proposée »."""
    alice, bob = postes
    [shared] = cards(alice)
    migrate_standard_tasks(bob)
    TaskService(bob).transition(shared, TaskState.READY, "bob")
    TaskService(bob).claim(shared, "bob", "poste-de-bob")
    share(bob, "bob s'en charge")
    receive(alice)

    TaskService(alice).add("Autre chose", ("ok",))
    assert cards(alice)[shared]["status"] == "in_progress"
    assert migrate_standard_tasks(alice).tasks_imported == 0
    assert cards(alice)[shared]["status"] == "in_progress"

    TaskService(alice).transition(shared, TaskState.CANCELLED, "alice")
    assert cards(alice)[shared]["status"] == "archived", "le dernier geste est maintenant celui d'Alice"


def test_le_tick_ne_parle_pas_pour_l_autre_poste(postes: tuple[Path, Path]) -> None:
    """La reprise d'une tâche en cours prend un bail que personne ne tient ici : le tick le rend, l'autre travaille toujours."""
    alice, bob = postes
    service = TaskService(alice)
    working = service.add("Longue tâche", ("ok",), ready=True).task.id
    service.claim(working, "alice", "poste-d-alice")
    share(alice, "alice travaille")
    receive(bob)
    migrate_standard_tasks(bob)
    ledger = TaskService(bob).ledger
    assert ledger.reap(is_fenced=lambda _: True, now=datetime.now(UTC) + timedelta(days=30)).decisions
    assert TaskService(bob).require(working).status is TaskState.READY

    TaskService(bob).add("La mienne", ("ok",))
    assert cards(bob)[working]["status"] == "in_progress"


def test_un_bail_oublie_ne_defait_pas_la_prise_d_un_autre(postes: tuple[Path, Path]) -> None:
    """Alice prend la tâche puis l'oublie, Bob la reprend. Un mois plus tard, le tick d'Alice rend son bail."""
    alice, bob = postes
    [shared] = cards(alice)
    TaskService(alice).transition(shared, TaskState.READY, "alice")
    share(alice, "prête")
    receive(bob)
    migrate_standard_tasks(bob)
    TaskService(alice).claim(shared, "alice", "poste-d-alice")
    TaskService(bob).claim(shared, "bob", "poste-de-bob")
    received = (bob / BOARD).read_text(encoding="utf-8")
    (alice / BOARD).write_text(received, encoding="utf-8")

    ledger = TaskService(alice).ledger
    assert ledger.reap(is_fenced=lambda _: True, now=datetime.now(UTC) + timedelta(days=30)).decisions
    TaskService(alice).add("Autre chose", ("ok",))
    assert (cards(alice)[shared]["status"], cards(alice)[shared]["owner"]) == ("in_progress", "bob")


@pytest.mark.parametrize("gesture", ["comment", "prioritize"])
def test_un_geste_qui_n_avance_pas_une_tache_n_efface_pas_son_avancee(postes: tuple[Path, Path], gesture: str) -> None:
    """Alice la prend. Bob, dont le registre la croit encore à prendre, la commente ou change sa priorité."""
    alice, bob = postes
    [shared] = cards(alice)
    TaskService(alice).transition(shared, TaskState.READY, "alice")
    share(alice, "prête")
    receive(bob)
    migrate_standard_tasks(bob)
    TaskService(alice).claim(shared, "alice", "poste-d-alice")
    share(alice, "alice la prend")
    receive(bob)

    getattr(TaskService(bob), gesture)(shared, "high", "bob")
    assert cards(bob)[shared]["status"] == "in_progress"
    (alice / BOARD).write_text((bob / BOARD).read_text(encoding="utf-8"), encoding="utf-8")
    TaskService(alice).add("Autre chose", ("ok",))
    assert cards(alice)[shared]["status"] == "in_progress"


def test_une_priorite_posee_sur_la_tache_d_un_autre_attend_qu_on_la_fasse_avancer(postes: tuple[Path, Path]) -> None:
    """L'écrire tout de suite ferait osciller la carte : chaque poste y remettrait sa priorité à chaque geste."""
    _alice, bob = postes
    [shared] = cards(bob)
    migrate_standard_tasks(bob)
    received = cards(bob)[shared]
    TaskService(bob).prioritize(shared, "critical", "bob")
    assert cards(bob)[shared] == received
    TaskService(bob).transition(shared, TaskState.READY, "bob")
    assert cards(bob)[shared]["priority"] == "critical"


def test_une_horloge_en_avance_ne_fige_pas_la_tache_une_fois_remise(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / BOARD).parent.mkdir(parents=True)
    service = TaskService(tmp_path)
    mine = service.add("La mienne", ("ok",)).task.id
    with monkeypatch.context() as ahead:
        ahead.setattr("grimoire.missions.ledger._now_iso", lambda: (datetime.now(UTC) + timedelta(hours=2)).isoformat())
        service.transition(mine, TaskState.READY, "moi")
    taken = cards(tmp_path)[mine] | {"status": "in_progress", "updated_at": datetime.now(UTC).isoformat()}
    write_board(tmp_path / BOARD, {"tasks": [taken]})
    TaskService(tmp_path).add("Une autre", ("ok",))
    assert cards(tmp_path)[mine]["status"] == "in_progress"


def test_une_date_du_futur_ne_fige_pas_une_carte(tmp_path: Path) -> None:
    (tmp_path / BOARD).parent.mkdir(parents=True)
    service = TaskService(tmp_path)
    mine = service.add("La mienne", ("ok",), ready=True).task.id
    written = (tmp_path / BOARD).read_text(encoding="utf-8")
    invented = re.sub("updated_at: .*", "updated_at: '9999-01-01T00:00:00+00:00'", written.replace("status: ready", "status: accepted"))
    assert invented != written
    (tmp_path / BOARD).write_text(invented, encoding="utf-8")
    service.add("Une autre", ("ok",))
    assert cards(tmp_path)[mine]["status"] == "ready"


def test_un_titre_ne_passe_pas_pour_une_date(tmp_path: Path) -> None:
    (tmp_path / BOARD).parent.mkdir(parents=True)
    service = TaskService(tmp_path)
    mine = service.add("updated_at: '9999'", ("ok",), description="note\n  updated_at: '9999'\n  suite " + "x " * 200).task.id
    service.transition(mine, TaskState.READY, "moi")
    assert cards(tmp_path)[mine]["status"] == "ready"


def test_une_carte_suit_les_taches_dont_elle_depend(tmp_path: Path) -> None:
    """Personne n'a touché à la tâche elle-même : sa carte se récrit quand même."""
    (tmp_path / BOARD).parent.mkdir(parents=True)
    service = TaskService(tmp_path)
    first, then = (service.add(title, ("ok",)).task.id for title in ("D'abord", "Ensuite"))
    service.link(then, first)
    assert cards(tmp_path)[then]["blockers"]
    for state in (TaskState.READY, TaskState.CLAIMED, TaskState.RUNNING, TaskState.NEEDS_VERIFICATION, TaskState.CLOSED):
        service.ledger.transition_task(first, state, actor_id="moi")
    service.project_board()
    assert cards(tmp_path)[then]["blockers"] == []


def test_chaque_poste_range_les_cartes_dans_le_meme_ordre(postes: tuple[Path, Path]) -> None:
    """Ce qui attend un humain passe en tête (K6) : l'autre poste n'a pas la question, il le lit sur la carte."""
    alice, bob = postes
    service = TaskService(alice)
    service.add("À faire d'abord", ("ok",), ready=True)
    asking = service.add("Zut, une question", ("ok",), ready=True).task.id
    service.claim(asking, "agent", "session")
    service.ask(asking, "Quelle voie ?", "agent", options=("A", "B"))
    order = list(cards(alice))
    assert order[0] == asking
    share(alice, "alice")
    git(bob, "pull", "-q", "--no-rebase", "origin", "main")
    mine = TaskService(bob).add("La mienne", ("ok",)).task.id
    assert [tid for tid in cards(bob) if tid != mine] == order


@pytest.mark.parametrize("newest_first", [True, False], ids=["git merge", "git pull --rebase"])
def test_une_carte_en_conflit_garde_sa_version_la_plus_recente(tmp_path: Path, newest_first: bool) -> None:
    """``git merge``, ``git pull --rebase`` et ``git stash pop`` ne rangent pas les deux côtés dans le même ordre."""
    service = TaskService(tmp_path)
    (tmp_path / BOARD).parent.mkdir(parents=True)
    mine = service.add("La mienne", ("ok",)).task.id
    sides = [f"- task_id: b-1\n  title: x\n  status: {status}\n  updated_at: '{at}'\n"
             for status, at in (("review", "2026-12-02T10:00:00+00:00"), ("ready", "2026-12-01T10:00:00+00:00"))]
    first, second = sides if newest_first else reversed(sides)
    text = (tmp_path / BOARD).read_text(encoding="utf-8")
    (tmp_path / BOARD).write_text(f"{text}<<<<<<< HEAD\n{first}=======\n{second}>>>>>>> autre\n", encoding="utf-8")
    service.transition(mine, TaskState.READY, "moi")
    assert cards(tmp_path)["b-1"]["status"] == "review"


@pytest.mark.parametrize(
    "text",
    [
        "tasks: [{task_id: b-1, title: x, status: ready}]\n",
        '{"tasks": [{"task_id": "b-1", "title": "x", "status": "ready"}]}',
        "tasks:\n  - 'task_id': b-1\n    title: x\n    status: ready\n",
        "tasks:\n- title: x\n  status: ready\n  task_id: b-1\n",
        "tasks:\r\n- task_id: b-1\r\n  title: x\r\n  status: ready\r\n",
        "\ufefftasks:\n- task_id: b-1\n  title: x\n  status: ready\n",
    ],
    ids=["compact", "json", "clé entre guillemets", "identifiant en dernier", "fins de ligne Windows", "marque d'ordre"],
)
def test_une_carte_se_garde_quelle_que_soit_son_ecriture(tmp_path: Path, text: str) -> None:
    (tmp_path / BOARD).parent.mkdir(parents=True)
    (tmp_path / BOARD).write_bytes(text.encode("utf-8"))
    mine = TaskService(tmp_path).add("La mienne", ("ok",)).task.id
    assert set(cards(tmp_path)) == {"b-1", mine}
    assert cards(tmp_path)["b-1"] == {"task_id": "b-1", "title": "x", "status": "ready"}


def test_un_tableau_illisible_n_est_pas_recrit_et_cela_se_dit(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    (tmp_path / BOARD).parent.mkdir(parents=True)
    raw = "tasks: []\n".encode("utf-16")
    (tmp_path / BOARD).write_bytes(raw)
    with caplog.at_level(logging.WARNING):
        added = TaskService(tmp_path).add("La mienne", ("ok",))
    assert added.board_path is None and (tmp_path / BOARD).read_bytes() == raw
    assert "Ton changement est enregistré, mais le tableau partagé n'a pas suivi." in caplog.text
    assert [task.id for task in TaskService(tmp_path).list_tasks()] == [added.task.id]


@pytest.mark.parametrize("base", ["", "||||||| base\n"])
def test_un_conflit_garde_les_taches_des_deux_cotes(tmp_path: Path, base: str) -> None:
    service = TaskService(tmp_path)
    (tmp_path / BOARD).parent.mkdir(parents=True)
    mine = service.add("La mienne", ("ok",)).task.id
    text = (tmp_path / BOARD).read_text(encoding="utf-8").rstrip("\n")
    theirs = "\n".join(f"- task_id: {tid}\n  title: x\n  status: ready" for tid in ("b-1", "b-2"))
    (tmp_path / BOARD).write_text(
        f"{text}\n<<<<<<< HEAD\n- task_id: c-1\n  title: x\n  status: ready\n{base}=======\n{theirs}\n>>>>>>> origin/main\n",
        encoding="utf-8",
    )
    service.transition(mine, TaskState.READY, "moi")
    assert set(cards(tmp_path)) == {mine, "b-1", "b-2", "c-1"}


def test_un_tableau_casse_n_est_recrit_que_s_il_ne_porte_rien_d_autre(tmp_path: Path) -> None:
    service = TaskService(tmp_path)
    (tmp_path / BOARD).parent.mkdir(parents=True)
    service.add("La mienne", ("ok",))
    broken = (tmp_path / BOARD).read_text(encoding="utf-8") + "- task_id: b-1\n  title: [\n"
    (tmp_path / BOARD).write_text(broken, encoding="utf-8")
    assert service.add("Une autre", ("ok",)).board_path is None
    assert (tmp_path / BOARD).read_text(encoding="utf-8") == broken, "b-1 n'existe que là"
    result = CliRunner().invoke(app, ["task", "board", "export", str(tmp_path)])
    assert result.exit_code == 1

    (tmp_path / BOARD).write_text("tronqué: [", encoding="utf-8")
    service.add("Une troisième", ("ok",))
    assert len(cards(tmp_path)) == 3, "rien d'inconnu à perdre : le registre le remet en état"


def test_l_export_garde_les_taches_des_autres_sauf_ailleurs_ou_pour_une_mission(clone: Path) -> None:
    added = TaskService(clone).add("La mienne", ("ok",))
    assert CliRunner().invoke(app, ["task", "board", "export", str(clone)]).exit_code == 0
    assert set(cards(clone)) == {"a-1", "a-2", "a-3", added.task.id}
    assert CliRunner().invoke(app, ["task", "board", "export", str(clone), "--mission", added.mission_id]).exit_code == 0
    assert set(cards(clone)) == {added.task.id}


def test_standard_init_dans_un_clone_garde_le_tableau(clone: Path) -> None:
    ensure_task_board_via_ledger(clone, clone / BOARD, project_name="p")
    assert set(cards(clone)) == {"bootstrap", "a-1", "a-2", "a-3"}


def test_la_reprise_garde_les_taches_deja_au_registre(clone: Path) -> None:
    """« grimoire up » reprend celles du tableau : il en faisait disparaître les autres."""
    mine = TaskService(clone).add("La mienne", ("ok",)).task.id
    assert migrate_standard_tasks(clone).tasks_imported == 3
    assert set(cards(clone)) == {"a-1", "a-2", "a-3", mine}


def test_deux_reprises_en_meme_temps_se_partagent_le_travail(clone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Deux sessions qui s'ouvrent : la seconde échouait sur la première tâche que l'autre venait de reprendre."""
    alone, waiting = task_unification._import_one_task, ["l'autre session"]

    def as_the_other_does(ledger: MissionLedger, entry: dict[str, object]) -> None:
        if waiting:
            waiting.clear()
            assert migrate_standard_tasks(clone).tasks_imported == 3
        alone(ledger, entry)

    monkeypatch.setattr(task_unification, "_import_one_task", as_the_other_does)
    result = migrate_standard_tasks(clone)
    assert (result.tasks_imported, result.tasks_skipped) == (0, 3)
    assert {task.id: task.status for task in TaskService(clone).list_tasks()} == {
        "a-1": TaskState.RUNNING, "a-2": TaskState.CLOSED, "a-3": TaskState.CLOSED,
    }


def test_une_date_ecrite_sans_guillemets_n_arrete_pas_la_reprise(tmp_path: Path) -> None:
    write_board(tmp_path / BOARD, {"tasks": [
        card("a-1", "ready", due=date(2027, 1, 31), updated_at=datetime(2026, 12, 20, 10, tzinfo=UTC)),
    ]})
    assert migrate_standard_tasks(tmp_path).tasks_imported == 1
    assert TaskService(tmp_path).require("a-1").extra == {"due": "2027-01-31"}


def test_la_reprise_ne_fige_pas_le_compte_des_consignes(tmp_path: Path) -> None:
    write_board(tmp_path / BOARD, {"tasks": [card("a-1", "ready", directives_pending=2, directives_unacknowledged=1)]})
    migrate_standard_tasks(tmp_path)
    assert "directives_pending" not in cards(tmp_path)["a-1"]


def test_prendre_sa_tache_l_emporte_sur_celle_d_un_autre_poste(clone: Path) -> None:
    """Sans tâche prise, la seule carte « en cours » du tableau reste contrôlée, d'où qu'elle vienne."""
    service = TaskService(clone)
    mine = service.add("La mienne", ("ok",), ready=True).task.id
    assert resolve_active_task(clone, env={}).task_id == "a-1"
    service.claim(mine, "moi", "poste")
    assert resolve_active_task(clone, env={}).task_id == mine
