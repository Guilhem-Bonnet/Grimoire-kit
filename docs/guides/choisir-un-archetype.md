---
audience: utilisateur
---

<p align="right"><a href="../../README.md">README</a></p>

# <img src="../assets/icons/layers.svg" width="32" height="32" alt=""> Choisir l'équipe d'agents

Une équipe rassemble des agents et des savoir-faire choisis pour un type de projet. Grimoire en pose une à
l'installation, d'après ce qu'il trouve dans ton projet. Tu peux en changer quand tu veux.

Dans les commandes et dans `project-context.yaml`, l'équipe s'appelle `archetype`.

## Les équipes

Toutes ont la même base :

- `concierge` comprend ta demande et choisit qui s'en charge ;
- `security-auditor` cherche les failles ;
- `agent-optimizer` relit et améliore les agents.

Dès que Grimoire reconnaît un langage dans ton projet, `stack-engineer` les rejoint : il écrit le code, avec un
savoir-faire pour ce langage.

Chaque équipe y ajoute ce qu'il faut pour son domaine :

| Équipe | Pour quoi | Ce qu'elle ajoute |
|---|---|---|
| `stack` | un programme, une bibliothèque, un service | `stack-engineer`, même si le projet est encore vide |
| `web-app` | un site ou une application web | un développeur web, et un savoir-faire sur l'interface et l'accessibilité |
| `infra-ops` | des serveurs, une infrastructure | trois agents : exploitation, surveillance, recherche de panne ; des savoir-faire sur les sauvegardes, Kubernetes, les déploiements automatiques et la sécurité |
| `platform-engineering` | des services en production, partagés entre équipes | un architecte et un développeur de services ; des savoir-faire sur la mise en production et la fiabilité |
| `creative-studio` | des contenus, un design, une marque | trois agents : identité visuelle, illustration, 3D ; un savoir-faire en rédaction |
| `fix-loop` | des pannes qui reviennent | un agent et son processus : une correction ne compte que si un essai, rouge avant, passe après |
| `agentic-standard` | un projet où chaque décision se justifie : audit, normes | un contrôle des preuves plus strict |
| `minimal` | partir de la base et créer tes propres agents | rien : tu ajoutes les tiens avec `grimoire add` |

`grimoire registry list` affiche cette liste dans le terminal.

## Celle que Grimoire choisit

| Il trouve | Il pose |
|---|---|
| Terraform, Kubernetes ou Ansible | `infra-ops` |
| React, Vue, Django ou FastAPI | `web-app` |
| un outil web comme Vite, sans l'un de ces frameworks | `web-app`, comme une supposition |
| des tests et une intégration continue, sans domaine reconnu | `fix-loop`, comme une supposition |
| un autre langage | `stack` |
| rien : le projet est vide | `stack`, comme une supposition |

Quand c'est une supposition, la réponse de l'installation le dit et donne la commande pour en changer.

## En changer

```bash
grimoire up . -a web-app --dry-run   # voir ce qui changerait
grimoire up . -a web-app             # changer
grimoire up . -a web-app,infra-ops   # deux équipes à la fois
```

Les agents de l'ancienne équipe sont rangés dans `_archive/`, avec une note qui dit comment les reprendre. Tes propres
agents, la mémoire et tes fichiers ne bougent pas.

## L'adapter à ton projet

- **Créer ton agent, ou changer un agent de Grimoire** : voir [Créer un agent](creer-un-agent.md).
- **Décrire ton projet aux agents** : ils lisent `_grimoire/_memory/shared-context.md`. Complète ce fichier, ou lance
  `grimoire onboard brownfield`, qui décrit ton code sans appeler d'IA.
- **Ajouter un savoir-faire** : `grimoire expertise list --detected` montre ceux qui conviennent à ton projet,
  `grimoire expertise add <nom>` en ajoute un. Voir [le catalogue](expertises.md).
- **Installer des agents publiés ailleurs** : voir [Extensions](extensions.md).

## D'où vient une équipe

Cette partie s'adresse aux personnes qui contribuent à Grimoire.

Une équipe est un dossier de
[`archetypes/`](https://github.com/Guilhem-Bonnet/Grimoire-kit/tree/main/archetypes) : `archetype.dna.yaml` la décrit,
`agents/` et `skills/` contiennent ce qu'elle ajoute.
[Le schéma](https://github.com/Guilhem-Bonnet/Grimoire-kit/blob/main/framework/archetype-dna.schema.yaml) dit ce que la
description peut contenir. Son nom s'ajoute à `KNOWN_ARCHETYPES` (`src/grimoire/core/project_types.py`) et à `TEAMS`
(`src/grimoire/cli/install_choices.py`), où se trouve aussi la phrase qui dit à quoi elle sert.
