"""« Dépenses » : ce que les agents ont consommé aujourd'hui, la limite par jour et l'état des lancements.

``GET /api/workspace/depenses[?project=<slug>|*]`` ne fait que lire. Les jetons viennent des journaux de session, par
le lecteur incrémental de :mod:`grimoire.tools.workspace_fleet_live` ; le jour est le jour UTC, celui que l'admission
compte. Trois sources, par identifiant de session (un sous-agent compte avec la session qui l'a lancé) :

- ``grimoire`` : une session que le ledger dit avoir lancée ;
- ``assistant`` : la conversation en cours de la page Assistant (:class:`~grimoire.tools.chat_journal.ChatJournal`).
  Le kit ne garde que celle-là : une conversation effacée plus tôt dans la journée retombe dans la source suivante ;
- ``conversations`` : tout le reste.

``cap.used`` n'est pas le total de la page : c'est ce que l'admission compte vraiment (la consommation inscrite au
ledger), lue par la même fonction qu'elle.

``POST /api/workspace/depenses/limite`` écrit ``quota.tokens_per_day`` dans ``capacity.yaml``, avec les refus des
autres gestes d'humain. Bloquer, autoriser et tout arrêter passent par les routes ``pilotage/machine/…``.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError
from ruamel.yaml.util import load_yaml_guess_indent

from grimoire.core.exceptions import GrimoireMissionError
from grimoire.core.fsio import atomic_write
from grimoire.missions import admission
from grimoire.missions.breaker import read_breaker
from grimoire.missions.ledger_files import ledger_file_lock
from grimoire.missions.liveness import DEFAULT_ACTIVE_WINDOW, liveness
from grimoire.missions.pause import HOLD, SCOPE_GLOBAL, home_root, read_flag, read_pause
from grimoire.missions.service import TaskService
from grimoire.tools import workspace_fleet_live as fleet
from grimoire.tools import workspace_pilotage
from grimoire.tools.chat_journal import ChatJournal
from grimoire.tools.cost_model import MODEL_RATES, rates_cost_usd
from grimoire.tools.human_gesture import require_human_key
from grimoire.tools.model_catalog import normalize_model_id
from grimoire.tools.project_registry import load_registry, refuse_foreign_body
from grimoire.tools.workspace_fleet_copilot import journals_by_root
from grimoire.tools.workspace_fleet_ledger import _Ledger
from grimoire.tools.workspace_work import claude_projects_dir
from grimoire.traces.copilot_usage import copilot_logs_location

__all__ = ["GET_ROUTES", "POST_ROUTES", "CapacityConflictError", "depenses_view", "set_limit"]

PREFIX = "/api/workspace/"
#: Au-delà, ce n'est plus une limite mais une faute de frappe.
MAX_LIMIT = 10**15
SOURCES = ("conversations", "assistant", "grimoire")

_LEDGER_NOTE = "La liste des sessions lancées par Grimoire est illisible : la répartition peut être fausse."
_COPILOT_NOTE = "Les sessions GitHub Copilot ne sont pas comptées ici."
_DAMAGED_NOTE = "Des lignes n’ont pas pu être lues : le total est un minimum."
_SUBFOLDER_NOTE = "Des conversations ouvertes dans un sous-dossier ne sont pas comptées."
_SAVE_ERROR = "La limite n'a pas pu être enregistrée (disque plein ou dossier protégé). Rien n'a changé."
_CAP_ERROR = (
    "Le réglage de la limite est illisible (_grimoire/standard/capacity.yaml) : "
    "Grimoire ne commence aucune nouvelle tâche tout seul tant qu'il n'est pas réparé."
)


class CapacityConflictError(ValueError):
    """``capacity.yaml`` ne peut pas être réécrit sans risque : rien n'est écrit (les hôtes répondent 400)."""


# ── Compter ──────────────────────────────────────────────────────────────────


