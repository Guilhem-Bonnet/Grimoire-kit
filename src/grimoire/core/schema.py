"""La forme de ``project-context.yaml`` : chaque réglage, ce qu'il fait, ce qu'il accepte et sa valeur par défaut.

C'est la seule description des réglages. ``grimoire validate`` la parcourt (:mod:`grimoire.core.validator`), un éditeur
la lit par ``grimoire schema`` (`JSON Schema 2020-12 <https://json-schema.org/draft/2020-12>`_), et la page de référence
en est tirée (``scripts/gen-config-reference.py``). Les textes s'adressent donc à la personne qui écrit ses réglages.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from grimoire.core.config import (
    DEFAULT_MOE,
    DELEGATION_MODES,
    EXECUTION_NEEDS,
    KNOWN_HOSTS,
    LAYER_MODES,
    MEMORY_BACKENDS,
    PROJECT_PHASES,
    REQUIREMENT_GATE_MODES,
    SHORT_TERM_BACKENDS,
    SKILL_LEVELS,
)
from grimoire.core.project_types import KNOWN_ARCHETYPES, VALID_PROJECT_TYPES

__all__ = ["OPEN", "Node", "generate_schema", "in_words", "kinds_of"]

#: Un morceau du schéma : la description d'un réglage.
Node = dict[str, Any]

#: Une autre valeur que celles d'``examples`` est permise. JSON Schema ignore ce mot.
OPEN = "x-open"

_WORDS = {
    "string": "un texte", "boolean": "true ou false", "integer": "un nombre entier", "number": "un nombre",
    "array": "une liste", "object": "un groupe de réglages",
}


def kinds_of(node: Node) -> list[str]:
    kind = node["type"]
    return [kind] if isinstance(kind, str) else list(kind)


def in_words(node: Node) -> str:
    """Ce qu'un réglage accepte : « un nombre entier, au moins 1 », « un de ces mots : a, b »."""
    if "enum" in node:
        return f"un de ces mots : {', '.join(node['enum'])}"
    words = " ou ".join(_WORDS[kind] for kind in kinds_of(node))
    if "maximum" in node:
        return f"{words}, de {node['minimum']} à {node['maximum']}"
    return f"{words}, au moins {node['minimum']}" if "minimum" in node else words


# ── De quoi décrire un réglage en une ligne ───────────────────────────────────


def _text(does: str, default: str = "") -> Node:
    return {"type": "string", "default": default, "description": does}


def _required_text(does: str, example: str) -> Node:
    return {"type": "string", "minLength": 1, "examples": [example], "description": does}


def _choice(does: str, choices: Iterable[str], default: str = "") -> Node:
    return {"type": "string", "enum": list(choices), **({"default": default} if default else {}), "description": does}


def _open_choice(does: str, known: Iterable[str], default: str) -> Node:
    return {"type": "string", "examples": list(known), OPEN: True, "default": default, "description": does}


def _switch(does: str, default: bool) -> Node:
    return {"type": "boolean", "default": default, "description": does}


def _number(does: str, default: float, low: float, high: float | None = None, *, kind: str = "integer") -> Node:
    limits = {"minimum": low} if high is None else {"minimum": low, "maximum": high}
    return {"type": kind, **limits, "default": default, "description": does}


def _list(does: str, items: Node, *, unique: bool = False) -> Node:
    return {"type": "array", "items": items, **({"uniqueItems": True} if unique else {}), "description": does}


def _group(does: str, settings: dict[str, Node], *, required: tuple[str, ...] = (), extra: bool = False) -> Node:
    """*extra* : la personne peut y écrire ses propres champs, que ses agents liront."""
    needs = {"required": list(required)} if required else {}
    return {"type": "object", "description": does, **needs, "additionalProperties": extra, "properties": settings}


# ── Les réglages, section par section ─────────────────────────────────────────


