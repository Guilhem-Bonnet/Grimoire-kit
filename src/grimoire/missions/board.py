"""Projection du Mission Ledger vers le task board du standard (ADR-005).

Le ledger est la source de vérité ; ``_grimoire/standard/task-board.yaml`` en est
une **projection exportée**. Ce module porte la conversion, et il est le seul
endroit où elle est écrite : toute surface qui a besoin de traduire un état passe
par ici.

La projection est délibérément à sens unique. La fonction inverse
(:func:`task_state_of`) existe pour **importer** un board écrit à la main dans un
ledger — une migration ponctuelle — et elle est lossy par construction : neuf
états ledger se projettent sur huit états board, donc l'aller-retour ne restitue
pas l'état de départ, seulement une classe d'équivalence.

Le tableau voyage avec git, le ledger non : il porte donc aussi les cartes d'autres
postes. Elles n'entrent pas dans ce ledger et n'en sortent pas effacées :
:func:`write_projection` les rend telles qu'elles sont arrivées.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from grimoire.core.exceptions import GrimoireMissionError
from grimoire.core.fsio import atomic_write, locked
from grimoire.missions.schemas import DependencyKind, RiskProfile, TaskState
from grimoire.missions.verifiability import as_dict as verifiability_as_dict
from grimoire.missions.waiting import attention_rank

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable

    from grimoire.missions.ledger import MissionLedger
    from grimoire.missions.schemas import MissionTask

__all__ = [
    "BOARD_LIFECYCLE",
    "BOARD_WORDS",
    "PRIORITIES",
    "blockers_of",
    "board_card_ids",
    "board_status_of",
    "build_board",
    "priority_of",
    "priority_rank",
    "shared_cards",
    "state_word",
    "task_state_of",
    "write_board",
    "write_board_bytes",
    "write_projection",
]

# Ordre normatif du cycle de vie, tel que le vérificateur du standard l'attend.
BOARD_LIFECYCLE: tuple[str, ...] = (
    "proposed",
    "ready",
    "in_progress",
    "blocked",
    "review",
    "accepted",
    "released",
    "archived",
)

# Ledger → board. Total : tout état du ledger a une colonne.
_TO_BOARD: dict[TaskState, str] = {
    TaskState.PROPOSED: "proposed",
    TaskState.READY: "ready",
    # Réclamée mais pas encore démarrée : du point de vue du tableau, le travail
    # a commencé — quelqu'un s'est engagé et la carte n'est plus disponible.
    TaskState.CLAIMED: "in_progress",
    TaskState.RUNNING: "in_progress",
    TaskState.BLOCKED: "blocked",
    TaskState.NEEDS_VERIFICATION: "review",
    # Le board n'a pas de colonne d'échec. « Bloqué » est l'endroit honnête : la
    # tâche n'avance plus et demande une remédiation explicite.
    TaskState.FAILED: "blocked",
    # Le ledger ne modélise pas le cycle de publication : une tâche close est
    # acceptée, elle ne devient « publiée » que par une décision de release.
    TaskState.CLOSED: "accepted",
    TaskState.CANCELLED: "archived",
    # État écrit par une version plus récente : la tâche est figée et n'avance
    # plus ici ; « bloqué » est la colonne la plus proche, la valeur brute
    # restant dans le ledger.
    TaskState.UNKNOWN: "blocked",
    # Une attente nommée (K6) : la tâche n'avance pas tant qu'on n'a pas réglé ce qu'elle
    # attend. Le board du standard n'a que huit colonnes ; « bloqué » est la plus proche,
    # et la carte dit pourquoi (``_blockers``). C'est aussi ce qui la garde hors de
    # « en cours » : une tâche garée n'est plus celle que la session doit clore.
    TaskState.WAITING: "blocked",
}

# Board → ledger, pour l'import d'un board existant. Les fusions ci-dessus sont
# irréversibles : on retient l'état le plus prudent de chaque classe.
_FROM_BOARD: dict[str, TaskState] = {
    "proposed": TaskState.PROPOSED,
    "ready": TaskState.READY,
    "in_progress": TaskState.RUNNING,
    "blocked": TaskState.BLOCKED,
    "review": TaskState.NEEDS_VERIFICATION,
    "accepted": TaskState.CLOSED,
    # Une carte publiée est close côté ledger : la publication est un fait de
    # release, pas un état de travail.
    "released": TaskState.CLOSED,
    "archived": TaskState.CANCELLED,
}

_PRIORITY_BY_RISK: dict[RiskProfile, str] = {
    RiskProfile.LIGHT: "low",
    RiskProfile.STANDARD: "medium",
    RiskProfile.STRICT: "high",
    RiskProfile.SECURITY_CRITICAL: "high",
    RiskProfile.RELEASE: "high",
}

#: L'échelle de priorité reconnue, de la moins pressante à la plus pressante
#: (issue #638, lot B). Les trois valeurs que `_PRIORITY_BY_RISK` dérivait déjà,
#: plus ``critical`` pour ce qu'un humain veut voir passer devant tout le reste.
#: Une valeur hors de cette échelle est refusée par ``TaskService.prioritize``.
PRIORITIES: tuple[str, ...] = ("low", "medium", "high", "critical")


def priority_of(task: MissionTask) -> str:
    """La priorité effective d'une tâche : déclarée, sinon dérivée du ``risk_profile``."""
    return task.priority or _PRIORITY_BY_RISK.get(task.risk_profile, "medium")