@dataclass(slots=True)
class _Sum:
    """Une somme de compteurs et de coûts : ``priced`` / ``unpriced`` disent si le prix est complet."""

    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0
    cost: float = 0.0
    priced: bool = False
    unpriced: bool = False
    sessions: set[tuple[str, str]] = field(default_factory=set)

    @property
    def total(self) -> int:
        return self.input + self.output + self.cache_read + self.cache_write

    def add(self, model: str, long_prompt: bool, used: fleet.DayUsage, pricing: dict[str, Any]) -> None:
        self.input += used.input
        self.output += used.output
        self.cache_read += used.cache_read
        self.cache_write += used.cache_write
        self.unpriced = self.unpriced or bool(used.unmeasured)
        if not (used.input or used.output or used.cache_read or used.cache_write):
            return
        cost = _cost(model, long_prompt, used, pricing)
        if cost is None:
            self.unpriced = True
        else:
            self.priced = True
            self.cost += cost

    def price(self, *, bounded: bool = False) -> tuple[float | None, str]:
        """``(coût, statut)`` : ``exact``, ``lower_bound`` (« au moins ») ou ``unknown`` (aucun prix à montrer)."""
        if not self.priced:
            return None, "unknown"
        return round(self.cost, 6), "lower_bound" if self.unpriced or bounded else "exact"


def _cost(model: str, long_prompt: bool, used: fleet.DayUsage, pricing: dict[str, Any]) -> float | None:
    """Le prix public d'un paquet de compteurs : le tarif que le projet déclare, sinon celui du catalogue."""
    known = used.write_5m + used.write_1h == used.cache_write
    counters: dict[str, Any] = {
        "input_tokens": used.input,
        "output_tokens": used.output,
        "cache_read_tokens": used.cache_read,
        "cache_creation_tokens": used.cache_write,
        "cache_write_5m_tokens": used.write_5m if known else None,
        "cache_write_1h_tokens": used.write_1h if known else None,
    }
    declared = pricing.get(model)
    if declared is not None:
        cost: float | None = declared.cost_usd(**counters)
        return cost
    rates = MODEL_RATES.get(normalize_model_id(model) + ("-long" if long_prompt else ""))
    return None if rates is None else rates_cost_usd(rates, **counters)


@dataclass(slots=True)
class _Found:
    """Les journaux d'un projet : ``(session d'origine, chemin)``, et ce qui n'a pas pu être parcouru."""

    journals: list[tuple[str, Path]] = field(default_factory=list)
    refused: set[str] = field(default_factory=set)


def _entries(folder: Path, found: _Found) -> list[os.DirEntry[str]]:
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


def _find(directories: list[Path], cutoff: float) -> _Found:
    """Les journaux modifiés depuis *cutoff*. Les dossiers de sous-agents sont tous regardés : un parent peut être
    immobile depuis la veille pendant que ses sous-agents travaillent."""
    found = _Found()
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
            if subagents.is_symlink():
                found.refused.add(entry.name)
                continue
            for child in _entries(subagents, found):
                if child.name.startswith("agent-") and child.name.endswith(".jsonl") and _recent(child, cutoff):
                    found.journals.append((entry.name, Path(child.path)))
    return found


def _projects_dirs(roots: list[Any], others: list[Any]) -> tuple[list[tuple[Any, list[Path]]], list[Path]]:
    """Les dossiers de journaux de chaque projet de *roots*, puis ceux qui ne sont à aucun projet connu.

    Un dossier ne compte que pour un seul projet, celui au chemin le plus long parmi *roots* et *others*.
    """
    base = claude_projects_dir()
    try:
        listing = [entry for entry in base.iterdir() if entry.is_dir()]
    except OSError:
        listing = []
    owner: dict[Path, Any] = {}
    for root in [*roots, *others]:
        for directory in fleet._project_dirs(base, root, listing):
            previous = owner.get(directory)
            if previous is None or len(fleet._slug_for(root.path)) > len(fleet._slug_for(previous.path)):
                owner[directory] = root
    mine = [(root, [d for d, who in owner.items() if who.path == root.path]) for root in roots]
    return mine, [directory for directory in listing if directory not in owner]


def _uncounted(roots: list[Any], unowned: list[Path], cutoff: float, *, everything: bool) -> list[str]:
    """Ce qui a consommé aujourd'hui sans entrer dans le total : projet disparu, sous-dossier d'un projet."""

    def busy(path: Path) -> bool:
        slug = fleet._slug_for(path)
        matching = [d for d in unowned if d.name == slug or d.name.startswith(f"{slug}-")]
        return bool(_find(matching, cutoff).journals)

    notes: list[str] = []
    if everything:
        paths = [Path(str(entry["path"])) for entry in load_registry() if entry.get("path")]
        gone = sum(1 for path in paths if not path.is_dir() and busy(path))
        if gone == 1:
            notes.append("1 projet enregistré n’a plus son dossier : sa consommation n’est pas comptée.")
        elif gone:
            notes.append(f"{gone} projets enregistrés n’ont plus leur dossier : leur consommation n’est pas comptée.")
    for root in roots:
        with contextlib.suppress(OSError):
            if any(child.is_dir() and busy(child) for child in root.path.iterdir()):
                notes.append(_SUBFOLDER_NOTE)
                break
    return notes


