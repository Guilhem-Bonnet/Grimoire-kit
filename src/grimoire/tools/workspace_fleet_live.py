"""La couche de données de « Flotte en direct » (issue #1193, lot A).

`GET /api/workspace/fleet/live?project=<slug>&window=<minutes>` rend ce qu'une
session Claude Code fait, à qui elle appartient et avec quel modèle — sans rien
dessiner et sans rien écrire. Les lots B (constellation et couloirs), C
(mini-terminaux) et D (écarts) liront cette charge utile.

Cinq sources, toutes déjà existantes :

- **journaux de session** de l'hôte (``claude_projects_dir``), dossier du projet
  et dossiers de ses worktrees (``…-git-grimoire-worktrees-…``,
  ``…--claude-worktrees-…``). Chaque ``<session>.jsonl`` est une session. Un
  appel API vaut un ``message.id`` (règle de ``traces/transcript_usage``) : les
  lignes d'un même groupe portent le même ``usage`` et ne s'additionnent pas ;
- **sous-agents** : ``<session>/subagents/agent-<id>.jsonl`` plus sa méta, dont
  ``agentType``, ``model`` (demandé), ``pickedEffortModel`` (choisi) et
  ``finished``. Le dossier du parent donne le lien ; ``toolUseId`` relie au tour
  du parent ;
- **Mission Ledger** : ``task.session_launched`` (rôle et tâche d'une session de
  worker), ``task.review_launched`` et ``orchestrator.session_launched``
  (empreinte SHA-256 du ``session_id``), ``claim.session_id`` (tâche tenue),
  ``task.merged`` / ``task.merge_requested`` et la PR de la tâche ;
- **vivacité** : :func:`grimoire.missions.liveness.liveness`, la seule
  définition de « vivante » du kit ;
- **fournisseur d'un modèle** : le registre ``llm-provider-registry.yaml`` du
  projet d'abord, puis le préfixe que chaque fournisseur publie dans ses
  identifiants (``claude-`` chez Anthropic, ``deepseek-`` chez DeepSeek…,
  :data:`_VENDOR_PREFIXES`). Le gabarit du registre ne déclare aucun modèle :
  sans ce repli, tout modèle Claude valait ``inconnu``. Un modèle qui ne répond
  à aucun des deux vaut ``inconnu``, jamais une supposition.

Lecture incrémentale : l'état d'un journal est gardé par
``(chemin, taille, mtime_ns)``. Un fichier dont la signature n'a pas changé
n'est pas ouvert ; un fichier qui a grandi est relu depuis son dernier décalage.
Seuls les fichiers modifiés dans la fenêtre demandée sont ouverts.

Rien n'est inventé : un coût reste ``None`` quand le tarif est inconnu (même
règle que ``traces/transcript_usage``), et un champ que la source ne porte pas
reste ``None``. Un extrait d'outil est tronqué, sans ANSI
(:func:`grimoire.core.ansi.strip_ansi`), secrets masqués
(:func:`grimoire.memory.validation.redact_secrets`).
"""

from __future__ import annotations

import contextlib
import fnmatch
import json
import re
import stat as stat_mod
import threading
from collections import OrderedDict, deque
from collections.abc import Mapping
from copy import copy
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, BinaryIO

from grimoire.bridges.schemas import HostId
from grimoire.core.ansi import strip_ansi
from grimoire.core.regular_file import open_regular
from grimoire.memory.validation import redact_secrets
from grimoire.missions.lease import parse_instant
from grimoire.missions.liveness import DEFAULT_ACTIVE_WINDOW, TERMINE, VIVANT, liveness
from grimoire.missions.session_link import resume_command
from grimoire.tools.model_catalog import MODELS, normalize_model_id
from grimoire.tools.project_registry import load_registry
from grimoire.tools.workspace_fleet_copilot import assemble_copilot, journals_by_root
from grimoire.tools.workspace_fleet_ledger import _Ledger
from grimoire.tools.workspace_work import claude_projects_dir, model_tier
from grimoire.traces.copilot_usage import copilot_logs_location

__all__ = [
    "DEFAULT_WINDOW_MINUTES",
    "MAX_CALLS",
    "MAX_DAY_JOURNALS",
    "MAX_FILE_STATES",
    "MAX_WINDOW_MINUTES",
    "READ_CHUNK_BYTES",
    "SCHEMA_VERSION",
    "TAIL_CALLS",
    "DayJournal",
    "DayUsage",
    "fleet_live_route",
    "fleet_live_view",
    "read_day_journal",
    "reset_cache",
    "stats",
]

#: Fenêtre par défaut de la vue, en minutes (issue #1193).
DEFAULT_WINDOW_MINUTES = 240
#: Plafond dur : une fenêtre de requête ne peut pas dépasser une journée.
MAX_WINDOW_MINUTES = 1440
#: Les 20 derniers appels d'outil au plus, par session.
TAIL_CALLS = 20
#: Longueur d'une commande Bash résumée, et d'un extrait de sortie d'outil.
SUMMARY_CHARS = 160
EXCERPT_CHARS = 240
#: Au-delà, les marqueurs et changements de modèle les plus anciens sont oubliés.
_MAX_MARKERS = 200
_MAX_CHANGES = 200
#: Les lanes (suites d'appels de même modèle et même effort) les plus anciennes sont oubliées au-delà ; le nombre
#: oublié est rendu (``lanes_dropped``) pour que la liste tronquée se dise.
_MAX_LANES = 200

#: Bloc lu au plus en une passe : un journal de session de 195 Mo ne se charge jamais d'un coup. Seuls les
#: octets complets (terminés par un saut de ligne) sont consommés ; le reliquat attend la passe suivante.
READ_CHUNK_BYTES = 1 << 20
#: Une ligne plus longue est abandonnée jusqu'au prochain saut : une ligne pathologique ne tient pas la mémoire.
_MAX_LINE_BYTES = 4 << 20
#: Appels gardés par session pour fusionner les compteurs d'un même ``message.id``. Un identifiant ne réapparaît
#: qu'à quelques lignes d'écart (une écriture en plusieurs blocs) : au-delà, le garder ne sert plus à rien.
#: Les totaux d'usage sont déjà agrégés dans ``usage_by_model``, rien n'est perdu du coût affiché.
MAX_CALLS = 512
#: Journaux dont l'état incrémental est gardé. Au-delà, le plus anciennement lu sort ; s'il redevient actif, il
#: est relu depuis zéro (chunké) et ses agrégats sont recalculés — aucun coût n'est compté deux fois.
MAX_FILE_STATES = 512
#: Résumés par jour gardés (quelques nombres par journal) : un jour chargé dépasse :data:`MAX_FILE_STATES` journaux,
#: et un journal inchangé dont l'état est sorti ne doit pas être relu pour autant.
MAX_DAY_JOURNALS = 20_000
#: Identifiants d'outils gardés (anti-doublon du fil) et outils encore ouverts, par session.
_MAX_SEEN_TOOLS = 8192
_MAX_OPEN_TOOLS = 256
#: Un résumé ou un extrait n'est caviardé qu'au rendu (les 20 derniers appels seulement). Le texte brut attendu
#: est borné à cette taille : au-delà, il est caviardé tout de suite, pour ne retenir ni un gros texte brut ni
#: changer une sortie (le caviardage voit toujours le texte entier, jamais un morceau).
_LAZY_MAX_CHARS = 64 * 1024
#: Octets consommés juste avant le point de reprise, relus pour reconnaître le même fichier (comme ``journal_cache``).
_GUARD_BYTES = 64

