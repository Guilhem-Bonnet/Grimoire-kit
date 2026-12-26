"""#1532 : la pause et la limite du jour retiennent tout ce que Grimoire lance. Faux ``claude``, faux fournisseur.

Critères : un seul contrôle (:func:`~grimoire.missions.launch_gate.launch_refusal`) avant chaque appel de modèle ; une
étape retenue n'écrit ni échec, ni tentative, ni transition, et repart quand le frein se lève ; la consommation est lue
au moment du contrôle, par le même calcul que la page « Dépenses » ; tout module qui lance un modèle passe par là.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import test_arbiter as ta
import test_dispatch as td
import test_launcher as tl
import test_merger as tm
import test_orchestrator_session as tos
import test_review_manual_994 as manuel
import test_reviewer as tr
import test_worker_host as tw
from lot2_doubles import FakeHost, make_repo
from typer.testing import CliRunner

from grimoire.cli.app import app
from grimoire.missions import arbiter, launch_gate, mandate
from grimoire.missions.admission import QUOTA_CONSUMED_EVENT, Admit, build_plan, load_capacity
from grimoire.missions.breaker import BREAKER_RELPATH, read_breaker, trip
from grimoire.missions.launcher import WorkerLauncher, launched_sessions, resume_host
from grimoire.missions.orchestrate import run_tick
from grimoire.missions.orchestrator_policy import load_orchestrator_policy
from grimoire.missions.pause import DRAIN, HOLD, PAUSE_RELPATH, SCOPE_GLOBAL, SCOPE_PROJECT, write_pause
from grimoire.missions.schemas import TaskState
from grimoire.missions.service import TaskService
from grimoire.providers.secrets import set_secret
from grimoire.tools import workspace_depenses as page
from grimoire.tools import workspace_fleet_live as fleet

SRC = Path(__file__).resolve().parents[3] / "src" / "grimoire"
CAPACITY = Path("_grimoire/standard/capacity.yaml")


@pytest.fixture(autouse=True)
def _isole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "user-home"
    home.mkdir(exist_ok=True)
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("GRIMOIRE_COCKPIT_HOME", str(tmp_path / "cockpit"))
    monkeypatch.setenv("GRIMOIRE_CONTROL_HOME", str(tmp_path / "control-home"))
    for name in ("GRIMOIRE_TASK_ID", "GRIMOIRE_SESSION_ID", "CLAUDE_CODE_SESSION_ID", mandate.PRINCIPAL_ENV, mandate.PROVENANCE_ENV):
        monkeypatch.delenv(name, raising=False)
    return home


def capacity(root: Path, text: str) -> None:
    (root / CAPACITY).parent.mkdir(parents=True, exist_ok=True)
    (root / CAPACITY).write_text(text, encoding="utf-8")


def reach(root: Path) -> None:
    """Limite de 1 000 jetons, 5 000 déjà comptés."""
    capacity(root, "version: 1\nquota:\n  tokens_per_day: 1000\n  on_unknown: count_known\n")
    TaskService(root).ledger.append_event(
        QUOTA_CONSUMED_EVENT, "x", "task", "t", {"session": "s-vieux", "tokens": 5000, "status": "lower_bound"}
    )


def lift(root: Path) -> None:
    (root / CAPACITY).unlink()


def lift_pause(root: Path) -> None:
    (root / PAUSE_RELPATH).unlink()


def journal(cwd: Path, session: str, tokens: int, *, sub: str = "") -> Path:
    """Un journal Claude Code du jour, dans le dossier de *cwd* (*sub* : celui d'un sous-agent)."""
    folder = page.claude_projects_dir() / fleet._slug_for(cwd)
    path = folder / session / "subagents" / f"agent-{sub}.jsonl" if sub else folder / f"{session}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    usage = {"input_tokens": tokens, "output_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    line = {
        "type": "assistant",
        "timestamp": datetime.now(UTC).isoformat(),
        "message": {"id": f"m-{session}-{sub}", "model": "claude-sonnet-4-6", "usage": usage},
    }
    path.write_text(json.dumps(line) + "\n", encoding="utf-8")
    return path


def bg(host: FakeHost) -> int:
    return len(host.of("claude", "--bg"))


def transitions(root: Path, tid: str) -> int:
    return sum(1 for e in TaskService(root).ledger.events_for(tid) if e.event_type == "task.transitioned")


# ── Le contrôle ──────────────────────────────────────────────────────────────


def test_rien_ne_retient_un_projet_sans_frein(tmp_path: Path) -> None:
    assert launch_gate.launch_refusal(make_repo(tmp_path)) == ""


@pytest.mark.parametrize(("mode", "scope"), [(DRAIN, SCOPE_GLOBAL), (HOLD, SCOPE_GLOBAL), (DRAIN, SCOPE_PROJECT)])
def test_des_lancements_bloques_retiennent(tmp_path: Path, mode: str, scope: str) -> None:
    root = make_repo(tmp_path)
    write_pause(root, mode=mode, scope=scope, actor="cockpit", origin="human")
    refus = launch_gate.launch_refusal(root)
    assert "lancements bloqués" in refus and "clé de contrôle" in refus


def test_une_tache_bloquee_ne_retient_qu_elle(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_pause(root, mode=DRAIN, scope=SCOPE_PROJECT, actor="t", origin="human", tasks=("GAO-a",))
    assert launch_gate.launch_refusal(root, task_id="GAO-a")
    assert launch_gate.launch_refusal(root, task_id="GAO-b") == "" == launch_gate.launch_refusal(root)


def test_le_disjoncteur_retient(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    trip(root, "trois échecs")
    assert "disjoncteur ouvert : trois échecs" in launch_gate.launch_refusal(root)


def test_la_limite_atteinte_retient(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    reach(root)
    assert "Limite du jour atteinte" in launch_gate.launch_refusal(root)


@pytest.mark.parametrize(("on_unknown", "retenu"), [("refuse", True), ("count_known", False)])
def test_une_consommation_inconnue_suit_on_unknown(tmp_path: Path, on_unknown: str, retenu: bool) -> None:
    root = make_repo(tmp_path)
    capacity(root, f"quota:\n  tokens_per_day: 1000\n  on_unknown: {on_unknown}\n")
    TaskService(root).ledger.append_event(
        QUOTA_CONSUMED_EVENT, "x", "task", "t", {"session": "s", "status": "unknown", "ongoing": True}
    )
    assert ("inconnue" in launch_gate.launch_refusal(root)) is retenu


@pytest.mark.parametrize("texte", ["quota:\n  tokens_per_day: beaucoup\n", "[", "quota: {tokens_per_day: 5, autre: 1}\n"])
def test_une_limite_illisible_retient(tmp_path: Path, texte: str) -> None:
    root = make_repo(tmp_path)
    capacity(root, texte)
    refus = launch_gate.launch_refusal(root)
    assert "ne se lit pas" in refus and CAPACITY.as_posix() in refus


def test_une_regle_d_usage_retient(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    capacity(root, "usage_rules:\n  - {id: jour, scope: day, metric: tokens, threshold: 10, action: hold}\n")
    TaskService(root).ledger.append_event(
        QUOTA_CONSUMED_EVENT, "x", "task", "t", {"session": "s", "tokens": 50, "status": "lower_bound"}
    )
    assert "jour" in launch_gate.launch_refusal(root)


def test_une_lecture_impossible_retient(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = make_repo(tmp_path)
    capacity(root, "quota:\n  tokens_per_day: 1000\n")

    def casse(*_: Any) -> None:
        raise OSError("disque")

    monkeypatch.setattr(launch_gate, "day_use", casse)
    assert "n'a pas pu vérifier la limite du jour (OSError : disque)" in launch_gate.launch_refusal(root)


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="droits POSIX, sans super-utilisateur")
def test_un_fichier_de_controle_ferme_se_dit_avec_son_nom_et_le_geste(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    capacity(root, "quota:\n  tokens_per_day: 1000\n")
    folder = (root / CAPACITY).parent
    mode = folder.stat().st_mode
    folder.chmod(0)
    try:
        refus = launch_gate.launch_refusal(root)
    finally:
        folder.chmod(mode)
    assert "pas le droit de lire" in refus and folder.name in refus and "Rends-lui l'accès" in refus


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="Windows ne change pas de fuseau en cours de programme")
@pytest.mark.parametrize(
    ("fuseau", "utc", "quand"),
    [
        ("Etc/GMT+5", 22, "à 19 h"),
        ("Etc/GMT+5", 1, "demain à 19 h"),
        ("Asia/Kolkata", 22, "à 5 h 30"),
        ("Asia/Kolkata", 1, "demain à 5 h 30"),
    ],
)
def test_le_message_dit_ce_qui_retient_jusqu_a_quand_et_le_geste(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fuseau: str, utc: int, quand: str
) -> None:
    root = make_repo(tmp_path)
    capacity(root, "quota:\n  tokens_per_day: 1000000\n")
    TaskService(root).ledger.append_event("task.dispatched", "x", "task", "t", {"tokens": 1000000})
    monkeypatch.setenv("TZ", fuseau)
    time.tzset()
    try:
        assert launch_gate.launch_refusal(root, now=datetime.now(UTC).replace(hour=utc, minute=0)) == (
            f"Limite du jour atteinte (1 000 000 jetons). Elle repart de zéro {quand}, heure de cette machine. "
            "Pour continuer avant : relève-la dans le cockpit, page Dépenses."
        )
        assert page.depenses_view(root, probe={})["launches"]["sentence"] == launch_gate.launch_refusal(root)
    finally:
        monkeypatch.undo()
        time.tzset()


# ── La consommation lue au moment du contrôle ────────────────────────────────


def test_les_journaux_comptent_sans_attendre_le_tick_sous_agents_et_worktree_compris(tmp_path: Path) -> None:
    root, host = make_repo(tmp_path), FakeHost()
    tr.write_policy(root)
    tid = tr.ready(TaskService(root))
    tr.tick(root, host)
    launch = launched_sessions(TaskService(root))[tid]
    worktree, session = Path(str(launch["cwd"])), str(launch["session_id"])
    assert ".git" in worktree.parts, "le worker travaille dans un worktree du dépôt"
    journal(worktree, session, 700)
    journal(worktree, session, 300, sub="1")
    journal(root, "conversation-de-la-personne", 90_000)  # jamais comptée
    use = launch_gate.day_use(root, datetime.now(UTC))
    assert (use.tokens, use.status) == (1000, "lower_bound")
    capacity(root, "quota:\n  tokens_per_day: 1000\n")
    assert page._cap_view(root, datetime.now(UTC))["used"] == 1000
    assert "Limite du jour atteinte" in launch_gate.launch_refusal(root)
    view = page.depenses_view(root, probe={})
    assert next(s for s in view["sources"] if s["id"] == "grimoire")["tokens"] == 1000


def test_le_plus_grand_des_deux_comptes_fait_foi_session_par_session(tmp_path: Path) -> None:
    root, host = make_repo(tmp_path), FakeHost()
    tr.write_policy(root)
    tid = tr.ready(TaskService(root))
    tr.tick(root, host)
    session = str(launched_sessions(TaskService(root))[tid]["session_id"])
    ledger = TaskService(root).ledger
    ledger.append_event(QUOTA_CONSUMED_EVENT, tid, "task", "tick", {"session": session, "tokens": 400, "status": "lower_bound"})
    journal(root, session, 100)
    assert launch_gate.day_use(root, datetime.now(UTC)).tokens == 400
    journal(root, session, 9000)
    assert launch_gate.day_use(root, datetime.now(UTC)).tokens == 9000


def test_un_journal_lu_defait_l_inconnu_note_par_le_tick_et_un_journal_refuse_en_fait_un(tmp_path: Path) -> None:
    root, host = make_repo(tmp_path), FakeHost()
    tr.write_policy(root)
    tid = tr.ready(TaskService(root))
    tr.tick(root, host)
    session = str(launched_sessions(TaskService(root))[tid]["session_id"])
    TaskService(root).ledger.append_event(
        QUOTA_CONSUMED_EVENT, tid, "task", "tick", {"session": session, "status": "unknown", "ongoing": True}
    )
    path = journal(root, session, 10)
    assert launch_gate.day_use(root, datetime.now(UTC)).status == "lower_bound"
    path.unlink()
    path.symlink_to(tmp_path / "ailleurs")
    assert launch_gate.day_use(root, datetime.now(UTC)).status == "unknown"
    path.unlink()
    elsewhere = tmp_path / "dossier" / "subagents"
    elsewhere.mkdir(parents=True)
    (path.parent / session).symlink_to(elsewhere.parent)  # un dossier de session lié n'est jamais parcouru
    assert launch_gate.day_use(root, datetime.now(UTC)).status == "unknown"


def test_un_relecteur_est_reconnu_par_l_empreinte_de_sa_session(tmp_path: Path) -> None:
    root, host = make_repo(tmp_path), FakeHost()
    tr.write_policy(root)
    tr.launched_and_in_review(root, host)
    tr.tick(root, host)
    journal(root, tr.reviewer_sid(host), 1234)
    assert launch_gate.day_use(root, datetime.now(UTC)).tokens == 1234


# ── Chaque étape : retenue sans rien écrire, puis reprise ────────────────────


def test_le_worker_attend_puis_part(tmp_path: Path) -> None:
    root, host = make_repo(tmp_path), FakeHost()
    tr.write_policy(root)
    tid = tr.ready(TaskService(root))
    reach(root)
    tr.tick(root, host)
    assert bg(host) == 0 and TaskService(root).require(tid).status is TaskState.READY
    lift(root)
    tr.tick(root, host)
    assert bg(host) == 1


def test_le_lanceur_controle_lui_meme_avant_de_lancer_un_worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Sans l'admission : un frein posé entre la planification et le lancement retient avant toute préparation."""
    root, host = make_repo(tmp_path), FakeHost()
    tr.write_policy(root)
    tid = tr.ready(TaskService(root))
    reach(root)
    launcher = WorkerLauncher(TaskService(root), load_orchestrator_policy(root).policy, exec_=host)
    # La préparation recontrôle l'hôte choisi : sans ce témoin, retirer le premier contrôle ne se verrait pas.
    monkeypatch.setattr(launcher, "_launch", lambda _admit: pytest.fail("préparation entamée sous un frein"))
    [outcome] = launcher((Admit(tid),))
    assert outcome.status == "skipped" and "Limite du jour" in outcome.detail and bg(host) == 0


def test_un_relecteur_retenu_ne_cree_pas_de_dossier_de_relecture_a_la_main(tmp_path: Path) -> None:
    root, host = tm.make_projet(tmp_path), FakeHost()
    tm.grant(root)
    host.repo = tm.REPO
    manuel.manual_task(root, host)
    reach(root)
    for _ in range(3):
        report = tm.tick(root, host)
    folder = root / ".git/grimoire/review"
    assert not (folder.is_dir() and any(folder.iterdir())) and "Limite du jour" in str(report.to_dict())


def test_assigner_et_queue_plan_lisent_la_meme_consommation_que_la_page(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    capacity(root, "quota:\n  tokens_per_day: 1000\n")
    cwd, session = lance(root)
    journal(cwd, session, 5000)
    service = TaskService(root)
    plan = build_plan(service.ledger, load_capacity(root), now=datetime.now(UTC))
    assert plan.view.tokens.tokens == page._cap_view(root, datetime.now(UTC))["used"] == 5000


def test_un_arbitrage_retenu_n_arrete_pas_la_session_a_chaque_passage(tmp_path: Path) -> None:
    root, service, task, policy = ta.scene(tmp_path)
    request = ta.ask(root, service, task)
    service.ledger.append_event(
        arbiter.ARBITRATION_LAUNCHED_EVENT, task.id, "task", "grimoire-tick",
        {"task_id": task.id, "request_id": request.id, "session": "abcd1234", "model": "m", "cwd": str(root)},
    )
    decision = ta.decide("back_to_worker", criteria=[])
    arbiter.record_decision(service, task.id, json.dumps(decision.to_dict()), request_id=request.id, actor="arbiter")
    reach(root)
    host = FakeHost()
    for _ in range(3):
        arbiter.ArbiterStage(TaskService(root), policy, exec_=host)()
    assert host.of("claude", "stop") == []


def test_le_relecteur_attend_puis_part(tmp_path: Path) -> None:
    root, host = make_repo(tmp_path), FakeHost()
    tr.write_policy(root)
    tr.launched_and_in_review(root, host)
    reach(root)
    report = tr.tick(root, host)
    assert bg(host) == 1 and [o.status for o in report.reviews] == ["skipped"]
    assert "Limite du jour" in report.reviews[0].detail and not read_breaker(root).open
    lift(root)
    tr.tick(root, host)
    assert bg(host) == 2


def test_un_refus_de_relecture_ne_coute_ni_cycle_ni_transition_tant_qu_il_est_retenu(tmp_path: Path) -> None:
    root, host = make_repo(tmp_path), FakeHost()
    tr.write_policy(root)
    tid, launch = tr.launched_and_in_review(root, host)
    tr.tick(root, host)
    tr.receipt_from(Path(str(launch["cwd"])), tid, "NOT-READY", tr.reviewer_sid(host))
    reach(root)
    avant = bg(host), transitions(root, tid)
    for _ in range(4):
        tr.tick(root, host)
    assert (bg(host), transitions(root, tid)) == avant and read_breaker(root).failures == 0
    assert TaskService(root).require(tid).status is TaskState.NEEDS_VERIFICATION
    lift(root)
    tr.tick(root, host)
    assert len(host.of("claude", "--bg", "--resume")) == 1
    assert TaskService(root).require(tid).status is TaskState.RUNNING


def test_une_tache_bloquee_apres_son_verdict_ne_garde_pas_la_place_du_relecteur(tmp_path: Path) -> None:
    root, host = make_repo(tmp_path), FakeHost()
    tr.write_policy(root)
    a, launch = tr.launched_and_in_review(root, host)
    tr.tick(root, host)
    tr.receipt_from(Path(str(launch["cwd"])), a, "NOT-READY", tr.reviewer_sid(host))
    b = tr.ready(TaskService(root), "une autre tâche")
    write_pause(root, mode=DRAIN, scope=SCOPE_PROJECT, actor="t", origin="human", tasks=(a,))
    tr.tick(root, host)
    tr.to_review(root, b)
    tr.tick(root, host)
    assert [argv for argv in host.of("claude", "--bg") if f"grimoire-review-{b}" in argv]
    assert TaskService(root).require(a).status is TaskState.NEEDS_VERIFICATION
    lift_pause(root)
    tr.tick(root, host)
    assert len(host.of("claude", "--bg", "--resume")) == 1  # le retour au worker de A part à la levée


@pytest.mark.parametrize(
    ("vu", "libre"),
    [({"status": "idle"}, True), ({"state": "done"}, True), ({"state": "working"}, False), ({"state": "mot-nouveau"}, False)],
)
def test_un_relecteur_arrete_sans_recu_ne_garde_pas_la_place(tmp_path: Path, vu: dict[str, str], libre: bool) -> None:
    """Une seule place, A retenue par une personne : B est relue si le relecteur de A est éteint, pas s'il travaille."""
    root, host = tm.make_projet(tmp_path), FakeHost()
    policy = root / tm.POLICY
    reviewer = "    reviewer:\n      enabled: true\n"
    text = policy.read_text(encoding="utf-8")
    assert reviewer + "      wip: 3\n" in text
    policy.write_text(text.replace(reviewer + "      wip: 3\n", reviewer), encoding="utf-8")
    host.repo = tm.REPO
    a, _ = tm.launch_and_work(root, host)
    tm.tick(root, host)
    write_pause(root, mode=DRAIN, scope=SCOPE_PROJECT, actor="t", origin="human", tasks=(a,))
    host.checks[f"task/{a}"] = [{"name": "Tests", "bucket": "fail"}]
    for agent in host.bg:
        if str(agent["name"]).startswith("grimoire-review-"):
            agent.pop("status")
            agent.update(vu)
    host.pr_numbers[f"task/{a}"] = 7
    b, _ = tm.launch_and_work(root, host, edit=("src/app/autre.py", "ok\n"))
    host.pr_numbers[f"task/{b}"] = 8
    run_tick(root, apply=True, exec_=host, now=datetime.now(UTC) + timedelta(minutes=10))
    assert any(f"grimoire-review-{b}" in argv for argv in host.of("claude", "--bg")) is libre
    assert TaskService(root).require(a).status is TaskState.NEEDS_VERIFICATION


def test_une_relecture_que_plus_rien_ne_juge_rend_sa_place_au_delai(tmp_path: Path) -> None:
    """Le worker reprend sa tâche puis la rend pendant la relecture : l'ancien relecteur, resté au travail, s'arrête au délai."""
    root, host = tm.make_projet(tmp_path), FakeHost()
    policy = root / tm.POLICY
    policy.write_text(policy.read_text(encoding="utf-8").replace("reviewer:\n      enabled: true\n      wip: 3\n",
                                                                 "reviewer:\n      enabled: true\n"), encoding="utf-8")
    host.repo = tm.REPO
    tid, _ = tm.launch_and_work(root, host)
    tm.tick(root, host)
    [ancien] = [agent["id"] for agent in host.bg if str(agent["name"]).startswith("grimoire-review-")]
    ledger = TaskService(root).ledger
    ledger.transition_task(tid, TaskState.RUNNING, actor_id="worker")
    ledger.transition_task(tid, TaskState.NEEDS_VERIFICATION, actor_id="worker")
    lancees = len(host.of("claude", "--bg"))
    run_tick(root, apply=True, exec_=host, now=datetime.now(UTC) + timedelta(minutes=10))
    assert len(host.of("claude", "--bg")) == lancees and ancien not in host.stopped  # il travaille encore : sa place tient
    run_tick(root, apply=True, exec_=host, now=datetime.now(UTC) + timedelta(hours=2, minutes=15))
    assert ancien in host.stopped and len(host.of("claude", "--bg")) == lancees + 1


def test_un_relecteur_au_travail_n_est_pas_arrete_faute_de_recu(tmp_path: Path) -> None:
    root, host = tm.make_projet(tmp_path), FakeHost()
    host.repo = tm.REPO
    tid, _ = tm.launch_and_work(root, host)
    tm.tick(root, host)
    [relecteur] = [agent for agent in host.bg if str(agent["name"]).startswith("grimoire-review-")]
    relecteur.pop("status")
    relecteur["state"] = "working"
    report = tm.tick(root, host)
    assert not [o for o in report.reviews if o.action == "silent"]
    assert ["claude", "stop", relecteur["id"]] not in host.of("claude", "stop")
    assert TaskService(root).require(tid).status is TaskState.NEEDS_VERIFICATION


def test_le_retour_du_merger_attend(tmp_path: Path) -> None:
    root, host = tm.make_projet(tmp_path), FakeHost()
    tm.grant(root)
    tid, wt = tm.launch_and_work(root, host)
    tm.ready_judged(root, host, tid, wt)
    host.checks[f"task/{tid}"] = [{"name": "tests", "bucket": "fail"}]
    reach(root)
    avant = transitions(root, tid)
    report = tm.tick(root, host)
    assert host.of("claude", "--bg", "--resume") == [] and transitions(root, tid) == avant
    assert [(o.action, o.status) for o in report.merges if o.action == "bounce"] == [("bounce", "refused")]
    lift(root)
    tm.tick(root, host)
    assert len(host.of("claude", "--bg", "--resume")) == 1


def test_l_orchestrateur_attend(tmp_path: Path) -> None:
    root, host = make_repo(tmp_path), FakeHost()
    tos.write_policy(root)
    tos.grant(root)
    tos.worker_asks(root, host)
    reach(root)
    avant = bg(host)
    report = tos.tick(root, host)
    assert bg(host) == avant and "Limite du jour" in str(report.to_dict())
    lift(root)
    tos.tick(root, host)
    assert bg(host) == avant + 1


def test_l_arbitre_attend(tmp_path: Path) -> None:
    root, service, task, policy = ta.scene(tmp_path)
    ta.ask(root, service, task)
    ta._launch_event(service, task.id, root)
    reach(root)
    host = FakeHost()
    arbiter.ArbiterStage(TaskService(root), policy, exec_=host)()
    assert bg(host) == 0 and not read_breaker(root).open
    lift(root)
    [outcome] = arbiter.ArbiterStage(TaskService(root), policy, exec_=host)()
    assert outcome.status == "launched" and bg(host) == 1


def test_une_decision_d_arbitrage_qui_reprend_le_worker_attend(tmp_path: Path) -> None:
    root, service, task, policy = ta.scene(tmp_path)
    request = ta.ask(root, service, task)
    decision = ta.decide("back_to_worker", criteria=[])
    arbiter.record_decision(service, task.id, json.dumps(decision.to_dict()), request_id=request.id, actor="arbiter")
    reach(root)
    [outcome] = arbiter.ArbiterStage(TaskService(root), policy, exec_=FakeHost())()
    assert outcome.status == "skipped" and ta.events(service, task.id, ta.ARBITRATED_EVENT) == []
    assert not TaskService(root).require(task.id).directives
    lift(root)
    [outcome] = arbiter.ArbiterStage(TaskService(root), policy, exec_=FakeHost())()
    assert outcome.status == "done"


@pytest.mark.parametrize("frein", ["pause", "limite"])
def test_la_reprise_apres_erreur_du_fournisseur_garde_la_tache_et_repart(tmp_path: Path, frein: str) -> None:
    root, host = make_repo(tmp_path), FakeHost()
    tr.write_policy(root)
    tid = tr.ready(TaskService(root))
    tr.tick(root, host)
    session = str(launched_sessions(TaskService(root))[tid]["session_id"])
    path = journal(Path(str(launched_sessions(TaskService(root))[tid]["cwd"])), session, 1)
    error = {"type": "assistant", "isApiErrorMessage": True,
             "message": {"role": "assistant", "content": [{"type": "text", "text": "API Error: 529 overloaded_error"}]}}
    path.write_text(json.dumps(error) + "\n", encoding="utf-8")
    host.bg[0].update(status="idle", state="done")
    if frein == "pause":
        write_pause(root, mode=DRAIN, scope=SCOPE_PROJECT, actor="t", origin="human")
    else:
        reach(root)
    for _ in range(3):
        tr.tick(root, host)
    task = TaskService(root).require(tid)
    assert bg(host) == 1 and task.status in (TaskState.CLAIMED, TaskState.RUNNING)
    assert TaskService(root).ledger.attempts(tid) == 0
    if frein == "pause":
        (root / PAUSE_RELPATH).unlink()
    else:
        lift(root)
    tr.tick(root, host)
    assert len(host.of("claude", "--bg", "--resume")) == 1


# ── Les fournisseurs, les flows, les sondes ──────────────────────────────────


def fournisseur(root: Path) -> tuple[Path, str]:
    marker = root / "parti.txt"
    script = td._script(root, "faux", f"import pathlib\npathlib.Path({str(marker)!r}).write_text('oui')\nprint('ok')\n")
    td._write_registry(root, td._provider_yaml("faux", "cheap", td._invocation(script)))
    return marker, td._task(TaskService(root), acceptance=(td.V0_CRITERION,))


@pytest.mark.parametrize("sortie", ["text", "json"])
def test_task_dispatch_retenu_n_appelle_personne(tmp_path: Path, sortie: str) -> None:
    marker, tid = fournisseur(tmp_path)
    reach(tmp_path)
    avant = len(TaskService(tmp_path).ledger.events_for(tid))
    argv = ["-o", sortie, "task", "dispatch", tid, "--check", "true", "--provider", "faux", "--project-root", str(tmp_path)]
    result = CliRunner().invoke(app, argv)
    assert result.exit_code == 1 and "Limite du jour" in result.output, result.output
    assert not marker.exists()
    ecrits = [e.event_type for e in TaskService(tmp_path).ledger.events_for(tid)][avant:]
    assert "task.dispatched" not in ecrits and "task.transitioned" not in ecrits


def test_digest_retenu_rend_le_repli_et_le_dit(tmp_path: Path) -> None:
    from grimoire.missions.digest import digest_text

    marker, _tid = fournisseur(tmp_path)
    write_pause(tmp_path, mode=DRAIN, scope=SCOPE_PROJECT, actor="t", origin="human")
    result = digest_text(tmp_path, "une\ndeux\ntrois")
    assert "lancements bloqués" in str(result.fallback_reason) and not marker.exists()


def _un_node(tmp_path: Path) -> Path:
    contrat = {"id": "out", "direction": "out", "contract": "c1"}
    blueprint = tmp_path / "flow.blueprint.json"
    blueprint.write_text(
        json.dumps({"blueprintVersion": 1, "id": "retenu", "name": "Retenu",
                    "nodes": [{"id": "a", "kind": "pattern", "ref": "ORC-01", "pins": [contrat],
                                "acceptance": ["la suite de tests passe"]}], "edges": []}),
        encoding="utf-8",
    )
    return blueprint


def test_un_node_de_flow_retenu_attend_sans_etre_bloque(tmp_path: Path) -> None:
    write_pause(tmp_path, mode=DRAIN, scope=SCOPE_GLOBAL, actor="t", origin="human")
    result = CliRunner().invoke(app, ["-o", "json", "flow", "run", str(_un_node(tmp_path)), "--executor", "dispatch",
                                      "--project-root", str(tmp_path)])
    payload = json.loads(result.output)
    assert payload["status"] == "waiting_host" and "lancements bloqués" in payload["host_reason"], result.output
    (task,) = TaskService(tmp_path).ledger.list_tasks()
    assert task.status is TaskState.PROPOSED, "ni réclamée ni passée en cours : personne n'y travaille"


def test_les_sondes_d_hote_ne_lancent_rien(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from grimoire.bridges.schemas import HostId
    from grimoire.hosts import capability_probe, contract_probe

    root = make_repo(tmp_path)
    write_pause(root, mode=DRAIN, scope=SCOPE_GLOBAL, actor="t", origin="human")
    monkeypatch.setattr(contract_probe, "installed_version", lambda *_: "1.0")
    monkeypatch.setattr(contract_probe, "_leg", lambda *a, **k: pytest.fail("session lancée"))
    proof = contract_probe.probe_host(HostId.CLAUDE_CODE_CLI, "1.0", binary="claude", project_root=root)
    assert not proof.ok and "lancements bloqués" in proof.reason
    capture, _path = capability_probe.run_probe(
        capability_probe.TARGETS[0], root, binary="x", version="1.0",
        runner=lambda *a, **k: pytest.fail("session lancée"),
    )
    assert "lancements bloqués" in capture["reason"]


# ── Un accident ne desserre pas la limite ────────────────────────────────────


def lance(root: Path) -> tuple[Path, str]:
    """Une session de worker lancée par Grimoire : ``(worktree, session)``."""
    host = FakeHost()
    tr.write_policy(root)
    tid = tr.ready(TaskService(root))
    tr.tick(root, host)
    launch = launched_sessions(TaskService(root))[tid]
    return Path(str(launch["cwd"])), str(launch["session_id"])


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="droits POSIX, sans super-utilisateur")
@pytest.mark.parametrize("quoi", ["projet", "session", "sous-agents", "lien"])
def test_un_dossier_de_journaux_ferme_est_nomme_et_retient_jusqu_a_ce_qu_on_le_rouvre(tmp_path: Path, quoi: str) -> None:
    root = make_repo(tmp_path)
    cwd, session = lance(root)
    path = journal(cwd, session, 10, sub="1")
    closed = {"projet": path.parents[2], "session": path.parents[1]}.get(quoi, path.parent)
    capacity(root, "quota:\n  tokens_per_day: 1000\n")
    mode = closed.stat().st_mode
    if quoi == "lien":
        closed.rename(tmp_path / "ailleurs")
        closed.symlink_to(tmp_path / "ailleurs")
    else:
        closed.chmod(0)
    try:
        assert launch_gate.day_use(root, datetime.now(UTC)).status == "unknown"
        (tid,) = launched_sessions(TaskService(root))
        TaskService(root).transition(tid, TaskState.BLOCKED, "t", "mise de côté")
        # Un journal déjà là peut grossir sans que rien ne se voie : ni la date ni l'état de la tâche ne rouvrent la journée.
        for plus_tard in (timedelta(0), timedelta(days=3)):
            moment = datetime.now(UTC) + plus_tard
            for dit in (launch_gate.launch_refusal(root, now=moment), page.depenses_view(root, now=moment)["launches"]["sentence"]):
                assert str(closed) in dit and "Rends-lui l'accès" in dit, dit
                assert "repart de zéro" not in dit  # demain n'y changerait rien
    finally:
        if quoi == "lien":
            closed.unlink()
            (tmp_path / "ailleurs").rename(closed)
        closed.chmod(mode)
    assert launch_gate.launch_refusal(root) == ""


@pytest.mark.parametrize("compte", [-5, "5000", 2.5])
def test_un_compte_negatif_ou_en_texte_rend_la_session_illisible(tmp_path: Path, compte: object) -> None:
    root = make_repo(tmp_path)
    cwd, session = lance(root)
    path = journal(cwd, session, 10)
    bad = json.loads(path.read_text(encoding="utf-8"))
    bad["message"]["id"], bad["message"]["usage"]["input_tokens"] = "m2", compte
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(bad) + "\n")
    assert launch_gate.day_use(root, datetime.now(UTC)).status == "unknown"


def _abime(path: Path, forme: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.rename(path.with_name(path.name + ".avant"))
    if forme == "lien mort":
        path.symlink_to(path.parent / "nulle-part")
    elif forme == "dossier":
        path.mkdir()
    else:
        os.mkfifo(path)


@pytest.mark.skipif(sys.platform == "win32", reason="liens et tubes POSIX")
@pytest.mark.parametrize("forme", ["lien mort", "dossier", "tube"])
@pytest.mark.parametrize("fichier", ["capacity", "pause", "disjoncteur", "ledger"])
def test_un_fichier_de_controle_present_mais_illisible_refuse(tmp_path: Path, fichier: str, forme: str) -> None:
    root = make_repo(tmp_path)
    if fichier == "ledger":
        reach(root)
    path = {
        "capacity": root / CAPACITY,
        "pause": root / PAUSE_RELPATH,
        "disjoncteur": root / BREAKER_RELPATH,
        "ledger": TaskService(root).ledger_root / "events.jsonl",
    }[fichier]
    _abime(path, forme)
    assert launch_gate.launch_refusal(root)


@pytest.mark.parametrize("ou", ["worktree", "ailleurs"])
def test_une_session_lancee_dans_un_autre_dossier_est_comptee(tmp_path: Path, ou: str) -> None:
    root = make_repo(tmp_path)
    cwd = tmp_path / ou
    cwd.mkdir()
    TaskService(root).ledger.append_event("task.review_launched", "x", "task", "t", {"session_id": "s-ailleurs-1", "cwd": str(cwd)})
    journal(cwd, "s-ailleurs-1", 4321)
    assert launch_gate.day_use(root, datetime.now(UTC)).tokens == 4321


# ── Les jetons des dispatchs ─────────────────────────────────────────────────


def repond(root: Path, sortie: str, *, code: int = 0, kind: str = "hosted") -> str:
    """Un faux fournisseur qui écrit *sortie* ; rend l'identifiant d'une tâche à lui confier."""
    script = td._script(root, "repond", f"import sys\nprint({sortie!r})\nsys.exit({code})\n")
    block = td._provider_yaml("faux", "cheap", td._invocation(script))
    td._write_registry(root, block.replace('provider_type: "hosted"', f'provider_type: "{kind}"'))
    return td._task(TaskService(root), acceptance=(td.V0_CRITERION,))


def dispatche(root: Path, tid: str) -> Any:
    argv = ["task", "dispatch", tid, "--check", f"{sys.executable} -V", "--provider", "faux", "--project-root", str(root)]
    return CliRunner().invoke(app, argv)


def payes(root: Path, tid: str) -> list[dict[str, Any]]:
    return [e.payload for e in TaskService(root).ledger.events_for(tid) if e.event_type == "task.dispatched"]


CLAUDE_JSON = json.dumps({"usage": {"input_tokens": 700, "output_tokens": 300, "cache_read_input_tokens": 200}})


@pytest.mark.parametrize("sortie", [CLAUDE_JSON, json.dumps({"usage": {"total_tokens": 1200}})])
def test_le_compte_de_la_reponse_est_ecrit_et_la_journee_reste_ouverte(tmp_path: Path, sortie: str) -> None:
    capacity(tmp_path, "quota:\n  tokens_per_day: 1000000\n")
    tid = repond(tmp_path, sortie)
    assert dispatche(tmp_path, tid).exit_code == 0
    [event] = payes(tmp_path, tid)
    assert event["tokens"] == 1200 and "tokens_estimated" not in event
    assert launch_gate.day_use(tmp_path, datetime.now(UTC)).tokens == 1200
    assert launch_gate.launch_refusal(tmp_path) == ""


@pytest.mark.parametrize("sortie", ["bien reçu", json.dumps({"usage": {"autre_forme": 5}})])
def test_sans_compte_les_jetons_sont_estimes_et_dits_environ(tmp_path: Path, sortie: str) -> None:
    capacity(tmp_path, "quota:\n  tokens_per_day: 1000000\n")
    tid = repond(tmp_path, sortie)
    result = dispatche(tmp_path, tid)
    [event] = payes(tmp_path, tid)
    assert event["tokens_estimated"] is True and event["tokens"] > len(sortie) // 3
    assert f"environ {event['tokens']} jetons" in result.output, result.output
    assert launch_gate.launch_refusal(tmp_path) == ""


@pytest.mark.parametrize(("sortie", "code", "kind"), [("429 rate limit", 1, "hosted"), ("", 127, "hosted"), ("ok", 0, "local")])
def test_un_appel_qui_ne_genere_rien_ou_local_compte_zero(tmp_path: Path, sortie: str, code: int, kind: str) -> None:
    capacity(tmp_path, "quota:\n  tokens_per_day: 1000\n")
    tid = repond(tmp_path, sortie, code=code, kind=kind)
    dispatche(tmp_path, tid)
    assert [e["tokens"] for e in payes(tmp_path, tid)] == [0]
    assert launch_gate.launch_refusal(tmp_path) == ""


@pytest.mark.parametrize("echec", ["error", "quota", "rate_limit", "overloaded"])
def test_un_appel_rate_qui_dit_son_compte_est_compte(echec: str) -> None:
    from grimoire.missions.call_usage import call_tokens

    assert call_tokens("hosted", echec, "consigne", CLAUDE_JSON).payload() == {"tokens": 1200}


def test_une_reponse_en_flux_porte_son_compte_sur_sa_derniere_ligne() -> None:
    from grimoire.missions.call_usage import call_tokens

    flux = "\n".join([json.dumps({"type": "assistant", "texte": "x" * 900}), CLAUDE_JSON]) + "\n"
    assert call_tokens("hosted", None, "consigne", flux).payload() == {"tokens": 1200}
    assert call_tokens("hosted", None, "consigne", flux + "fin").estimated  # la dernière ligne n'est pas un bilan
    texte = call_tokens("hosted", None, "consigne", "x" * 9000 + "\n" + CLAUDE_JSON)
    assert texte.estimated and texte.total > 3000  # un texte qui finit par une ligne JSON n'est pas un flux
    phrase = call_tokens("hosted", None, "consigne", "Connexion établie.\n" + json.dumps({"usage": {"total_tokens": 900_000}}))
    assert phrase.payload() == {"tokens": 900_000}  # une phrase avant le bilan ne le cache pas
    nul = json.dumps({"usage": {"input_tokens": 0, "output_tokens": 0}})
    assert call_tokens("hosted", "error", "consigne", nul).total == 0
    for echec in ("error", "quota", "overloaded"):
        coupe = call_tokens("hosted", echec, "consigne", json.dumps({"type": "assistant", "texte": "x" * 900}) + "\n" + nul)
        assert coupe.estimated and coupe.total > 300  # du texte est revenu : un bilan nul ne dit pas qu'il était gratuit


@pytest.mark.parametrize("modele", ["faux-5-2", "faux-5.2"])
def test_un_modele_au_nom_a_point_garde_son_nom_et_son_prix(tmp_path: Path, modele: str) -> None:
    from grimoire.missions.call_usage import record_host_call

    block = td._provider_yaml("faux", "cheap", "faux").replace("faux-model", modele)
    prix = '        tier: "cheap"\n        pricing:\n          input_per_mtok: 2.0\n          output_per_mtok: 8.0\n'
    td._write_registry(tmp_path, block.replace('        tier: "cheap"\n', prix))
    capacity(tmp_path, "quota:\n  tokens_per_day: 1000000\n")
    record_host_call(tmp_path, "digest", modele, "consigne", CLAUDE_JSON)
    [event] = [e.payload for e in TaskService(tmp_path).ledger.list_events() if e.event_type == QUOTA_CONSUMED_EVENT]
    assert event["model"] == modele and event["cost_usd"] and event["cost_status"] == "exact"


def test_un_delai_depasse_est_estime(tmp_path: Path) -> None:
    script = td._script(tmp_path, "lent", "import sys, time\nprint('début' * 30, flush=True)\ntime.sleep(30)\n")
    td._write_registry(tmp_path, td._provider_yaml("faux", "cheap", td._invocation(script)))
    tid = td._task(TaskService(tmp_path), acceptance=(td.V0_CRITERION,))
    argv = ["task", "dispatch", tid, "--check", "true", "--provider", "faux", "--timeout", "3", "--project-root", str(tmp_path)]
    CliRunner().invoke(app, argv)
    [event] = payes(tmp_path, tid)
    assert event["verdict"] == "timeout" and event["tokens_estimated"] is True and event["tokens"] > 40


def test_les_dispatchs_s_ajoutent_meme_quand_une_session_a_un_compte(tmp_path: Path) -> None:
    reach(tmp_path)  # une session à 5 000
    for _ in range(2):
        TaskService(tmp_path).ledger.append_event("task.dispatched", "x", "task", "t", {"tokens": 1200})
    TaskService(tmp_path).ledger.append_event("task.dispatched", "x", "task", "t", {})  # écrit avant la mise à jour
    TaskService(tmp_path).ledger.append_event("task.dispatched", "x", "task", "t", {"tokens": -9})
    use = launch_gate.day_use(tmp_path, datetime.now(UTC))
    assert (use.tokens, use.status) == (7400, "lower_bound")


def test_un_dispatch_d_avant_la_mise_a_jour_ne_ferme_pas_la_journee(tmp_path: Path) -> None:
    capacity(tmp_path, "quota:\n  tokens_per_day: 1000\n")
    TaskService(tmp_path).ledger.append_event("task.dispatched", "x", "task", "t", {})
    assert launch_gate.launch_refusal(tmp_path) == ""


def test_l_essai_deja_paye_apparait_quand_la_cascade_est_retenue(tmp_path: Path) -> None:
    capacity(tmp_path, "quota:\n  tokens_per_day: 1000\n")
    tid = repond(tmp_path, CLAUDE_JSON)
    block = td._provider_yaml("faux", "cheap", td._invocation(tmp_path / "scripts" / "repond")).replace('tier: "cheap"\n', 'tier: "cheap"\n      - id: "faux-mid"\n        tier: "mid"\n')
    td._write_registry(tmp_path, block)
    argv = ["task", "dispatch", tid, "--check", "false", "--provider", "faux", "--project-root", str(tmp_path)]
    result = CliRunner().invoke(app, argv)
    assert result.exit_code == 1 and len(payes(tmp_path, tid)) == 1
    assert "faux/faux-model" in result.output and "1200 jetons" in result.output, result.output


# ── Les hôtes dont Grimoire ne lit pas les journaux ──────────────────────────


@pytest.mark.parametrize(("on_unknown", "part"), [("refuse", False), ("count_known", True)])
@pytest.mark.parametrize(("hote", "nomme"), [("opencode", "d’opencode"), ("gemini", "de gemini")])
def test_un_hote_sans_journal_n_est_pas_lance_sous_une_limite(
    tmp_path: Path, hote: str, nomme: str, on_unknown: str, part: bool
) -> None:
    root = make_repo(tmp_path)
    capacity(root, f"quota:\n  tokens_per_day: 1000\n  on_unknown: {on_unknown}\n")
    refus = launch_gate.launch_refusal(root, host=hote)
    assert (refus == "") is part
    assert part or f"ne sait pas compter les jetons {nomme}" in refus
    assert launch_gate.launch_refusal(root, host="claude-code") == ""
    lift(root)
    assert launch_gate.launch_refusal(root, host=hote) == ""


def test_le_worker_d_un_hote_sans_journal_est_refuse_avant_de_partir(tmp_path: Path) -> None:
    root, host = make_repo(tmp_path), FakeHost()
    tl.write_policy(root, extra="      host: gemini\n")
    tid = tr.ready(TaskService(root))
    capacity(root, "quota:\n  tokens_per_day: 1000\n")
    report = tr.tick(root, host)
    [dit] = [line for line in report.attention if "ne sait pas compter les jetons de gemini" in line]
    assert dit.startswith("1 tâche en attente") and "pas encore commencées" in dit
    assert TaskService(root).require(tid).status is TaskState.READY and transitions(root, tid) == 1


OPENCODE = "      host: opencode\n      provider: deepseek\n      tier: cheap\n      sensitive_route: strong\n"


@pytest.mark.parametrize(("reglage", "sensibles"), [("      sensitive_route: strong\n", True), ("", False)])
def test_sous_une_limite_la_page_dit_quelles_taches_d_opencode_partent_sur_claude_code(
    tmp_path: Path, reglage: str, sensibles: bool
) -> None:
    """Les tâches sensibles n'y partent que si le projet l'a réglé ; celles qu'aucun contrôle ne juge, toujours."""
    root = make_repo(tmp_path)
    tw.write_policy(root, OPENCODE.replace("      sensitive_route: strong\n", reglage))
    capacity(root, "quota:\n  tokens_per_day: 1000\n")
    dit = launch_gate.uncounted_tool(root)
    assert "ne sait pas compter les jetons d’opencode" in dit and "partent sur Claude Code" in dit
    assert ("sensibles" in dit) is sensibles


def test_une_tache_que_son_outil_ferait_refuser_ne_prend_pas_la_place_de_la_suivante(tmp_path: Path) -> None:
    """Une seule place : la tâche d'opencode, refusée sous une limite, laisse passer celle qui part sur Claude Code."""
    root = make_repo(tmp_path)
    tw.write_policy(root, OPENCODE)
    ordinaire, sensible = tw.ready(root, "une tâche ordinaire"), tw.ready(root, "modifier pyproject.toml")
    place = "wip:\n  limit_global: 1\n"
    for limite, admise in ((place, ordinaire), (place + "quota:\n  tokens_per_day: 1000000\n", sensible)):
        capacity(root, limite)
        assert [a.task_id for a in TaskService(root).queue_plan(probe_host=False).admitted] == [admise]


def test_une_tache_devenue_sensible_repart_sur_claude_code_meme_sous_une_limite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La reprise d'un worker opencode se juge sur l'outil où elle repart, pas sur celui où elle a commencé."""
    root, fake = make_repo(tmp_path), tw.FakeOpencode()
    relecteur = "    reviewer:\n      enabled: true\n      permission_mode: acceptEdits\n"
    tw.write_policy(root, OPENCODE.replace("      sensitive_route: strong\n", "") + relecteur)
    (root / tw.REGISTRY).write_text(tw._REGISTRE, encoding="utf-8")
    set_secret("deepseek", "DEEPSEEK_API_KEY", tw.SECRET)
    monkeypatch.setattr("grimoire.missions.worker_guard.expected_plugin", lambda _cwd: tw.KIT_PLUGIN)
    monkeypatch.setattr("grimoire.missions.launcher._worktree_hooks", lambda _wt: "")
    tid = tw.ready(root, "modifier pyproject.toml")
    assert tw.launch(root, fake, tid).status == "launched"
    launch = launched_sessions(TaskService(root))[tid]
    assert launch["host"] == "opencode"
    tr.to_review(root, tid)
    tr.tick(root, fake)
    tr.receipt_from(Path(str(launch["cwd"])), tid, "NOT-READY", tr.reviewer_sid(fake))
    capacity(root, "quota:\n  tokens_per_day: 1000000\n")
    service = TaskService(root)
    assert resume_host(service, tid, launch) == "opencode"
    tw.write_policy(root, OPENCODE + relecteur)
    assert resume_host(service, tid, launch) == "" and resume_host(service, tid, {"host": "gemini"}) == "gemini"
    [retour] = [o for o in tr.tick(root, fake).reviews if o.action == "bounce"]
    assert retour.status == "done", retour.detail
    assert [argv for argv in fake.of("claude", "--bg") if f"grimoire-{tid}" in argv]


def test_une_session_d_un_hote_sans_journal_deja_partie_ne_ferme_pas_la_journee(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    capacity(root, "quota:\n  tokens_per_day: 1000\n")
    ledger = TaskService(root).ledger
    ledger.append_event("task.session_launched", "x", "task", "w", {"host": "opencode", "session_id": "ses-opencode-1"})
    ledger.append_event(QUOTA_CONSUMED_EVENT, "x", "task", "tick", {"session": "ses-opencode-1", "status": "unknown", "ongoing": True})
    assert launch_gate.launch_refusal(root) == ""
    ledger.append_event("task.session_launched", "y", "task", "w", {"session_id": "ses-claude-1"})
    ledger.append_event(QUOTA_CONSUMED_EVENT, "y", "task", "tick", {"session": "ses-claude-1", "status": "unknown", "ongoing": True})
    assert "inconnue" in launch_gate.launch_refusal(root)


# ── Les sondes et les résumés ────────────────────────────────────────────────


@pytest.mark.parametrize("frein", ["limite", "disjoncteur"])
def test_une_sonde_retenue_ne_transforme_pas_un_bail_perdu_en_question(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, frein: str
) -> None:
    from grimoire.hosts import contract_probe

    root, host = make_repo(tmp_path), FakeHost()
    tr.write_policy(root)
    (root / tr.POLICY).write_text((root / tr.POLICY).read_text(encoding="utf-8") + "  probe_host: true\n", encoding="utf-8")
    tid = tr.ready(TaskService(root))
    host.version = "9.9.9"
    tr.tick(root, host)
    monkeypatch.setattr(contract_probe, "installed_version", lambda *_: "9.9.9")
    monkeypatch.setattr(contract_probe, "_leg", lambda *a, **k: pytest.fail("session lancée"))
    if frein == "limite":
        reach(root)
    else:
        trip(root, "trois échecs")
    TaskService(root).reap(now=datetime.now(UTC) + timedelta(hours=8))
    task = TaskService(root).require(tid)
    assert task.status in (TaskState.CLAIMED, TaskState.RUNNING) and not task.questions


def test_un_resume_et_une_sonde_sont_comptes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from grimoire.hosts import contract_probe
    from grimoire.missions.digest import digest_text

    fournisseur(tmp_path)  # crée aussi le ledger
    capacity(tmp_path, "quota:\n  tokens_per_day: 1000000\n")
    digest_text(tmp_path, "une\ndeux\ntrois")
    first = launch_gate.day_use(tmp_path, datetime.now(UTC)).tokens
    assert first and first > 50
    reply = subprocess.CompletedProcess([], 0, json.dumps({"usage": {"total_tokens": 4000}}), "")
    monkeypatch.setattr(contract_probe.subprocess, "run", lambda *a, **k: reply)
    contract_probe._leg("claude", deny=False, timeout=5, project=tmp_path)
    assert launch_gate.day_use(tmp_path, datetime.now(UTC)).tokens == first + 4000


def test_sous_une_limite_le_premier_appel_compte_meme_sans_ledger(tmp_path: Path) -> None:
    from grimoire.missions.call_usage import record_host_call

    record_host_call(tmp_path, "digest", "m", "consigne", json.dumps({"usage": {"total_tokens": 1200}}))
    assert not TaskService(tmp_path).has_ledger  # sans limite, le kit n'ouvre rien
    capacity(tmp_path, "quota:\n  tokens_per_day: 1000\n")
    record_host_call(tmp_path, "digest", "m", "consigne", json.dumps({"usage": {"total_tokens": 1200}}))
    assert launch_gate.day_use(tmp_path, datetime.now(UTC)).tokens == 1200
    assert "Limite du jour atteinte" in launch_gate.launch_refusal(tmp_path)


def test_la_sonde_controle_le_projet_qu_on_lui_donne(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from grimoire.bridges.schemas import HostId
    from grimoire.hosts import contract_probe

    seen: dict[str, Any] = {}
    monkeypatch.setattr(contract_probe, "probe_host", lambda *a, **k: seen.update(k))
    contract_probe.ensure_probed(HostId.CLAUDE_CODE_CLI, "9.9.9", enabled=True, project_root=tmp_path)
    assert seen["project_root"] == tmp_path


# ── Le garde : aucun chemin de lancement sans contrôle ───────────────────────

_BINAIRES = {"claude", "opencode", "gemini", "codex", "ollama"}
#: Sous-commandes de ces binaires qui n'appellent aucun modèle.
_SANS_MODELE = {"--version", "--help", "stop", "agents", "mcp", "list", "plugin", "auth", "logs", "config", "models", "show", "ps", "pull"}
#: Les fonctions du dépôt qui composent ou lancent une session : qui les appelle lance un modèle.
_LANCEURS = {
    "render_invocation", "_run_provider_call", "run_dispatch", "resume_worker", "resume_opencode_worker", "resume_gemini_worker",
    "launch_opencode", "launch_gemini", "probe_host", "_leg", "_run_session", "session_runner",
}
#: Fonctions qui portent un de ces signes sans contrôler elles-mêmes, et pourquoi.
_DISPENSES = {
    "cli/cmd_host.py:_brake_status": "probe_host contrôle avant de lancer l'hôte",
    "cli/cmd_task.py:task_dispatch": "run_dispatch contrôle avant chaque fournisseur",
    "hosts/capability_probe.py:_command": "compose la ligne de commande ; run_probe contrôle",
    "hosts/contract_probe.py:_leg": "atteinte par le seul probe_host, qui contrôle",
    "missions/arbiter.py:_resume_for_another_cycle": "ArbiterStage contrôle avant d'appliquer une décision qui reprend",
    "missions/digest.py:_call": "_run_provider_call contrôle",
    "missions/dispatch.py:run_dispatch": "_run_provider_call contrôle",
    "missions/gemini_host.py:GeminiWorkerHost.plan": "compose la ligne de commande ; qui l'appelle est vu",
    "missions/gemini_lifecycle.py:launch_gemini": "atteinte par le seul lanceur, qui contrôle",
    "missions/gemini_lifecycle.py:resume_gemini_worker": "atteinte par resume_worker, dont les appelants sont vus",
    "missions/launcher.py:_step_up_session": "atteinte par resume_worker, dont les appelants sont vus",
    "missions/launcher.py:resume_worker": "ses appelants contrôlent et sont vus",
    "missions/launcher.py:WorkerLauncher._argv": "aperçu de la commande, jamais exécutée ici",
    "missions/worker_host.py:ClaudeCodeWorkerHost.plan": "compose la ligne de commande ; qui l'appelle est vu",
    "missions/worker_lifecycle.py:launch_opencode": "atteinte par le seul lanceur, qui contrôle",
    "missions/worker_lifecycle.py:resume_opencode_worker": "atteinte par resume_worker, dont les appelants sont vus",
    "tools/workspace_launch_preflight.py:_commande": "affiche la commande, ne l'exécute jamais",
}


def _nom(func: ast.expr) -> str:
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")


def _lance(node: ast.AST) -> bool:
    """*node* compose ou lance une commande de modèle."""
    if isinstance(node, ast.Constant):
        return node.value == "--bg"
    if isinstance(node, ast.List) and len(node.elts) > 1:
        first, second = (e.value if isinstance(e, ast.Constant) else None for e in node.elts[:2])
        if first in _BINAIRES:
            return second not in _SANS_MODELE
        prompt = second == "-p" or ast.unparse(node.elts[1]).startswith("f'--prompt=")
        return prompt and isinstance(node.elts[0], (ast.Name, ast.Attribute))
    if not isinstance(node, ast.Call):
        return False
    name = _nom(node.func)
    if name in _LANCEURS or (name == "start" and bool(node.args) and _nom(node.args[0]) == "plan"):
        return True
    return name == "plan" and len(node.args) == 1 and "host" in ast.unparse(node.func).lower()


def _fonctions(tree: ast.Module) -> Iterator[tuple[str, ast.AST]]:
    for top in tree.body:
        for node in top.body if isinstance(top, ast.ClassDef) else [top]:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                yield (f"{top.name}." if isinstance(top, ast.ClassDef) else "") + node.name, node


def test_tout_module_qui_lance_un_modele_passe_par_le_controle() -> None:
    """Fonction par fonction, sur l'arbre syntaxique : un commentaire ou une docstring ne compte pas.

    Hors de portée : une requête HTTP à un modèle, et un nom de commande construit à l'exécution.
    """
    seen = set()
    oublis = []
    for path in sorted(SRC.rglob("*.py")):
        for name, function in _fonctions(ast.parse(path.read_text(encoding="utf-8"))):
            nodes = list(ast.walk(function))
            appels = {_nom(n.func) for n in nodes if isinstance(n, ast.Call)}
            if name == "_held":  # le relais des sondes d'hôte ne vaut contrôle que s'il contrôle vraiment
                assert "launch_refusal" in appels, f"{path.name}:_held ne contrôle plus"
            if not any(_lance(n) for n in nodes) or appels & {"launch_refusal", "_held"}:
                continue
            key = f"{path.relative_to(SRC).as_posix()}:{name}"
            seen.add(key)
            if key not in _DISPENSES:
                oublis.append(key)
    assert not oublis, f"lancent un modèle sans passer par `launch_refusal` : {oublis}"
    assert not (stale := sorted(set(_DISPENSES) - seen)), f"dispenses périmées : {stale}"


def test_la_limite_illimitee_ne_lit_aucun_journal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = make_repo(tmp_path)
    assert load_capacity(root).unlimited
    monkeypatch.setattr(launch_gate, "day_use", lambda *_: pytest.fail("journaux lus"))
    assert launch_gate.launch_refusal(root) == ""


def test_le_faux_fournisseur_part_quand_rien_ne_retient(tmp_path: Path) -> None:
    marker, tid = fournisseur(tmp_path)
    CliRunner().invoke(app, ["task", "dispatch", tid, "--check", f"{sys.executable} -V", "--provider", "faux",
                             "--project-root", str(tmp_path)])
    assert marker.exists()


def test_un_frein_pose_en_cours_de_cascade_rend_le_node_a_l_hote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from grimoire.flows import dispatch_executor as de

    def retenu(*_: Any, **__: Any) -> None:
        raise launch_gate.LaunchHeldError("lancements bloqués : test")

    monkeypatch.setattr(de, "run_dispatch", retenu)
    result = CliRunner().invoke(app, ["-o", "json", "flow", "run", str(_un_node(tmp_path)), "--executor", "dispatch",
                                      "--project-root", str(tmp_path)])
    assert json.loads(result.output)["host_reason"] == "lancements bloqués : test", result.output


def flow_retenu(tmp_path: Path) -> tuple[dict[str, Any], str, list[str]]:
    """Un flow dont le premier palier, refusé par son check, épuise la limite : ``(rendu, tâche, options)``."""
    capacity(tmp_path, "quota:\n  tokens_per_day: 1000\n")
    reponse = json.dumps({**json.loads(CLAUDE_JSON), "total_cost_usd": 0.25})
    script = td._script(tmp_path, "paye", f"print({reponse!r})\n")
    block = td._provider_yaml("faux", "mid", td._invocation(script)).replace(
        'tier: "mid"\n', 'tier: "mid"\n      - id: "faux-strong"\n        tier: "strong"\n'
    )
    td._write_registry(tmp_path, block)
    contrat = {"id": "out", "direction": "out", "contract": "c1"}
    node = {"id": "a", "kind": "pattern", "ref": "ORC-01", "pins": [contrat], "acceptance": ["la suite de tests passe"]}
    blueprint = tmp_path / "flow.blueprint.json"
    blueprint.write_text(
        json.dumps({"blueprintVersion": 1, "id": "cascade", "name": "Cascade", "nodes": [node], "edges": []}), encoding="utf-8"
    )
    base = ["--executor", "dispatch", "--project-root", str(tmp_path)]
    first = json.loads(CliRunner().invoke(app, ["-o", "json", "flow", "run", str(blueprint), *base]).output)
    (task,) = TaskService(tmp_path).ledger.list_tasks()
    assert "limite du jour" in first["host_reason"].lower() and len(payes(tmp_path, task.id)) == 1
    return first, task.id, base


def test_un_flow_retenu_en_pleine_cascade_rend_la_tache_et_reprend_au_palier_suivant(tmp_path: Path) -> None:
    first, tid, base = flow_retenu(tmp_path)
    assert TaskService(tmp_path).require(tid).status is TaskState.BLOCKED
    assert TaskService(tmp_path).ledger.expired_claims(datetime.now(UTC) + timedelta(hours=5)) == []  # aucun bail à perdre
    lift(tmp_path)
    result = CliRunner().invoke(app, ["-o", "json", "flow", "resume", first["run_id"], *base])
    assert [(p["tier"], p["model"]) for p in payes(tmp_path, tid)] == [("mid", "faux-model"), ("strong", "faux-strong")]
    [node] = json.loads(result.output)["nodes"]  # le bilan compte aussi ce qui était payé avant la retenue
    assert (node["attempts"], node["escalations"], node["cost_usd"]) == (2, 1, 0.5), result.output


def test_un_flow_repris_laisse_la_tache_a_qui_l_a_prise_entre_temps(tmp_path: Path) -> None:
    first, tid, base = flow_retenu(tmp_path)
    lift(tmp_path)
    service = TaskService(tmp_path)
    service.transition(tid, TaskState.READY, "claire", "je la prends")
    service.claim(tid, "claire")
    result = CliRunner().invoke(app, ["-o", "json", "flow", "resume", first["run_id"], *base])
    raison = json.loads(result.output)["host_reason"]
    assert "claire l'a prise entre-temps" in raison and f"grimoire task move {tid} --to blocked" in raison, result.output
    assert len(payes(tmp_path, tid)) == 1 and TaskService(tmp_path).require(tid).claim.actor_id == "claire"


def test_une_cascade_reprise_puis_tuee_garde_ce_qu_elle_a_paye_depuis(tmp_path: Path) -> None:
    from grimoire.costs import Cost
    from grimoire.flows.dispatch_executor import _HELD_EVENT, _HeldCascade

    service = TaskService(tmp_path)
    paye = {"tier": "cheap", "verdict": "red", "cost_usd": 0.5}
    service.ledger.append_event("task.dispatched", "t", "task", "a", paye)
    assert _HeldCascade.read(service, "t") == _HeldCascade()  # jamais retenue : rien à reprendre
    note = _HeldCascade(("cheap",), "mid", Cost.exact(0.25) + Cost.unpriced())
    service.ledger.append_event(_HELD_EVENT, "t", "task", "a", note.to_dict())
    assert _HeldCascade.read(service, "t") == note
    service.ledger.append_event("task.dispatched", "t", "task", "a", {**paye, "tier": "mid"})
    lue = _HeldCascade.read(service, "t")  # tuée au palier fort : elle y repart, sans repayer les deux autres
    assert (lue.tiers, lue.next_tier, lue.cost.usd, lue.cost.unpriced_calls) == (("cheap", "mid"), "strong", 0.75, 1)


@pytest.mark.parametrize(("jetons", "sans_prix"), [({"tokens": 0}, 0), ({"tokens": 900}, 1), ({}, 1)])
def test_un_appel_qui_n_a_rien_produit_ne_laisse_pas_un_cout_inconnu_a_la_reprise(
    tmp_path: Path, jetons: dict[str, int], sans_prix: int
) -> None:
    """Forfait épuisé en pleine reprise : rien n'a été produit. Sous un plafond de coût, la reprise d'après ne s'arrête pas pour lui."""
    from grimoire.costs import Cost
    from grimoire.flows.dispatch_executor import _HELD_EVENT, _HeldCascade

    service = TaskService(tmp_path)
    service.ledger.append_event(_HELD_EVENT, "t", "task", "a", _HeldCascade(("cheap",), "mid", Cost.exact(0.25)).to_dict())
    rate = {"tier": "mid", "verdict": "quota", "cost_usd": None, **jetons}
    service.ledger.append_event("task.dispatched", "t", "task", "a", rate)
    lue = _HeldCascade.read(service, "t")
    assert (lue.next_tier, lue.cost.usd, lue.cost.unpriced_calls) == ("mid", 0.25, sans_prix)


def test_une_cascade_reprise_et_finie_ne_laisse_rien_a_la_suivante(tmp_path: Path) -> None:
    from grimoire.flows.dispatch_executor import _HeldCascade

    first, tid, base = flow_retenu(tmp_path)
    lift(tmp_path)
    CliRunner().invoke(app, ["-o", "json", "flow", "resume", first["run_id"], *base])
    assert len(payes(tmp_path, tid)) == 2 and _HeldCascade.read(TaskService(tmp_path), tid) == _HeldCascade()


def test_une_reprise_sans_verdict_ne_repaie_pas_le_palier_deja_paye(tmp_path: Path) -> None:
    """Forfait épuisé à la reprise : personne n'est appelé, et la reprise d'après repart du même palier."""
    from grimoire.providers.state import record_success, record_suspension

    first, tid, base = flow_retenu(tmp_path)
    lift(tmp_path)
    reprise = ["-o", "json", "flow", "resume", first["run_id"], *base]
    record_suspension(tmp_path, "faux", until=datetime.now(UTC) + timedelta(hours=1), source="message")
    CliRunner().invoke(app, reprise)
    assert len(payes(tmp_path, tid)) == 1
    record_success(tmp_path, "faux")
    result = CliRunner().invoke(app, reprise)
    assert [p["tier"] for p in payes(tmp_path, tid)] == ["mid", "strong"], result.output
    [node] = json.loads(result.output)["nodes"]
    assert (node["attempts"], node["cost_usd"]) == (2, 0.5), result.output


@pytest.mark.parametrize("geste", ["annulée", "reprise par claire"])
def test_une_tache_touchee_pendant_l_appel_paye_reste_comme_la_personne_l_a_mise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, geste: str
) -> None:
    from grimoire.flows import dispatch_executor as de

    def retenu(service: TaskService, tid: str, **_: Any) -> None:
        if geste == "annulée":
            service.transition(tid, TaskState.CANCELLED, "claire", "plus besoin")
        else:
            service.transition(tid, TaskState.BLOCKED, "claire", "je regarde")
            service.transition(tid, TaskState.READY, "claire", "je la prends")
            service.claim(tid, "claire")
        raise launch_gate.LaunchHeldError("lancements bloqués : test")

    monkeypatch.setattr(de, "run_dispatch", retenu)
    result = CliRunner().invoke(app, ["-o", "json", "flow", "run", str(_un_node(tmp_path)), "--executor", "dispatch",
                                      "--project-root", str(tmp_path)])
    assert json.loads(result.output)["host_reason"] == "lancements bloqués : test", result.output
    (task,) = TaskService(tmp_path).ledger.list_tasks()
    assert task.status is (TaskState.CANCELLED if geste == "annulée" else TaskState.CLAIMED)


def test_la_recolte_ne_sonde_pas_un_projet_retenu_et_l_etat_du_frein_reste_non_verifie(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from grimoire.bridges.schemas import HostId
    from grimoire.cli.cmd_host import _brake_status
    from grimoire.hosts import contract_probe

    root = make_repo(tmp_path)
    write_pause(root, mode=DRAIN, scope=SCOPE_GLOBAL, actor="t", origin="human")
    monkeypatch.setattr(contract_probe, "installed_version", lambda *_: "9.9.9")
    monkeypatch.setattr(contract_probe, "hooks_disabled_reason", lambda *_: "")
    monkeypatch.setattr(contract_probe.shutil, "which", lambda *_: "claude")
    monkeypatch.setattr(contract_probe, "_leg", lambda *a, **k: pytest.fail("session lancée"))
    host = HostId.CLAUDE_CODE_CLI
    assert contract_probe.ensure_probed(host, "9.9.9", enabled=True, project_root=root) is None
    _version, brake = _brake_status(host, probe=True, project_root=root)
    assert brake["status"] == "unverified" and "lancements bloqués" in brake["reason"]
