"""``DispatchExecutor`` — un ``NodeExecutor`` qui délègue à la cascade (#311).

``InteractiveNodeExecutor`` (#204) rend la main à l'hôte pour chaque node ;
``run_dispatch`` (#323) cascade déjà une tâche unique à travers les paliers de
fournisseurs selon sa classe de vérifiabilité. Ce module est le pont entre les
deux, exactement comme leurs docstrings respectives l'annonçaient : pour le
node courant, il crée ou retrouve une tâche de mission liée au run et au node,
en dérive la classe depuis les critères d'acceptation du node lui-même, puis
lance la cascade avec, pour seule vérification, la conformité du fichier que
l'ouvrier délégué doit écrire au contrat de sortie du node — la même fonction
que ``flow resume`` utilise pour un hôte humain.

Chaîne par classe (reprise telle quelle de la politique #311/#332) :

- **V0** : la cascade essaie ``cheap`` puis ``mid`` puis ``strong``. Un vert
  n'exige rien de plus.
- **V1** : la cascade démarre à ``mid`` ; un vert marque le node « à relire »
  (``run_dispatch`` bascule déjà la tâche en ``needs_verification``).
- **V2** : refusé avant tout appel, comme ``run_dispatch`` lui-même le fait —
  ce node revient à l'hôte. ``execute`` rend alors ``pending=True``, exactement
  le protocole qu'``InteractiveNodeExecutor`` utilise pour rendre la main :
  le moteur ne suspend rien de spécial, il attend un ``flow resume --result``.

Chaîne rouge (chaîne de paliers épuisée, ou aucun palier/fournisseur
disponible) : ``execute`` rend ``pending=False, output=None`` — le signal que
le pilote de run (voir plus bas) lit pour arrêter d'avancer et nommer le node
en faute, rapport de cascade à l'appui.
"""

from __future__ import annotations

import json
import shlex
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from grimoire.core.command_line import join_command
from grimoire.core.exceptions import GrimoireMissionError, GrimoireRuntimeError
from grimoire.costs import Cost, cap_reason
from grimoire.flows import pilot
from grimoire.flows.blueprint_loader import build_node_contracts, load_blueprint
from grimoire.flows.engine import FlowEngine, check_output_against_contract
from grimoire.flows.schemas import NodeContract, NodeExecutionResult, ResumeOutcome
from grimoire.missions.check_gate import UNAPPROVED, CheckGate, CheckSpec
from grimoire.missions.dispatch import DEFAULT_CALL_TIMEOUT_S, DispatchReport, run_dispatch
from grimoire.missions.launch_gate import LaunchHeldError, launch_refusal
from grimoire.missions.schemas import MissionTask, TaskCheck, TaskState
from grimoire.missions.service import TaskRefusedError, TaskService
from grimoire.missions.verifiability import Verifiability, classify
from grimoire.providers.registry import SUPPORTED_MODEL_TIERS

#: Une acceptance ``{"test": "..."}`` (issue #428) se traduit en une seule
#: invocation ``pytest`` de l'identifiant déclaré — même interpréteur que
#: celui qui fait tourner le kit, pour ne jamais dépendre d'un ``pytest`` du
#: PATH qui ne serait pas celui du projet.
_PYTEST_MODULE_INVOCATION = ("-m", "pytest")

__all__ = [
    "DEFAULT_DISPATCH_ACTOR",
    "DISPATCH_RESULTS_RELPATH",
    "DispatchExecutor",
    "FlowDispatchOutcome",
    "NodeDispatchOutcome",
    "node_dispatch_history",
    "resume_with_dispatch",
    "run_with_dispatch",
]

#: Où l'ouvrier délégué écrit sa sortie — un fichier par node, par run, jamais
#: partagé entre deux runs ni deux nodes : une relance ne peut pas lire la
#: sortie périmée d'une tentative précédente.
DISPATCH_RESULTS_RELPATH = Path("_grimoire-runtime-output/flows/dispatch-results")

DEFAULT_DISPATCH_ACTOR = "flow-dispatch"

#: Le chemin, dans la machine à états des tâches, pour amener une tâche
#: fraîchement créée (ou reprise depuis un état antérieur) jusqu'à ``running``
#: — seul état d'où ``run_dispatch`` peut faire transitionner un vert V1 vers
#: ``needs_verification`` (``_TASK_TRANSITIONS`` dans ``missions/ledger.py``).
_TO_RUNNING_PATH: dict[TaskState, tuple[TaskState, ...]] = {
    TaskState.PROPOSED: (TaskState.READY, TaskState.CLAIMED, TaskState.RUNNING),
    TaskState.READY: (TaskState.CLAIMED, TaskState.RUNNING),
    TaskState.CLAIMED: (TaskState.RUNNING,),
    TaskState.BLOCKED: (TaskState.READY, TaskState.CLAIMED, TaskState.RUNNING),
    TaskState.FAILED: (TaskState.READY, TaskState.CLAIMED, TaskState.RUNNING),
    TaskState.NEEDS_VERIFICATION: (TaskState.RUNNING,),
    TaskState.RUNNING: (),
}


def _task_id_for(run_id: str, node_id: str) -> str:
    return f"FLOW-{run_id}-{node_id}"


def _result_path(project_root: Path, run_id: str, node_id: str) -> Path:
    return project_root / DISPATCH_RESULTS_RELPATH / run_id / f"{node_id}.result.json"


