"""Le contrôle avant tout appel de modèle que Grimoire lance (#1532) : la pause et la limite du jour retiennent tout.

:func:`launch_refusal` est posée au plus près de chaque appel : worker, relecteur, arbitre, orchestrateur, reprise,
``task dispatch``, ``flow run --executor dispatch``, ``digest`` et les sondes d'hôte. Elle refuse, dans cet ordre :
lancements bloqués (machine, projet ou tâche), disjoncteur ouvert, limite du jour atteinte (ou consommation inconnue
sous ``on_unknown: refuse``), règle d'usage. Tout ce qui ne se lit pas refuse. Aucune option ne passe outre.

:func:`day_use` est le seul calcul de la consommation du jour : la page « Dépenses » et le contrôle la partagent. Le
ledger (écrit par le tick) et les journaux des sessions lancées par Grimoire, sous-agents compris, sont lus ensemble ;
pour chaque session le plus grand des deux comptes fait foi.

La limite protège contre l'oubli et l'accident, pas contre un agent qui falsifierait ses propres journaux.

Les conversations de la personne, l'assistant du cockpit et les gestes de l'Atelier ne passent pas par ici.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from grimoire.core.exceptions import GrimoireError
from grimoire.missions import admission
from grimoire.missions.breaker import read_breaker
from grimoire.missions.liveness import DEFAULT_ACTIVE_WINDOW
from grimoire.missions.pause import home_root, read_pause
from grimoire.missions.quota_usage import kit_call_refusal
from grimoire.missions.schemas import LedgerEvent, MissionTask
from grimoire.missions.service import TaskService
from grimoire.missions.usage_rules import SESSION_EVENTS, UNREAD_HOSTS, launch_session_key

__all__ = ["Journals", "LaunchHeldError", "day_use", "find_journals", "launch_refusal", "limit_state", "uncounted_refusal",
           "uncounted_tool"]

_LIFT = " Pour lever : une personne le fait dans le cockpit, avec la clé de contrôle."


class LaunchHeldError(GrimoireError):
    """Un appel de modèle retenu avant de partir : ni un échec, ni une tentative.

    ``paid`` : les tentatives déjà faites (et payées) d'une cascade retenue en cours de route.
    """

    def __init__(self, reason: str, paid: tuple[Any, ...] = ()) -> None:
        super().__init__(reason)
        self.paid = paid


@dataclass(slots=True)
class Journals:
    """Les journaux d'un projet : ``(session d'origine, chemin)``, et ce qui ne se parcourt pas (droit, lien).

    ``closed`` : par session, ou par dossier de projet, le dossier à rouvrir. Sa date ne dit rien : un journal déjà là
    peut grossir sans la changer.
    """

    journals: list[tuple[str, Path]] = field(default_factory=list)
    closed: dict[str, Path] = field(default_factory=dict)


def _entries(folder: Path) -> list[os.DirEntry[str]] | None:
    """Le contenu de *folder*, trié (vide s'il n'existe pas) ; ``None`` : il existe, mais il est fermé en lecture."""
    try:
        with os.scandir(folder) as scan:
            return sorted(scan, key=lambda entry: entry.name)
    except FileNotFoundError:
        return []
    except OSError:
        return None


def _children(session: os.DirEntry[str]) -> tuple[list[os.DirEntry[str]], Path | None]:
    """Les journaux des sous-agents d'une session, et le dossier qui les cache : fermé, ou un lien (jamais parcouru)."""
    own = Path(session.path)
    subagents = own / "subagents"
    entries: list[os.DirEntry[str]] | None = None
    with contextlib.suppress(OSError):
        if session.is_symlink() or subagents.is_symlink():
            entries = None if subagents.is_dir() else []
        else:
            entries = _entries(subagents) if session.is_dir() else []
    if entries is not None:
        return entries, None
    return [], own if session.is_symlink() or not os.access(own, os.X_OK) else subagents


def _recent(entry: os.DirEntry[str], cutoff: float) -> bool:
    try:
        return entry.stat(follow_symlinks=False).st_mtime >= cutoff
    except OSError:
        return True  # illisible : le lecteur le dira


def find_journals(directories: list[Path], cutoff: float) -> Journals:
    """Les journaux modifiés depuis *cutoff*. Les dossiers de sous-agents sont tous regardés : un parent peut être
    immobile depuis la veille pendant que ses sous-agents travaillent."""
    found = Journals()
    for directory in directories:
        entries = _entries(directory)
        if entries is None:
            found.closed[str(directory)] = directory
        for entry in entries or ():
            if entry.name.endswith(".jsonl"):
                if _recent(entry, cutoff):
                    found.journals.append((entry.name.removesuffix(".jsonl"), Path(entry.path)))
                continue
            children, closed = _children(entry)
            if closed is not None:
                found.closed[entry.name] = closed
            for child in children:
                if child.name.startswith("agent-") and child.name.endswith(".jsonl") and _recent(child, cutoff):
                    found.journals.append((entry.name, Path(child.path)))
    return found


