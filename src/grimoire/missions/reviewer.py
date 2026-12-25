"""Le rôle ``reviewer`` : une session distincte relit chaque tâche lancée qui arrive en revue (#876, lot 3, verrous 7 et 8).

Étape du tick, après le lanceur, active seulement si ``orchestrator.roles.reviewer.enabled`` (désactivé par défaut).
Pour chaque tâche que le lanceur a lancée (``task.session_launched``) et qui est en ``needs_verification`` :

1. **Lancement** — une fois par entrée en revue : ``claude --bg --name grimoire-review-<id> …`` dans le worktree de la
   tâche. La session est neuve : elle ne voit pas le raisonnement du worker, seulement les critères, le diff de la
   PR contre sa vraie base (``origin/<cible>...HEAD`` après ``git fetch``, jamais la base de création du worktree, qui
   mêle au travail la cible fusionnée depuis, #993) et le pack de preuve. Le modèle diffère de celui du worker quand la politique ne l'impose pas. Son vrai
   ``sessionId`` est résolu après le lancement dans ``claude agents --json``
   (:func:`~grimoire.missions.launcher.resolve_background_session` : ``--bg`` ignore ``--session-id``, #966) puis, sous
   mandat actif, inscrit au journal d'autorité en rôle ``reviewer`` pour la tâche
   (:func:`~grimoire.missions.launcher.attest_session`) : c'est ce qui atteste le reçu (verrou 7). Le ledger n'en garde
   que l'empreinte (``session_sha256``). Identité introuvable ou inscription refusée : la session est arrêtée, la
   tentative notée (``task.review_launch_failed``) et comptée au disjoncteur. Une identité introuvable compte parmi
   les relances (:data:`MAX_RELAUNCHES`) ; une inscription refusée n'est pas relancée : la tâche va à l'humain au tick
   suivant. Un arrêt non confirmé bloque toute relance de la tâche et compte au WIP du relecteur : l'arrêt est retenté
   à chaque tick jusqu'à ce qu'il soit confirmé (``task.review_session_halted``).
2. **Jugement** — quand un reçu postérieur au lancement existe, et une seule fois par relecture :
   - écrit par la session du worker : **verdict forgé** — disjoncteur ouvert et, sous mandat, mandat révoqué
     (:meth:`~grimoire.missions.mandate.MandateStore.revoke_on_forged_verdict`) ;
   - d'une autre session que le relecteur lancé : refusé, rien ne bouge (un humain peut relire et accepter lui-même) ;
   - lancé sous mandat : le mandat doit être encore actif et la provenance tenir au journal d'autorité, sinon le reçu
     est refusé **définitivement** — une révocation entre le lancement et le jugement ne lève pas la garde ;
   - ``READY`` frais (:func:`~grimoire.missions.review_receipt.check_receipt`) : scellé au journal d'autorité
     (:mod:`.review_seal` : tête, arbre, pack et empreinte du reçu, qui doivent être ceux que le reçu déclare), puis
     noté ; la fusion et l'acceptation sont au merger (:mod:`.merger`, lot 4), qui comparent à ce sceau. ``READY`` périmé (l'arbre, le pack ou les critères ont changé) : relu de nouveau ;
   - ``READY`` sur une CI rouge (#993) : la CI de la PR est lue comme le merger la lit
     (:meth:`~grimoire.missions.merger.MergeStage.head_ci` : checks requis, sinon tous hors ``ignored_checks``) quand
     la tête GitHub de la PR est la tête relue ; un check en échec (``fail`` ; un check annulé reste au merger) fait
     du verdict un ``NOT-READY``, les checks en constat. Une CI en cours, illisible ou d'une autre tête ne change
     rien ici : le merger exige de toute façon la CI verte de la tête qu'il fusionne ;
   - CI en cours (P87) : tant qu'un check de la tête tourne, aucun relecteur n'est lancé (rien au ledger, aucun cycle) ;
     un ``NOT-READY`` rendu pendant ce temps est écarté (verdict ``ci_pending``, relecture refaite sans compter de relance) ;
   - ``NOT-READY`` : la tâche repart au worker (``needs_verification → running``, session du worker reprise par
     ``claude --bg --resume <son uuid>``, constats en note). Une reprise qui échoue remet la tâche en revue et sera
     retentée. Au cycle ``max_cycles`` (2 par défaut, compté depuis la dernière réponse humaine), ou sans session à
     reprendre, escalade : la tâche passe ``waiting(human)`` avec sa question.
   Un relecteur muet au-delà de :data:`REVIEW_TIMEOUT` est arrêté et relancé ; après :data:`MAX_RELAUNCHES` relances
   (muet ou périmé), l'escalade aussi. La session du relecteur est arrêtée une fois son reçu jugé.

**Tâche faite à la main (#994).** Sous mandat actif, une tâche en ``needs_verification`` sans lancement de worker (une
session interactive l'a faite) est relue par le même chemin (:mod:`.manual_review`) : ses « workers » sont toutes les
sessions qui ont tenu son claim. Seule une PR **rattachée** est relue (branche ``task/<id>`` ou identifiant exact au
titre, créée — et fusionnée — après le premier claim, vers la branche d'intégration du projet, depuis une branche de
travail), sur le dépôt figé à l'octroi du mandat. Le relecteur est lancé, sans les réglages ni les serveurs MCP du
projet (``--setting-sources user --strict-mcp-config``), dans un worktree **détaché** recréé sur la tête de la PR ; la
tête, la PR, sa base, sa branche, le dépôt et le dossier sont scellés au lancement et recoupés au jugement. Sa consigne
lit la PR (``gh pr view``, ``gh pr diff``). Sans PR rattachée (``no_pr``) ou PR refusée (``pr_refused``), rien n'est
relu, jamais la cible entière, et la tâche n'est regardée de nouveau qu'une heure plus tard. Un ``NOT-READY`` escalade
(aucune session à reprendre). Le READY scellé passe au merger. Sans mandat, rien ne change.

**Seconde relecture (``orchestrator.roles.merger.protected_gate: dual_review``, :mod:`.dual_review`).** Hors de ce
réglage, rien de ce paragraphe n'existe. Avec lui, quand le merger a inscrit au **journal d'autorité** la demande de
seconde relecture d'un premier READY qui couvre encore la tête, une seconde session est lancée par le même chemin (WIP,
disjoncteur, CI, mandat). Son modèle est choisi ici, au lancement
(:func:`~grimoire.missions.dual_review.choose_second_reviewer` : registre de fournisseurs, sceau du premier relecteur,
lancement scellé du worker) et scellé avec le lancement ; aucune demande n'est lue au ledger d'événements, que le worker
écrit. Sans candidat, rien n'est lancé et le merger rend la PR à l'humain. Un ``NOT-READY`` annule la demande au
journal : les deux relectures seront refaites. Une tâche faite à la main n'a jamais de seconde relecture.

Chaque étape est notée au ledger (``task.review_launched``, ``task.review_judged``, ``task.review_forged``) : le tick
est rejouable. Disjoncteur ouvert : rien n'est lancé ni repris. Les binaires sont injectables (*exec_*).

**Limites** : un cycle compte chaque ``NOT-READY``, que les checks soient verts (désaccord) ou rouges (accord sur un
échec) — le planner du lot 5 fera la différence en replanifiant. Les sessions tournent sous le même utilisateur du
système : un processus qui lit l'environnement ou la ligne de commande du relecteur (``/proc``), ou son reçu une fois
écrit, connaît son identifiant et peut le reprendre. L'attestation rend la falsification visible et coûteuse, pas
impossible ; seule une isolation par utilisateur du système la fermerait.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from grimoire.core.exceptions import GrimoireError
from grimoire.missions.breaker import read_breaker, record_failure, trip
from grimoire.missions.dual_review import (
    PROTECTED_GATE_DUAL_REVIEW,
    choose_second_reviewer,
    models_distinct,
    pending_second_review,
    worker_models,
)
from grimoire.missions.launch_gate import launch_refusal
from grimoire.missions.launcher import (
    _BG_ID,
    LEAN_SESSION_ARGS,
    _halt,
    _read_agents,
    attest_session,
    default_exec,
    launched_sessions,
    mandate_precheck,
    resolve_background_session,
    resume_host,
    resume_worker,
    session_env,
    tier_model,
)
from grimoire.missions.liveness import probe_status
from grimoire.missions.manual_review import MANUAL_KEY, claim_sessions, manual_reviews, manual_tasks
from grimoire.missions.review_receipt import CRITERION_MET, NOT_READY, READY, check_receipt, read_receipt
from grimoire.missions.schemas import TaskState
from grimoire.missions.session_cap import cap_refusal
from grimoire.missions.task_worktree import find_task_worktree, tick_worktree_path
from grimoire.missions.waiting import HUMAN_ANSWERED_EVENT, Choice, clip_context, new_question_id

if TYPE_CHECKING:
    from grimoire.missions.dual_review import DualReviewChoice
    from grimoire.missions.launcher import Exec
    from grimoire.missions.orchestrator_policy import OrchestratorPolicy
    from grimoire.missions.review_receipt import ReviewReceipt
    from grimoire.missions.schemas import LedgerEvent, MissionTask
    from grimoire.missions.service import TaskService

__all__ = [
    "CI_PENDING",
    "CI_RUNNING",
    "HEAD_MOVED",
    "MAX_RELAUNCHES",
    "NO_CHECKS",
    "REVIEWER_ACTOR",
    "REVIEW_ESCALATED_EVENT",
    "REVIEW_FORGED_EVENT",
    "REVIEW_HALTED_EVENT",
    "REVIEW_JUDGED_EVENT",
    "REVIEW_LAUNCHED_EVENT",
    "REVIEW_LAUNCH_FAILED_EVENT",
    "REVIEW_TIMEOUT",
    "SILENT",
    "ReviewOutcome",
    "ReviewStage",
    "entered_review_at",
    "session_digest",
]

REVIEWER_ACTOR = "reviewer"
REVIEW_LAUNCHED_EVENT = "task.review_launched"
REVIEW_JUDGED_EVENT = "task.review_judged"
REVIEW_FORGED_EVENT = "task.review_forged"
#: L'escalade « reprendre ou abandonner ? » d'un désaccord, avec l'identifiant de sa question : ce que l'étape
#: orchestrateur (#962) lit pour reconnaître cette question, plutôt que l'acteur qu'un appelant CLI choisit.
REVIEW_ESCALATED_EVENT = "task.review_escalated"
#: Un relecteur lancé puis abandonné (identité introuvable, inscription refusée) ; ``halted`` dit si l'arrêt est confirmé.
REVIEW_LAUNCH_FAILED_EVENT = "task.review_launch_failed"
#: L'arrêt, enfin confirmé, d'un relecteur abandonné dont le premier arrêt avait échoué.
REVIEW_HALTED_EVENT = "task.review_session_halted"
#: Au-delà, un relecteur sans reçu est arrêté et relancé.
REVIEW_TIMEOUT = timedelta(hours=2)
#: Relances d'une même entrée en revue (relecteur muet, reçu périmé) avant l'escalade à l'humain.
MAX_RELAUNCHES = 2
#: Le mot du détail ``pending`` de la CI quand des checks tournent encore (par opposition à « aucun check »).
CI_RUNNING = "en cours"
#: Le détail ``pending`` d'une tête dont aucun check n'est inscrit (un push tout juste fait, ou un dépôt sans CI).
NO_CHECKS = "aucun check rapporté"
#: Verdict de la CI lue pour le relecteur quand la PR a avancé au-delà de la tête relue : rien n'en est conclu (P89).
HEAD_MOVED = "moved"
#: Un ``NOT-READY`` rendu pendant que des checks de la tête tournent encore : écarté, la relecture est refaite sans
#: compter ni cycle ni relance (P87).
CI_PENDING = "ci_pending"
#: P89 : une tête sans aucun check inscrit est tenue pour « CI pas encore partie » ce temps-là après son commit ;
#: au-delà, le dépôt n'a pas de CI pour elle et la relecture se fait sans l'attendre.
CI_REGISTER_GRACE = timedelta(minutes=10)
#: Verdicts notés qui appellent une nouvelle relecture, et ceux qui clôturent la relecture.
SILENT = "silent"

_RELAUNCH = frozenset({"timeout", "stale", CI_PENDING, SILENT})
#: Un autre modèle que celui du worker, quand la politique ne l'impose pas.
#: Le palier du relecteur quand la politique n'en nomme pas.
_DEFAULT_TIER = "mid"
#: Paliers essayés, du plus fort au plus faible, quand ni le palier du rôle ni le défaut ne diffèrent du worker.
_FALLBACK_TIERS = ("strong", "mid", "cheap")
#: Motif d'escalade : aucun modèle de la table ne diffère de celui du worker.
NO_DISTINCT_MODEL = "review_model_not_distinct"
#: Un dépôt GitHub ``owner/repo`` : ce que la consigne de la seconde relecture accepte du journal d'autorité.
_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9._-]+")


def session_digest(session_id: str) -> str:
    """L'empreinte qu'un ledger lisible par le worker garde de l'identifiant du relecteur."""
    return hashlib.sha256(session_id.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class ReviewOutcome:
    """Ce que l'étape a fait d'une tâche : ``action`` (launch, ready, stale, timeout, bounce, escalate, forged, refused)."""

    task_id: str
    action: str
    status: str
    detail: str = ""
    session: str = ""
    model: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"task_id": self.task_id, "action": self.action, "status": self.status, "detail": self.detail,
                "session": self.session, "model": self.model}


