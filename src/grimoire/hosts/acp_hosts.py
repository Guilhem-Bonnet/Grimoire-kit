"""Quel hôte parle au chat de l'orchestrateur, et dans quel mode (ACP3).

Trois modes, un seul choix par projet :

* ``acp`` — l'agent de l'hôte tourne en sous-processus et répond en direct (:mod:`grimoire.acp` :
  protocole ACP, ou flux JSON de Claude Code sans rien installer de plus) ;
* ``kanban`` — repli pour un hôte sans interface externe (Copilot dans VS Code) : le chat
  écrit une consigne sur une tâche, les sessions y répondent par leurs notes. En différé,
  mais disponible partout.

Le réglage est un fichier du runtime (``_grimoire-runtime-output/cockpit/chat-host.json``),
pas la config du projet : c'est une préférence de poste, réversible, que le cockpit pose.
Sans réglage, l'hôte détecté (:func:`grimoire.hosts.detection.resolve_enabled_hosts`) sert.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from grimoire.bridges.schemas import HostId
from grimoire.core.fsio import atomic_write
from grimoire.hosts.capabilities import HostProfile, all_profiles, profile_for, resolve_host
from grimoire.hosts.detection import alias_for_host, resolve_enabled_hosts

if TYPE_CHECKING:
    from grimoire.acp import AgentOffer

__all__ = [
    "HOST_ENV",
    "KANBAN",
    "AcpHostChoice",
    "acp_availability",
    "acp_usable",
    "chat_command",
    "chosen_alias",
    "chosen_model",
    "clear_probe_cache",
    "default_alias",
    "host_choices",
    "install_hint",
    "keep_model",
    "no_host_reason",
    "offer_of",
    "other_usable_hosts",
    "set_chosen_alias",
    "set_chosen_model",
    "start_failure_remedy",
    "usable_map",
]

#: Hôte forcé par l'environnement (``grimoire chat --host`` et les tests) ; passe avant le réglage.
HOST_ENV = "GRIMOIRE_CHAT_HOST"
#: Pseudo-hôte : le chat écrit dans le kanban au lieu de lancer un agent.
KANBAN = "kanban"
SETTING_RELPATH = Path("_grimoire-runtime-output") / "cockpit" / "chat-host.json"


@dataclass(frozen=True, slots=True)
class AcpHostChoice:
    """Un hôte proposé au chat : disponible, ou grisé avec sa raison."""

    alias: str
    display_name: str
    mode: str  # "acp" | "kanban"
    available: bool
    reason: str
    command: tuple[str, ...]
    preview: bool
    note: str
    selected: bool = False
    detected: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "alias": self.alias,
            "display_name": self.display_name,
            "mode": self.mode,
            "available": self.available,
            "reason": self.reason,
            "command": list(self.command),
            "preview": self.preview,
            "note": self.note,
            "selected": self.selected,
            "detected": self.detected,
        }


def chat_command(profile: HostProfile) -> tuple[str, ...]:
    """Ce que le chat lance pour cet hôte : son programme direct s'il est installé, sinon son adaptateur ACP."""
    for command in (profile.direct_command, profile.acp_command):
        if command and shutil.which(command[0]) is not None:
            return command
    return profile.direct_command or profile.acp_command


def acp_availability(profile: HostProfile) -> tuple[bool, str]:
    """``(disponible, raison)`` : l'hôte sait-il parler au chat et est-il installé ?

    Ne lance rien : une recherche dans le ``PATH``, sans coût.
    """
    command = chat_command(profile)
    if not command:
        return False, f"{profile.display_name} n'a pas de mode ACP connu — repli par le kanban"
    launcher = command[0]
    if shutil.which(launcher) is None:
        return False, f"« {launcher} » est introuvable dans le PATH — hôte non installé"
    binary = profile.acp_binary
    if binary and shutil.which(binary) is None:
        return False, f"« {binary} » est introuvable dans le PATH — hôte non installé"
    return True, ""


