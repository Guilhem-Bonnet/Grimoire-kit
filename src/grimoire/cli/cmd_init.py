"""Enhanced ``grimoire init`` — interactive wizard + full scaffolding.

Stack detection, archetype resolution, memory composition, scaffolding. What
can be chosen lives in :mod:`grimoire.cli.install_choices`, what the command
answers in :mod:`grimoire.cli.install_report`.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from functools import partial
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.markup import escape

from grimoire.cli.init_memory import memory_step_summary
from grimoire.cli.init_questions import (
    DOMAIN_QUESTION,
    STACK_QUESTION,
    WHO_QUESTION,
    Answers,
    Deduction,
    Question,
    answers_to_scan,
    apply_adjustment,
    deduce,
    parse_choice,
    prefill,
)
from grimoire.cli.install_choices import check_choices, split_names
from grimoire.cli.install_files import Placed, TooManyFilesError, look, rehearse
from grimoire.cli.install_report import (
    InstallFacts,
    assistants_of,
    counted,
    named_teams,
    recognised_in,
    render_install,
    say,
    say_rows,
)
from grimoire.cli.prompts import Confirm, Prompt
from grimoire.core.archetype_resolver import ArchetypeResolver, ResolvedArchetype
from grimoire.core.expertises import detect_expertises
from grimoire.core.layout import INSTALLING, NOT_A_PROJECT, holds_every_project
from grimoire.core.scaffold import ProjectScaffolder, ScaffoldResult
from grimoire.core.scanner import ScanResult, StackScanner
from grimoire.hosts.sync import sync_host_surfaces
from grimoire.memory import profiles as memory_profiles

logger = logging.getLogger(__name__)

console = Console(stderr=True)


_QDRANT_DEFAULT_URL = "http://localhost:6333"
_WEAVIATE_DEFAULT_URL = "http://localhost:8080"
_OLLAMA_DEFAULT_URL = "http://localhost:11434"
_QDRANT_COMPOSE_FILE = "docker-compose.memory.yml"

# ── Lite profile (issue Grimoire-kit#552, phase 2 lot 2.6) ─────────────────────

_TEST_DIR_MARKERS = ("tests", "test", "spec", "__tests__")


def _looks_like_a_playground(target: Path) -> bool:
    """True when *target* has neither a CI config nor a test suite.

    A light, top-level-only heuristic — no recursive scan — used solely to
    surface the ``--lite`` suggestion in the wizard. It never changes what
    gets written; a false negative just means the suggestion isn't shown.
    """
    from grimoire.core.ci_markers import has_ci

    if has_ci(target):
        return False
    for name in _TEST_DIR_MARKERS:
        candidate = target / name
        if candidate.is_dir() and any(candidate.iterdir()):
            return False
    return True


# ── Memory backend detection ─────────────────────────────────────────────────

# Un service local répond au SYN en quelques millisecondes (c'est le noyau
# qui répond) ; un port fermé est refusé aussitôt sous Linux/macOS mais pas
# sous Windows (SYN sans réponse) : chaque sonde HTTP y payait ses 2 s, soit
# ~43 s par ``grimoire init -y`` mesurés sur windows-latest (#857).
_LOOPBACK_CONNECT_TIMEOUT = 0.5


def _port_answers(url: str, *, timeout: float = _LOOPBACK_CONNECT_TIMEOUT) -> bool:
    """Vrai si quelque chose écoute sur le port de *url* — un ``connect`` TCP borné, rien de plus."""
    parsed = urllib.parse.urlparse(url)
    try:
        with socket.create_connection((parsed.hostname or "localhost", parsed.port or 80), timeout=timeout):
            return True
    except (OSError, ValueError):
        return False


def _http_ok(url: str, *, timeout: float = 2.0) -> bool:
    """Return True when a local HTTP probe responds successfully."""
    try:
        req = urllib.request.Request(url, method="GET")  # noqa: S310
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            return 200 <= int(resp.status) < 300
    except (OSError, TimeoutError, urllib.error.URLError, urllib.error.HTTPError):
        return False


def _is_qdrant_reachable(qdrant_url: str = _QDRANT_DEFAULT_URL) -> bool:
    """Probe Qdrant's local HTTP API."""
    base = qdrant_url.rstrip("/")
    if not _port_answers(base):
        return False
    return any(_http_ok(f"{base}{endpoint}") for endpoint in ("/readyz", "/collections", "/healthz"))


def _is_weaviate_reachable(weaviate_url: str = _WEAVIATE_DEFAULT_URL) -> bool:
    """Probe Weaviate's local HTTP API."""
    base = weaviate_url.rstrip("/")
    if not _port_answers(base):
        return False
    return any(_http_ok(f"{base}{endpoint}") for endpoint in ("/v1/.well-known/ready", "/v1/meta"))


def _is_ollama_reachable(ollama_url: str = _OLLAMA_DEFAULT_URL) -> bool:
    """Probe a local Ollama's HTTP API.

    Named and shaped like :func:`_is_weaviate_reachable` /
    :func:`_is_qdrant_reachable` on purpose: the CI Windows job stalled ~9
    minutes on every ``-y init`` call that left this probe unmocked,
    precisely because it used to be an inline ``_http_ok(...)`` call with
    nothing to patch it by — a test could stub the other two services but
    not this one (see ``tests/test_cmd_init.py::_stub_unreachable_memory_services``).
    """
    base = ollama_url.rstrip("/")
    return _port_answers(base) and _http_ok(f"{base}/api/tags")


def detect_memory_backend() -> str:
    """Probe localhost for a Memory OS service running on this machine.

    Purely informational (issue Grimoire-kit#496) — it no longer decides
    ``init``'s backend. A project without an explicit ``--backend`` always
    falls back to an isolated default; what this function finds is only
    *suggested* in the report / offered as an explicit question in the
    interactive wizard, never attached to silently.

    Returns ``"qdrant-server"`` (not ``"qdrant-local"``) for a *reachable
    Qdrant HTTP server* — the two used to share the same string despite
    meaning opposite things: a server actually running on this machine
    versus the embedded, file-only backend with nothing to reach at all.
    Confirming this suggestion attaches to the real server (``qdrant_url``
    included via :data:`grimoire.memory.profiles.BACKEND_CONNECTION`); the
    old, colliding name would have silently created a second, unrelated
    embedded store instead.
    """
    if _is_weaviate_reachable():
        return "weaviate-server"

    if _is_qdrant_reachable():
        return "qdrant-server"

    if _is_ollama_reachable():
        return "ollama"

    return "local"