SCHEMA_VERSION = "grimoire-workspace-fleet-live/v1"

#: Ligne d'erreur de l'hôte, pas un appel API (même garde que ``transcript_usage``).
_SYNTHETIC_MODEL = "<synthetic>"
#: Entrypoints d'une session interactive : sans lancement au ledger, elle est humaine.
_HUMAN_ENTRYPOINTS = frozenset({"cli", "claude-vscode", "vscode", "desktop", "claude-desktop"})
#: Marqueurs de dossier de worktree dans le slug Claude Code.
_WORKTREE_MARKERS = ("--git-grimoire-worktrees-", "--claude-worktrees-")
_HAS_GLOB = re.compile(r"[*?[]")

# Préfixes que les fournisseurs publient eux-mêmes dans leurs identifiants de
# modèle : un repli quand le registre du projet ne déclare pas le modèle, pas
# une devinette (un identifiant ``claude-…`` est un modèle Anthropic par
# construction). Le palier reste inconnu : seul le registre le déclare.
_VENDOR_PREFIXES: tuple[tuple[str, str], ...] = (
    ("claude-", "anthropic"),
    ("deepseek-", "deepseek"),
    ("gemini-", "google-gemini"),
    ("gpt-", "openai"),
)
#: Outils qui posent une question à l'humain : un marqueur du fil, pas un appel ordinaire.
_QUESTION_TOOLS = frozenset({"AskUserQuestion", "ask_user_question"})
#: Ordre d'affichage des états de vivacité (les vivantes d'abord).
_LIVENESS_ORDER = {"active": 0, "waiting": 1, "silent": 2, "ended": 3}

#: Registre des modèles d'un projet, pour le fournisseur et le palier déclaré.
_REGISTRY_RELPATH = Path("_grimoire") / "standard" / "llm-provider-registry.yaml"


# ── Petits utilitaires ──────────────────────────────────────────────────────


def _text(value: Any) -> str:
    """Une chaîne du journal, encodable en UTF-8 strict (substitut isolé neutralisé)."""
    return value.encode("utf-8", "replace").decode("utf-8") if isinstance(value, str) else ""


def _count(value: Any) -> int:
    """Un compteur de tokens valide : entier non négatif, jamais un booléen, sinon ``0``."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _clip(text: str, limit: int) -> str:
    return text[:limit]


def _clean(text: str) -> str:
    """ANSI retiré puis secrets masqués — avant troncature, pour ne pas couper un jeton en deux."""
    redacted, _labels = redact_secrets(strip_ansi(text))
    return redacted


def _summary(tool: str, payload: Any) -> str:
    """Le résumé d'un appel d'outil : la commande Bash, sinon le premier champ parlant."""
    return _clip(_clean(_summary_text(tool, payload)), SUMMARY_CHARS)


def _summary_text(tool: str, payload: Any) -> str:
    """Le texte brut (non caviardé) dont :func:`_summary` tire le résumé."""
    if not isinstance(payload, dict):
        return ""
    lowered = tool.lower()
    if lowered == "bash":
        raw = payload.get("command")
    else:
        raw = next(
            (
                payload.get(key)
                for key in ("description", "file_path", "path", "pattern", "query", "url", "prompt", "question")
                if payload.get(key)
            ),
            "",
        )
    return _text(raw)


def _excerpt(content: Any) -> str:
    """L'extrait d'un ``tool_result`` : texte seulement, ANSI retiré, secrets masqués, tronqué."""
    return _clip(_clean(_excerpt_text(content)), EXCERPT_CHARS)


def _excerpt_text(content: Any) -> str:
    """Le texte brut (non caviardé) d'un ``tool_result``."""
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        parts = [_text(block.get("text")) for block in content if isinstance(block, dict) and block.get("text")]
        text = " ".join(part for part in parts if part)
    else:
        text = ""
    return text


def _parse(value: Any) -> datetime | None:
    return parse_instant(_text(value))


def _same_path(raw: str, root: Path) -> bool:
    """Vrai si *raw* désigne déjà la racine du projet (pas un worktree)."""
    try:
        return Path(raw).resolve() == root
    except (OSError, ValueError):
        return False


# ── Rangs de modèle (upgrade / downgrade / switch) ──────────────────────────


def _model_rank(model: str) -> tuple[str, int | None]:
    """``(famille, rang)`` d'un modèle — ``rang`` inconnu vaut ``None`` (donc incomparable)."""
    if not model:
        return "", None
    lowered = model.lower()
    tier = model_tier(model)
    if tier is not None:
        return "claude", ("haiku", "sonnet", "opus").index(tier)
    if "deepseek" in lowered:
        if "flash" in lowered:
            return "deepseek", 0
        if "pro" in lowered:
            return "deepseek", 1
        return "deepseek", None
    return lowered, None


def _change_kind(previous: str, served: str) -> str:
    """``upgrade``, ``downgrade`` ou ``switch`` entre deux modèles servis."""
    family_a, rank_a = _model_rank(previous)
    family_b, rank_b = _model_rank(served)
    if not family_a or family_a != family_b or rank_a is None or rank_b is None or rank_a == rank_b:
        return "switch"
    return "upgrade" if rank_b > rank_a else "downgrade"


# ── État incrémental d'un journal ───────────────────────────────────────────


@dataclass(slots=True)
class _Call:
    message_id: str
    at: str
    model: str
    requested: str
    effort: str
    origin: str
    counters: tuple[int, int, int, int]
    #: Jour UTC du premier signe de l'appel (``""`` : sans horodatage lisible), répartition 5 min / 1 h écrite au cache.
    day: str = ""
    writes: tuple[int, int] = (0, 0)
    long_prompt: bool = False


@dataclass(slots=True)
class DayUsage:
    """Les compteurs d'un jour UTC, pour un modèle et un palier de longueur de prompt."""

    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0
    write_5m: int = 0
    write_1h: int = 0
    #: Appels dont le journal ne porte aucun compteur exploitable : comptés zéro, donc le total est un minimum.
    unmeasured: int = 0


@dataclass(frozen=True, slots=True)
class DayJournal:
    """Ce qu'un journal dit d'un jour : compteurs par ``(modèle, prompt long)``, et s'il a pu être lu."""

    usage: dict[tuple[str, bool], DayUsage]
    #: Des appels sans horodatage lisible : on ne sait pas de quel jour ils sont.
    undated: bool
    #: Refusé (lien, tube, droit manquant) ou rien de lisible dedans.
    unreadable: bool
    last_at: str
    #: Des lignes illisibles, de jour inconnu : ce qui est compté est un minimum.
    damaged: bool = False


class _Raw:
    """Un texte pas encore caviardé, qui ne se montre ni par ``repr`` ni par une sérialisation générique.

    ``dataclasses.asdict`` copie (``deepcopy``) ce qu'il ne connaît pas : la copie est vide.
    """

    __slots__ = ("value",)

    def __init__(self, value: Any) -> None:
        self.value = value

    def __repr__(self) -> str:
        return "<brut>"

    def __deepcopy__(self, memo: dict[int, Any]) -> _Raw:
        return _Raw(type(self.value)())

    def __copy__(self) -> _Raw:
        return _Raw(type(self.value)())


