---
audience: utilisateur
---

# Mettre à jour un projet

## Dans un terminal

Une seule commande, dans le dossier du projet :

```bash
grimoire update
```

Elle met à jour l'outil (fichier vérifié), puis le projet. Une sauvegarde est faite avant tout changement.
L'outil mis à jour est celui que tu viens de lancer : si tu as un autre Grimoire ailleurs (`pipx`, `uv tool`, le
`.venv` d'un projet), il garde sa version.

## Dans le cockpit

Le cockpit met un projet au niveau du Grimoire installé. Dans la page **Projets**, quand une mise à jour est disponible :

1. **Voir la mise à jour** montre les fichiers qui vont changer. Une sauvegarde est prête, rien n'est encore écrit.
2. **Mettre à jour maintenant** la fait, en une minute au plus. Garde la page ouverte.

## S'il reste une question

Tes agents, ta mémoire et tes tâches ne changent pas. Quand Grimoire a un autre changement à faire, il attend ta réponse :

- **Une proposition** : par exemple rattacher une note de la mémoire à l'agent dont elle parle. Accepte ou refuse dans
  la page **Projets**, ou avec `grimoire proposals list`.
- **Des fichiers à supprimer** : la liste s'affiche et attend. Rien n'est supprimé sans ta réponse. Dans le cockpit,
  **Demander à l'assistant** te l'explique en mots simples ; dans Claude Code, tape `/grimoire-upgrade-review`.

Un ancien agent que Grimoire ne livre plus est rangé avec la sauvegarde, dans `_archive/`, jamais supprimé. Un agent que
tu as écrit ou modifié reste en place.

## Revenir en arrière

```bash
grimoire update --undo
```

La commande montre ce qui revient et ce qui part, puis demande. Ta mémoire, tes preuves, tes personnalisations et ton
cahier des charges ne bougent pas. Un fichier que tu as modifié depuis la mise à jour reste tel quel et il est nommé.
Si le projet a été mis à jour autrement depuis (`grimoire up`, par exemple), `--undo` ne touche à rien.

## Si la mise à jour échoue

Corrige ce qu'elle indique et relance `grimoire update` : elle reprend où elle en était. La sauvegarde est dans
`_archive/`, dans le dossier du projet.

## Si ton assistant dit que Grimoire est trop ancien

Les protections qui surveillent la session viennent alors d'une version bien plus ancienne que celle du projet : un
collègue l'a mis à jour, ou ton ordinateur a plusieurs Grimoire. Lance la commande que donne le message, elle vise celui
qui sert, puis rouvre la session.

Si le message revient :

- ton éditeur active peut-être un vieil environnement Python. Dans VS Code, ouvre la palette de commandes, choisis
  « Python: Select Interpreter », prends l'environnement du projet et rouvre la session ;
- si la commande répond que le projet vient d'une version plus récente, cette version n'est pas encore publiée pour toi :
  tu peux continuer, tes protections marchent.

## Pour aller plus loin

- [La mise à jour en détail](../reference/mise-a-jour-en-detail.md) : les étapes, les propositions, les fichiers écrits.
- [Les commandes de mise à jour](../reference/cli/mise-a-jour.md) : les options, l'installation sans réseau.