def _live_sessions(home: Path, launches: dict[str, LedgerEvent], now: datetime) -> tuple[dict[str, int | None], str]:
    """Les jetons du jour lus dans les journaux des sessions de *launches* (``None`` : journal illisible), et le premier
    de leurs dossiers qui ne se parcourt pas (``""`` : aucun).

    *launches* : par session, son événement de lancement.
    """
    # Import tardif : la lecture des journaux vit avec le cockpit, qui importe lui-même ``missions``.
    from grimoire.tools import workspace_fleet_live as fleet
    from grimoire.tools.workspace_work import claude_projects_dir

    moment = now.astimezone(UTC)
    start = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    base = claude_projects_dir()
    listing = [entry for entry in base.iterdir() if entry.is_dir()] if base.exists() else []
    # Comme le tick (``quota_usage``) : le dossier de journaux se déduit aussi du ``cwd`` de chaque lancement.
    places = {
        key: base / re.sub(r"[^A-Za-z0-9]", "-", str(Path(str(launch.payload.get("cwd") or home)).resolve()))
        for key, launch in launches.items()
    }
    cutoff = min(start, moment - DEFAULT_ACTIVE_WINDOW).timestamp()
    found = find_journals(
        list(dict.fromkeys((*fleet._project_dirs(base, fleet._roots(home, None)[0], listing), *places.values()))), cutoff
    )
    seen: dict[str, int | None] = {}

    def key_of(session: str) -> str:
        if session in launches:
            return session
        digest = hashlib.sha256(session.encode("utf-8")).hexdigest()
        return digest if digest in launches else ""

    for session, path in found.journals:
        if not (key := key_of(session)):
            continue
        journal = fleet.read_day_journal(path, moment.date().isoformat())
        if journal.unreadable or seen.get(key, 0) is None:
            seen[key] = None
            continue
        used = sum(u.input + u.output + u.cache_read + u.cache_write for u in journal.usage.values())
        seen[key] = (seen.get(key) or 0) + used
    closed = ""
    for name, folder in found.closed.items():  # consommation inconnue, jusqu'à ce qu'une personne rende l'accès
        for key in (key_of(name), *(key for key, place in places.items() if str(place) == name)):
            if key:
                seen[key], closed = None, closed or str(folder)
    return seen, closed


def day_use(root: Path, now: datetime) -> admission.TokenUse:
    """La consommation du jour (UTC) du projet de *root*, à jour au moment de l'appel. Lève si elle ne se lit pas."""
    home = home_root(root)
    service = TaskService(home)
    events = service.ledger.list_events() if service.has_ledger else []
    launches = {launch_session_key(event)[0]: event for event in events if event.event_type in SESSION_EVENTS}
    live, closed = _live_sessions(home, launches, now) if launches else ({}, "")
    return replace(admission._consumed_today(events, now, live), closed=closed)


def _reset_when(now: datetime) -> str:
    """« à 19 h » ou « demain à 19 h » : quand la journée (UTC) repart de zéro, à l'heure de cette machine."""
    local = datetime.combine(now.astimezone(UTC).date() + timedelta(days=1), datetime.min.time(), UTC).astimezone()
    hour = f"à {local.hour} h" + (f" {local.minute:02d}" if local.minute else "")
    return hour if local.date() == now.astimezone().date() else f"demain {hour}"


def reached_message(tokens_per_day: int, now: datetime) -> str:
    """Ce qui retient, jusqu'à quand, et le geste qui débloque : la même phrase au terminal et sur la page."""
    return (
        f"Limite du jour atteinte ({f'{tokens_per_day:,}'.replace(',', ' ')} jetons). Elle repart de zéro "
        f"{_reset_when(now)}, heure de cette machine. Pour continuer avant : relève-la dans le cockpit, page Dépenses."
    )


def unknown_message(now: datetime, closed: str = "") -> str:
    """*closed* : le dossier que Grimoire ne peut pas lire. Demain n'y changerait rien : le geste est de le rouvrir."""
    if closed:
        return (
            f"Grimoire ne peut pas lire {closed} (dossier fermé, ou lien, qu'il ne suit jamais) : la consommation du jour est "
            "inconnue, et la limite du jour retient les lancements. Rends-lui l'accès, ou retire la limite dans le cockpit, "
            "page Dépenses."
        )
    return (
        "Consommation du jour inconnue : la limite du jour retient les lancements. Elle repart de zéro "
        f"{_reset_when(now)}, heure de cette machine. Pour continuer avant : retire la limite dans le cockpit, page Dépenses."
    )


def limit_state(capacity: admission.Capacity, used: admission.TokenUse) -> tuple[bool, bool]:
    """``(limite atteinte, retenu parce que la consommation est inconnue)`` : la lecture de la page et du contrôle."""
    if capacity.unlimited:
        return False, False
    reached = used.tokens is not None and used.tokens >= int(capacity.tokens_per_day)
    partial = used.tokens is None or used.status in ("unknown", "partial")
    return reached, not reached and partial and capacity.on_unknown == admission.ON_UNKNOWN_REFUSE


