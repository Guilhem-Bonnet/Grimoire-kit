"""Créer, livrer et retirer les agents d'une personne.

Un agent tient dans un fichier court de ``_grimoire/overrides/agents/`` : un nom, une phrase qui dit ce qu'il fait et
quand l'appeler, ce qu'il a le droit de faire, puis ses consignes. ``grimoire add``, l'outil MCP ``grimoire_add_agent``
et l'acceptation d'une proposition passent tous par ici, pour qu'un agent créé soit toujours complet et déjà livré.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable

    from grimoire.hosts.sync import HostSyncOutcome

__all__ = [
    "ALL_TOOLS",
    "AgentCreationError",
    "AgentRemovalError",
    "RemovedAgent",
    "agent_slug",
    "create_agent_file",
    "deliver_agents",
    "remove_agent",
    "undelivered",
]

#: Sûr comme nom de fichier partout, y compris sur un disque qui confond majuscules et minuscules.
AGENT_ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]*")

#: Ce qu'un agent peut faire quand la personne n'a rien limité : autant que l'assistant qui l'appelle.
ALL_TOOLS = "read, search, edit, execute, web"

_DEFAULT_RULES = """\
- Lis les fichiers concernés avant de répondre ou de modifier quoi que ce soit.
- Reste dans ton rôle. Si la demande en sort, dis-le et nomme l'agent qui convient.
- Termine par ce que tu as fait et la façon de le vérifier.

<!-- À compléter : les dossiers, les règles et les exemples que cet agent doit connaître. -->"""


class AgentCreationError(Exception):
    """Un agent refusé, avec sa raison. ``extra`` : les champs que l'outil MCP joint à son erreur."""

    def __init__(self, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.message = message
        self.extra = extra


class AgentRemovalError(Exception):
    """Un retrait refusé ou interrompu ; ``status`` le dit à un programme (``not_found``, ``from_kit``, ``unfinished``)."""

    def __init__(self, message: str, status: str) -> None:
        super().__init__(message)
        self.status = status


def agent_slug(name: str) -> str:
    """« Relecteur SEO » → ``relecteur-seo``. Un chemin (``../x``) ressort tel quel : il sera refusé, pas deviné."""
    if re.search(r"[/\\]|^\.", name.strip()):
        return name
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9_]+", "-", plain.lower()).strip("-_")


def _checked_tools(tools: str) -> str:
    """Les droits demandés ; tous si la personne n'a rien limité, jamais parce que sa liste ne se lit pas."""
    if not tools.strip():
        return ALL_TOOLS
    asked = [verb for verb in re.split(r"[,\s]+", tools.lower()) if verb]
    if unknown := [verb for verb in asked if verb not in ALL_TOOLS.split(", ")]:
        raise AgentCreationError(f"Droit inconnu : {', '.join(unknown)}. Au choix : {ALL_TOOLS}.")
    if not asked:
        raise AgentCreationError(f"Aucun droit dans « {tools} ». Au choix : {ALL_TOOLS}.")
    return ", ".join(asked)


def create_agent_file(
    project_root: Path, name: str, *, description: str, instructions: str = "", tools: str = "", dry_run: bool = False
) -> dict[str, Any]:
    """Écrit la fiche de l'agent, complète. Lève :class:`AgentCreationError` sans rien laisser derrière.

    *description* : une phrase, ce que fait l'agent et quand l'appeler. C'est elle que l'assistant lit pour le choisir.
    *dry_run* : les mêmes refus, et rien d'écrit.
    """
    from grimoire.core import layout

    agent_id = agent_slug(name)
    if not AGENT_ID_RE.fullmatch(agent_id):
        raise AgentCreationError(f"Nom d'agent impossible : {name!r}. Prends des lettres, des chiffres et des tirets.")
    sentence = " ".join(description.split())
    if not sentence:
        raise AgentCreationError("Il manque une phrase : ce que fait cet agent, et quand l'appeler.")
    allowed = _checked_tools(tools)
    target = project_root.resolve()
    if not (target / "project-context.yaml").is_file():
        raise AgentCreationError("Aucun projet Grimoire ici : project-context.yaml est absent.")
    if known := layout.installed_agents(target).get(agent_id):
        raise AgentCreationError(f"L'agent {agent_id} existe déjà : {known[1]}", agent_id=agent_id, path=str(known[1]))

    dest = layout.overrides_dir(target) / layout.AGENTS_SUBDIR / f"{agent_id}.md"
    where = f"{layout.OVERRIDES_DIR}/{layout.AGENTS_SUBDIR}/{agent_id}.md"
    if os.path.lexists(dest):
        raise AgentCreationError(f"{where} existe déjà, mais n'est pas la fiche d'un agent {agent_id}. Ouvre-le, ou prends un autre nom.", path=where)
    card = (
        f'---\nname: "{agent_id}"\ndescription: {json.dumps(sentence, ensure_ascii=False)}\ntools: "{allowed}"\n---\n\n'
        f"Tu es l'agent « {agent_id} » de ce projet. {sentence.rstrip('.')}.\n\n{instructions.strip() or _DEFAULT_RULES}\n"
    )
    try:
        raw = card.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise AgentCreationError("Ta phrase ou tes consignes contiennent un caractère illisible : récris-les.") from exc
    if not dry_run:
        _write_new(dest, raw, where)
    return {"status": "created", "agent_id": agent_id, "path": str(dest), "tier": "overrides"}


