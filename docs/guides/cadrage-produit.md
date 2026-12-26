---
audience: utilisateur
---

# Cadrage produit

Comprendre avant de construire. Le cadrage (brique B4) pose un chemin guidé en
cinq phases — brief, brainstorm, compréhension, exigences, cahier des charges
— matérialisées en artefacts gouvernés sous `_grimoire/cadrage/`. Le kit ne
« pense » pas à votre place : il structure le chemin, mesure la progression et
**gate** la complétude ; la réflexion se fait dans vos sessions d'agents,
guidées par les gabarits.

## Les cinq phases

| # | Fichier | Phase | Discipline | Gate |
|---|---|---|---|---|
| 1 | `01-brief.md` | Brief — l'intention | Une page : le problème, l'utilisateur, pourquoi maintenant | non |
| 2 | `02-brainstorm.md` | Brainstorm — diverger | Diverger sans censure ; noter ce qui est écarté et pourquoi | non |
| 3 | `03-comprehension.md` | Compréhension — l'utilisateur réel | Séparer strictement les *faits* (sourcés) des *hypothèses* (à valider) | non |
| 4 | `04-exigences.md` | Exigences — quoi, pas comment | Priorisées (MoSCoW), chaque exigence porte ses critères d'acceptation | **oui** |
| 5 | `05-cahier-des-charges.md` | Cahier des charges | Consolidation opposable : périmètre, hors-périmètre, risques, jalons | **oui** |

Seules les deux dernières phases sont un **gate** : un cahier des charges
incomplet est une erreur — on ne construit pas sur un engagement flou. Les
phases amont incomplètes restent des avertissements : le chemin est
recommandé, pas imposé.

Dans le cockpit, la page Atelier parle de **documents** et de leurs **parties** :
ce sont les mêmes fichiers que les chantiers (`--chantier`) et les phases de la
ligne de commande.

Un document où rien n'est écrit s'ouvre sur la conversation, pas sur ses cases
vides. Trois chemins : en parler avec l'assistant, répondre à des questions une à
une (sans IA), ou voir le document vide. Dès qu'une partie contient quelque chose,
le document s'ouvre directement.

## Trois façons de démarrer le cadrage

### 1. Le need `project-discovery`, au moment du setup

Le need et la commande se parlent par code, pas par une suggestion textuelle :
choisir `project-discovery` — au wizard web (espace **Piloter**), ou en ligne
de commande — scaffolde réellement `_grimoire/cadrage/` en même temps que le
reste du standard (`cmd_up.py::_step_cadrage`, appelé par
`grimoire up . --needs project-discovery`).

```bash
grimoire up . --needs project-discovery
```

C'est aussi la suggestion que `grimoire up` (sans `--needs`) affiche pour un
projet vierge sans signal particulier — `needs_suggest.py` la recommande
comme point d'entrée, cadrer avant de foncer.

### 2. `grimoire cadrage init`, à la main

Pose les cinq gabarits sans passer par le need — utile pour cadrer un projet
déjà initialisé, ou reprendre un cadrage abandonné (`--force` pour réécrire).

```bash
grimoire cadrage init            # pose les cinq phases
grimoire cadrage status          # progression, phase par phase
grimoire cadrage check           # gate de complétude (exigences + CDC)
```

### 3. Rien du tout

Un projet qui ne cadre jamais reste un projet Grimoire valide — le cadrage
n'est ni un prérequis à `grimoire init`, ni une case du standard obligatoire
par défaut. Il ne devient exigeant qu'au moment où on le demande (voir plus
bas).

## Du cadrage aux tâches : `grimoire cadrage plan`

Identifiez chaque exigence par `REQ-` suivi de chiffres, en tête de ligne ou
dans la première colonne d'un tableau. Ses critères d'acceptation vont en
sous-liste :

```markdown
## Fonctionnelles

- REQ-001 [Must] : l'utilisateur se connecte par lien magique
  - `pytest tests/test_login.py`
- REQ-002 (Should) : export CSV des commandes
  - un test vérifie que l'export contient toutes les commandes

| ID | Exigence | Priorité | Critère d'acceptation |
|----|----------|----------|-----------------------|
| REQ-003 | Temps de réponse < 200 ms | Could | la revue de performance valide le rapport |
```