@dataclass(slots=True)
class _Tool:
    id: str
    at: str
    tool: str
    summary: str = ""
    status: str = "running"
    excerpt: str = ""
    #: Faux dès que l'appel sort des :data:`TAIL_CALLS` derniers : son texte n'est plus jamais rendu.
    in_tail: bool = True
    #: Texte brut en attente de caviardage : il n'est jamais rendu tel quel, seulement par :meth:`settle`.
    raw_summary: _Raw | None = field(default=None, repr=False)
    raw_excerpt: _Raw | None = field(default=None, repr=False)

    def settle(self) -> None:
        """Caviarde, tronque et garde le texte rendu ; le brut est oublié (un seul caviardage par texte)."""
        if self.raw_summary is not None:
            self.summary = _clip(_clean(self.raw_summary.value), SUMMARY_CHARS)
            self.raw_summary = None
        if self.raw_excerpt is not None:
            self.excerpt = _clip(_clean(self.raw_excerpt.value), EXCERPT_CHARS)
            self.raw_excerpt = None

    def leave_tail(self) -> None:
        """Sorti du fil rendu : son résumé brut ne sera jamais caviardé, donc plus gardé."""
        self.in_tail = False
        self.raw_summary = None

    def to_dict(self) -> dict[str, Any]:
        self.settle()
        return {
            "at": self.at or None,
            "tool": self.tool or None,
            "summary": self.summary or None,
            "status": self.status,
            "excerpt": self.excerpt or None,
        }


@dataclass(slots=True)
class _UsageGroup:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read: int = 0
    cache_creation: int = 0


@dataclass(slots=True)
class _FileState:
    """Ce qu'une lecture incrémentale du journal a retenu, et jusqu'où elle a lu."""

    signature: tuple[int, int] | None = None
    file_id: tuple[int, int] | None = None
    refused: bool = False
    offset: int = 0
    #: Les derniers octets consommés (avant ``offset``) : le même fichier les porte encore à la reprise.
    #: Du texte de journal, donc tenu dans un :class:`_Raw` (ni ``repr`` ni ``asdict`` ne le montrent).
    _guard: _Raw = field(default_factory=lambda: _Raw(b""), repr=False)
    session_id: str = ""
    entrypoint: str = ""
    cwd: str = ""
    branch: str = ""
    started_at: str = ""
    last_at: str = ""
    calls: OrderedDict[str, _Call] = field(default_factory=OrderedDict)
    current_model: str = ""
    requested_model: str = ""
    effort: str = ""
    turn_count: int = 0
    origins: dict[str, int] = field(default_factory=dict)
    usage_by_model: dict[str, _UsageGroup] = field(default_factory=dict)
    lanes: list[dict[str, Any]] = field(default_factory=list)
    lane: dict[str, Any] | None = None
    lanes_dropped: int = 0
    changes: list[dict[str, Any]] = field(default_factory=list)
    markers: list[dict[str, Any]] = field(default_factory=list)
    tools: deque[_Tool] = field(default_factory=lambda: deque(maxlen=TAIL_CALLS))
    open_tools: dict[str, _Tool] = field(default_factory=dict)
    seen_tools: dict[str, None] = field(default_factory=dict)
    pr: dict[str, Any] | None = None
    days: dict[str, dict[tuple[str, bool], DayUsage]] = field(default_factory=dict)
    #: Lignes repliées et lignes illisibles : un journal qui n'a que des illisibles n'est pas un journal vide.
    parsed_lines: int = 0
    bad_lines: int = 0
    #: Un compte négatif ou en texte : ce journal ne dit plus ce qui a été consommé.
    bad_counts: bool = False

    @property
    def guard(self) -> bytes:
        return bytes(self._guard.value)

    @guard.setter
    def guard(self, value: bytes) -> None:
        self._guard = _Raw(value)


@dataclass(slots=True)
class _MetaState:
    """La méta d'un sous-agent, lue par signature."""

    signature: tuple[int, int] | None = None
    agent_type: str = ""
    description: str = ""
    model: str = ""
    picked: str = ""
    spawn_depth: int | None = None
    request_shape: str = ""
    request_non_interactive: bool | None = None
    finished: bool = False
    tool_use_id: str = ""


@dataclass(slots=True)
class _Root:
    slug: str
    name: str
    path: Path


@dataclass(slots=True)
class _Registry:
    """Le registre du projet : modèle → ``(fournisseur, palier déclaré)``."""

    exact: dict[str, tuple[str, str | None]] = field(default_factory=dict)
    patterns: list[tuple[str, str, str | None]] = field(default_factory=list)

    def lookup(self, model: str) -> tuple[str, str | None]:
        if not model:
            return "inconnu", None
        found = self.exact.get(model)
        if found is not None:
            return found
        lowered = model.lower()
        for pattern, provider, tier in self.patterns:
            if fnmatch.fnmatchcase(lowered, pattern):
                return provider, tier
        for prefix, provider in _VENDOR_PREFIXES:
            if lowered.startswith(prefix):
                return provider, None
        return "inconnu", None


# ── Cache (un par processus, comme l'index des traces) ──────────────────────

_LOCK = threading.RLock()
_FILES: OrderedDict[str, _FileState] = OrderedDict()
_METAS: dict[str, _MetaState] = {}
_STATS = {"opens": 0, "lines": 0}
#: Registre et tarifs par projet, valables tant que la signature du fichier ne change pas (au plus 16 projets).
_REGISTRIES: dict[str, tuple[tuple[int, int, int, int], _Registry, dict[str, Any]]] = {}
#: ``chemin → (signature, jour, résumé)``.
_DAYS: OrderedDict[str, tuple[tuple[int, int, int], str, DayJournal]] = OrderedDict()
_MAX_REGISTRIES = 16


def stats() -> dict[str, int]:
    """Compteurs de lecture : journaux et métas ouverts, lignes complètes repliées.

    ``opens`` est cumulatif ; c'est ce que le test de lecture chaude mesure
    (une deuxième lecture sans changement de fichier n'ouvre rien).
    """
    with _LOCK:
        return dict(_STATS)


def reset_cache() -> None:
    """Oublie l'état incrémental et remet les compteurs à zéro (tests, redémarrage)."""
    with _LOCK:
        _FILES.clear()
        _METAS.clear()
        _REGISTRIES.clear()
        _DAYS.clear()
        _STATS["opens"] = 0
        _STATS["lines"] = 0


def _reset_state(state: _FileState) -> None:
    """Le journal a été remplacé ou raccourci : on repart de zéro, sans changer d'objet."""
    state.signature = None
    state.file_id = None
    state.offset = 0
    state.guard = b""
    state.session_id = ""
    state.entrypoint = ""
    state.cwd = ""
    state.branch = ""
    state.started_at = ""
    state.last_at = ""
    state.calls.clear()
    state.current_model = ""
    state.requested_model = ""
    state.effort = ""
    state.turn_count = 0
    state.origins.clear()
    state.usage_by_model.clear()
    state.lanes.clear()
    state.lane = None
    state.lanes_dropped = 0
    state.changes.clear()
    state.markers.clear()
    state.tools.clear()
    state.open_tools.clear()
    state.seen_tools.clear()
    state.pr = None
    state.days.clear()
    state.parsed_lines = 0
    state.bad_lines, state.bad_counts = 0, False