def _verify_command(python: str, blueprint_path: Path, node_id: str, result_path: Path) -> str:
    """La commande ``--check`` : relit le même contrat, appelle la même fonction.

    ``python -m grimoire.flows.dispatch_executor --verify`` (voir ``main`` en
    bas de ce module) plutôt qu'une commande ``grimoire`` dédiée : le contrat
    de sortie n'a besoin de rien d'autre que ``check_output_against_contract``,
    déjà public sur ``grimoire.flows.engine`` — ajouter une commande CLI pour
    ce seul usage interne aurait exposé une surface que personne d'autre
    n'appelle jamais à la main.
    """
    return join_command(
        python, "-m", "grimoire.flows.dispatch_executor", "--verify", str(blueprint_path), node_id, str(result_path)
    )


def _acceptance_checks(
    contract: NodeContract,
) -> tuple[tuple[str, ...], tuple[int, ...], tuple[str | None, ...], tuple[float | None, ...]]:
    """Les commandes de l'acceptance structurée d'un node — vides si aucune (issue #428).

    Rend quatre tuples alignés par position, prêts pour les paramètres
    ``check_expect_exits``/``check_expect_stdout_contains``/``check_timeouts``
    de :func:`grimoire.missions.dispatch.run_dispatch`. C'est ici, jamais côté
    ``run_dispatch``, que le fossé signalé par l'issue se referme : sans ces
    commandes en plus du contrôle d'enveloppe (:func:`_verify_command`), le
    gate ne vérifiait jamais que le texte de l'acceptance ; avec elles, une
    enveloppe conforme ne suffit plus si la commande déclarée échoue.

    ``AcceptanceRun.cwd`` (différent de ``"."``) est replié dans la commande
    elle-même (``cd <cwd> && <commande>``) : ``_run_checks`` exécute tout en
    ``shell=True`` dans la racine du projet, sans notion de cwd par check.
    Une ``AcceptanceEvidence`` de genre ``"path_exists"`` devient un ``test -e``
    POSIX ; de genre ``"test"``, une invocation ``pytest`` de l'identifiant
    déclaré, avec le même interpréteur que celui qui exécute le kit.
    """
    cmds: list[str] = []
    expect_exits: list[int] = []
    expect_stdout: list[str | None] = []
    timeouts: list[float | None] = []
    for run in contract.acceptance_runs:
        raw = run.raw if run.cwd in (".", "") else f"cd {join_command(run.cwd)} && {run.raw}"
        cmds.append(raw)
        expect_exits.append(run.expect_exit)
        expect_stdout.append(run.expect_stdout_contains)
        timeouts.append(run.timeout_s)
    for evidence in contract.acceptance_evidence:
        if evidence.kind == "path_exists":
            if sys.platform == "win32":  # `test` n'existe pas sous cmd.exe
                probe = "import os, sys; sys.exit(0 if os.path.exists(sys.argv[1]) else 1)"
                cmds.append(join_command(sys.executable, "-c", probe, evidence.value))
            else:
                cmds.append(f"test -e {shlex.quote(evidence.value)}")
        else:  # "test" — le seul autre genre que blueprint_loader produit
            pytest_argv = (sys.executable, *_PYTEST_MODULE_INVOCATION, evidence.value)
            cmds.append(join_command(*pytest_argv))
        expect_exits.append(0)
        expect_stdout.append(None)
        timeouts.append(None)
    return tuple(cmds), tuple(expect_exits), tuple(expect_stdout), tuple(timeouts)


#: Une cascade retenue après avoir payé : ce que sa reprise doit savoir (:class:`_HeldCascade`). Vide : soldée.
_HELD_EVENT = "task.dispatch_held"


@dataclass(frozen=True, slots=True)
class _HeldCascade:
    """Ce qu'une cascade retenue laisse à sa reprise : les paliers déjà payés, leur coût, et celui où repartir."""

    tiers: tuple[str, ...] = ()
    next_tier: str | None = None
    cost: Cost = field(default_factory=Cost.none)

    @classmethod
    def read(cls, service: TaskService, task_id: str) -> _HeldCascade:
        """La dernière note, et ce qui a été payé depuis (une reprise tuée en route) ; vide sans retenue, ou soldée."""
        noted: Mapping[str, Any] = {}
        since: list[Mapping[str, Any]] = []
        for event in service.ledger.events_for(task_id):
            if event.event_type == _HELD_EVENT:
                noted, since = event.payload, []
            elif event.event_type == "task.dispatched":
                since.append(event.payload)
        tiers, tier = tuple(str(t) for t in noted.get("tiers") or ()), noted.get("next_tier")
        if not tiers:
            return cls()
        cost = Cost.from_parts(noted.get("cost_usd"), int(noted.get("unpriced_calls") or 0))
        return cls(tiers, tier if tier in SUPPORTED_MODEL_TIERS else None, cost).then(since)

    def then(self, paid: Sequence[Mapping[str, Any]]) -> _HeldCascade:
        """La même note, augmentée des tentatives *paid* : la reprise repart au-dessus du dernier palier refusé."""
        tiers = [str(a.get("tier")) for a in paid]
        red = [SUPPORTED_MODEL_TIERS.index(t) + 1 for t, a in zip(tiers, paid, strict=True)
               if a.get("verdict") == "red" and t in SUPPORTED_MODEL_TIERS]
        above = SUPPORTED_MODEL_TIERS[max(red) :][:1] if red else ()
        # Un appel sans prix qui n'a rien produit (forfait épuisé) n'est pas un coût inconnu : il n'a rien coûté.
        priced = [a.get("cost_usd") for a in paid if a.get("cost_usd") is not None or a.get("tokens") != 0]
        return _HeldCascade(
            (*self.tiers, *tiers), above[0] if above else self.next_tier, self.cost + Cost.total(map(Cost.coerce, priced))
        )

    def to_dict(self) -> dict[str, Any]:
        return {"next_tier": self.next_tier, "tiers": list(self.tiers), "cost_usd": self.cost.usd,
                "unpriced_calls": self.cost.unpriced_calls}


