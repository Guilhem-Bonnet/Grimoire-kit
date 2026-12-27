---
audience: utilisateur
---

# Premier projet

Cinq étapes, de l'installation à ta première tâche. Tu n'as rien à régler : les choix par défaut conviennent, et tout se change plus tard.

## Avant de commencer

Il te faut deux programmes sur ta machine :

- **Un assistant**, comme [Claude Code](https://code.claude.com/docs/fr/setup). C'est lui qui te répond et qui travaille, avec ton compte : Grimoire n'en fournit pas. Lance-le une fois et connecte-toi.
- **[uv](https://docs.astral.sh/uv/getting-started/installation/)**, qui installe Grimoire. Si tu utilises déjà `pipx` avec Python 3.12 ou plus, il convient aussi.

## 1. Installer Grimoire

Dans un terminal :

```bash
uv tool install grimoire-kit   # ou : pipx install grimoire-kit
```

La commande `grimoire` existe maintenant sur ta machine. Si le terminal répond « commande introuvable », ferme-le et rouvre-le, ou va voir [Dépanner](../guides/depannage.md#la-commande-grimoire-est-introuvable).

## 2. L'ouvrir sur ton projet

Va dans le dossier de ton projet, puis :

```bash
grimoire start
```

La première fois, Grimoire dit ce qu'il va ajouter et te demande ton accord : quelques dizaines de petits fichiers, surtout dans un dossier `_grimoire/`. Il ne supprime rien. Ensuite ton navigateur s'ouvre sur le tableau de bord.

Pour voir la liste avant de décider : `grimoire init --dry-run`. Rien n'est écrit.

La même commande sert tous les jours : si Grimoire est déjà là, elle ouvre seulement le tableau de bord.

!!! tip "La page ne s'ouvre pas ?"
    Copie l'adresse que la commande affiche dans ton navigateur. Elle commence par `http://127.0.0.1` : elle ne marche que sur cette machine.

## 3. Dire ce que tu veux

Tu arrives sur l'assistant. Écris-lui comme à un collègue, par exemple :

> Explique-moi ce que fait ce projet.

ou bien :

> Le bouton « Exporter » ne marche plus, tu peux regarder ?

S'il doit choisir à ta place ou faire quelque chose de sensible, il te pose la question avant. L'assistant ne démarre que quand tu lui écris : rien ne tourne dans ton dos.

Quand il veut lancer une commande ou modifier un fichier, il te montre l'action exacte et ce qu'elle peut avoir de risqué. Tu réponds avec un bouton :

- **Autoriser une fois** : il le fait, et te redemandera la prochaine fois.
- **Refuser** : il ne le fait pas.
- **Explique-moi d'abord** : il ne fait rien, il t'explique avec des mots simples, puis il te redemande.
- **Toujours autoriser…** : il ne te redemandera plus pour ce qui est écrit sur le bouton.

Dans le doute, choisis **Explique-moi d'abord**.

## 4. Suivre une tâche

Pour un travail que tu veux garder et vérifier, ouvre **Travail**, puis **Nouvelle tâche**. Dis ce qu'il faut faire et à quoi tu verras que c'est fini.

La même chose existe dans le terminal :

```bash
grimoire task add "Réparer l'export" -a "le bouton Exporter télécharge un fichier" --ready
grimoire task list
```

La page **À traiter** rassemble ce qui attend ta réponse ou ta décision. Si elle est vide, tu n'as rien à faire.

## 5. Garder Grimoire en forme

| Tu veux | La commande |
|---|---|
| Vérifier que tout marche, et savoir quoi réparer | `grimoire doctor` |
| Mettre à jour Grimoire | `grimoire update` |
| Annuler la dernière mise à jour | `grimoire update --undo` |
| Fermer le tableau de bord | `grimoire cockpit stop` |
| Retirer Grimoire du projet | `grimoire uninstall` |

Aucune ne supprime ton travail. `uninstall` montre d'abord ce qui partirait, puis te demande.

## La suite

- [Le tableau de bord](../explications/le-tableau-de-bord.md) : ses six pages, et ce qu'il ne fait pas.
- [Dépanner](../guides/depannage.md) : quand quelque chose coince.
- [Installer avec ses réglages](../guides/installer-avec-ses-reglages.md) : choisir la mémoire, le contrôle des preuves, plusieurs assistants.
- [Toutes les commandes](../reference/cli/index.md).
