"""Le tick d'orchestration : pause, récolte, réveils, effets réconciliés, admission (K11 et K12, épopée #705, §4.4-§4.6).

Le tick n'est pas résident : c'est une fonction qu'un déclencheur appelle (CLI, session, minuteur
:mod:`.timer`). Il ne fait aucun appel de LLM. Sa première lecture est celle des drapeaux de pause
(:mod:`.pause`), **avant** d'ouvrir le ledger : sous une pause qui porte sur tout le périmètre, le tick sort
sans avoir chargé le ledger ni rien dispatché. Les échéances ``waiting`` continuent de courir (une date reste
une date), mais personne ne les rend tant que la pause dure ; la sortie le dit.

Une pause qui ne porte que sur des tâches nommées laisse le tick tourner : ces tâches sont différées à
l'admission et leurs attentes ``paused`` ne sont pas rendues, les autres suivent leur chemin.

Hors pause, le tick récolte les baux perdus, rend les attentes levées (dont les ``waiting(paused)`` dont la
pause a pris fin, dans l'ordre de la file), constate sur la remote les effets externes restés sans trace
(:mod:`.effects`), constate les checks de PR des occupants d'un créneau CI et rend ces créneaux (:mod:`.ci_slots`,
migration unique des créneaux orphelins comprise), puis calcule le plan d'admission. Le dispatch est un point d'accroche (*dispatcher*),
appelé avec les seules tâches admises.

Lot 2 de #876 : sans *dispatcher* fourni, le tick lit le rôle ``worker`` de la politique d'orchestration
(:mod:`.orchestrator_policy`) et, **s'il est activé**, lance une session Claude Code détachée par tâche admise
(:mod:`.launcher`). Désactivé (défaut), politique illisible ou disjoncteur ouvert (:mod:`.breaker`) : rien n'est lancé et
le tick se comporte comme avant. Le janitor (:mod:`.janitor`) passe avant l'admission, dès qu'un rôle lance des sessions :
il nettoie les tâches terminales (créneau CI, session, worktree, branche fusionnée, preuve).

Lot 3 : après le lancement, si le rôle ``reviewer`` est activé, l'étape de relecture (:mod:`.reviewer`) lance une
session distincte sur chaque tâche lancée arrivée en revue et juge les reçus rendus (verdict forgé, retour au worker,
escalade à l'humain).

Lot 4 : après le relecteur, si le rôle ``merger`` est activé, la file série (:mod:`.merger`) fusionne la tête de file
relue READY (CI verte, branche réalignée, sous mandat seulement) puis l'accepte, ou pose la question à l'humain.

#962 : après le merger, si le rôle ``orchestrator`` est activé et qu'un mandat actif couvre des questions ouvertes des
workers (geste ``answer``) ou des reprises (geste ``resume``), l'étape orchestrateur (:mod:`.orchestrator_session`)
lance une session de fond qui les tranche dans le périmètre des critères, ou les laisse à l'humain.

GAO-r-le-arbitre-001 : entre le merger et l'orchestrateur, si le rôle ``arbiter`` est activé, l'étape arbitre
(:mod:`.arbiter`) reprend les escalades que le relecteur et le merger viennent de demander au lieu de les poser à
l'humain : elle lance une session en lecture seule, relit son vote JSON (validé par du code) et applique la décision
au tick suivant. Un JSON invalide, une confiance basse ou une session muette rendent la question à l'humain, avec
l'analyse de l'arbitre jointe.

K12 — **idempotent et rejouable** :

- un seul tick écrit à la fois : ``_grimoire-output/control/.tick.lock`` (:func:`grimoire.core.fsio.locked`,
  sans attente). Un second tick qui le trouve pris saute (``busy``, code 0 : un minuteur ne doit pas le lire
  comme une panne). Avec ``flock`` (POSIX), un tick tué rend le verrou avec son processus. Sans ``flock``
  (Windows), le repli est un fichier dont la date fait foi : le tick la rafraîchit tant qu'il tourne
  (``keepalive``), pour qu'un tick de plus de 60 s ne soit pas cassé par un second ; un tick tué laisse ce
  fichier jusqu'à sa péremption (60 s, ou son pid mort sur un POSIX sans ``fcntl``). Le suivant reprend :
  chaque étape relit le ledger et ne réécrit pas ce qui y est déjà (récolte à barrière, différée unique,
  réveil rejoué) ;
- le plan à blanc (``apply=False``, ``orchestrate tick --plan``) **est** le tick appliqué, joué sur une copie
  du ledger : mêmes récoltes, mêmes réveils, et une admission qui voit les tâches que ces gestes rendent.
  Avant K12, l'aperçu calculait l'admission sur le ledger d'avant les gestes : une tâche réveillée n'y était
  pas admise, alors que le tick appliqué l'admettait. Ni board, ni mémoire, ni dispatch ne bougent en plan ;
- un journal aux lignes tronquées (coupure de courant) est rejoué sur ses lignes lisibles, et le tick le dit.
"""

