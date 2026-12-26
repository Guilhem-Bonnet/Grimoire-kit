"""Ce qui se choisit à l'installation : l'équipe d'agents (``--archetype``) et la mémoire (``--backend``).

Une seule table par choix, et un seul refus : ``init``, ``up``, la création depuis le cockpit et
``grimoire registry list`` les lisent tous ici. Les noms d'équipe suivent ``core/config.py``,
``core/validator.py`` et ``core/schema.py``.
"""

from __future__ import annotations

import difflib
from collections.abc import Collection, Iterable
from dataclasses import dataclass

__all__ = [
    "KNOWN_BACKENDS", "KNOWN_TEAMS", "TEAMS", "Team", "check_choices", "offered_teams", "purpose_of", "split_names",
]


@dataclass(frozen=True, slots=True)
class Team:
    """Une équipe d'agents ; ``internal`` : posée d'office, acceptée en option mais jamais proposée."""

    id: str
    purpose: str
    internal: bool = False


TEAMS: tuple[Team, ...] = (
    Team("stack", "généraliste, pour tous les langages"),
    Team("web-app", "applications web, de la page à la base de données"),
    Team("infra-ops", "serveurs personnels et infrastructure"),
    Team("platform-engineering", "architecture et services en production"),
    Team("creative-studio", "design, identité visuelle et contenus"),
    Team("fix-loop", "corrections de pannes, prouvées une par une"),
    Team("agentic-standard", "projets où chaque décision doit être justifiée"),
    Team("minimal", "la base commune, sans spécialité"),
    Team("meta", "agents communs à toutes les équipes", internal=True),
    Team("features", "agents ajoutés selon ce que le projet utilise", internal=True),
)

KNOWN_TEAMS: frozenset[str] = frozenset(team.id for team in TEAMS)

KNOWN_BACKENDS: frozenset[str] = frozenset({
    "auto", "local", "lexical", "tantivy-local", "qdrant-local", "qdrant-server", "weaviate-server", "mempalace", "ollama",
})


def purpose_of(team_id: str) -> str:
    """À quoi sert l'équipe *team_id* ; ``""`` si le kit ne la connaît pas."""
    return next((team.purpose for team in TEAMS if team.id == team_id), "")


def offered_teams(present: Collection[str]) -> list[Team]:
    """Les équipes à proposer parmi *present*, dans l'ordre du catalogue ; celles qu'un projet ajoute, à la suite."""
    ours = [team for team in TEAMS if team.id in present and not team.internal]
    return [*ours, *(Team(name, "équipe ajoutée à ce projet") for name in present if name not in KNOWN_TEAMS)]


def split_names(values: Iterable[str]) -> list[str]:
    """Une option répétée ou séparée par des virgules, en liste sans vide ni doublon, dans l'ordre donné."""
    return list(dict.fromkeys(part for value in values for part in (p.strip() for p in str(value).split(",")) if part))


def _refusal(what: str, given: Iterable[str], known: Collection[str], offered: Iterable[str]) -> str:
    """La faute, le nom le plus proche et la liste ; ``""`` si tout est connu."""
    unknown = [name for name in given if name not in known]
    if not unknown:
        return ""
    close = sorted({m for name in unknown for m in difflib.get_close_matches(name, sorted(known), n=2, cutoff=0.5)})
    guess = f" Tu voulais dire {' ou '.join(close)} ?" if close else ""
    return f"{what} : {', '.join(unknown)}.{guess} Choix possibles : {', '.join(offered)}."


def check_choices(teams: Iterable[str] = (), backend: str = "auto", memory_profile: str = "") -> None:
    """Refuse (``ValueError``) une équipe, une mémoire ou un profil inconnu, avant que rien ne soit écrit."""
    from grimoire.memory import profiles as memory_profiles

    known_profiles = {*memory_profiles.PROFILE_ORDER, *memory_profiles.ALIASES}
    refusals = (
        _refusal("Équipe d'agents inconnue (--archetype)", teams, KNOWN_TEAMS, (t.id for t in TEAMS if not t.internal)),
        _refusal("Mémoire inconnue (--backend)", [backend], KNOWN_BACKENDS, sorted(KNOWN_BACKENDS)),
        _refusal(
            "Profil de mémoire inconnu (--memory-profile)",
            [memory_profile] if memory_profile else [], known_profiles, memory_profiles.PROFILE_ORDER,
        ),
    )
    refused = " ".join(filter(None, refusals))
    if refused:
        raise ValueError(refused)