Ce qui est lu :

- dans une section « Critères d'acceptation », `- REQ-001 : …` ajoute un
  critère à REQ-001 ;
- dans « Priorisation (MoSCoW) », `- REQ-001 : Must` fixe la priorité ;
- dans « Hors périmètre », l'exigence sort du plan, comme une priorité `Won't` ;
- une exigence reprise dans le cahier des charges est la même exigence :
  sa formulation y fait foi. Redéfinie autrement dans un même fichier, c'est
  un conflit à trancher.

Un cadrage sans identifiant reste valide. `cadrage plan` dit alors qu'il ne voit
rien à planifier.

```bash
grimoire cadrage plan            # aperçu ; dans un terminal, propose d'écrire
grimoire cadrage plan --yes      # écrit les tâches et pose les questions
grimoire cadrage plan --check    # couverture : rend 1 s'il reste un trou
grimoire -o json cadrage plan    # le plan en JSON, sans écrire
```

Pour chaque exigence, une tâche du ledger : critères repris tels quels,
`covers: [REQ-…]`, priorité tirée du MoSCoW, classe de vérifiabilité calculée.
Un critère qui n'est qu'une commande entre accents graves devient une commande
de vérification de la tâche. Relancer ne recrée rien : une exigence déjà
couverte par une tâche non annulée est sautée.

Les ambiguïtés deviennent des questions, posées en un seul lot sur une tâche
« Cadrage : trancher les questions des exigences ». Elles arrivent dans la vue
**Décisions** du cockpit :

| Ambiguïté | Question | Bloquante |
|---|---|---|
| Exigence sans critère | « À quoi verra-t-on qu'elle est satisfaite ? » (la réponse humaine devient le critère) | oui |
| Même identifiant défini deux fois dans un fichier | « Quelle formulation fait foi ? » | oui |
| Critère sans verdict reconnu (V2) | « Comment vérifier … ? » | non |
| Deux identifiants pour la même exigence | « Les fusionner ? » | non |

Code de sortie 1 quand une exigence reste sans critère vérifiable ou en conflit.
Corriger le fichier suffit à rendre une question caduque, sans réponse
fabriquée.

## De l'exigence au code, et retour : `grimoire cadrage trace`

`grimoire cadrage trace [REQ-001] [--json]` rend, pour chaque exigence, la chaîne
entière : validation par la MOA, tâches rattachées (`task add --requirement`),
commits et PR, fichiers touchés (dont les tests), preuves, recette. Lecture
seule, rien n'est stocké : tout est dérivé du cadrage, du journal d'autorité, du
ledger (`task.worktree_created`, `task.merged`, `task.merged_externally`) et de
git. Une exigence est *proposée*, *validée*, *en cours*, *livrée* ou *recette
prononcée*. Trois trous sont dits : exigence validée sans tâche, tâche livrée
sans preuve, exigence sans critère.

```text
$ grimoire cadrage trace
REQ-001 — Camille reçoit un rappel par mail la veille de l'arrosage proposée
  modifiée depuis la validation — formulation : « … le jour d'arrosage » → « … la veille de l'arrosage »
    tâches concernées : GAO-req-001-rapp-001
    fichiers concernés : src/rappel.py, tests/test_rappel.py
  tâche GAO-req-001-rapp-001 (proposed) — 1 commit(s), 2 fichier(s)
REQ-002 — export CSV des plantes validée
  trou : exigence validée sans tâche — REQ-002 est validée par la MOA mais aucune tâche ne la sert