def _ensure_running(service: TaskService, task: MissionTask, *, actor: str) -> MissionTask:
    """Amène *task* jusqu'à ``running``, seul état d'où la cascade peut fermer un V1.

    Chemin vide (``CLOSED``/``CANCELLED``) : la tâche est terminale, rendue
    telle quelle — l'appelant traite ce cas comme un node qui revient à
    l'hôte, il ne sait rien retenter dessus. Une tâche que quelqu'un d'autre
    a prise entre-temps lui reste : la rejouer paierait un second agent dessus.
    """
    holder = task.claim.actor_id if task.claim is not None else actor
    if holder != actor and task.status in (TaskState.CLAIMED, TaskState.RUNNING, TaskState.NEEDS_VERIFICATION):
        raise GrimoireMissionError(
            f"{holder} l'a prise entre-temps. Pour la rendre au flow : `grimoire task move {task.id} --to blocked`"
        )
    path = _TO_RUNNING_PATH.get(task.status, ())
    current = task
    for target in path:
        move = (
            service.claim(current.id, actor)
            if target is TaskState.CLAIMED
            else service.transition(
                current.id, target, actor, reason="grimoire flow --executor dispatch : préparation de la cascade"
            )
        )
        current = move.task
    return current


@dataclass(frozen=True, slots=True)
class NodeDispatchOutcome:
    """Ce qu'un node a produit — la ligne que ``flow status`` affiche pour lui."""

    node_id: str
    task_id: str
    verifiability: str
    # "green" | "red" | "acceptance_unrunnable" | "cost_capped" | "refused_v2" |
    # "host_unavailable" — un node "composite" (issue #206) n'ajoute aucune
    # nouvelle valeur : "green"/"red"/"cost_capped" portent le même sens pour
    # le sous-flow entier que pour un dispatch simple.
    verdict: str
    needs_review: bool
    provider: str | None
    attempts: int
    escalations: int
    cost_usd: float | None
    uncertainties: tuple[dict[str, Any], ...]
    #: « executed » / « unrunnable » / « judged » (issue #428, point 4) —
    #: voir ``_acceptance_status`` pour la règle exacte. « composite »
    #: (issue #206) : ce node n'a exécuté aucune commande lui-même, son
    #: acceptance EST la complétion du sous-flow qu'il a lancé.
    acceptance_status: str = "judged"
    #: Posé quand un V0 sans acceptance structurée a été rétrogradé en V1
    #: (issue #428, suite) — ``None`` sinon (V0 structuré, V1 déclaré, V2).
    verifiability_warning: str | None = None
    #: Le ``run_id`` du sous-flow lancé par ce node (issue #206) — ``None``
    #: pour un node qui n'est pas ``kind: "composite"``. Sa propre preuve
    #: (par node) vit dans le Mission Ledger de CE run, pas dans celui du
    #: parent : ``grimoire flow status <child_run_id>`` la montre.
    child_run_id: str | None = None
    #: Appels de ce node sans prix (W1-01, issue #709) : ``cost_usd`` est alors
    #: un minimum (``lower_bound``) ou ``None`` (``unknown``), jamais un total.
    unpriced_calls: int = 0
    #: Pourquoi le node a été arrêté sur le plafond de coût (``cost_reached`` | ``cost_unknown``),
    #: ``None`` hors verdict ``cost_capped`` (W1-01, revue S3).
    cost_cap_reason: str | None = None
    #: Un plafond de coût est posé, la politique est ``stop`` et le node porte des appels sans prix :
    #: le plafond n'a PAS pu être évalué (un genre à frères continue malgré tout, revue S1), et le node
    #: le dit ici plutôt que de passer pour « sous le plafond » (W1-01, revue tour 3).
    cost_cap_unevaluated: bool = False

    @property
    def cost(self) -> Cost:
        return Cost.from_parts(self.cost_usd, self.unpriced_calls)

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "task_id": self.task_id,
            "verifiability": self.verifiability,
            "verdict": self.verdict,
            "needs_review": self.needs_review,
            "provider": self.provider,
            "attempts": self.attempts,
            "escalations": self.escalations,
            "cost_usd": self.cost_usd,
            "cost_status": self.cost.status,
            "unpriced_calls": self.unpriced_calls,
            "cost_cap_reason": self.cost_cap_reason,
            "cost_cap_unevaluated": self.cost_cap_unevaluated,
            "uncertainties": [dict(u) for u in self.uncertainties],
            "acceptance_status": self.acceptance_status,
            "verifiability_warning": self.verifiability_warning,
            "child_run_id": self.child_run_id,
        }


def _escalations(tiers: Sequence[str]) -> int:
    return sum(1 for i in range(1, len(tiers)) if tiers[i] != tiers[i - 1])


def _acceptance_status(report: DispatchReport, *, has_structured_acceptance: bool) -> str:
    """« executed » / « unrunnable » / « judged » pour le node entier (issue #428).

    ``report.unrunnable`` prime toujours. Sinon, un node dont le contrat
    porte au moins une :class:`~grimoire.flows.schemas.AcceptanceRun` ou
    :class:`~grimoire.flows.schemas.AcceptanceEvidence` a vu sa véritable
    acceptance tourner (verte ou rouge) : « executed ». Un node purement
    textuel — qu'il soit V0 sans commande déclarée ou V1 — n'a ni exécution
    mécanique ni juge réel aujourd'hui : « judged » est le mode conservateur
    qui ne prétend jamais à une exécution qui n'a pas eu lieu (voir le
    docstring de ``missions.dispatch._acceptance_status_for_verdict`` pour la
    même règle côté ledger). Documenté comme limite connue, pas une garde
    silencieuse : un vert V1 continue de marquer le node à relire
    (``needs_review``), inchangé par ce correctif.
    """
    if report.unrunnable is not None:
        return "unrunnable"
    return "executed" if has_structured_acceptance else "judged"


