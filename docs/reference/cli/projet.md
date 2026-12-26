---
audience: référence
---

# Le projet : création, état et diagnostic

## Commandes principales

### `grimoire start`

La première commande à taper, dans le dossier du projet : elle installe Grimoire
s'il n'y est pas, démarre le tableau de bord en arrière-plan et ouvre le
navigateur sur ce projet.

```bash
grimoire start [DOSSIER] [OPTIONS]
```

| Option | Description | Défaut |
|--------|-------------|--------|
| `--yes, -y` | Installer sans demander | `false` |
| `--no-open` | Ne pas ouvrir le navigateur | `false` |
| `--port, -p` | Port local du tableau de bord | `8420` |

- **Quel projet** : le premier installé (`project-context.yaml` et `_grimoire/`)
  en remontant depuis `DOSSIER`, sinon la racine git, sinon `DOSSIER`. Le dossier
  personnel, ses parents et la racine du disque ne sont jamais un projet.
- **Installation** : celle d'`init` en mode express, sans Docker ni aucun service.
  Un projet déjà installé n'est pas réécrit. Une installation interrompue se
  termine à la commande suivante, sans reposer la question.
- **Sans terminal** et sans `-y`, rien n'est écrit et la commande sort en erreur.
- **Tableau de bord** : s'il tourne déjà, le projet y est ajouté et son port est
  conservé ; s'il ne répond plus, la commande le dit. Si le port est pris par un autre programme, ou par le tableau de bord
  d'un autre compte, la commande en prend un libre et le dit.
- **Arrêt** : `grimoire cockpit stop`.

### `grimoire init`

Installe Grimoire dans un projet, sans demander de preuve avant de fermer une tâche : c'est `grimoire up` qui l'ajoute.

```bash
grimoire init [PATH] [OPTIONS]
```

| Option | Description | Défaut |
|--------|-------------|--------|
| `--name TEXT` | Nom du projet | celui du dossier |
| `--archetype, -a` | Équipe d'agents, ou plusieurs séparées par des virgules (la liste : `grimoire registry list`) | choisie d'après le projet |
| `--backend, -b` | Où va la mémoire (`auto`, `local`, `lexical`, `tantivy-local`, `qdrant-local`, `qdrant-server`, `weaviate-server`, `mempalace`, `ollama`) | `auto` |
| `--memory-profile, -m` | Ce que la mémoire sait faire : `lexical`, `standard`, `graphe`, `complet` | le plus complet que la machine permet |
| `--memory-collection TEXT` | Nom de la collection, sur un serveur de mémoire partagé | tiré du nom du projet |
| `--memory-stack up` | Démarrer avec Docker les services de la mémoire, comme le fait `-y` | non |
| `--yes, -y` | Aucune question | `false` |
| `--interactive, -i` | Poser les questions même sans vrai terminal | `false` |
| `--no-cockpit` | Ne pas ajouter le projet au tableau de bord (comme la variable `GRIMOIRE_NO_COCKPIT`) | `false` |
| `--force, -f` | Tout reprendre de zéro : `project-context.yaml` est réécrit | `false` |
| `--dry-run` | Dire ce qui serait écrit, sans rien écrire | `false` |
| `--output, -o` | Format de sortie : `text` ou `json` | `text` |

Dans un projet où Grimoire est déjà installé, la commande s'arrête et renvoie à `grimoire up`.

La mémoire se choisit comme une composition, pas comme un backend : le profil
fixe les sept couches du Memory OS d'un coup (mémoire courte, sémantique,
sidecar structuré, graphes, mémoire chaude, visualisation).