def priority_rank(priority: str) -> int:
    """Rang de tri d'une priorité — plus grand = plus pressant ; inconnue = la plus basse."""
    return PRIORITIES.index(priority) if priority in PRIORITIES else -1


def board_status_of(state: TaskState) -> str:
    """Colonne du board pour un état du ledger."""
    return _TO_BOARD[state]


#: Le mot de chaque colonne : le même que dans le cockpit (``COLUMN_LABEL``, ``travail-logic.js``).
BOARD_WORDS: dict[str, str] = {
    "proposed": "proposée", "ready": "prête", "in_progress": "en cours", "blocked": "bloquée",
    "review": "à vérifier", "accepted": "acceptée", "released": "publiée", "archived": "annulée",
}


def state_word(task: MissionTask) -> str:
    """L'état d'une tâche en un mot ; un état que cette version ne connaît pas garde sa valeur brute."""
    return task.status_label if task.status is TaskState.UNKNOWN else BOARD_WORDS[board_status_of(task.status)]


def task_state_of(status: str) -> TaskState:
    """État ledger pour une colonne du board — import seulement, et lossy.

    Lève :class:`ValueError` sur une colonne inconnue : mieux vaut refuser un
    board hors norme que de deviner un état de travail.
    """
    try:
        return _FROM_BOARD[status]
    except KeyError:
        msg = f"Statut de board inconnu : {status!r}. Attendus : {', '.join(BOARD_LIFECYCLE)}."
        raise ValueError(msg) from None


def _waiting_reason(task: MissionTask) -> str:
    """Le motif de blocage d'une tâche en attente : la raison, et la question quand c'est un humain."""
    waiting = task.waiting
    if waiting is None:
        return "en attente"
    if waiting.question is not None:
        return f"en attente d'une décision humaine : {waiting.question.text}"
    until = f" jusqu'à {waiting.until}" if waiting.until else ""
    return f"en attente ({waiting.reason}){until}"


def _blockers(task: MissionTask, closed: frozenset[str] = frozenset()) -> list[dict[str, str]]:
    """Blocages déclarés — le vérificateur exige un motif sur toute carte bloquée.

    Une dépendance ``blocks`` déjà close ne bloque plus rien (W5-01 : les liens
    sont désormais rejoués, une carte ne garde pas un blocage levé).
    """
    out = [
        {"reason": f"dépend de {dep.target}", "target": dep.target}
        for dep in task.dependencies
        if dep.kind is DependencyKind.BLOCKS and dep.target not in closed
    ]
    if not out and task.status is TaskState.FAILED:
        out.append({"reason": "échec de la tâche, remédiation requise", "target": task.id})
    if not out and task.status is TaskState.BLOCKED:
        out.append({"reason": "blocage déclaré sans dépendance nommée", "target": task.id})
    if not out and task.status is TaskState.WAITING:
        out.append({"reason": _waiting_reason(task), "target": task.id})
    if not out and task.status is TaskState.UNKNOWN:
        # Le board range l'état inconnu en « blocked » : sans motif, le
        # vérificateur rejette la carte (board.blocker_reason_missing) et chaque
        # geste du service qui projette le board échoue.
        raw = task.raw_status or "?"
        out.append({"reason": f"état inconnu de cette version ({raw}) : mettre grimoire à jour", "target": task.id})
    return out


def blockers_of(task: MissionTask, closed: frozenset[str] = frozenset()) -> list[dict[str, str]]:
    """Les blocages d'une carte, tels que la projection du board les écrit (motif et cible)."""
    return _blockers(task, closed)