from __future__ import annotations

import contextlib
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from grimoire.core.exceptions import GrimoireMissionError
from grimoire.core.fsio import locked
from grimoire.missions.lease import LEASES_DIRNAME
from grimoire.missions.pause import PAUSE_RELPATH, PauseState, home_root, read_pause

if TYPE_CHECKING:
    from grimoire.missions.admission import Admit, QueuePlan
    from grimoire.missions.breaker import BreakerState
    from grimoire.missions.ci_slots import CiOutcome, CiProbe
    from grimoire.missions.effects import EffectOutcome, Probe
    from grimoire.missions.external_merge import ExternalMergeOutcome
    from grimoire.missions.janitor import JanitorOutcome
    from grimoire.missions.launcher import Exec, LaunchOutcome
    from grimoire.missions.merger import MergerOutcome
    from grimoire.missions.orchestrator_policy import OrchestratorPolicy
    from grimoire.missions.orchestrator_session import OrchestratorOutcome
    from grimoire.missions.reviewer import ReviewOutcome
    from grimoire.missions.sensitive_route import SensitiveRoute
    from grimoire.missions.service import TaskService, WakeDecision

__all__ = ["TICK_LOCK_RELPATH", "TickReport", "run_tick"]

#: Le verrou du tick (``fsio`` pose ``_grimoire-output/control/.tick.lock``) : un seul tick écrit à la fois, le second saute.
TICK_LOCK_RELPATH = PAUSE_RELPATH.parent / "tick"
_PLAN_PREFIX = "tick-plan-"
#: Une copie de plan plus vieille que cela vient d'un plan tué : le tick suivant la retire.
_STALE_PLAN_S = 3600.0


@dataclass(frozen=True, slots=True)
class TickReport:
    """Ce qu'un tick a fait. ``status`` : ``paused`` (sorti sur un drapeau), ``idle`` (aucun ledger),
    ``busy`` (un autre tick tient le verrou) ou ``ran``. ``mode`` : ``apply`` ou ``plan`` (joué sur une copie)."""

    status: str
    pause: PauseState
    attention: tuple[str, ...] = ()
    woken: tuple[WakeDecision, ...] = ()
    reaped: tuple[Any, ...] = ()
    plan: QueuePlan | None = None
    dispatched: tuple[str, ...] = ()
    notes: tuple[str, ...] = field(default_factory=tuple)
    effects: tuple[EffectOutcome, ...] = ()
    mode: str = "apply"
    ci: tuple[CiOutcome, ...] = ()
    launches: tuple[LaunchOutcome, ...] = ()
    cleanup: tuple[JanitorOutcome, ...] = ()
    breaker: BreakerState | None = None
    reviews: tuple[ReviewOutcome, ...] = ()
    merges: tuple[MergerOutcome, ...] = ()
    orchestrator: tuple[OrchestratorOutcome, ...] = ()
    usage: tuple[Any, ...] = ()  # GAO-i12 : les journaux repliés à ce tick (FoldOutcome)
    external_merges: tuple[ExternalMergeOutcome, ...] = ()  # #1162 : les PR fusionnées hors merger, soldées
    #: En plan, sous ``worker.sensitive_route: strong`` : ``(tâche, décision)`` pour chaque tâche admise.
    routes: tuple[tuple[str, SensitiveRoute], ...] = ()
    #: GAO-r-le-arbitre-001 : les arbitrages lancés, appliqués ou rendus à l'humain à ce tick (en dernier :
    #: tous les appels positionnels existants gardent leur place).
    arbitrations: tuple[Any, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "status": self.status,
            "mode": self.mode,
            "pause": self.pause.to_dict(),
            "attention": list(self.attention),
            "notes": list(self.notes),
            "woken": [d.to_dict() for d in self.woken],
            "reaped": [d.to_dict() if hasattr(d, "to_dict") else str(d) for d in self.reaped],
            "effects": [e.to_dict() for e in self.effects],
            "plan": self.plan.to_dict() if self.plan is not None else None,
            "dispatched": list(self.dispatched),
            "ci": [o.to_dict() for o in self.ci],
        }
        # Lot 2 de #876 : ces clés n'existent que s'il y a quelque chose à dire, la sortie d'un projet qui n'active rien reste celle d'avant.
        if self.launches:
            payload["launches"] = [o.to_dict() for o in self.launches]
        if self.cleanup:
            payload["cleanup"] = [o.to_dict() for o in self.cleanup]
        if self.breaker is not None:
            payload["breaker"] = self.breaker.to_dict()
        if self.reviews:  # lot 3 : même règle
            payload["reviews"] = [o.to_dict() for o in self.reviews]
        if self.merges:  # lot 4 : même règle
            payload["merges"] = [o.to_dict() for o in self.merges]
        if self.orchestrator:  # #962 : même règle
            payload["orchestrator"] = [o.to_dict() for o in self.orchestrator]
        if self.arbitrations:  # GAO-r-le-arbitre-001 : même règle
            payload["arbitrations"] = [o.to_dict() for o in self.arbitrations]
        if self.usage:  # GAO-i12 : même règle
            payload["usage"] = [o.to_dict() for o in self.usage]
        if self.external_merges:  # #1162 : même règle
            payload["external_merges"] = [o.to_dict() for o in self.external_merges]
        if self.routes:  # sensitive_route : même règle
            payload["routes"] = [{"task_id": tid, **decision.to_dict()} for tid, decision in self.routes]
        return payload