def _day_of(stamp: str) -> str:
    moment = parse_instant(stamp) if stamp else None
    return moment.astimezone(UTC).date().isoformat() if moment is not None else ""


def _add_day(
    state: _FileState, call: _Call, counters: tuple[int, int, int, int], writes: tuple[int, int], *, blind: bool = False
) -> None:
    bucket = state.days.setdefault(call.day, {}).setdefault((call.model or "?", call.long_prompt), DayUsage())
    bucket.input += counters[0]
    bucket.output += counters[1]
    bucket.cache_read += counters[2]
    bucket.cache_write += counters[3]
    bucket.write_5m += writes[0]
    bucket.write_1h += writes[1]
    bucket.unmeasured += blind


def _add_usage(state: _FileState, model: str, counters: tuple[int, int, int, int]) -> None:
    group = state.usage_by_model.setdefault(model or "?", _UsageGroup())
    group.input_tokens += counters[0]
    group.output_tokens += counters[1]
    group.cache_read += counters[2]
    group.cache_creation += counters[3]


def _note_lane(state: _FileState, call: _Call) -> None:
    lane = state.lane
    # La lane garde ``None`` pour un modèle ou un effort absent : comparer à la valeur normalisée, pas à ``""``
    # (sinon un journal sans champ ``effort`` ouvrait une lane par appel, sans borne).
    if lane is None or lane["model"] != (call.model or None) or lane["effort"] != (call.effort or None):
        if lane is not None:
            state.lanes.append(lane)
            if len(state.lanes) > _MAX_LANES:
                excess = len(state.lanes) - _MAX_LANES
                del state.lanes[:excess]
                state.lanes_dropped += excess
        state.lane = {
            "from": call.at or None,
            "to": call.at or None,
            "model": call.model or None,
            "effort": call.effort or None,
        }
    else:
        lane["to"] = call.at or lane["to"]


def _note_change(state: _FileState, at: str, previous: str, served: str, kind: str, turn: int) -> None:
    state.changes.append({"at": at or None, "from": previous, "to": served, "kind": kind, "turn": turn})
    if len(state.changes) > _MAX_CHANGES:
        del state.changes[: len(state.changes) - _MAX_CHANGES]
    _note_marker(state, at, "model_change", f"{previous} → {served} ({kind})")


def _note_marker(state: _FileState, at: str, kind: str, label: str) -> None:
    state.markers.append({"at": at or None, "kind": kind, "label": label or None})
    if len(state.markers) > _MAX_MARKERS:
        del state.markers[: len(state.markers) - _MAX_MARKERS]


def _record_call(state: _FileState, call: _Call) -> None:
    """Un appel vu pour la première fois : changement de modèle, lane, tour et usage."""
    turn = state.turn_count + 1
    requested, served = call.requested, call.model
    if requested and served and requested != served:
        _note_change(state, call.at, requested, served, "fallback", turn)
    elif state.current_model and served and served != state.current_model:
        _note_change(state, call.at, state.current_model, served, _change_kind(state.current_model, served), turn)
    state.turn_count = turn
    if call.origin:
        state.origins[call.origin] = state.origins.get(call.origin, 0) + 1
    if served:
        state.current_model = served
    if requested:
        state.requested_model = requested
    if call.effort:
        state.effort = call.effort
    _note_lane(state, call)
    _add_usage(state, served, call.counters)


def _note_meta(state: _FileState, line: dict[str, Any]) -> None:
    session_id = _text(line.get("sessionId"))
    if session_id and not state.session_id:
        state.session_id = session_id
    entrypoint = _text(line.get("entrypoint"))
    if entrypoint and not state.entrypoint:
        state.entrypoint = entrypoint
    cwd = _text(line.get("cwd"))
    if cwd:
        state.cwd = cwd
    branch = _text(line.get("gitBranch"))
    if branch:
        state.branch = branch
    # Les journaux s'écrivent dans l'ordre : la première ligne donne le début
    # de la session, la dernière son dernier signe.
    stamp = _text(line.get("timestamp"))
    if stamp:
        if not state.started_at:
            state.started_at = stamp
        state.last_at = stamp


def _counters(usage: Any) -> tuple[int, int, int, int] | None:
    """Les compteurs d'un ``usage``, ou ``None`` s'ils ne sont pas exploitables."""
    if not isinstance(usage, dict):
        return None
    raw_in = usage.get("input_tokens")
    raw_out = usage.get("output_tokens")
    if (
        not isinstance(raw_in, int)
        or isinstance(raw_in, bool)
        or not isinstance(raw_out, int)
        or isinstance(raw_out, bool)
    ):
        return None
    if raw_in < 0 or raw_out < 0:
        return None
    return (
        raw_in,
        raw_out,
        _count(usage.get("cache_read_input_tokens", 0)),
        _count(usage.get("cache_creation_input_tokens", 0)),
    )


def _writes(usage: Any) -> tuple[int, int]:
    """La part écrite au cache pour 5 min et pour 1 h, ``(0, 0)`` si le journal ne la donne pas."""
    split = usage.get("cache_creation") if isinstance(usage, dict) else None
    if not isinstance(split, dict):
        return 0, 0
    return _count(split.get("ephemeral_5m_input_tokens")), _count(split.get("ephemeral_1h_input_tokens"))


@lru_cache(maxsize=256)
def _long_threshold(model: str) -> int | None:
    """Au-delà de combien de jetons d'entrée ce modèle change de tarif ; ``None`` : jamais."""
    row = MODELS.get(normalize_model_id(model))
    return row.long[0] if row is not None and row.long else None


def _long_prompt(model: str, counters: tuple[int, int, int, int]) -> bool:
    """Vrai si cet appel est au palier « long prompt » de son modèle (tarif plus haut)."""
    threshold = _long_threshold(model)
    return threshold is not None and counters[0] + counters[2] + counters[3] > threshold


def _grow(call: _Call, counters: tuple[int, int, int, int] | None) -> tuple[int, int, int, int]:
    """Porte les compteurs du groupe à leur maximum ; rend le delta à ajouter à l'usage."""
    if counters is None:
        return (0, 0, 0, 0)
    previous = call.counters
    merged = (
        max(previous[0], counters[0]),
        max(previous[1], counters[1]),
        max(previous[2], counters[2]),
        max(previous[3], counters[3]),
    )
    call.counters = merged
    return (merged[0] - previous[0], merged[1] - previous[1], merged[2] - previous[2], merged[3] - previous[3])