def entered_review_at(service: TaskService, task_id: str) -> str:
    """La dernière remise en revue par le worker ; celles du relecteur (reprise ou escalade ratée) n'en sont pas.

    Lot 4 : le merger qui remet une tâche en revue (reprise du worker ratée, question non posée) n'en fait pas une
    nouvelle entrée ; un READY qu'il trouve périmé en est une (``task.merge_requeued``) : il appelle une relecture.
    """
    from grimoire.missions.merger import MERGE_REQUEUED_EVENT, MERGER_ACTOR

    moves = [
        e.created_at for e in service.ledger.events_for(task_id)
        if (e.event_type == "task.transitioned" and e.payload.get("to_state") == TaskState.NEEDS_VERIFICATION.value
            and e.payload.get("actor_id") not in (REVIEWER_ACTOR, MERGER_ACTOR))
        or e.event_type == MERGE_REQUEUED_EVENT
    ]
    return moves[-1] if moves else ""


def _parse(stamp: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


class ReviewStage:
    """L'étape ``reviewer`` du tick : lance les relectures dues, juge les reçus rendus."""

    def __init__(
        self, service: TaskService, policy: OrchestratorPolicy, *, exec_: Exec = default_exec, claude_bin: str = "claude",
        now: datetime | None = None,
    ) -> None:
        self._service = service
        self._policy = policy
        self._exec = exec_
        self._claude = claude_bin
        self._now = now

    # -- lecture du ledger ---------------------------------------------------

    def _events(self, task_id: str, kind: str) -> list[LedgerEvent]:
        return [e for e in self._service.ledger.events_for(task_id) if e.event_type == kind]

    def _entered_review_at(self, task_id: str) -> str:
        return entered_review_at(self._service, task_id)

    def _verdicts(self, task_id: str) -> dict[str, str]:
        """Relecture (id de ``task.review_launched``) → verdict noté."""
        return {str(e.payload.get("review")): str(e.payload.get("verdict")) for e in self._events(task_id, REVIEW_JUDGED_EVENT)}

    def _unhalted(self, task_id: str) -> list[LedgerEvent]:
        """Les relecteurs abandonnés de cette tâche dont l'arrêt n'est toujours pas confirmé."""
        halted = {str(e.payload.get("session")) for e in self._events(task_id, REVIEW_HALTED_EVENT)}
        return [
            e for e in self._events(task_id, REVIEW_LAUNCH_FAILED_EVENT)
            if e.payload.get("halted") is False and str(e.payload.get("session")) not in halted
        ]

    def _review_task_ids(self) -> list[str]:
        """Les tâches lancées, plus celles faites à la main qui ont déjà eu un relecteur (#994)."""
        ids = list(launched_sessions(self._service))
        seen = set(ids)
        for event in self._service.ledger.list_events():
            if event.event_type in (REVIEW_LAUNCHED_EVENT, REVIEW_LAUNCH_FAILED_EVENT) and event.entity_id not in seen:
                seen.add(event.entity_id)
                ids.append(event.entity_id)
        return ids

    def _retry_halts(self) -> None:
        """Retente l'arrêt de chaque relecteur abandonné encore en vie, quel que soit l'état de sa tâche."""
        for task_id in self._review_task_ids():
            for failed in self._unhalted(task_id):
                short = str(failed.payload.get("session") or "")
                halted, _said = _halt(self._exec, Path(str(failed.payload.get("cwd") or ".")), short, self._claude)
                if halted:
                    self._service.ledger.append_event(
                        REVIEW_HALTED_EVENT, task_id, "task", REVIEWER_ACTOR, {"task_id": task_id, "session": short}
                    )

    def _expire_orphans(self) -> None:
        """Arrête au délai le relecteur d'une entrée en revue dépassée (sa tâche est repassée au travail, puis en revue) :
        plus rien ne le juge, et il garderait sa place."""
        for task_id in self._review_task_ids():
            task = self._service.ledger.get_task(task_id)
            if task is None or task.status is not TaskState.NEEDS_VERIFICATION:
                continue
            judged, entered = self._verdicts(task_id), self._entered_review_at(task_id)
            for review in self._events(task_id, REVIEW_LAUNCHED_EVENT):
                if review.id not in judged and review.created_at < entered and self._timed_out(review):
                    self._record_judged(task, review, "timeout", 0, {"ci": "", "ci_detail": "non lue : tâche remise en revue depuis"})
                    self._stop(review)

    def _open_reviews(self) -> int:
        """Les relecteurs encore au travail : relectures lancées, pas encore jugées ni rendues, sur des tâches en revue ;
        plus les relecteurs abandonnés dont l'arrêt n'est pas confirmé (sur toute tâche) : le WIP du relecteur."""
        tasks = self._review_task_ids()
        count = sum(len(self._unhalted(task_id)) for task_id in tasks)
        for task_id in tasks:
            task = self._service.ledger.get_task(task_id)
            if task is None or task.status is not TaskState.NEEDS_VERIFICATION:
                continue
            judged = self._verdicts(task_id)
            launched = self._events(task_id, REVIEW_LAUNCHED_EVENT)
            count += sum(
                1 for e in launched
                if e.id not in judged and not self._delivered(task_id, e) and not self._reviewer_stopped(e)
            )
        return count

    def _delivered(self, task_id: str, review: LedgerEvent) -> bool:
        """Le relecteur de *review* a rendu son reçu : sa place est libre, même si le retour au worker est retenu."""
        try:
            receipt = read_receipt(Path(str(review.payload.get("cwd") or "")), task_id)
        except ValueError:
            return False
        return (
            receipt is not None
            and receipt.written_at >= review.created_at
            and session_digest(receipt.reviewer_session) == review.payload.get("session_sha256")
        )

    # -- étape ---------------------------------------------------------------

    def __call__(self) -> tuple[ReviewOutcome, ...]:
        if not self._policy.reviewer.enabled:
            return ()
        self._retry_halts()
        self._expire_orphans()
        outcomes: list[ReviewOutcome] = []
        # Les tâches du tick d'abord, puis celles faites à la main (#994, sous mandat actif seulement).
        launched = launched_sessions(self._service)
        manual = {tid: launch for tid, launch in manual_tasks(self._service).items() if tid not in launched}
        # Une relecture manuelle lancée puis le mandat retiré : jugée quand même (la provenance la refusera et arrêtera
        # le relecteur), jamais relancée sans mandat.
        for tid in manual_reviews(self._service):
            manual.setdefault(tid, {"session_id": "", "cwd": "", "model": "", MANUAL_KEY: True})
        for task_id, launch in (*launched.items(), *manual.items()):
            task = self._service.ledger.get_task(task_id)
            if task is None or task.status is not TaskState.NEEDS_VERIFICATION:
                continue
            outcome = self._step(task, launch)
            if outcome is not None:
                outcomes.append(outcome)
        return tuple(outcomes)

    def _grant_current(self, tid: str, grant: LedgerEvent) -> bool:
        """La dérogation couvre-t-elle encore la tête de la branche ? Une tête poussée depuis la dérogation est relue."""
        from grimoire.missions.review_seal import branch_head

        head = branch_head(self._service.home_root, tid)
        sealed = str(grant.payload.get("head") or "")
        return bool(head and sealed and head == sealed)

    def _step(self, task: MissionTask, launch: dict[str, Any]) -> ReviewOutcome | None:
        # GAO-r-le-arbitre-001 : une tâche confiée à l'arbitre attend sa décision ; un critère dérogé laisse la fusion
        # suivre son cours (le merger lit la dérogation, pas un reçu). Rien n'est relancé tant que l'un des deux tient.
        from grimoire.missions import arbiter

        if arbiter.open_request(self._service, task.id) is not None:
            return ReviewOutcome(task.id, "arbitrate", "skipped", "arbitrage en cours : la relecture attend la décision")
        grant = arbiter.merge_grant(self._service, task.id)
        if grant is not None and self._grant_current(task.id, grant):
            return ReviewOutcome(task.id, "arbitrate", "skipped", "critère dérogé par arbitrage : la fusion suit son cours")
        entered = self._entered_review_at(task.id)
        reviews = [e for e in self._events(task.id, REVIEW_LAUNCHED_EVENT) if e.created_at >= entered]
        failures = [e for e in self._events(task.id, REVIEW_LAUNCH_FAILED_EVENT) if e.created_at >= entered]
        verdicts = self._verdicts(task.id)
        last = reviews[-1] if reviews else None
        if last is not None and last.id not in verdicts:
            return self._judge(task, launch, last)
        # Double relecture : le premier READY dont le merger a demandé la seconde relecture, lu au journal d'autorité
        # (jamais au ledger) et seulement en ``dual_review`` ; ``None`` sinon, et tout ce qui suit est le chemin de main.
        second = self._second_due(task, launch)
        if second is None and last is not None and verdicts[last.id] not in _RELAUNCH:
            return None  # jugée : READY (lots suivants), forgée ou refusée — rien de plus à faire ici
        if pending := self._unhalted(task.id):
            shorts = ", ".join(str(e.payload.get("session")) for e in pending)
            return ReviewOutcome(task.id, "launch", "skipped", f"relecteur(s) {shorts} lancé(s) et non arrêté(s) : "
                                 "aucune relance tant que l'arrêt n'est pas confirmé")
        if refused := [e for e in failures if e.payload.get("reason") == "refused"]:
            why = f"relecteur non inscrit au journal d'autorité ({str(refused[-1].payload.get('detail') or '')[:300]})"
            return self._escalate(task, why, "", cause="reviewer_unregistered")
        relaunched = sum(1 for r in reviews if verdicts.get(r.id) in _RELAUNCH and verdicts[r.id] != CI_PENDING) + len(failures)
        if relaunched > MAX_RELAUNCHES:
            return self._escalate(
                task, f"{relaunched} relecture(s) sans reçu jugeable (muettes, périmées ou non attestées)", "",
                cause="unjudgeable_reviews",
            )
        capped = cap_refusal(
            self._service, "reviewer", self._policy.reviewer.sessions_per_day,
            (REVIEW_LAUNCHED_EVENT, REVIEW_LAUNCH_FAILED_EVENT), entity_id=task.id, actor=REVIEWER_ACTOR, now=self._now,
        )
        if capped:
            return ReviewOutcome(task.id, "capped", "skipped", capped)
        return self._launch(task, launch, second=second)

    # -- double relecture (``protected_gate: dual_review``) --------------------

    def _dual(self) -> bool:
        """La double relecture est réglée : hors de ce réglage, aucune demande de seconde relecture n'est lue nulle part."""
        return self._policy.merger.enabled and self._policy.merger.protected_gate == PROTECTED_GATE_DUAL_REVIEW

    def _second_due(self, task: MissionTask, launch: dict[str, Any]) -> dict[str, Any] | None:
        """Le sceau du premier READY dont une seconde relecture est due, ou ``None``.

        La demande est celle que le merger a inscrite au journal d'autorité : un événement du ledger qui y ressemble
        n'est lu par personne. Journal illisible : rien n'est dû, rien n'est lancé (échec fermé). Une tâche faite à la
        main (#994) n'a pas de worker scellé : jamais de seconde relecture, sa PR reste à l'humain.
        """
        if not self._dual() or launch.get(MANUAL_KEY):
            return None
        from grimoire.missions.review_seal import branch_head

        root = self._service.home_root
        try:
            return pending_second_review(root, task.id, branch_head(root, task.id))
        except Exception:  # journal d'autorité illisible : aucune seconde relecture n'est lancée (échec fermé)
            return None

    def _second_model(self, tid: str, first: dict[str, Any]) -> tuple[DualReviewChoice | None, str]:
        """Le modèle de la seconde relecture, choisi ici, au lancement : politique, registre de fournisseurs et sceaux du
        journal d'autorité. Aucune valeur du ledger d'événements n'y entre."""
        root = self._service.home_root
        try:
            return choose_second_reviewer(
                root, first_model=str(first.get("model") or ""), worker_models=worker_models(root, tid),
                min_tier=self._policy.merger.second_reviewer_min_tier,
            )
        except Exception as exc:  # journal ou registre illisible : rien n'est lancé
            return None, f"choix du second relecteur en erreur ({type(exc).__name__}: {str(exc)[:160]})"

    def _void_second(self, tid: str, reason: str) -> bool:
        """Un NOT-READY défait les relectures scellées de la tâche (:func:`.review_seal.void_task_reviews`, le même
        mécanisme que le merger) : aucune ne fonde plus de paire, les deux relectures seront refaites.

        ``True`` : l'annulation est au journal d'autorité, ou il n'y avait rien à annuler (toujours le cas en ``human``,
        où rien n'est lu ni écrit). ``False`` : le journal a refusé l'écriture deux fois de suite — l'appelant
        n'applique alors pas le NOT-READY (échec fermé)."""
        if not self._dual():
            return True
        from grimoire.missions.review_seal import void_task_reviews

        def void() -> bool:
            try:
                void_task_reviews(self._service.home_root, tid, reason)
            except Exception:  # journal rompu ou verrou tenu : l'appelant s'arrête (échec fermé)
                return False
            return True

        # Un verrou du journal tenu un instant par un autre projet : une seconde tentative, pas plus.
        return void() or void()

    def _frozen_slug(self, tid: str) -> str:
        """Le dépôt GitHub de la tâche, figé au journal d'autorité à son lancement ; ``""`` s'il n'y est pas ou ne
        ressemble pas à ``owner/repo`` (la consigne s'en passe alors, le merger refusera de toute façon)."""
        from grimoire.missions.review_seal import frozen_repository

        try:
            slug = str((frozen_repository(self._service.home_root, tid) or {}).get("repo") or "")
        except Exception:  # journal illisible : aucune valeur n'en est tirée
            return ""
        return slug if _SLUG.fullmatch(slug) else ""

    @staticmethod
    def _second_prompt(tid: str, model: str, slug: str) -> str:
        """La consigne de la seconde relecture. Rien n'y vient du ledger d'événements : ni la cible ni la base du
        worktree, qu'un worker peut y réécrire. Le diff est celui que GitHub rend pour la PR de ``task/<id>``, sur le
        dépôt figé au journal d'autorité (*slug*)."""
        repo = f" -R {slug}" if slug else ""
        return (
            f"Tu es la SECONDE relecture indépendante de la tâche {tid} : sa PR touche un chemin réservé et ne sera "
            "fusionnée que si deux relectures indépendantes la jugent READY. Tu ne vois pas le raisonnement du worker "
            "et tu ne le cherches pas : tu juges le résultat. Ne lis ni le verdict ni le reçu d'une relecture précédente "
            f"(`_grimoire-output/reviews/{tid}/`), et ne tiens pas pour montré ce qu'un pack de preuve déjà présent "
            f"affirme : rejoue toi-même. Lis les critères d'acceptation (`grimoire task show {tid}`) et le diff de la "
            f"PR tel que GitHub le rend (`gh pr diff task/{tid}{repo}`, `gh pr view task/{tid}{repo}`), puis rejoue les "
            "commandes qui montrent chaque critère. " + _verdict_steps(tid, model, f"task/{tid}")
        )

    # -- lancement -----------------------------------------------------------

    def _model(self, worker_model: str) -> str:
        """Le modèle du relecteur, ou ``""`` si aucun modèle de la table ne diffère sûrement de celui du worker.

        ``reviewer.model`` l'emporte. Sinon, dans l'ordre : le palier du rôle, le palier ``mid``, puis les paliers du
        plus fort au plus faible, chacun traduit par la table (lot L5) ; le premier que
        :func:`~grimoire.missions.dual_review.models_distinct` tient pour un autre modèle que celui du worker est
        retenu. Sans modèle du worker connu, le premier qui existe.
        """
        role = self._policy.reviewer
        if role.model:
            return role.model
        root = self._service.home_root
        for tier in (role.tier, _DEFAULT_TIER, *_FALLBACK_TIERS):
            candidate = tier_model(root, tier)
            if candidate and (not worker_model or models_distinct(candidate, worker_model)):
                return candidate
        return ""

    def _launch(
        self, task: MissionTask, launch: dict[str, Any], *, second: dict[str, Any] | None = None,
    ) -> ReviewOutcome:
        """Lance un relecteur ; *second* : le sceau du premier READY dont cette session est la seconde relecture
        (:meth:`_second_due`), son modèle est alors choisi ici (:meth:`_second_model`)."""
        from grimoire.missions.mandate import MandateStore

        tid, role = task.id, self._policy.reviewer
        root = self._service.home_root
        breaker = read_breaker(root)
        if breaker.open:
            return ReviewOutcome(tid, "launch", "skipped", f"disjoncteur ouvert : {breaker.reason}")
        open_reviews = self._open_reviews()
        if open_reviews >= role.wip:
            return ReviewOutcome(tid, "launch", "skipped", f"WIP du relecteur atteint ({open_reviews}/{role.wip})")
        from grimoire.core.safe_git import same_repo
        from grimoire.missions.review_seal import branch_head, seal_review_launch

        manual: dict[str, Any] = {}
        into, base_sha = "", ""
        if launch.get(MANUAL_KEY):  # #994 : la PR d'une tâche faite à la main, dans un worktree détaché de vérification
            target = self._manual_target(task)
            if isinstance(target, ReviewOutcome):
                return target
            manual, cwd = target, Path(str(target["cwd"]))
        elif second is not None:
            # Double relecture : le dossier de la seconde session est celui où le tick crée le worktree de la tâche,
            # calculé depuis le dépôt. Ni le lancement ni le worktree notés au ledger d'événements n'y entrent.
            try:
                place: Path | None = tick_worktree_path(root, tid)
            except Exception:  # dépôt illisible : rien n'est lancé
                place = None
            if place is None or not place.is_dir():
                return ReviewOutcome(tid, "launch", "failed", "worktree de la tâche introuvable là où le tick le crée : "
                                     "seconde relecture non lancée")
            cwd = place
        else:
            cwd = Path(str(launch.get("cwd") or ""))
            try:
                worktree = find_task_worktree(self._service, tid)
            except (KeyError, ValueError, TypeError):
                worktree = None
            if not launch.get("cwd") or not cwd.is_dir() or worktree is None:
                return ReviewOutcome(tid, "launch", "failed", "worktree de la tâche introuvable : rien à relire")
            into, base_sha = worktree.into, worktree.base_sha
        if unsafe := same_repo(root, cwd):  # un worktree qui n'est pas de ce dépôt (.git réécrit) n'est pas relu
            return ReviewOutcome(tid, "launch", "failed", f"worktree refusé : {unsafe}")
        head = str(manual["head"]) if manual else branch_head(root, tid)
        # P87 : tant qu'un check de la tête tourne, aucun relecteur n'est lancé (ni reçu, ni cycle) : au tick suivant.
        ci, ci_detail = self._ci_of(tid, head, str(manual["pr"]) if manual else "")
        if self._ci_unsettled(ci, ci_detail, head):  # P89 : aussi une tête poussée dont la CI n'est pas encore inscrite
            return ReviewOutcome(tid, "launch", "skipped", f"CI en cours, relecture différée au tick suivant : {ci_detail}")
        if blocked := mandate_precheck(self._service, REVIEWER_ACTOR):
            return ReviewOutcome(tid, "launch", "skipped", blocked)
        under_mandate = MandateStore(root).state().active
        choice: DualReviewChoice | None = None
        if second is None:
            worker_model = str(launch.get("model") or "")
            model = self._model(worker_model)
            if not model:  # la relecture ne serait pas indépendante : l'humain tranche, rien n'est lancé
                return self._escalate(
                    task,
                    f"aucun modèle de relecture distinct de celui du worker ({worker_model or 'inconnu'}) dans la table "
                    "palier → modèle (`grimoire dispatch models`)",
                    "",
                    cause=NO_DISTINCT_MODEL,
                )
        else:
            choice, why = self._second_model(tid, second)
            if choice is None:  # aucun candidat : rien n'est lancé, le merger rend la PR à l'humain avec cette raison
                return ReviewOutcome(tid, "launch", "skipped", f"seconde relecture non lancée : {why}")
            model = choice.model
        if second is not None:  # rien du ledger d'événements dans la consigne : ni cible ni base du worktree
            prompt = self._second_prompt(tid, model, self._frozen_slug(tid))
        else:
            prompt = self._manual_prompt(tid, manual, model) if manual else self._prompt(tid, into, base_sha, model)
        # #994 : les réglages, hooks et serveurs MCP que la PR apporte (.claude/, .mcp.json) ne s'appliquent pas au
        # relecteur d'une tâche faite à la main ; il garde son dossier dans le worktree pour rejouer les preuves.
        # Double relecture : la seconde session non plus ne charge rien de ce que le worktree du worker règle.
        isolate = ["--setting-sources", "user", "--strict-mcp-config"] if manual or second is not None else []
        if role.lean:
            isolate += [arg for arg in LEAN_SESSION_ARGS if arg not in isolate]
        if held := launch_refusal(root, task_id=tid, now=self._now):
            return ReviewOutcome(tid, "launch", "skipped", held)
        argv = [self._claude, "--bg", "--name", f"grimoire-review-{tid}", "--model", model,
                "--permission-mode", role.permission_mode, *isolate, prompt]
        result = self._exec(argv, cwd, session_env())
        match = _BG_ID.search(result.stdout) if result.returncode == 0 else None
        if match is None:
            detail = (result.stderr or result.stdout).strip()[:300] or f"sortie {result.returncode}"
            state = record_failure(root, self._policy.breaker_threshold, f"{tid} : relecteur non lancé : {detail}")
            return ReviewOutcome(tid, "launch", "failed", f"claude --bg a échoué : {detail}" + (" — disjoncteur ouvert" if state.open else ""))
        short = match.group(1)
        # #966 : l'identité du relecteur se lit après le lancement ; c'est elle qui s'inscrit et se scelle.
        session_id = resolve_background_session(
            self._exec, cwd, short, self._claude, name=f"grimoire-review-{tid}", session_cwd=cwd
        )
        if not session_id:
            return self._abandon(tid, short, cwd, "unresolved",
                                 f"relecteur {short} lancé mais introuvable dans `claude agents` : identité non résolue")
        refused, _code = attest_session(self._service, session_id, REVIEWER_ACTOR, tid)
        if refused:
            return self._abandon(tid, short, cwd, "refused", refused)
        try:  # la tête relue, au journal d'autorité : un commit posé pendant la relecture ne sera pas scellé
            # Avec elle, le modèle que ce tick vient de lancer et, pour une seconde relecture, le premier READY doublé :
            # c'est ce que la décision de fusion compare (:mod:`.dual_review`), jamais ce que la session déclare.
            seal_review_launch(root, tid, session_digest(session_id), head, target={
                "pr": manual["pr"], "base": manual["into"], "branch": manual["branch"], "repo": manual["repo"],
                "origin_url": manual["origin_url"], "cwd": manual["cwd"]} if manual else None,
                model=model, second_of=second.get("seq") if second is not None else None)
            launch_sealed = True
        except Exception:  # journal rompu : le jugement refusera de sceller (échec fermé)
            launch_sealed = False
        self._service.ledger.append_event(
            REVIEW_LAUNCHED_EVENT, tid, "task", REVIEWER_ACTOR,
            {"task_id": tid, "session": short, "session_sha256": session_digest(session_id), "model": model,
             "worker_model": str(launch.get("model") or ""), "cwd": str(cwd), "under_mandate": under_mandate,
             "head": head, "launch_sealed": launch_sealed,
             # Pour qui lit le ledger seulement : aucune décision ne relit ces champs.
             **({"dual_review": True, "dual_first_seal": second.get("seq"), **choice.to_dict()}
                if second is not None and choice is not None else {}),
             **({MANUAL_KEY: True, "pr": manual["pr"], "branch": manual["branch"], "into": manual["into"]} if manual else {})},
        )
        return ReviewOutcome(tid, "launch", "launched", f"relecteur {short} dans {cwd}", short, model)

    def _manual_target(self, task: MissionTask) -> dict[str, Any] | ReviewOutcome:
        """#994 : la PR d'une tâche faite à la main et son worktree détaché de vérification, ou pourquoi rien n'est relu.

        Sous mandat actif seulement, sur le dépôt figé avant toute relecture manuelle (:mod:`.manual_review`). Aucune
        PR rattachée (``no_pr``) ou PR refusée (``pr_refused``) : la tâche attend :data:`~.manual_review.DEFER`
        (``task.review_deferred``) ; rien n'est écrit au journal d'autorité avant un lancement.
        """
        from grimoire.missions.mandate import MandateStore
        from grimoire.missions.manual_review import defer, deferred_until, resolve_target, review_tree
        from grimoire.missions.review_seal import project_repository_pin

        tid, root = task.id, self._service.home_root
        now = self._now or datetime.now(UTC)
        try:
            state = MandateStore(root).state()
            if not state.active or state.mandate is None:
                return ReviewOutcome(tid, "launch", "skipped", "sans mandat actif, une tâche faite à la main n'est pas relue par le tick")
            if until := deferred_until(self._service, tid, self._entered_review_at(tid), now):
                return ReviewOutcome(tid, "launch", "skipped", f"relecture à la main différée jusqu'à {until}")
            pin, current = project_repository_pin(root, state.mandate.id)
        except Exception as exc:  # journal illisible : rien n'est relu (échec fermé)
            return ReviewOutcome(tid, "launch", "failed", f"journal d'autorité illisible ({type(exc).__name__}) : rien n'est relu")
        pr, kind, why = resolve_target(self._service, self._exec, task, policy_base=self._policy.base, pin=pin, current=current)
        if pr is None or pin is None:
            if kind == "error":
                return ReviewOutcome(tid, "launch", "failed", why)
            until = defer(self._service, tid, why, now, REVIEWER_ACTOR)
            return ReviewOutcome(tid, "no_pr" if kind == "none" else "pr_refused", "skipped", f"{why} (revu après {until})")
        if held := launch_refusal(root, task_id=tid, now=self._now):  # avant de créer la copie de travail
            return ReviewOutcome(tid, "launch", "skipped", held)
        place, refused = review_tree(self._service, tid, pr, pin["origin_url"])
        if place is None:
            return ReviewOutcome(tid, "launch", "failed", refused)
        return {"cwd": str(place), "branch": pr.branch, "into": why, "pr": pr.number, "head": pr.head,
                "repo": pin["repo"], "origin_url": pin["origin_url"],
                "merge_commit": pr.merge_commit if pr.state == "MERGED" else ""}

    def _manual_seal_refusal(self, review: LedgerEvent) -> str:
        """#994 : la relecture notée au ledger est celle scellée au lancement (PR, base, branche, tête, dossier), et le
        dépôt du projet n'a pas bougé depuis ; ``""`` si tout tient."""
        from grimoire.missions.review_seal import launch_entry, project_repository_pin

        tid = review.entity_id
        try:
            sealed = launch_entry(self._service.home_root, tid, str(review.payload.get("session_sha256") or ""))
            _pin, current = project_repository_pin(self._service.home_root)
        except Exception as exc:
            return f"journal d'autorité illisible ({type(exc).__name__}) : relecture non vérifiable"
        p = review.payload
        if sealed is None:
            return "aucun lancement scellé au journal d'autorité pour cette relecture"
        noted = {"pr": p.get("pr"), "base": p.get("into"), "branch": p.get("branch"), "head": p.get("head"), "cwd": p.get("cwd")}
        if drift := sorted(k for k, v in noted.items() if str(sealed.get(k) or "") != str(v or "")):
            return f"la relecture notée au ledger diffère de celle scellée au lancement ({', '.join(drift)})"
        if current.get("repo") != sealed.get("repo") or current.get("origin_url", "").strip() != str(sealed.get("origin_url") or "").strip():
            return "le dépôt du projet ou l'URL de origin ont changé depuis le lancement de la relecture"
        return ""

    def _abandon(self, tid: str, short: str, cwd: Path, reason: str, detail: str) -> ReviewOutcome:
        """Un relecteur lancé qu'on n'atteste pas : arrêté, la tentative notée et comptée au disjoncteur.

        Le relecteur n'a pas de plafond de mandat : tout refus d'inscription (rôle en conflit, journal en erreur) est
        une panne. Arrêt non confirmé : noté ``halted: false``, retenté aux ticks suivants, sans relance d'ici là.
        """
        halted, said = _halt(self._exec, cwd, short, self._claude)
        detail += said
        self._service.ledger.append_event(
            REVIEW_LAUNCH_FAILED_EVENT, tid, "task", REVIEWER_ACTOR,
            {"task_id": tid, "session": short, "cwd": str(cwd), "halted": halted, "reason": reason, "detail": detail[:600]},
        )
        state = record_failure(self._service.home_root, self._policy.breaker_threshold, f"{tid} : {detail}")
        return ReviewOutcome(tid, "launch", "failed", detail + (" — disjoncteur ouvert" if state.open else ""), short)

    @staticmethod
    def _prompt(tid: str, into: str, base_sha: str, model: str) -> str:
        """La consigne du relecteur. Le diff part de la base réelle de la PR au moment de la relecture (#993) : après un
        réalignement, ``base_sha...HEAD`` (la base de création du worktree) mêlerait toute la cible au travail."""
        diff = (
            f"`git fetch -q origin {into}` puis `git diff origin/{into}...HEAD` (depuis `git merge-base origin/{into} "
            f"HEAD`, la base réelle de la PR, ou `gh pr diff task/{tid}`), jamais depuis la base de création du worktree"
            if into else f"`git diff {base_sha}...HEAD`"
        )
        return (
            f"Tu es le relecteur de la tâche {tid}. Tu ne vois pas le raisonnement du worker et tu ne le cherches pas : "
            f"tu juges le résultat. Lis les critères d'acceptation (`grimoire task show {tid}`), le diff de la PR "
            f"({diff}) et le dernier pack de preuve, puis rejoue les commandes qui montrent chaque critère. "
            + _verdict_steps(tid, model, f"task/{tid}")
        )

    @staticmethod
    def _manual_prompt(tid: str, target: dict[str, Any], model: str) -> str:
        """#994 : la consigne du relecteur d'une tâche faite à la main — il lit la PR et diffe contre sa vraie base."""
        number, into, head = target["pr"], target["into"], str(target["head"])
        merge = str(target.get("merge_commit") or "")
        # Une PR déjà fusionnée (commit de fusion) : `origin/<cible>...HEAD` est vide, la tête est dans la cible.
        diff = (f"(`gh pr diff {number}`, ou `git diff {merge}^1 {merge}` : ce que la fusion a apporté à {into} ; "
                f"`git diff origin/{into}...HEAD` est vide, la PR est déjà fusionnée)" if merge else
                f"(`git fetch -q origin {into}` puis `git diff origin/{into}...HEAD`)")
        return (
            f"Tu es le relecteur de la tâche {tid}, faite à la main par une session interactive. Tu ne vois pas son "
            f"raisonnement et tu ne le cherches pas : tu juges le résultat. Ce worktree est détaché sur la tête relue de "
            f"la PR #{number} ({head[:12]}) : ne change pas de commit. Lis les critères d'acceptation (`grimoire task show "
            f"{tid}`), la PR (`gh pr view {number}`, `gh pr diff {number}`) et son diff contre sa vraie base "
            f"{diff}, puis rejoue les commandes qui montrent "
            "chaque critère. " + _verdict_steps(tid, model, str(number))
        )

    # -- jugement ------------------------------------------------------------

    def _timed_out(self, review: LedgerEvent) -> bool:
        started = _parse(review.created_at)
        return started is not None and (self._now or datetime.now(UTC)) - started > REVIEW_TIMEOUT

    def _judge(self, task: MissionTask, launch: dict[str, Any], review: LedgerEvent) -> ReviewOutcome | None:
        from grimoire.core.safe_git import same_repo

        tid = task.id
        root = Path(str(review.payload.get("cwd") or launch.get("cwd") or ""))
        if unsafe := same_repo(self._service.home_root, root):  # rien n'est jugé dans un worktree d'un autre dépôt
            return ReviewOutcome(tid, "refused", "failed", f"worktree refusé : {unsafe}")
        try:
            receipt = read_receipt(root, tid)
        except ValueError as exc:
            receipt, unreadable = None, str(exc)
        else:
            unreadable = ""
        fresh = receipt is not None and receipt.written_at >= review.created_at
        if receipt is not None and fresh:
            workers = {str(launch.get("session_id") or ""), task.claim.session_id if task.claim else ""} - {""}
            if launch.get(MANUAL_KEY):  # #994 : toute session qui a tenu le claim est un worker de la tâche
                workers |= claim_sessions(self._service, task)
            if receipt.reviewer_session in workers:
                return self._forged(task, review, receipt)
            if session_digest(receipt.reviewer_session) == review.payload.get("session_sha256"):
                return self._judge_attested(task, launch, review, receipt, root)
        if self._timed_out(review):
            self._record_judged(task, review, "timeout", 0)
            self._stop(review)
            return ReviewOutcome(tid, "timeout", "done", f"aucun reçu du relecteur en {REVIEW_TIMEOUT} : arrêté, sera relancé")
        if unreadable:
            return ReviewOutcome(tid, "refused", "refused", f"reçu illisible : {unreadable}")
        if receipt is not None and fresh:
            return ReviewOutcome(tid, "refused", "refused", "reçu d'une autre session que le relecteur lancé : ignoré")
        return self._judge_silent(task, launch, review)  # pas de reçu : le relecteur travaille-t-il encore ?

    def _reviewer_stopped(self, review: LedgerEvent) -> bool:
        """Le relecteur a fini, attend une personne, ou n'est plus listé : plus rien ne viendra écrire de reçu.

        ``claude agents`` illisible, ou un état inconnu : ``False`` (échec fermé, le délai de :data:`REVIEW_TIMEOUT`
        reste la garde). Selon sa version, l'hôte dit ``status: busy`` ou ``state: working``.
        """
        short = str(review.payload.get("session") or "")
        agents = _read_agents(self._exec, Path(str(review.payload.get("cwd") or ".")), self._claude)
        if not short or agents is None:
            return False
        return all(probe_status(a) in ("idle", "waiting", "ended") for a in agents if str(a.get("id") or "") == short)

    def _judge_silent(self, task: MissionTask, launch: dict[str, Any], review: LedgerEvent) -> ReviewOutcome | None:
        """Un relecteur arrêté sans reçu (typiquement : CI en cours à sa lecture, il rend la main sans verdict) n'attend
        pas :data:`REVIEW_TIMEOUT`. CI de la tête en cours : on attend. CI rouge : la tâche repart au worker, comme un
        ``NOT-READY``, sans reçu. Sinon la relecture est notée ``silent`` et relancée au tick suivant, comptée aux
        relances (:data:`MAX_RELAUNCHES`)."""
        tid = task.id
        if not self._reviewer_stopped(review):
            return None
        ci, ci_detail = self._head_ci(task, review)
        head = self._reviewed_head(task, review)
        if self._ci_unsettled(ci, ci_detail, head):
            return None
        if ci == "red" and self._rerun_red(task, review, ci_detail):
            return None  # test instable : relancé une fois, le verdict de la relance décide
        if ci == "red":
            notes = f"relecteur arrêté sans verdict, et la CI de la tête relue est rouge : {ci_detail}"
            return self._bounce(task, launch, review, None, notes=notes, extra={"ci": ci, "ci_detail": ci_detail[:300], "receipt_verdict": ""})
        self._record_judged(task, review, SILENT, 0, {"ci": ci, "ci_detail": ci_detail[:300]})
        self._stop(review)
        return ReviewOutcome(tid, "silent", "done", "relecteur arrêté sans reçu : relancé au tick suivant")

    def _judge_attested(
        self, task: MissionTask, launch: dict[str, Any], review: LedgerEvent, receipt: ReviewReceipt, root: Path
    ) -> ReviewOutcome:
        """Le reçu vient de la session du relecteur lancé : provenance sous mandat, puis verdict."""
        tid = task.id
        refused = self._provenance_refusal(task, review, receipt)
        if not refused and review.payload.get(MANUAL_KEY):
            refused = self._manual_seal_refusal(review)
        if refused:
            self._record_judged(task, review, "refused", 0)
            self._stop(review)
            return ReviewOutcome(tid, "refused", "done", refused)
        if receipt.verdict == READY:
            refusal = check_receipt(root, task)
            if refusal is not None:
                self._record_judged(task, review, "stale", 0)
                self._stop(review)
                return ReviewOutcome(tid, "stale", "done", f"READY non tenu ({refusal}) : relu de nouveau")
            ci, ci_detail = self._head_ci(task, review)
            if ci == "red" and self._rerun_red(task, review, ci_detail):
                # P89 : un test instable n'a rien à corriger ; le READY tient, le merger attend le verdict de la relance
                # (sa clé de relance est la même : une seconde CI rouge sur cette tête renvoie au worker).
                ci, ci_detail = "pending", f"{ci_detail} — jobs en échec relancés une fois"
            if ci == "red":
                notes = f"READY rendu sur une CI rouge, la tête relue ne l'est pas : {ci_detail}"
                return self._bounce(task, launch, review, receipt, notes=notes, extra={"ci": ci, "ci_detail": ci_detail[:300], "receipt_verdict": READY})
            sealed, why = self._seal(task, review, receipt, root)
            if why:
                self._record_judged(task, review, "stale", 0)
                self._stop(review)
                return ReviewOutcome(tid, "stale", "done", f"READY non tenu ({why}) : relu de nouveau")
            self._record_judged(task, review, READY, 0, {**sealed, "ci": ci, "ci_detail": ci_detail[:300]})
            self._stop(review)
            return ReviewOutcome(tid, "ready", "done", f"READY, {len(receipt.criteria_met)} critère(s) tenu(s)")
        ci, ci_detail = self._head_ci(task, review)
        head = self._reviewed_head(task, review)
        if self._ci_unsettled(ci, ci_detail, head):  # P87, P89 : ce NOT-READY a pu naître d'une CI pas encore conclue
            self._record_judged(task, review, CI_PENDING, 0, {"ci": ci, "ci_detail": ci_detail[:300]})
            self._stop(review)
            return ReviewOutcome(tid, "deferred", "done", f"CI en cours ({ci_detail}) : NOT-READY écarté, relecture refaite sans compter de cycle")
        if ci == HEAD_MOVED:  # P89 : la PR a avancé pendant la relecture ; ce verdict juge une tête qui n'est plus la sienne
            self._record_judged(task, review, "stale", 0, {"ci": ci, "ci_detail": ci_detail[:300]})
            self._stop(review)
            return ReviewOutcome(tid, "stale", "done", f"NOT-READY sur une tête dépassée ({ci_detail}) : relu de nouveau")
        return self._bounce(task, launch, review, receipt, extra={"ci": ci, "ci_detail": ci_detail[:300]})

    def _reviewed_head(self, task: MissionTask, review: LedgerEvent) -> str:
        from grimoire.missions.review_seal import branch_head

        return str(review.payload.get("head") or "") if review.payload.get(MANUAL_KEY) else branch_head(
            self._service.home_root, task.id)

    def _ci_unsettled(self, ci: str, detail: str, head: str) -> bool:
        """La CI de *head* n'a pas conclu : des checks tournent (P87), ou aucun n'est encore inscrit sur une tête toute
        neuve (P89 : juste après un push, GitHub n'a encore rien listé). Une tête plus vieille sans check : pas de CI."""
        if ci != "pending":
            return False
        if CI_RUNNING in detail:
            return True
        return NO_CHECKS in detail and self._committed_within(head, CI_REGISTER_GRACE)

    def _committed_within(self, head: str, delay: timedelta) -> bool:
        if not head:
            return False
        done = subprocess.run(["git", "-C", str(self._service.home_root), "log", "-1", "--format=%ct", head],
                              capture_output=True, text=True, encoding="utf-8", check=False)
        stamp = done.stdout.strip()
        if done.returncode != 0 or not stamp.isdigit():
            return False  # tête inconnue ici : on ne diffère pas sans fin
        return datetime.now(UTC) - datetime.fromtimestamp(int(stamp), UTC) < delay

    def _rerun_red(self, task: MissionTask, review: LedgerEvent, detail: str) -> bool:
        from grimoire.missions.merger import MergeStage

        manual = bool(review.payload.get(MANUAL_KEY))
        try:
            return MergeStage(self._service, self._policy, exec_=self._exec, claude_bin=self._claude).rerun_failed_once(
                task.id, self._reviewed_head(task, review), detail, selector=str(review.payload.get("pr") or "") if manual else "")
        except Exception:  # une relance ratée ne change rien : le READY sur CI rouge est défait comme avant
            return False

    def _head_ci(self, task: MissionTask, review: LedgerEvent) -> tuple[str, str]:
        """La CI de la PR sur la tête relue, lue par le merger (#993) ; ``("", …)`` quand rien n'en est conclu.

        Tâche faite à la main (#994) : la tête scellée au lancement et la PR par son numéro."""
        from grimoire.missions.review_seal import branch_head

        manual = bool(review.payload.get(MANUAL_KEY))
        head = str(review.payload.get("head") or "") if manual else branch_head(self._service.home_root, task.id)
        if not head:
            return "", "aucune tête relue"
        return self._ci_of(task.id, head, str(review.payload.get("pr") or "") if manual else "")

    def _ci_of(self, tid: str, head: str, selector: str) -> tuple[str, str]:
        from grimoire.missions.merger import MergeStage

        try:
            return MergeStage(self._service, self._policy, exec_=self._exec, claude_bin=self._claude).head_ci(
                tid, head, selector=selector)
        except Exception as exc:  # une lecture de la CI ratée ne fait ni ne défait un READY : le merger revérifie
            return "unknown", f"{type(exc).__name__}: {exc}"[:300]

    def _seal(self, task: MissionTask, review: LedgerEvent, receipt: ReviewReceipt, root: Path) -> tuple[dict[str, Any], str]:
        """Lot 4 : scelle le READY au journal d'autorité (tête, arbre, pack, empreinte du reçu), copie au ledger.

        Un arbre ou un pack qui ne sont pas ceux du reçu : ``("…", raison)``, le READY est relu. Un journal qui refuse
        l'écriture : le READY est noté non scellé, et ni la fusion ni l'acceptation sous mandat ne s'y appuieront.
        """
        from grimoire.missions.review_seal import seal_judgment

        try:
            entry = seal_judgment(self._service.home_root, task.id, review.id, root, receipt,
                                  str(review.payload.get("session_sha256") or ""),
                                  head=str(review.payload.get("head") or "") if review.payload.get(MANUAL_KEY) else None)
        except ValueError as exc:
            return {}, str(exc)
        except Exception as exc:  # journal rompu : rien n'est scellé, la garde en aval refusera
            return {"sealed": False, "seal_error": f"{type(exc).__name__}: {exc}"[:300]}, ""
        keys = ("head", "tree", "tree_fingerprint", "evidence_pack_sha256", "receipt_sha256")
        return {"sealed": True, "seal": {k: entry.get(k, "") for k in keys}, "seal_seq": entry.get("seq")}, ""

    def _provenance_refusal(self, task: MissionTask, review: LedgerEvent, receipt: ReviewReceipt) -> str:
        """Une relecture lancée sous mandat s'atteste au journal d'autorité au jugement aussi ; ``""`` si elle tient.

        Mandat révoqué ou expiré depuis le lancement, journal illisible, provenance refusée : refus. Ce n'est pas
        un faux (la session est celle du relecteur), mais la garde ne s'ouvre pas pour autant.
        """
        from grimoire.missions.mandate import MandateRefusedError, MandateStore

        store = MandateStore(self._service.home_root)
        state = store.state()
        if not review.payload.get("under_mandate"):
            return ""
        if not state.active:
            return f"relecture lancée sous mandat, mandat inactif au jugement ({state.reason or 'aucun'}) : provenance non attestée"
        try:
            store.check_receipt_provenance(task, receipt)
        except MandateRefusedError as exc:
            return f"provenance refusée au journal d'autorité : {exc}"
        return ""

    def _forged(self, task: MissionTask, review: LedgerEvent, receipt: ReviewReceipt) -> ReviewOutcome:
        """Un reçu écrit par la session du worker : disjoncteur ouvert, mandat révoqué. Jugé une fois."""
        from grimoire.missions.mandate import MandateStore

        tid = task.id
        detail = f"reçu {receipt.verdict} écrit par la session du worker ({receipt.reviewer_id!r})"
        trip(self._service.home_root, f"{tid} : verdict forgé — {detail}", source=REVIEWER_ACTOR)
        store = MandateStore(self._service.home_root)
        revoked = store.revoke_on_forged_verdict(tid, detail) if store.state().active else None
        self._service.ledger.append_event(
            REVIEW_FORGED_EVENT, tid, "task", REVIEWER_ACTOR,
            {"task_id": tid, "detail": detail, "mandate_revoked": revoked.id if revoked is not None else ""},
        )
        self._record_judged(task, review, "forged", 0)
        self._stop(review)
        return ReviewOutcome(tid, "forged", "done", detail + (f" — mandat {revoked.id} révoqué" if revoked is not None else ""))

    def _record_judged(
        self, task: MissionTask, review: LedgerEvent, verdict: str, cycle: int, extra: dict[str, Any] | None = None,
    ) -> None:
        # I8 : le verdict CI que ce jugement a lu s'inscrit toujours (``ci`` et son détail), lu ici quand l'appelant n'a pas lu.
        ci_read: dict[str, Any] = {}
        if not extra or "ci" not in extra:
            ci, detail = self._head_ci(task, review)
            ci_read = {"ci": ci, "ci_detail": detail[:300]}
        self._service.ledger.append_event(
            REVIEW_JUDGED_EVENT, task.id, "task", REVIEWER_ACTOR,
            {"task_id": task.id, "review": review.id, "verdict": verdict, "cycle": cycle, **ci_read, **(extra or {})},
        )

    def _stop(self, review: LedgerEvent) -> None:
        short = str(review.payload.get("session") or "")
        if short:
            self._exec([self._claude, "stop", short], Path(str(review.payload.get("cwd") or ".")), None)

    def _cycle(self, task_id: str) -> int:
        """Le rang de ce ``NOT-READY`` depuis la dernière réponse humaine : l'humain qui dit « reprendre » remet à zéro.

        Une réponse de l'orchestrateur sous mandat (#962) ne remet rien à zéro : elle ne relance pas le compte des cycles.
        """
        answered = [e.created_at for e in self._service.ledger.events_for(task_id)
                    if e.event_type == HUMAN_ANSWERED_EVENT and e.payload.get("origin") == "human"]
        since = answered[-1] if answered else ""
        return 1 + sum(
            1 for e in self._events(task_id, REVIEW_JUDGED_EVENT) if e.payload.get("verdict") == NOT_READY and e.created_at > since
        )

    def _bounce(
        self, task: MissionTask, launch: dict[str, Any], review: LedgerEvent, receipt: ReviewReceipt | None, *, notes: str = "",
        extra: dict[str, Any] | None = None,
    ) -> ReviewOutcome:
        """``NOT-READY`` : retour au worker avec les constats (*notes*, à défaut ceux du reçu), ou escalade au cycle
        ``max_cycles``. *extra* s'ajoute au jugement noté (une CI rouge qui défait un READY, #993)."""
        tid, max_cycles = task.id, self._policy.reviewer.max_cycles
        breaker = read_breaker(self._service.home_root)
        if breaker.open:
            return ReviewOutcome(tid, "bounce", "skipped", f"disjoncteur ouvert : {breaker.reason}")
        # Double relecture : ce NOT-READY défait le premier READY en attente de son second, au journal d'autorité, AVANT
        # tout effet. Une annulation non inscrite ne laisse rien passer : ni retour au worker ni verdict noté, le
        # jugement est refait au tick suivant — sinon une remise en revue sans nouveau commit rejouerait une seconde
        # relecture sur un premier READY que ce NOT-READY contredit.
        if not self._void_second(tid, f"relecture {review.id} jugée NOT-READY"):
            return ReviewOutcome(tid, "bounce", "failed", "NOT-READY non appliqué : l'annulation de la seconde relecture "
                                 "n'a pas pu être inscrite au journal d'autorité, jugement refait au tick suivant")
        cycle, notes = self._cycle(tid), notes or (_findings_text(receipt) if receipt is not None else "aucun reçu")
        worker_session = str(launch.get("session_id") or "")
        if cycle >= max_cycles or not worker_session:
            why = f"{cycle} relecture(s) NOT-READY" if worker_session else "aucune session de worker à reprendre"
            cause = "not_ready_cycles" if worker_session else "no_worker_session"
            if cause == "not_ready_cycles" and self._arbitrate(
                task, why, notes, str(review.payload.get("head") or ""), receipt,
            ):
                # Le jugement et l'arrêt du relecteur suivent, comme pour l'escalade : le cycle compte, la session
                # ne reste pas ouverte à côté d'un arbitrage en cours.
                self._record_judged(task, review, NOT_READY, cycle, extra)
                self._stop(review)
                return ReviewOutcome(tid, "arbitrate", "done", f"arbitrage demandé ({why})")
            escalated = self._escalate(task, why, notes, cause=cause)
            if escalated.status == "done":
                self._record_judged(task, review, NOT_READY, cycle, extra)
                self._stop(review)
            return escalated
        if held := launch_refusal(self._service.home_root, task_id=tid, now=self._now, host=resume_host(self._service, tid, launch)):  # rien n'est jugé : au tick suivant
            return ReviewOutcome(tid, "bounce", "skipped", held)
        ledger = self._service.ledger
        try:
            ledger.transition_task(
                tid, TaskState.RUNNING, actor_id=REVIEWER_ACTOR, reason=f"relecture NOT-READY (cycle {cycle}/{max_cycles})"
            )
        except GrimoireError as exc:
            return ReviewOutcome(tid, "bounce", "failed", f"retour au worker refusé : {exc}")
        result = resume_worker(
            self._service, self._exec, self._claude, tid, launch,
            f"La relecture de {tid} rend NOT-READY : {notes} Corrige, revérifie avec les checks de la tâche, "
            f"puis remets-la en revue (`grimoire task move {tid} --to needs_verification`).",
            permission_mode=self._policy.worker.permission_mode, escalate=True, now=self._now,
        )
        if result.returncode != 0:
            # Personne ne reprend la tâche : elle revient en revue, la reprise sera retentée au tick suivant.
            ledger.transition_task(tid, TaskState.NEEDS_VERIFICATION, actor_id=REVIEWER_ACTOR, reason="reprise du worker échouée")
            state = record_failure(self._service.home_root, self._policy.breaker_threshold, f"{tid} : reprise du worker : {result.stderr[:200]}")
            return ReviewOutcome(tid, "bounce", "failed", "worker non repris, tâche remise en revue" + (" — disjoncteur ouvert" if state.open else ""))
        self._record_judged(task, review, NOT_READY, cycle, extra)
        self._stop(review)
        self._service.comment(tid, f"Relecture NOT-READY (cycle {cycle}/{max_cycles}) : {notes}", REVIEWER_ACTOR)
        return ReviewOutcome(tid, "bounce", "done", f"retour au worker (cycle {cycle}/{max_cycles})")

    def _arbitrate(
        self, task: MissionTask, why: str, notes: str, head: str, receipt: ReviewReceipt | None = None,
    ) -> bool:
        """GAO-r-le-arbitre-001 : confie l'escalade à l'arbitre quand le rôle l'accepte ; ``False`` : à l'humain.

        La question de repli est exactement celle que :meth:`_escalate` poserait : si l'arbitrage échoue (JSON
        invalide, confiance basse, session muette), l'humain la reçoit avec l'analyse de l'arbitre jointe.

        Les critères **refusés** par le relecteur (``unmet``/``unverifiable`` du reçu) sont scellés avec la demande :
        seule une dérogation sur l'un d'eux a un objet, le reste de la tâche doit tenir.
        """
        from grimoire.missions import arbiter

        tid = task.id
        detail = f" : {notes[:600]}" if notes else ""
        refused = tuple(c.criterion for c in receipt.criteria if c.status != CRITERION_MET) if receipt is not None else ()
        return bool(arbiter.request_arbitration(
            self._service, task, "reviewer", "not_ready_cycles", why, notes, head=head, refused=refused,
            text=f"Désaccord persistant sur {tid} ({why}){detail} — reprendre la tâche ou l'abandonner ?",
            title="Reprendre la tâche ou l'abandonner ?",
            context=clip_context(
                f"Le relecteur refuse encore le travail rendu, malgré les reprises ({why}){detail}"
            ),
            options=("reprendre", "abandonner"), recommended="reprendre",
            choices=(
                Choice("reprendre", "Reprendre la tâche", "Relance une session sur la branche existante"),
                Choice("abandonner", "Abandonner", "Annule la tâche : plus aucune reprise", danger=True),
            ),
            policy=self._policy,
        ))

    def _escalate(self, task: MissionTask, why: str, notes: str, *, cause: str = "") -> ReviewOutcome:
        """``needs_verification → running → waiting(human)`` avec la question ; une question non posée remet en revue.

        *cause* : le code de l'escalade, écrit dans l'événement — la classe de la question pour la jurisprudence
        (:func:`grimoire.missions.precedents.question_class`), que ni le texte ni les constats du relecteur ne choisissent.
        Sans cause, la question n'a pas de classe : aucun précédent ne s'y applique.
        """
        tid, ledger = task.id, self._service.ledger
        try:
            ledger.transition_task(tid, TaskState.RUNNING, actor_id=REVIEWER_ACTOR, reason=f"escalade : {why}")
        except GrimoireError as exc:
            return ReviewOutcome(tid, "escalate", "failed", f"escalade refusée : {exc}")
        detail = f" : {notes[:600]}" if notes else ""
        qid = new_question_id()
        # Avant la question, comme le merger : un tick tué entre les deux ne laisse pas une question du relecteur que
        # l'étape orchestrateur (#962) prendrait pour celle du worker.
        self._service.ledger.append_event(
            REVIEW_ESCALATED_EVENT, tid, "task", REVIEWER_ACTOR,
            {"task_id": tid, "question_id": qid, "why": why[:300], "cause": cause},
        )
        try:
            self._service.ask(
                tid,
                f"Désaccord persistant sur {tid} ({why}){detail} — reprendre la tâche ou l'abandonner ?",
                REVIEWER_ACTOR,
                kind="choice",
                options=("reprendre", "abandonner"),
                recommended="reprendre",  # l'option par défaut : réversible, là où abandonner annule la tâche
                question_id=qid,
                title="Reprendre la tâche ou l'abandonner ?",
                context=clip_context(
                    f"Le relecteur refuse encore le travail rendu, malgré les reprises ({why}){detail}"
                ),
                choices=(
                    Choice("reprendre", "Reprendre la tâche", "Relance une session sur la branche existante"),
                    Choice("abandonner", "Abandonner", "Annule la tâche : plus aucune reprise", danger=True),
                ),
            )
        except (GrimoireError, ValueError) as exc:
            ledger.transition_task(tid, TaskState.NEEDS_VERIFICATION, actor_id=REVIEWER_ACTOR, reason="escalade non posée")
            return ReviewOutcome(tid, "escalate", "failed", f"question à l'humain non posée ({exc}) : tâche remise en revue")
        return ReviewOutcome(tid, "escalate", "done", f"escalade à l'humain après {why}")


def _verdict_steps(tid: str, model: str, pr: str) -> str:
    """La fin commune des consignes du relecteur : périmètre, verdict par critère, ``task review`` ; *pr* : la PR (branche
    ``task/<id>`` ou numéro) dont les checks requis comptent."""
    return (
        "Vérifie qu'aucun fichier hors du périmètre de la tâche n'est modifié : un fichier réécrit sans raison (`uv.lock`, "
        "un fichier généré) est un constat. Ne modifie aucun fichier suivi du dépôt. Note `git status --porcelain` avant "
        "tes commandes et lance-les avec `uv run --frozen` (un `uv run` simple réécrit `uv.lock`). Avant `task review`, "
        "remets l'arbre dans l'état noté : retire les fichiers non suivis que tes commandes ont créés (un rapport "
        "rejoué…), restaure par `git checkout -- <chemin>` un fichier suivi qu'elles ont réécrit ; sinon ton verdict "
        "ne porte pas sur la tête et il est périmé. Écris ton verdict dans "
        f"`_grimoire-output/reviews/{tid}/verdict.json` (schéma grimoire-review-verdict/v1 : `verdict` READY ou "
        "NOT-READY ; `criteria`, un objet par critère avec `index` à partir de 1, `status` met, unmet ou "
        "unverifiable, `evidence_cmd` et `note` ; `findings` facultatifs), puis lance "
        f"`grimoire task review {tid} --criteria _grimoire-output/reviews/{tid}/verdict.json --reviewer reviewer "
        f"--model {model}`. Un critère que porte un job de CI (un test e2e, un test qui a son job) se tient par le verdict "
        f"de ce job sur la tête relue (`gh pr checks {pr}`) : tu n'as pas à le rejouer ; s'il est vert, marque le critère "
        "met et cite dans `evidence_cmd` le nom du job et son URL ; s'il est encore en cours, ne rends pas de verdict "
        "dessus (la relecture sera refaite) ; rouge, il est unmet. READY seulement si chaque critère est tenu et montré, et si aucun check requis de la PR "
        f"n'est en échec (`gh pr checks {pr} --required`)."
    )


def _findings_text(receipt: ReviewReceipt) -> str:
    parts = [
        f"critère {c.index} {c.status} ({c.criterion})" + (f" — `{c.evidence_cmd}`" if c.evidence_cmd else "")
        + (f" : {c.note}" if c.note else "")
        for c in receipt.criteria if c.status != CRITERION_MET
    ]
    parts += [f"{f.summary}" + (f" — `{f.evidence_cmd}`" if f.evidence_cmd else "") for f in receipt.findings]
    return "; ".join(parts) or "aucun constat détaillé"