#: Ce qu'il faut lancer pour installer l'hôte (clé : l'exécutable que le chat cherche dans le PATH). Une commande n'entre
#: ici que si le paquet npm existe au registre public ET que son champ ``bin`` déclare cet exécutable (`npm view <paquet>
#: bin`, lu le 2026-11-26, `claude` le 2026-12-24) ; sinon l'hôte n'a pas de commande et le cockpit dit « voir sa documentation », sans inventer.
#: Cursor (``agent``) et Kimi (``kimi``) ne sont pas des paquets npm vérifiables ici : ils n'ont pas de commande.
INSTALL_HINTS: dict[str, str] = {
    "claude": "npm install -g @anthropic-ai/claude-code",
    "copilot": "npm install -g @github/copilot",
    "codex": "npm install -g @openai/codex",
    "gemini": "npm install -g @google/gemini-cli",
    "opencode": "npm install -g opencode-ai",
}

#: Délai de la sonde ``initialize`` : un hôte qui ne répond pas dans ce temps n'est pas utilisable pour un chat.
PROBE_TIMEOUT_SECONDS = 8.0
#: Un hôte qui répond reste « utilisable » ce temps-là sans être resondé ; un hôte muet est resondé plus tôt, pour
#: que l'installation ou la réparation soit vue sans redémarrer le cockpit.
OK_TTL_SECONDS = 6 * 3600.0
FAIL_TTL_SECONDS = 120.0

#: ``(commande, dossier) -> None`` ; lève :class:`AcpError` si ``initialize`` ne répond pas (même contrat que ``doctor``).
Probe = Callable[[tuple[str, ...], Path], None]

# ``(commande, exécutable résolu, (date, taille)) -> (instant, utilisable, raison)`` : un exécutable remplacé ou
# réinstallé change la clé, donc la sonde est refaite. Gardé en mémoire du processus : jamais écrit sur disque.
_PROBES: dict[tuple[object, ...], tuple[float, bool, str]] = {}
#: Ce que l'agent a annoncé (modèles, paiement) à sa dernière sonde réussie, par commande.
_OFFERS: dict[tuple[str, ...], AgentOffer] = {}
_PROBES_LOCK = threading.Lock()


def clear_probe_cache() -> None:
    """Oublie les sondes gardées (tests, et « Réessayer » du cockpit)."""
    with _PROBES_LOCK:
        _PROBES.clear()
        _OFFERS.clear()


def install_hint(profile: HostProfile) -> str:
    """La commande d'installation de l'hôte, ou ``""`` si on n'en connaît pas."""
    command = profile.direct_command or profile.acp_command
    return INSTALL_HINTS.get(profile.acp_binary or (command[0] if command else ""), "")


def _probe_initialize(command: tuple[str, ...], cwd: Path) -> None:
    from grimoire.acp import probe_agent

    offer = probe_agent(command, cwd, PROBE_TIMEOUT_SECONDS)
    with _PROBES_LOCK:
        _OFFERS[command] = offer


def _short(exc: BaseException) -> str:
    text = " ".join(str(exc).split())
    return text if len(text) <= 160 else text[:159] + "…"