# ── Limite et lancements ─────────────────────────────────────────────────────


def _cap_view(root: Path, now: datetime) -> dict[str, Any]:
    home = home_root(root)
    capacity = admission.load_capacity(home)
    if capacity.error_for("quota"):
        return {
            "tokens_per_day": None,
            "used": None,
            "status": "unknown",
            "reached": False,
            "holds_on_unknown": False,
            "error": _CAP_ERROR,
        }
    used: int | None = None
    status = "unknown"
    with contextlib.suppress(Exception):
        service = TaskService(home)
        events = service.ledger.list_events() if service.has_ledger else []
        counted = admission._consumed_today(events, now)
        used, status = counted.tokens, counted.status
    finite = not capacity.unlimited
    reached = finite and used is not None and used >= int(capacity.tokens_per_day)
    partial = used is None or status in ("unknown", "partial")
    return {
        "tokens_per_day": capacity.tokens_per_day,
        "used": used,
        "status": status,
        "reached": reached,
        "holds_on_unknown": finite and not reached and partial and capacity.on_unknown == admission.ON_UNKNOWN_REFUSE,
        "error": "",
    }


def _machine_launches() -> dict[str, Any] | None:
    """La pause de toute la machine, ou ``None``."""
    from grimoire.missions.pause import global_pause_path

    path = global_pause_path()
    flag = read_flag(path, SCOPE_GLOBAL) if path is not None else None
    if flag is None or flag.tasks:  # une pause de quelques tâches ne bloque pas le reste
        return None
    return _blocked(
        "machine",
        "Bloqués sur tous tes projets : Grimoire ne lance rien tout seul.",
        mode=flag.mode,
        author=workspace_pilotage._flag_view(flag)["author"],
    )


def _blocked(by: str, sentence: str, *, mode: str = "", author: str = "") -> dict[str, Any]:
    return {"allowed": False, "blocked_by": by, "sentence": sentence, "mode": mode, "author": author}


_ALLOWED: dict[str, Any] = {
    "allowed": True,
    "blocked_by": "",
    "sentence": "Grimoire peut lancer des agents tout seul.",
    "mode": "",
    "author": "",
}


def _project_launches(root: Path) -> dict[str, Any]:
    """Les lancements d'un projet : la pause de la machine d'abord, puis ce qui ne bloque que lui."""
    home = home_root(root)
    if (machine := _machine_launches()) is not None:
        return machine
    state = read_pause(home)
    if flags := [flag for flag in state.flags if not flag.tasks]:
        flag = flags[0]
        return _blocked(
            "project",
            "Bloqués pour ce projet seulement.",
            mode=HOLD if state.mode_for(None) == HOLD else flag.mode,
            author=workspace_pilotage._flag_view(flag)["author"],
        )
    if read_breaker(home).open:
        return _blocked("failures", "Bloqués pour ce projet après plusieurs échecs.")
    return dict(_ALLOWED)


# ── La lecture ───────────────────────────────────────────────────────────────