def _write_new(dest: Path, raw: bytes, where: str) -> None:
    """Écrit un fichier qui n'existe pas encore : jamais par-dessus un autre, jamais à moitié."""
    created = False
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("xb") as card:
            created = True
            card.write(raw)
    except OSError as exc:
        if created:
            with contextlib.suppress(OSError):
                dest.unlink()
        raise AgentCreationError(f"Je n'ai pas pu écrire {where} : {exc.strerror or exc}.") from exc


def _refresh_agent_map(target: Path) -> None:
    """Met à jour la liste des agents dans la fiche de la persona d'entrée, comme ``grimoire up`` ; le reste ne bouge pas.

    Si la personne a sa propre copie de cette fiche, seules les lignes des agents arrivés ou partis y changent.
    """
    from grimoire.cli.cmd_up import kit_refresh_plan
    from grimoire.core import layout
    from grimoire.core.agent_map import follow_agent_map, with_agent_map
    from grimoire.core.integrity import AGENT_TAG_RE
    from grimoire.core.override_drift import renew_old_stamps

    renew_old_stamps(target)
    installed = layout.installed_agents(target)
    for copy in kit_refresh_plan(target).copies:
        rows = (copy.render_vars or {}).get("agent_routing_map")
        if not rows or not copy.dst.is_file():
            continue
        # Un projet en retard d'une mise à jour n'a pas encore les nouveaux agents du kit : ils n'y sont pas annoncés.
        here = [row for row in rows.splitlines() if set(AGENT_TAG_RE.findall(row)) <= installed.keys()]
        before = copy.dst.read_text(encoding="utf-8")
        after = with_agent_map(before, "\n".join(here))
        if after == before:
            continue
        own = layout.overrides_dir(target) / layout.AGENTS_SUBDIR / copy.dst.name
        if own.is_file():
            text = own.read_bytes().decode("utf-8")  # en octets : ses fins de ligne restent les siennes
            own.write_bytes(follow_agent_map(text, before, after).encode("utf-8"))
        copy.dst.write_text(after, encoding="utf-8")


def deliver_agents(project_root: Path) -> HostSyncOutcome:
    """Fait connaître les agents du projet à la persona d'entrée, puis aux assistants. Ne lève rien : voir :func:`undelivered`."""
    from grimoire.core.exceptions import GrimoireError
    from grimoire.hosts.sync import HostSyncOutcome, sync_host_surfaces

    target = project_root.resolve()
    try:
        _refresh_agent_map(target)
    except (OSError, UnicodeError, GrimoireError) as exc:
        return HostSyncOutcome(error=str(exc))
    return sync_host_surfaces(target)


def undelivered(outcome: HostSyncOutcome) -> str:
    """Ce qui n'est pas arrivé jusqu'aux assistants, et quoi faire ; vide quand tout est à jour."""
    from grimoire.hosts.emitters.base import conflict_path

    if outcome.error:
        return "Tes assistants ne sont pas encore au courant : lance grimoire up."
    if not outcome.conflicts:
        return ""
    paths = ", ".join(conflict_path(label) for label in outcome.conflicts)
    those = "ces fichiers" if len(outcome.conflicts) > 1 else "ce fichier"
    return (
        f"Grimoire n'a pas mis à jour {paths}, pour ne pas écraser ta version. "
        f"Si tu préfères celle de Grimoire, supprime {those}, puis lance grimoire up."
    )


