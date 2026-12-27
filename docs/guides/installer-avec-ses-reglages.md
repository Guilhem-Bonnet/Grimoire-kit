---
audience: utilisateur
---

# Installer avec ses réglages

`grimoire start` installe Grimoire avec des réglages qui conviennent à la plupart des projets. Cette page sert à les choisir toi-même : un domaine précis, une mémoire partagée, plus ou moins de contrôle, une installation lancée par un script.

## En une commande

`grimoire up` installe Grimoire dans un dossier, met le projet sous contrôle des preuves, puis vérifie le tout :

```bash
grimoire up mon-projet --archetype web-app --name "Mon projet" --user "Alice"
```

Sur un projet déjà installé, elle met à jour les fichiers de Grimoire et ne touche pas aux tiens. Pour voir ce qu'elle ferait, sans rien écrire :

```bash
grimoire up . --dry-run
```

| Tu veux | Ajoute |
|---|---|
| répondre à des questions au lieu de passer des options | `--interactive` |
| des agents adaptés à un domaine, ou en changer plus tard | `--archetype web-app` (la liste : `grimoire registry list`) |
| choisir où va la mémoire | `--backend local` (voir plus bas) |
| choisir le niveau de contrôle d'après un besoin | `--needs solo-prototyping` (la liste est dans [Installer par besoins](installer-par-besoins.md)) |
| installer sans le contrôle des preuves | `--no-standard` |
| ne pas ajouter ce projet au tableau de bord | `--no-cockpit` |

!!! warning "Docker"

    Si Docker tourne sur ta machine, `grimoire up` et `grimoire init -y` démarrent la mémoire la plus complète, qui
    utilise trois services. Pour ne rien démarrer, ajoute `--backend local`. `grimoire start`, elle, ne démarre jamais
    de service.

## Choisir la mémoire

Sans réglage, Grimoire prend la mémoire la plus riche que ta machine peut servir :

| Mémoire | Quand | Ce qu'elle demande |
|---|---|---|
| `lexical` | rien d'autre n'est disponible | rien ; elle cherche par mots |
| `standard` | un moteur de recherche par le sens est installé | un fichier dans ton projet, aucun service |
| `complet` | Docker répond | trois services : Weaviate, Neo4j et Redis |

Pour choisir, ou pour changer plus tard :

```bash
grimoire memory up --profile standard --apply
grimoire memory up --profile complet --start --apply   # démarre aussi les services
```

Une mémoire déjà en marche sur ta machine n'est jamais utilisée sans ton accord : l'installation la signale, c'est tout. Pour t'en servir, nomme-la. Ton projet y reçoit sa propre collection :

```bash
grimoire init . --backend weaviate-server
```

Si une collection de ce nom contient déjà des données, l'installation refuse de s'y attacher. Quand c'est bien celle que tu veux, dis-le :

```bash
grimoire init . --backend weaviate-server --memory-collection nom-existant
```

Le détail est dans [La mémoire du projet](../explications/memoire.md).

## Installer depuis un script

Un script ne peut pas répondre à une question : donne les réponses en options.

```bash
grimoire init . -y --backend local
grimoire setup
grimoire standard init . --needs solo-prototyping
grimoire doctor
```

`grimoire doctor` sort en erreur quand il y a quelque chose à réparer : le script s'arrête là.

## Dire qui tu es et dans quelle langue on te parle

Ces réglages sont dans la partie `user` de `project-context.yaml`. Change-les dans ce fichier, puis recopie-les dans les instructions des assistants :

```bash
grimoire setup
```

Ou en une seule commande :

```bash
grimoire setup --user "Alice" --lang "Français" --skill-level intermediate
```

`grimoire setup --check` dit si tout est à jour, sans rien changer.

## Ajouter tes projets existants au tableau de bord

```bash
grimoire cockpit scan ~/dev         # montre les projets trouvés et demande
grimoire cockpit scan ~/dev --yes   # ajoute tous ceux où Grimoire est installé
```

La recherche descend de quatre niveaux ; `--depth` en change. Un dépôt où Grimoire n'est pas installé est affiché avec la commande qui l'installe.

## Ce qui est écrit dans ton projet

```bash
grimoire init --dry-run   # la liste exacte, fichier par fichier, sans rien écrire
```

| Fichier ou dossier | Ce que c'est |
|---|---|
| `project-context.yaml` | tes réglages, dans un seul fichier |
| `_grimoire/` | les agents, les tâches, la mémoire et le contrôle des preuves |
| `CLAUDE.md`, `AGENTS.md`, `GEMINI.md` ou `.cursorrules` | ce que lit chaque assistant trouvé sur ta machine ; ils renvoient tous aux mêmes instructions |
| `.claude/`, `.github/`, `.cursor/`… | les agents, les savoir-faire et les commandes, là où chaque assistant les cherche |
| `.mcp.json` | les outils de Grimoire, pour les assistants qui savent s'en servir |

Un fichier que tu avais déjà garde ton texte : Grimoire n'y ajoute au plus qu'un bloc délimité. Tout est du texte, à enregistrer dans git avec ton code ; les fichiers temporaires sont déjà ignorés. À la fin, l'installation dit combien de fichiers elle a posés, et où. Pour tout retirer : `grimoire uninstall`, qui montre la liste et demande.

## Compléter les commandes avec Tab

```bash
grimoire --install-completion
```

Rouvre le terminal, tape `grimoire`, un espace, puis la touche Tab.

## Voir aussi

- [Les réglages du projet, un par un](../reference/configuration.md)
- [Toutes les commandes](../reference/cli/index.md)
- [Mettre à jour un projet](mettre-a-jour.md)
