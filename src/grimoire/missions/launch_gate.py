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

import hashlib
import os
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from grimoire.core.exceptions import GrimoireError
from grimoire.missions import admission
from grimoire.missions.breaker import read_breaker
from grimoire.missions.liveness import DEFAULT_ACTIVE_WINDOW
from grimoire.missions.pause import home_root, read_pause
from grimoire.missions.quota_usage import kit_call_refusal
from grimoire.missions.service import TaskService
from grimoire.missions.usage_rules import SESSION_EVENTS, UNREAD_HOSTS, launch_session_key

__all__ = ["Journals", "LaunchHeldError", "day_use", "find_journals", "launch_refusal", "limit_state"]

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
    """Les journaux d'un projet : ``(session d'origine, chemin)``, et ce qui n'a pas pu être parcouru."""

    journals: list[tuple[str, Path]] = field(default_factory=list)
    refused: set[str] = field(default_factory=set)


def _entries(folder: Path, found: Journals) -> list[os.DirEntry[str]]:
    try:
        with os.scandir(folder) as scan:
            return sorted(scan, key=lambda entry: entry.name)
    except FileNotFoundError:
        return []
    except OSError:
        found.refused.add(str(folder))
        return []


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
        for entry in _entries(directory, found):
            if entry.name.endswith(".jsonl"):
                if _recent(entry, cutoff):
                    found.journals.append((entry.name.removesuffix(".jsonl"), Path(entry.path)))
                continue
            if entry.is_symlink():
                if (Path(entry.path) / "subagents").is_dir():
                    found.refused.add(entry.name)  # un lien n'est jamais parcouru
                continue
            if not entry.is_dir():
                continue
            subagents = Path(entry.path) / "subagents"
            try:
                if subagents.is_symlink():
                    raise OSError("lien")
                children = _entries(subagents, found)
            except OSError:
                children = []
                found.refused.add(entry.name)
            if str(subagents) in found.refused:  # fermé en lecture : la session de ce nom est illisible
                found.refused.add(entry.name)
            for child in children:
                if child.name.startswith("agent-") and child.name.endswith(".jsonl") and _recent(child, cutoff):
                    found.journals.append((entry.name, Path(child.path)))
    return found


def _live_sessions(home: Path, launches: dict[str, str], now: datetime) -> dict[str, int | None]:
    """Les jetons du jour lus dans les journaux des sessions de *launches* (``None`` : journal illisible).

    *launches* : par session, le dossier où elle a été lancée (``cwd`` de son événement, sinon celui du projet).
    """
    # Import tardif : la lecture des journaux vit avec le cockpit, qui importe lui-même ``missions``.
    from grimoire.tools import workspace_fleet_live as fleet
    from grimoire.tools.workspace_work import claude_projects_dir

    moment = now.astimezone(UTC)
    start = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    base = claude_projects_dir()
    listing = [entry for entry in base.iterdir() if entry.is_dir()] if base.exists() else []
    # Comme le tick (``quota_usage``) : le dossier de journaux se déduit aussi du ``cwd`` de chaque lancement.
    places = {key: base / re.sub(r"[^A-Za-z0-9]", "-", str(Path(cwd).resolve())) for key, cwd in launches.items()}
    found = find_journals(
        list(dict.fromkeys((*fleet._project_dirs(base, fleet._roots(home, None)[0], listing), *places.values()))),
        min(start, moment - DEFAULT_ACTIVE_WINDOW).timestamp(),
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
    for name in found.refused:  # un dossier jamais parcouru (lien, droit) : sa consommation est inconnue
        if key := key_of(name):
            seen[key] = None
        seen.update({key: None for key, folder in places.items() if str(folder) == name})
    return seen


def day_use(root: Path, now: datetime) -> admission.TokenUse:
    """La consommation du jour (UTC) du projet de *root*, à jour au moment de l'appel. Lève si elle ne se lit pas."""
    home = home_root(root)
    service = TaskService(home)
    events = service.ledger.list_events() if service.has_ledger else []
    launches = {
        launch_session_key(event)[0]: str(event.payload.get("cwd") or home)
        for event in events
        if event.event_type in SESSION_EVENTS
    }
    return admission._consumed_today(events, now, _live_sessions(home, launches, now) if launches else {})


def _reset_hour(now: datetime) -> str:
    """L'heure de cette machine à laquelle la journée (UTC) repart de zéro."""
    local = datetime.combine(now.astimezone(UTC).date() + timedelta(days=1), datetime.min.time(), UTC).astimezone()
    return f"{local.hour} h" + (f" {local.minute:02d}" if local.minute else "")


def reached_message(tokens_per_day: int, now: datetime) -> str:
    """Ce qui retient, jusqu'à quand, et le geste qui débloque : la même phrase au terminal et sur la page."""
    return (
        f"Limite du jour atteinte ({f'{tokens_per_day:,}'.replace(',', ' ')} jetons). Elle repart de zéro à "
        f"{_reset_hour(now)}, heure de cette machine. Pour continuer avant : relève-la dans le cockpit, page Dépenses."
    )


def unknown_message(now: datetime) -> str:
    return (
        "Consommation du jour inconnue : la limite du jour retient les lancements jusqu'à "
        f"{_reset_hour(now)}, heure de cette machine. Pour continuer avant : retire la limite dans le cockpit, page Dépenses."
    )


def limit_state(capacity: admission.Capacity, used: admission.TokenUse) -> tuple[bool, bool]:
    """``(limite atteinte, retenu parce que la consommation est inconnue)`` : la lecture de la page et du contrôle."""
    if capacity.unlimited:
        return False, False
    reached = used.tokens is not None and used.tokens >= int(capacity.tokens_per_day)
    partial = used.tokens is None or used.status in ("unknown", "partial")
    return reached, not reached and partial and capacity.on_unknown == admission.ON_UNKNOWN_REFUSE


def launch_refusal(root: Path, *, task_id: str = "", now: datetime | None = None, host: str = "") -> str:
    """Pourquoi l'appel de modèle ne part pas (``""`` : il peut partir). Lecture seule, échec fermé."""
    moment = now or datetime.now(UTC)
    try:
        home = home_root(root)
        ledger = TaskService(home).ledger_root / "events.jsonl"
        if os.path.lexists(ledger) and not ledger.is_file():
            return f"ledger présent mais illisible : aucun lancement tant qu'il n'est pas réparé.{_LIFT}"
        pause = read_pause(home)
        if pause.mode_for(task_id or None) is not None:
            return f"lancements bloqués : {pause.reason_for(task_id or None)}.{_LIFT}"
        breaker = read_breaker(home)
        if breaker.open:
            return f"disjoncteur ouvert : {breaker.reason}.{_LIFT}"
        capacity = admission.load_capacity(home)
        if error := capacity.error_for("quota"):
            return f"limite du jour illisible ({error}) : aucun lancement tant qu'elle n'est pas réparée.{_LIFT}"
        if not capacity.unlimited:
            if host in UNREAD_HOSTS and capacity.on_unknown == admission.ON_UNKNOWN_REFUSE:
                return (
                    f"Grimoire ne sait pas compter les jetons de {host}. Sous une limite par jour, il ne le lance pas. "
                    "Retire la limite, ou choisis un autre outil."
                )
            reached, unknown = limit_state(capacity, day_use(home, moment))
            if reached:
                return reached_message(int(capacity.tokens_per_day), moment)
            if unknown:
                return unknown_message(moment)
        return kit_call_refusal(home, now=moment)
    except Exception as exc:  # une garde qui ne sait pas lire refuse
        return f"contrôle avant lancement impossible ({type(exc).__name__}) : aucun lancement."