def _task_entry(task: MissionTask, closed: frozenset[str] = frozenset()) -> dict[str, Any]:
    status = board_status_of(task.status)
    owner = task.owner or (task.claim.actor_id if task.claim else "")
    entry: dict[str, Any] = {
        "task_id": task.id,
        "title": task.title,
        "status": status,
        # `task.priority` porte une priorité de board importée telle quelle
        # (ADR-007) ; une tâche créée directement dans le ledger n'en a pas et
        # retombe sur la dérivation historique depuis `risk_profile`.
        "priority": priority_of(task),
        "owner": owner,
        # Même logique pour les rôles : des rôles de board importés priment sur
        # la dérivation à une seule valeur depuis `type`.
        "agent_roles": list(task.agent_roles) if task.agent_roles else [task.type.value],
        "acceptance_criteria": list(task.acceptance),
        "verifiability": verifiability_as_dict(task),
        "blockers": _blockers(task, closed),
        # Chemins conventionnels du standard, indexés par task_id.
        "context_bundle_ref": f"_grimoire-output/context/{task.id}/context-bundle.yaml",
        "decision_trace_ref": f"_grimoire-output/decisions/{task.id}/decision-trace.yaml",
        "evidence_pack_ref": f"_grimoire-output/evidence/{task.id}/evidence-pack.md",
    }
    # Ce que le YAML ignorait et que le ledger sait : de quoi la carte parle.
    if task.description:
        entry["description"] = task.description
    if task.guardrails:
        entry["guardrails"] = list(task.guardrails)
    if task.expected_evidence:
        entry["expected_evidence"] = list(task.expected_evidence)
    if task.surface:
        entry["surface"] = task.surface
    if task.finition:
        entry["finition"] = task.finition
    # Consignes de l'orchestrateur (issue #638) : le board ne porte que le
    # compte de ce qui n'a pas encore été lu — le texte reste au ledger, que
    # `task show` et l'espace Exécuter lisent directement.
    if task.directives:
        entry["directives_pending"] = len(task.pending_directives)
        entry["directives_unacknowledged"] = len(task.unacknowledged_directives)
    # Une référence de remédiation explicite (ADR-007) prime toujours ; à
    # défaut, une carte bloquée en reçoit une par convention.
    if task.remediation_ref:
        entry["remediation_ref"] = task.remediation_ref
    elif status == "blocked":
        entry["remediation_ref"] = "_grimoire/standard/remediation-plan.yaml"
    # Ce que ce schéma ne modélise pas encore (ADR-007) : reporté tel quel,
    # sans jamais écraser une clé déjà posée ci-dessus par la projection.
    for key, value in task.extra.items():
        entry.setdefault(key, value)
    return entry


def build_board(
    ledger: MissionLedger,
    *,
    project: str = "",
    mission_id: str | None = None,
    others: Iterable[dict[str, Any]] = (),
) -> dict[str, Any]:
    """Construit la projection board complète depuis le ledger.

    Le résultat est destiné à ``_grimoire/standard/task-board.yaml`` et satisfait
    le vérificateur du standard : cycle de vie normatif, clés requises sur chaque
    carte, motif de blocage sur toute carte bloquée. *others* : les cartes d'autres
    postes (:func:`shared_cards`), rangées à leur place sans être modifiées.
    """
    # Ce qui attend la décision d'un humain passe en tête (K6) ; puis, dans chaque colonne, la plus
    # pressante d'abord (issue #638) ; à priorité égale, l'identifiant garde l'ordre stable qu'un diff attend.
    all_tasks = ledger.list_tasks()
    closed = frozenset(t.id for t in all_tasks if t.status is TaskState.CLOSED)
    rows = [
        (attention_rank(t), _task_entry(t, closed)) for t in all_tasks if mission_id is None or t.mission_id == mission_id
    ]
    rows += [(attention_rank(None), card) for card in others]
    rows.sort(key=lambda row: (row[0], *_card_order(row[1])))
    return {
        "$schema": "grimoire-agentic-standard-task-board/v1",
        "metadata": {
            "project": project,
            "generated_by": "grimoire task board export",
            "purpose": "Projection du Mission Ledger (ADR-005) — ne pas éditer à la main.",
            "source": "mission-ledger",
        },
        "states": list(BOARD_LIFECYCLE),
        "transitions": _TRANSITIONS,
        "tasks": [card for _, card in rows],
    }


def _card_order(card: dict[str, Any]) -> tuple[int, int, str]:
    """La place d'une carte : sa colonne, la plus pressante d'abord, puis son identifiant. La même sur chaque poste."""
    status = str(card.get("status", ""))
    column = BOARD_LIFECYCLE.index(status) if status in BOARD_LIFECYCLE else len(BOARD_LIFECYCLE)
    return column, -priority_rank(str(card.get("priority", ""))), str(card["task_id"])


