---
audience: utilisateur
---

# Questions fréquentes

---

## Installation et réglages

### Comment installer Grimoire ?

```bash
uv tool install grimoire-kit   # ou : pipx install grimoire-kit
```

Le pas-à-pas est dans [Premier projet](../tutoriels/premier-projet.md). Certaines fonctions sont en option, à demander
entre crochets :

```bash
uv tool install "grimoire-kit[qdrant]"  # la mémoire qui cherche par le sens
uv tool install "grimoire-kit[carte]"   # la carte 3D du tableau de bord
uv tool install "grimoire-kit[all]"     # tout
```

### Quelles versions de Python sont supportées ?

Python **3.12+** est requis. Les versions 3.12 et 3.13 sont testées en CI sur Ubuntu, Windows et macOS.

### Comment changer de mémoire ?

```bash
grimoire memory status                          # voir celle du projet
grimoire memory up --profile standard --apply   # en choisir une autre
```

Les choix possibles sont dans [Installer avec ses réglages](installer-avec-ses-reglages.md#choisir-la-memoire).

### Comment vérifier que mon projet est bien configuré ?

```bash
grimoire doctor    # ce qui est à réparer, avec la commande (--all : la liste complète)
grimoire validate  # les réglages de project-context.yaml, et la ligne d'une erreur
grimoire diff      # ce qui diffère des réglages de départ
```

---

## Les agents

### Quelles équipes d'agents existent ?

`grimoire registry list` les montre. La page [Choisir l'équipe d'agents](choisir-un-archetype.md) dit laquelle convient à
quel projet, et comment en changer.

### Comment créer mon propre agent ?

```bash
grimoire add relecteur-seo -d "Relit les pages du site pour le référencement, quand un texte change"
```

Tes assistants le connaissent dès leur prochaine session. La suite est dans [Créer un agent](creer-un-agent.md).

### Puis-je utiliser Grimoire sans MCP ?

Oui. La CLI fonctionne seule. Le serveur MCP est livré avec `grimoire-kit` : rien de plus à installer pour exposer les outils Grimoire.

Sur Mac Intel, le serveur MCP n'est pas compris : ajoute-le avec `pip install "grimoire-kit[mcp]"` (il faut Rust et OpenSSL sur la machine). Sur Windows, prends un Python 64 bits : en 32 bits, l'installation demande ces mêmes outils.

### Combien de jetons Grimoire ajoute-t-il ?

Avec Claude Code, environ 4 000 par conversation, soit 2 % de ce qu'elle peut contenir : ses consignes, la liste des
agents et des commandes, et les noms de ses outils. L'installation et `grimoire doctor --all` donnent le chiffre de ton
projet, à la ligne « Poids ». C'est une estimation : elle se calcule sur ton ordinateur, sans appeler de modèle.

Un assistant qui charge d'avance la définition de chaque outil en reçoit environ 10 000 de plus. Si c'est trop, retire le
serveur `grimoire` de sa configuration : les agents et les commandes marchent sans lui.

---

## Plugins & Extensions

### Comment fonctionne le système de plugins ?

Grimoire utilise les [entry points](https://packaging.python.org/en/latest/specifications/entry-points/) Python :

- `grimoire.tools` — plugins d'outils
- `grimoire.backends` — plugins de backends mémoire

Pour voir les plugins installés : `grimoire plugins list`

### Comment créer un plugin ?

Ajoute un entry point dans le `pyproject.toml` de ton paquet :

```toml
[project.entry-points."grimoire.tools"]
mon-outil = "mon_package.module:ma_fonction"
```

---

## Migration & Compatibilité

### Comment migrer de v2 à v3 ?

Voir le guide de [Migration v2 → v3](migration-v2-v3.md).

```bash
grimoire upgrade --dry-run  # Voir le plan
grimoire upgrade            # Exécuter la migration
```

### Où trouver le changelog complet ?

Dans le [Changelog](../reference/changelog.md) ou sur GitHub : [CHANGELOG.md](https://github.com/Guilhem-Bonnet/Grimoire-kit/blob/main/CHANGELOG.md).

---

## Dépannage

### `grimoire doctor` signale quelque chose

Lance la commande affichée sous chaque ligne, puis relance `grimoire doctor`.

### L'auto-complétion ne fonctionne pas

Installe-la, puis rouvre le terminal :

```bash
grimoire --install-completion
```

Pour le reste, voir [Dépanner](depannage.md).