def acp_usable(
    profile: HostProfile, root: Path, *, probe: Probe | None = None, clock: Callable[[], float] = time.monotonic,
    launch: bool = True,
) -> tuple[bool, str]:
    """``(utilisable, raison)`` : l'exécutable est là ET l'agent répond à ``initialize``.

    La recherche dans le ``PATH`` ne suffit pas : un exécutable homonyme (le raccourci ``copilot`` de VS Code, un
    paquet à moitié installé) passe ``shutil.which`` sans parler ACP. ``initialize`` est la sonde de ``grimoire
    doctor`` : rien d'autre n'est envoyé, aucune session, aucun prompt, donc aucun coût de modèle. Le verdict est
    gardé (:data:`OK_TTL_SECONDS` / :data:`FAIL_TTL_SECONDS`) : ouvrir le chat n'en relance pas une à chaque fois.
    Un hôte lancé par ``npx`` n'est jamais sondé (il téléchargerait un paquet) : on s'en tient à son exécutable.
    ``launch=False`` ne lance rien : le verdict déjà gardé, sinon l'exécutable présent suffit (regarder une page).
    """
    available, reason = acp_availability(profile)
    if not available:
        return False, _with_hint(profile, reason)
    command = chat_command(profile)
    if command[0] == "npx":
        return True, ""
    launcher = shutil.which(command[0]) or command[0]
    try:
        info = Path(launcher).stat()
        stamp = (info.st_mtime_ns, info.st_size)  # la date seule est trop grossière sous Windows
    except OSError:
        stamp = (0, 0)
    key = (command, launcher, stamp)
    now = clock()
    with _PROBES_LOCK:
        hit = _PROBES.get(key)
    if hit is not None and now - hit[0] < (OK_TTL_SECONDS if hit[1] else FAIL_TTL_SECONDS):
        return hit[1], hit[2]
    if not launch:
        return True, ""
    from grimoire.acp import AcpError

    try:
        (probe or _probe_initialize)(command, root)
        verdict = (True, "")
    except (AcpError, OSError) as exc:
        verdict = (False, _with_hint(profile, f"« {command[0]} » ne répond pas à initialize — {_short(exc)}"))
    with _PROBES_LOCK:
        _PROBES[key] = (now, *verdict)
    return verdict


def _with_hint(profile: HostProfile, reason: str) -> str:
    hint = install_hint(profile)
    if hint:
        return f"{reason} ; installer ou réparer : `{hint}`"
    return f"{reason} ; installez l'adaptateur ACP de {profile.display_name} (voir sa documentation)"


def usable_map(
    profiles: Sequence[HostProfile], root: Path, *, probe: Probe | None = None, launch: bool = True
) -> dict[HostId, tuple[bool, str]]:
    """:func:`acp_usable` de plusieurs hôtes, les sondes manquantes en parallèle (le plus lent fixe la durée)."""
    if not profiles:
        return {}
    with ThreadPoolExecutor(max_workers=len(profiles)) as pool:
        results = list(pool.map(lambda p: acp_usable(p, root, probe=probe, launch=launch), profiles))
    return {p.host_id: r for p, r in zip(profiles, results, strict=True)}