def generate_schema() -> Node:
    """Le schéma JSON de ``project-context.yaml``."""
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://grimoire-kit.dev/schemas/project-context.json",
        "title": "Grimoire project-context.yaml",
        "description": "Les réglages d'un projet Grimoire. Seul project.name est obligatoire.",
        "type": "object",
        "required": ["project"],
        # Une section à soi est permise : GrimoireConfig la garde dans ``extra``.
        "additionalProperties": True,
        "properties": {
            "project": _project(),
            "phase": _choice(
                "Où en est le projet. En exploration, les livrables sont des maquettes ; ensuite, un travail fini. Se change avec `grimoire phase`.",
                PROJECT_PHASES,
            ),
            "user": _user(),
            "agents": _agents(),
            "installed_archetypes": _list(
                "Les équipes d'agents installées, quand il y en a plusieurs. Grimoire l'écrit.", {"type": "string"},
            ),
            "hosts": _hosts(),
            "needs": _needs(),
            "governance": _governance(),
            "memory": _memory(),
            "interaction": _group("Écrire ou parler à l'assistant.", {
                "mode": _choice(
                    "Au départ, écrire (`text`) ou parler (`voice`). Le choix fait dans la page « Assistant » passe avant.",
                    ("text", "voice"), "text",
                ),
            }),
            "voice": _voice(),
            "proposals": _group("Ce que Grimoire propose de lui-même.", {
                "threshold": _number(
                    "Combien de fois un agent doit avoir manqué avant que Grimoire propose d'en créer un.", 2, 2,
                ),
            }),
            "source": _group("L'éditeur de sources du tableau de bord.", {
                "assist": _group("Des suggestions faites par un modèle local.", {
                    "model": _text("Le modèle Ollama qui les écrit. Vide : aucune suggestion."),
                    "allow_lan": _switch("`true` : ce modèle peut tourner sur une autre machine de ton réseau.", False),
                }),
            }),
            "cockpit": {
                "type": "object",
                "description": "Des réglages avancés du tableau de bord, décrits avec ce qu'ils commandent.",
                "additionalProperties": True,
                "properties": {},
            },
        },
    }


def _project() -> Node:
    return _group("Le projet. Tes propres champs y sont permis : tes agents les liront.", {
        "name": _required_text("Le nom du projet.", "mon-projet"),
        "description": _text("Le projet en une phrase."),
        "type": _open_choice("Ce que le projet est.", VALID_PROJECT_TYPES, "generic"),
        "stack": {
            **_list("Les langages et les outils utilisés.", {"type": "string"}), "default": [], "examples": [["python", "docker"]],
        },
        "repos": _list("Les dépôts git du projet, s'il en a plusieurs.", _group("Un dépôt.", {
            "name": _required_text("Le nom du dépôt.", "mon-api"),
            "path": _text("Son dossier, depuis celui du projet.", "."),
            "default_branch": _text("Sa branche principale.", "main"),
        }, required=("name",))),
        "metaphor": _text("Une image qui donne le ton aux agents, par exemple « forteresse »."),
        "phase": _choice("Comme `phase` à la racine du fichier, qui passe avant.", PROJECT_PHASES),
    }, required=("name",), extra=True)


def _user() -> Node:
    return _group("Toi, ou ton équipe. Tes propres champs y sont permis aussi.", {
        "name": _text("Le nom que les agents utilisent."),
        "language": _text("La langue dans laquelle ils te répondent.", "Français"),
        "document_language": _text("La langue des documents qu'ils écrivent.", "Français"),
        "skill_level": _choice(
            "Débutant, les réponses expliquent tout ; expert, elles vont droit au but.", SKILL_LEVELS, "intermediate",
        ),
    }, extra=True)