def _fold_assistant(state: _FileState, line: dict[str, Any]) -> None:
    message = line.get("message")
    if not isinstance(message, dict):
        return
    model = _text(message.get("model"))
    if model == _SYNTHETIC_MODEL:
        return
    message_id = _text(message.get("id") or line.get("uuid"))
    if not message_id:
        return
    counters = _counters(usage := message.get("usage"))
    if isinstance(usage, dict):
        state.bad_counts |= any(v is not None and _count(v) != v for k, v in usage.items() if k.endswith("_tokens"))
    requested = _text(line.get("requestedModel"))
    effort = _text(line.get("effort"))
    origin = _text(line.get("turnOrigin"))
    stamp = _text(line.get("timestamp"))
    writes = _writes(message.get("usage"))

    call = state.calls.get(message_id)
    if call is None:
        call = _Call(message_id, stamp, model, requested, effort, origin, counters or (0, 0, 0, 0))
        call.day, call.writes = _day_of(stamp), writes
        call.long_prompt = _long_prompt(model, call.counters)
        _add_day(state, call, call.counters, writes, blind=counters is None)
        state.calls[message_id] = call
        # Les compteurs sont déjà agrégés par :func:`_add_usage` : garder tous les appels d'un journal de
        # plusieurs centaines de Mo ne sert qu'à fusionner un identifiant réécrit à quelques lignes d'écart.
        while len(state.calls) > MAX_CALLS:
            state.calls.popitem(last=False)
        _record_call(state, call)
    else:
        delta = _grow(call, counters)
        grown = (max(call.writes[0], writes[0]), max(call.writes[1], writes[1]))
        if any(delta):
            _add_usage(state, call.model, delta)
        if any(delta) or grown != call.writes:
            _add_day(state, call, delta, (grown[0] - call.writes[0], grown[1] - call.writes[1]))
            call.writes = grown
        if not call.model and model:
            call.model = model
        if not call.requested and requested:
            call.requested = requested
        if not call.effort and effort:
            call.effort = effort

    content = message.get("content")
    if not isinstance(content, list):
        return
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "tool_use":
            continue
        tool_id = _text(block.get("id"))
        if tool_id and tool_id in state.seen_tools:
            continue
        name = _text(block.get("name")) or "outil"
        tool = _Tool(id=tool_id, at=stamp, tool=name)
        _defer_summary(tool, _summary_text(name, block.get("input")))
        if len(state.tools) >= TAIL_CALLS:
            state.tools[0].leave_tail()
        state.tools.append(tool)
        if name in _QUESTION_TOOLS:
            tool.settle()
            _note_marker(state, stamp, "question", tool.summary or name)
        if tool_id:
            _remember_tool(state, tool_id)
            state.open_tools[tool_id] = tool
            while len(state.open_tools) > _MAX_OPEN_TOOLS:
                state.open_tools.pop(next(iter(state.open_tools)))


def _defer_summary(tool: _Tool, text: str) -> None:
    """Garde le résumé brut jusqu'à son rendu, sauf s'il est démesuré (caviardé tout de suite, sans changer d'un octet)."""
    if len(text) > _LAZY_MAX_CHARS:
        tool.summary = _clip(_clean(text), SUMMARY_CHARS)
    else:
        tool.raw_summary = _Raw(text)


def _remember_tool(state: _FileState, tool_id: str) -> None:
    """Retient l'identifiant d'un outil vu ; le plus ancien sort au-delà de :data:`_MAX_SEEN_TOOLS`.

    Un même identifiant ne réapparaît que dans les blocs d'un même message, donc à quelques lignes d'écart :
    oublier les plus anciens ne rouvre pas de doublon dans le fil.
    """
    state.seen_tools[tool_id] = None
    while len(state.seen_tools) > _MAX_SEEN_TOOLS:
        state.seen_tools.pop(next(iter(state.seen_tools)))


def _fold_user(state: _FileState, line: dict[str, Any]) -> None:
    message = line.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return
    stamp = _text(line.get("timestamp"))
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "tool_result":
            continue
        tool_id = _text(block.get("tool_use_id"))
        tool = state.open_tools.pop(tool_id, None) if tool_id else None
        if tool is None:
            continue
        failed = block.get("is_error") is True
        tool.status = "error" if failed else "ok"
        if not tool.in_tail and not failed:
            continue  # sorti du fil : cet extrait ne serait jamais rendu, inutile de le caviarder
        text = _excerpt_text(block.get("content"))
        if failed or len(text) > _LAZY_MAX_CHARS:
            tool.excerpt = _clip(_clean(text), EXCERPT_CHARS)
            tool.raw_excerpt = None
        else:
            tool.raw_excerpt = _Raw(text)
        if failed:
            _note_marker(state, tool.at or stamp, "error", tool.excerpt or tool.tool)


def _fold_line(state: _FileState, raw: bytes) -> None:
    """Replie une ligne complète du journal ; une ligne illisible est ignorée, jamais complétée."""
    try:
        line = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        state.bad_lines += 1
        return
    if not isinstance(line, dict):
        state.bad_lines += 1
        return
    _STATS["lines"] += 1
    state.parsed_lines += 1
    _note_meta(state, line)
    if line.get("isCompactSummary") is True:
        _note_marker(state, _text(line.get("timestamp")), "compaction", "contexte compacté")
    kind = line.get("type")
    if kind == "assistant":
        _fold_assistant(state, line)
    elif kind == "user":
        _fold_user(state, line)
    elif kind == "pr-link":
        number = line.get("prNumber")
        url = _text(line.get("prUrl"))
        if (isinstance(number, int) and not isinstance(number, bool) and number > 0) or url:
            state.pr = {
                "number": number if isinstance(number, int) and not isinstance(number, bool) else None,
                "url": url or None,
            }


def _same_prefix(handle: BinaryIO, state: _FileState) -> bool:
    """Vrai si les octets juste avant ``state.offset`` sont encore ceux qu'on a consommés."""
    handle.seek(state.offset - len(state.guard))
    return handle.read(len(state.guard)) == state.guard


def _consume(state: _FileState, path: Path) -> None:
    """Consomme les octets complets ajoutés depuis le dernier décalage.

    La signature ``(taille, mtime_ns)`` se lit par ``stat`` : un fichier
    inchangé n'est jamais ouvert, il n'est même pas touché en lecture.

    Le journal est lu par blocs de :data:`READ_CHUNK_BYTES`, jamais d'un coup :
    un journal de session peut peser 195 Mo, et le serveur du cockpit vit des
    heures. Seules les lignes terminées par un saut sont repliées et consommées ;
    le reliquat (écriture en cours) attend la passe suivante.
    """
    try:
        stat = path.lstat()
    except OSError:
        return
    if not stat_mod.S_ISREG(stat.st_mode):
        # Lien (sortant ou non), tube nommé, périphérique : jamais ouvert, la session est ignorée.
        _reset_state(state)
        state.refused = True
        return
    signature = (stat.st_size, stat.st_mtime_ns)
    file_id = (stat.st_dev, stat.st_ino)
    if state.signature == signature and state.file_id == file_id and not state.refused:
        return
    state.refused = False
    if state.file_id is not None and (state.file_id != file_id or stat.st_size < state.offset):
        _reset_state(state)
    _STATS["opens"] += 1
    pending = b""
    try:
        handle = open_regular(path)
    except (OSError, ValueError):
        # Devenu illisible ou non ordinaire entre le contrôle et l'ouverture : ignoré, sans exception.
        _reset_state(state)
        state.refused = True
        return
    with handle:
        if state.offset and not _same_prefix(handle, state):
            _reset_state(state)  # même inode et plus grand, mais réécrit : relu depuis zéro
        consumed = state.offset
        handle.seek(consumed)
        while chunk := handle.read(READ_CHUNK_BYTES):
            data = pending + chunk
            cut = data.rfind(b"\n")
            if cut < 0:
                pending = data
                if len(pending) > _MAX_LINE_BYTES:
                    # Ligne démesurée : ses octets déjà lus sont sautés jusqu'au prochain saut.
                    consumed += len(pending)
                    state.offset = consumed
                    state.guard = (state.guard + pending)[-_GUARD_BYTES:]
                    pending = b""
                continue
            for raw in data[:cut].split(b"\n"):
                if raw.strip():
                    _fold_line(state, raw)
            consumed += cut + 1
            state.offset = consumed
            state.guard = (state.guard + data[max(0, cut + 1 - _GUARD_BYTES) : cut + 1])[-_GUARD_BYTES:]
            pending = data[cut + 1 :]
            if len(pending) > _MAX_LINE_BYTES:
                consumed += len(pending)
                state.offset = consumed
                state.guard = (state.guard + pending)[-_GUARD_BYTES:]
                pending = b""
    state.signature = signature
    state.file_id = file_id