# Portes du cycle de vie — inchangées : c'est la promesse du standard, pas une
# conséquence du ledger.
_TRANSITIONS: dict[str, dict[str, list[str]]] = {
    "proposed_to_ready": {"requires": ["acceptance_criteria", "owner_or_agent_role"]},
    "ready_to_in_progress": {"requires": ["context_bundle", "provider_policy"]},
    "in_progress_to_review": {"requires": ["evidence_pack", "decision_trace"]},
    "review_to_accepted": {"requires": ["review_gate", "evidence_gate"]},
    "accepted_to_released": {"requires": ["compliance_score", "release_authorization"]},
    "any_to_blocked": {"requires": ["blocker_reason", "remediation_plan"]},
}


def write_board_bytes(dest: Path, payload: str | bytes) -> None:
    """Remplace le board par *payload* : verrou d'écriture, puis ``atomic_write``.

    Le seul geste disque du board. Un lecteur concurrent (tick d'orchestration,
    hook, cockpit) voit l'ancienne projection ou la nouvelle, jamais un fichier
    tronqué — c'était le défaut : ``Path.write_text`` tronque avant d'écrire, et
    sur un board de plus de treize mille lignes la fenêtre dure.

    Le verrou sérialise deux écrivains ; il ne les fait pas converger, et c'est
    voulu : le board est une projection idempotente du ledger, la prochaine
    écriture le recompose en entier depuis la source. Le verrou du ledger, lui,
    reste ce qui empêche deux gestes de se perdre une mise à jour.
    """
    with locked(dest):
        atomic_write(dest, payload)


def write_board(dest: Path, board: dict[str, Any]) -> None:
    """Écrit une projection là où on la demande, en YAML lisible.

    Seul point d'écriture du board : ``task board export`` et chaque transition
    du :class:`~grimoire.missions.service.TaskService` passent par ici.
    """
    import io

    from ruamel.yaml import YAML

    yaml = YAML()
    yaml.default_flow_style = False
    yaml.width = 120
    stream = io.StringIO()
    yaml.dump(board, stream)
    write_board_bytes(dest, stream.getvalue())


# ── Un tableau que plusieurs postes écrivent ─────────────────────────────────

#: L'identifiant de chaque carte, lu sans analyser le YAML : rapide, et visible même dans un conflit git.
_CARD_ID = re.compile(r"""^[ \t]*(?:-[ \t]+)?task_id:[ \t]*["']?([^"'\s]+)""", re.MULTILINE)
#: Un passage en conflit git : ce qu'il y a ici, l'ancêtre commun s'il est montré, ce qui arrive.
_CONFLICT = re.compile(
    r"^<{7}[^\n]*\n(.*?)(?:^\|{7}[^\n]*\n.*?)?^={7}\n(.*?)^>{7}[^\n]*(?:\n|\Z)", re.MULTILINE | re.DOTALL
)


def _read(dest: Path) -> str:
    try:
        return dest.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def board_card_ids(dest: Path) -> frozenset[str]:
    """Les identifiants des cartes du tableau *dest*, celles d'autres postes comprises ; vide s'il n'existe pas."""
    return frozenset(_CARD_ID.findall(_read(dest)))


def shared_cards(dest: Path, known: Collection[str]) -> list[dict[str, Any]]:
    """Les cartes du tableau *dest* absentes de *known* : celles d'un autre poste, arrivées par git.

    D'un tableau en conflit git, les cartes des deux côtés. Lève :class:`GrimoireMissionError` quand un tableau qui
    en porte ne se lit pas : le récrire les effacerait.
    """
    from ruamel.yaml import YAML
    from ruamel.yaml.error import YAMLError

    text = _read(dest)
    if set(_CARD_ID.findall(text)) <= set(known):
        return []
    cards: dict[str, dict[str, Any]] = {}
    for side in dict.fromkeys((_CONFLICT.sub(r"\1", text), _CONFLICT.sub(r"\2", text))):
        try:
            board = YAML(typ="safe").load(side)
        except (YAMLError, ValueError) as exc:
            raise GrimoireMissionError(f"{dest} ne se lit pas, et porte des tâches d'un autre poste : {exc}") from exc
        for card in (board.get("tasks") if isinstance(board, dict) else None) or ():
            if isinstance(card, dict) and card.get("task_id") and str(card["task_id"]) not in known:
                cards[str(card["task_id"])] = card
    return list(cards.values())


def write_projection(ledger: MissionLedger, dest: Path, *, project: str) -> None:
    """Récrit le tableau *dest* depuis *ledger*, en gardant les cartes que *ledger* ne connaît pas."""
    others = shared_cards(dest, {task.id for task in ledger.list_tasks()})
    write_board(dest, build_board(ledger, project=project, others=others))