def _node_outcome_from_report(
    node_id: str,
    task_id: str,
    verifiability: Verifiability,
    report: DispatchReport,
    *,
    has_structured_acceptance: bool,
    verifiability_warning: str | None = None,
) -> NodeDispatchOutcome:
    last = report.attempts[-1] if report.attempts else None
    cost = report.cost
    if report.unrunnable is not None:
        verdict = "acceptance_unrunnable"
    elif report.cost_capped is not None:
        # Le pilote (issue #209) a arrêté l'escalade : distinct d'un "red"
        # ordinaire — la cascade n'a pas épuisé la chaîne, elle a renoncé
        # au palier suivant que le plafond de coût interdisait.
        verdict = "cost_capped"
    else:
        verdict = "green" if report.succeeded else "red"
    return NodeDispatchOutcome(
        node_id=node_id,
        task_id=task_id,
        verifiability=verifiability.value,
        verdict=verdict,
        needs_review=report.succeeded and verifiability is Verifiability.V1,
        provider=last.provider if last else None,
        attempts=len(report.attempts),
        escalations=_escalations([a.tier for a in report.attempts]),
        cost_usd=cost.usd,
        unpriced_calls=cost.unpriced_calls,
        cost_cap_reason=report.cost_cap_reason,
        uncertainties=tuple(u.to_dict() for u in report.uncertainties),
        acceptance_status=_acceptance_status(report, has_structured_acceptance=has_structured_acceptance),
        verifiability_warning=verifiability_warning,
    )


