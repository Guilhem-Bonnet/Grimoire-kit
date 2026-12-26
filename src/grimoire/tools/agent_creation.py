"""Créer, livrer et retirer les agents d'une personne.

Un agent tient dans un fichier court de ``_grimoire/overrides/agents/`` : un nom, une phrase qui dit ce qu'il fait et
quand l'appeler, ce qu'il a le droit de faire, puis ses consignes. ``grimoire add``, l'outil MCP ``grimoire_add_agent``
et l'acceptation d'une proposition passent tous par ici, pour qu'un agent créé soit toujours complet et déjà livré.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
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
]

#: Sûr comme nom de fichier et comme identifiant YAML.
AGENT_ID_RE = re.compile(r"^[\w-]+$")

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
    """Un retrait refusé ; ``status`` le dit à un programme (``not_found``, ``from_kit``)."""

    def __init__(self, message: str, status: str) -> None:
        super().__init__(message)
        self.status = status


def agent_slug(name: str) -> str:
    """« Relecteur SEO » → ``relecteur-seo``. Un chemin (``../x``) ressort tel quel : il sera refusé, pas deviné."""
    if re.search(r"[/\\]|^\.", name.strip()):
        return name
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9_]+", "-", plain.lower()).strip("-")


def _checked_tools(tools: str) -> str:
    asked = [verb for verb in re.split(r"[,\s]+", tools.lower()) if verb]
    if unknown := [verb for verb in asked if verb not in ALL_TOOLS.split(", ")]:
        raise AgentCreationError(f"Droit inconnu : {', '.join(unknown)}. Au choix : {ALL_TOOLS}.")
    return ", ".join(asked) or ALL_TOOLS


def create_agent_file(
    project_root: Path, agent_id: str, *, description: str, instructions: str = "", tools: str = ALL_TOOLS
) -> dict[str, Any]:
    """Écrit la fiche de l'agent, complète. Lève :class:`AgentCreationError` sans rien laisser derrière.

    *description* : une phrase, ce que fait l'agent et quand l'appeler. C'est elle que l'assistant lit pour le choisir.
    """
    from grimoire.core import layout

    if not AGENT_ID_RE.fullmatch(agent_id):
        raise AgentCreationError(f"Nom d'agent impossible : {agent_id!r}. Prends des lettres, des chiffres et des tirets.")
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
    card = (
        f'---\nname: "{agent_id}"\ndescription: {json.dumps(sentence, ensure_ascii=False)}\ntools: "{allowed}"\n---\n\n'
        f"Tu es l'agent « {agent_id} » de ce projet. {sentence.rstrip('.')}.\n\n{instructions.strip() or _DEFAULT_RULES}\n"
    )
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(card, encoding="utf-8")
    except OSError as exc:
        raise AgentCreationError(str(exc)) from exc
    return {"status": "created", "agent_id": agent_id, "path": str(dest), "tier": "overrides"}


def _refresh_agent_map(target: Path) -> None:
    """Met à jour la liste des agents dans la fiche de la persona d'entrée, comme ``grimoire up`` ; le reste ne bouge pas."""
    from grimoire.cli.cmd_up import kit_refresh_plan
    from grimoire.core import layout
    from grimoire.core.agent_map import with_agent_map
    from grimoire.core.integrity import AGENT_TAG_RE

    installed = layout.installed_agents(target)
    for copy in kit_refresh_plan(target).copies:
        rows = (copy.render_vars or {}).get("agent_routing_map")
        if not rows or not copy.dst.is_file():
            continue
        # Un projet en retard d'une mise à jour n'a pas encore les nouveaux agents du kit : ils n'y sont pas annoncés.
        here = [row for row in rows.splitlines() if set(AGENT_TAG_RE.findall(row)) <= installed.keys()]
        before = copy.dst.read_text(encoding="utf-8")
        after = with_agent_map(before, "\n".join(here))
        if after != before:
            copy.dst.write_text(after, encoding="utf-8")


def deliver_agents(project_root: Path) -> HostSyncOutcome:
    """Fait connaître les agents du projet à la persona d'entrée, puis aux assistants."""
    from grimoire.hosts.sync import sync_host_surfaces

    target = project_root.resolve()
    _refresh_agent_map(target)
    return sync_host_surfaces(target)


@dataclass(frozen=True, slots=True)
class RemovedAgent:
    """Ce que :func:`remove_agent` a fait."""

    #: ``removed`` ; ``restored`` : l'agent de Grimoire du même nom reprend sa place ; ``undeclared`` : seul son nom
    #: restait dans la configuration ; ``released`` : un agent de Grimoire que la configuration demandait de garder.
    status: str
    moved: tuple[str, ...] = ()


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


def remove_agent(project_root: Path, agent_id: str, *, dry_run: bool = False) -> RemovedAgent:
    """Range la fiche de l'agent et ses copies chez les assistants ; rien n'est supprimé."""
    from grimoire.core import layout
    from grimoire.core.integrity import host_copies
    from grimoire.tools.project_upgrade import OrphanAgent, OrphanReport, archive_orphans

    target = project_root.resolve()
    _, card = layout.installed_agents(target).get(agent_id, ("", None))
    if card is None:
        if _undeclare(target, agent_id, dry_run=dry_run):
            return RemovedAgent("undeclared")
        raise AgentRemovalError(f"Aucun agent {agent_id} dans ce projet.", "not_found")
    if layout.is_kit_owned(target, card):
        if _undeclare(target, agent_id, dry_run=dry_run):
            return RemovedAgent("released")
        raise AgentRemovalError(
            f"{agent_id} vient avec l'équipe d'agents du projet. Pour changer d'équipe : grimoire up -a <équipe>", "from_kit"
        )
    from_kit = (layout.kit_dir(target) / layout.AGENTS_SUBDIR / f"{agent_id}.md").is_file()
    paths = (card,) if from_kit else (card, *host_copies(target).get(agent_id, ()))
    status = "restored" if from_kit else "removed"
    if dry_run:
        return RemovedAgent(status, tuple(path.relative_to(target).as_posix() for path in paths))
    moved = archive_orphans(
        target,
        OrphanReport(orphans=[OrphanAgent(name=agent_id, paths=paths)]),
        why="Retirés avec `grimoire remove`.",
        take_back="Pour en reprendre un : remets son fichier dans `_grimoire/overrides/agents/`, puis lance `grimoire up`.",
    )
    _undeclare(target, agent_id, dry_run=False)
    return RemovedAgent(status, tuple(moved))