def run_tick(
    project_root: Path,
    *,
    ledger_root: Path | None = None,
    apply: bool = True,
    now: datetime | None = None,
    service_factory: Callable[..., TaskService] | None = None,
    dispatcher: Callable[[tuple[Admit, ...]], Any] | None = None,
    control_home: Path | None = None,
    effect_probe: Probe | None = None,
    ci_probe: CiProbe | None = None,
    exec_: Exec | None = None,
) -> TickReport:
    """Un tick. Sous une pause de tout le périmètre : les drapeaux sont lus, le ledger ne l'est pas, rien n'est dispatché.

    *service_factory* est appelé avec ``(project_root[, ledger_root])`` pour ouvrir le service : c'est ce qu'une
    pause évite. *dispatcher* reçoit les tâches admises, jamais sous pause et jamais en plan (``apply=False``).
    *effect_probe* vérifie un effet sur la remote (défaut : ``git ls-remote``, ``gh pr list``) ; *ci_probe* constate les checks d'une branche (défaut : ``gh pr checks``).
    *exec_* lance les processus externes du lanceur et du janitor (``claude``, ``gh``) ; défaut : le vrai binaire.
    Un *dispatcher* qui rend des :class:`~grimoire.missions.launcher.LaunchOutcome` les voit dans le rapport.
    """
    lift_note = ""
    if apply:  # une pause posée par une règle de portée « jour » ne survit pas au changement de jour
        from datetime import UTC

        from grimoire.missions.usage_rules import lift_day_pauses

        try:
            lift_day_pauses(project_root, now or datetime.now(UTC))
        except Exception as exc:  # une erreur d'entrée-sortie ne casse pas le tick : elle remonte dans la liste d'attention
            lift_note = f"pause de règle (portée jour) : levée en erreur, retentée au tick suivant ({type(exc).__name__}: {exc})"
    state = read_pause(home_root(project_root), control_home=control_home)
    if state.global_stop:
        return TickReport(
            "paused", state, (*([lift_note] if lift_note else []), *state.attention()),
            notes=("les échéances waiting continuent de courir ; elles ne sont pas rendues tant que la pause dure",),
        )

    if service_factory is None:
        from grimoire.missions.service import TaskService

        service_factory = TaskService
    service = service_factory(project_root) if ledger_root is None else service_factory(project_root, ledger_root)
    if not service.has_ledger:
        return TickReport("idle", state, (*([lift_note] if lift_note else []), *state.attention()), notes=("aucun ledger : rien à faire",))
    from grimoire.core.safe_git import tick_scope

    autonomous = _autonomous(service)
    if not apply:
        with tick_scope(service.home_root, active=autonomous):  # lot 4 : git neutralisé si un rôle autonome est activé
            return _planned(service_factory, service, state, now, effect_probe, ci_probe)

    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(locked(service.home_root / TICK_LOCK_RELPATH, timeout=0, keepalive=True))
        except TimeoutError:
            return TickReport(
                "busy", state, (*([lift_note] if lift_note else []), *state.attention()),
                notes=("un autre tick tient le verrou du tick : celui-ci saute sans rien écrire ; le suivant reprendra",),
            )
        except OSError as exc:
            raise GrimoireMissionError(
                f"Tick refusé : le verrou {TICK_LOCK_RELPATH} n'a pas pu être pris ({exc}) — "
                "sans lui, deux ticks pourraient récolter la même tâche"
            ) from exc
        _sweep_stale_plans(service.home_root / TICK_LOCK_RELPATH.parent)
        stack.enter_context(tick_scope(service.home_root, active=autonomous))  # lot 4 : git du tick neutralisé
        report = _one_pass(service, state, now, dispatcher, effect_probe, ci_probe, mode="apply", exec_=exec_)
        return replace(report, attention=(lift_note, *report.attention)) if lift_note else report


