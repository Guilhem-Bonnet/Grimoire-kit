---
audience: référence
---

# Les réglages du projet

Ils sont dans `project-context.yaml`, à la racine du projet. Seul le nom du projet est obligatoire ; tout le reste a une valeur par défaut.

```yaml
project:
  name: "mon-projet"
  stack: [python, docker]

user:
  name: "Alice"
  skill_level: "intermediate"
```

## Vérifier et appliquer

```bash
grimoire validate   # dit ce qui est mal écrit, et quoi écrire à la place
grimoire up         # applique les réglages au projet
```

Pour que ton éditeur complète et vérifie pendant que tu écris, donne-lui le schéma :

```bash
grimoire schema > project-context.schema.json
```

Puis, en première ligne de `project-context.yaml` : `# yaml-language-server: $schema=project-context.schema.json`.

<!-- réglages : début. Écrit par scripts/gen-config-reference.py, ne pas modifier à la main. -->

## `project`

Le projet. Tes propres champs y sont permis : tes agents les liront.

| Réglage | Ce qu'il fait | Ce qu'il accepte | Par défaut |
|---|---|---|---|
| `name` | Le nom du projet. | texte | **obligatoire** |
| `description` | Le projet en une phrase. | texte |  |
| `type` | Ce que le projet est. | `webapp`, `api`, `service`, `infrastructure`, `library`, `framework`, `cli`, `generic`, `meta` ou autre chose | `generic` |
| `stack` | Les langages et les outils utilisés. | liste |  |
| `repos` | Les dépôts git du projet, s'il en a plusieurs. | liste |  |
| `repos[].name` | Le nom du dépôt. | texte | **obligatoire** |
| `repos[].path` | Son dossier, depuis celui du projet. | texte | `.` |
| `repos[].default_branch` | Sa branche principale. | texte | `main` |
| `metaphor` | Une image qui donne le ton aux agents, par exemple « forteresse ». | texte |  |
| `phase` | Comme `phase` à la racine du fichier, qui passe avant. | `exploration`, `construction`, `exploitation` |  |

## `user`

Toi, ou ton équipe. Tes propres champs y sont permis aussi.

| Réglage | Ce qu'il fait | Ce qu'il accepte | Par défaut |
|---|---|---|---|
| `name` | Le nom que les agents utilisent. | texte |  |
| `language` | La langue dans laquelle ils te répondent. | texte | `Français` |
| `document_language` | La langue des documents qu'ils écrivent. | texte | `Français` |
| `skill_level` | Débutant, les réponses expliquent tout ; expert, elles vont droit au but. | `beginner`, `intermediate`, `expert` | `intermediate` |

## `agents`

Les agents du projet.

| Réglage | Ce qu'il fait | Ce qu'il accepte | Par défaut |
|---|---|---|---|
| `archetype` | L'équipe installée, ou plusieurs, séparées par des virgules. Pour en changer : `grimoire up -a <équipe>`. | `agentic-standard`, `creative-studio`, `features`, `fix-loop`, `infra-ops`, `meta`, `minimal`, `platform-engineering`, `stack`, `web-app` ou autre chose | `minimal` |
| `entry` | L'agent qui répond quand la demande n'en nomme aucun. Vide : aucun. | texte | `concierge` |
| `delegation` | Faire travailler plusieurs agents en même temps : te demander d'abord, le décider seul, ou jamais. | `demander`, `auto`, `jamais` | `demander` |
| `freshness_threshold_days` | Au bout de combien de jours sans servir un agent est signalé. Il n'est jamais retiré. | nombre entier, au moins 1 | `90` |
| `custom_agents` | Une ancienne liste, que rien n'écrit plus. Un agent à toi existe par son fichier, dans `_grimoire/overrides/agents/`. | liste |  |

## `hosts`

Les assistants (Claude Code, Copilot, Cursor…) pour lesquels Grimoire écrit des fichiers.

| Réglage | Ce qu'il fait | Ce qu'il accepte | Par défaut |
|---|---|---|---|
| `enabled` | Lesquels. Sans ce réglage : ceux déjà présents dans le projet, sinon `claude`. | liste parmi `claude`, `codex`, `copilot`, `cursor`, `gemini`, `kimi`, `opencode`, `zed` |  |
| `preserve` | Les fichiers d'assistant que tu gères toi-même, écrits depuis le dossier du projet. Grimoire n'y touche jamais. | liste |  |
| `inline_persona` | `false` : un agent lit sa fiche en démarrant, au lieu de l'avoir dans sa définition. Cela coûte un échange de plus. | true ou false | `true` |
| `copilot_session_logs` | Le dossier des journaux de GitHub Copilot, pour compter ses jetons. Chemin complet. | texte |  |

## `needs`

Les commandes de ton projet.