```

Le sens inverse : `grimoire cadrage trace --file src/rappel.py` rend les
exigences servies par ce fichier, via les commits des tâches rattachées ; un
fichier qu'aucune de ces tâches n'a touché est dit sans exigence.

**Dérive.** La validation scelle l'empreinte du texte validé (formulation,
priorité, critères, périmètre) et son titre. Si l'exigence a changé depuis,
la trace la signale « modifiée depuis la validation », avec ses tâches et
fichiers, et dit si c'est la formulation.

Pour montrer *quoi* a changé, la validation range aussi le texte validé lui-même
(priorité, formulation, critères ; 2 000 caractères au plus) dans la même entrée
du journal d'autorité. Il ne sert qu'à l'affichage : l'empreinte reste la seule
référence de la validation, et ce rangement ne change pas qui peut valider.
`grimoire cadrage trace` (et sa sortie `--json`, champs `detail`, `diff` et
`note` de `drift`) montre alors un diff court « validé → courant » (12 lignes
au plus, `-` pour le validé, `+` pour le courant), et l'Atelier l'affiche sur
l'exigence concernée. Une exigence validée avant cette conservation reste
signalée en dérive sans détail, avec la phrase « validée avant la conservation
du texte validé : la dérive est signalée sans détail » ; il suffit de la
revalider pour que le diff apparaisse à la prochaine modification.

**Rattacher un commentaire orphelin (Atelier, en test).** Quand le texte change
et que le passage cité ne se retrouve plus, le commentaire devient orphelin et
reste lisible avec son extrait d'origine. Sélectionne un passage du document
(ou clique dans un bloc), puis « Rattacher ici » sur le fil : il s'ancre à la
sélection, ou au bloc entier sans sélection, dans la même partie. Le serveur
revérifie le passage contre le texte réel du bloc ; le fil garde dans son
historique l'ancienne ancre, la nouvelle et la date. C'est un geste de l'écran
(`POST …/comments/<id>` avec `action: attach`, jeton de session, refusé s'il
vient d'une dictée) : l'agent ne peut pas rattacher, et rien ne rattache un fil
de soi-même.

Limites : un fichier « touché » par une tâche n'est pas forcément « servi » au
sens fonctionnel ; les preuves sont celles que la MOE déclare ; un commit ou une
branche absents du dépôt local sont signalés, jamais devinés ; une PR fusionnée
en rebase ne remonte que son dernier commit.

## L'entretien de cadrage : `grimoire cadrage interview`

Le kit n'appelle aucun modèle : il tient la structure de l'entretien, l'agent
formule les questions. `grimoire cadrage interview --chantier <nom>` (`--json`
disponible) rend sept angles — utilisateurs et usage réel, existant à
réutiliser, critères de réussite, hors périmètre, contraintes, risques et
pré-mortem, alternatives plus simples — chacun *ouvert*, *couvert* ou *écarté
avec raison*, avec son intention et deux questions d'amorce à adapter.

La profondeur vient de l'intake déterministe (type, risque, périmètre) et se
fige au premier appel : `express` (1 question par angle, 3 angles obligatoires),
`standard` (2 questions, 5 obligatoires), `approfondi` (les 7). `--depth` la force.

```bash
grimoire cadrage interview answer utilisateurs "Les mainteneurs du kit"
grimoire cadrage interview answer criteres --unknown   # inscrit une hypothèse à valider
grimoire cadrage interview answer alternatives --skip "Raison de l'écart"
```

Une réponse est repliée sur une ligne (un retour à la ligne ne peut pas créer de
titre) ; la même réponse redonnée n'est pas dupliquée. `grimoire cadrage check`
refuse un angle obligatoire resté ouvert, écarté sans raison, d'état inconnu, ou
un `entretien.json` illisible, invalide ou en lien symbolique.

## Ce qui est déjà au dossier : `grimoire cadrage recall`

`grimoire cadrage recall "<texte>" [--chantier <nom>] [--limit N] [--json]` rend
au plus N rappels classés pour une demande, une question d'entretien ou une
exigence en cours de rédaction, de trois sources : la **mémoire du projet**
(décisions, incidents, conventions, par la recherche hybride lexical + vectoriel),
les **exigences des chantiers** avec leur état (proposée, validée, livrée, recette
prononcée) et, quand la trace les connaît, leurs tâches et fichiers, et les
**pistes écartées et questions ouvertes** des brainstorms. Les deux dernières
sources sont lues par une recherche lexicale simple, sans index. `--chantier`
désigne le chantier en cours : ses propres lignes ne sont pas rappelées.

`grimoire cadrage interview` ajoute à sa sortie un champ `recalls` (3 au plus,
vide sans bruit). Un rappel est une donnée : son texte est caviardé des secrets
et borné, il informe et ne valide rien. Si le backend vectoriel est absent ou en
panne, le lexical répond seul et `issues` le dit. Lecture seule.

```text
$ grimoire cadrage recall "connexion par lien magique"
  exigence (proposée) : REQ-001 l'utilisateur se connecte par lien magique — connexion:04-exigences.md
  question ouverte (idee) : Faut-il garder une session de 30 jours après la connexion par lien magique ? — connexion:02-brainstorm.md
  piste écartée (idee) : Authentification par mot de passe écartée : le lien magique suffit — connexion:02-brainstorm.md