class DispatchExecutor:
    """Un ``NodeExecutor`` (voir ``flows.executor``) qui délègue à ``run_dispatch``.

    Une instance vit pour la durée d'un seul appel CLI (``flow run`` ou
    ``flow resume`` avec ``--executor dispatch``) : ``node_outcomes`` et
    ``last_result`` accumulent au fil des nodes traités dans cet appel, le
    pilote de run ci-dessous s'en sert pour composer le rapport final.
    """

    def __init__(
        self,
        *,
        project_root: Path,
        blueprint_path: Path,
        service: TaskService | None = None,
        max_tier: str | None = None,
        call_timeout: float = DEFAULT_CALL_TIMEOUT_S,
        actor: str = DEFAULT_DISPATCH_ACTOR,
        agent: str | None = None,
        engine: FlowEngine | None = None,
        extra_context: str = "",
    ) -> None:
        self._project_root = project_root
        self._blueprint_path = blueprint_path
        self._service = service or TaskService(project_root)
        self._max_tier = max_tier
        self._call_timeout = call_timeout
        self._actor = actor
        #: Texte ajouté à la description de chaque tâche que CETTE instance
        #: crée (issue #207) — le moyen par lequel un genre à plusieurs
        #: tentatives (``verify-panel``, ``judge``) transmet l'angle imposé
        #: d'une tentative à l'ouvrier qui l'exécute : une instance par
        #: tentative, chacune avec son propre ``extra_context``. Vide :
        #: comportement inchangé (aucun texte ajouté).
        self._extra_context = extra_context
        #: L'engine parent (issue #206) — nécessaire pour lancer le sous-flow
        #: d'un node ``kind: "composite"`` (:meth:`FlowEngine.child_engine`).
        #: ``None`` : comportement inchangé pour tout run sans node composite ;
        #: un node composite rencontré sans engine est un refus interne nommé
        #: (voir :meth:`_execute_composite`), jamais un crash.
        self._engine = engine
        #: Agent (issue #373) au nom duquel tous les nodes de ce run sont
        #: dispatchés — le run entier a un seul exécuteur, donc une seule
        #: identité d'agent ; son ``context`` déclaré s'ajoute au contrat de
        #: chaque node, rien de plus. ``None`` : comportement inchangé
        #: (aucun contexte d'agent ajouté).
        self._agent = agent
        #: Politique du pilote (issue #209) — chargée une fois pour tout le
        #: run, comme le reste de la configuration de cette instance.
        self._pilot_policy = pilot.load_pilot_policy(project_root)
        self.last_result: NodeExecutionResult | None = None
        self.node_outcomes: dict[str, NodeDispatchOutcome] = {}
        self.host_node: str | None = None
        self.host_reason: str | None = None
        self.blocked_node: str | None = None
        self.blocked_report: DispatchReport | None = None
        #: Plafond de coût du sous-flow que CETTE instance exécute (posé par ``genres._launch_child``) :
        #: vérifié avant de lancer un node, jamais sur la sortie d'un node déjà produit (revue S1).
        self.node_cost_cap: float | None = None
        #: ``cost_reached`` | ``cost_unknown`` quand ``node_cost_cap`` a refusé de lancer un node.
        self.cost_cap_stop: str | None = None

    def execute(self, contract: NodeContract, *, context_pack: dict[str, Any]) -> NodeExecutionResult:
        # Issues #206/#207 : un node de genre (composite, fanout, verify-panel,
        # loop-until-dry, judge, checkpoint, budget, replay-diff) ne passe
        # jamais par la cascade ordinaire ci-dessous — son "acceptance" est la
        # complétion d'un ou plusieurs sous-flows (ou, pour "checkpoint", une
        # décision d'hôte), pas le verdict d'une commande unique. Import
        # différé (pas en tête de module) : `grimoire.flows.genres` importe
        # `DispatchExecutor` depuis CE module ; un import en tête de fichier
        # ici formerait un cycle au chargement.
        from grimoire.flows import genres

        if self.node_cost_cap is not None and self.node_outcomes:
            why = cap_reason(
                Cost.total(o.cost for o in self.node_outcomes.values()),
                self.node_cost_cap,
                self._pilot_policy.on_unknown_cost,
                inclusive=False,
            )
            if why is not None:
                # Le node précédent est déjà vert et soumis : seul CE node-ci n'est pas lancé.
                self.cost_cap_stop = why
                stopped = NodeExecutionResult(
                    pending=False, output=None, extra={"cost_capped": why, "node_id": contract.node_id}
                )
                self.last_result = stopped
                return stopped

        genre_result = genres.execute_genre_node(self, contract, context_pack)
        if genre_result is not None:
            return genre_result
        return self._execute_plain(contract, context_pack)

    def _execute_plain(self, contract: NodeContract, context_pack: dict[str, Any]) -> NodeExecutionResult:
        """Le dispatch ordinaire — un node, une tâche, une cascade (#311/#323).

        Extrait tel quel de l'ancien corps de :meth:`execute` (issue #207) :
        les genres de node (``checkpoint``, ``judge``) le réutilisent pour
        leur propre phase de décision d'hôte, sur le même node, une seconde
        fois avec un ``extra_context`` différent — jamais une seconde
        implémentation de la cascade.
        """
        node_id = contract.node_id
        run_id = str(context_pack.get("run_id") or "no-run")
        blueprint_id = str(context_pack.get("blueprint_id") or "flow")
        mission_id = str(context_pack.get("mission_id") or f"MIS-flow-{blueprint_id}")
        task_id = _task_id_for(run_id, node_id)
        result_path = _result_path(self._project_root, run_id, node_id)
        result_path.parent.mkdir(parents=True, exist_ok=True)
        result_path.unlink(missing_ok=True)  # jamais de lecture d'une tentative précédente périmée

        task = self._find_or_create_task(
            mission_id=mission_id, task_id=task_id, contract=contract, result_path=result_path
        )
        verifiability = classify(task)
        # Un V0 sans acceptance exécutable est le fossé exact de l'issue #428 :
        # le texte seul aurait suffi à fermer le node sur la foi de l'ouvrier.
        # `contract.verifiability_warning` (posé au chargement du blueprint,
        # `blueprint_loader._verifiability_warning`) porte exactement ce
        # diagnostic quand et seulement quand ce cas se présente — la même
        # règle qu'ailleurs (« un faux V0 est pire qu'un faux V2 ») rétrograde
        # ce node en V1 : jamais fermé sur la seule enveloppe, toujours à
        # relire. Appliqué ici, avant `run_dispatch`, pour que le palier de
        # départ et la transition finale du ledger le voient aussi — pas
        # seulement le libellé affiché après coup.
        if verifiability is Verifiability.V0 and contract.verifiability_warning is not None:
            verifiability = Verifiability.V1

        if verifiability is Verifiability.V2:
            self.host_node = node_id
            self.host_reason = "classe de vérifiabilité V2 : aucun critère mécanique ni revue reconnue"
            result = NodeExecutionResult(pending=True, extra={"dispatch_refused": "v2", "node_id": node_id})
            self.last_result = result
            return result

        if held := launch_refusal(self._project_root, task_id=task_id):  # avant la réclamation : la tâche reste libre
            return self._held(node_id, task_id, held)

        try:
            task = _ensure_running(self._service, task, actor=self._actor)
        except (TaskRefusedError, GrimoireMissionError) as exc:
            self.host_node = node_id
            self.host_reason = f"tâche {task_id} non préparable pour la cascade : {exc}"
            result = NodeExecutionResult(pending=True, extra={"dispatch_refused": "not_runnable", "node_id": node_id})
            self.last_result = result
            return result

        if task.status is not TaskState.RUNNING:
            # Tâche terminale (closed/cancelled) retrouvée d'un run antérieur :
            # rien à retenter dessus, ce node revient à l'hôte.
            self.host_node = node_id
            self.host_reason = f"tâche {task_id} terminale ({task.status.value}) : ce node revient à l'hôte"
            result = NodeExecutionResult(pending=True, extra={"dispatch_refused": "terminal_task", "node_id": node_id})
            self.last_result = result
            return result

        # Le check d'enveloppe (conformité du fichier de sortie au contrat de
        # pins) ne suffit plus seul (issue #428) : l'acceptance structurée du
        # node — si le blueprint en déclare une — s'ajoute ici, exécutée par
        # le même gate, dans le même appel de cascade. Sans elle, un texte
        # d'acceptance conforme n'engageait jamais aucune commande réelle.
        acceptance_cmds, acceptance_expects, acceptance_stdout, acceptance_timeouts = _acceptance_checks(contract)
        envelope = _verify_command(sys.executable, self._blueprint_path, node_id, result_path)
        checks = (envelope, *acceptance_cmds)
        # W3-03 : en profil governed/production, une acceptance que personne n'a
        # approuvée (empreinte de la commande et de ce qu'elle doit rendre) ne
        # lance rien, et le fournisseur n'est pas appelé pour rien. Le contrôle
        # d'enveloppe est assemblé par le kit : il est de confiance. Modifier le
        # blueprint change l'empreinte, donc redemande l'approbation.
        gate = CheckGate(self._project_root, task_id, trusted=(envelope,))
        unapproved = gate.preflight(
            tuple(
                CheckSpec(c, e, n, t)
                for c, e, n, t in zip(acceptance_cmds, acceptance_expects, acceptance_stdout, acceptance_timeouts, strict=True)
            )
        )
        if unapproved:
            self.host_node = node_id
            self.host_reason = (
                f"{UNAPPROVED} : {len(unapproved)} commande(s) d'acceptance sans approbation, aucune lancée — "
                f"`grimoire task approve-check {task_id}` (ou `--cmd`) après les avoir lues : "
                + " ; ".join(f"{b.display} ({b.reason})" for b in unapproved)
            )
            result = NodeExecutionResult(
                pending=True, extra={"dispatch_refused": "unapproved_check", "node_id": node_id, "task_id": task_id}
            )
            self.last_result = result
            return result
        # Le pilote (issue #209) décide du palier de départ et du plafond de
        # coût avant cet appel — jamais après. `self._max_tier` (le
        # `--max-tier` explicite de la CLI) reste prioritaire sur le plafond
        # d'escalade de la politique : un opérateur qui le donne pour CE run
        # sait mieux que la politique par défaut du projet.
        pilot_decision = pilot.decide(verifiability, policy=self._pilot_policy)
        effective_max_tier = self._max_tier if self._max_tier is not None else pilot_decision.max_tier
        earlier = _HeldCascade.read(self._service, task_id)
        try:
            report = run_dispatch(
                self._service,
                task_id,
                checks=checks,
                check_expect_exits=(0, *acceptance_expects),
                check_expect_stdout_contains=(None, *acceptance_stdout),
                check_timeouts=(None, *acceptance_timeouts),
                acceptance_declared=contract.has_structured_acceptance,
                verifiability_override=verifiability,
                verifiability_warning=contract.verifiability_warning,
                start_tier=earlier.next_tier or pilot_decision.start_tier,
                max_tier=effective_max_tier,
                max_cost_usd=pilot_decision.max_cost_usd,
                cost_unknown_policy=pilot_decision.cost_unknown_policy,
                call_timeout=self._call_timeout,
                actor=self._actor,
                agent=self._agent,
                project_root=self._project_root,
                # Clé de série pour le pass^k (issue #442) : le node de blueprint,
                # pas `task_id` — `_task_id_for` l'encode avec `run_id`, qui change
                # à chaque rejeu du même blueprint. Sans ceci, deux runs du même
                # node compteraient comme deux séries à une seule observation
                # chacune, jamais comme une série rejouée.
                replay_key=f"{blueprint_id}:{node_id}",
                check_runner=gate.run,
                paid_before=earlier.cost,
            )
        except LaunchHeldError as exc:  # retenu en cours de cascade : le node attend, la tâche est rendue
            self._give_back(task_id, exc, earlier)
            return self._held(node_id, task_id, str(exc))
        outcome = _node_outcome_from_report(
            node_id,
            task_id,
            verifiability,
            report,
            has_structured_acceptance=contract.has_structured_acceptance,
            verifiability_warning=contract.verifiability_warning,
        )
        if earlier.tiers:  # le bilan d'un node repris compte aussi ce qu'il avait payé avant d'être retenu
            if any(a.verdict in ("green", "red") for a in report.attempts):  # sans verdict, la prochaine reprise repart d'ici
                self._service.ledger.append_event(_HELD_EVENT, task_id, "task", self._actor, _HeldCascade().to_dict())
            cost = earlier.cost + report.cost
            tiers = (*earlier.tiers, *(a.tier for a in report.attempts))
            outcome = replace(outcome, attempts=len(tiers), escalations=_escalations(tiers), cost_usd=cost.usd,
                              unpriced_calls=cost.unpriced_calls)
        self.node_outcomes[node_id] = outcome

        if not report.succeeded:
            self.blocked_node = node_id
            self.blocked_report = report
            result = NodeExecutionResult(pending=False, output=None, extra={"dispatch_report": report.to_dict()})
            self.last_result = result
            return result

        output: dict[str, Any] = {"pins": {}}
        if result_path.is_file():
            try:
                output = json.loads(result_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                output = {"pins": {}}
        result = NodeExecutionResult(pending=False, output=output, extra={"dispatch_report": report.to_dict()})
        self.last_result = result
        return result

    def _give_back(self, task_id: str, held: LaunchHeldError, earlier: _HeldCascade) -> None:
        """La cascade retenue note où reprendre, et rend la tâche (sinon son bail perdu devient une question).

        Une tâche qu'une personne a annulée ou reprise pendant l'appel reste comme elle l'a mise.
        """
        ledger = self._service.ledger
        if held.paid:
            note = earlier.then([a.to_dict() for a in held.paid])
            ledger.append_event(_HELD_EVENT, task_id, "task", self._actor, note.to_dict())
        task = self._service.require(task_id)
        if task.status is TaskState.RUNNING and task.claim is not None and task.claim.actor_id == self._actor:
            ledger.transition_task(task_id, TaskState.BLOCKED, actor_id=self._actor, reason=f"cascade retenue : {held}")

    def _held(self, node_id: str, task_id: str, reason: str) -> NodeExecutionResult:
        """Node retenu (pause, limite) : il revient à l'hôte avec la raison, et ``flow resume`` le rejoue."""
        self.host_node, self.host_reason = node_id, reason
        self.last_result = NodeExecutionResult(
            pending=True, extra={"dispatch_refused": "held", "reason": reason, "node_id": node_id, "task_id": task_id}
        )
        return self.last_result

    def _find_or_create_task(
        self, *, mission_id: str, task_id: str, contract: NodeContract, result_path: Path
    ) -> MissionTask:
        ledger = self._service.ledger
        existing = ledger.get_task(task_id)
        if existing is not None:
            return existing
        if ledger.get_mission(mission_id) is None:
            ledger.create_mission(f"Flow dispatch — {contract.node_id}", origin="flow-dispatch", mission_id=mission_id)
        pins_desc = (
            "\n".join(f"  - {p.pin_id} : {p.contract}" for p in contract.outputs)
            if contract.outputs
            else "  (aucune pin de sortie — un objet 'pins' vide suffit)"
        )
        description = (
            f"{contract.description or contract.label or contract.node_id}\n\n"
            f"Écris ta sortie dans le fichier {result_path} : un objet JSON "
            '{"pins": {"<id-pin>": {"contract": "<nom-du-contrat>"}}}, une entrée '
            f"par pin de sortie :\n{pins_desc}"
        )
        if self._extra_context:
            # Issue #207 : l'angle imposé d'une tentative de verify-panel/judge
            # — une instance de DispatchExecutor par tentative, chacune avec
            # son propre extra_context, jamais une chaîne globale au run.
            description = f"{description}\n\n{self._extra_context}"
        guardrails = tuple(f"Outil autorisé : {tool}" for tool in contract.tool_boundary)
        acceptance = contract.acceptance or (f"node {contract.node_id} : aucun critère d'acceptation déclaré",)
        # Les commandes structurées du node sont les commandes déclarées de la
        # tâche (issue #772) : sans elles, `classify` ne rendrait jamais V0.
        cmds, exits, needles, timeouts = _acceptance_checks(contract)
        return ledger.create_task(
            mission_id,
            contract.label or contract.node_id,
            acceptance=acceptance,
            description=description,
            guardrails=guardrails,
            task_id=task_id,
            checks=tuple(
                TaskCheck(cmd=c, expect_exit=e, expect_stdout_contains=n, timeout_s=t)
                for c, e, n, t in zip(cmds, exits, needles, timeouts, strict=True)
            ),
        )


@dataclass(frozen=True, slots=True)
class FlowDispatchOutcome:
    """Le rapport d'un ``flow run``/``flow resume --executor dispatch`` (#311).

    ``status`` vaut ``"finished"`` (tous les nodes verts, run terminé),
    ``"waiting_host"`` (V2, ou tâche non préparable — le node nommé revient à
    ``flow resume`` comme en mode interactif), ou ``"blocked"`` (chaîne
    épuisée sur ce node, ou sortie non conforme malgré un vert de cascade), ou ``"paused"`` (un ``hold`` a
    posé le run à la frontière de node, K11 : rien n'est perdu, la reprise suit ``orchestrate resume``).
    """

    run_id: str
    status: str
    node_id: str | None
    nodes: tuple[NodeDispatchOutcome, ...]
    faults: tuple[str, ...] = ()
    host_reason: str | None = None
    contract: NodeContract | None = None
    #: Ce que ``resume`` a complété d'une écriture interrompue par un crash
    #: (``ResumeOutcome.repaired``, cumulé sur tout l'appel) — jamais silencieux (W1-03b).
    repaired: tuple[str, ...] = ()

    @property
    def cost(self) -> Cost:
        return Cost.total(n.cost for n in self.nodes)

    @property
    def total_cost_usd(self) -> float | None:
        """Le coût connu du run — un minimum quand ``cost.status == "lower_bound"``, ``None`` si inconnu."""
        return self.cost.usd

    @property
    def escalations(self) -> int:
        return sum(n.escalations for n in self.nodes)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "status": self.status,
            "node_id": self.node_id,
            "nodes": [n.to_dict() for n in self.nodes],
            "faults": list(self.faults),
            "host_reason": self.host_reason,
            "total_cost_usd": self.total_cost_usd,
            "cost_status": self.cost.status,
            "unpriced_calls": self.cost.unpriced_calls,
            "escalations": self.escalations,
            "contract": self.contract.to_dict() if self.contract else None,
            "repaired": list(self.repaired),
        }