def _one_pass(
    service: TaskService,
    state: PauseState,
    now: datetime | None,
    dispatcher: Callable[[tuple[Admit, ...]], Any] | None,
    effect_probe: Probe | None,
    ci_probe: CiProbe | None,
    *,
    mode: str,
    exec_: Exec | None = None,
) -> TickReport:
    """Récolte, réveils, effets, admission — les mêmes gestes en plan (sur la copie) et appliqués."""
    from grimoire.missions.ci_slots import migrate_orphan_slots, once_per_tick, reconcile_ci
    from grimoire.missions.effects import reconcile
    from grimoire.missions.external_merge import reconcile_external_merges
    from grimoire.missions.launcher import (
        default_exec,
        release_ended_workers,
        renew_live_workers,
        resume_provider_failed_workers,
    )

    heartbeat = ""
    provider_notes: list[str] = []
    try:  # le battement des workers au travail, avant la récolte (#961) ; en erreur, la récolte juge comme avant
        renew_live_workers(service, exec_ or default_exec, now=now)
    except Exception as exc:
        heartbeat = f"battement des workers : en erreur, aucun bail renouvelé à ce tick ({type(exc).__name__}: {exc})"
    waiting: set[str] = set()  # reprises retenues (pause, limite) : ces tâches restent tenues
    if mode == "apply":
        # #1158 : un tour fini sur une erreur transitoire du fournisseur (5xx, 429, overloaded) ne se paie pas
        # d'un bail perdu. Avant ``release_ended`` et la récolte, la session est reprise sur place ; au-delà du
        # plafond, la tâche se gare avec la question qui nomme l'erreur — jamais « bail perdu (heartbeat) ».
        from grimoire.missions.orchestrator_policy import load_orchestrator_policy

        read_policy = load_orchestrator_policy(service.home_root)
        permission_mode = read_policy.policy.worker.permission_mode if read_policy.policy is not None else ""
        try:
            for resumed in resume_provider_failed_workers(
                service, exec_ or default_exec, now=now, permission_mode=permission_mode
            ):
                if resumed.action == "held":
                    waiting.add(resumed.task_id)
                    provider_notes.append(f"worker : {resumed.task_id} attend pour reprendre ({resumed.detail})")
                elif resumed.action == "parked":
                    provider_notes.append(
                        f"worker : {resumed.task_id} garée après épuisement des reprises sur une erreur du "
                        f"fournisseur ({resumed.detail[:160]})"
                    )
                elif resumed.action == "failed":
                    provider_notes.append(
                        f"worker : {resumed.task_id} non reprise après une erreur du fournisseur ({resumed.detail})"
                    )
        except Exception as exc:
            provider_notes.append(
                f"reprises après erreur du fournisseur : en erreur, la récolte jugera comme avant "
                f"({type(exc).__name__}: {exc})"
            )
    if mode == "apply":  # P90 : une session terminée rend sa tâche au tick suivant, sans attendre la fin du bail
        try:
            release_ended_workers(service, exec_ or default_exec, now=now, keep=frozenset(waiting))
        except Exception as exc:
            heartbeat = heartbeat or f"sessions terminées : en erreur, retenté au tick suivant ({type(exc).__name__}: {exc})"
    report = service.reap(apply=True, now=now, probe_hosts=mode == "apply")
    # #1162 : une PR fusionnée à la main solde sa tâche avant toute admission, relecture ou relance.
    external_merges = reconcile_external_merges(service, exec_=exec_ or default_exec)
    woken = tuple(service.wake_due(apply=True, now=now, pause=state))
    effects = tuple(reconcile(service, apply=True, probe=effect_probe))
    shared = once_per_tick(ci_probe)  # UNE lecture gh par tick, partagée par la réconciliation et la migration
    if mode == "apply":  # les workers en revue ou en attente rendent leur place : session arrêtée, conversation gardée
        from grimoire.missions.launcher import halt_idle_workers

        try:
            halt_idle_workers(service, exec_ or default_exec)
        except Exception as exc:
            heartbeat = heartbeat or f"arrêt des workers au repos : en erreur, retenté au tick suivant ({type(exc).__name__}: {exc})"
    ci = (*reconcile_ci(service, probe=shared, now=now), *migrate_orphan_slots(service, probe=shared, now=now))
    attention = [*state.attention(), *provider_notes, *([heartbeat] if heartbeat else [])]
    policy, cleanup = _orchestrator_stage(service, mode, exec_, attention)
    _consumption_stage(service, mode, attention)
    plan = service.queue_plan(now=now, pause=state)
    _usage_rules_stage(service, plan, mode, now, attention)
    from grimoire.missions.launch_gate import uncounted_tool

    uncounted = uncounted_tool(service.home_root)  # écartées de la file : sans ce mot, rien ne le dirait
    if held := sum(1 for _tid, why in plan.excluded if uncounted and why == uncounted):
        attention.append(f"{held} tâche{'s' if held > 1 else ''} en attente : {uncounted}")
    try:
        from grimoire.missions.quota_usage import note_deferral

        note_deferral(service, plan, apply=mode == "apply", attention=attention)
    except Exception as exc:  # un message manquant ne casse pas le tick
        attention.append(f"quota : message de report non écrit ({type(exc).__name__}: {exc})")
    dispatched: tuple[str, ...] = ()
    launches: tuple[LaunchOutcome, ...] = ()
    if dispatcher is None and mode == "apply" and policy is not None and policy.worker.enabled:
        from grimoire.missions.launcher import WorkerLauncher, default_exec

        dispatcher = WorkerLauncher(service, policy, exec_=exec_ or default_exec, now=now)
    if mode == "apply" and dispatcher is not None and plan.admitted and not plan.capacity.errors:
        result = dispatcher(plan.admitted)
        launches = tuple(result) if isinstance(result, (tuple, list)) else ()
        dispatched = tuple(o.task_id for o in launches if o.status == "launched") if launches else tuple(a.task_id for a in plan.admitted)
    routes = _planned_routes(service, policy, plan.admitted) if mode == "plan" else ()
    reviews: tuple[ReviewOutcome, ...] = ()
    if mode == "apply" and policy is not None and policy.reviewer.enabled and not _host_refused(policy, "relecteur", attention):
        from grimoire.missions.launcher import default_exec
        from grimoire.missions.reviewer import ReviewStage

        try:
            reviews = ReviewStage(service, policy, exec_=exec_ or default_exec, now=now)()
        except Exception as exc:  # une étape en erreur ne casse pas le tick : récolte, admission et lancements sont faits
            attention.append(f"relecteur : étape en erreur, rien n'est jugé à ce tick ({type(exc).__name__}: {exc})")
    merges = _merger_stage(service, policy, mode, exec_, now, attention)
    arbitrations = _arbiter_stage(service, policy, mode, exec_, now, attention)
    usage = _usage_stage(service, mode, attention)
    answers = _orchestrator_session_stage(service, policy, mode, exec_, now, attention)
    from grimoire.missions.breaker import read_breaker
    from grimoire.missions.orchestrator_session import READ_FAILED

    state_of_breaker = read_breaker(service.home_root)
    breaker = state_of_breaker if (state_of_breaker.open or state_of_breaker.failures) else None  # fermé et intact : rien à dire
    if breaker is not None and breaker.open:
        attention.append(f"disjoncteur {breaker.describe()}")
    for swept in cleanup:
        if swept.status in ("failed", "refused"):
            attention.append(f"janitor : {swept.action} de {swept.task_id} {swept.status} ({swept.detail})")
    for launch in launches:
        if launch.status in ("failed", "deferred"):
            attention.append(f"lanceur : {launch.task_id} non lancée ({launch.detail})")
    for review in reviews:
        if review.status == "failed" or review.action in ("forged", "escalate", "no_pr", "pr_refused"):  # #994 : pas de PR à relire
            attention.append(f"relecteur : {review.task_id} {review.action} ({review.detail})")
    for merge in merges:
        if merge.status in ("failed", "refused") or merge.action == "escalate":
            attention.append(f"merger : {merge.task_id} {merge.action} {merge.status} ({merge.detail})")
    from grimoire.missions.session_cap import cap_attention

    attention.extend(cap_attention(service, now))  # relecteur, merger : le plafond du jour a refusé un lancement
    for external in external_merges:
        if external.status == "failed":
            attention.append(f"fusion externe : {external.task_id} {external.status} ({external.detail})")
    for answer in answers:
        if answer.status == "failed" or "laissées à l'humain" in answer.detail or answer.detail.startswith(READ_FAILED):
            attention.append(f"orchestrateur : {answer.action} {answer.status} ({answer.detail})")
    for arbitration in arbitrations:
        if arbitration.status == "failed" or arbitration.action == "fallback":
            attention.append(f"arbitre : {arbitration.task_id} {arbitration.action} {arbitration.status} ({arbitration.detail})")
    if report.clock == "unknown":
        attention.append("horloge incohérente (plus tôt que le dernier événement du ledger) : rien n'est récolté")
    if unreadable := service.ledger.unreadable_lines():
        shown = ", ".join(str(n) for n in unreadable[:5]) + ("…" if len(unreadable) > 5 else "")
        attention.append(
            f"ledger : {len(unreadable)} ligne(s) illisible(s) ignorée(s) au rejeu (n° {shown}) — coupure probable ; "
            "l'état est celui des lignes lisibles"
        )
    for outcome in effects:
        if outcome.status != "reconciled":
            what = "non constaté sur la remote : son job le refera, une fois" if outcome.status == "absent" else "invérifiable"
            attention.append(f"effet {outcome.effect.label()} de {outcome.effect.task_id} {what} ({outcome.evidence})")
    notes = tuple(f"{t} : en pause ({state.mode_for(t)})" for t in sorted({tid for f in state.flags for tid in f.tasks}))
    return TickReport(
        "ran", state, tuple(attention), woken, tuple(report.decisions), plan, dispatched, notes, effects, mode, ci,
        launches, cleanup, breaker, reviews, merges, answers, usage, external_merges, routes=routes,
        arbitrations=arbitrations,
    )