def _state_for(path: Path) -> _FileState:
    key = str(path)
    state = _FILES.get(key)
    if state is None:
        state = _FileState()
        _FILES[key] = state
        while len(_FILES) > MAX_FILE_STATES:
            _FILES.popitem(last=False)
    else:
        _FILES.move_to_end(key)
    _consume(state, path)
    return state


def read_day_journal(path: Path, day: str) -> DayJournal:
    """Les compteurs du jour UTC *day* (``AAAA-MM-JJ``) d'un journal, par le même lecteur incrémental que la flotte."""
    key = str(path)
    with _LOCK:
        try:
            info = path.lstat()
        except OSError:
            return DayJournal({}, False, True, "")
        signature = (info.st_size, info.st_mtime_ns, info.st_ino)
        cached = _DAYS.get(key)
        if cached is not None and cached[0] == signature and cached[1] == day:
            _DAYS.move_to_end(key)
            return cached[2]
        try:
            state = _state_for(path)
        except OSError:
            _FILES.pop(key, None)  # lecture interrompue : l'état partiel ne sert plus
            return DayJournal({}, False, True, "")
        journal = DayJournal(
            {bucket: copy(used) for bucket, used in state.days.get(day, {}).items()},
            bool(state.days.get("")),
            state.refused or state.bad_counts or (state.bad_lines > 0 and state.parsed_lines == 0),
            state.last_at,
            state.bad_lines > 0,
        )
        if not journal.unreadable:  # un refus peut se lever (droit rendu) sans que taille ni date changent
            _DAYS[key] = (signature, day, journal)
            while len(_DAYS) > MAX_DAY_JOURNALS:
                _DAYS.popitem(last=False)
        return journal


def _meta_for(path: Path) -> _MetaState:
    key = str(path)
    try:
        stat = path.lstat()
    except OSError:
        return _MetaState()
    if not stat_mod.S_ISREG(stat.st_mode):
        return _MetaState()
    signature = (stat.st_size, stat.st_mtime_ns)
    meta = _METAS.get(key)
    if meta is not None and meta.signature == signature:
        return meta
    meta = _MetaState(signature=signature)
    try:
        _STATS["opens"] += 1
        with open_regular(path) as handle:
            data = json.loads(handle.read().decode("utf-8", errors="replace"))
    except (OSError, ValueError):
        return meta
    if not isinstance(data, dict):
        return meta
    meta.agent_type = _text(data.get("agentType"))
    # Caviardée avant la troncature du rendu (``_clip`` à l'assemblage) : jamais un fragment de secret.
    meta.description = _clean(_text(data.get("description")))
    meta.model = _text(data.get("model"))
    meta.picked = _text(data.get("pickedEffortModel"))
    depth = data.get("spawnDepth")
    meta.spawn_depth = depth if isinstance(depth, int) and not isinstance(depth, bool) else None
    meta.request_shape = _text(data.get("requestShape"))
    non_interactive = data.get("requestNonInteractive")
    meta.request_non_interactive = non_interactive if isinstance(non_interactive, bool) else None
    meta.finished = data.get("finished") is True
    meta.tool_use_id = _text(data.get("toolUseId"))
    _METAS[key] = meta
    return meta


# ── Registre des modèles ────────────────────────────────────────────────────


def _registry_for(root: Path) -> _Registry:
    registry = _Registry()
    with contextlib.suppress(Exception):
        from grimoire.providers.registry import read_registry

        for provider in read_registry(root):
            declarations: list[tuple[str, str | None]] = [(spec.id, spec.tier) for spec in provider.models]
            declarations += [(model, None) for model in provider.default_models]
            for model_id, tier in declarations:
                key = model_id.strip()
                if not key:
                    continue
                if _HAS_GLOB.search(key):
                    registry.patterns.append((key.lower(), provider.id, tier))
                elif key not in registry.exact:
                    registry.exact[key] = (provider.id, tier)
    return registry


# ── Assemblage d'une session ────────────────────────────────────────────────


def _session_cost(state: _FileState, pricing: dict[str, Any]) -> float | None:
    """Coût des appels de la session ; ``None`` dès qu'un modèle n'est pas tarifé.

    Un modèle dont aucun token n'a été compté ne rend pas le total inconnu : il
    n'a rien coûté à chiffrer. Zéro appel, en revanche, vaut ``None`` — la vue
    ne prétend pas que la session a coûté 0, elle n'en sait rien.
    """
    if not state.usage_by_model:
        return None
    from grimoire.traces.transcript_usage import UsageCall, call_cost_usd

    total = 0.0
    for model, group in state.usage_by_model.items():
        if not (group.input_tokens or group.output_tokens or group.cache_read or group.cache_creation):
            continue
        call = UsageCall(
            message_id="",
            model=model,
            input_tokens=group.input_tokens,
            output_tokens=group.output_tokens,
            cache_read_tokens=group.cache_read,
            cache_creation_tokens=group.cache_creation,
            # L'agrégat ne garde que le total des écritures ; sans la répartition
            # 5 min / 1 h, leur coût reste inconnu plutôt que supposé.
            cache_write_5m_tokens=None,
            cache_write_1h_tokens=None,
            timestamp="",
            agent="",
            session_id="",
        )
        cost = call_cost_usd(call, pricing.get(model))
        if cost is None:
            return None
        total += cost
    return round(total, 6)


def _liveness_value(live: Any, *, waiting: bool) -> str:
    """Les quatre états de la maquette, projetés depuis la vivacité du kit."""
    if live.state == TERMINE:
        return "ended"
    if waiting:
        return "waiting"
    return "active" if live.state == VIVANT else "silent"