def _settings(root: Path) -> dict[str, Any]:
    try:
        data = json.loads((root / SETTING_RELPATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_settings(root: Path, settings: dict[str, Any]) -> None:
    atomic_write(root / SETTING_RELPATH, json.dumps(settings, ensure_ascii=False) + "\n")  # remplace un lien, ne le suit pas


def _stored_alias(root: Path) -> str | None:
    value = _settings(root).get("host")
    return value if isinstance(value, str) and _valid(value) else None


def offer_of(alias: str) -> AgentOffer:
    """Les modèles et le paiement annoncés par l'agent de *alias* à sa dernière sonde ; vide s'il ne les dit pas."""
    from grimoire.acp import AgentOffer

    host_id = resolve_host(alias) if alias else None
    if host_id is None:
        return AgentOffer()
    with _PROBES_LOCK:
        return _OFFERS.get(chat_command(profile_for(host_id)), AgentOffer())


#: Un nom de modèle ou d'effort : jamais une option, jamais un caractère que ``cmd.exe`` interprète.
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/\[\]-]{0,99}")


def _name(value: Any) -> str:
    return value if isinstance(value, str) and _NAME.fullmatch(value) else ""


def chosen_model(root: Path) -> tuple[str, str]:
    """``(modèle, effort)`` choisis pour le chat de ce projet ; vide : le défaut de l'agent.

    Relus sur disque, où le dépôt a pu poser autre chose : ce qui n'est pas un nom ne va pas jusqu'à l'agent.
    """
    settings = _settings(root)
    return _name(settings.get("model")), _name(settings.get("effort"))


def set_chosen_model(root: Path, model: str, effort: str = "") -> None:
    """Retient le modèle du chat ; seuls ceux que l'agent annonce sont acceptés, avec un effort qu'ils connaissent."""
    choice = next((m for m in offer_of(chosen_alias(root)).models if m.id == model), None)
    if model and choice is None:
        raise ValueError(f"modèle inconnu de cet agent : {model!r}")
    if effort and (choice is None or effort not in choice.efforts):
        raise ValueError(f"effort inconnu pour ce modèle : {effort!r}")
    keep_model(root, model, effort)


def keep_model(root: Path, model: str, effort: str) -> None:
    """Écrit le choix tel quel : l'appelant l'a vérifié, ou l'agent s'en sert déjà."""
    settings = {k: v for k, v in _settings(root).items() if k not in ("model", "effort")}
    _save_settings(root, settings | {k: v for k, v in (("model", model), ("effort", effort)) if v})


def _valid(alias: str) -> bool:
    return alias == KANBAN or resolve_host(alias) is not None


def _project_hosts(root: Path) -> list[HostProfile]:
    """Les hôtes DU PROJET (``hosts.enabled`` déclaré, sinon détectés) qui déclarent un mode ACP, dans l'ordre."""
    ordered: list[HostProfile] = []
    seen: set[HostId] = set()
    for alias in resolve_enabled_hosts(root):
        host_id = resolve_host(alias)
        if host_id is not None and host_id not in seen and profile_for(host_id).acp_command:
            seen.add(host_id)
            ordered.append(profile_for(host_id))
    return ordered


def default_alias(root: Path, *, probe: Probe | None = None, launch: bool = True) -> str:
    """L'hôte par défaut du chat : le premier hôte DU PROJET dont l'ACP est réellement utilisable, ``""`` sinon.

    Le défaut ne sort jamais des hôtes du projet : un agent seulement installé sur la machine (qu'on n'a pas choisi,
    peut-être jamais configuré) n'est pas pris d'office ; il est PROPOSÉ (:func:`other_usable_hosts`), la personne le
    choisit elle-même. Un hôte « détecté » par ses seuls fichiers mais sans exécutable, ou dont l'exécutable ne parle
    pas ACP, n'est pas utilisable. « Utilisable » : exécutable présent et réponse à ``initialize`` (:func:`acp_usable`),
    verdicts gardés.
    """
    candidates = _project_hosts(root)
    verdicts = usable_map(candidates, root, probe=probe, launch=launch)
    for profile in candidates:
        if verdicts[profile.host_id][0]:
            return alias_for_host(profile.host_id)
    return ""


def _detected_alias(root: Path) -> str:
    return default_alias(root)


def other_usable_hosts(root: Path, *, probe: Probe | None = None, launch: bool = True) -> list[HostProfile]:
    """Les hôtes de la machine qui ne sont PAS ceux du projet mais dont l'ACP répond : des choix à proposer, jamais pris."""
    mine = {p.host_id for p in _project_hosts(root)}
    others = [p for p in all_profiles() if p.acp_command and p.host_id not in mine]
    verdicts = usable_map(others, root, probe=probe, launch=launch)
    return [p for p in others if verdicts[p.host_id][0]]


def no_host_reason(root: Path, *, launch: bool = True) -> str:
    """Pourquoi aucun hôte DU PROJET n'est utilisable et quoi faire (phrase du bandeau du chat et de l'assistant)."""
    mine = _project_hosts(root)
    verdicts = usable_map(mine, root, launch=launch)
    if mine:
        return " ".join(f"{p.display_name} est l'hôte de ce projet, mais {verdicts[p.host_id][1]}." for p in mine)
    first = next((p for p in all_profiles() if p.acp_command and install_hint(p)), None)
    hint = f" Pour en installer un : `{install_hint(first)}` ({first.display_name})." if first else ""
    return "Ce projet ne déclare ni ne détecte aucun hôte d'agent compatible ACP." + hint


def start_failure_remedy(root: Path) -> str:
    """Le geste de réparation à écrire après l'échec du démarrage de l'agent de l'hôte choisi (jamais un chemin)."""
    alias = chosen_alias(root)
    host_id = resolve_host(alias) if alias else None
    if host_id is None:
        return " Choisissez un autre assistant."
    profile = profile_for(host_id)
    hint = install_hint(profile)
    fix = (
        f"installez ou réparez-le : `{hint}`"
        if hint
        else f"installez ou réparez l'adaptateur ACP de {profile.display_name} (voir sa documentation)"
    )
    return f" « {profile.display_name} » ne démarre pas : {fix}, ou choisissez un autre assistant."


def chosen_alias(root: Path, *, launch: bool = True) -> str:
    """L'hôte du chat de *root* : l'environnement, puis le réglage du projet, puis le premier hôte utilisable.

    ``""`` : aucun choix explicite et aucun hôte utilisable (le chat le dit, il ne démarre pas sur un hôte mort).
    """
    forced = os.environ.get(HOST_ENV, "").strip()
    if forced:
        return KANBAN if forced.lower() == KANBAN else forced
    return _stored_alias(root) or default_alias(root, launch=launch)


def set_chosen_alias(root: Path, alias: str) -> str:
    """Pose l'hôte du chat ; ``""`` revient à l'hôte détecté. Rend l'alias canonique en vigueur."""
    value = alias.strip().lower()
    if not value:
        (root / SETTING_RELPATH).unlink(missing_ok=True)
        return _detected_alias(root)
    if not _valid(value):
        raise ValueError(f"hôte inconnu : {alias!r}")
    host_id = resolve_host(value)
    canonical = KANBAN if value == KANBAN else alias_for_host(host_id)  # type: ignore[arg-type]
    _save_settings(root, {"host": canonical})  # un autre agent, d'autres modèles : le modèle choisi repart au défaut
    return canonical


def host_choices(root: Path, *, launch: bool = True) -> list[AcpHostChoice]:
    """Tous les hôtes que le chat sait parler, plus le repli kanban ; les absents portent leur raison."""
    profiles = all_profiles()
    verdicts = usable_map(profiles, root, launch=launch)  # une sonde par hôte installé, en parallèle, gardée ensuite
    detected = default_alias(root, launch=launch)
    forced = os.environ.get(HOST_ENV, "").strip()
    current = (KANBAN if forced.lower() == KANBAN else forced) if forced else (_stored_alias(root) or detected)
    current_id = resolve_host(current) if current else None
    choices: list[AcpHostChoice] = []
    for profile in profiles:
        alias = alias_for_host(profile.host_id)
        available, reason = verdicts[profile.host_id]
        choices.append(
            AcpHostChoice(
                alias=alias,
                display_name=profile.display_name,
                mode="acp",
                available=available,
                reason=reason,
                command=chat_command(profile),
                preview=profile.acp_preview,
                note=profile.acp_note,
                selected=current_id == profile.host_id,
                detected=detected == alias,
            )
        )
    choices.append(
        AcpHostChoice(
            alias=KANBAN,
            display_name="Kanban (en différé)",
            mode="kanban",
            available=True,
            reason="",
            command=(),
            preview=False,
            note="Sans interface externe (Copilot dans VS Code) : le chat dépose une consigne sur une tâche "
            "et affiche les réponses que ses sessions y déposent.",
            selected=current in (KANBAN, ""),  # aucun hôte utilisable : le chat se replie sur le Kanban, et le montre
            detected=detected == KANBAN,
        )
    )
    return choices