def depenses_view(
    project_root: Path,
    *,
    project: str | None = None,
    now: datetime | None = None,
    probe: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Ce qui a été consommé depuis minuit UTC pour la cible (``project="*"`` : tous les projets). Rien n'est écrit."""
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    day = moment.date().isoformat()
    day_start = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    probes = probe or {}
    # Juste après minuit, une session encore vivante peut n'avoir rien écrit depuis la veille.
    cutoff = min(day_start, moment - DEFAULT_ACTIVE_WINDOW).timestamp()

    roots = fleet._roots(project_root, project)
    total = _Sum()
    sources = {name: _Sum() for name in SOURCES}
    lines: list[dict[str, Any]] = []
    ignored: set[tuple[str, str]] = set()
    running: set[str] = set()
    notes: list[str] = []
    undated = False

    everything = project == "*"
    projects, unowned = _projects_dirs(roots, fleet._roots(project_root, "*"))
    for root, directories in projects:
        ledger = _Ledger(root.path)
        if ledger.failed and _LEDGER_NOTE not in notes:
            notes.append(_LEDGER_NOTE)
        pricing = fleet._registry_and_pricing(root.path)[1]
        chat = ChatJournal(root.path).session
        mine = _Sum()
        last_at: dict[str, str] = {}
        found = _find(directories, cutoff)
        ignored.update((root.slug, name) for name in found.refused)
        for session, path in found.journals:
            journal = fleet.read_day_journal(path, day)
            if journal.unreadable:
                ignored.add((root.slug, session))
                continue
            undated = undated or journal.undated
            if journal.damaged and _DAMAGED_NOTE not in notes:
                notes.append(_DAMAGED_NOTE)
            last_at[session] = max(last_at.get(session, ""), journal.last_at)
            if ledger.launched_by_kit(session):
                source = "grimoire"
            else:
                source = "assistant" if session == chat else "conversations"
            for (model, long_prompt), used in journal.usage.items():
                for target in (total, mine, sources[source]):
                    target.add(model, long_prompt, used, pricing)
                if used.input or used.output or used.cache_read or used.cache_write:
                    sources[source].sessions.add((root.slug, session))
        for session in {*last_at, *probes}:
            if not (ledger.launched_by_kit(session) or session in ledger.claims):
                continue
            status = str((probes.get(session) or {}).get("status") or "")
            live = liveness(
                now=moment,
                journal_at=fleet._parse(last_at.get(session, "")),
                ended=False,
                probe_status=status or None,
                active_window=DEFAULT_ACTIVE_WINDOW,
            )
            if fleet._liveness_value(live, waiting=status == "waiting") in ("active", "waiting"):
                running.add(session)
        cost, cost_status = mine.price()
        lines.append(
            {
                "slug": root.slug,
                "name": root.name,
                "tokens": mine.total,
                "cost_usd": cost,
                "cost_status": cost_status,
                "blocked": not _project_launches(root.path)["allowed"],
            }
        )

    location = copilot_logs_location(project_root)
    copilot, copilot_ignored = journals_by_root(location, [root.path for root in roots], cutoff=day_start.timestamp())
    if copilot or copilot_ignored:
        notes.append(_COPILOT_NOTE)
    notes += _uncounted(roots, unowned, cutoff, everything=everything)

    bounded = bool(ignored) or bool(notes) or undated
    cost, cost_status = total.price(bounded=bounded)
    shown: list[dict[str, Any]] = []
    for name in SOURCES:
        part = sources[name]
        if part.total:
            part_cost, _status = part.price()
            shown.append({"id": name, "tokens": part.total, "cost_usd": part_cost, "sessions": len(part.sessions)})
    shown.sort(key=lambda row: -row["tokens"])
    lines.sort(key=lambda row: (-row["tokens"], row["name"]))

    if everything:
        launches = _machine_launches() or dict(_ALLOWED)
        launches["blocked_projects"] = sum(1 for row in lines if row["blocked"]) if launches["allowed"] else 0
    else:
        launches = _project_launches(project_root)
    cap = None if everything else _cap_view(project_root, moment)
    if cap and launches["allowed"]:
        if cap["error"]:
            launches["sentence"] = "Autorisés, mais retenus : le réglage de la limite est illisible."
        elif cap["reached"] or cap["holds_on_unknown"]:
            launches["sentence"] = "Autorisés, mais retenus par la limite du jour pour les nouvelles tâches."
    return {
        "day_start": day_start.isoformat(),
        "resets_at": (day_start + timedelta(days=1)).isoformat(),
        "tokens": {
            "total": total.total,
            "input": total.input,
            "output": total.output,
            "cache_read": total.cache_read,
            "cache_write": total.cache_write,
        },
        "cost_usd": cost,
        "cost_status": cost_status,
        "sources": shown,
        "projects": lines,
        "cap": cap,
        "launches": launches,
        "running": len(running),
        "ignored": len(ignored),
        "notes": notes,
        "as_of": moment.isoformat(timespec="seconds"),
    }


def _get(project_root: Path, query: dict[str, list[str]]) -> Any:
    """``GET /api/workspace/depenses[?project=<slug>|*|?all=1]`` — lecture seule.

    ``all=1`` vaut ``project=*`` : le cockpit refuse l'étoile à cette route (``cockpit_write_target.read_root``).
    """
    # La sonde d'hôte vit dans ``workspace_routes``, mémorisée avec celle de la vue Sessions — import tardif.
    from grimoire.tools.workspace_routes import _host_entries

    project = "*" if (query.get("all") or [""])[0] == "1" else next(iter(query.get("project") or []), None)
    return depenses_view(project_root, project=project, probe=_host_entries())


# ── La limite ────────────────────────────────────────────────────────────────


def _wanted(value: Any) -> int | str:
    if value == admission.UNLIMITED:
        return admission.UNLIMITED
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_LIMIT:
        raise ValueError("la limite est un nombre entier de jetons supérieur à zéro, ou « unlimited » (aucune)")
    return value


def _rewritten(text: str, value: int | str) -> str:
    """*text* avec ``quota.tokens_per_day: value`` : commentaires, ordre et autres clés gardés."""
    _data, indent, offset = load_yaml_guess_indent(text)
    yaml = YAML()
    yaml.preserve_quotes = True
    yaml.width = 4096
    if indent is not None and offset is not None:
        yaml.indent(mapping=2, sequence=indent, offset=offset)
    data = yaml.load(text)
    if data is None:  # vide, ou seulement des commentaires : on écrit à la suite, rien n'est touché
        head = f"{text.rstrip()}\n" if text.strip() else "version: 1\n"
        return f"{head}quota:\n  tokens_per_day: {value}\n"
    if data.get("quota") is None:
        data["quota"] = {}
    data["quota"]["tokens_per_day"] = value
    out = StringIO()
    yaml.dump(data, out)
    return out.getvalue()


def set_limit(project_root: Path, body: dict[str, Any]) -> Any:
    """``POST depenses/limite`` — écrit la limite par jour du projet. Un geste d'humain."""
    if not body.get("project"):
        raise ValueError("`project` requis : confirme le projet dont la limite change")
    refuse_foreign_body(project_root, body)
    require_human_key(
        project_root,
        body,
        "clé de contrôle absente ou invalide : changer la limite est un geste d'humain",
        "une limite ne se dicte pas : elle se confirme par un clic à l'écran",
    )
    wanted = _wanted(body.get("tokens_per_day"))
    home = home_root(project_root)
    if not (home / "_grimoire").is_dir():
        raise ValueError("ce dossier n'est pas un projet Grimoire : il n'y a pas de limite à y écrire")
    try:
        previous = _store(home, wanted)
    except (OSError, GrimoireMissionError) as exc:
        raise CapacityConflictError(_SAVE_ERROR) from exc
    journaled = workspace_pilotage._journal(
        project_root, "quota_limit", scope="project", tokens_per_day=wanted, previous=previous
    )
    return {"tokens_per_day": wanted, "previous": previous, "journaled": journaled}


def _store(home: Path, wanted: int | str) -> int | str:
    """Écrit la limite sous le verrou du fichier et rend celle d'avant."""
    path = home / admission.CAPACITY_FILE
    refusal = "capacity.yaml illisible ou inattendu : il n'est pas réécrit, répare-le puis recommence"
    path.parent.mkdir(parents=True, exist_ok=True)
    with ledger_file_lock(path):
        if path.resolve() != home.resolve() / admission.CAPACITY_FILE or (path.exists() and not path.is_file()):
            raise CapacityConflictError("capacity.yaml passe par un lien ou n'est pas un fichier : il n'est pas réécrit")
        capacity = admission.load_capacity(home)
        if capacity.error_for("quota"):
            raise CapacityConflictError(refusal)
        previous = capacity.tokens_per_day
        loosens = previous != admission.UNLIMITED and (wanted == admission.UNLIMITED or int(wanted) > int(previous))
        if loosens and not workspace_pilotage._journal_readable():
            raise ValueError(
                "journal d'autorité illisible : relever ou retirer la limite est refusé ici tant qu'il n'est pas "
                "réparé ; la baisser reste possible"
            )
        try:
            text = path.read_text(encoding="utf-8") if path.exists() else ""
            written = _rewritten(text, wanted)
            check = YAML(typ="safe").load(written)
            admission._parse_quota(check["quota"])
        except (YAMLError, OSError, UnicodeDecodeError, TypeError, KeyError, AttributeError, admission.CapacityError) as exc:
            raise CapacityConflictError(refusal) from exc
        atomic_write(path, written)
    return previous


GET_ROUTES = {f"{PREFIX}depenses": _get}
POST_ROUTES = {f"{PREFIX}depenses/limite": set_limit}