| Réglage | Ce qu'il fait | Ce qu'il accepte | Par défaut |
|---|---|---|---|
| `commands` | La commande de chaque geste. Sans elle, Grimoire la devine d'après les fichiers du projet. | groupe de réglages |  |
| `commands.test-runner` | Lancer les tests. | texte |  |
| `commands.lint` | Vérifier le style du code. | texte |  |
| `commands.typecheck` | Vérifier les types. | texte |  |
| `commands.build` | Construire le projet. | texte |  |
| `commands.migration-tool` | Migrer la base de données. | texte |  |
| `commands.format` | Mettre le code en forme. | texte |  |

## `governance`

Qui décide, et ce qui attend sa décision.

| Réglage | Ce qu'il fait | Ce qu'il accepte | Par défaut |
|---|---|---|---|
| `roles` | Les deux rôles. | groupe de réglages |  |
| `roles.moa` | La personne qui porte le besoin et valide les exigences. | texte | **obligatoire** |
| `roles.moe` | Qui réalise. `orchestrateur` : l'assistant. | texte | `orchestrateur` |
| `requirement_gate` | Une tâche dont l'exigence n'est pas validée attend (`block`), ou part avec un avertissement (`warn`, ou sans ce réglage). | `block`, `warn` |  |

## `memory`

La mémoire du projet.

| Réglage | Ce qu'il fait | Ce qu'il accepte | Par défaut |
|---|---|---|---|
| `layer_profile` | Ce que la mémoire sait faire : `lexical`, `standard`, `graphe` ou `complet`. Se change avec `grimoire memory up --profile`. | texte | `standard` |
| `backend` | Où vont les souvenirs. `auto` : sur le serveur dont l'adresse est donnée ici, sinon dans un fichier du projet. `ollama` et les noms en `-server` demandent un serveur, les autres n'écrivent que des fichiers. | `auto`, `lexical`, `local`, `mempalace`, `ollama`, `qdrant-local`, `qdrant-server`, `tantivy-local`, `weaviate-server` | `auto` |
| `retrieval_mode` | Chercher par le sens (`vector`), par mots (`lexical`), les deux (`hybrid`), ou pas du tout (`none`). | `vector`, `lexical`, `hybrid`, `none` | `vector` |
| `vector_database` | `false` : chercher par mots seulement, sans moteur ni service. | true ou false | `true` |
| `collection_prefix` | Le nom des souvenirs de ce projet, dans un service partagé. | texte | `grimoire` |
| `shared_collection` | Le nom d'une mémoire commune à plusieurs projets. Vide : rien ne sort de celui-ci. | texte |  |
| `embedding_model` | Le modèle qui rapproche les textes par le sens. Vide : celui de Grimoire. | texte |  |
| `embedding_model_path` | Le dossier où ce modèle est déjà. Rien n'est alors téléchargé. | texte |  |
| `embedding_cache_dir` | Le dossier où ranger le modèle téléchargé. | texte |  |
| `embedding_offline` | `true` : ne jamais rien télécharger. | true ou false | `false` |
| `qdrant_url` | L'adresse du serveur Qdrant. | texte |  |
| `weaviate_url` | L'adresse du serveur Weaviate. | texte |  |
| `weaviate_collection` | Le nom de la collection Weaviate. Vide : tiré de `collection_prefix`. | texte |  |
| `weaviate_api_key_env` | La variable d'environnement qui contient la clé de Weaviate. Jamais la clé elle-même. | texte | `GRIMOIRE_WEAVIATE_API_KEY` |
| `ollama_url` | L'adresse du serveur Ollama. | texte |  |
| `short_term_backend` | Où va la mémoire courte. | `sqlite`, `redis`, `none` | `sqlite` |
| `redis_url` | L'adresse du serveur Redis. | texte |  |
| `knowledge_graph` | Où vont les connaissances reliées entre elles. | `disabled`, `planned`, `sqlite-sidecar`, `qdrant`, `weaviate`, `neo4j`, `runtime-dashboard` | `sqlite-sidecar` |
| `memory_graph` | Où vont les liens entre les souvenirs. | `disabled`, `planned`, `sqlite-sidecar`, `qdrant`, `weaviate`, `neo4j`, `runtime-dashboard` | `sqlite-sidecar` |
| `code_graph` | Où vont les liens entre les morceaux du code. | `disabled`, `planned`, `sqlite-sidecar`, `qdrant`, `weaviate`, `neo4j`, `runtime-dashboard` | `planned` |
| `task_memory` | Où va l'histoire des tâches. | `disabled`, `planned`, `sqlite-sidecar`, `qdrant`, `weaviate`, `neo4j`, `runtime-dashboard` | `planned` |
| `visualization` | Où la mémoire se regarde. | `disabled`, `planned`, `sqlite-sidecar`, `qdrant`, `weaviate`, `neo4j`, `runtime-dashboard` | `runtime-dashboard` |
| `neo4j_uri` | L'adresse du serveur Neo4j. | texte |  |
| `neo4j_user` | Le compte Neo4j. | texte | `neo4j` |
| `neo4j_password_env` | La variable d'environnement qui contient le mot de passe de Neo4j. Jamais le mot de passe lui-même. | texte | `GRIMOIRE_NEO4J_PASSWORD` |
| `neo4j_database` | La base Neo4j. | texte | `neo4j` |
| `mempalace_path` | Le dossier d'une mémoire MemPalace. | texte |  |
| `migration_source_backend` | Pendant un changement de mémoire : d'où viennent les souvenirs. Grimoire l'écrit. | texte |  |
| `migration_target_backend` | Pendant un changement de mémoire : où ils vont. Grimoire l'écrit. | texte |  |
| `migration_bundle_path` | Pendant un changement de mémoire : le fichier de transfert. Grimoire l'écrit. | texte |  |