def _outcome(
    executor: DispatchExecutor,
    run_id: str,
    *,
    status: str,
    node_id: str | None,
    faults: tuple[str, ...] = (),
    contract: NodeContract | None = None,
    repaired: tuple[str, ...] = (),
) -> FlowDispatchOutcome:
    return FlowDispatchOutcome(
        run_id=run_id,
        status=status,
        node_id=node_id,
        nodes=tuple(executor.node_outcomes.values()),
        faults=faults,
        host_reason=executor.host_reason,
        contract=contract,
        repaired=repaired,
    )


def _drive(
    engine: FlowEngine, run_id: str, executor: DispatchExecutor, contract: NodeContract, result: NodeExecutionResult
) -> FlowDispatchOutcome:
    """Enchaîne les nodes tant que la cascade est verte — cœur du pilotage #311.

    ``engine.resume`` a déjà appelé ``executor.execute`` sur le node suivant
    avant de rendre la main ici (voir ``FlowEngine.resume``) : chaque tour de
    boucle ne fait qu'interpréter ``executor.last_result``, jamais un second
    appel à l'exécuteur.
    """
    repaired: tuple[str, ...] = ()
    while True:
        if result.pending:
            return _outcome(
                executor, run_id, status="waiting_host", node_id=contract.node_id, contract=contract, repaired=repaired
            )
        if result.output is None:
            return _outcome(
                executor, run_id, status="blocked", node_id=contract.node_id, contract=contract, repaired=repaired
            )
        outcome: ResumeOutcome = engine.resume(run_id, output=result.output, executor=executor, allow_replay=False)
        repaired = (*repaired, *outcome.repaired)
        if not outcome.ok:
            return _outcome(
                executor, run_id, status="blocked", node_id=outcome.node_id, faults=outcome.faults, repaired=repaired
            )
        if outcome.finished:
            return _outcome(executor, run_id, status="finished", node_id=outcome.node_id, repaired=repaired)
        if outcome.paused:
            # K11 : un hold a posé le run en PAUSED à la frontière ; le node suivant n'est ni présenté ni exécuté.
            return _outcome(
                executor, run_id, status="paused", node_id=outcome.node_id, faults=outcome.warnings, repaired=repaired
            )
        assert outcome.contract is not None  # non fini : le moteur a rouvert le node suivant
        contract = outcome.contract
        result = executor.last_result or NodeExecutionResult(pending=True)