def _assemble(
    state: _FileState,
    *,
    session_id: str,
    root: _Root,
    path: Path,
    meta: _MetaState | None,
    ledger: _Ledger,
    registry: _Registry,
    pricing: dict[str, Any],
    now: datetime,
    probe: Mapping[str, Mapping[str, Any]],
    parent_id: str | None = None,
) -> dict[str, Any]:
    role, task = ledger.role_and_task(session_id)
    if role is None:
        if meta is not None:
            role = "subagent"
        elif state.entrypoint in _HUMAN_ENTRYPOINTS:
            role = "human"
        else:
            role = "other"
    launch = ledger.launch_payload(getattr(task, "id", None))
    entry = probe.get(session_id) or {}
    status = entry.get("status") if isinstance(entry, Mapping) else None
    live = liveness(
        now=now,
        journal_at=_parse(state.last_at),
        ended=bool(meta and meta.finished),
        probe_status=str(status) if status else None,
        active_window=DEFAULT_ACTIVE_WINDOW,
    )
    model = state.current_model or (meta.model if meta is not None else "") or _text(launch.get("model"))
    requested = state.requested_model or (meta.model if meta is not None else "") or _text(launch.get("model")) or None
    provider, tier = registry.lookup(model) if model else ("inconnu", None)
    pr = state.pr or ledger.pr_of(task)
    worktree = state.cwd or None
    if worktree and _same_path(worktree, root.path):
        worktree = None
    lanes = [dict(lane) for lane in state.lanes]
    if state.lane is not None:
        lanes.append(dict(state.lane))
    payload: dict[str, Any] = {
        "id": session_id,
        "project": root.slug,
        "host": HostId.CLAUDE_CODE_CLI.value,
        "role": role,
        "parent_id": parent_id,
        "task_id": getattr(task, "id", None),
        "pr": pr,
        "worktree": worktree,
        "branch": state.branch or _text(launch.get("branch")) or None,
        "entrypoint": state.entrypoint or None,
        # Un sous-agent se nomme par ce qu'on lui a demandé (``description``
        # du lancement), sinon par sa persona : la branche est celle du parent.
        "agent": (
            {"type": meta.agent_type or None, "description": _clip(meta.description, 80) or None}
            if meta is not None
            else None
        ),
        "started_at": state.started_at or None,
        "last_at": state.last_at or None,
        "liveness": _liveness_value(live, waiting=status == "waiting"),
        "model": {
            "current": model or None,
            "requested": requested,
            "picked": (meta.picked or None) if meta is not None else None,
            "provider": provider,
            "tier": tier,
            "effort": state.effort or None,
        },
        "model_changes": [dict(change) for change in state.changes],
        "turns": {"count": state.turn_count, "by_origin": dict(state.origins)},
        "usage": {
            "input": sum(group.input_tokens for group in state.usage_by_model.values()),
            "output": sum(group.output_tokens for group in state.usage_by_model.values()),
            "cache_read": sum(group.cache_read for group in state.usage_by_model.values()),
            "cost_usd": _session_cost(state, pricing),
        },
        "lanes": lanes,
        "markers": [dict(marker) for marker in state.markers],
        "tail": [tool.to_dict() for tool in state.tools],
        "subagents": [],
        "links": {
            "task": f"/workspace/index.html#executer?task={task.id}" if task is not None else None,
            "pr": pr["url"] if pr is not None else None,
            "resume": (resume_command("claude-code-cli", session_id) or None) if meta is None else None,
            "transcript": str(path),
        },
    }
    if state.lanes_dropped:
        payload["lanes_dropped"] = state.lanes_dropped  # les plus anciennes lanes ont été oubliées (borne)
    return payload


# ── Découverte des journaux ─────────────────────────────────────────────────


def _slug_for(path: Path) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", str(path.resolve()))


def _roots(project_root: Path, project: str | None) -> list[_Root]:
    """Les projets à lire : tout le registre pour ``project=*``, la cible sinon."""
    if project == "*":
        roots: list[_Root] = []
        for entry in load_registry():
            raw = str(entry.get("path", "") or "")
            if not raw:
                continue
            candidate = Path(raw)
            if not candidate.is_dir():
                continue
            with contextlib.suppress(OSError):
                resolved = candidate.resolve()
                roots.append(
                    _Root(
                        str(entry.get("slug", "") or resolved.name),
                        str(entry.get("name", "") or "") or resolved.name,
                        resolved,
                    )
                )
        return roots
    served = project_root.resolve()
    entry = next(
        (item for item in load_registry() if str(item.get("path", "") or "") and _same_path(str(item["path"]), served)),
        {},
    )
    slug = str(entry.get("slug", "") or "") or served.name
    return [_Root(slug, str(entry.get("name", "") or "") or slug, served)]


def _project_dirs(base: Path, root: _Root, listing: list[Path]) -> list[Path]:
    """Le dossier du projet et ceux de ses worktrees (préfixe du slug + marqueur)."""
    slug = _slug_for(root.path)
    found = [base / slug]
    found += [
        directory
        for directory in listing
        if directory.name.startswith(f"{slug}-") and any(marker in directory.name for marker in _WORKTREE_MARKERS)
    ]
    return [directory for directory in found if directory.is_dir()]


def _real_dir(path: Path) -> bool:
    """Vrai pour un vrai dossier ; un lien (sortant ou non) n'est jamais parcouru."""
    try:
        return stat_mod.S_ISDIR(path.lstat().st_mode)
    except OSError:
        return False


def _mtime(path: Path) -> float | None:
    """La date de modification du fichier lui-même (``lstat`` : un lien n'est jamais suivi)."""
    try:
        return path.lstat().st_mtime
    except OSError:
        return None


# ── Entrée publique ─────────────────────────────────────────────────────────


def fleet_live_route(project_root: Path, query: Mapping[str, list[str]]) -> Any:
    """``GET /api/workspace/fleet/live[?project=<slug>&window=<minutes>]`` — le handler de la route.

    Lecture seule. ``window`` borne l'âge des journaux ouverts (défaut
    :data:`DEFAULT_WINDOW_MINUTES`, plafond :data:`MAX_WINDOW_MINUTES`) ; une
    valeur non numérique ou non positive est une demande invalide
    (``ValueError``, traduite en 400 par la route). ``project=*`` couvre tous
    les projets enrôlés au registre du cockpit.

    Le module vit hors de ``workspace_routes`` (cliquet de taille) ; la sonde
    d'hôte, elle, reste dans ``workspace_routes`` pour être mémorisée avec
    celle de la vue Sessions — import tardif, pas de cycle.
    """
    from grimoire.tools.workspace_routes import _host_entries

    windows = query.get("window") or []
    raw = windows[0] if windows else ""
    if not raw:
        window = DEFAULT_WINDOW_MINUTES
    else:
        try:
            window = int(raw)
        except ValueError as exc:
            raise ValueError(f"`window` doit être un nombre de minutes : {raw!r}") from exc
        if window <= 0:
            raise ValueError("`window` doit être strictement positif (minutes)")
    projects = query.get("project") or []
    project = projects[0] if projects else None
    return fleet_live_view(project_root, project=project, window_minutes=window, probe=_host_entries())


