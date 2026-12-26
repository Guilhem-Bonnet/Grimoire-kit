---
audience: référence
---

# Les tâches

## Comptabilité du dispatch : coût par tâche résolue et pass^k

`grimoire dispatch stats` est la sœur de `providers history` : même idée
(compter, ne pas classifier), autre source et un autre angle. `providers
history` lit le Mission Ledger au grain de la *tentative* et compte des
taux d'escalade par couple (type de tâche, classe) ; `dispatch stats` lit le
journal de traces au grain de la *cascade entière* (un événement
`dispatch.outcome` par `grimoire task dispatch` ou par node de
`grimoire flow run --executor dispatch` réellement exécuté — jamais pour un
refus avant tout appel ni un `--dry-run`) et répond à deux questions que
seules des campagnes d'évals manuelles répondaient jusque-là (issue #442,
point 5 de l'audit de positionnement du 2026-09-12) : combien coûte une
tâche *résolue*, et à quel point une même tâche rejouée plusieurs fois
réussit-elle systématiquement ?

| Commande | Description |
| --- | --- |
| `grimoire dispatch stats [--since 30d] [--json]` | Coût par tâche résolue, taux d'escalade, part d'inexécutable — pour l'ensemble, par classe de vérifiabilité, par fournisseur et par flow — et pass^k sur les nœuds rejoués |
| `grimoire dispatch models [--json]` | Table palier → modèle résolue pour le projet, avec la provenance de chaque choix (voir [Fournisseurs](fournisseurs.md#table-palier-modele-hote-fournisseur)) |

**Coût par tâche résolue** : le coût total de toutes les tentatives (vertes
et rouges confondues, un check rouge a quand même coûté un appel) divisé
par le nombre de dispatchs *résolus* — jamais divisé par le nombre total de
tentatives, qui sous-estimerait le coût réel d'un succès quand la cascade a
dû escalader. `None` sans aucun dispatch résolu, jamais une division par
zéro qui se lirait à tort comme un coût nul.

**pass^k** : quand un même nœud (le node d'un blueprint de flow, identifié
par blueprint + id de node — ou, hors flow, directement l'identifiant de la
tâche) a été dispatché au moins deux fois, cette répétition forme une
« série ». Une série compte comme entièrement verte seulement si *toutes*
ses exécutions ont résolu la tâche — la fiabilité au sens strict (k
exécutions, toutes réussies), pas une moyenne de taux de réussite
individuels. Le taux affiché est la part de séries entièrement vertes parmi
celles observées au moins deux fois ; une tâche jamais rejouée n'entre dans
aucun dénominateur.

`--since 30d` (ou `12h`) ne garde que les dispatchs dont l'horodatage est
plus récent que cette ancienneté. Sans journal de traces sous
`_grimoire-output/traces/`, la commande n'échoue jamais : elle affiche qu'il
n'y a rien à montrer (`{"overall": null}` en JSON).

Le contrôle du standard `dispatch.cost_slo` (voir
[Contrôles gouvernés](../../standard/controles-gouvernes.md)) lit exactement les
mêmes agrégats — cette commande en est la vue humaine, jamais un second
calcul.

## Tâches agentiques

Le task board gouverné est une **projection** du Mission Ledger, pas une source
(voir [ADR-005](../../explications/decisions/adr-005-mission-ledger-source-of-truth.md)). Éditer
`_grimoire/standard/task-board.yaml` à la main ne change rien au ledger : la
prochaine écriture remet chaque carte à ce que dit le ledger. Les cartes d'un autre
poste y restent telles que git les a apportées (voir
[Travail en équipe](../../guides/travail-en-equipe.md#le-tableau-des-taches-dans-git)).

| Commande | Description |
| --- | --- |
| `grimoire task board export [.]` | Régénérer le board depuis le Mission Ledger |
| `grimoire task board export . --dry-run` | Afficher la projection sans écrire |
| `grimoire task board export . --mission <id>` | N'exporter qu'une mission |
| `grimoire task board export . -o <chemin>` | Écrire ailleurs que dans le board du standard |
| `grimoire task add "<titre>" -a "<critère>" [--owner <qui>] [--ready]` | Ouvrir une tâche (un critère d'acceptation au moins) ; `--ready` la rend réclamable tout de suite, gate `proposed_to_ready` compris |
| `grimoire task add "<titre>" -a "<critère>" --description "<brief>"` ou `--description-file <fichier>` | Donner à la tâche son contexte (pourquoi, pistes) au-delà du titre : texte brut, 4000 caractères au plus ; rendu par `task show`, l'outil MCP `task_show`, `task_context` (bundle) et la carte du cockpit (#714) |
| `grimoire task add "<titre>" -a "<critère>" --finition maquette\|peaufine` | Poser la finition du livrable (R24). Sans l'option, la tâche hérite de la phase de `project-context.yaml` (clé `phase` ou `project.phase` : `exploration` → `maquette`, `construction` et `exploitation` → `peaufine`) ; sans phase déclarée ou reconnue, le champ reste vide (le kit ne devine pas). `task show` rend `finition`. La valeur machine est sans accent ; `peaufiné` est accepté en entrée. Une valeur inconnue est refusée avant toute écriture. L'outil MCP `task_add` porte le même paramètre `finition` |
| `grimoire task add --intake "<texte>"` | Proposer, **sans rien écrire**, le type de mission, le risque, le périmètre, les contrôles de politique attendus et les tâches d'une demande (JSON sur stdout, classement déterministe sans modèle) ; ne se combine ni avec un titre ni avec `-a` (R07). Les tâches se créent ensuite une à une par `task add` |
| `grimoire task import <plan.json> [--mission <id>] [--dry-run]` | Importer un plan JSON (P50) : crée les tâches (titre, critères, preuves, priorité) et leurs dépendances (`task link`), puis rend la table clé du plan → clé du ledger sur stdout (`clé<TAB>GAO-…<TAB>action`). Le champ `"plan"` (identité du plan, sans blanc) est obligatoire ; les clés de tâche n'ont ni blanc ni caractère de contrôle (100 caractères au plus) ; au plus 200 tâches et 1 Mo par fichier. Le plan est validé en entier avant d'écrire : toute anomalie (champ inconnu, critère manquant, clé en double, dépendance absente, cycle, mission inconnue, plafond) refuse tout, rien n'est écrit, code 1. **Idempotent et sûr en concurrence** : la relecture du ledger, les créations et les liens se font sous un verrou inter-processus, donc N imports simultanés d'un même plan créent un seul jeu de tâches ; une entrée déjà importée (`extra.import = {plan, key}`) n'est pas recréée. Si son titre ou ses critères diffèrent du ledger (plan modifié, ou autre plan qui réutilise l'identifiant), le plan entier est refusé (code 1, rien d'écrit) : aucune tâche n'est écrasée. Une entrée `{"key": …, "existing": "GAO-…"}` désigne une tâche déjà au ledger, sautée (jamais modifiée) mais utilisable comme cible de `depends_on`. La relance **complète les liens manquants** des tâches importées par ce plan (reprise après interruption) et ne touche à aucun autre champ. `--dry-run` montre ce qui serait créé sans toucher au ledger |
| `grimoire task list [--status <état>] [--mission <id>]` | Lister les tâches et leur colonne de board |
| `grimoire task wave-checkpoint <mission> <vague> [--action status\|request\|require\|approve\|reject] [--fingerprint <empreinte>]` | Checkpoint humain d'une vague, lié à l'empreinte du contenu fusionné (arbres base, tête et merge de chaque tâche). `request` présente l'empreinte, `approve`/`reject` la citent et exigent un tour humain attesté postérieur (W2-01) ; `require` ferme le claim des vagues suivantes tant que la vague n'est pas `approved`. Une vague dont le contenu change devient `stale`. Le numéro de vague est celui de `task waves` (niveau absolu, vagues closes comprises) ; le verrou s'applique à toute transition vers `claimed` |
| `grimoire task show <id>` | Détailler une tâche et ce que chaque prochain pas exigera |
| `grimoire task claim <id> [--actor <qui>] [--host <où>]` | Réclamer une tâche prête (`ready → claimed`). Une tâche `claimed`/`running` dont le bail est perdu (`expires_at` passé, battement de cœur perdu) se réclame directement : barrière du bail, retour `ready` journalisé (`reclaimed`), nouveau claim au nouvel epoch ; un autre acteur que le titulaire seulement si l'hôte du claim a un frein vérifié, sinon `grimoire task reap` pose la question à l'humain. Le WIP ne compte que les claims vivants |
| `grimoire task move <id> --to <état> [--lesson "<leçon>"]` | Déplacer une tâche, si la machine à états et le gate le permettent |
| `grimoire task block <id> --reason "<motif>" [--lesson "<leçon>"]` | Bloquer en disant pourquoi ; la raison (ou la leçon si donnée) est gardée en mémoire |
| `grimoire task close <id> [--lesson "<leçon>"]` | Fermer une tâche vérifiée (verdict accepté exigé ; depuis `needs_verification`, reçu de revue frais exigé). Seule la leçon (décision prise, piège rencontré) va en mémoire ; sans `--lesson`, rien n'y est écrit — voir [Ce que la clôture garde en mémoire](#ce-que-la-cloture-garde-en-memoire) |
| `grimoire task review <id> --verdict READY\|NOT-READY [--finding "résumé :: commande"]` | Écrire le reçu de revue, lié à l'empreinte présente de l'arbre (`_grimoire-output/reviews/<id>/review-receipt.json`) |
| `grimoire task verify <id> [--evidence <fichier> ...]` | Lancer les commandes déclarées de la tâche, écrire le pack et le verdict (0 `passed`, 1 `failed`, 2 aucune commande, 3 commandes non approuvées). Pour une tâche **sans** commande, `--evidence` (répétable) écrit un pack **déclaratif** : chaque fichier doit exister sous la racine du projet, il entre haché (SHA-256, taille, URI `file:<chemin>`), le verdict est `skipped` (`created_by: declarative`, contrôle `declarative-only`) et le code de sortie 4 : la revue peut s'ouvrir (`needs_verification`), la clôture reste refusée (`review_gate`) — une preuve déclarative n'est jamais un vert mécanique |
| `grimoire task accept <id> --reason "<ce qui a été relu>" [--no-close] [--lesson "<leçon>"]` | Accepter la preuve **déclarative** d'une tâche en revue (canal humain seulement, refusé depuis une session d'agent comme `task answer`) : pack d'attestation (les éléments du dernier pack plus l'acceptation, qui nomme chaque critère), verdict `passed` signé `created_by: human:<acteur>`, reçu de revue `READY` (`reviewer_id: human:<acteur>`), puis clôture ; `--no-close` s'arrête avant (issue #865) |
| `grimoire task prioritize <id> --to low\|medium\|high\|critical [--reason "<motif>"]` | Changer la priorité (issue #638) — l'historique reste au ledger, le board se retrie |
| `grimoire task comment <id> "<texte>" [--kind comment\|directive]` | Poser un commentaire ou une consigne ; la session qui tient la tâche la lit au prochain `UserPromptSubmit` |
| `grimoire task cancel <id> --reason "<motif>" [--force]` | Annuler avec sa raison (obligatoire) ; tenue par une autre session, elle exige `--force` |
| `grimoire task ack <id> <dir-…>` | Accuser réception d'une consigne de l'orchestrateur |
| `grimoire task link <id> --depends-on <id>` | Déclarer une dépendance |
| `grimoire task unlink <id> --depends-on <id> --reason "<motif>" [--kind <nature>]` | Retirer une dépendance, motif journalisé. Une dépendance annulée bloque le claim pour toujours (elle ne sera jamais close) : si elle a été remplacée, on retire le lien puis on relie la remplaçante avec `task link` |
| `grimoire task ask <id> "<question>" [--kind <nature>] [-o <option>] [--non-blocking] [--why "<pourquoi>"] [--key <clé>]` | Poser une question à l'humain : une bloquante gare la tâche en `waiting(human)` et remonte au cockpit ; `--non-blocking` l'inscrit sans garer la tâche |
| `grimoire task ask <id> --from <lot.yaml\|->` | Poser un lot de questions (JSON ou YAML) en **une** interruption et une notification ; une question déjà répondue (même clé) n'est pas reposée |
| `grimoire task answer <id> "<réponse>" [--question <q-…>]` | Répondre (canal humain seulement) ; la tâche n'est rendue que quand toutes les bloquantes du lot ont leur réponse |
| `grimoire task questions [<id>] [--open]` | Le registre des questions : statut, bloquante ou non, pourquoi, qui a répondu, par quel canal ou sur quelle source, et le nombre d'interruptions |
| `grimoire task questions --precedents` | Les précédents du projet (jurisprudence du pilote automatique) : classe, option, date, question d'origine, état |
| `grimoire task questions --forget <id>` | Retire un précédent — canal humain seulement, comme `task answer` |
| `grimoire task resolve <id> <q-…> "<réponse>" --source <d'où>` | Déduire la réponse d'une question **non bloquante**, source citée ; une bloquante est refusée |
| `grimoire task decisions` | Les décisions qui attendent un humain (un lot = une décision, ses questions ouvertes listées) |
| `grimoire task context <id>` | Produire le context bundle d'une tâche réelle |
| `grimoire task trace <id> [--causes]` | Timeline unifiée d'une tâche : transitions, outils refusés, gates rouges, checkpoints, abort, preuves, incidents |
| `grimoire task approve-check <id> [--cmd "<commande>"] [--allow-unattested]` | Approuver par empreinte les commandes de vérification de la tâche, pour cette tâche seule (governed/production : sans approbation, `task verify` et le dispatch de flow ne lancent rien) ; l'acteur est attesté par un tour humain postérieur au challenge de cet ensemble exact de commandes ; sans attestation (terminal nu), l'approbation est refusée sauf `--allow-unattested` (journalisée `unattested`) ; les caractères cachés (U+202E, U+200B) sont refusés |
| `grimoire task trace-export [<dest>] [--format otel\|langfuse\|otlp] [--endpoint <url>] [--header NOM=VALEUR] [--mission-id <id>]` | Exporte le TraceLedger (plus, pour OTel et OTLP, les spans des runs de flow lus dans le journal du kernel, avec `parentSpanId`) : JSONL aux conventions OTel GenAI ou Langfuse, ou `--format otlp --endpoint` vers un collecteur OTLP/HTTP (échoue si le lot n'est pas accepté) |
| `grimoire task recall <id>` | Ce que la mémoire du projet sait de cette tâche et de ses voisines — borné en tokens |
| `grimoire task dispatch <id> --check "<commande>" [--check ...] [--dry-run] [--max-tier cheap\|mid\|strong] [--start-tier cheap\|mid\|strong] [--provider <id>] [--timeout <s>]` | Déléguer la tâche en cascade par palier de fournisseur |

### Ce que la clôture garde en mémoire

Le Mission Ledger est la source des faits : titre, critères, historique,
transitions. La mémoire du projet ne garde que ce qu'il ne sait pas :

- à la clôture (`task close`, `task accept`, `task move --to closed`), la
  **leçon** passée par `--lesson` — la décision prise, le piège rencontré. Sans
  `--lesson`, rien n'est écrit en mémoire ;
- au blocage ou à l'échec, la leçon si elle est donnée, sinon la raison ;
- à l'abandon (`task cancel`), la seule leçon : la raison d'annulation reste au
  ledger.

La leçon est aussi tracée au ledger (`lesson` dans l'événement de transition).
Par MCP, `task_update` la prend dans `text` pour `close`, `block` et `move` ; la
route du cockpit, dans le champ `lesson`.

```bash
grimoire task close GAO-webhook-002 \
  --lesson "le certificat TLS du staging expire chaque lundi : le renouveler avant la recette"
```

Le rappel de tâche (`task recall`, injecté au `SessionStart`) ne sert que ces
leçons, chacune coupée à 280 caractères, le tout borné en tokens. Les anciennes
fiches de clôture qui recopiaient le ledger ne sont plus servies ;
`grimoire memory prune --apply` les retire du store
([référence](memoire.md)).

### Une attente porte sur sa tâche, pas sur la session

`grimoire task wait <id> --reason ci|quota|paused` et `grimoire task ask <id> "<question>"` garent
**la tâche** (`waiting`). Ils ne gèlent ni la session ni ses sous-agents : le frein du bail
(hook `PreToolUse`) se tait sur une session dont la tâche est garée, qui est jugée comme une session
sans tâche — mêmes consignes que le repli normal (`grimoire task claim|attach <autre-tâche>`).
Restent possibles `grimoire task …` sur n'importe quelle tâche et `grimoire cockpit serve` (pour que
l'humain réponde). Ce qui ne change pas : aucune écriture ne se fait au nom de la tâche garée, et une
question humaine bloquante ne se lève que par l'humain — `task resume` est refusé sur un
`waiting(human)`. La réponse se donne ainsi, exécutable telle quelle (à lancer avec le binaire du
projet, `.venv/bin/grimoire` si `grimoire` n'est pas dans le PATH) :

```bash
grimoire task answer <id> "<réponse>" --question <q-…>
```

`task wait` et `task ask` (et l'action MCP `wait` / `ask`) préviennent quand des sous-agents de la
session tiennent encore leurs propres claims : garer le coordinateur ne les arrête pas. L'action MCP
`task_update(action="resume")` reprend sans epoch quand la session de l'environnement est celle qui
porte le claim (comme la CLI avec `--epoch` omis) ; sinon l'erreur « aucun epoch à présenter » reste.

Sans ledger, la commande d'export refuse et sort en erreur plutôt que d'écrire un
board vide — écraser le travail déclaré par du néant serait pire que ne rien faire.

Chaque transition d'état (`claim`, `move`, `block`, `close`, `cancel`) franchit deux
portes avant de toucher le ledger : la machine à états, puis le gate de preuve de
`_grimoire/standard/evidence-gates.yaml`. Un refus nomme la preuve manquante et le
remède ; rien n'est écrit. Après une écriture acceptée, le board du standard est
reprojeté depuis le ledger si le projet est enrôlé (`_grimoire/standard/` présent)
— plus besoin de relancer `task board export` pour qu'un claim se voie.

Les mêmes gestes sont exposés aux agents par le serveur MCP (`task_add`,
`task_intake` pour `add --intake`, `task_list_ready`, `task_show`, `task_waves`, `task_claim`, `task_update`, `task_context`) :
même service (`TaskService.add` pour l'ouverture), même gate, même refus. Voir
[Intégration MCP](../../guides/mcp.md).

### Questions structurées

Une question posée à l'humain est un objet du Mission Ledger, pas une phrase dans le
fil de discussion (W6-07, issue #564). Chaque tâche porte le registre de ses questions
(`task show --json`, champ `questions` ; `task questions` le rend à plat avec son statut) :

- **bloquante ou non** : une bloquante gare la tâche en `waiting(human)` ; une non
  bloquante ne la gare pas, l'humain y répond quand il veut ;
- **par lot** : `task ask --from` (ou l'outil MCP `task_update` avec `questions`) pose
  plusieurs questions en **une** attente, une carte du cockpit et une notification ;
  la tâche n'est rendue qu'une fois toutes les bloquantes du lot tranchées ;
- **pourquoi** (`why`) : la raison de la question, montrée au cockpit et dans le registre ;
- **qui a répondu** : `answered` vient du canal humain (cockpit, CLI interactive) ;
  `deduced` vient de l'agent, **source citée** (`task resolve`, ou `answer` et `source`
  dans le lot), et n'est permis que pour une non bloquante ; `not_awaited` est une
  bloquante restée sans réponse que la tâche n'attend pas ou plus (run de flow abandonné,
  tâche annulée) : elle n'est pas comptée comme répondue ;
- **reprise** : une question du lot dont la clé (`key`, ou le texte normalisé) est déjà
  répondue ou déduite n'est pas reposée ; sa réponse est rendue dans `reused`.

```yaml
# lot.yaml — grimoire task ask <id> --from lot.yaml
questions:
  - text: Maquette ou version peaufinée ?
    options: [maquette, peaufiné]
    why: la finition n'est pas déterminable depuis le dépôt
  - text: Supprimer la table users_v1 ?
    kind: permission
    why: arbitrage irréversible
  - text: Quel gestionnaire de paquets ?
    blocking: false
    answer: uv
    source: uv.lock
```

Un agent ne répond jamais à une question bloquante, ni par la CLI hors terminal humain,
ni par le MCP : `task ask` sans les options du lot garde le comportement d'origine
(une question, reposée telle quelle si on la repose).

### Vérifiabilité d'une tâche

`grimoire task show <id>` et la projection du board (`verifiability`) portent
une classe dérivée — jamais déclarée — depuis le texte des critères
d'acceptation et des preuves attendues : **V0** si tous nomment un verdict
qu'un programme rend seul (test, lint, schéma, gate, code de sortie, build/CI,
fichier attendu), **V1** si au moins un critère nomme une revue ou une
validation par une personne ou un agent sans qu'aucun autre ne reste ambigu,
**V2** sinon — y compris une tâche sans aucun critère. Un critère formulé de
façon vague (« le code est propre ») ne peut jamais produire un V0 : un seul
critère ambigu suffit à faire monter la classe, jamais à la faire descendre.
`task show` affiche, critère par critère, le motif reconnu — c'est ce qui rend
lisible pourquoi une tâche n'est pas au niveau qu'on lui prêtait.

### Route de cérémonie et profondeur de test

`grimoire ceremony suggest` calcule, sans LLM, la cérémonie qu'une tâche
mérite : une route parmi cinq, et la profondeur de test exigée à la fermeture.
Deux appels sur les mêmes entrées rendent les mêmes octets (`--json`, avec
l'empreinte `inputs_digest` des entrées et des seuils).

| Commande | Description |
| --- | --- |
| `grimoire ceremony suggest <id> [-f <fichier>…] [--diff-base <ref>] [--impact <n> \| --measure-impact] [--json]` | Route d'une tâche du ledger |
| `grimoire ceremony suggest --title "<titre>" -a "<critère>" [--check "<cmd>"] [--risk <profil>] …` | Route d'une tâche décrite en ligne |
| `grimoire ceremony budget [--file evals/ceremony-budget.yaml] [--json]` | Vérifier un budget de cérémonie ; sortie 1 au premier écart (job CI du kit) |
| `grimoire task add "<titre>" -a "<critère>" --test-depth <floor\|standard\|strict\|auto>` | Exiger une profondeur de test à la fermeture (`auto` : celle de la route) |

Les routes, de la plus légère à la plus lourde : `express` (verdict mécanique
seul, profondeur `floor`), `checked` (tests puis relecture par un agent,
`standard`), `reviewed` (plus une relecture humaine, `standard`), `guarded`
(tests et analyse statique, double relecture, checkpoint humain, `strict`),
`session` (jugement ou conception en session avec une personne, `strict`).
Chaque règle donne un plancher et la route est le maximum des planchers :
V1 → `checked`, V2 → `session`, risque `strict` → `reviewed`, risque
`security_critical` ou `release` → `guarded`, fichier de secret, de workflow CI,
de migration ou de publication → `guarded`, plus de `files_wide` fichiers ou
plus de `impact_wide` importeurs directs des `.py` touchés (`--measure-impact`, lu par `ast` ; le code graph du kit ne résout pas ses arêtes d'import) → `checked`. Des fichiers
inconnus montent la route à `checked` ; un impact non mesuré ne la monte pas,
et la sortie le dit dans `limits`. Les seuils portent `calibrated` et leur
date : aucun n'est calibré sur des runs réels aujourd'hui.

La profondeur se mesure sur les commandes du **dernier verdict**
`grimoire task verify`, pas sur celles que la tâche promet : `floor` (une
commande verte), `standard` (dont une commande de test : celle que le projet
déclare en `needs.commands.test-runner`, ou un outil reconnu comme `pytest`,
`go test`, `npm test`), `strict` (en plus une analyse statique verte : `lint`,
`typecheck` déclarés, ou `ruff`, `mypy`, `eslint`, `tsc`…). Une tâche qui
déclare `test_depth` ne passe en `accepted` ou `released` qu'à cette profondeur ;
sinon le gate refuse avec `acceptance.depth_floor_unmet` (bloquant selon la
sévérité du profil, comme les autres preuves). Une profondeur inconnue est un
refus. Le routeur ne choisit pas de modèle : il choisit la cérémonie.

### Ouvrir une mission

| Commande | Description |
| --- | --- |
| `grimoire mission open "<titre>" [-d "<visée>"] [--scope-repo <dépôt>] [--scope-surface <surface>] [--scope-pack <pack>]` | Ouvre une mission dans le Mission Ledger et rend son identifiant (`MIS-…`) sur stdout ; les `--scope-*` sont répétables |

`task add --mission <identifiant>` y rattache ensuite des tâches (une mission
inconnue est refusée). Deux titres homonymes — à la casse et aux espaces près —
sont refusés avec l'identifiant de la mission existante, y compris entre deux processus simultanés (la vérification et la création se font sous un même verrou) ; un titre vide aussi ; rien
n'est écrit sur un refus (code 1). Le périmètre (`scope.repos`, `scope.surfaces`,
`scope.packs`) est écrit au ledger sans doublon ni entrée blanche, et l'outil MCP
`task_context` le rend sous `mission_scope` avec la tâche (R25, P49).

### Rapport de mission

| Commande | Description |
| --- | --- |
| `grimoire mission report <mission> [--json]` | Coût, acceptance, palier, preuves et rejeu d'une mission, chaque ligne avec sa source |

`grimoire mission report` rassemble ce que trois journaux gardaient chacun de leur
côté : les tentatives de la cascade (`task.dispatched`, Mission Ledger), le résumé
de cascade et l'usage de tokens replié (TraceLedger) et les packs et verdicts
(EvidenceService). Chaque tentative porte son `cost.status` (`exact` ou
`unknown`), l'issue de l'acceptance (`passed`, `failed`, `unrunnable`, `not_run`)
et le `trace_id` de sa cascade ; chaque ligne nomme sa source (`ledger:`,
`traces:`, `evidence:`).

- **Jamais de chiffre inventé.** Sans aucun coût connu, le rapport n'a aucun total
  numérique et écrit « coût inconnu ». Un agrégat partiel est une borne basse
  (`>= X USD`), et une tâche sans donnée de coût est comptée à part.
- **Le journal de session et les tentatives ne s'additionnent pas.** Ce sont deux
  vues des mêmes appels : une tâche retient le journal replié par `task fold-usage`
  s'il existe, sinon les tentatives, et les deux vues restent affichées.
- **Le lien tentative vers trace est exact ou absent.** Une cascade est rattachée à
  l'unique trace `dispatch.outcome` écrite entre sa dernière tentative et la
  première de la suivante ; sinon `trace_id` vaut `null` (`trace_link: none`).
- **Lecture seule et déterministe.** Aucun dossier n'est créé, aucune date de
  génération n'est écrite : deux exécutions sur les mêmes journaux donnent les
  mêmes octets. Mission inconnue ou ledger absent : sortie 1.

### Registre des plans

| Commande | Description |
| --- | --- |
| `grimoire plans list [--status active\|absorbed\|archive\|incubator] [--check] [--registry <fichier>]` | Lister les plans du registre (`deprecated-plans-registry.yaml`) : identifiant, statut, titre, et le plan qui absorbe un plan absorbé (R08) |

Lecture seule. Le registre se cherche à
`_grimoire-runtime-output/planning-artifacts/deprecated-plans-registry.yaml` sous la
racine du projet (`--registry` en désigne un autre) ; absent ou illisible, la commande
le dit et sort en 1, elle n'en invente pas un. La liste part sur stdout (colonnes
séparées par une tabulation), `grimoire -o json plans list` rend le registre entier (l'option `-o json` est globale, il n'y a pas de `--json` propre à la commande). `--check` valide aussi
le registre (ids uniques, statuts connus, `absorbed_by` renseigné, chemins présents,
au moins un plan actif) et sort en 1 s'il est incohérent.

### Plafonds MAST par instance de workflow

Chaque instance créée par le RuntimeKernel (`create_instance`) porte deux
plafonds indépendants, surchargeables à la création (`max_tool_calls=50`,
`max_budget=100` par défaut) : le nombre d'appels d'outils que
`mediate_tool` médiera — la seule unité de « tour » que le kernel observe —
et un budget d'unités de coût consommées par ces mêmes appels (1 unité par
appel par défaut ; un appelant qui connaît un coût réel, en tokens ou en
devise, peut passer `cost=` à chaque appel). Le kernel ne voit aujourd'hui
passer ni tokens ni coût ailleurs, d'où ce choix par défaut. Au premier appel
qui dépasserait l'un des deux plafonds, l'instance passe dans l'état terminal
`refused` : un checkpoint est écrit, un événement `workflow.refused` est
journalisé, et l'appel — comme tout appel suivant sur cette instance — rend
`False` sans jamais lever d'exception ni laisser l'instance continuer en
silence. Voir `src/grimoire/runtime/kernel.py` et `schemas.py`
(`WorkflowStatus.REFUSED`, `RunEventType.WORKFLOW_REFUSED`).

### Pourquoi une tâche s'est arrêtée

`grimoire task trace <id>` lit les journaux qui portent chacun le `task_id`
— le Mission Ledger (transitions, incidents), le TraceLedger des hooks (outils
autorisés ou **refusés par la policy**, clôtures refusées, **gates de
transition rouges**, **dispatch d'agent** ou non-choix), le RuntimeKernel (run
events, checkpoints, **abort/refus et leur raison**), l'EvidenceService
(packs, verdicts) et, s'il existe, l'export OTel du TraceLedger (`grimoire
task trace-export --format otel`, #322) — et les trie dans le temps. Cette
dernière source lit un fichier déjà écrit par `trace-export` (emplacement
conventionnel : `<traces>/otel-export.jsonl`) ; elle ne relance jamais l'export
elle-même. Les entrées qui expliquent un arrêt sont marquées et reprises dans
une section « Cause(s) d'arrêt » ; `--causes` n'affiche qu'elles ; `--output
json` rend la timeline complète avec ses sources. Une source absente est
nommée comme telle ; rien n'est créé, rien n'est inventé. `bootstrap` se trace
aussi — c'est là que les hooks écrivent tant qu'aucune tâche n'est réclamée.

Le cockpit et l'atelier affichent la même timeline dans l'espace **Exécuter**
de la vue de travail (onglet Timeline, drill-down depuis une carte du board),
et l'espace **Observer** y renvoie depuis un span OTel qui porte un
`grimoire.task_id` — voir [la page du cockpit](../../guides/atelier-blueprints.md), section
« Le board (espace Exécuter) ».

```text
GAO-livrer-la-ti-001 — Livrer la timeline  (running)
    21:14:39  ledger   ready → claimed par claude (claim claude@claude-code)
  ✗ 21:14:40  hooks    Bash refusé par la policy (args 3f2a9c1e0b7d4e11)
  ✗ 21:14:41  gate     gate « in_progress_to_review » refuse la transition — manque : evidence_pack, decision_trace
  ✗ 21:14:42  runtime  workflow WFI-recipe-livraison-001 abandonné — raison : suite pytest rouge

Cause(s) d'arrêt : 3
```

### Dispatch par cascade

`grimoire task dispatch <id>` délègue une tâche à un fournisseur LLM du
registre (`llm-provider-registry.yaml`), en cascadant par palier de coût
(`cheap → mid → strong`) selon la classe de vérifiabilité de la tâche : une
tâche **V2** est refusée avant tout appel (aucun verdict mécanique ne peut la
juger), une **V0** cascade depuis `cheap`, une **V1** cascade depuis `mid` et,
au vert, passe en `needs_verification` au lieu d'être considérée close — le
check mécanique n'y est qu'un indice, la classe exige encore un regard
humain. Au moins un `--check <commande>` est obligatoire (code de sortie 0 =
vert, toutes doivent l'être) ; sans lui, la classe dit que le verdict est
mécanique, encore faut-il dire lequel.

Un échec d'appel (429, timeout, code de sortie non nul) passe au fournisseur
suivant du même palier et pose un refroidissement (`grimoire providers
status`) ; un `--check` rouge passe au palier suivant. Chaque tentative laisse
un événement `task.dispatched` au Mission Ledger (palier, fournisseur,
modèle, durée, verdict, coût si la sortie est un JSON portant
`total_cost_usd`, type de tâche, classe de vérifiabilité, palier de départ et
sa raison). `--dry-run` montre la classe, la chaîne de paliers prévue et le
prompt sans rien appeler ; `--max-tier` borne la cascade ; `--provider` la
restreint à un seul fournisseur.

Code de sortie : `0` si la chaîne finit au vert, `1` si elle s'épuise sans
verdict vert, `2` sur un refus (V2, aucun `--check`, aucun fournisseur
invocable). Ce lot ne worktree pas automatiquement : **travaillez sur une
branche propre** avant de dispatcher — le fournisseur délégué écrit dans le
dépôt courant.

#### Palier de départ ajusté par l'historique

Le palier de départ de la cascade n'est plus fixe : sauf `--start-tier`
explicite, il vient de l'historique des dispatchs passés pour le couple
(type de tâche, classe de vérifiabilité) — voir [`grimoire providers
history`](fournisseurs.md#fournisseurs-llm) (issue #312). Par défaut, `cheap` pour V0 et
`mid` pour V1 (le plancher que la classe impose, jamais franchi vers le
bas) ; ajusté vers `mid`, puis `strong`, quand un couple escalade trop
souvent depuis son palier habituel, et re-sondé vers le bas quand il cesse
d'escalader et que le palier inférieur n'a pas été retenté depuis un
moment. Le rapport (`start_tier`, `start_tier_reason`) et l'événement
`task.dispatched` disent tous deux quel palier a été retenu et pourquoi ;
`--start-tier cheap|mid|strong` l'impose sans consulter l'historique.

#### Le pilote : combien dépenser par node (issue #209)

Une fonction de décision — jamais une couche — appelée avant chaque node
dispatché par `flow run --executor dispatch` : le graphe dit *quoi*, le
pilote dit *combien*. Une politique de projet optionnelle,
`_grimoire/standard/pilot.yaml`, la paramètre ; absente, le comportement est
exactement celui décrit ci-dessus (palier de départ ajusté par
l'historique, aucun plafond).

```yaml
start_tier:
  V0: mid          # ne peut jamais descendre sous le plancher de la classe
max_escalations: 1  # 0 = aucune escalade permise, absent = pas de plafond posé ici
max_cost_usd_per_node: 0.50
on_unknown_cost: stop  # défaut ; ou continue_flagged
```

`max_cost_usd_per_node` s'applique dans `missions.dispatch.run_dispatch`
lui-même (`max_cost_usd`) : entre deux paliers, jamais au milieu d'une
tentative ni après un vert déjà acquis — seule l'escalade vers un palier
*plus cher* est abandonnée. Le rapport porte alors `cost_capped` (un message
nommé) plutôt qu'une chaîne simplement épuisée ; côté `flow status`, le node
apparaît avec le verdict `cost_capped`. Un `pilot.yaml` malformé refuse
nommément le chargement plutôt que de retomber en silence sur « aucun
plafond » — contrairement à `orchestration-policy.yaml`, un plafond de coût
est un mécanisme de sécurité.

Un fournisseur qui ne rend pas son coût (aucun JSON portant `total_cost_usd`,
le cas de la plupart des fournisseurs headless) laisse ce coût *inconnu* :
il n'est jamais compté pour zéro. `on_unknown_cost: stop` (défaut,
fail-closed) arrête l'escalade dès qu'un palier a répondu sans coût alors
qu'un plafond est posé — le rapport porte `cost_capped` avec la raison
`cost_unknown` (`cost_cap_reason`). `continue_flagged` laisse escalader ;
le coût reste alors signalé `lower_bound` (`>= 0.4200 USD (1 non pricés)`) ou
`unknown` dans le rapport, la trace `dispatch.outcome`, `grimoire dispatch
stats`, `flow status`, `flow list` et le contrôle `dispatch.cost_slo`
(tous rendent le même format, avec le décompte des appels sans prix). Dans un
flow, `cost_unknown` ne sert qu'à l'escalade, à l'enchaînement des nodes d'un
sous-flow et aux passes optionnelles de `budget` (non lancées sous `stop`,
`skipped_reason: cost_unknown`) : un coût inconnu ne jette jamais un node déjà vert ni les éléments
frères d'un `fanout`, `verify-panel`, `loop-until-dry`, `judge` ou `replay-diff`
(seul un montant connu qui atteint le plafond, `cost_reached`, les arrête).
Ces nodes continuent donc sous `stop` malgré un coût inconnu, mais ne passent pas pour
« sous le plafond » : le node porte `cost_cap_unevaluated: true` (plafond posé, politique
`stop`, appels sans prix — le plafond n'a pas pu être jugé), à lire avec `cost_status`.
Le node porte `cost_cap_reason` (`cost_reached` | `cost_unknown`). La politique
`assume_tier_ceiling` (estimer au plafond du palier) n'existe pas encore.

#### Classe de relisibilité

Un dispatch qui finit au vert classe aussi le diff qu'il a produit
(`git diff --name-only` dans le projet) : `review_required` s'il touche une
surface sensible, `review_optional` sinon. Surfaces par défaut, génériques : exports publics (`*/__init__.py`), surfaces d'entrée (`*/cli/*`, `*/mcp/*`, `*/api/*`), schémas (`*schema*`), standard du projet (`_grimoire/standard/*`, `framework/agentic-standard/*`), vocabulaire de décision (`*/verifiability.py`), politiques, sécurité et hooks (`*/policies/*`, `*/security/*`, `*/hooks/*`). Un diff confiné à `tests/` ou
`docs/` reste toujours `review_optional`. La liste se surcharge projet par
projet dans `_grimoire/standard/orchestration-policy.yaml` (clé
`review_surfaces`, une liste de globs). Un projet qui n'est pas un dépôt git
ne permet pas de calculer le diff : la classe reste `review_optional`, avec
une note qui le dit plutôt qu'un silence trompeur. Le rapport (`review`,
`review_files`) et l'événement `task.dispatched` portent tous deux le
résultat ; `task show` affiche celui du dernier dispatch.

#### Incertitudes déclarées

Le prompt envoyé à l'ouvrier délégué se termine par une consigne : rendre un
bloc délimité ```` ```grimoire-uncertainties ```` contenant une liste JSON
d'objets `{"where": ..., "what": ..., "why": ...}` — le canal d'escalade le
moins cher qui existe, lu ici mécaniquement plutôt qu'en prose. Le dispatch
l'extrait de la sortie de l'ouvrier (le texte brut, ou le champ `result` si la
sortie est un JSON qui l'enveloppe) et stocke le résultat sous `uncertainties`
dans le rapport et dans l'événement `task.dispatched`. Un bloc absent est une
liste vide, silencieusement — la plupart des ouvriers n'y répondront pas
encore ; un bloc présent mais illisible (JSON invalide, pas une liste) est
aussi une liste vide, mais avec un avertissement dans `uncertainty_warnings` ;
un objet du bloc sans les trois clés est ignoré avec son propre avertissement,
les autres objets du même bloc restent gardés. Rien de tout cela ne change le
verdict ni le code de sortie du dispatch. `task show` affiche les incertitudes
du dernier dispatch.

### Pilote automatique (P82)

Un interrupteur par projet : l'orchestrateur tranche aussi les cas bloqués (`merge`, `resume_branch`,
`retry_exhausted`, escalades du merger et du relecteur, tâches faites à la main, « abandonner » avec raison),
sauf une **liste fermée** qui reste à l'humain. Sans pilote, rien ne change.

```bash
grimoire autonomy autopilot on        # attesté par un tour humain, comme le mandat ; exige un mandat actif
grimoire autonomy autopilot status
grimoire autonomy autopilot off       # même canal humain (révoquer le mandat le coupe aussi)
```

- **Autorité** : l'état (activé ou coupé, par qui, par quel canal, quand, pour quel mandat) est au journal
  d'autorité. Il ne s'active et ne se coupe que par le canal humain : la CLI attestée par un tour humain, ou le
  cockpit (`POST autonomy/autopilot`, derrière le jeton et la clé de contrôle). Le pilote est **lié au mandat** :
  mandat révoqué, expiré ou remplacé, il est coupé, et un nouveau mandat ne le rallume pas.
- **Liste fermée, dans le code** : identifiants, secrets, dépense payante, accès hors du dépôt (`permission` hors
  du dépôt ou sans chemin), suppression de données utilisateur, mandat, réglages du dépôt. Le classement lit la
  question, ses options, sa raison et la tâche, sans accents ni casse. La section `autopilot` de
  `orchestration-policy.yaml` accepte quatre clés : `reserved`, qui peut seulement **ajouter** des réservations
  (catégories d'escalade ou mots), `default_action`, `precedents` et `precedent_days` (ci-dessous) ; toute autre
  clé, forme ou valeur rend la politique invalide et le pilote ne décide plus rien.
- **Comment il décide** : d'abord l'option recommandée par la question (`task ask --recommended <option> --why
  "…"`, ou le champ `recommended` d'un lot), appliquée par le tick sans session — sauf ce qu'un agent ne peut pas
  se répondre à lui-même : une question `permission` ou `merge`, « abandonner » ou un choix marqué dangereux, une
  question que la liste fermée garde (titre de la tâche compris). Sinon une session tranche avec les
  critères, les directives et la mémoire, et chaque réponse porte `--why "<justification>" --confidence
  high|medium|low` (`task answer`). Confiance basse, non déclarée ou sans justification : la question reste à
  l'humain (`autopilot.deferred`, que le cockpit signale).
- **Action par défaut** (`autopilot.default_action`) : `ask` (le défaut ; un projet qui ne règle rien ne change
  pas) ou `apply_recommended`. Sous `apply_recommended`, quand personne n'assume de décision (confiance basse ou
  non déclarée), l'option recommandée de la question tranche à la place de la réponse soumise : l'événement
  `autopilot.decided` porte la source `default` et `reversible`, et le cockpit la range dans « Décisions à
  revoir » (« À traiter »), un bloc replié qui ne compte pas comme une attente ; il montre aussi, distinguées, les
  options qu'un agent recommandait et que le pilote a prises telles quelles (source `recommended`). Les questions de conduite que le
  kit écrit lui-même (« reprendre ou abandonner ? » après des retours de fusion ou des relectures répétées,
  récolte, tâche garée sur une erreur du fournisseur) portent toutes une option recommandée : c'est leur option
  par défaut, que le tick applique sous `apply_recommended` seulement — sous `ask`, elle n'engage pas le pilote.
  `task ask` avertit l'agent qui pose une question sans `--recommended`.
- **Ce qu'une décision par défaut ne fait jamais** : trancher une question de la liste fermée (jugée titre de la
  tâche compris, sauf si le kit a lui-même écrit la question) ; appliquer autre chose que l'une des options de la
  question ; répondre « abandonner » ou un choix marqué dangereux ; trancher une question de nature `merge` ou
  `permission` ; reprendre une tâche tant que rien ne prouve que la session du worker ne travaille plus (liste des
  sessions illisible, session inconnue du tick, introuvable ou d'état inconnu : rien n'est appliqué) ; dépasser
  deux décisions par défaut sur une même tâche depuis la dernière réponse humaine. Dans tous ces cas la question se juge comme sous
  `ask`. Répondre n'est jamais fusionner, accepter ni publier : la réponse rend la tâche `ready`, et ces gestes
  gardent leurs propres contrôles (merger, double relecture, mandat).
- **Jurisprudence** (`autopilot.precedents`, `off` par défaut) : sous `on`, la dernière réponse **humaine** à
  une question de conduite écrite par le kit vaut pour les questions de la même classe. Quand personne n'assume
  de décision, son option tranche : `autopilot.decided` porte la source `precedent` et la référence de cette
  réponse (identifiant, classe, question d'origine, date), et le cockpit la range dans « Décisions à revoir »
  (« d'après ta réponse »). Le précédent passe avant l'option par défaut, qui reste le repli sous
  `apply_recommended`.
  - **La classe est calculée par le kit**, jamais déclarée : la cause codée que le relecteur ou le merger écrit
    dans son événement d'escalade (`review:not_ready_cycles`, `review:no_worker_session`,
    `review:unjudgeable_reviews`, `merge:ci_red`, `merge:conflict`, `merge:desync`, `merge:stale_ready`,
    `merge:no_worker_session`), la nature d'une question de la récolte (`reap:resume_branch`,
    `reap:resume_unfenced`, `reap:retry_exhausted`) ou la tâche garée sur une erreur du fournisseur
    (`launcher:provider_error`). La liste est fermée. Une question d'agent n'a pas de classe, donc pas de
    précédent ; une question « fusionner ? » ou « accepter ? », une escalade sur un pack de preuve absent ou une
    clôture refusée, non plus.
  - **Aucun fichier à part** : les précédents se relisent au ledger (réponse d'origine `human`, oubli, « Revenir »).
    Seule la dernière réponse humaine d'une classe compte ; une décision du pilote — précédent appliqué compris —
    n'en est jamais une. « Abandonner » n'est jamais appliqué d'après un précédent ; tant que c'est le dernier
    mot de l'humain pour la classe, l'option par défaut ne reprend pas non plus et la question se juge. Oubliée (`task questions --forget <id>`), reprise par « Revenir » sur l'une de ses
    applications, ou vieille de plus de `autopilot.precedent_days` jours (30 par défaut, 1 à 365), elle ne
    s'applique plus, et une réponse plus ancienne ne revient pas à sa place. À l'activation, les réponses humaines
    encore dans ce délai comptent : `task questions --precedents` les montre avant.
  - **Mêmes refus que la décision par défaut** : liste fermée, option encore proposée par la question, jamais
    « abandonner » ni un choix dangereux, worker prouvé à l'arrêt, et la même borne de deux options appliquées sans
    jugement par tâche (précédents et défauts ensemble). Précédents illisibles : aucun n'est appliqué, et le tick
    comme la question laissée à l'humain le disent.
- **Traçabilité** : chaque décision est un événement `autopilot.decided` (question, option, justification,
  confiance, source — `recommended`, `judgment`, `default` ou `precedent` —, mandat). Sans borne de présentations (le plafond de sessions du jour et
  le disjoncteur bornent encore).
- **Limites** : une annulation décidée par le pilote est terminale (l'état `cancelled` n'a pas de sortie) ; la
  raison est au ledger. L'acceptation sous dérogation n'est pas traitée (aucune dérogation n'existe dans le kit).

### Mandat de l'orchestrateur (#876, lot 1)

Les gestes de validation (`task accept`, `task answer`, `task approve-check`, `orchestrate resume`,
`queue release`) exigent l'origine humaine. Un **mandat** ajoute un second principal, `orchestrator`, qui
n'agit qu'à l'intérieur de ses bornes. Sans mandat, rien ne change.

```bash
grimoire autonomy mandate grant --gesture accept --gesture approve-check --task-type implementation \
    --max-sessions-per-day 5 --until +7d       # attesté par un tour humain, comme `autonomy grant`
grimoire autonomy mandate status
grimoire autonomy mandate revoke --reason "fin du pilote"
```

- **Session ouverte dans un autre projet** : le journal des tours humains n'est écrit que par le hook du projet
  où tourne la session. Pour accorder un mandat sur un projet piloté depuis la session d'un autre, désigne ce
  dernier : `grimoire autonomy mandate grant … --project-root <cible> --attest-from <projet de ta session>`.
  Sans l'option, la demande sort en `human_authority_unprovable` et le refus propose `--attest-from`. Rien
  n'est déduit du dossier courant ni de l'environnement. Les autres règles ne changent pas : même session,
  tour `user` postérieur au challenge, un tour pour un seul octroi. Le challenge et le mandat restent ceux de
  la cible ; le mandat inscrit `attest_from`. Le tour est consommé dans le registre de la **source**
  (`_grimoire-runtime-output/flows/authority/@consumed-turns.authority.jsonl`, entrée `for_project`), après
  vérification dans celui de la source et dans celui de la cible : le registre suit le journal qu'il protège,
  si bien qu'un même tour ne sert ni à deux cibles ni à la source elle-même. Un dossier absent, sans journal
  ou dont le journal est illisible est refusé (code 1) avant tout challenge ; le tour est consommé avant
  l'inscription du mandat, donc un registre qui ne s'écrit pas n'inscrit rien.
- **Registre des tours de l'utilisateur** : toute consommation de tour, avec ou sans `--attest-from` (octroi,
  mandat, checkpoint de flow, `approve-check`), est aussi inscrite dans
  `~/.grimoire/control/consumed-turns.authority.jsonl`, clé `(session_id, ts, prompt_sha256)`, indépendante du
  chemin du journal ; toute attestation le consulte. Une copie du journal des tours (dossier source recopié
  ailleurs) ne réatteste donc pas un tour déjà consommé. La consommation revérifie la clé sous le verrou de ce
  registre : de deux décisions concurrentes qui ont retenu le même tour, la seconde est refusée (« déjà
  consommé », code 1) sans rien inscrire. Limite : ce registre vit dans la zone de contrôle de l'utilisateur ;
  un autre compte (autre `HOME`), ou un agent qui exécute un script arbitraire pour y écrire, n'est pas couvert.

- **Borné** : gestes couverts, types de tâche, plafond de sessions de worker par jour, durée. Un mandat
  expiré, révoqué, hors plafond ou qui ne couvre pas le geste est refusé.
- **Journal d'autorité** : `~/.grimoire/control/mandates.authority.jsonl`, chaîné par hash. Un journal
  illisible ou rompu ne porte aucun mandat. Chaque geste pris sous mandat y est inscrit avec
  `origin: orchestrator`, l'identifiant du mandat et sa provenance (règle, verdict ou reçu).
  La troncature de la queue est vue par une tête (`<journal>.head`) et un marqueur par révocation
  (`revoked/<mandat>`) : un journal plus court que sa tête, ou sans tête, est rompu. Pour repartir d'un journal
  rompu, l'humain supprime lui-même les fichiers `mandates.*` et le dossier `revoked/` de `~/.grimoire/control/`.
- **Jamais couverts** : modifier le mandat et modifier la politique d'escalade.
- **Politique d'escalade** : section `escalation` de `_grimoire/standard/orchestration-policy.yaml`, par
  catégories génériques (`release`, `secrets`, `paid`, `security`, `merge`, `accept`), chacune `human` ou
  `orchestrator`. Le gabarit livré garde tout à l'humain. Le dépôt du kit délègue `merge` et `accept` et
  garde `release`, `secrets` et `paid` : cette configuration vit dans
  `_grimoire/standard/orchestration-policy.yaml` du dépôt qui porte le pilote (le dépôt du kit n'en
  versionne pas aujourd'hui). La modifier après l'octroi révoque le mandat.
- **Sous mandat** : un reçu de revue ne vaut que si son relecteur diffère de l'auteur et si la session du
  relecteur figure au journal d'autorité ; les `--check` doivent être ceux scellés à la création de la
  tâche, un check modifié depuis ouvre un événement « disjoncteur ».
- **Principal** : en CLI, `GRIMOIRE_PRINCIPAL=orchestrator` *revendique* le principal et
  `GRIMOIRE_PROVENANCE=<rule|verdict|receipt>:<réf>` cite la provenance ; la revendication ne vaut que si la
  session appelante est inscrite au journal d'autorité en rôle `orchestrator`
  (`register_orchestrator_session(projet, session_id)`, appelée par l'étape orchestrateur du tick, voir
  « Session orchestrateur » plus bas) et n'est celle d'aucun worker ni relecteur de la tâche. Sans session
  inscrite : refus. Le tick, qui est du code et non une session, appelle
  l'API Python dans `with acting_as_orchestrator():` (`grimoire.missions.mandate`), jamais par l'environnement.
- **Cockpit** : `GET /api/workspace/autonomy/mandate`, `POST …/mandate/grant` (jeton de session **et** clé de
  contrôle `~/.grimoire/control/cockpit-key`) et `POST …/mandate/revoke`.
- **Zone protégée** : `~/.grimoire/control/` (journal d'autorité, preuve de contrat d'hôte, clé du cockpit) est
  refusée en écriture aux outils d'agent par le frein `PreToolUse`, et la clé en lecture. Les chemins sont
  résolus (`$HOME`, `..`, `cd` puis chemin relatif, globs, liens symboliques existants, composants cités).
  Limite : un agent qui lance un script arbitraire, ou dont le chemin est assemblé par le shell (`$X`),
  contourne une garde de chemin.

### Routage fort des chemins sensibles (worker)

Sous `model_by_class` et un `provider` bon marché, le worker du tick écrit les tâches V0/V1 avec un modèle peu cher.
Sur les chemins sensibles (gardes, hooks, autorité, politique, relecture, CI), ses PR sont souvent rejetées puis
réécrites par un modèle fort : on paie deux fois. Avec `sensitive_route: strong`, une telle tâche part d'emblée sur
l'hôte, au palier fort (`opus`), sans route de fournisseur :

```yaml
# _grimoire/standard/orchestration-policy.yaml
orchestrator:
  roles:
    worker:
      provider: deepseek
      model_by_class: true
      sensitive_route: strong   # défaut `strong` sans réglage de modèle (voir plus bas), sinon `off` ; toute autre valeur rend la politique invalide
      sensitive_paths: []       # motifs ajoutés aux chemins réservés ci-dessous
```

- **Chemins sensibles** : il n'y a pas de seconde liste. Ce sont les chemins qui escaladent au merger (voir plus bas,
  `DEFAULT_PROTECTED_PATHS` plus `merger.protected_paths`), ceux qui restent à l'humain en double relecture
  (`HUMAN_ONLY_PATHS` plus `merger.human_only_paths`), et les motifs de `worker.sensitive_paths`. Comparaison en
  `casefold()`.
- **Chemins visés par la tâche** : seulement ce que la tâche cite, lu sans réseau ni modèle. Sont lus son titre, sa
  description, sa surface, ses critères, ses garde-fous, ses preuves attendues et les consignes de l'orchestrateur.
  Le context bundle ne porte rien de plus. L'issue liée n'est pas lue, pour ne pas faire dépendre le lancement du
  réseau. Un jeton compte comme chemin s'il contient un `/`, commence par un `.` ou finit par une extension de
  fichier connue. Une URL, un chemin absolu ou un chemin sous `~` n'en est pas un. Un nom de fichier nu
  (`launcher.py`) vaut le chemin réservé qui finit par ce nom.
- **En cas de doute, rien ne change** : si la tâche ne cite aucun chemin, ou aucun chemin sensible, elle part comme
  avant (`model_by_class`, `provider`). Le routage ne fait que monter. Une tâche dont la classe de données ferme
  les modèles hébergés reste différée, comme pour tout repli sur l'hôte.
- **Trace** : l'événement `task.session_launched` porte `sensitive_route` (route, chemins, raison) et le modèle.
  `grimoire task show` affiche `routage fort : opus — chemins sensibles cités : …`. La sortie du tick le dit dans
  le détail du lancement.
- **Avant de lancer** : `grimoire orchestrate tick` (le plan, sans `--apply`) affiche `Routage prévu : <id> — fort
  | habituel : <raison>` pour chaque tâche admise, et la clé `routes` en `--json`.

### Modèle du worker : défauts, trace et montée en gamme

Sans réglage de modèle dans `orchestrator.roles.worker` (ni `model`, `tier`, `provider` ni `model_by_class`, hôte
Claude Code), le palier du worker suit la classe de la tâche : V0 `cheap` (`haiku`), V1 `mid` (`sonnet`), V2 `strong`
(`opus`). Une tâche qui cite un chemin sensible part au palier fort, `sensitive_route` valant alors `strong` par
défaut. Un seul réglage explicite écarte ces défauts : le routage du projet reste celui qu'il a écrit. `sensitive_route`
posé explicitement (`off` compris) prime toujours. Avant ce changement, un projet sans réglage lançait ses workers sur
le modèle par défaut de l'hôte ; pour le retrouver, poser `model_by_class: false`.

| Clé absente | Défaut | Pour le garder comme avant |
|---|---|---|
| `model_by_class`, `tier`, `model`, `provider` (aucune des quatre) | V0 `cheap`, V1 `mid`, V2 `strong` | `model_by_class: false` |
| `sensitive_route` (sous la même condition) | `strong` | `sensitive_route: off` |

- **Trace** : chaque lancement note, dans `task.session_launched`, un bloc `routing` : `class`, `tier`, `model`,
  `reason` (`default_class`, `policy_class`, `policy_tier`, `policy_model`, `sensitive_path`, `router`,
  `provider_route`, `host_default`, `host_model`) et un `detail` éventuel. `grimoire task show <id>` l'affiche
  (`routage : haiku (palier cheap, classe V0) — défaut du kit pour cette classe`) ; `--json` le porte dans
  `last_launch.routing`.
- **Montée en gamme** : réservée aux projets sans réglage de modèle (ceux dont les défauts ci-dessus s'appliquent,
  relus au moment de la reprise : un projet qui a posé `tier`, `model`, `provider` ou `model_by_class` ne monte
  jamais). Après un refus de relecture (`NOT-READY`), le worker repart un palier au-dessus du modèle réellement
  lancé (`haiku` → `sonnet` → `opus`), une marche par refus, plafonnée au palier fort ; un modèle que la table ne
  connaît pas ne monte pas, et un modèle n'est jamais remplacé par un modèle de rang inférieur. `claude --resume` ne
  reçoit pas de modèle : la montée est une session neuve sur le même worktree, avec la consigne du worker et les
  constats du relecteur. Elle passe par les mêmes contrôles qu'un lancement (plafond `sessions_per_day`, mandat,
  disjoncteur) et exige que l'ancienne session soit arrêtée de façon prouvée. Si une condition manque, ou si la session
  neuve échoue (lancement refusé, aucun identifiant dans la sortie, identité non résolue, inscription refusée), la
  conversation est reprise comme avant, sans montée et sans échec compté au disjoncteur. La session de montée est notée
  dans `task.session_launched` (`relaunch: true`, `routing.reason: step_up`) et `task.worker_session_resumed` ;
  `grimoire task show` l'affiche une fois, sur la ligne `routage :`.
- **À savoir** :
  - Sans réglage, une tâche dont un critère d'acceptation est ambigu (aucun verdict qu'un programme puisse rendre)
    est classée V2 et part sur le modèle fort. Pour la faire descendre, reformuler le critère
    (`grimoire task show` explique la classe) ; pour revenir au comportement d'avant pour tout le projet, poser
    `model_by_class: false` et `sensitive_route: off`.
  - Les règles d'usage (`usage_rules`) ne distinguent pas les modèles : une session `opus` compte comme une session
    `haiku` dans le plafond `sessions_per_day` et dans les règles. Les défauts font partir davantage de tâches sur le
    modèle fort sans que ces règles le voient.

### Réveil du tick sur événement

Le minuteur (`orchestrate install-timer`, 5 min par défaut) reste le filet de sécurité et sa cadence ne change pas.
Cinq événements demandent en plus un tick **proche** au lieu d'attendre le suivant : une réponse humaine à une question
(CLI, cockpit, chat du cockpit), l'acceptation humaine d'une tâche, `orchestrate resume` qui lève une pause, la fin d'une
session de worker et une fusion, ces deux derniers vus par le tick lui-même. Aucun hook n'est ajouté : le réveil est
l'appel `request_tick(racine, motif)` de `missions/tick_wake.py`, en fin de geste.

- **Ce que ça fait** : `systemctl --user start --no-block grimoire-tick-<nom>-<empreinte>.service`, l'unité déjà posée
  par `install-timer`, jamais le tick dans le processus du geste. Le verrou du tick, la pause, le disjoncteur et la
  politique s'appliquent donc comme pour un tick du minuteur. Un réveil demandé par un tick part en différé de 30 s
  (par `systemd-run --user --on-active`), car l'unité est encore active pendant le tick qui le demande.
- **Ce que ça ne fait jamais** : activer l'autonomie. Rien ne part sans rôle autonome activé dans
  `orchestration-policy.yaml`, sans minuteur installé, sous une pause de tout le périmètre (projet ou machine), disjoncteur
  ouvert ou sans systemd (le minuteur ou le cron fait alors le travail). Une pause qui ne vise que des tâches nommées
  laisse le tick tourner : le réveil aussi.
- **Bornes** : au plus un réveil par fenêtre de 20 s et par projet, 12 par heure ; un tick qui a fusionné ou récolté une
  session ne provoque qu'un seul tick de plus (pas de chaîne dans les 6 min, sauf geste humain entre-temps) et un tick qui
  n'a rien fait ne réveille rien. L'état tient dans `_grimoire-output/control/tick-wake.json`. Sens fermé : un état
  absent, abîmé, tronqué ou non ordinaire ne vaut pas « aucun réveil récent » : un réveil demandé par un tick n'est alors
  pas accordé, un geste humain l'est et recrée l'état. Une seconde borne ne dépend pas de ce fichier : un tick démarré
  moins de 60 s après le précédent (date du témoin `tick-last`) ne demande aucun réveil. Le réveil ne retient jamais le
  geste plus de 3 s (fil détaché, verrou non ordinaire refusé avant d'être ouvert) ; `systemctl` et `systemd-run` sont
  lancés par leur chemin absolu, vérifié ordinaire et exécutable.
- **Sans risque pour le geste** : une erreur du réveil est avalée et journalisée, la réponse ou l'acceptation aboutit.
  Seuls les gestes d'origine humaine réveillent ; un agent ne gagne rien (le motif vient d'une liste fermée, le nom
  d'unité est dérivé du chemin du projet, la ligne de commande n'a aucune entrée externe).
- **Voir le dernier réveil** : `grimoire orchestrate status` (clé `last_wake` en `--json`) : date, motif, résultat.
  Un réveil différé est dit « demandé » (minuteur transitoire créé, tick non confirmé), jamais « démarré ».
  Le serveur MCP n'expose ni réponse ni acceptation : il n'est pas un point de réveil.

### Hôte du worker : Claude Code ou opencode (#1281, lot L4)

Le worker du tick passe par une interface d'hôte (`WorkerHost`, `missions/worker_host.py`). Elle porte ce qui dépend
de l'hôte : ligne de commande, environnement, modèle, mode de permission, consigne, identité de session, arrêt.
`roles.worker.host` choisit l'hôte. Absent, c'est Claude Code, à l'identique d'avant. Le test
`tests/unit/missions/test_worker_host_parity.py` compare argv, environnement et fichiers écrits à une fixture
produite depuis `origin/main` 3.100.0.

```yaml
# _grimoire/standard/orchestration-policy.yaml
orchestrator:
  roles:
    worker:
      enabled: true
      host: opencode          # claude-code (défaut : orchestrator.host) | opencode | gemini ; sinon invalide
      provider: deepseek      # obligatoire avec opencode : deepseek, moonshot (ou kimi) ou un fournisseur local
      tier: cheap
      permission_mode: acceptEdits
    reviewer:
      host: claude-code       # seule valeur admise dans ce lot
dispatch:
  models:
    opencode:
      deepseek:
        cheap: deepseek-flash
```

- **Commande** : `opencode run --format json --title grimoire-<id> --model <fournisseur>/<modèle> -- "<consigne>"`,
  la commande non interactive documentée (<https://opencode.ai/docs/cli/#run>). Elle ne rend pas la main : le kit
  la lance en arrière-plan, dans son propre groupe de processus. Sa sortie JSON va dans
  `_grimoire-output/control/workers/<id>.opencode.jsonl`, hors du worktree.
- **Fournisseur et modèle** : `deepseek` et `moonshotai` sont les identifiants du catalogue d'opencode. Un
  fournisseur `local` (Ollama) est déclaré en ligne (`@ai-sdk/openai-compatible`), à l'URL de boucle locale
  `anthropic_base_url` suivie de `/v1`. Le modèle vient de `roles.worker.model`, sinon de
  `dispatch.models.opencode.<fournisseur>.<palier>`, sinon du premier modèle non suspendu du palier dans le
  registre (repli sur `cheap`). Sans modèle, la tâche attend : jamais de nom inventé.
- **Clé** : lue au magasin de secrets (`grimoire providers set-key`). `OPENCODE_CONFIG_CONTENT` ne porte que
  `{env:DEEPSEEK_API_KEY}` (substitution documentée, <https://opencode.ai/docs/config/>). La valeur ne passe que
  dans l'environnement du processus, jamais dans l'argv, le ledger ni le journal d'autorité. L'URL officielle du
  fournisseur hébergé est posée dans la même configuration en ligne : un autre `baseURL` ne reçoit pas la clé.
- **Environnement** : minimal et explicite. Il contient une liste fermée de variables du système (chemins,
  langue), la clé du fournisseur et la configuration en ligne. Aucun jeton, aucune autre clé, aucune variable
  `OPENCODE_*` qui changerait la découverte de la configuration.
- **`HOME` du kit** : opencode charge des plugins sous `$HOME/.opencode/` et lit configuration, sessions,
  authentifications et cache sous les dossiers XDG. Pour toute commande opencode du worker, `HOME` et
  `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_STATE_HOME`, `XDG_CACHE_HOME` pointent sous un dossier du kit, hors de
  tout dépôt : `~/.cache/grimoire-kit/opencode/<empreinte du projet>/<id de tâche>-<nonce>/`.
  - Ce dossier est neuf à chaque lancement et n'est jamais partagé entre workers. Seule la reprise du même worker
    le réutilise (il est noté au lancement) : sa base de sessions y vit, c'est là que `session list` retrouve la
    session.
  - Avant chaque commande, puis une dernière fois juste avant `opencode run`, ce dossier, son dossier de sondes et
    le worktree sont contrôlés. Rien n'y doit apparaître : ni plugin, agent, mode ou commande, ni configuration
    non vide, ni fichier d'authentification.
  - Un lien symbolique posé par le compte sur son chemin est refusé. Un lien du superutilisateur (`/var` sous
    macOS) est admis.
  - Les commandes qui ne visent pas le worktree (`--version`, `session list`) tournent dans un dépôt git vide de
    ce dossier. Sa racine borne la découverte d'opencode : le dépôt principal reste hors champ.
  - Le worker reçoit `GH_CONFIG_DIR` (le dossier `gh` d'origine) et `GIT_CONFIG_GLOBAL` (`~/.gitconfig`, à défaut
    la configuration git XDG), pour ouvrir sa PR avec la configuration réelle.
  - Il reçoit aussi `SSH_AUTH_SOCK`, pour pousser vers une remote SSH dont la clé est tenue par l'agent. `ssh` lit
    ses clés dans le dossier personnel du compte, pas dans `HOME`.
- **Garde, avant toute commande opencode** : opencode exécute le code de ses plugins dès qu'il lit sa
  configuration. Rien d'opencode ne tourne donc avant ces vérifications, faites sans lui :
  - `.opencode/plugin/grimoire-guard.js` est identique à l'octet à la sortie de l'émetteur, sinon il est réécrit ;
  - aucun autre fichier de code sous `.opencode/plugin(s)/` ou `.opencode/tool(s)/` ;
  - aucun `opencode.json` ou `opencode.jsonc` à la racine ou dans `.opencode/` ;
  - aucun agent, mode ou commande sous `.opencode/agent(s)/`, `mode(s)/`, `command(s)/` : un agent y changerait
    modèle et permissions ;
  - aucun lien symbolique sur ces chemins ;
  - le manifeste de paquets ne déclare que le paquet de plugin d'opencode.

  Vient ensuite une preuve fonctionnelle : le programme de garde appelé par le plugin reçoit une charge témoin,
  jamais exécutée, et doit la refuser (le plugin émis bloque l'outil sur « deny » comme sur « ask »). Enfin,
  `opencode debug config` doit résoudre ce plugin comme seul plugin, sans agent, mode ni commande, avec l'URL de
  fournisseur posée par le kit. Sa sortie n'est jamais recopiée. Le contrôle est rejoué à chaque
  reprise. Sans cette preuve, rien ne part : la tâche revient en `ready` avec un motif fixe. Au troisième refus de
  suite, elle est garée chez l'humain. `--pure` n'est jamais passé. Le `.gitignore` de `.opencode/` ne nomme que
  le plugin émis et ce qu'opencode installe lui-même : tout ajout se voit dans `git status`.
- **Mode de permission** : `opencode run` rejette d'office toute demande d'autorisation. `acceptEdits`, `default`,
  `dontAsk` et `auto` gardent la table de l'hôte. `plan` prend l'agent `plan` intégré. `bypassPermissions` passe
  `--dangerously-skip-permissions`. Tout autre mode fait attendre la tâche, avec son motif.
- **Restent sur Claude Code** : une tâche qui vise un chemin sensible (`sensitive_route: strong`, `opus`) et une
  tâche V2, qu'aucun verdict mécanique ne jugerait. Le lancement porte `host_fallback` avec la raison. Une tâche
  devenue sensible entre deux tours repart, à la reprise, en session Claude Code neuve au palier fort.
- **Limite** : un dépôt qui suit un `opencode.json` à sa racine, ou des agents ou commandes sous `.opencode/`, ne
  peut pas lancer de worker opencode.
- **Indépendance de la relecture** : le relecteur reste sur Claude Code. Son modèle doit différer de celui du
  worker (`models_distinct`). Un modèle DeepSeek ou Kimi est d'une autre famille que `sonnet` ou `opus`.
- **Pas de repli silencieux** : sans route (fournisseur fermé, clé absente, politique de données, fournisseur local
  occupé), la tâche est différée (`task.worker_deferred`). Elle ne part pas sur Claude Code à la place.
- **Vie de la session** : l'identité se lit dans `opencode session list --format json` (titre et dossier). Le
  lanceur rattache lui-même la session au claim : opencode n'exporte pas d'identité aux commandes qu'il lance. Un
  processus vivant dont le journal a parlé dans les 15 dernières minutes renouvelle le bail. Un processus mort rend
  la tâche. En revue ou en attente, le processus reçoit `SIGTERM`. Un renvoi reprend la conversation par
  `opencode run --session <id>`.
- **Limites** : la reprise automatique après une erreur transitoire du fournisseur (#1158) lit le journal de Claude
  Code et ne s'applique pas à opencode. `lean` est sans effet sur opencode. La relecture opencode n'est pas outillée.

### Hôte du projet : Gemini CLI (`orchestrator.host`)

`orchestrator.host` nomme l'hôte du projet. Absent ou `claude-code`, rien ne change. `gemini` place le worker sur
Gemini CLI (`missions/gemini_host.py`, derrière la même interface `WorkerHost`). Toute autre valeur rend la politique
invalide, y compris une clé posée vide (`host: ""`) : pour `claude-code` par défaut, omettre la clé. `roles.worker.host`, s'il est posé, l'emporte pour le worker.

```yaml
# _grimoire/standard/orchestration-policy.yaml
orchestrator:
  host: gemini                # claude-code (défaut) | gemini
  roles:
    worker:
      enabled: true
      tier: mid               # modèle : roles.worker.model, sinon dispatch.models.gemini.<palier>
      permission_mode: acceptEdits
```

- **Frein d'abord** : aucune session ne part tant que le refus au `BeforeTool` n'est pas prouvé pour la version
  exacte de `gemini` (`gemini --version`). La règle est celle de la reprise d'un bail Claude Code
  (`is_fenced`). Sans preuve, rien n'est créé ni réclamé. La sortie du tick dit `worker Gemini CLI non lancé : frein
  non prouvé pour Gemini CLI <version>…`. Au 2026-11-23, aucune capture de refus Gemini n'est versée (#1304) : en
  pratique, le worker Gemini ne part pas encore.
- **Commande** : `gemini --prompt=<consigne> --output-format stream-json --approval-mode <mode> [--model=<modèle>]`.
  La consigne passe en une seule chaîne (`--prompt=…`) : un message qui commence par `-` n'est jamais lu comme une
  option. Reprise : la même commande avec `--resume=<id>` (un seul jeton), sur le même worktree. L'identifiant doit
  être un UUID : `--yolo`, `latest` ou un numéro d'ordre sont refusés, et rien ne part.
- **Environnement** : une liste fermée, jamais celui du tick. Celle d'opencode (`PATH`, `HOME`, langue, `TMPDIR`,
  `SSH_AUTH_SOCK`…), plus l'authentification Gemini (`GEMINI_API_KEY`, `GOOGLE_API_KEY`, masquées dans les traces ;
  `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION`, `GOOGLE_APPLICATION_CREDENTIALS`, `GOOGLE_GENAI_USE_VERTEXAI`,
  `GOOGLE_GENAI_USE_GCA`), le réseau (mandataires, `NODE_EXTRA_CA_CERTS`, `SSL_CERT_*`) et des chemins de
  configuration (`XDG_*`, `GH_CONFIG_DIR`, `GIT_CONFIG_GLOBAL`). Ni `GH_TOKEN`/`GITHUB_TOKEN` (`gh` s'authentifie
  par son fichier), ni la clé d'un autre fournisseur, ni `GEMINI_CLI_*` (qui déplacerait les réglages, donc le hook).
- **Processus tenu par le kit** : Gemini CLI ne documente aucune session détachée. Le kit lance le processus en
  arrière-plan, dans son propre groupe, et écrit le flux dans `_grimoire-output/control/workers/<id>.gemini.jsonl`.
  Le pid, le journal et l'identité du processus (heure de démarrage et exécutable exact, lus dans `/proc` sous
  Linux, par `ps` ailleurs) sont notés au lancement. Un pid qui porte une autre identité compte pour mort : il n'est
  ni renouvelé ni tué. L'heure de démarrage est la clé ; le seul changement d'exécutable admis part de `env` (un
  `gemini` installé par npm est un script `#!/usr/bin/env node` : `env` au départ, puis l'interpréteur, sous le même
  pid), et l'identité est relevée de nouveau à l'événement `init`, une fois l'interpréteur lancé. Battement, fin, arrêt au repos et janitor suivent les règles
  d'opencode : processus vivant et journal récent, le bail est renouvelé ; processus mort, la tâche est rendue ;
  `SIGTERM` au groupe. POSIX seulement.
- **Identité** : le `session_id` de l'événement `init` du flux. Seul compte ce que ce lancement a écrit (lecture à
  partir de l'octet de départ). Le processus meurt sans `init` : le lancement échoue et compte au disjoncteur. Le
  lanceur rattache lui-même la session au claim.
- **Résultat final** : texte des événements `message` de rôle `assistant` ; issue lue dans l'événement `result`.
- **Permission** : `acceptEdits` → `auto_edit`, `plan` → `plan`, `bypassPermissions` → `yolo`, `default` et
  `dontAsk` → `default`. `auto` et tout autre mode font attendre la tâche.
- **Worktree** : `.gemini/settings.json` doit porter le hook `BeforeTool` du kit, commité (`grimoire host sync`).
  Sans lui, rien ne part. Pas de synchronisation à la volée : elle laisserait des fichiers non suivis.
- **L'hôte du projet ne se quitte pas** : une tâche qui vise un chemin sensible part au palier `strong` de Gemini ;
  une tâche V2 reste sur Gemini ; la reprise ne retombe jamais sur Claude Code. `provider` et `lean` ne s'appliquent
  pas et rendent la politique invalide.
- **Relecteur, arbitre, session orchestrateur** : seulement outillés pour Claude Code. Avec `orchestrator.host:
  gemini`, ils ne sont pas lancés, et la sortie du tick le dit (`relecteur non lancé : orchestrator.host vaut
  'gemini'…`). Aucun repli silencieux sur `claude`.
- **Non vérifié** (Gemini CLI n'est pas installé sur le poste de développement : tout est testé sur un faux binaire
  qui émet le flux documenté) : le format exact des événements `stream-json` ; un événement de fin de tour capable
  de bloquer (`AfterAgent`) ; le format des fichiers de session ; le comportement du mode `default` sans interface
  face à un outil qui demande confirmation.

### Fusion par le merger (#876, lot 4)

Le rôle `merger` est une étape de `orchestrate tick --apply`, après le relecteur. Il est désactivé par défaut :

```yaml
# _grimoire/standard/orchestration-policy.yaml
orchestrator:
  roles:
    merger:
      enabled: true
      realign_max: 1                # PR réalignées sur la cible à la fois (le débit CI)
      ignored_checks: ["codecov/*"] # hors du verdict, seulement quand gh dit qu'aucun check n'est requis
      max_cycles: 2                 # retours au worker (CI rouge, conflit) avant l'escalade
      protected_paths: []           # chemins qui reviennent à l'humain, en plus des défauts
      protected_gate: human         # human (défaut) | dual_review ; toute autre valeur rend la politique invalide
      human_only_paths: []          # chemins qui restent à l'humain quel que soit protected_gate, en plus des défauts
      second_reviewer_min_tier: strong  # dual_review : palier minimal du second relecteur (cheap | mid | strong)
```

La file prend les tâches lancées par le tick, en revue, dont la dernière relecture est jugée `READY`, dans
l'ordre des jugements. Le merger n'ouvre pas de PR : il attend celle du worker sur `task/<id>`. Le dépôt GitHub de la
tâche et l'URL de `origin` sont figés au journal d'autorité au lancement, avant le worker : chaque `gh` du merger vise
ce dépôt (`-R`). La tête et la base de la PR viennent de `gh pr view`, ses fichiers de l'API REST, anciens noms d'un
renommage compris ; jamais de refs locales. À chaque tick, le merger vérifie
dans cet ordre, et chaque garde échoue fermée :

| Étape | Ce qui est vérifié | Sinon |
|---|---|---|
| Worktree | celui du ledger, sur `task/<id>`, du même dépôt que le projet | refus |
| PR | ouverte, du même dépôt (pas d'un fork), pas en brouillon, vers la cible du worktree | attente, ou refus |
| READY | la tête GitHub est la tête **scellée** au jugement (ou un réalignement noté au même journal) ; reçu et pack inchangés à l'octet | tête relue pas encore poussée : attente ; sinon nouvelle relecture |
| CI | checks requis (`gh pr checks --required`) ; tous hors `ignored_checks` seulement si gh dit qu'aucun n'est requis ; au moins un `pass` ; vert au tick précédent aussi | rouge : retour au worker ; en attente, sans check ou gh en panne : attente |
| Cible | la base GitHub contenue dans la tête | réalignement en plomberie, poussé sans forcer, puis nouvelle CI |
| Fusion | tête de file seulement (WIP 1), mandat qui couvre `merge`, politique qui le délègue, aucune catégorie gardée, aucun fichier qui escalade (en `dual_review` : aucun fichier qui reste à l'humain, et deux READY scellés pour les autres chemins réservés), reçu attesté au journal d'autorité | question non bloquante « fusionner ? » : l'humain fusionne lui-même |
| Acceptation | fusion revérifiée, tête fusionnée couverte par le sceau, aucun fichier qui escalade (en `dual_review` : les deux sceaux tenus sur la tête fusionnée), mandat qui couvre `accept` | question non bloquante « accepter ? » avec la commande `task accept` |

- **Sceau du READY** (`missions/review_seal.py`) : au lancement du relecteur, la tête de `task/<id>` est notée au journal
  d'autorité (`~/.grimoire/control/`). Au jugement, sont scellés la même tête (une branche qui a bougé pendant la
  relecture n'est pas scellée), son arbre git, un worktree propre, et les empreintes du reçu et du pack. Le merger et
  `task accept` sous mandat comparent une tête git à ce sceau, jamais le fichier reçu seul.
- **Chemins qui escaladent** : le code des gardes (`src/grimoire/missions/*`, `src/grimoire/hosts/decisions/*`,
  `src/grimoire/core/*` et l'attestation des flows), la politique (`_grimoire/standard/*`), les workflows et hooks (`.github/*`,
  `.githooks/*`, `.husky/*`), le packaging (`pyproject.toml`, `setup.cfg` et le script setup de setuptools), `.gitattributes`,
  `.gitmodules`, les fichiers conftest de pytest, `.claude/*`, `.mcp.json`, `.vscode/*`, `.pre-commit-config.yaml` et les
  fichiers compilés. La clé `protected_paths` s'y ajoute. La
  comparaison se fait en `casefold()`, sur la liste de fichiers que GitHub annonce ; une liste tronquée fait escalader.
- **Double relecture** (`protected_gate: dual_review`, `missions/dual_review.py`) : par défaut (`human`), tout chemin
  réservé escalade, comme ci-dessus. En `dual_review`, les chemins réservés se partagent en deux listes, et aucun ne
  devient libre.
- **Double relecture, ce qui reste à l'humain dès que le réglage vaut `dual_review`** : la politique et la configuration d'hôte
  (`_grimoire/standard/*`, `.claude/*`, `.mcp.json`, `.vscode/*`) ; ce qui définit la CI et les tests (`.github/*`, les
  fichiers conftest de pytest, `pyproject.toml`, `setup.cfg` et le script setup de setuptools,
  `.pre-commit-config.yaml`, `.githooks/*`, `.husky/*`, `framework/hooks/*`, `codeowners`, `.gitmodules`,
  `.gitattributes`) ; les fichiers compilés ; le mécanisme lui-même (`merger.py`, `dual_review.py`, `review_seal.py`,
  `reviewer.py`, `mandate.py`, `autopilot.py`, `breaker.py`, `launcher.py`, `orchestrator_policy.py` de
  `src/grimoire/missions/`, un paquet du même nom que l'un d'eux, `src/grimoire/missions/__init__.py`,
  `src/grimoire/hosts/decisions/*`, l'attestation des flows) ; et les **dépendances directes** du mécanisme, c'est-à-dire
  les modules de `src/grimoire/` que ces neuf modules importent, avec les `__init__.py` qui s'exécutent avant eux :
  `src/grimoire/providers/*` (le registre décide le palier du second relecteur), une partie de `src/grimoire/core/`
  (dossier du standard, verrou et écriture du journal, git du tick, identité de session, exceptions), une partie de
  `src/grimoire/missions/` (reçus, acceptation, service, schémas, worktree de la tâche, le tick lui-même…), les flows
  d'autonomie, le service de preuve, la synchronisation d'hôte. La liste exacte est `HUMAN_ONLY_PATHS` dans
  `missions/dual_review.py`. Elle couvre le premier rang d'imports, pas la fermeture transitive ; un test lit ces
  imports et échoue le jour où le mécanisme importe un module qu'elle ne nomme pas. « CI verte » est l'autre
  condition de fusion : un fichier capable de la rendre verte à tort, ou de changer ce que la relecture juge, ne se
  relit pas par deux agents. La clé `human_only_paths` étend cette liste ; rien ne la réduit. Certains de ces chemins
  ne sont pas réservés en `human` (`src/grimoire/providers/*`, par exemple) : là, rien ne change par rapport à avant.
- **Double relecture, ce qui y passe** : le reste de `src/grimoire/missions/*`, `src/grimoire/core/*`, et les
  `protected_paths` du projet.
- **Double relecture, second relecteur et décision** : dès que le premier `READY` tient et sous mandat actif, le merger
  inscrit la demande d'une seconde relecture au journal
  d'autorité ; le relecteur la lance au tick suivant et **choisit lui-même son modèle**, dans le registre de
  fournisseurs : un modèle que l'hôte du relecteur sait lancer (fournisseur `anthropic`, `claude` ou `claude-code`,
  sans route), distinct de celui du premier relecteur, d'une autre famille que le worker. Parmi eux, **le plus fort**
  est pris, d'après le palier que le registre déclare (`strong`, puis `mid`, puis `cheap`), jamais d'après le nom ; une
  famille différente de celle du premier relecteur ne départage qu'à palier égal. `second_reviewer_min_tier` (défaut
  `strong`) est le palier en dessous duquel personne n'est pris : sans candidat à ce palier, la PR va à l'humain avec
  la raison, sans repli sur un modèle plus faible. Avec un registre à trois alias (`haiku`, `sonnet`, `opus`), un
  worker `sonnet` relu par `opus` n'a donc pas de second relecteur sous le défaut : déclarer un second modèle fort,
  ou abaisser le seuil en connaissance de cause. La fusion et l'acceptation exigent deux sceaux
  `READY` du journal d'autorité, de deux sessions et de deux modèles distincts, aucun du worker, sur la même tête et le
  même arbre, et la CI verte (`task.merge_dual_review` au ledger). Rien de cela ne se lit dans le ledger
  d'événements, qu'un worker peut écrire. Échec fermé : un `NOT-READY`, un `READY` périmé, tout retour au
  worker ou remise en file par le merger (CI rouge, conflit) défont d'abord, au journal d'autorité, les relectures
  scellées de la tâche : il faut ensuite deux relectures fraîches, même sans nouveau commit, et si cette annulation ne
  peut pas s'inscrire rien n'est appliqué ; des sceaux qui ne couvrent plus la tête renvoient à la relecture ; aucun candidat au registre,
  registre ou journal illisible, identités ou modèles en défaut, erreur : question « fusionner ? » à l'humain, avec la
  raison. Une tâche faite à la main, ou lancée avant le réglage, n'a pas de worker scellé : sa PR reste à l'humain.
- **Double relecture, limite connue** : la double relecture repose sur l'isolation entre le worker et le tick. Tant
  que le worker, les relecteurs et le tick tournent sous le même utilisateur du système, elle protège contre un worker
  qui se trompe, pas contre un worker hostile ; en `dual_review`, cette limite (celle du verrou 7) porte sur des
  chemins réservés qu'en `human` elle n'atteint pas. Seule une isolation par utilisateur du système la fermerait :
  ne passer en `dual_review` que si les workers sont tenus pour honnêtes sur ces chemins.
- **Réalignement** : `git merge-tree`, puis `commit-tree -p <tête GitHub> -p <base GitHub>`, sur objets : le worktree du
  worker n'est pas touché. Les objets sont récupérés à refspec explicite vers `refs/grimoire/tick/…`, depuis l'URL de
  `origin` vérifiée égale au dépôt de la PR. Un conflit limité à `CHANGELOG.md` est résolu par l'union des deux côtés,
  refusée si une ligne de la cible manque.
- **Git du tick** (`grimoire.core.safe_git`) : seulement quand un rôle autonome est activé, et le temps du tick,
  l'environnement neutralise pour tous les git du processus ce qui exécute du code. Sont toujours coupés : les hooks, le
  fsmonitor, les signatures et les transports `ext::` et `fd::`. Sont aussi neutralisés, quand le dépôt ou un worktree les déclare localement : les
  filtres, les pilotes de fusion, `core.sshCommand` et `credential.helper` (remis aux valeurs globales de
  l'utilisateur). Rien n'est refusé pour une configuration ordinaire, et l'identité et les identifiants globaux ne sont
  pas touchés. Hors de ce cas, les git du kit sont ceux de toujours.
- **Le geste humain** : le merger ne lit aucune réponse du ledger. Ce qu'il ne fait pas sous mandat, l'humain le fait
  lui-même : il fusionne la PR, puis lance `grimoire task accept <id> --project-root <worktree> --reason "…"`.
- **Limites** :
  - les sessions tournent sous le même utilisateur du système : un processus qui écrit ce que le tick lit avant lui
    contourne une garde de fichier ; seule une isolation par utilisateur du système la fermerait ;
  - un filtre posé par le worker pendant le tick tourne le temps de ce tick ;
  - les pilotes de diff ne sont pas neutralisés, et les git que `gh` lance lui-même n'héritent que de la neutralisation
    par l'environnement ;
  - la liste des chemins qui escaladent est courte ;
  - la branche locale du worker n'est pas avancée par le réalignement ;
  - une PR sans aucun check attend indéfiniment.

### Session orchestrateur (#962)

Sous mandat, les questions des workers et les reprises n'attendent plus l'humain toute la nuit. Le rôle
`orchestrator` est une étape de `orchestrate tick --apply`, après le merger. Il est désactivé par défaut :

```yaml
# _grimoire/standard/orchestration-policy.yaml
orchestrator:
  roles:
    orchestrator:
      enabled: true
      model: sonnet                 # défaut
      wip: 1                        # sessions orchestrateur en même temps
      sessions_per_day: 12          # plafond de lancements par jour (UTC)
      # permission_mode : imposé, dontAsk ; toute autre valeur rend la politique illisible
```

Le tick n'a pas de LLM et ne tranche rien. Quand une question éligible attend et qu'un mandat actif la couvre, il
lance **une** session de fond, `claude --bg --name grimoire-orchestrator`, dans la racine du projet. Sa consigne porte
les questions dans un bloc JSON, déclaré **donnée non fiable** : tâche, identifiant, nature, geste, texte, options,
critères d'acceptation, dernières consignes et, pour une reprise, l'état de la session du worker. Les délimiteurs de
bloc sont retirés des textes du worker, et ses notes libres n'y entrent pas. Pour chaque question, la session tranche
**dans le périmètre des critères**, ou ne répond pas et la question reste à l'humain :

```bash
GRIMOIRE_PRINCIPAL=orchestrator GRIMOIRE_PROVENANCE=rule:critere-2 \
    grimoire task answer <tâche> "<réponse>" --question <q-…>
```

**Une commande par question**, à cette forme littérale : la liste blanche de la session (`dontAsk`) refuse une
boucle, un `;`, `&&` ou `|`, un `set --`, une variable ou un sous-shell. La consigne donne l'exemple de la première
question et demande de reformuler seule une commande refusée par les permissions plutôt que d'abandonner (premier
lancement réel, 3.69.0 : 8 questions jugées, une boucle refusée, rien d'écrit).

| Question ouverte d'une tâche lancée par le tick | Source (événement écrit par le kit) | Geste du mandat |
|---|---|---|
| `choice` (avec ou sans options) | `task.question_asked` du worker | `answer` |
| `resume_unfenced` | `task.reap_deferred` de la récolte | `resume` |
| « reprendre ou abandonner ? » d'un désaccord de relecture | `task.review_escalated` | `resume` |
| checkpoint de flow (`origin: flow`) ou autre origine que `agent`/`tick`, `merge`, `permission`, `resume_branch`, `retry_exhausted`, escalade du merger (`task.merge_escalated`), source inconnue | — | jamais : humain |

- **Éligible** : la tâche est en `waiting(human)`, porte un lancement du tick, et le mandat autorise le geste sur
  elle (geste couvert, type de tâche, politique d'escalade). La source se lit dans les événements que le kit écrit,
  jamais dans l'acteur qu'un appelant CLI choisit (`--actor`). Une question présentée à une session encore ouverte
  n'est pas relistée. Présentée à une session terminée sans qu'aucune réponse de l'orchestrateur ne soit enregistrée,
  elle est représentée **une fois** à une nouvelle session (au plus 2 présentations) ; au-delà, le silence est une
  escalade et la question reste à l'humain.
- **Pas de boucle** : au plus 2 reprises (geste `resume`) de l'orchestrateur par tâche depuis la dernière réponse
  humaine ; au-delà, la question reste à l'humain. Une réponse de l'orchestrateur ne remet à zéro ni le compteur de
  tentatives de la récolte, ni les cycles du relecteur et du merger : seule une réponse humaine le fait.
- **Identité** : la vraie identité de la session est lue dans `claude agents --json` après le lancement (#966), puis
  inscrite au journal d'autorité en rôle `orchestrator`, **bornée au canal `task answer`** et **datée** (lancement +
  30 minutes). Sa fin (terminée, arrêtée, délai dépassé) est aussi inscrite au journal : son identifiant ne vaut plus.
  Identité introuvable ou inscription refusée : la session est arrêtée (`claude stop`), la tentative notée au ledger
  (`orchestrator.session_launch_failed`) et comptée au disjoncteur. Un arrêt non confirmé compte au WIP et se
  retente à chaque tick.
- **Gardes de `task answer`** : une réponse d'origine `orchestrator` est refusée, avant le mandat (le journal ne dit
  jamais « pris » d'un geste refusé), pour une question réservée à l'humain, pour la réponse `abandonner` (qui
  annule la tâche), au-delà du plafond de reprises, depuis un worktree de tâche, l'un de ses sous-dossiers ou le
  dossier des worktrees, quand un identifiant présenté
  (`GRIMOIRE_SESSION_ID`, `CLAUDE_CODE_SESSION_ID`) a tenu le claim de la tâche ou l'a relue, sur une tâche que le tick
  n'a pas lancée, et pour une question que le tick n'a pas présentée à **cette** session. Le mandat exige ensuite une
  session inscrite orchestrateur, non échue et non terminée, qui n'est celle d'aucun worker ni relecteur, et un geste
  (`answer` ou `resume`) et un type de tâche couverts. Une inscription illisible refuse. Chaque réponse acceptée est
  inscrite au journal d'autorité (geste, mandat, provenance) et au ledger (`task.human_answered`, `origin:
  orchestrator`, `mandate_id`, `provenance`, `gesture`).
- **Jamais** : la session inscrite ne peut ni accepter, ni fusionner, ni approuver un check, ni libérer la file, ni
  lever une pause (`orchestrate resume`), même si le mandat couvre ces gestes : ces commandes n'ouvrent pas le canal
  `task answer`. Elle est lancée en `--restricted` : les réglages utilisateur, projet et local sont ignorés, donc
  leurs `permissions.allow` ne s'ajoutent pas et `bypassPermissions` est refusé. S'y ajoutent `--strict-mcp-config`
  (aucun serveur MCP), `--tools Read,Bash` (aucun autre outil), `--permission-mode dontAsk`, imposé quelle que soit
  la politique, et une liste blanche `--allowed-tools` : `Read`, `grimoire task show|list|questions` et
  `grimoire task answer`. Tout autre appel est refusé sans demander. Contrepartie assumée : les hooks des réglages
  utilisateur et projet ne tournent pas dans cette session, dont les seuls gestes passent par `task answer`, gardé
  dans le code du kit.
- **Fin** : une session absente de `claude agents`, ou qui a rendu son tour, est terminée au tick suivant. Une
  session encore au travail après 30 minutes est arrêtée. Les questions qu'elle a laissées ouvertes remontent dans
  l'attention du tick. Une lecture de `claude agents` en échec ne termine rien et ne lance rien.
- **Limites** :
  - la session est un LLM : elle peut trancher faux *dans* le périmètre des critères. Tout est journalisé avec sa
    provenance, et l'humain garde la révocation du mandat (`grimoire autonomy mandate revoke`) ;
  - l'identité de session n'est pas un secret, comme pour le relecteur : un worker peut lire celle de l'orchestrateur
    dans `claude agents` et la présenter. Il est refusé depuis un worktree de tâche ou l'un de ses sous-dossiers,
    s'il présente aussi son identifiant, sur toute question non présentée à cette session, et après la fin ou
    l'échéance de l'inscription. Reste ouvert : sorti de tout worktree (`cd /`, `--project-root` vers la racine),
    avec le seul identifiant volé et pendant la vie de la session, toute question présentée à cette session, **y
    compris la sienne**. Seule une preuve de l'appelant par le hook de l'hôte le fermerait ;
  - elle tourne sous le même utilisateur du système : la liste blanche la borne côté hôte, pas côté système ;
  - entre son lancement et son inscription (quelques secondes), ses réponses sont refusées : la consigne lui dit de
    réessayer une fois ;
  - une réponse « reprendre » rend la tâche `ready` : le tick relance un worker, comme après une réponse humaine.

### Ce que le claim rappelle

`grimoire task recall <id>` (#141) assemble ce qu'une tâche et ses voisines ont
déjà traversé : son propre historique (tentatives précédentes bloquées ou
échouées), ses tâches voisines — liées par `task link`, de la même mission, ou
au titre proche — avec la cause de leur arrêt même si elles ont depuis été
rouvertes, et ce que la mémoire du projet a consolidé sur des sujets voisins
quand un backend mémoire est configuré (`project-context.yaml`). Sans lui, le
rappel reste utile depuis le seul Mission Ledger. Le texte rendu est borné en
tokens : c'est un rappel, pas un rapport.

```text
[Grimoire — rappel de tâche] GAO-migrer-le-se-002 :
Tâches voisines :
  - GAO-migrer-le-se-001 (même mission, failed)
      cause : connexion refusée par la base cible : pool épuisé
```

Le même rappel est injecté par le hook `SessionStart`, entre la persona
d'entrée et la directive du standard, **seulement pour une tâche réclamée**
(`task.claim` posé — une tâche `proposed` ou `ready` ne rappelle rien) ; et par
l'outil MCP `task_recall`, qui résout la tâche active de la même manière que
`task_context` quand aucun identifiant n'est donné. À la clôture ou au
blocage d'une tâche, `TaskService` consolide ce qui a été appris dans la
mémoire du projet (`decisions` à la clôture, `failures` au blocage) — jamais
sur un mouvement ordinaire.

### Quelle tâche la session porte

Les hooks (`SessionStart`, `UserPromptSubmit`, `Stop`) et `grimoire standard
activation-context` résolvent la tâche courante dans cet ordre :

1. `GRIMOIRE_TASK_ID` — un opérateur dit de quelle tâche la session parle ;
2. le **claim actif du Mission Ledger** : l'unique tâche `claimed` ou `running`,
   restreinte aux claims de `GRIMOIRE_ACTOR` quand cette variable est posée ;
3. l'unique carte `in_progress` du board (projet sans ledger) ;
4. `bootstrap`.

Deux claims simultanés (ou deux cartes `in_progress`) sont ambigus : le niveau
est sauté plutôt que deviné, et `GRIMOIRE_TASK_ID` tranche. `task_context` sans
argument, côté MCP, rend la tâche résolue et la règle qui l'a choisie.

Neuf états côté ledger se projettent sur les huit colonnes du standard. Les
fusions sont décidées et testées : `claimed` et `running` deviennent
`in_progress`, `needs_verification` devient `review`, `failed` devient `blocked`
(avec un motif), `closed` devient `accepted`, `cancelled` devient `archived`.

---

### Boîte à idées

`grimoire idea add "<texte>"` garde une idée sans la trier (500 caractères au plus) dans le
journal append-only `_grimoire-runtime-output/ledger/ideas.jsonl` ; `idea list [--json]`
les rend dans l'ordre, `idea drop <id>` en écarte une, `idea promote <id>` crée les tâches
non critiques de l'intake déterministe (comme `task add --intake --create`) et marque
l'idée `promoted` avec leurs ids ; une seconde promotion est refusée. L'outil MCP `idea_add`
et le bouton « Garder pour plus tard » du cockpit écrivent le même journal.