def _usage_rules_stage(service: TaskService, plan: QueuePlan, mode: str, now: datetime | None, attention: list[str]) -> None:
    """Les règles d'usage franchies (``capacity.yaml``) : attention, ``hold``, pause ``drain`` ; jamais une session tuée.

    Le plan a déjà différé les lancements qu'une règle ``hold`` ou ``pause`` retient ; ici seuls les effets s'écrivent
    (événement, pause), en apply. Une règle invalide est dite, jamais fatale.
    """
    from datetime import UTC

    from grimoire.missions.usage_rules import apply_effects

    attention.extend(f"capacity.yaml : {issue}" for issue in plan.capacity.rule_issues)
    if not plan.rules:
        return
    try:
        apply_effects(
            service, plan.rules, apply=mode == "apply", now=now or datetime.now(UTC), attention=attention,
            task_ids=[tid for tid, _base, _eff in plan.order],
        )
    except Exception as exc:  # une règle en erreur ne casse pas le tick : les lancements qu'elle retient sont déjà différés
        attention.append(f"règles d'usage : étape en erreur ({type(exc).__name__}: {exc})")


def _planned_routes(
    service: TaskService, policy: OrchestratorPolicy | None, admitted: tuple[Admit, ...],
) -> tuple[tuple[str, SensitiveRoute], ...]:
    """Le routage que le lanceur appliquerait aux tâches admises (``sensitive_route``), rendu par le plan."""
    from grimoire.missions.sensitive_route import SENSITIVE_ROUTE_STRONG, sensitive_route_for

    if policy is None or policy.worker.sensitive_route != SENSITIVE_ROUTE_STRONG:
        return ()
    routes: list[tuple[str, SensitiveRoute]] = []
    for admit in admitted:
        task = service.ledger.get_task(admit.task_id)
        if task is not None:
            routes.append((admit.task_id, sensitive_route_for(task, policy)))
    return tuple(routes)