def _uncounted_host(capacity: admission.Capacity, host: str) -> str:
    """Pourquoi un outil dont Grimoire ne lit pas les jetons ne part pas sous une limite (``""`` : il peut partir)."""
    if capacity.unlimited or host not in UNREAD_HOSTS or capacity.on_unknown != admission.ON_UNKNOWN_REFUSE:
        return ""
    return (
        f"Grimoire ne sait pas compter les jetons {'d’' if host[0] in 'aeiouy' else 'de '}{host}. Sous une limite par "
        "jour, il ne le lance pas. Retire la limite, ou choisis un autre outil : il servira aux tâches pas encore commencées."
    )


def uncounted_tool(root: Path) -> str:
    """Pourquoi l'outil choisi pour travailler sur les tâches ne part pas sous la limite du jour (``""`` : il part)."""
    # Tardifs : le lanceur importe ce module.
    from grimoire.missions.orchestrator_policy import load_orchestrator_policy
    from grimoire.missions.sensitive_route import SENSITIVE_ROUTE_STRONG
    from grimoire.missions.worker_host import OPENCODE_HOST

    policy = load_orchestrator_policy(root).policy
    if policy is None or not policy.worker.enabled:
        return ""
    why = _uncounted_host(admission.load_capacity(root), policy.worker.host)
    if why and policy.worker.host == OPENCODE_HOST:  # :func:`uncounted_refusal` les laisse passer
        which = "Les tâches qu'aucun contrôle automatique ne juge"
        if policy.worker.sensitive_route == SENSITIVE_ROUTE_STRONG:
            which = "Les tâches sensibles, ou qu'aucun contrôle automatique ne juge,"
        why += f" {which} partent sur Claude Code et sont comptées."
    return why


def uncounted_refusal(root: Path) -> Callable[[MissionTask], str] | None:
    """Ce qui écarte de la file une tâche que son outil ferait refuser à chaque passage (``None`` : rien).

    Admise puis refusée au lancement, elle garderait une place que la suivante, sur Claude Code, pourrait prendre.
    """
    # Imports tardifs : le lanceur importe ce module.
    from grimoire.missions.launcher import claude_reason
    from grimoire.missions.orchestrator_policy import load_orchestrator_policy
    from grimoire.missions.sensitive_route import sensitive_route_for
    from grimoire.missions.worker_host import OPENCODE_HOST

    policy = load_orchestrator_policy(root).policy
    if policy is None or not (reason := uncounted_tool(root)):
        return None
    worker = policy.worker

    def refused(task: MissionTask) -> str:
        moves = worker.host == OPENCODE_HOST and claude_reason(task, sensitive_route_for(task, policy))
        return "" if moves else reason

    return refused


def launch_refusal(root: Path, *, task_id: str = "", now: datetime | None = None, host: str = "") -> str:
    """Pourquoi l'appel de modèle ne part pas (``""`` : il peut partir). Lecture seule, échec fermé."""
    moment = now or datetime.now(UTC)
    try:
        home = home_root(root)
        ledger = TaskService(home).ledger_root / "events.jsonl"
        if os.path.lexists(ledger) and not ledger.is_file():
            return f"Le journal des tâches ne se lit pas ({ledger}) : Grimoire ne lance rien tant qu'il n'est pas réparé."
        pause = read_pause(home)
        if pause.mode_for(task_id or None) is not None:
            return f"lancements bloqués : {pause.reason_for(task_id or None)}.{_LIFT}"
        breaker = read_breaker(home)
        if breaker.open:
            return f"disjoncteur ouvert : {breaker.reason}.{_LIFT}"
        capacity = admission.load_capacity(home)
        if error := capacity.error_for("quota"):
            return (
                f"La limite du jour ne se lit pas ({admission.CAPACITY_FILE.as_posix()} : {error}). Grimoire ne lance rien "
                "tant que ce fichier n'est pas réparé."
            )
        if uncounted := _uncounted_host(capacity, host):
            return uncounted
        if not capacity.unlimited:
            used = day_use(home, moment)
            reached, unknown = limit_state(capacity, used)
            if reached:
                return reached_message(int(capacity.tokens_per_day), moment)
            if unknown:
                return unknown_message(moment, used.closed)
        return kit_call_refusal(home, now=moment)
    except PermissionError as exc:
        return (
            f"Grimoire n'a pas le droit de lire {exc.filename or 'un de ses fichiers'}. Sans lui, il ne peut pas vérifier "
            "la limite du jour, donc il ne lance rien. Rends-lui l'accès, puis recommence."
        )
    except Exception as exc:  # une garde qui ne sait pas lire refuse
        return (
            f"Grimoire n'a pas pu vérifier la limite du jour ({type(exc).__name__} : {exc}), donc il ne lance rien. "
            "`grimoire doctor` aide à trouver ce qui est abîmé."
        )
