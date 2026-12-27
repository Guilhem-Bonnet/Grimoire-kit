---
audience: utilisateur
---

# Dépanner

Commence toujours par cette commande, dans le dossier de ton projet :

```bash
grimoire doctor
```

Elle dit ce qui est « À réparer » et ce qui est « À surveiller », avec la commande à lancer quand elle la connaît. Si elle répond « Tout va bien », le problème vient d'ailleurs : cherche-le ci-dessous.

## Installer et ouvrir

### La commande grimoire est introuvable

Le terminal ne connaît pas encore le dossier où elle est installée. Lance la ligne qui correspond à ton installation, puis ferme et rouvre le terminal :

```bash
uv tool update-shell   # installé avec uv
pipx ensurepath        # installé avec pipx
```

### L'installation est refusée : « externally-managed-environment »

Ton système protège son Python, et `pip install` n'a pas le droit d'y toucher. Installe Grimoire à part :

```bash
uv tool install grimoire-kit   # ou : pipx install grimoire-kit
```

### « requires Python 3.12 » ou plus

`uv` sait télécharger le bon Python, sans changer celui de ta machine :

```bash
uv tool install --python 3.12 grimoire-kit
```

### « Ce dossier contient tous tes projets »

Le terminal s'ouvre dans ton dossier personnel, et Grimoire s'installe dans un seul projet. Tape `cd`, une espace, fais glisser le dossier de ton projet dans la fenêtre du terminal, valide, puis relance la commande.

Pas encore de projet ? Crée son dossier :

```bash
mkdir mon-projet
cd mon-projet
```

### La page ne s'ouvre pas

1. Relance `grimoire start` dans le dossier du projet. La commande affiche une adresse : copie-la dans ton navigateur.
2. Si elle ne répond toujours pas, arrête le tableau de bord et rouvre-le :

   ```bash
   grimoire cockpit stop
   grimoire start
   ```

L'adresse commence par `http://127.0.0.1` : elle ne marche que sur la machine où tu as lancé la commande.

### Mon projet n'est pas dans la liste

Lance `grimoire start` dans son dossier : il s'y ajoute. Pour en ajouter plusieurs, ouvre **Projets**, puis **Gérer les projets**.

## L'assistant

### « Je n'ai personne pour te répondre ici »