def _consumption_stage(service: TaskService, mode: str, attention: list[str]) -> None:
    """La consommation des sessions lancées, écrite au ledger (``quota.consumed``) AVANT le plan d'admission.

    Le plafond du jour lit ce que ce pas vient d'écrire : écrite après le plan, la consommation aurait un tick de
    retard. Appliqué seulement ; une erreur ne casse pas le tick et se dit dans la liste d'attention.
    """
    if mode != "apply":
        return
    from grimoire.missions.quota_usage import record_consumption

    try:
        for consumed in record_consumption(service):
            if consumed.status == "unknown":
                attention.append(f"quota : consommation de la session {consumed.role} {consumed.session} inconnue ({consumed.detail})")
    except Exception as exc:
        attention.append(f"quota : consommation non enregistrée à ce tick ({type(exc).__name__}: {exc})")


def _usage_stage(service: TaskService, mode: str, attention: list[str]) -> tuple[Any, ...]:
    """Replie l'usage des sessions rattachées (GAO-i12), appliqué seulement ; une étape en erreur ne casse pas le tick.

    Ne rend que ce qui s'est passé (journal replié, reporté, en erreur) : un journal introuvable n'est pas du bruit de tick.
    """
    if mode != "apply":
        return ()
    from grimoire.missions.usage_fold import fold_pending

    try:
        report = fold_pending(service)
    except Exception as exc:  # récolte, admission, lancements et relectures sont faits
        attention.append(f"usage : étape en erreur, rien n'est replié à ce tick ({type(exc).__name__}: {exc})")
        return ()
    for outcome in report.outcomes:
        if outcome.status == "error" or (outcome.status == "deferred" and outcome.detail.startswith("journal de")):
            attention.append(f"usage : {outcome.task_id} {outcome.status} ({outcome.detail})")
    return tuple(o for o in report.outcomes if o.status in ("folded", "deferred", "error") and (o.new_calls or o.status != "folded"))