def run_with_dispatch(
    engine: FlowEngine,
    blueprint_path: Path,
    *,
    project_root: Path,
    mission_id: str = "",
    task_id: str = "",
    max_tier: str | None = None,
    call_timeout: float = DEFAULT_CALL_TIMEOUT_S,
) -> FlowDispatchOutcome:
    """``flow run <blueprint> --executor dispatch`` : démarre puis enchaîne."""
    executor = DispatchExecutor(
        project_root=project_root,
        blueprint_path=blueprint_path,
        max_tier=max_tier,
        call_timeout=call_timeout,
        engine=engine,
    )
    wfi, contract = engine.run(blueprint_path, executor=executor, mission_id=mission_id, task_id=task_id)
    result = executor.last_result or NodeExecutionResult(pending=True)
    return _drive(engine, wfi.id, executor, contract, result)


def resume_with_dispatch(
    engine: FlowEngine,
    run_id: str,
    *,
    project_root: Path,
    max_tier: str | None = None,
    call_timeout: float = DEFAULT_CALL_TIMEOUT_S,
) -> FlowDispatchOutcome:
    """``flow resume <run-id> --executor dispatch`` : reprend le node courant.

    Sans ``--result`` : le node courant (rouvert par ``flow status`` — même
    node qu'un crash aurait laissé en CHECKPOINTED/BLOCKED) est retenté par la
    cascade, pas relu depuis un fichier que l'hôte n'a pas produit.
    """
    meta = engine.run_meta(run_id)
    status = engine.status(run_id, include_contract=True)
    if status.directive is not None and status.directive.kind == "blocked" and status.directive.reason == "paused":
        # K11 : un hold est en vigueur ; l'agent du node suivant ne se lance pas pour se faire refuser ensuite.
        raise GrimoireRuntimeError(
            f"run {run_id} : pause hold en vigueur, aucun agent lancé ; reprendre après `grimoire orchestrate resume`"
        )
    if status.contract is None:
        raise GrimoireRuntimeError(f"run {run_id} : rien à reprendre (status={status.status})")
    executor = DispatchExecutor(
        project_root=project_root,
        blueprint_path=engine.blueprint_file(run_id),
        max_tier=max_tier,
        call_timeout=call_timeout,
        engine=engine,
    )
    result = executor.execute(
        status.contract, context_pack={"run_id": run_id, "blueprint_id": meta.blueprint_id, "mission_id": ""}
    )
    return _drive(engine, run_id, executor, status.contract, result)


