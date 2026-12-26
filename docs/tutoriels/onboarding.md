---
audience: utilisateur
---

# Les premières semaines

Tu as fait [ton premier projet](premier-projet.md). Voici quoi essayer ensuite, du plus utile au plus avancé. Rien n'est
obligatoire.

## Confier un vrai travail

L'assistant comprend ta demande et choisit l'agent qui s'en charge. Tu peux aussi le nommer :

> Demande à `security-auditor` de relire la page de connexion.

Tes agents dépendent de l'[équipe](../guides/choisir-un-archetype.md) posée dans ton projet, et tu peux
[créer les tiens](../guides/creer-un-agent.md).

Quand ta demande est encore floue, dis-le aussi : « Aide-moi à cadrer cette idée. » L'assistant te pose ses questions une
par une, puis rédige les exigences, que tu valides. Voir [Du besoin à la recette](../guides/du-besoin-a-la-recette.md).

## Ne plus croire un agent sur parole

`grimoire start` installe Grimoire sans contrôle. Le jour où un travail compte, lance ceci dans ton projet :

```bash
grimoire up
```

À partir de ta première tâche, un agent ne peut plus la fermer sans preuve : une commande qui passe, ou une relecture.
[Le refus de preuve](../explications/le-refus-de-preuve.md) montre à quoi cela ressemble.

Pour vérifier que ce contrôle se déclenche vraiment :

```bash
grimoire up . --prove
```

La commande crée une tâche jetable, lance ce que ton assistant lance à l'ouverture d'une session, et regarde si le
contrôle réagit. Elle échoue s'il est désactivé, introuvable ou sans effet, là où `grimoire doctor` le voit seulement
installé. Elle prend moins de 60 secondes sur une installation neuve : une version plus lente n'est pas publiée.

<!-- up-prove-budget-s: 60 -->

## Faire retenir ce qui compte

Demande à l'assistant de retenir une décision, ou écris-la toi-même :

```bash
grimoire memory remember "On déploie le mardi, jamais le vendredi" --type decisions
grimoire memory recall "quel jour on déploie"
```

Les agents retrouvent ces notes quand ils commencent une tâche. Une décision qui change se remplace sans effacer
l'ancienne. Voir [La mémoire du projet](../explications/memoire.md).

## Réunir tes projets

```bash
grimoire cockpit scan ~/dev        # montre les projets trouvés et demande
grimoire cockpit prune --dry-run   # montre ceux dont le dossier a disparu
grimoire cockpit prune             # les retire de la liste
```

Le tableau de bord les affiche ensuite ensemble, dans « Tous les projets ».

## Adapter Grimoire à ton projet

| Tu veux | La commande |
|---|---|
| Créer un agent à toi | `grimoire add <nom> -d "<ce qu'il fait>"` |
| Décrire ton code aux agents, sans appeler d'IA | `grimoire onboard brownfield` |
| Changer d'équipe d'agents | `grimoire up . -a web-app` |
| Voir les savoir-faire qui conviennent à ton projet | `grimoire expertise list --detected` |
| Choisir une autre mémoire | `grimoire memory up --profile standard --apply` |
| Voir toutes les commandes | `grimoire --all --help` |

## Travailler à plusieurs

Enregistre `project-context.yaml` et le dossier `_grimoire/` dans git, avec ton code : les réglages, les consignes et tes
agents y sont. Chaque personne installe ensuite Grimoire et lance `grimoire start`.

La liste des tâches est faite pour une seule machine. Pour vous répartir le travail, voir
[Travailler en équipe](../guides/travail-en-equipe.md).
