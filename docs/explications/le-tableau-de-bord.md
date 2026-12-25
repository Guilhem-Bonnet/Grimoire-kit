---
audience: utilisateur
---

# Le tableau de bord

Le tableau de bord est une page locale, servie par ta machine, où tu vois tes projets Grimoire, leurs tâches, leur mémoire et l'état de leur installation. Dans le code et dans les commandes, il s'appelle le *cockpit*.

## Ce qu'on y fait

```bash
grimoire start
```

Il s'ouvre sur l'assistant : tu lui écris ou tu lui parles, et le Claude Code de ta machine te répond. La page Dépenses, dans Réglages, dit ce que les agents ont consommé, fixe une limite par jour et arrête les lancements automatiques.

Le menu a six entrées :

| Entrée | Pour quoi faire |
|---|---|
| Assistant | demander quelque chose, par écrit ou à voix haute |
| À traiter | voir ce qui attend ta réponse ou ta décision |
| Travail | suivre les tâches |
| Projets | voir où en sont tes projets, en ajouter ou en retirer |
| Mémoire | retrouver ce que Grimoire a retenu du projet |
| Réglages | choisir les modèles, suivre les dépenses, changer l'apparence ; le reste est rangé sous « Avancé » |

Une septième entrée, **Atelier**, apparaît quand tu l'actives. Elle porte la mention « Test » : tu y prépares un document de cadrage avec l'assistant.

Les commandes et les numéros de tâche sont cachés. Pour les voir, coche « Afficher les détails techniques » dans Réglages, Apparence.

Le choix d'un projet se fait en haut de l'écran ; lancé depuis un dossier Grimoire, le tableau de bord s'ouvre directement sur ce projet.

## Ce qu'il ne fait pas

- Il ne sort pas de ta machine : il est servi sur `127.0.0.1` uniquement.
- Il ne cherche pas tes projets sur le disque. Il lit un registre (`~/.grimoire/cockpit/registry.json`) où `grimoire init` inscrit le projet ; `grimoire cockpit add` ou `grimoire cockpit scan` en ajoutent d'autres, à ta demande.
- Il ne lance rien sans toi : un agent part quand tu écris à l'assistant ou quand tu assignes une tâche. Les lancements automatiques n'existent que si tu les as activés.

## Pour aller plus loin

- Les commandes : [référence du tableau de bord](../reference/cli/tableau-de-bord.md).
- Pourquoi une seule coque plutôt que plusieurs pages : [la décision sur la vue de travail](decisions/adr-006-vue-de-travail.md).
- Les tâches qu'on y suit : [Les tâches et les sessions](les-taches-et-sessions.md).
- Ce qui reste hors de portée : [Les limites](les-limites.md).