`--backend auto` (le défaut, y compris avec `-y`) n'attache **jamais**
silencieusement le projet à un service mémoire trouvé sur la machine
(issue #496). L'étape Mémoire pose plutôt la composition la plus riche que
cette machine peut servir : `complet` (Weaviate + Neo4j + Redis) dès que Docker
répond, sinon `standard` (Qdrant embarqué, aucun service) avec un moteur
d'embedding local installé (fastembed/sentence-transformers), `lexical` sinon.
`-y` vaut consentement et démarre la pile `complet` ; `--memory-stack up` donne
le même consentement hors `-y`. Sans l'un ni l'autre, `complet` est configuré
sans être démarré et `grimoire doctor` le signale. Sur un
backend partagé choisi explicitement, la collection est nommée d'après le
projet (son slug) ; pour s'attacher à une collection déjà peuplée,
`--memory-collection` est requis. Voir
[Système de mémoire](../../explications/memoire.md).

| Profil | Ce que la mémoire sait faire | Ce qu'il demande |
|--------|------------------------------|------------------|
| `lexical` | Chercher par mots | rien : un fichier du projet |
| `standard` | Chercher par mots, et par le sens quand un moteur est présent | aucun service |
| `graphe` | Relier en plus les connaissances, le code et les tâches | Weaviate et Neo4j |
| `complet` | Partager en plus une mémoire rapide entre agents | Weaviate, Neo4j et Redis |

`--lite` et `--profile lite` ne servent plus : l'installation est la même avec ou sans. Ils restent acceptés, avec un
avertissement.

**Sans terminal interactif** (stdin redirigé, CI, `grimoire init < /dev/null`), `init`
n'ouvre pas l'assistant : il suit le chemin express de `-y` et le dit sur stderr,
une fois, avant d'écrire — « mode non interactif, équivalent à -y » —, avec la
commande qui le rejoue guidé (`grimoire init --interactive`). Avec `-y` explicite,
rien de plus n'est affiché : le choix a été fait. Quand rien dans le projet ne désigne
une équipe d'agents, le rapport dit que c'est une supposition et comment en changer.

Sur un projet qui a déjà du code, le rapport d'`init` propose
`grimoire onboard brownfield` (et la clé `onboard` en sortie JSON) ; en mode
interactif, une confirmation (non par défaut) le lance tout de suite.

### `grimoire onboard brownfield`

Documente un projet existant à partir de son code, sans modèle ni réseau, et
de façon déterministe (deux appels sur le même code écrivent les mêmes
octets).

```bash
grimoire onboard brownfield .            # écrit la base
grimoire onboard brownfield . --check    # à jour ? (code 1 si périmée ou invérifiable)
grimoire onboard brownfield . --json     # résumé machine
```

Écrit `_grimoire-output/knowledge/project-knowledge.md` (vue courte) et
`project-knowledge.json` (détail) : composants et responsabilité déclarée
(docstring), points d'entrée (scripts `pyproject.toml`, garde `__main__`,
serveurs, scripts et `bin` de `package.json`), commandes de test, lint,
typage et build, dépendances déclarées et importées, conventions observées,
zones à risque (gros modules, composants qu'aucun test n'importe, couverture
lue dans `coverage.xml`) et carte des tests.