dégradé : mémoire indisponible : [GR001] No 'project-context.yaml' found in …
```

Ici le projet n'a pas de mémoire configurée : la dernière ligne le dit, les
deux autres sources répondent. Une exigence tracée jusqu'au code ajoute une
ligne `code : tâches … ; fichiers …`.

## Sortir le cadrage du projet : `grimoire cadrage export`

`grimoire cadrage export [--chantier <nom>] --out <dossier> [--json]` écrit un
chantier en **lot portable**, lisible sans Grimoire : des fichiers Markdown à
en-tête YAML (`name`, `description`, `type`), reliés par des liens relatifs et un
`index.md`, dans la forme de l'Open Knowledge Format v0.1. C'est un format
d'**échange** : le lot se montre, se transmet, se vérifie ; il ne se réimporte pas
et ne remplace ni le cadrage ni la mémoire.

- `index.md` : titre, état du chantier, date, version du kit, sommaire lié ;
- `phases/<phase>.md` : les cinq phases (corps tel quel, en-tête remplacé) ;
- `requirements/REQ-nnn.md` : une fiche par exigence : priorité, état, validation
  MOA (qui, quand), « modifiée depuis la validation » le cas échéant, critères,
  tâches liées, fichiers touchés, recette, liens vers les phases et les fiches citées ;
- `decisions.md` : pistes écartées et questions ouvertes du brainstorm, suggestions
  acceptées et refusées avec leur motif (si le magasin existe) ;
- `manifest.json` (`grimoire-cadrage-export/v1`) : l'empreinte SHA-256 de chaque
  fichier et l'empreinte globale du lot.

`grimoire cadrage export --verify <dossier>` relit le manifeste et rend le code 1
si un fichier est altéré, manquant, ou ajouté après coup. Lecture seule sur le
projet : rien n'est écrit au ledger, au journal d'autorité ni au cadrage. Le lot
est caviardé des secrets, sans chemin absolu ni nom d'utilisateur de la machine,
et ses noms de fichiers viennent d'identifiants (`REQ-001`), jamais d'un titre.
Le dossier de sortie doit être neuf ou vide (`--force` n'écrase que les fichiers du
lot et ne supprime rien) ; deux exports du même état donnent le même lot, hors la
date (`--date AAAA-MM-JJ` la fixe).

```text
$ grimoire cadrage export --out lot --date 2026-11-25
lot exporté — 10 fichier(s) et le manifeste dans lot, empreinte ef757eeb…f757
$ grimoire cadrage export --verify lot
lot intact — 10 fichier(s) vérifiés, empreinte ef757eeb…f757
$ find lot -type f | sort
lot/decisions.md
lot/index.md
lot/manifest.json
lot/phases/brainstorm.md
lot/phases/brief.md
lot/phases/cahier-des-charges.md
lot/phases/comprehension.md
lot/phases/exigences.md
lot/requirements/REQ-001.md
lot/requirements/REQ-002.md
lot/requirements/REQ-003.md
```

Et `lot/requirements/REQ-002.md`, produite par cette commande sur un cadrage sans
MOA déclarée :

```markdown
---
name: "REQ-002"
description: "le client exporte ses commandes en CSV, comme la connexion de REQ-001"
type: "requirement"
chantier: "principal"
priorite: "should"
etat: "proposée"
validation_moa: "non validée"
---

# REQ-002 — le client exporte ses commandes en CSV, comme la connexion de REQ-001

Phases : [exigences](../phases/exigences.md) · [cahier-des-charges](../phases/cahier-des-charges.md)

## Critères d'acceptation

- le fichier s'ouvre dans un tableur

## Validation MOA