## `interaction`

Écrire ou parler à l'assistant.

| Réglage | Ce qu'il fait | Ce qu'il accepte | Par défaut |
|---|---|---|---|
| `mode` | Au départ, écrire (`text`) ou parler (`voice`). Le choix fait dans la page « Assistant » passe avant. | `text`, `voice` | `text` |

## `voice`

La voix : ce qui écoute, et ce qui parle.

| Réglage | Ce qu'il fait | Ce qu'il accepte | Par défaut |
|---|---|---|---|
| `language` | La langue parlée. | texte | `fr` |
| `stt` | Le moteur qui écoute : son nom, ou un groupe avec `engine` et ses options (`model`…). | texte ou un groupe de réglages |  |
| `tts` | Le moteur qui parle : son nom, ou un groupe avec `engine` et ses options (`voice`…). | texte ou un groupe de réglages |  |
| `allow_download` | `true` : le modèle de la voix qui parle peut se télécharger tout seul. | true ou false | `false` |
| `max_record_seconds` | La durée maximale d'un message dicté, en secondes. | nombre, de 1 à 300 | `120` |
| `spoken_max_seconds` | La durée maximale d'une réponse parlée, en secondes. | nombre, de 5 à 300 | `45` |
| `idle_unload_seconds` | Au bout de combien de secondes sans parler les moteurs libèrent la mémoire. 0 : jamais. | nombre, au moins 0 | `300` |
| `incoming_ttl_seconds` | Au bout de combien de secondes un enregistrement oublié est effacé. | nombre, de 30 à 86400 | `300` |

## `proposals`

Ce que Grimoire propose de lui-même.

| Réglage | Ce qu'il fait | Ce qu'il accepte | Par défaut |
|---|---|---|---|
| `threshold` | Combien de fois un agent doit avoir manqué avant que Grimoire propose d'en créer un. | nombre entier, au moins 2 | `2` |

## `source`

L'éditeur de sources du tableau de bord.

| Réglage | Ce qu'il fait | Ce qu'il accepte | Par défaut |
|---|---|---|---|
| `assist` | Des suggestions faites par un modèle local. | groupe de réglages |  |
| `assist.model` | Le modèle Ollama qui les écrit. Vide : aucune suggestion. | texte |  |
| `assist.allow_lan` | `true` : ce modèle peut tourner sur une autre machine de ton réseau. | true ou false | `false` |

## Les autres réglages

| Réglage | Ce qu'il fait | Ce qu'il accepte | Par défaut |
|---|---|---|---|
| `phase` | Où en est le projet. En exploration, les livrables sont des maquettes ; ensuite, un travail fini. Se change avec `grimoire phase`. | `exploration`, `construction`, `exploitation` |  |
| `installed_archetypes` | Les équipes d'agents installées, quand il y en a plusieurs. Grimoire l'écrit. | liste |  |
| `cockpit` | Des réglages avancés du tableau de bord, décrits avec ce qu'ils commandent. | groupe de réglages |  |

<!-- réglages : fin -->

## Tes propres champs

Tu peux en ajouter dans `project` et dans `user`, et des sections entières à la racine du fichier : Grimoire les garde sans y
toucher, et tes agents les lisent.

```yaml
project:
  name: "Meubles"
  type: "atelier"
  lieu: "Montréal"

outils:
  scie_sur_table: false
```

Ton code retrouve tes sections dans `extra` :

```python
from pathlib import Path

from grimoire.core.config import GrimoireConfig

config = GrimoireConfig.from_yaml(Path("project-context.yaml"))
config.extra.get("outils", {})
```

## Variables d'environnement

| Variable | Ce qu'elle fait |
|---|---|
| `GRIMOIRE_LOG_LEVEL` | Le détail du journal : `DEBUG`, `INFO`, `WARNING` ou `ERROR`. |
| `GRIMOIRE_DEBUG` | Montre l'erreur complète quand une commande échoue. |
| `NO_COLOR` | Retire les couleurs. |
| `GRIMOIRE_PROJECT_ROOT` | Le dossier du projet, au lieu de le chercher depuis le dossier courant. |

## Voir aussi

- [Installer avec ses réglages](../guides/installer-avec-ses-reglages.md)
- [Changer d'équipe d'agents](../guides/choisir-un-archetype.md)
- [La mémoire en détail](../explications/memoire.md)
- [La voix](../voice.md)
