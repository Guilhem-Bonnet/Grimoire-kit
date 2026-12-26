---
audience: utilisateur
---

<p align="right"><a href="../../README.md">README</a></p>

# <img src="../assets/icons/fleet.svg" width="32" height="32" alt=""> Créer un agent

Un agent est un spécialiste que ton assistant appelle pour un travail précis : relire un texte, surveiller une base de
données, préparer une livraison. Grimoire en installe quelques-uns. Tu peux ajouter les tiens.

Un agent sert quand le travail demande du jugement et revient souvent. Pour des étapes toujours identiques, une
compétence suffit et coûte moins cher : voir [Quand créer un artefact](../explications/quand-creer-un-artefact.md).

## Le créer

Dans le dossier du projet, donne-lui un nom et une phrase :

```bash
grimoire add relecteur-seo -d "Relit les pages du site pour le référencement, quand un texte change"
```

```text
Agent créé : relecteur-seo
  Connu de Claude Code dès sa prochaine session.
  Pour préciser ses consignes : modifie _grimoire/overrides/agents/relecteur-seo.md, puis lance grimoire up.
```

La phrase compte plus que tout le reste : ton assistant la lit pour choisir l'agent. Dis ce qu'il fait **et** quand
l'appeler.

Tu peux aussi le demander à ton assistant : « Crée un agent qui relit les pages du site pour le référencement. »

### Limiter ce qu'il peut faire

Un agent peut tout faire, comme ton assistant. Pour qu'il lise sans rien modifier :

```bash
grimoire add relecteur-seo -d "Relit les pages du site pour le référencement" --tools read,search
```

| Droit | Ce qu'il permet |
| --- | --- |
| `read`, `search` | Lire les fichiers du projet et y chercher |
| `edit` | Modifier les fichiers |
| `execute` | Lancer des commandes |
| `web` | Consulter le web |

## Préciser ses consignes

L'agent marche tout de suite, avec trois consignes générales. Pour qu'il connaisse ton projet, ouvre
`_grimoire/overrides/agents/relecteur-seo.md` et écris ce que tu dirais à un nouveau collègue :

```markdown
---
name: "relecteur-seo"
description: "Relit les pages du site pour le référencement, quand un texte change"
tools: "read, search"
---

Tu es l'agent « relecteur-seo » de ce projet.

- Les pages sont dans `site/pages/`. Ne regarde pas `site/brouillons/`.
- Un titre fait au plus 60 caractères et contient le mot principal de la page.
- Rends une liste : la page, le problème, le texte que tu proposes.
```

Puis lance `grimoire up` : tes assistants reçoivent la nouvelle version. Aucune mise à jour de Grimoire ne touche à ce
fichier.

## L'appeler

Demande-le par son nom : « Fais relire la page d'accueil par relecteur-seo. » Dans VS Code, il est aussi dans la liste des
agents de Copilot. Ton assistant peut l'appeler seul quand ta demande correspond à sa phrase.

## Changer un agent de Grimoire

Crée un fichier au nom de cet agent dans `_grimoire/overrides/agents/`, avec seulement ce qui change :

```markdown
---
extends: kit
tools: "read, search"
---
```

Le reste suit Grimoire à chaque mise à jour. Les réglages possibles sont dans
[Le fichier d'un agent](../reference/fichier-agent.md#changer-un-agent-de-grimoire).

## Le retirer

```bash
grimoire remove relecteur-seo
```

Son fichier est rangé dans `_archive/`, rien n'est supprimé. Si tu avais changé un agent de Grimoire, c'est la version
de Grimoire qui revient.