def fleet_live_view(
    project_root: Path,
    *,
    project: str | None = None,
    window_minutes: int = DEFAULT_WINDOW_MINUTES,
    now: datetime | None = None,
    probe: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Charge utile de ``GET /api/workspace/fleet/live`` — lecture seule, rien d'écrit.

    *project* ``"*"`` couvre tous les projets enrôlés ; sinon la racine reçue
    est la cible. *window_minutes* borne l'âge des journaux ouverts (défaut
    :data:`DEFAULT_WINDOW_MINUTES`, plafond :data:`MAX_WINDOW_MINUTES`).
    *probe* (facultatif) : les entrées de ``claude agents --json``
    (``{session_id: {status, …}}``) — sans elle, le journal de session tranche
    seul, ce qui reste une preuve.
    """
    if isinstance(window_minutes, bool) or not isinstance(window_minutes, int) or window_minutes <= 0:
        raise ValueError(f"fenêtre invalide : {window_minutes!r} (minutes entières positives attendues)")
    window = min(window_minutes, MAX_WINDOW_MINUTES)
    moment = now or datetime.now(UTC)
    cutoff = (moment - timedelta(minutes=window)).timestamp()
    probes = probe or {}

    with _LOCK:
        roots = _roots(project_root, project)
        base = claude_projects_dir()
        listing = [entry for entry in base.iterdir() if entry.is_dir()] if base.is_dir() else []

        owner: dict[Path, _Root] = {}
        for root in roots:
            for directory in _project_dirs(base, root, listing):
                previous = owner.get(directory)
                if previous is None or len(root.slug) > len(previous.slug):
                    owner[directory] = root

        sessions: list[dict[str, Any]] = []
        edges: list[dict[str, Any]] = []
        ignored = [0]
        per_root: dict[str, tuple[_Root, list[Path]]] = {}
        for directory, root in owner.items():
            per_root.setdefault(str(root.path), (root, []))[1].append(directory)
        for root, directories in per_root.values():
            ledger = _Ledger(root.path)
            registry, pricing = _registry_and_pricing(root.path)
            for directory in directories:
                for journal in sorted(directory.glob("*.jsonl")):
                    modified = _mtime(journal)
                    if modified is None or modified < cutoff:
                        continue
                    session_id = journal.stem
                    state = _state_for(journal)
                    if state.refused:
                        ignored[0] += 1
                        continue
                    payload = _assemble(
                        state,
                        session_id=session_id,
                        root=root,
                        path=journal,
                        meta=None,
                        ledger=ledger,
                        registry=registry,
                        pricing=pricing,
                        now=moment,
                        probe=probes,
                    )
                    sessions.append(payload)
                    _attach_subagents(
                        sessions,
                        edges,
                        parent=payload,
                        parent_state=state,
                        directory=directory / session_id,
                        ignored=ignored,
                        root=root,
                        ledger=ledger,
                        registry=registry,
                        pricing=pricing,
                        now=moment,
                        cutoff=cutoff,
                        probe=probes,
                    )

        # Sessions GitHub Copilot (non vérifié) : lues seulement si l'emplacement des journaux est configuré.
        copilot_location = copilot_logs_location(project_root)
        copilot_found, copilot_ignored = journals_by_root(copilot_location, [r.path for r in roots], cutoff=cutoff)
        ignored[0] += copilot_ignored
        for index, found in copilot_found.items():
            copilot_root = roots[index]
            copilot_ledger = _Ledger(copilot_root.path)
            copilot_registry = _registry_for(copilot_root.path)
            for copilot_session, modified in found:
                rows = assemble_copilot(
                    copilot_session,
                    modified,
                    project=copilot_root.slug,
                    now=moment,
                    ledger=copilot_ledger,
                    lookup=copilot_registry.lookup,
                    probe=probes,
                )
                sessions.extend(rows)
                edges.extend({"from": row["parent_id"], "to": row["id"], "kind": "spawned"} for row in rows[1:])

        # Les vivantes d'abord, puis les silencieuses et les terminées ; à état égal,
        # le dernier signe le plus récent d'abord (tri stable en deux passes).
        sessions.sort(key=lambda row: row["last_at"] or "", reverse=True)
        sessions.sort(key=lambda row: _LIVENESS_ORDER.get(row["liveness"], 9))
        totals = _totals(sessions)
        totals["ignored"] = ignored[0]
        return {
            "schemaVersion": SCHEMA_VERSION,
            "generated_at": moment.isoformat(),
            "window_minutes": window,
            "projects": [root.slug for root in roots],
            "sessions": sessions,
            "edges": edges,
            "totals": totals,
            "copilot_logs": copilot_location.to_dict(),
        }


def _registry_and_pricing(root: Path) -> tuple[_Registry, dict[str, Any]]:
    """Le registre et les tarifs du projet, relus (YAML, ~35 ms) seulement si le fichier a changé."""
    try:
        info = (root / _REGISTRY_RELPATH).stat()
    except OSError:
        return _registry_for(root), _pricing_for(root)  # pas de registre : rien à lire ni à garder
    signature = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    key = str(root)
    cached = _REGISTRIES.get(key)
    if cached is not None and cached[0] == signature:
        return cached[1], cached[2]
    registry, pricing = _registry_for(root), _pricing_for(root)
    _REGISTRIES.pop(key, None)
    _REGISTRIES[key] = (signature, registry, pricing)
    while len(_REGISTRIES) > _MAX_REGISTRIES:
        _REGISTRIES.pop(next(iter(_REGISTRIES)))
    return registry, pricing


def _pricing_for(root: Path) -> dict[str, Any]:
    with contextlib.suppress(Exception):
        from grimoire.providers.registry import read_model_pricing

        return read_model_pricing(root)
    return {}


def _attach_subagents(
    sessions: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    *,
    parent: dict[str, Any],
    parent_state: _FileState,
    directory: Path,
    root: _Root,
    ledger: _Ledger,
    registry: _Registry,
    pricing: dict[str, Any],
    now: datetime,
    cutoff: float,
    probe: Mapping[str, Mapping[str, Any]],
    ignored: list[int],
) -> None:
    """Ajoute les sous-agents du dossier ``<session>/subagents`` et les arêtes ``spawned``."""
    subdir = directory / "subagents"
    if not _real_dir(directory) or not _real_dir(subdir):
        # Un lien (sortant ou non) à la place du dossier de session ou de ``subagents/`` n'est pas parcouru.
        if directory.is_symlink() or subdir.is_symlink():
            ignored[0] += 1
        return
    for journal in sorted(subdir.glob("agent-*.jsonl")):
        meta_path = journal.with_suffix(".meta.json")
        journal_mtime = _mtime(journal)
        meta_mtime = _mtime(meta_path)
        if (journal_mtime is None or journal_mtime < cutoff) and (meta_mtime is None or meta_mtime < cutoff):
            continue
        meta = _meta_for(meta_path)
        agent_id = journal.stem.removeprefix("agent-")
        state = _state_for(journal)
        if state.refused:
            ignored[0] += 1
            continue
        payload = _assemble(
            state,
            session_id=agent_id,
            root=root,
            path=journal,
            meta=meta,
            parent_id=parent["id"],
            ledger=ledger,
            registry=registry,
            pricing=pricing,
            now=now,
            probe=probe,
        )
        payload["role"] = "subagent"
        parent["subagents"].append(agent_id)
        sessions.append(payload)
        edges.append({"from": parent["id"], "to": agent_id, "kind": "spawned"})


def _totals(sessions: list[dict[str, Any]]) -> dict[str, Any]:
    by_provider: dict[str, int] = {}
    for session in sessions:
        provider = session["model"]["provider"]
        if provider:
            by_provider[provider] = by_provider.get(provider, 0) + 1
    costs = [session["usage"]["cost_usd"] for session in sessions if session["turns"]["count"]]
    cost_usd = (
        round(sum(cost for cost in costs if cost is not None), 6)
        if costs and all(cost is not None for cost in costs)
        else None
    )
    return {
        "live": sum(1 for session in sessions if session["liveness"] in ("active", "waiting")),
        "subagents": sum(1 for session in sessions if session["role"] == "subagent"),
        "by_provider": by_provider,
        "cost_usd": cost_usd,
    }