@dataclass(frozen=True, slots=True)
class RemovedAgent:
    """Ce que :func:`remove_agent` a fait."""

    #: ``removed`` ; ``restored`` : l'agent de Grimoire du même nom reprend sa place ; ``undeclared`` : seul son nom
    #: restait dans la configuration ; ``released`` : un agent de Grimoire que la configuration demandait de garder.
    status: str
    agent_id: str
    moved: tuple[str, ...] = ()
    #: Les copies que la personne a écrites ou modifiées chez un assistant : elles restent, et montrent encore l'agent.
    left: tuple[str, ...] = ()


def _undeclare(target: Path, agent_id: str, *, dry_run: bool) -> bool:
    """Retire *agent_id* de ``agents.custom_agents``, s'il y est ; les commentaires du fichier restent."""
    from grimoire.tools._common import load_yaml_roundtrip, save_yaml

    path = target / "project-context.yaml"
    data = load_yaml_roundtrip(path)
    declared = (data.get("agents") or {}).get("custom_agents") if isinstance(data, dict) else None
    if not declared or agent_id not in declared:
        return False
    if not dry_run:
        declared.remove(agent_id)
        save_yaml(data, path)
    return True


def remove_agent(project_root: Path, name: str, *, dry_run: bool = False) -> RemovedAgent:
    """Range la fiche de l'agent et ses copies chez les assistants ; rien n'est supprimé.

    Interrompu (un dossier protégé), il se reprend : la même commande range ce qui reste.
    """
    from grimoire.core import layout
    from grimoire.core.integrity import HOST_AGENT_DIRS, host_copies

    target = project_root.resolve()
    installed, copies = layout.installed_agents(target), host_copies(target)
    agent_id = name if name in installed else agent_slug(name)
    _, card = installed.get(agent_id, ("", None))
    if card is None and agent_id not in copies:
        for declared in (name, agent_id):
            if _undeclare(target, declared, dry_run=dry_run):
                return RemovedAgent("undeclared", declared)
        raise AgentRemovalError(f"Aucun agent {name} dans ce projet.", "not_found")
    if card and layout.is_kit_owned(target, card):
        if _undeclare(target, agent_id, dry_run=dry_run):
            return RemovedAgent("released", agent_id)
        raise AgentRemovalError(
            f"{agent_id} vient avec l'équipe d'agents du projet. Pour changer d'équipe : grimoire up -a <équipe>", "from_kit"
        )

    own = (card,) if card else ()
    if (layout.kit_dir(target) / layout.AGENTS_SUBDIR / f"{agent_id}.md").is_file():
        gone = RemovedAgent("restored", agent_id, _relative(target, own))
    else:
        going = (*own, *copies.get(agent_id, ()))
        shown = [target / tree / f"{agent_id}{suffix}" for tree, suffix in HOST_AGENT_DIRS]
        left = [path for path in shown if path.is_file() and path not in going]
        gone = RemovedAgent("removed", agent_id, _relative(target, going), _relative(target, left))
    if not dry_run:
        _put_away(target, gone)
        _undeclare(target, agent_id, dry_run=False)
    return gone


def _relative(target: Path, paths: Iterable[Path]) -> tuple[str, ...]:
    return tuple(path.relative_to(target).as_posix() for path in paths)


def _put_away(target: Path, gone: RemovedAgent) -> None:
    from grimoire.tools.project_upgrade import OrphanAgent, OrphanReport, archive_orphans

    going = OrphanAgent(name=gone.agent_id, paths=tuple(target / path for path in gone.moved))
    try:
        archive_orphans(
            target,
            OrphanReport(orphans=[going]),
            why="Retirés avec `grimoire remove`.",
            take_back="Pour en reprendre un : remets son fichier dans `_grimoire/overrides/agents/`, puis lance `grimoire up`.",
        )
    except OSError as exc:
        stuck = next((path for path in gone.moved if (target / path).exists()), str(exc.filename))
        raise AgentRemovalError(
            f"Je n'ai pas pu ranger {stuck} ({exc.strerror or exc}). Vérifie que tu peux modifier ce fichier et son dossier, "
            f"puis relance grimoire remove {gone.agent_id}.",
            "unfinished",
        ) from exc