Non validée : aucune MOA déclarée : aucune exigence ne peut être validée ni recettée.

## Tâches liées

_aucune tâche ne sert cette exigence_

## Fichiers touchés

_aucun fichier connu_

## Recette

Aucune recette prononcée (état : proposée (non validée)).

## Fiches liées

- [REQ-001](REQ-001.md)
```

## Le gate, dans `standard verify`

`cadrage check` (la commande) et le gate du standard (`grimoire standard
verify` / `gate` / `score` / `audit`) partagent désormais le même verdict —
un contrôle dédié (`grimoire.core.standard_checks.verifiers._verify_cadrage`)
lit `_grimoire/cadrage/` et pousse ses constats dans le même rapport que tout
le reste du standard agentique.

Trois règles gouvernent sa sévérité :

1. **Rien à vérifier** si `_grimoire/cadrage/` n'existe pas — un projet qui
   n'a jamais cadré n'est pas pénalisé pour ça.
2. **Avis seulement** (`info` pour les phases amont, `warning` pour les
   phases gate) quand le cadrage existe mais que le need
   `project-discovery` n'a jamais été demandé — par exemple un `grimoire
   cadrage init` manuel sur un projet déjà en profil `starter`. Un avis ne
   fait jamais échouer `standard verify`.
3. **Échec dur** (`error` sur les phases gate) quand `project-discovery` a
   été explicitement choisi (`_grimoire/standard/install-manifest.yaml`
   porte le need dans sa sélection). C'est cette demande explicite qui rend
   le cadrage exigeant, pas le palier du profil (`starter`, `governed`…) :
   un projet qui a lui-même demandé à cadrer avant de construire ne doit pas
   pouvoir ignorer silencieusement son propre gate.

```bash
grimoire up . --needs project-discovery   # scaffolde _grimoire/cadrage/
grimoire standard verify                  # FAIL tant que exigences/CDC sont incomplets
# ... remplir 04-exigences.md et 05-cahier-des-charges.md ...
grimoire standard verify                  # verdict propre
```

Avec des exigences identifiées, le gate lit aussi le ledger :

- `cadrage.question_open` (**erreur**, tout profil) : une question bloquante
  posée par `cadrage plan` reste sans réponse humaine alors que son ambiguïté
  est toujours dans le cadrage. Le message nomme la question et comment y
  répondre. Une question non bloquante ne fait jamais échouer le gate ;
- `cadrage.requirement_uncovered` (exigence sans tâche) et
  `cadrage.task_orphan` (tâche qui couvre une exigence absente) :
  avertissements. Ils deviennent des erreurs en profil `governed` ou
  `production` quand le cahier des charges porte `status: accepted` dans son
  front matter (même règle que `acceptance.uncovered`).

Les identifiants émis, `cadrage.gate_incomplete` et
`cadrage.phase_incomplete`, puis les trois ci-dessus, sont comptés dans la dimension de score
`artifacts` (voir `grimoire.core.standard_checks.registry`).

## Voir aussi

- [Référence CLI — Cadrage produit](../reference/cli/projet.md#cadrage-produit)
- [Standard agentique gouverné](rendre-la-preuve-bloquante.md)
- [Installer par needs](installer-par-besoins.md)

### La nature de la demande (`--kind`)

L'intake propose, avec sa raison, l'une des douze natures (nouveau projet, nouvelle
fonctionnalité, évolution, anomalie, incident, investigation, analyse, recherche,
maintenance, migration, sécurité, question), en français comme en anglais, sans modèle.
`grimoire cadrage interview --kind <nature>` la corrige et rend les questions propres,
le livrable attendu et la recette de la MOA. Une question ne déclenche aucun entretien
et n'efface jamais un entretien déjà entamé, qui reste contrôlé. Un incident rend trois
questions au plus et ne bloque jamais l'action immédiate : le cadrage complet est reporté
au post-mortem, que `grimoire cadrage check` signale comme dû (« Post-mortem dû ») tant
que les angles obligatoires restent ouverts. Une demande interrogative ou étiquetée qui
porte un verbe d'action (« Comment ajouter un export CSV ? », « incident: ajouter… »)
reste classée par ce verbe. Changer de nature en cours conserve les réponses déjà
consignées.