def _agents() -> Node:
    return _group("Les agents du projet.", {
        "archetype": _open_choice(
            "L'équipe installée, ou plusieurs, séparées par des virgules. Pour en changer : `grimoire up -a <équipe>`.",
            sorted(KNOWN_ARCHETYPES), "minimal",
        ),
        "entry": _text("L'agent qui répond quand la demande n'en nomme aucun. Vide : aucun.", "concierge"),
        "delegation": _choice(
            "Faire travailler plusieurs agents en même temps : te demander d'abord, le décider seul, ou jamais.",
            DELEGATION_MODES, "demander",
        ),
        "freshness_threshold_days": _number(
            "Au bout de combien de jours sans servir un agent est signalé. Il n'est jamais retiré.", 90, 1,
        ),
        "custom_agents": {
            "type": "array", "default": [], "deprecated": True,
            "description": "Une ancienne liste, que rien n'écrit plus. Un agent à toi existe par son fichier, dans `_grimoire/overrides/agents/`.",
        },
    })


def _hosts() -> Node:
    return _group("Les assistants (Claude Code, Copilot, Cursor…) pour lesquels Grimoire écrit des fichiers.", {
        "enabled": _list(
            "Lesquels. Sans ce réglage : ceux déjà présents dans le projet, sinon `claude`.",
            {"type": "string", "enum": sorted(KNOWN_HOSTS)}, unique=True,
        ),
        "preserve": _list(
            "Les fichiers d'assistant que tu gères toi-même, écrits depuis le dossier du projet. Grimoire n'y touche jamais.",
            {"type": "string"}, unique=True,
        ),
        "inline_persona": _switch(
            "`false` : un agent lit sa fiche en démarrant, au lieu de l'avoir dans sa définition. Cela coûte un échange de plus.",
            True,
        ),
        "copilot_session_logs": _text("Le dossier des journaux de GitHub Copilot, pour compter ses jetons. Chemin complet."),
    })


def _needs() -> Node:
    does = {
        "test-runner": "Lancer les tests.", "lint": "Vérifier le style du code.", "typecheck": "Vérifier les types.",
        "build": "Construire le projet.", "migration-tool": "Migrer la base de données.", "format": "Mettre le code en forme.",
    }
    return _group("Les commandes de ton projet.", {
        "commands": _group(
            "La commande de chaque geste. Sans elle, Grimoire la devine d'après les fichiers du projet.",
            {need: {"type": "string", "minLength": 1, "description": does[need]} for need in EXECUTION_NEEDS},
        ),
    })


def _governance() -> Node:
    return _group("Qui décide, et ce qui attend sa décision.", {
        "roles": _group("Les deux rôles.", {
            "moa": _required_text("La personne qui porte le besoin et valide les exigences.", "Prénom Nom"),
            "moe": {**_required_text("Qui réalise. `orchestrateur` : l'assistant.", "orchestrateur"), "default": DEFAULT_MOE},
        }, required=("moa",)),
        "requirement_gate": _choice(
            "Une tâche dont l'exigence n'est pas validée attend (`block`), ou part avec un avertissement (`warn`, ou sans ce réglage).",
            REQUIREMENT_GATE_MODES,
        ),
    })