def _autonomous(service: TaskService) -> bool:
    """Un rôle autonome est activé (worker, reviewer, merger, orchestrator), ou le ledger porte des sessions du tick."""
    from grimoire.missions.launcher import launched_sessions
    from grimoire.missions.orchestrator_policy import load_orchestrator_policy

    policy = load_orchestrator_policy(service.home_root).policy
    if policy is not None and (
        policy.worker.enabled or policy.reviewer.enabled or policy.merger.enabled or policy.orchestrator.enabled
        or policy.arbiter.enabled
    ):
        return True
    return bool(launched_sessions(service))


def _merger_stage(
    service: TaskService, policy: Any, mode: str, exec_: Exec | None, now: datetime | None, attention: list[str]
) -> tuple[MergerOutcome, ...]:
    """La file du merger (lot 4), appliquée seulement ; une étape en erreur ne casse pas le tick."""
    if mode != "apply" or policy is None or not policy.merger.enabled:
        return ()
    from grimoire.missions.launcher import default_exec
    from grimoire.missions.merger import MergeStage

    try:
        return MergeStage(service, policy, exec_=exec_ or default_exec, now=now)()
    except Exception as exc:  # récolte, admission, lancements et relectures sont faits
        attention.append(f"merger : étape en erreur, rien n'est fusionné à ce tick ({type(exc).__name__}: {exc})")
        return ()


def _host_refused(policy: Any, role: str, attention: list[str]) -> bool:
    """Vrai (et la raison en note d'attention) si *role* n'est pas outillé sur l'hôte du projet (``orchestrator.host``)."""
    from grimoire.missions.orchestrator_policy import claude_only_refusal

    if refusal := claude_only_refusal(policy, role):
        attention.append(refusal)
        return True
    return False


def _arbiter_stage(
    service: TaskService, policy: Any, mode: str, exec_: Exec | None, now: datetime | None, attention: list[str]
) -> tuple[Any, ...]:
    """L'arbitre (GAO-r-le-arbitre-001), appliqué seulement ; une étape en erreur ne casse pas le tick."""
    if mode != "apply" or policy is None or not policy.arbiter.enabled or _host_refused(policy, "arbitre", attention):
        return ()
    from grimoire.missions.arbiter import ArbiterStage
    from grimoire.missions.launcher import default_exec

    try:
        return ArbiterStage(service, policy, exec_=exec_ or default_exec, now=now)()
    except Exception as exc:  # récolte, admission, lancements, relectures et fusions sont faits
        attention.append(f"arbitre : étape en erreur, aucun arbitrage à ce tick ({type(exc).__name__}: {exc})")
        return ()