Grimoire fait parler l'assistant installé sur ta machine, il n'en fournit pas. Installe [Claude Code](https://code.claude.com/docs/fr/setup), lance-le une fois dans un terminal pour te connecter, puis clique sur **Réessayer**. **Pourquoi ?** montre ce qui manque à chaque assistant trouvé.

### « Tu as atteint ta limite »

C'est la limite de ton abonnement chez le fournisseur de l'assistant, pas celle de Grimoire. Le message dit quand elle revient. En attendant, clique sur le nom de l'assistant et choisis un autre modèle, ou un autre assistant.

### Une tâche confiée ne démarre pas

Ouvre **Réglages**, puis **Dépenses** : la limite du jour est peut-être atteinte, ou les lancements automatiques bloqués. La page dit lequel des deux, et comment reprendre.

### Le bouton « Parler » n'est pas là

La voix est un complément facultatif. Clique sur le nom de l'assistant : la partie **Voix** dit ce qui manque, avec la commande à lancer.

## La mémoire

```bash
grimoire memory status
```

### Une partie est arrêtée, ou elle ne répond pas

La commande dit laquelle et comment la relancer. Tes souvenirs ne sont pas perdus : ils redeviennent lisibles dès que le service répond.

### La recherche ne trouve rien

Regarde d'abord s'il y a quelque chose à trouver :

```bash
grimoire memory list
```

Si la liste est vide, rien n'a encore été noté. Pour noter quelque chose toi-même :

```bash
grimoire memory remember "On garde SQLite tant que le volume tient"
```

## Mettre à jour

### Une mise à jour reste en attente

Elle attend ta réponse avant de retirer des fichiers. Relance `grimoire update` : elle reprend où elle en était et dit ce qu'il reste à décider. Dans le cockpit, page **Projets**, « Demander à l'assistant » te l'explique. Voir [Mettre à jour un projet](mettre-a-jour.md#sil-reste-une-question).

### Revenir à la version d'avant

```bash
grimoire update --undo
```

La commande montre ce qui change, puis demande. Ta mémoire, tes preuves et tes personnalisations restent.

## Les protections

Dans Claude Code ou Copilot, Grimoire vérifie certaines actions de l'agent avant qu'elles partent. Quand cette vérification tombe en panne, elle refuse, par prudence.

### Si toutes les actions sont refusées

Chaque commande et chaque modification est refusée, avec un message comme « garde avant outil en panne » ou « hook indisponible ». L'agent ne peut pas se réparer seul, puisque ses outils sont refusés. Dans un terminal :

```bash
grimoire doctor   # nomme ce qui ne se lance pas
grimoire up       # réinstalle les protections
```

Si `grimoire` lui-même ne se lance plus, réinstalle-le : `uv tool install --force grimoire-kit`, ou `pipx reinstall grimoire-kit`.

En dernier recours, retire à la main la ligne `"onFailure": "block"` du hook `PreToolUse` dans `.claude/settings.json`. L'agent n'est alors plus arrêté quand la protection est en panne, et le prochain `grimoire up` remet la ligne.

??? note "Pourquoi elle refuse, et les délais"

    Le hook `PreToolUse` est émis en échec fermé (`"onFailure": "block"`, Claude Code 2.1.295 ou plus). Quatre
    causes possibles :

    - la garde répond trop tard : Claude Code l'interrompt à son `timeout` et refuse, avec `timed out`. Les projets
      installés en 3.92.0 portent `"timeout": 10`, trop court sur une machine chargée ; `grimoire up` écrit 30 s, et
      `grimoire doctor` signale un délai plus court. Un délai posé dans `.claude/settings.local.json` se corrige à la
      main : `grimoire up` n'écrit pas ce fichier ;
    - le kit répond mais une panne interne l'empêche de juger : le refus nomme la panne ;
    - le kit ne se charge plus (mise à jour cassée, dépendance absente) : `grimoire-hook` répond par un refus « hook
      indisponible » ;
    - `grimoire-hook` est introuvable : c'est Claude Code qui refuse, avec sa propre erreur.

    **Sous GitHub Copilot**, une erreur de la garde refuse aussi l'action, mais un dépassement de délai la laisse
    toujours passer : c'est le comportement de l'hôte. `grimoire up` écrit donc `"timeoutSec": 30` dans
    `.github/hooks/grimoire-pre-tool-use.json`, et `grimoire doctor` avertit quand ce délai est plus court. Ce qui
    reste hors de portée de la garde est listé dans `.github/hooks/README.md`.

### Les protections ne se lancent pas : Grimoire est dans un venv

L'éditeur lance les protections sans le venv activé dans ton terminal : il ne trouve pas `grimoire-hook`. `grimoire doctor` le signale. Deux façons de réparer, au choix :

```bash
uv tool install grimoire-kit   # Grimoire devient visible de partout
grimoire host sync             # ou : réécrit les protections avec le chemin du venv
```

??? note "Le serveur d'outils (MCP) suit la même règle"

    Un nouveau projet reçoit dans `.mcp.json` la commande `${CLAUDE_PROJECT_DIR:-.}/.venv/bin/grimoire-mcp`. Sur un
    projet existant, `.mcp.json` n'est jamais réécrit : si `grimoire doctor` signale `mcp_grimoire`, corrige sa ligne
    `command`, ou installe Grimoire avec `uv tool`. `GRIMOIRE_HOOK_COMMAND` et `GRIMOIRE_MCP_COMMAND` forcent la
    commande écrite.

## VS Code et Copilot

Les modèles limités, les confirmations à répétition, les coupures réseau et les processus de test qui s'accumulent sont traités dans [VS Code](vscode.md).

## Demander de l'aide

Ouvre une [issue sur GitHub](https://github.com/Guilhem-Bonnet/Grimoire-kit/issues) avec ce que tu voulais faire, ce qui s'est passé, et la réponse de :

```bash
grimoire doctor --all
```

Relis-la avant de l'envoyer : elle contient le chemin de ton projet et l'adresse de tes services.