def node_dispatch_history(project_root: Path, run_id: str, node_ids: Sequence[str]) -> list[dict[str, Any]]:
    """Ce que ``flow status`` affiche par node — lu du ledger, pas d'une instance.

    Une :class:`DispatchExecutor` ne survit pas à l'appel CLI qui l'a créée ;
    ``flow status`` tourne dans un tout autre process, parfois bien après le
    dispatch. La seule source qui survit est le Mission Ledger : chaque
    tentative de ``run_dispatch`` y a laissé un événement ``task.dispatched``
    (voir ``missions/dispatch.py``), et l'état courant de la tâche dit si le
    node est passé « à relire » (``needs_verification``).
    """
    service = TaskService(project_root)
    rows: list[dict[str, Any]] = []
    for node_id in node_ids:
        task_id = _task_id_for(run_id, node_id)
        task = service.ledger.get_task(task_id)
        if task is None:
            continue
        events = [e for e in service.ledger.events_for(task_id) if e.event_type == "task.dispatched"]
        if not events:
            continue
        last = events[-1].payload
        node_cost = Cost.total(Cost.coerce(e.payload.get("cost_usd")) for e in events)
        rows.append(
            {
                "node_id": node_id,
                "task_id": task_id,
                "task_status": task.status.value,
                "needs_review": task.status is TaskState.NEEDS_VERIFICATION,
                "attempts": len(events),
                "provider": last.get("provider"),
                "tier": last.get("tier"),
                "verdict": last.get("verdict"),
                # Coût du node entier (toutes ses tentatives), pas de la seule dernière :
                # une tentative muette rend le total ``lower_bound``/``unknown`` (W1-01).
                "cost_usd": node_cost.usd,
                "cost_status": node_cost.status,
                "unpriced_calls": node_cost.unpriced_calls,
                "uncertainties": last.get("uncertainties", []),
                # « executed »/« unrunnable »/« judged » (issue #428) — absent
                # (``None``) sur un événement écrit avant ce correctif.
                "acceptance_status": last.get("acceptance_status"),
                "checks": last.get("checks", []),
                "verifiability_warning": last.get("verifiability_warning"),
            }
        )
    return rows


def _cli_verify(argv: list[str]) -> int:
    blueprint_path, node_id, result_path = Path(argv[0]), argv[1], Path(argv[2])
    contracts = build_node_contracts(load_blueprint(blueprint_path))
    contract = contracts.get(node_id)
    if contract is None:
        print(f"node introuvable dans le blueprint : {node_id}", file=sys.stderr)
        return 1
    try:
        output = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"{result_path} illisible : {exc}", file=sys.stderr)
        return 1
    faults = check_output_against_contract(contract, output)
    for fault in faults:
        print(fault, file=sys.stderr)
    return 0 if not faults else 1


def main(argv: list[str] | None = None) -> int:
    """Point d'entrée ``python -m grimoire.flows.dispatch_executor --verify ...``.

    Le seul appelant est la commande ``--check`` que :func:`_verify_command`
    construit — jamais un humain au clavier. C'est pourquoi ce n'est pas une
    commande ``grimoire`` : elle n'a rien à offrir hors de ce contexte précis.
    """
    args = argv if argv is not None else sys.argv[1:]
    if len(args) == 4 and args[0] == "--verify":
        return _cli_verify(args[1:])
    print(
        "usage : python -m grimoire.flows.dispatch_executor --verify <blueprint> <node_id> <result_path>",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