def _orchestrator_session_stage(
    service: TaskService, policy: Any, mode: str, exec_: Exec | None, now: datetime | None, attention: list[str]
) -> tuple[OrchestratorOutcome, ...]:
    """La session orchestrateur (#962), appliquée seulement ; une étape en erreur ne casse pas le tick."""
    if mode != "apply" or policy is None or not policy.orchestrator.enabled or _host_refused(
        policy, "orchestrateur", attention
    ):
        return ()
    from grimoire.missions.launcher import default_exec
    from grimoire.missions.orchestrator_session import OrchestratorStage

    try:
        return OrchestratorStage(service, policy, exec_=exec_ or default_exec, now=now)()
    except Exception as exc:  # récolte, admission, lancements, relectures et fusions sont faits
        attention.append(f"orchestrateur : étape en erreur, aucune question n'est confiée à ce tick ({type(exc).__name__}: {exc})")
        return ()


def _orchestrator_stage(
    service: TaskService, mode: str, exec_: Exec | None, attention: list[str]
) -> tuple[Any, tuple[JanitorOutcome, ...]]:
    """La politique de l'orchestrateur, puis le janitor (en plan : ce qu'il nettoierait, rien n'est touché).

    Politique illisible : rien n'est lancé, la sortie le dit ; le janitor ne nettoie alors que ce que le ledger dit
    avoir été lancé, avec les réglages par défaut.
    """
    from grimoire.missions.janitor import Janitor, janitor_active, pending_cleanup
    from grimoire.missions.launcher import default_exec
    from grimoire.missions.orchestrator_policy import OrchestratorPolicy, load_orchestrator_policy

    read = load_orchestrator_policy(service.home_root)
    if not read.usable:
        attention.append(f"politique d'orchestration illisible : rien n'est lancé ({read.error})")
    policy = read.policy
    if not janitor_active(service, policy):
        return policy, ()
    if mode != "apply":
        return policy, pending_cleanup(service)
    janitor = Janitor(service, policy or OrchestratorPolicy(), exec_=exec_ or default_exec)
    return policy, janitor.sweep()


def _planned(
    factory: Callable[..., TaskService],
    service: TaskService,
    state: PauseState,
    now: datetime | None,
    effect_probe: Probe | None,
    ci_probe: CiProbe | None,
) -> TickReport:
    """Le tick appliqué, sur une copie du ledger sous ``_grimoire-output/control/`` (jamais sous ``/tmp``), puis retirée."""
    parent = service.home_root / TICK_LOCK_RELPATH.parent
    parent.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix=_PLAN_PREFIX, dir=parent))
    try:
        shadow_root = scratch / "ledger"
        _copy_ledger(service.ledger_root, shadow_root)
        shadow = factory(service.home_root, shadow_root)
        shadow.writes_projections = False
        return _one_pass(shadow, state, now, None, effect_probe, ci_probe, mode="plan")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _copy_ledger(source: Path, dest: Path) -> None:
    """Journal, incidents et fichiers de bail, copiés sous le verrou du journal : un instantané cohérent."""
    dest.mkdir(parents=True)
    events = source / "events.jsonl"
    try:
        with locked(events, timeout=30):
            for name in ("events.jsonl", "incidents.jsonl"):
                if (source / name).is_file():
                    shutil.copyfile(source / name, dest / name)
            if (source / LEASES_DIRNAME).is_dir():
                shutil.copytree(source / LEASES_DIRNAME, dest / LEASES_DIRNAME, ignore=shutil.ignore_patterns(".*"))
    except (TimeoutError, OSError) as exc:
        raise GrimoireMissionError(f"Plan refusé : le ledger n'a pas pu être copié sous son verrou ({exc})") from exc


def _sweep_stale_plans(control: Path) -> None:
    """Retire les copies laissées par un plan tué (plus vieilles que :data:`_STALE_PLAN_S`), sous le verrou du tick."""
    if not control.is_dir():
        return
    limit = time.time() - _STALE_PLAN_S
    for leftover in control.glob(f"{_PLAN_PREFIX}*"):
        with contextlib.suppress(OSError):
            if leftover.is_dir() and leftover.stat().st_mtime < limit:
                shutil.rmtree(leftover, ignore_errors=True)