def _memory() -> Node:
    return _group("La mémoire du projet.", {
        "layer_profile": _text(
            "Ce que la mémoire sait faire : `lexical`, `standard`, `graphe` ou `complet`. Se change avec `grimoire memory up --profile`.",
            "standard",
        ),
        "backend": _choice(
            "Où vont les souvenirs. `auto` : sur le serveur dont l'adresse est donnée ici, sinon dans un fichier du projet. "
            "`ollama` et les noms en `-server` demandent un serveur, les autres n'écrivent que des fichiers.",
            sorted(MEMORY_BACKENDS), "auto",
        ),
        "retrieval_mode": _choice(
            "Chercher par le sens (`vector`), par mots (`lexical`), les deux (`hybrid`), ou pas du tout (`none`).",
            ("vector", "lexical", "hybrid", "none"), "vector",
        ),
        "vector_database": _switch("`false` : chercher par mots seulement, sans moteur ni service.", True),
        "collection_prefix": _text("Le nom des souvenirs de ce projet, dans un service partagé.", "grimoire"),
        "shared_collection": _text("Le nom d'une mémoire commune à plusieurs projets. Vide : rien ne sort de celui-ci."),
        "embedding_model": _text("Le modèle qui rapproche les textes par le sens. Vide : celui de Grimoire."),
        "embedding_model_path": _text("Le dossier où ce modèle est déjà. Rien n'est alors téléchargé."),
        "embedding_cache_dir": _text("Le dossier où ranger le modèle téléchargé."),
        "embedding_offline": _switch("`true` : ne jamais rien télécharger.", False),
        "qdrant_url": _text("L'adresse du serveur Qdrant."),
        "weaviate_url": _text("L'adresse du serveur Weaviate."),
        "weaviate_collection": _text("Le nom de la collection Weaviate. Vide : tiré de `collection_prefix`."),
        "weaviate_api_key_env": _text(
            "La variable d'environnement qui contient la clé de Weaviate. Jamais la clé elle-même.", "GRIMOIRE_WEAVIATE_API_KEY",
        ),
        "ollama_url": _text("L'adresse du serveur Ollama."),
        "short_term_backend": _choice("Où va la mémoire courte.", SHORT_TERM_BACKENDS, "sqlite"),
        "redis_url": _text("L'adresse du serveur Redis."),
        "knowledge_graph": _choice("Où vont les connaissances reliées entre elles.", LAYER_MODES, "sqlite-sidecar"),
        "memory_graph": _choice("Où vont les liens entre les souvenirs.", LAYER_MODES, "sqlite-sidecar"),
        "code_graph": _choice("Où vont les liens entre les morceaux du code.", LAYER_MODES, "planned"),
        "task_memory": _choice("Où va l'histoire des tâches.", LAYER_MODES, "planned"),
        "visualization": _choice("Où la mémoire se regarde.", LAYER_MODES, "runtime-dashboard"),
        "neo4j_uri": _text("L'adresse du serveur Neo4j."),
        "neo4j_user": _text("Le compte Neo4j.", "neo4j"),
        "neo4j_password_env": _text(
            "La variable d'environnement qui contient le mot de passe de Neo4j. Jamais le mot de passe lui-même.",
            "GRIMOIRE_NEO4J_PASSWORD",
        ),
        "neo4j_database": _text("La base Neo4j.", "neo4j"),
        "mempalace_path": _text("Le dossier d'une mémoire MemPalace."),
        "migration_source_backend": _text("Pendant un changement de mémoire : d'où viennent les souvenirs. Grimoire l'écrit."),
        "migration_target_backend": _text("Pendant un changement de mémoire : où ils vont. Grimoire l'écrit."),
        "migration_bundle_path": _text("Pendant un changement de mémoire : le fichier de transfert. Grimoire l'écrit."),
    })


def _voice() -> Node:
    engine = {
        "type": ["string", "object"],
        "required": ["engine"],
        "additionalProperties": True,
        "properties": {"engine": _required_text("Le nom du moteur.", "browser")},
    }
    return _group("La voix : ce qui écoute, et ce qui parle.", {
        "language": _text("La langue parlée.", "fr"),
        "stt": {**engine, "description": "Le moteur qui écoute : son nom, ou un groupe avec `engine` et ses options (`model`…)."},
        "tts": {**engine, "description": "Le moteur qui parle : son nom, ou un groupe avec `engine` et ses options (`voice`…)."},
        "allow_download": _switch("`true` : le modèle de la voix qui parle peut se télécharger tout seul.", False),
        "max_record_seconds": _number("La durée maximale d'un message dicté, en secondes.", 120, 1, 300, kind="number"),
        "spoken_max_seconds": _number("La durée maximale d'une réponse parlée, en secondes.", 45, 5, 300, kind="number"),
        "idle_unload_seconds": _number(
            "Au bout de combien de secondes sans parler les moteurs libèrent la mémoire. 0 : jamais.", 300, 0, kind="number",
        ),
        "incoming_ttl_seconds": _number(
            "Au bout de combien de secondes un enregistrement oublié est effacé.", 300, 30, 86400, kind="number",
        ),
    })
