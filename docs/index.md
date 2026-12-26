---
audience: utilisateur
---

# Grimoire

Grimoire s'installe dans ton dépôt et te donne, pour le code que tu confies à des agents (Claude Code, Copilot), un tableau de bord local, des tâches, la mémoire du projet et un contrôle des preuves.

## Commencer

Installe Grimoire avec [uv](https://docs.astral.sh/uv/getting-started/installation/) :

```bash
uv tool install grimoire-kit
```

Puis, dans le dossier de ton projet :

```bash
grimoire start
```

La commande demande avant d'écrire, puis ouvre le tableau de bord dans ton navigateur.

- [Premier projet](tutoriels/premier-projet.md) : la suite, pas à pas.
- [Installer avec ses réglages](guides/installer-avec-ses-reglages.md) : choisir la mémoire, les agents et le niveau de contrôle.
- [Dépanner](guides/depannage.md) : quand quelque chose ne marche pas.

## Les cinq outils

| Outil | Ce qu'il fait | Page |
|---|---|---|
| Le tableau de bord | affiche tes projets, leurs tâches et leur mémoire, sur ta machine | [Le tableau de bord](explications/le-tableau-de-bord.md) |
| Les tâches | une session prend une tâche et te rend son travail à relire | [Les tâches et les sessions](explications/les-taches-et-sessions.md) |
| La mémoire du projet | ce que le projet a décidé reste d'une session à l'autre | [La mémoire du projet](explications/memoire.md) |
| Le contrôle des preuves | une tâche n'avance pas sans la preuve attendue | [Le contrôle des preuves](standard/index.md) |
| L'installation | une commande l'installe, une autre la met à jour, une autre dit ce qui ne va pas | [Installer avec ses réglages](guides/installer-avec-ses-reglages.md) |

## Le manuel, par ce que tu cherches

- [Tutoriels](tutoriels/index.md) : apprendre en faisant, une séance à la fois.
- [Guides](guides/index.md) : atteindre un but précis.
- [Référence](reference/index.md) : les commandes, la configuration, l'API, exactes et complètes.
- [Explications](explications/index.md) : comprendre pourquoi les choses sont faites ainsi, et où elles s'arrêtent, dans [Les limites](explications/les-limites.md).
- [Cadrages](cadrage/portail-connaissance.md) : les chantiers proposés, avant décision, à commencer par le portail de connaissance local.