#: Human-readable label for a service `detect_memory_backend()` can return,
#: used to build the suggestion line in the report and the wizard's explicit
#: question — never to decide anything on its own.
_DETECTED_SERVICE_LABELS: dict[str, str] = {
    "weaviate-server": f"Weaviate sur {_WEAVIATE_DEFAULT_URL}",
    "qdrant-server": f"Qdrant sur {_QDRANT_DEFAULT_URL}",
    "ollama": f"Ollama sur {_OLLAMA_DEFAULT_URL}",
}


def memory_service_suggestion(detected: str) -> str | None:
    """A one-line suggestion for a detected-but-unattached memory service.

    Returns ``None`` when nothing was detected (``detected == "local"``).
    """
    label = _DETECTED_SERVICE_LABELS.get(detected)
    if label is None:
        return None
    command = memory_profiles.up_command(memory_profiles.DEFAULT_PROFILE)
    return f"trouvé sur cette machine, pas utilisé : {label}. Pour l'utiliser : {command}"


#: Un nom de collection ne sert qu'à un segment de chemin ou un paramètre : ni « / », ni « ? », ni « .. ». Un nom
#: hors de cette forme n'est pas sondé (lu comme vide, comme une sonde en échec).
_SAFE_COLLECTION = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")


def _http_get_json(url: str, *, timeout: float = 2.0) -> dict[str, Any] | None:
    """GET *url* and parse it as JSON, or ``None`` on any failure.

    A probe failure (service down, unexpected payload…) must never look like
    a confirmed empty collection — callers treat ``None`` the same as "cannot
    tell", not as "safe to attach".
    """
    try:
        req = urllib.request.Request(url, method="GET")  # noqa: S310
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            if not (200 <= int(resp.status) < 300):
                return None
            payload = json.loads(resp.read().decode("utf-8"))
    except (OSError, TimeoutError, urllib.error.URLError, urllib.error.HTTPError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _weaviate_collection_has_content(collection: str, *, weaviate_url: str = _WEAVIATE_DEFAULT_URL) -> bool:
    """Whether *collection* already exists on Weaviate and holds objects."""
    from grimoire.memory.backends.weaviate import normalize_weaviate_collection

    name = normalize_weaviate_collection(collection)
    if not _SAFE_COLLECTION.fullmatch(name):
        return False
    base = weaviate_url.rstrip("/")
    query = urllib.parse.urlencode({"class": name, "limit": 1})
    data = _http_get_json(f"{base}/v1/objects?{query}")
    if not data:
        return False
    return bool(data.get("objects"))


def _qdrant_collection_has_content(collection: str, *, qdrant_url: str = _QDRANT_DEFAULT_URL) -> bool:
    """Whether *collection* already exists on Qdrant and holds points."""
    if not _SAFE_COLLECTION.fullmatch(collection):
        return False
    base = qdrant_url.rstrip("/")
    data = _http_get_json(f"{base}/collections/{urllib.parse.quote(collection, safe='')}")
    if not data:
        return False
    result = data.get("result")
    if not isinstance(result, dict):
        return False
    return bool(result.get("points_count") or 0)


def collection_has_content(backend: str, collection: str) -> bool:
    """Best-effort, non-fatal probe: does *collection* already hold data?

    Anything unreachable or ambiguous reads as "empty" — a probe failure must
    never block ``init``; only a *confirmed* non-empty collection does
    (issue Grimoire-kit#496), and only for the backends that actually name a
    shared collection (Weaviate, Qdrant).
    """
    if backend == "weaviate-server":
        return _weaviate_collection_has_content(collection)
    if backend in ("qdrant-local", "qdrant-server"):
        return _qdrant_collection_has_content(collection)
    return False


def _is_docker_available() -> bool:
    """Whether a Docker CLI exists to bring the composed services up."""
    return shutil.which("docker") is not None


def _is_redis_reachable(host: str = "localhost", port: int = 6379) -> bool:
    """Probe a local Redis — the hot-memory layer cannot be composed without one."""
    try:
        with socket.create_connection((host, port), timeout=_LOOPBACK_CONNECT_TIMEOUT):
            return True
    except OSError:
        return False


def machine_capabilities(*, has_egress: bool) -> frozenset[str]:
    """Capability tokens this machine offers to the memory profiles.

    Egress is answered, not probed: a proxy that resolves DNS but blocks the
    model download would make any probe lie.
    """
    tokens = set()
    if has_egress:
        tokens.add(memory_profiles.REQ_EGRESS)
    if _is_docker_available():
        tokens.add(memory_profiles.REQ_DOCKER)
    if _is_redis_reachable():
        tokens.add(memory_profiles.REQ_REDIS)
    return frozenset(tokens)


def _recommend_memory_profile() -> tuple[str, str]:
    """The richest composition this machine can serve, and why.

    Used for both the wizard's Memory step and the express default
    (2026-09-18 decision, revised same day by Guilhem's arbitrage on #619):
    ``complet`` when Docker's daemon actually answers, ``standard`` with a
    local embedding engine but no Docker, ``lexical`` otherwise. Never
    *attaches to a detected service* (issue #496 intact): a ``complet``
    recommendation always writes the kit's own fixed default connection and
    a fresh, project-scoped collection, never a probed URL. Whether the
    missing services also get *started* is a separate, caller-decided
    consent question (see ``start_memory_stack``, ``run_init``) — this only
    ever recommends. Delegates to :mod:`grimoire.tools.memory_setup`, the
    same module ``grimoire memory up`` uses, so the two never drift apart.
    """
    from grimoire.tools.memory_setup import recommend_profile

    return recommend_profile()


def _wait_for_qdrant(qdrant_url: str = _QDRANT_DEFAULT_URL) -> bool:
    """Wait briefly for a freshly started Qdrant service to answer."""
    for _ in range(10):
        if _is_qdrant_reachable(qdrant_url):
            return True
        time.sleep(0.5)
    return False


def _start_qdrant_docker(target: Path) -> tuple[bool, str]:
    """Start the generated Qdrant Docker Compose service."""
    compose_file = target / _QDRANT_COMPOSE_FILE
    if not compose_file.is_file():
        return False, f"{_QDRANT_COMPOSE_FILE} introuvable dans le projet généré."

    try:
        result = subprocess.run(
            ["docker", "compose", "-f", compose_file.name, "up", "-d"],
            cwd=target,
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            timeout=90,
        )
    except FileNotFoundError:
        return False, "Docker CLI introuvable. Lance `docker compose -f docker-compose.memory.yml up -d` après installation."
    except subprocess.TimeoutExpired:
        return False, "Docker Compose n'a pas répondu. Relance `docker compose -f docker-compose.memory.yml up -d`."

    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "erreur inconnue"
        return False, f"Docker Compose a échoué: {detail}"

    if _wait_for_qdrant():
        return True, "Qdrant est démarré sur http://localhost:6333."

    return False, "Docker Compose est lancé, mais Qdrant ne répond pas encore sur http://localhost:6333."


def _git_user_name() -> str:
    """Try to get git user.name, return empty on failure."""
    try:
        result = subprocess.run(
            ["git", "config", "user.name"],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            timeout=5,
        )
        return result.stdout.strip() if result.returncode == 0 else ""
    except Exception:
        return ""


# ── Interactive wizard ───────────────────────────────────────────────────────

#: Ce qu'un profil de mémoire demande à la machine, en mots.
_MISSING_HERE = {
    memory_profiles.REQ_EGRESS: "un accès à Internet",
    memory_profiles.REQ_DOCKER: "Docker",
    memory_profiles.REQ_REDIS: "Redis",
}


def _choose_memory_profile(
    backend: str,
    *,
    offer_qdrant_docker: bool,
    recommended_id: str = "",
    recommended_reason: str = "",
    detected_service: str = "local",
) -> tuple[str, str, bool, bool, bool]:
    """Ask for a memory *composition*, not a backend.

    A project runs several memory layers at once; asking which single backend
    to use left the other six on their defaults forever.  Returns the chosen
    profile id, the backend it runs on, the offline verdict, whether to start
    Qdrant in Docker, and whether to start the full ``complet`` stack now
    (Guilhem's arbitrage on #619, same day as the decision below: the
    question defaults to *yes* — the point of recommending ``complet`` is
    that its potential gets exploited right away, not configured and left
    dormant).

    Only compositions this machine can actually serve are offered — an
    unreachable one is shown with the reason and cannot be selected, because a
    profile that cannot be filled is worse than a smaller one that can.

    ``recommended_id``/``recommended_reason`` (2026-09-18 onboarding decision,
    replacing the ``--lite``-only ``suggest_lite`` heuristic of
    Grimoire-kit#552) name the richest composition
    :func:`grimoire.tools.memory_setup.recommend_profile` found this machine
    can serve — ``complet`` with Docker available, ``standard`` with a local
    embedding engine but no Docker, ``lexical`` as the explained floor.
    Defaults to :data:`memory_profiles.DEFAULT_PROFILE` when left unset.

    ``detected_service`` (issue Grimoire-kit#496) is what
    :func:`detect_memory_backend` found on this machine — never applied on
    its own. When it differs from *backend* (meaning nothing explicit already
    claimed it), this asks a direct yes/no question before letting the
    ``standard`` composition resolve onto it; declining leaves the project on
    *backend* (``lexical`` by default), fully isolated.
    """
    if detected_service not in ("local", backend):
        found = _DETECTED_SERVICE_LABELS.get(detected_service, detected_service)
        if Confirm.ask(
            f"\n  [bold]{found} tourne déjà sur cette machine. L'utiliser pour ce projet ?[/bold]", default=False,
        ):
            backend = detected_service
        else:
            say(console, (
                "  [dim]Ce projet garde sa propre mémoire. Pour changer d'avis : "
                f"{memory_profiles.up_command(memory_profiles.DEFAULT_PROFILE)}[/dim]"
            ))

    # The question is about the network, not about Qdrant: a closed site
    # cannot reach an embedding model, so proposing a container there only
    # produces a store that can never be filled.
    has_egress = True
    if offer_qdrant_docker:
        has_egress = Confirm.ask("\n  [bold]Cette machine a-t-elle accès à Internet ?[/bold]", default=True)

    available = machine_capabilities(has_egress=has_egress)

    say(console, "\n  La mémoire garde ce que les agents apprennent d'une session à l'autre.\n")
    recommended_id = recommended_id or memory_profiles.DEFAULT_PROFILE
    choices: list[str] = []
    default_choice = "1"
    for idx, profile in enumerate(memory_profiles.ordered(), 1):
        key = str(idx)
        unmet = profile.unmet(available)
        if unmet:
            missing = " et ".join(_MISSING_HERE.get(req, req) for req in unmet)
            say(console, f"    [dim]{key}) {profile.label} : {profile.summary}. Pas possible ici, il manque {missing}.[/dim]")
            continue
        choices.append(key)
        advised = ""
        if profile.id == recommended_id:
            default_choice = key
            advised = " [cyan]← conseillé[/cyan]"
        say(console, f"    [bold]{key}[/bold]) {profile.label} : {profile.summary}{advised}")
    if recommended_reason:
        say(console, f"\n  [dim]Ce conseil vient de ta machine : {escape(recommended_reason)}.[/dim]")

    if default_choice not in choices:
        default_choice = choices[0]
    raw = Prompt.ask("  [bold]Ton choix[/bold]", default=default_choice, choices=choices)
    chosen = memory_profiles.ordered()[int(raw) - 1]

    offline = chosen.id == "lexical" and not has_egress
    backend = chosen.resolve_backend(backend)

    # Proposed, never assumed: a container plus its volume is not something to
    # start behind the user's back on a first run.
    # `standard` is the only composition that does not pin its own store, so
    # it is the only one where a container still has to be offered.
    qdrant_docker = False
    if offer_qdrant_docker and has_egress and chosen.id == memory_profiles.DEFAULT_PROFILE:
        qdrant_docker = Confirm.ask(
            "  [bold]Démarrer aussi Qdrant avec Docker, pour chercher par le sens ?[/bold]", default=False,
        )
        if qdrant_docker:
            backend = "qdrant-server"

    # `complet` is the one composition worth exploiting immediately rather
    # than leaving configured-but-dormant: defaults to yes (arbitrage
    # 2026-09-18, Guilhem on #619) — Enter starts Weaviate + Neo4j + Redis
    # via the kit's own compose templates before the wizard even finishes.
    start_stack = False
    if chosen.id == "complet":
        start_stack = Confirm.ask(
            "  [bold]Démarrer ses services maintenant, avec Docker (Weaviate, Neo4j et Redis) ?[/bold]", default=True,
        )
        if not start_stack:
            say(console, f"  [dim]Pour les démarrer plus tard : {memory_profiles.up_command(chosen.id)}[/dim]")

    return chosen.id, backend, offline, qdrant_docker, start_stack


def _ask_question(q: Question, defaults: Answers) -> tuple[str, ...]:
    """Pose une des trois questions, numérotée, et lit une réponse valable.

    La réponse proposée est celle de la détection (issue #888) : Entrée la garde. Une réponse illisible est
    redemandée, jamais remplacée en silence ; au troisième essai, la réponse proposée l'emporte.
    """
    say(console, f"\n  [bold]{q.localized_prompt('fr')}[/bold]")
    default_ids = parse_choice(q, "", defaults)
    default_numbers = ",".join(str(q.index_of(oid)) for oid in default_ids)
    for idx, option in enumerate(q.options, 1):
        label, hint = option.localized("fr")
        seen = " [cyan]← reconnu[/cyan]" if q.id == "stack" and option.id in default_ids else ""
        say(console, f"    [bold]{idx}[/bold]) {label}{f' [dim]({hint})[/dim]' if hint else ''}{seen}")
    if q.multiple:
        say(console, "    [bold]0[/bold]) Aucun")
    label = "Ton choix, ou plusieurs (1,3)" if q.multiple else "Ton choix"
    for _attempt in range(3):
        raw = Prompt.ask(f"  [bold]{label}[/bold]", default=default_numbers or ("0" if q.multiple else "1"))
        try:
            return parse_choice(q, raw, defaults)
        except ValueError as exc:
            say(console, f"  [yellow]{escape(str(exc))}[/yellow]")
    return default_ids


def _deduced_rows(answers: Answers, deduction: Deduction, target: Path) -> list[tuple[str, list[str]]]:
    """Ce que les réponses décident, en lignes du résumé."""
    rows = [
        ("Outils", [", ".join(answers.stacks) or "aucun"]),
        ("Travail", [next(o.localized("fr")[0] for o in WHO_QUESTION.options if o.id == answers.who).lower()]),
        ("Équipe", [named_teams(deduction.archetypes)]),
        ("Contrôle", [f"une preuve avant de fermer une tâche, au niveau {deduction.standard_profile} (posé par grimoire up)"]),
        ("Assistant", [", ".join(assistants_of(target)) or "aucun trouvé"]),
    ]
    if deduction.expertises:
        names = " ".join(deduction.expertises)
        rows.append(("Conseillé", [f"des savoir-faire à ajouter ensuite : [cyan]grimoire expertise add {names}[/cyan]"]))
    return rows


def _run_wizard(
    target: Path,
    scan: ScanResult | None,
    resolved: ResolvedArchetype,
    backend: str,
    *,
    offer_qdrant_docker: bool = False,
    detected_service: str = "local",
) -> dict[str, Any]:
    """Interactive wizard — three questions, deduced archetype (issue #888)."""
    from grimoire.core.config import moa_name_problem

    def step(number: int, title: str) -> None:
        say(console, f"\n[bold cyan]{number}/5 {title}[/bold cyan]")

    say(console, f"\n[bold]Installer Grimoire dans {escape(target.name)}[/bold]")
    say(console, "[dim]Entrée garde la réponse proposée. Rien n'est écrit avant la dernière question.[/dim]")

    step(1, "Le projet")
    found = recognised_in(scan)
    if found:
        say(console, f"  J'ai reconnu : {escape(', '.join(found))}.")
    project_name = Prompt.ask("  [bold]Nom du projet[/bold]", default=target.name)
    git_name = _git_user_name()
    user_name = Prompt.ask("  [bold]Ton nom[/bold]", default=git_name or "Developer")
    moa = Prompt.ask("  [bold]Qui valide les besoins et accepte le résultat ?[/bold]", default=user_name).strip()
    while moa and moa_name_problem(moa):  # un bot ou un compte de service n'est jamais MOA (#1342)
        say(console, f"  [yellow]{escape(moa)} n'est pas une personne.[/yellow] Rien : décider plus tard.")
        moa = Prompt.ask("  [bold]Qui valide les besoins ?[/bold]", default="", show_default=False).strip()

    step(2, "La langue des agents")
    languages = {"1": "Français", "2": "English"}
    for key, label in languages.items():
        say(console, f"    [bold]{key}[/bold]) {label}")
    language = languages[Prompt.ask("  [bold]Ton choix[/bold]", default="1", choices=list(languages))]

    step(3, "La mémoire")
    recommended_id, recommended_reason = _recommend_memory_profile()
    profile_id, backend, offline, qdrant_docker, start_stack = _choose_memory_profile(
        backend,
        offer_qdrant_docker=offer_qdrant_docker,
        recommended_id=recommended_id,
        recommended_reason=recommended_reason,
        detected_service=detected_service,
    )

    # The archetype is deduced, never asked (decision #630): it is the
    # kit's internal vocabulary, not a newcomer's. Detection pre-fills every
    # answer; a best-guess archetype is never pre-filled as if detected.
    step(4, "Ton travail")
    defaults = prefill(scan, resolved)
    answers = Answers(
        stacks=_ask_question(STACK_QUESTION, defaults),
        who=_ask_question(WHO_QUESTION, defaults)[0],
        domain=_ask_question(DOMAIN_QUESTION, defaults)[0],
    )
    extra_expertises = tuple(
        r.id for r in detect_expertises(target) if r.family == "cloud"
    ) if target.is_dir() else ()
    deduction = deduce(answers, extra_expertises=extra_expertises)

    step(5, "Résumé")
    memory_profile = memory_profiles.resolve(profile_id)
    memory_line = f"{memory_profile.label.lower()} : {memory_profile.summary}"

    def summary() -> None:
        say_rows(console, [
            ("Projet", [f"{escape(project_name)}, par {escape(user_name)} ; langue des agents : {language}"]),
            *_deduced_rows(answers, deduction, target),
            ("Mémoire", [memory_line + (" ; Qdrant démarré avec Docker" if qdrant_docker else "")]),
        ])
        say(console, "\n  [dim]Pour changer une réponse, écris par exemple : outils=python,go qui=team domaine=web[/dim]")

    summary()
    while adjust := Prompt.ask("  [bold]Un changement, ou Entrée[/bold]", default="", show_default=False).strip():
        try:
            answers = apply_adjustment(answers, adjust)
        except ValueError as exc:
            say(console, f"  [yellow]{escape(str(exc))}[/yellow]")
            continue
        deduction = deduce(answers, extra_expertises=extra_expertises)
        summary()

    if not Confirm.ask("  [bold]Installer ?[/bold]", default=True):
        raise typer.Abort

    return {
        "project_name": project_name,
        "user_name": user_name,
        "moa": moa,
        "language": language,
        "skill_level": deduction.skill_level,
        "archetypes": list(deduction.archetypes),
        "archetype": deduction.archetype,
        "backend": backend,
        "qdrant_docker": qdrant_docker,
        "offline": offline,
        "memory_profile": profile_id,
        "start_memory_stack": start_stack,
        "needs": list(deduction.needs),
        "standard_profile": deduction.standard_profile,
        "expertises": list(deduction.expertises),
        "answers": answers.to_dict(),
        # What the scaffold must believe about the stack: the confirmed
        # answers, not the raw detection (a declared stack gets its skill).
        "scan": answers_to_scan(answers, scan, target),
    }


# ── Rapports ─────────────────────────────────────────────────────────────────


def brownfield_offer(target: Path) -> dict[str, Any] | None:
    """Proposition (jamais imposée) de documenter un projet qui a déjà du code.

    ``None`` pour un projet neuf, ou quand la base existe déjà.
    """
    from grimoire.core.project_kind import detect_project_kind
    from grimoire.onboarding.brownfield import KNOWLEDGE_JSON

    kind = detect_project_kind(target)
    if kind.kind != "brownfield" or (target / KNOWLEDGE_JSON).is_file():
        return None
    return {"project_kind": kind.to_dict(), "command": "grimoire onboard brownfield",
            "writes": KNOWLEDGE_JSON.parent.as_posix(), "model_calls": 0}


def _display_dry_run(placed: Placed, project_name: str, resolved: ResolvedArchetype) -> None:
    """Ce que ``init`` écrirait : l'équipe, puis chaque fichier, à sa place dans le projet."""
    say(console, f"\n[bold]Ce que grimoire init ferait dans {escape(project_name)}[/bold]\n")
    say(console, f"  Équipe : {escape(named_teams(resolved.archetypes or (resolved.archetype,)))}")
    for title, files in (
        (counted(len(placed.added), "fichier ajouté", "fichiers ajoutés"), placed.added),
        (counted(len(placed.changed), "fichier modifié", "fichiers modifiés"), placed.changed),
    ):
        if files:
            say(console, f"  {title} :")
        for path in files:
            say(console, f"    [dim]{escape(path)}[/dim]")
    say(console, "\nRien n'a été écrit. Pour le faire : la même commande, sans [cyan]--dry-run[/cyan].")


def _display_json(
    target: Path,
    result: ScaffoldResult,
    resolved: ResolvedArchetype,
    scan: ScanResult | None,
    backend: str,
    project_name: str,
    *,
    qdrant_docker: dict[str, Any] | None = None,
    detected_service: str = "local",
    collection: str = "",
    memory_summary: dict[str, Any] | None = None,
    memory_stack_messages: list[str] | None = None,
) -> None:
    """Output JSON result for scripting."""
    data: dict[str, Any] = {
        "ok": True,
        "project": project_name,
        "path": str(target),
        "archetype": resolved.archetype,
        "archetypes": list(resolved.archetypes) if resolved.archetypes else [resolved.archetype],
        "backend": backend,
        "stacks": [d.name for d in scan.stacks] if scan else [],
        "agents": {
            "total": len(result.copied_files),
            "by_category": {},
            "list": result.copied_files,
        },
        "dirs_created": len(result.created_dirs),
        "files_copied": len(result.copied_files),
        "configs_generated": len(result.rendered_files),
    }
    offer = brownfield_offer(target)
    if offer:
        data["onboard"] = offer
    if qdrant_docker is not None:
        data["qdrant_docker"] = qdrant_docker
    if collection:
        data["memory_collection"] = collection
    if detected_service != backend:
        suggestion = memory_service_suggestion(detected_service)
        if suggestion:
            data["memory_detected"] = detected_service
            data["memory_suggestion"] = suggestion
    if memory_summary:
        data["memory_profile"] = memory_summary
    if memory_stack_messages:
        data["memory_stack_started"] = memory_stack_messages
    for label in result.copied_files:
        if "/" in label:
            cat = label.split("/")[0]
            data["agents"]["by_category"].setdefault(cat, []).append(label.split("/", 1)[1])
    typer.echo(json.dumps(data, indent=2))


# ── Main entry point ─────────────────────────────────────────────────────────


def _maybe_register_cockpit(target: Path, project_name: str, *, no_cockpit: bool = False, was_blank: bool = False) -> None:
    """Auto-enrol the freshly scaffolded project in the local cockpit registry.

    Best-effort and non-fatal: a registry write failure never breaks ``init``.
    Opt out with ``--no-cockpit`` (``init``/``up``) or the ``GRIMOIRE_NO_COCKPIT``
    env var — the flag is the explicit, discoverable form the env var never
    had (issue #305): a throwaway project (scratch, ``/tmp``, a recipe) had no
    way to skip enrolment short of remembering an undocumented variable.

    Also refuses silently for a *disposable* target — under the OS temp
    directory, under ``~/.cache`` or ``~/.claude/jobs``, or inside a
    ``.git/grimoire/worktrees/`` tree. Real machine registries have been found
    polluted with such entries: vanished ``tempfile.mkdtemp()`` directories
    from a manual smoke test (#492, seven more found 2026-09-14) and agent
    worktrees/caches (twelve of fifteen entries on 2026-11-12). The guard is
    scoped to this *implicit* side effect of ``init``/``up`` only — explicit
    commands (``grimoire cockpit add``/``create``) are unaffected, since there
    the caller's intent is unambiguous.

    ``was_blank``: nothing was in the folder before this install. Everything an
    assistant could apply from it comes from the kit, so the chat does not ask
    « Fais-tu confiance à ce dossier ? » on the first message. When an agent runs
    the install, the question stays: only a person answers it.
    """
    from grimoire.tools.project_registry import is_disposable_path

    if no_cockpit or os.environ.get("GRIMOIRE_NO_COCKPIT"):
        logger.debug("cockpit auto-enrolment skipped: GRIMOIRE_NO_COCKPIT/--no-cockpit")
        return
    if is_disposable_path(target):
        logger.debug("cockpit auto-enrolment skipped: disposable path (temp/cache/jobs/worktree)")
        return
    from grimoire.core.standard_state import agent_marker
    from grimoire.tools import folder_trust
    from grimoire.tools.project_registry import register_project

    with contextlib.suppress(OSError):
        register_project(target, project_name, implicit=True)
        if was_blank and not agent_marker():
            folder_trust.trust(target)


def validate_init_flags(archetype: str, backend: str, memory_profile: str) -> None:
    """Refuse une équipe, une mémoire ou un profil inconnu, avec le nom le plus proche."""
    try:
        check_choices(split_names([archetype]), backend, memory_profile)
    except ValueError as exc:
        say(console, f"[red]{escape(str(exc))}[/red]")
        raise typer.Exit(1) from exc


def run_init(
    ctx: typer.Context,
    target: Path,
    *,
    name: str = "",
    archetype: str = "",
    backend: str = "auto",
    force: bool = False,
    dry_run: bool = False,
    qdrant_docker: bool = False,
    memory_profile: str = "",
    no_cockpit: bool = False,
    lite: bool = False,
    memory_collection: str = "",
    interactive: bool = False,
    memory_stack: str = "",
    report: bool = True,
) -> InstallFacts | None:
    """Execute the enhanced init flow: scan → resolve → wizard → scaffold → report.

    Returns what was understood and installed (``None`` after a dry run);
    ``report=False`` leaves the telling to the caller — ``grimoire up`` has more
    to say than ``init`` alone.

    ``lite`` (``--lite``/``--profile lite``) is deprecated and kept only for
    backward compatibility: the light profile no longer exists (the installed
    experience is complete; the core adapts to each task), so it no longer
    changes anything here — the caller (``grimoire init``) already printed
    the deprecation notice. ``memory_stack == "up"`` is the explicit consent
    to start (Docker) the memory profile's missing services — see the Memory
    step below.
    """
    from grimoire.core.config import moa_name_problem

    target = target.resolve()
    fmt = (ctx.obj or {}).get("output", "text")
    yes = (ctx.obj or {}).get("yes", False)

    # Same opt-out as `--no-cockpit`, resolved once so every downstream
    # consumer (Next Steps panel, not just the registry write) agrees
    # (#617 review). `lite` sets nothing here anymore (deprecated, inert).
    no_cockpit = no_cockpit or bool(os.environ.get("GRIMOIRE_NO_COCKPIT"))

    if memory_profile and not memory_profiles.is_known(memory_profile):
        if fmt == "json":
            typer.echo(json.dumps({"ok": False, "error": f"unknown memory profile: {memory_profile}"}, indent=2))
        else:
            validate_init_flags("", "auto", memory_profile)
        raise typer.Exit(1)

    # Check existing project
    config_file = target / "project-context.yaml"
    installing = target / INSTALLING
    if holds_every_project(target) and not config_file.exists():
        if fmt == "json":
            typer.echo(json.dumps({"ok": False, "error": NOT_A_PROJECT}, indent=2, ensure_ascii=False))
        else:
            say(console, f"[yellow]{NOT_A_PROJECT}[/yellow]")
        raise typer.Exit(1)
    if config_file.exists() and not force and not installing.exists():
        if fmt == "json":
            typer.echo(json.dumps({"ok": False, "error": "project-context.yaml already exists"}, indent=2))
        else:
            say(console, (
                f"[yellow]Grimoire est déjà installé dans {escape(str(target))}.[/yellow]\n"
                "  Le remettre à jour, ou changer d'équipe : [cyan]grimoire up[/cyan]\n"
                "  Tout reprendre de zéro, réglages compris : [cyan]grimoire init --force[/cyan]"
            ))
        raise typer.Exit(1)

    from grimoire.tools.folder_trust import is_blank

    was_blank = is_blank(target)
    target.mkdir(parents=True, exist_ok=True)
    before = look(target)

    # Phase 1: Scan
    scanner = StackScanner(target)
    scan = scanner.scan()

    # Phase 2: Resolve backend
    requested_backend = backend
    qdrant_docker_requested = qdrant_docker
    has_tty = sys.stdin.isatty()
    is_interactive = (has_tty or interactive) and not yes and fmt != "json"
    # Detection is purely informational from here on (issue Grimoire-kit#496):
    # it used to decide the backend outright, silently attaching a fresh
    # project to whatever memory service happened to already be running on
    # the host — a shared collection, another project's memory. It is now
    # only *suggested* in the report, or offered as an explicit question in
    # the interactive wizard (`_choose_memory_profile`) — never applied by
    # `-y` or any other non-interactive call. Only probed when the backend is
    # actually left undecided — an explicit `--backend` needs no network
    # round-trip to be honored.
    detected_service = "local"
    memory_default_reason = ""
    if qdrant_docker_requested:
        backend = "qdrant-server"
    elif backend == "auto":
        detected_service = detect_memory_backend()
        backend = "lexical"
        # Onboarding decision 2026-09-18 (PR2, arbitrage #619): the express path applies
        # the richest composition this machine can serve — `complet` included — never a
        # service merely *found* running (#496: a `complet` recommendation always writes the
        # kit's own default, a fresh project-scoped collection). Whether the missing services
        # get *started* is the separate consent question below (``start_memory_stack_consent``).
        if not memory_profile and not is_interactive:
            memory_profile, memory_default_reason = _recommend_memory_profile()
            if memory_profile == "standard":
                backend = "qdrant-local"
    elif not memory_profile:
        # #619 review: a pinning `--backend` must not leave this empty (no-op below).
        inferred = memory_profiles.infer(backend, offline=False)
        if inferred.id != memory_profiles.DEFAULT_PROFILE:
            memory_profile = "complet" if _is_redis_reachable() else inferred.id
    # A composition that pins its own services decides the backend: asking for
    # `graphe` and landing on the detected qdrant would produce a config whose
    # graph layers point at a store that is not there.
    if memory_profile:
        backend = memory_profiles.resolve(memory_profile).resolve_backend(backend)

    # Phase 3: Resolve archetype
    resolver = ArchetypeResolver()
    # Parse comma-separated archetypes from CLI
    archetypes_override: list[str] | None = None
    if archetype:
        archetypes_override = [a.strip() for a in archetype.split(",") if a.strip()]
    resolved = resolver.resolve(
        scan,
        backend=backend,
        archetypes_override=archetypes_override,
    )

    # Phase 4: Interactive wizard or express mode
    project_name = name or target.name
    git_name = _git_user_name()
    user_name = git_name or "Developer"
    # MOA (#1342) : sans question possible, le nom git est le seul humain connu ; sans lui (ou si c'est un bot),
    # la section reste absente et `grimoire doctor` avertit plutôt que d'inventer un nom. Deviné, il n'est pas
    # confirmé : la section est écrite avec le gate d'exigence en `warn` (M3), jamais `block`.
    moa = git_name
    moa_confirmed = False
    language = "Français"
    skill_level = "intermediate"
    offline = False

    offer_qdrant_docker = requested_backend == "auto" and detected_service == "local"

    # Onboarding audit 2026-09-18, constat #1: without a real TTY, bare
    # `grimoire init` (no `-y`) used to run the express path in total
    # silence — indistinguishable from `-y` in its own output, with no sign
    # a choice was ever taken away. Named here, once, before the branch that
    # decides whether the wizard actually runs.
    if not is_interactive and not yes and not dry_run and fmt != "json" and not has_tty:
        say(console, (
            "[yellow]mode non interactif, équivalent à -y[/yellow] : aucune question posée. "
            "Pour choisir toi-même : [cyan]grimoire init --interactive[/cyan]"
        ))

    start_memory_stack_consent = False
    if is_interactive and not dry_run:
        wizard_result = _run_wizard(
            target,
            scan,
            resolved,
            backend,
            offer_qdrant_docker=offer_qdrant_docker,
            detected_service=detected_service,
        )
        project_name = wizard_result["project_name"]
        user_name = wizard_result["user_name"]
        moa = str(wizard_result.get("moa", ""))
        moa_confirmed = bool(moa)  # un humain l'a saisie ou acceptée à l'écran
        language = wizard_result["language"]
        skill_level = wizard_result["skill_level"]
        offline = bool(wizard_result.get("offline", False))
        memory_profile = str(wizard_result.get("memory_profile", memory_profile))
        qdrant_docker_requested = qdrant_docker_requested or bool(wizard_result.get("qdrant_docker", False))
        start_memory_stack_consent = bool(wizard_result.get("start_memory_stack", False))
        # The three questions decided the archetype(s) and confirmed the
        # stack (#888): re-resolve on the confirmed stack, always, so the
        # stack agents and skills follow the answers, not the raw scan.
        scan = wizard_result.get("scan", scan)
        new_archetypes = wizard_result.get("archetypes", [wizard_result.get("archetype", "minimal")])
        backend = wizard_result["backend"]
        resolved = resolver.resolve(scan, backend=backend, archetypes_override=new_archetypes)
        # `grimoire up --interactive` reads the deduced needs when no
        # `--needs` was given: the standard profile the wizard announced.
        if ctx.obj is not None:
            ctx.obj["init_deduced_needs"] = list(wizard_result.get("needs", []))
    elif memory_profile and memory_profiles.REQ_DOCKER in memory_profiles.resolve(memory_profile).requires:
        # Consent to *start* (arbitrage #619), via `requires` so a `graphe` derived above gets it too.
        start_memory_stack_consent = yes or memory_stack == "up"

    # Phase 4.5: Name the collection by project (issue Grimoire-kit#496) — a
    # shared backend used to get the fixed config default (or a hardcoded
    # `GrimoireMemory`), so every project on the same machine landed on the
    # very same collection. Only applies to backends that actually name one;
    # `local`/`lexical` already live under this project's own directory.
    collection_prefix = ""
    explicit_collection = memory_collection.strip()
    if backend in memory_profiles.VECTOR_BACKENDS:
        from grimoire.memory.taxonomy import slugify

        collection_prefix = explicit_collection or slugify(project_name, default="grimoire")
        if not explicit_collection and collection_has_content(backend, collection_prefix):
            message = (
                f"La collection « {collection_prefix} » existe déjà sur {backend} et n'est pas "
                "vide. Relance avec --memory-collection <nom> pour t'y attacher "
                "explicitement — sans cette option, `grimoire init` n'attache jamais un "
                "projet neuf à une collection déjà peuplée."
            )
            if fmt == "json":
                typer.echo(json.dumps({"ok": False, "error": message}, indent=2))
            else:
                console.print(f"[red]{message}[/red]")
            raise typer.Exit(1)

    # Phase 5: Plan
    scaffolder_for = partial(
        ProjectScaffolder,
        project_name=project_name,
        user_name=user_name,
        language=language,
        skill_level=skill_level,
        scan=scan,
        resolved=resolved,
        backend=backend,
        offline=offline,
        force=force,
        profile=memory_profile,
        collection_prefix=collection_prefix,
        moa=moa,
        moa_confirmed=moa_confirmed,
    )
    scaffolder = scaffolder_for(target)
    plan = scaffolder.plan()

    # Dry-run — show plan and exit
    if dry_run:
        def install(root: Path) -> None:
            rehearsed = scaffolder_for(root)
            rehearsed.execute(rehearsed.plan())
            sync_host_surfaces(root)

        try:
            placed = rehearse(target, install)
        except TooManyFilesError:
            say(console, "Ce dossier ressemble à ton dossier personnel. Place-toi dans celui de ton projet, puis relance.")
            raise typer.Exit(1) from None
        if fmt == "json":
            typer.echo(json.dumps({
                "dry_run": True,
                "directories": len(plan.directories),
                "copies": len(plan.copies),
                "templates": len(plan.templates),
                "files_added": placed.added,
                "files_changed": placed.changed,
                "archetype": resolved.archetype,
                "archetypes": list(resolved.archetypes) if resolved.archetypes else [resolved.archetype],
                "backend": backend,
                "stacks": [d.name for d in scan.stacks],
                "stack_agents": list(resolved.stack_agents),
                "feature_agents": list(resolved.feature_agents),
                "qdrant_docker": qdrant_docker_requested,
                "memory_collection": collection_prefix,
            }, indent=2))
        else:
            _display_dry_run(placed, project_name, resolved)
        return None

    # Phase 6: Execute
    was_blank = was_blank and is_blank(target)  # the questions took a while: something else may have filled the folder
    installing.parent.mkdir(parents=True, exist_ok=True)
    installing.touch()
    result = scaffolder.execute(plan)
    surfaces = sync_host_surfaces(target)
    if not surfaces.ok:
        say(console, f"[yellow]À savoir :[/yellow] {escape(surfaces.warning)}")
    installing.unlink(missing_ok=True)

    qdrant_docker_started = False
    qdrant_docker_message = ""
    if qdrant_docker_requested:
        if _is_qdrant_reachable():
            qdrant_docker_started = True
            qdrant_docker_message = "Qdrant est déjà disponible sur http://localhost:6333."
        else:
            qdrant_docker_started, qdrant_docker_message = _start_qdrant_docker(target)

    # Phase 6.5: closes the Memory step like `memory up --apply`, plus a
    # structural health check (no embedding-model load, that cost belongs to
    # first real use). Containers start only on `start_memory_stack_consent`.
    memory_stack_messages: list[str] = []
    if start_memory_stack_consent:
        from grimoire.core.exceptions import GrimoireRuntimeError
        from grimoire.tools.memory_setup import start_memory_stack

        try:
            memory_stack_messages = start_memory_stack(memory_profile, target)
        except GrimoireRuntimeError as exc:
            # Named refusal, not a traceback, for given consent (#619 review).
            if fmt == "json":
                typer.echo(json.dumps({"ok": False, "error": str(exc)}, indent=2))
            else:
                console.print(f"[red]{exc}[/red]")
            raise typer.Exit(1) from exc
        if fmt != "json":
            for message in memory_stack_messages:
                console.print(f"[dim]{message}[/dim]")

    memory_summary = memory_step_summary(
        target, applied_profile=memory_profile or "lexical", reason=memory_default_reason,
    )

    # Phase 7: Report
    if fmt == "json":
        docker_status = None
        if qdrant_docker_requested:
            docker_status = {
                "requested": True,
                "started": qdrant_docker_started,
                "message": qdrant_docker_message,
            }
        _display_json(
            target,
            result,
            resolved,
            scan,
            backend,
            project_name,
            qdrant_docker=docker_status,
            detected_service=detected_service,
            collection=collection_prefix,
            memory_summary=memory_summary,
            memory_stack_messages=memory_stack_messages,
        )
    suggestion = memory_service_suggestion(detected_service) if detected_service != backend else None
    facts = InstallFacts(
        name=project_name,
        teams=tuple(resolved.archetypes or (resolved.archetype,)),
        team_guessed=resolved.is_best_guess and not resolved.is_composite,
        recognised=recognised_in(scan),
        assistants=assistants_of(target),
        memory=memory_summary,
        memory_notes=tuple(filter(None, (qdrant_docker_message, suggestion))),
        approver="" if moa_confirmed or not moa or moa_name_problem(moa) else moa,
        existing_code=brownfield_offer(target) is not None,
        cockpit=not no_cockpit,
        root=target,
        before=before,
    )
    if report and fmt != "json":
        render_install(facts, console)

    _maybe_register_cockpit(target, project_name, no_cockpit=no_cockpit, was_blank=was_blank)
    if is_interactive and facts.existing_code and Confirm.ask(
        "\n[bold]Décrire ton code aux agents maintenant, sans appeler d'IA ?[/bold]", default=False,
    ):
        from grimoire.cli.cmd_onboard import brownfield

        brownfield(target, check=False, as_json=False, no_memory=False)
    return facts