- **Sources.** Chaque fait cite `fichier:ligne` et porte l'empreinte des
  fichiers cités. Une commande est *déclarée* (`project-context.yaml`),
  *observée* (script, cible `Makefile`, configuration d'outil) ou *supposée*
  (défaut d'un marqueur) ; sinon elle reste inconnue. Une couverture sans
  `coverage.xml` est « non mesurée », jamais nulle.
- **Fraîcheur.** `--check` recalcule les empreintes avec la mécanique du
  graphe de code (`codegraph/freshness.py`) : `current`, `stale` (fichiers
  ajoutés, modifiés, supprimés et faits touchés) ou `unverified` (base
  absente ou illisible). Rien n'est écrit.
- **Questions ouvertes.** L'intention métier, la responsabilité d'un
  composant sans docstring, la raison d'un gros module et une commande
  supposée ne sont pas devinées : elles sont listées comme questions non
  bloquantes, au format des questions structurées
  (`grimoire task ask <tâche> --from _grimoire-output/knowledge/project-knowledge.json`).
- **Agents.** Si `_grimoire/_memory/shared-context.md` existe, un bloc court
  balisé y renvoie vers la base et vers `--check` (remplacé à chaque
  génération, le reste du fichier intact) ; `--no-memory` s'en abstient.
- **Limites.** Le graphe ne lit que Python : JS/TS est lu par motifs
  (fichiers, imports relatifs et nus, serveurs), sans symboles ni
  responsabilité. Un composant testé seulement par sous-processus apparaît
  comme non testé. L'installation du kit (`_grimoire*`), les dossiers cachés
  et les dépendances installées ne sont pas lus.

### `grimoire doctor`

Dit si le projet va bien, et sinon quoi faire. Par défaut, seuls le verdict, ce qui est à réparer et ce qui est à surveiller s'affichent, chacun avec sa commande quand elle est connue.

```bash
grimoire doctor [PATH] [--fix] [--all]
```

| Option | Description |
|--------|-------------|
| `--fix` | Auto-correction des répertoires manquants |
| `--all` | La liste complète, un contrôle par ligne (la sortie JSON est la même avec ou sans) |

Vérifie : config YAML, répertoires, archétype, backend, validation sémantique, dépendances optionnelles, version Python.
Elle lance aussi le serveur MCP `grimoire` déclaré dans `.mcp.json` (`grimoire-mcp --help`), seulement si c'est celui du `grimoire` en cours ou celui de ton `PATH` ; sinon elle dit « démarrage non vérifié » et donne la commande.
Avec `--fix`, les répertoires manquants sont créés automatiquement.

### `grimoire status`

Affiche le statut du projet (agents, mémoire, config).

```bash
grimoire status [PATH]
```

### `grimoire validate`

Vérifie les réglages du projet dans `project-context.yaml` : une valeur que Grimoire ne comprend pas, ou un fichier mal
écrit, avec sa ligne. Le code de sortie est 1 dès qu'il y a quelque chose à corriger.

```bash
grimoire validate [PATH]
```

### `grimoire lint`

Lint avancé : valide structure, types, contraintes et références dans le YAML config.

```bash
grimoire lint [PATH] [OPTIONS]
```

| Option | Description | Défaut |
|--------|-------------|--------|
| `--format, -f` | Format de sortie : `text` ou `json` | `text` |

Accepte un chemin vers un fichier `.yaml`/`.yml` ou un répertoire (cherche `project-context.yaml`).

```bash
# Lint du projet courant
grimoire lint .

# Lint d'un fichier spécifique
grimoire lint configs/project-context.yaml

# Sortie JSON (pour CI)
grimoire lint . --format json
```

### `grimoire up`

Installe Grimoire dans un projet, ou le remet à jour. On peut relancer la commande sans risque : la réponse dit ce qui a
changé, ou que rien n'a changé.

```bash
grimoire up [PATH] [OPTIONS]
```

| Option | Description |
|--------|-------------|
| `--dry-run` | Dire ce qui changerait, sans rien écrire |
| `--archetype, -a` | Équipe d'agents ; sur un projet déjà installé, elle remplace la sienne |
| `--needs` | Régler le contrôle des preuves d'après un besoin ([la liste](../../guides/installer-par-besoins.md)) |
| `--no-standard` | Ne pas demander de preuve avant de fermer une tâche |
| `--interactive, -i` | Répondre à des questions, à la première installation |
| `--name`, `--backend` | Comme pour `init` ; ne servent qu'à la première installation |
| `--user` | Ton nom, écrit dans `project-context.yaml` |
| `--no-cockpit` | Ne pas ajouter le projet au tableau de bord |
| `--prove` | Vérifier pour de vrai, sur une tâche jetable, que le contrôle des preuves fonctionne |
| `--details` | Montrer aussi chaque étape, dans un tableau |

Avec `-o json`, la réponse donne `ok`, `actions` (ce qui a changé), `notes` (ce qui mérite un regard) et `steps` (chaque
étape). Un programme lit ces champs, jamais le texte.

Sur un projet existant, elle régénère les fichiers de Grimoire (`_grimoire/kit/`, agents et commandes des assistants,
instructions) et rafraîchit ceux du contrôle des preuves que le projet n'a pas modifiés. Ce qui est à toi
(`project-context.yaml`, `.mcp.json`, la mémoire, les décisions de conformité, tout `_grimoire/overrides/`) n'est jamais
réécrit.

**Changer d'équipe.** `grimoire up -a web-app` remplace l'équipe d'un projet installé. Les nouveaux agents arrivent ; ceux
de l'ancienne équipe sont rangés dans `_archive/`, avec une note qui dit comment les reprendre. Dans
`project-context.yaml`, seul le choix de l'équipe change, tes commentaires restent. Tes propres copies d'agents et la
mémoire ne bougent pas. Ajoute `--dry-run` pour voir d'abord.

Le profil du standard suit la même règle : les `--needs` passés à l'installation
sont persistés dans `_grimoire/standard/install-manifest.yaml` et réutilisés à
chaque `up` sans argument — un `up` nu ne rétrograde jamais un profil vers
`starter` (#344). Si le profil déjà en place est plus large que celui qu'un
`up` nu résoudrait, il est préservé et l'étape rapporte `skipped`. Seul un
`--needs` explicite qui réduit le périmètre est honoré, et il est alors
rapporté comme un changement de profil, jamais comme `done`.

Seuls les fichiers qui changent sont écrits : sans nouvelle version de Grimoire, aucun ne l'est.

### `grimoire agent override`

Quand Grimoire change un agent dont tu as ta propre version (`_grimoire/overrides/agents/`), `grimoire doctor` le dit et
donne la commande à lancer : `convert` si seuls des réglages diffèrent, `keep` sinon.

```bash
grimoire agent override keep <nom>                # garder ta version, après l'avoir relue
grimoire agent override convert <nom> --dry-run   # voir ce que ta copie deviendrait
grimoire agent override convert <nom>             # n'y laisser que tes changements
```

`keep` ne change que l'empreinte notée dans l'en-tête (`kit_source_hash`) : `doctor` n'en parle plus, jusqu'au prochain
changement de cet agent. `convert` refuse quand le texte de l'agent a été modifié, ou quand
l'en-tête porte un champ ou un commentaire à toi qu'elle ne saurait pas garder. Le détail est dans
[Le fichier d'un agent](../fichier-agent.md#changer-un-agent-de-grimoire).

### `grimoire migrate`

Fait passer un projet créé avant la frontière kit/overrides sur cette frontière.
Opération unique : une fois faite, `grimoire up` suffit.

```bash
grimoire migrate [PATH]              # montre ce qui bougerait, n'écrit rien
grimoire migrate [PATH] --apply      # exécute, après snapshot
grimoire migrate [PATH] --adopt-kit  # reprend la version du kit sur les fichiers qui la masquaient
grimoire migrate [PATH] --restore 20260826T193210Z
```

Chaque fichier de l'ancien emplacement est classé par son contenu : s'il
correspond à quelque chose que le kit a livré un jour (catalogue d'empreintes
embarqué), il est régénéré dans `_grimoire/kit/` si le kit le livre encore ;
s'il ne le livre plus, il est retiré et l'instantané en garde une copie
(`_grimoire-output/.migrations/`). Sinon il est considéré comme
étant celui du projet et déplacé dans `_grimoire/overrides/`. Un contenu non
reconnu n'est jamais supprimé.

Le plan signale les fichiers qui vont **masquer** un fichier du kit : ceux-là
cesseront de recevoir les mises à jour. S'ils ne contiennent aucune
customisation, `--adopt-kit` les remet sous la responsabilité du kit.

### `grimoire diff`

Affiche les différences entre la config actuelle et les défauts de l'archétype.

```bash
grimoire diff [PATH]
```

| Option | Description |
|--------|-------------|
| `--output, -o` | Format de sortie : `text` ou `json` |

### `grimoire env`

Affiche les informations d'environnement (version, Python, dépendances, OS).

```bash
grimoire env
```

| Option | Description |
|--------|-------------|
| `--output, -o` | Format de sortie : `text` ou `json` |

### `grimoire version`

Affiche des informations étendues sur la version (grimoire, Python, plateforme, projet actif).

```bash
grimoire version
```

| Option | Description |
|--------|-------------|
| `--output, -o` | Format de sortie : `text` ou `json` |

### `grimoire schema`

Exporte le JSON Schema (Draft 2020-12) pour `project-context.yaml`.

```bash
grimoire schema
```

Utile pour l'autocomplétion YAML dans les IDE (VS Code, JetBrains) et la validation CI.

### `grimoire check`

Exécute lint + validate + vérification de structure en une seule passe.

```bash
grimoire check [PATH]
```

Phases :

1. **Lint** — validation du schéma YAML
2. **Validate** — vérification de la config chargée (`GrimoireConfig.validate()`)
3. **Structure** — vérification des répertoires requis (`_grimoire/`, `_grimoire/_memory/`, `_grimoire-output/`)

Code de sortie `1` si un problème est détecté.

---

## Surfaces hôtes

Le groupe `grimoire host` projette le projet sur ce que chaque hôte sait
exécuter. Détail et dégradations par hôte : [Surfaces hôtes](../hotes.md).

| Commande | Description |
|---|---|
| `grimoire host list` | Hôtes connus, surfaces natives de chacun, hôte détecté |
| `grimoire host surface` | Description host-neutre du projet |
| `grimoire host sync --host all` | Générer les surfaces (`--dry-run`, `--force`). Les règles `team` et `project` partent en `.cursor/rules/grimoire-rules*.mdc` (`globs:`) et `.github/instructions/grimoire-rules*.instructions.md` (`applyTo:`) ; le fichier d'une règle retirée est retiré |
| `grimoire host status` | Écart entre ce que le projet déclare et ce que l'hôte exécute |
| `grimoire host matrix` | Matrice règle × hôte calculée depuis ce que chaque émetteur écrit ; sort en 1 si une règle n'est ni appliquée ni déclarée dégradée |
| `grimoire host probe` | Vérifie sur le disque que les fichiers et hooks émis sont présents et à jour, sans rien écrire ; sort en 1 si un fichier manque, est périmé ou édité à la main |
| `grimoire host run <slug>` | Corps d'une commande, pour un hôte sans commandes natives |
| `grimoire host hook --host <h> --event <e>` | Point d'entrée des hooks générés (stdin vers stdout) |

`grimoire init`, `grimoire up` et `grimoire standard init` synchronisent
automatiquement ; l'appel manuel sert après l'ajout ou la modification d'une
persona.

`host list` remonte aussi ce qu'un hôte ne sait pas exécuter, avec le substitut
retenu — dont l'ouverture d'une session dans un agent, que seul Claude Code sait
faire (`claude --agent <nom>`) : ailleurs la persona d'entrée est remise à la
boucle principale par le hook `session_start`. Voir [Persona d'entrée](../hotes.md#persona-dentree).

## Cadrage produit

Cinq phases posées sous `_grimoire/cadrage/` : brief, brainstorm, compréhension,
exigences, cahier des charges. Le need `--needs project-discovery` (`grimoire
up`/`grimoire standard init`) scaffolde ce dossier par appel de code direct
(`cmd_up.py::_step_cadrage`), pas par une suggestion textuelle. Détail complet,
sévérités et intégration au gate : [docs/cadrage.md](../../guides/cadrage-produit.md).

| Commande | Description |
| --- | --- |
| `grimoire cadrage init` | Poser les cinq phases du cadrage |
| `grimoire cadrage status` | Progression, phase par phase |
| `grimoire cadrage check` | Gate de complétude : exigences et cahier des charges doivent être renseignés |
| `grimoire cadrage plan` | Une tâche du ledger par exigence `REQ-NNN`, ambiguïtés posées en questions (aperçu ; `--yes` écrit, `--check` couverture) |

Le même gate est aussi visible dans `grimoire standard verify`/`gate`/`score`/
`audit` : `error` sur les phases exigences/cahier-des-charges quand le need
`project-discovery` a été choisi, `warning`/`info` sinon (avis, jamais
bloquant).

---

## Gestion de projet

### `grimoire add`

Crée un agent à toi dans `_grimoire/overrides/agents/` et le donne à tes assistants.

```bash
grimoire add NOM [PATH] --description "Ce qu'il fait, et quand l'appeler" [--tools read,search] [--dry-run]
```

| Option | Description |
|--------|-------------|
| `--description, -d` | La phrase que ton assistant lit pour choisir l'agent. Dans un terminal, elle est demandée si tu ne la donnes pas. |
| `--tools` | Ce qu'il peut faire, parmi `read`, `search`, `edit`, `execute` et `web`. Sans cette option : tout. |
| `--dry-run, -n` | Montre le fichier qui serait créé, sans rien écrire |

Le nom est simplifié : « Relecteur SEO » devient `relecteur-seo`. Un fichier déjà là n'est jamais écrasé.

Le pas-à-pas est dans [Créer un agent](../../guides/creer-un-agent.md).

### `grimoire remove`

Retire un agent à toi. Son fichier est rangé dans `_archive/`, rien n'est supprimé. Si tu avais changé un agent de
Grimoire, c'est la version de Grimoire qui revient. Une copie que tu as modifiée chez un assistant reste en place : la
réponse la nomme. Si le retrait est interrompu, relance la même commande, elle finit le travail.

```bash
grimoire remove NOM [PATH] [--dry-run]
```

| Option | Description |
|--------|-------------|
| `--dry-run, -n` | Montre ce qui serait rangé, sans rien écrire |

### `grimoire upgrade`

Migre la structure du projet vers la dernière version.

```bash
grimoire upgrade [PATH] [--dry-run, -n] [-o json]
```

### `grimoire merge`

Fusionne la configuration de deux projets.

```bash
grimoire merge SOURCE TARGET [--dry-run, -n] [--force] [--undo]
```

!!! warning "Confirmation"
    `merge --undo` demande une confirmation interactive. Utilisez `--yes/-y` pour la bypasser.

### `grimoire history`

Affiche l'historique des opérations CLI récentes (audit trail).

```bash
grimoire history [-n LIMIT] [-f FILTER] [-o json]
```

| Option | Description | Défaut |
|--------|-------------|--------|
| `--limit, -n` | Nombre d'entrées à afficher | `20` |
| `--filter, -f` | Filtrer par nom de commande (ex: `add`, `init`) | — |
| `--output, -o` | Format de sortie : `text` ou `json` | `text` |

Les opérations sont enregistrées automatiquement dans `_grimoire/_memory/.grimoire-audit.jsonl` lors de l'exécution de `init`, `add`, `remove`, `config set`, `upgrade`, et `merge`.

### `grimoire setup`

Synchronise l'identité du projet — utilisateur, langues, niveau — entre
`project-context.yaml`, la source de vérité, et les fichiers qui la reflètent
(`.github/copilot-instructions.md`).

```bash
grimoire setup [PATH] --check                       # audit seul, sortie 1 si un miroir diverge
grimoire setup [PATH] --sync                        # réécrire les miroirs depuis project-context.yaml
grimoire setup [PATH] --user Guilhem --skill-level expert --lang Français --doc-lang Français
```

Une option écrit d'abord la section `user:` de `project-context.yaml` — créée
si le projet est antérieur à son introduction — puis les miroirs ; la
vérification finale relit le fichier et compare les miroirs à lui. Un
« All config files are in sync » n'est donc annoncé que s'il est vrai.

### `grimoire repair`

Auto-réparation des problèmes courants détectés par `grimoire doctor`.

```bash
grimoire repair [PATH] [--dry-run] [-o json]
```

| Option | Description | Défaut |
|--------|-------------|--------|
| `--dry-run, -n` | Prévisualise sans modifier | `False` |
| `--output, -o` | Format de sortie : `text` ou `json` | `text` |

Actions de réparation :
- Création des répertoires manquants (`_grimoire/`, `_grimoire-output/`, `_grimoire/_memory/`)
- Nettoyage des entrées d'audit de plus de 90 jours

---
