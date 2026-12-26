# La vue de travail — coque, contrats, lots

Squelette de la refonte décrite par
[`web/DESIGN-SPEC-workspace-2026-09.md`](../DESIGN-SPEC-workspace-2026-09.md).
Ce dossier contient **la coque et rien d'autre**. Depuis P31, la coque tient
**six espaces** — Assistant, À traiter, Travail, Projets, la mémoire (son nom n'est
écrit que dans `glossary.js`, `FOURTH_SPACE`) et Réglages. Les identifiants d'espace
(`flotte`, `savoir`, `configuration`) et les liens n'ont pas changé, seuls les noms. Chaque espace a une ou
plusieurs **rubriques**, et chaque rubrique monte un module de `spaces/` :

| Espace | Rubriques → module |
|---|---|
| Assistant (⌘1, accueil) | Assistant → `assistant.js` (voir « L'assistant » plus bas) |
| À traiter (⌘2) | À traiter → `a-traiter.js` |
| Travail (⌘3) | Tâches → `executer.js` |
| Projets (⌘4) | Vue d'ensemble → `piloter.js` (table avec « Tous les projets », fiche sur un projet), En direct → `fils.js`, Gérer les projets → `registre.js` |
| Mémoire (⌘5) | Recherche → `memoire.js`, Santé → `sante.js`, Rappel, Carte 3D, Journal → `observer.js` |
| Réglages (⌘6) | Modèles (rubrique d'arrivée), Dépenses, Apparence (rendue par la coque) ; puis le groupe « Avancé » : Agents, Fichiers, Parcours, Outils reliés, Fournisseurs, Autonomie, En test |

**Le groupe « Avancé »** est replié par défaut et retient son état dans le navigateur
(`grimoire.workspace.advanced-open`). Un lien direct vers l'une de ses rubriques
l'ouvre et garde son onglet.

**« Afficher les détails techniques »** (Réglages › Apparence, éteint par défaut,
`grimoire.workspace.technical-details`) montre les commandes équivalentes, les
numéros de tâche et la barre du bas. Une commande qui est le seul moyen d'avancer
reste affichée, annoncée par « Dans un terminal, tape : » (`toType` de `shell.js`).
La logique pure de la navigation est dans `nav_logic.js`.

**Une seule portée** : « Tous les projets » ou un projet, choisie par la puce en
haut (`#project-chip`, palette réduite aux projets, sans plafond). Plus de zoom
Flotte/Projet par espace. **L'URL dit tout** : `?project=<slug>` ou
`?scope=all`, puis `#<espace>[/<rubrique>][?<élément>]` — par exemple
`?project=grimoire-forge#travail?task=GAO-12`. Les anciens `#piloter`,
`#executer`… mènent à la rubrique qui les remplace. **Le projet est celui de
l'onglet** (lot 4) : le choix est retenu dans `sessionStorage` et chaque
requête porte `?project=` ; deux onglets sur deux projets ne se déplacent
plus l'un l'autre, et la conversation de l'assistant suit l'onglet. La sélection
globale du serveur ne sert plus qu'à ouvrir un onglet neuf ou un lien ancien
sans paramètre. Un projet absent du registre, ou dont le dossier a disparu,
reste en **lecture seule** : un bandeau le dit en tête, avec la commande qui
le réenrôle.

Décisions et alternatives écartées :
[`docs/adr-006-vue-de-travail.md`](../../docs/adr-006-vue-de-travail.md).

## Lancer

La coque se sert elle-même : elle a besoin de l'API locale.

```sh
# Atelier — un projet
grimoire serve --project-root /chemin/du/projet --port 4173 --no-open
# puis ouvrir http://127.0.0.1:4173/workspace/index.html

# Cockpit — une flotte
grimoire cockpit serve --port 8420
# puis http://127.0.0.1:8420/workspace/index.html?project=<slug>
```

Ouvrir `index.html` en `file://` ne marche pas et ne doit pas marcher : sans
API, il n'y a pas de projet, et la coque affiche l'état vide qui le dit.

## Tester

```sh
pytest tests/unit/test_workspace_api.py \
       tests/unit/test_workspace_routes.py \
       tests/unit/test_workspace_tokens.py \
       tests/unit/test_workspace_glossary.py \
       tests/unit/test_workspace_language.py \
       tests/unit/test_source_assist.py

# Harnais navigateur (facultatif — se skippe proprement sans Playwright)
pip install playwright && playwright install chromium
pytest tests/e2e
```

Les tests unitaires initialisent un vrai projet (`grimoire init` +
`grimoire standard init --profile governed`) : il n'y a aucune donnée de
démonstration dans cette suite, et il ne doit jamais y en avoir.

## Fichiers

| Fichier | Rôle | Propriétaire |
|---|---|---|
| `index.html` | La coque : barre d'application, rail, panneaux, dock, barre d'état, palette | lot 1 |
| `tokens.css` | **La seule source de couleur.** Sombre et clair, densités, géométrie | lot 1 |
| `shell.css` | Grille de la coque, trois états de panneau, primitives (`.btn`, `.chip`, `.seg`, `.kbd`, `.tab`, `.dot`, `.tree`, `.empty`) | lot 1 |
| `shell.js` | Cinq espaces et leurs rubriques, portée, liens profonds, bandeau de lecture seule, panneaux, dock, palette, raccourcis, thème, densité, plein écran | lot 1, P31 |
| `keys.js` | Les raccourcis dits avec les touches du clavier : « ⌘K » sur un Mac, « Ctrl K » ailleurs | — |
| `live.js` | Le pouls : une boucle de sondage pour toute la coque, suspendue onglet masqué ; les mots du temps relatif, de la durée et du coût (trois états) | UI-3 |
| `fonts/` | Instrument Sans (variable) et Geist Mono en woff2, licences OFL | lot 1, P62 |
| `glossary.js` | Chargement du glossaire et pile d'infobulles épinglables ; nom du 4e espace (`FOURTH_SPACE`) | lot 2, P31 |
| `api.js` | **Le seul module qui appelle `fetch`.** Cible le bon projet sur les deux hôtes | figé par le squelette |
| `spaces/a-traiter.js` | Accueil : ce qui attend une décision, groupé par urgence (`/api/workspace/attention`) ; une ligne par élément (projet, raison, ancienneté, action en ligne qui ouvre l'écran de décision, sélection posée), détail dans l'inspecteur, états vide / erreur partielle / lecture seule, clavier j / k / Entrée | P31, P32 |
| `spaces/demarrer.js` | À traiter › Démarrer (`#a-traiter?view=demarrer`) : le premier lancement : lecture seule à l'ouverture, puis « Lancer » (P45) exécute le plan par les actions typées de P40 (`POST setup/launch`), étape par étape — Réessayer, Sauter, Revenir en arrière, reprise après rechargement. Prend d'office la place de l'accueil quand `/api/health` dit le projet non initialisé. État S0 à S3 avec sa source, détection de la machine, profils mémoire (les impossibles grisés avec leur raison), plan et commandes à copier (`/api/workspace/setup/guide`) ; aucune écriture | P36 |
| `setup-state.js` | Module pur partagé par le guide et la vitrine : classe le projet servi (S0 pas initialisé, S1 initialisation en échec, S2 mémoire non liée, S3 prêt, sinon « inconnu » avec sa raison) d'après `/api/status`, `/api/health`, `/api/setup/run` et `/api/memory/status` sans sonde ; `servedByCockpit()` : sans le marqueur du cockpit, aucune requête | P36 |
| `spaces/a-traiter-since.js` | À traiter › « Depuis ta dernière visite » : livré, refusé, laissé en attente depuis la dernière visite (`/api/workspace/attention/since`), chaque ligne liée à sa tâche ; la visite est gardée par le navigateur (`visit:<portée>`), avancée seulement quand le résumé a été refermé ou quitté | P53 |
| `spaces/debloquer.js` | « Donne ce qui manque » : la réponse part en consigne, puis la tâche repart ; partagé par À traiter et la fiche (`executer.js`) | |
| `spaces/piloter.js` | Flotte et projet, KPI, « À traiter », agents (clause d'emploi, outils, contexte, skills, usage — #374) | lot 4 |
| `spaces/concevoir.js` | Toile, zoom, éditeur de graphe, bibliothèque, inspecteur de nœud | lot 3 |
| `spaces/executer.js` | Board gouverné, portes, carte de tâche, timeline | lot 4 |
| `spaces/task-create.js` | Travail › « Nouvelle tâche » : titre, critères d'acceptation, description, envoyés à `TaskService.add` (`POST /api/workspace/tasks/add`) ; désactivé avec sa raison hors du projet servi | P35 |
| `spaces/depenses.js` | Réglages › Dépenses : jetons du jour (jour UTC), qui consomme, limite par jour, arrêt des lancements ; logique pure dans `depenses_logic.js` | — |
| `spaces/registre.js` | Projets › Gérer les projets : entretien du registre du cockpit (ajouter, scanner un dossier, retirer, purger les entrées mortes), chaque retrait par un aperçu puis une confirmation dans la page ; le dossier d'un projet n'est jamais touché | P35 |
| `spaces/observer.js` | Runtime : KPI, coût, latence, spans, traces | lot 4 |
| `spaces/memoire.js` | La recherche d'abord : filtres type, source, projet, date ; détail de l'entrée à droite | P24 |
| `spaces/memoire-gestes.js` | Correction directe d'une entrée dans son panneau de détail : Corriger (étiquettes, source, fusion, retrait), Marquer remplacée…, historique avec Annuler… ; chaque geste par un aperçu avant/après puis son application (`POST /api/memory`, `action: gesture`) | P34 |
| `spaces/sante.js` | Mémoire › Santé : critères de santé de la mémoire (en échec, réussis, inconnus, chacun avec sa mesure) et file d'hygiène, chaque geste par un aperçu puis sa commande à copier (`/api/workspace/memory/quality`) | P25 |
| `spaces/donnees.js` | Projets › Données : les services mémoire de la machine (état parmi huit, version, conteneur, Compose propriétaire, politique de redémarrage), lien vers la console native et « Copier la commande » — rien ne démarre ; matrice « Qui partage quoi » et ce que voit le cockpit (`/api/workspace/data/machine`), importé au clic seulement | P26 |
| `spaces/source.js` | Fichiers par étage, éditeur, diff, override, provenance | lot 5 |
| `spaces/source-editor.js` | IntelliSense de l'éditeur Source (issue 280) : colorisation par recouvrement, gouttière de diagnostics, complétion, infobulle du glossaire au survol ; suggestions par modèle local derrière (issue 280, voie 2) : barre « Suggérer », panneau d'aperçu, lien « Expliquer » sur un diagnostic | lot 5 |

## Le contrat d'un espace

Un module d'espace exporte une seule fonction :

```js
export async function mount(root, ctx) { /* … */ }
```

`root` est l'élément `#canvas`, vidé avant chaque montage. `ctx` est figé par
ce squelette — un lot qui a besoin d'autre chose le demande, il ne se sert pas
directement dans le DOM de la coque :

| Champ | Ce que c'est |
|---|---|
| `ctx.api` | Le client de `api.js`, déjà ciblé sur le bon projet |
| `ctx.host` | `{ kind: 'atelier' \| 'cockpit', project, readOnly, status }` |
| `ctx.scope` | `{ all, project, name, set(slug \| null, cible?) }` — la portée de la coque ; `name` est le nom du projet (jamais le slug) ; `set` change la portée partout (rechargement) |
| `ctx.setItem` | `(params)` — la sélection entre dans l'URL (lien profond) sans remonter la rubrique |
| `ctx.glossary` | Le glossaire chargé : `get`, `open`, `size`, `missingTerms` |
| `ctx.explorer` | L'élément du panneau gauche — l'espace le remplit |
| `ctx.inspector` | L'élément du panneau de détail à droite — idem. Hors atelier (P62) le panneau n'est affiché que si l'espace y a posé du contenu : une phrase `p.lbl` seule ou un squelette ne comptent pas |
| `ctx.docbar` | `setBreadcrumb`, `setZoom`, `setViews`, `setValidation` — le fil d'Ariane ne reçoit que ce qui suit portée, espace et rubrique, que la coque pose |
| `ctx.dock` | `log(onglet, …lignes)`, `clear`, `setTab`, `echo(commande)` |
| `ctx.empty` | `(titre, phrase, commande, action?)` → le bloc d'état vide unique ; `action` est `{ label, run }` (un bouton qui fait, pas une commande à recopier) ; sans `action`, une commande que la Console du dock sait exécuter (liste blanche, sans argument) reçoit un bouton « Lancer dans la Console » |
| `ctx.loading` | `(libellé, lignes?)` → `[squelette, texte pour lecteurs d'écran]` à poser dans une zone qui attend ses données (jamais un « Chargement… » nu) ; la coque en pose un sur la toile à chaque changement d'espace et le retire dès que l'espace y écrit du contenu |
| `ctx.openPanel` | `(id, { detail? })` → ouvre un panneau latéral (`explorer`, `inspector`, `evidence`) : épinglé au bureau, en tiroir sous 900 px ; `detail: true` (montrer l'élément choisi) n'agit que sous 900 px et pas quand le détail est déjà posé sous la liste (P59) |
| `ctx.signal` | Un `AbortSignal` annulé quand l'espace est démonté. Après, `dock`, `docbar`, `setItem`, `openPanel` et `rail` n'ont plus d'effet (P06) : une réponse en retard ne fuit pas sur l'espace suivant ; ce qui reste dans le DOM du module se garde en testant `ctx.signal.aborted` après chaque `await` |
| `ctx.goto` | `goto(id, params?)` — naviguer vers un espace, une rubrique ou un ancien identifiant (`'source'`) ; `params` est vu au montage qui suit (ex. `goto('source', { file })` depuis ⌘K) et écrit dans le hash (lien profond) |
| `ctx.params` | Ce que l'appelant de `goto()` a demandé pour CE montage — `{}` la plupart du temps |
| `ctx.live` | `{ on(handler) }` — appelé quand le pouls annonce un changement du ledger ou des sessions (`live.js`) ; l'espace relit SES données, sans rien jeter de ce que l'utilisateur écrit ; remis à zéro par la coque à chaque changement d'espace |
| `ctx.rail` | `{ on(id, handler), reason(id, phrase) }` — enregistre ce que fait un rail sans panneau dédié (ex. « 2 », bibliothèque de Concevoir) tant que cet espace reste monté ; le bouton n'est visible que dans un espace qui l'enregistre, et `reason` le désactive en disant pourquoi (`''` le réactive) ; remis à zéro par la coque à chaque changement d'espace |

Deux règles opposables :

1. **Aucun module d'espace n'appelle `fetch`.** Il passe par `ctx.api`. Une
   route qui manque s'ajoute dans `api.js` et dans
   `src/grimoire/tools/workspace_routes.py`, jamais en dur.
2. **Aucun module d'espace n'écrit une couleur.** Il utilise les tokens et les
   primitives de `shell.css`. `tests/unit/test_workspace_tokens.py` refuse tout
   littéral de couleur ailleurs que dans `tokens.css`.

## Petits écrans, thème, accessibilité

- **Sous 900 px** (`@media (max-width: 900px)` dans `shell.css`, `matchMedia`
  identique dans `shell.js` : les deux seuils sont gardés par
  `tests/unit/test_workspace_responsive.py`) la coque tient en une colonne. Le
  rail devient une barre basse, explorateur, inspecteur et preuves sont des
  **tiroirs** en surimpression (un seul à la fois, fermés à l'arrivée, jamais
  mémorisés : un tiroir ouvert sur mobile ne rouvre pas, épinglé, sur le bureau).
  Le bouton du rail ouvre, le focus entre dans le tiroir, Échap, son bouton
  « Fermer » ou un appui sur le voile le referment et rendent le focus au rail.
  La barre de document passe à la ligne ; les onglets des espaces défilent.
- **Conteneurs (P59)** : ce seuil ne décide que de la coque. La mise en page des
  panneaux suit la place qu'ils ont : `#middle` et `#canvas` sont des
  conteneurs de requête, les espaces écrivent `@container canvas (max-width: …)`
  et jamais `@media (max-width: …)` (`tests/unit/test_workspace_overlays.py`).
  Entre 600 et 1180 px de `#middle`, hors atelier, le détail se pose sous la
  liste, sur toute la largeur.
- **Mesure** : `scrollWidth` du document ne prouve rien ici (`#shell` est en
  `overflow: hidden`, il vaut `innerWidth` même quand le centre est écrasé à
  0 px). `tests/e2e/test_workspace_responsive_a11y.py` mesure la largeur du
  centre, le contenu de la toile et les bords des barres. Un espace qui ajoute
  une grille ou un tableau large la garde dans sa propre boîte défilante.
- **Thème** : trois états (`#st-theme`), `system` (suit `prefers-color-scheme` en
  direct), `light`, `dark` ; défaut `dark`, mémorisé par projet. `data-theme-pref`
  porte le choix, `data-theme` le thème résolu — tokens.css ne lit que lui.
- **Onglets** : `role="tablist"` / `tab` / `tabpanel`, un seul onglet dans l'ordre
  de tabulation, flèches gauche/droite (rebouclage), Début/Fin. Dock : la flèche
  active ; espaces : elle déplace le focus et Entrée active (monter un espace
  coûte des requêtes).
- **Chargement** : `ctx.loading(libellé, lignes, forme)` pose un squelette
  décoratif et un texte pour les lecteurs d'écran ; la coque en pose un sur la
  toile à chaque changement d'espace et le retire dès que l'espace y écrit du
  contenu. Le squelette a la forme de la liste qui vient (P60 : `board`,
  `table`, `results`, `kpi`, `inbox`, sinon `lines`) ; celle de la toile est
  déclarée par rubrique (`skeleton` dans `SPACES`).
- **Lignes de liste** : `listNav(conteneur, { rows, onActivate, onMove, mark,
  key })` branche j / k / Entrée sur une liste (P58), lus par la coque, donc
  jamais pendant une saisie ; `rowActions(actions)` pose les actions
  secondaires d'une ligne, révélées au survol et au focus, toutes dans un menu
  « … » (P56) ; `moreMenu()` est ce menu, partagé avec l'inspecteur de tâche, un
  `popover="auto"` (P55) : Échap, le clic à côté et le retour du focus au bouton
  sont ceux du navigateur. La palette et l'aide sont des `<dialog>` modaux, les
  infobulles des `popover="manual"`. Les zones de données
  (`#canvas`, `#explorer-body`, `#inspector-body`, `#evidence-body`) sont des
  régions `aria-live="polite"`.
- **« Annuler » (P57)** : `undoToast(message, { undo, undone })` suit un geste
  réversible, parti sans confirmation ; `undo()` rappelle la route inverse
  existante. Région `#toast` (`role="status"`), 10 s, en pause au survol et au
  focus ; `GrimoireWorkspace.toast.expire()` en déclenche la fin dans les tests.
  Un geste irréversible n'a pas de toast : il garde sa confirmation.
- **États vides** : un bouton qui fait (`ctx.empty(…, action)`), pas une commande
  à recopier. Sans `action`, une commande que la Console sait exécuter (liste
  blanche, sans argument) reçoit « Lancer dans la Console ». Un explorateur ou un
  inspecteur laissé muet par un espace reçoit une explication et un bouton.

## Actualisation sans rechargement (UI-3)

La coque se met à jour seule : `live.js` ouvre le flux `/api/workspace/stream`
(Server-Sent Events, P10) que le serveur nourrit dès que l'empreinte bouge — une
écriture dans le ledger, un journal de session ou une proposition arrive en moins
de 2 s (`tests/unit/tools/test_workspace_stream.py`). Sans `EventSource`, ou si
l'hôte ne sert pas le flux, elle sonde `/api/workspace/pulse` à l'intervalle que
**le serveur déclare** (`interval_seconds`). Dans les deux cas, quand l'empreinte
change, elle appelle les espaces inscrits par `ctx.live.on`. Quatre règles,
gardées par `tests/e2e/test_workspace_live_pilot.py` (sondage) et
`tests/e2e/test_workspace_live_stream.py` (flux) :

1. **Un onglet masqué ne fait aucune requête** (`visibilitychange` : flux fermé,
   requête en cours annulée, minuteur coupé) ; revenu visible, le flux se rouvre
   (ou un sondage part) tout de suite.
2. **Sans changement, rien n'est relu** : le pouls répond `changed: false` et le
   DOM de l'espace n'est pas touché.
3. **Rien n'est jeté sous les doigts** : une réponse en cours de saisie (champ actif,
   ou texte déjà écrit) retarde l'actualisation de l'espace ; le défilement du
   board et la carte au clavier sont conservés.
4. **Un coût inconnu se lit « inconnu »**, une borne basse « ≥ X USD », jamais
   « 0 » (`costText`) ; une durée incalculable « inconnue ». Le coût d'une carte est
   celui des tentatives de dispatch ; celui de la session hôte n'est mesuré nulle part.

Le compteur de l'onglet « À traiter » (`#decisions-count`, plus de pastille séparée) est le
`count` de `/api/workspace/attention` dans la portée courante (hors « résolu automatiquement »),
caché à zéro, relu au premier pouls et quand l'empreinte du pouls change. Il égale la somme des
tuiles de l'espace. La barre d'état dit « mis à jour il y a Xs », ou
« actualisation suspendue » (onglet masqué), ou « API injoignable depuis Xs ».

## Citer un concept

Un terme se cite avec `data-term="<id>"`, jamais avec une définition en dur :

```html
<span data-term="porte-de-preuve">porte</span>
```

L'identifiant vient de [`framework/glossary.yaml`](../../framework/glossary.yaml).
`tests/unit/test_workspace_glossary.py` échoue si un `data-term` n'a pas
d'entrée, et le harnais navigateur refait le contrôle sur le DOM rendu, donc y
compris pour les termes posés à l'exécution. Le remède d'un échec est toujours
d'écrire l'entrée, jamais de retirer la citation.

## Les routes

Tout ce que la vue de travail ajoute vit sous `/api/workspace/`. Les lectures
sont servies par **les deux hôtes**. Depuis le lot 4, une lecture nomme elle
aussi son projet : `?project=<slug>` est résolu par le registre, un slug
inconnu est un 404, et sans paramètre le cockpit garde son repli historique
(sélection courante, sinon projet primaire). Les écritures visent le projet
désigné par `?project=` : l'atelier l'ignore (il n'en sert qu'un), le cockpit
le résout dans son registre — tout projet ENRÔLÉ est inscriptible, pas
seulement celui qu'il a ouvert (lot 1, 2026-11-07). Depuis le lot 5
(2026-11-12), fichier, override, commande et mutations mémoire acceptent ce
projet sans confirmation nommée : tout projet enrôlé se pilote comme le projet
d'ouverture. Les écritures d'AUTORITÉ — mandat, pilote automatique,
fournisseurs — nomment en plus leur projet dans le corps (lot 3, voir plus bas).

### Lectures — atelier et cockpit

| Route | Rend |
|---|---|
| `GET /api/workspace/glossary` | `{schema, source, count, entries[]}` — `entries[]` : `{id, nom, definition, raccourci, termes[], doc}` |
| `GET /api/workspace/tasks?mission=&status=` | `{columns[8], states[9], ledger, count, tasks[], note?}` — chaque carte porte `session` (vivacité K5, `updated_at` = dernier signe de vie, `duration_s` du premier au dernier signe, `cost` de session) et `cost` (dispatch : `{usd, status exact\|lower_bound\|unknown, unpriced_calls, calls, scope}`, `usd: null` quand rien n'est chiffré, jamais `0`) |
| `GET /api/workspace/pulse?since=&scope=` | Le pouls (UI-3) : `{fingerprint, changed, interval_seconds, scope, decisions?}`. L'empreinte est calculée par `stat` seulement ; avec `since` identique, `changed: false` et aucun détail ; sinon `decisions: {pending, oldest_at, projects[], unreadable?}` (la lecture de `grimoire status`). `scope=portfolio` agrège le registre du cockpit. `interval_seconds` : `GRIMOIRE_PULSE_SECONDS`, borné à 1..300, défaut 5 |
| `GET /api/workspace/stream?since=&scope=` | Le même pouls en flux `text/event-stream` (P10) : un événement `pulse` (charge utile de `pulse`, `id` = empreinte) tout de suite, puis à chaque changement d'empreinte (recalculée toutes les 0,5 s, ledger, baux, journaux de session et propositions), et un battement `changed: false` par `interval_seconds` sans changement. Pas une entrée de `GET_ROUTES` : l'hôte recopie le générateur `workspace_stream()` |
| `GET /api/workspace/tasks/<id>` | La tâche + `board` + `next_moves_require: {colonne: [preuves]}` |
| `GET /api/workspace/tasks/<id>/trace` | `{task_id, task, sources{ledger,hooks,runtime,evidence}, entries[], causes[]}` |
| `GET /api/workspace/files?tier=` | `{projectRoot, tiers[]}` — `tiers[]` : `{id, term, label, note, roots[], editable, exists, truncated, count, files[]}` |
| `GET /api/workspace/file?path=` | Le fichier + `{tier, size, digest, shipped_by_kit, kit_version, editable, override_path?, overridden?, text, truncated, binary}` |
| `GET /api/workspace/file/diff?path=` | `{path, against, comparable, identical, unified, added, removed}` ou `{comparable: false, reason}` |
| `GET /api/workspace/upgrade/changes` | P44 : ce qu'une mise à jour écrirait, comparé au disque sans rien écrire : `{categories[], total, unchanged}` — `categories[]` : `{id, label, files[]}`, `files[]` : `{path, status nouveau\|modifie, label, added, removed}` |
| `GET /api/workspace/upgrade/diff?path=` | P44 : `{path, status, label, added, removed, unified, truncated}` ; 400 pour un chemin que la mise à jour ne toucherait pas |
| `GET /api/workspace/file/usage?path=` | `{path, projections[], loaded_by: {entries[], truncated}}` — inspecteur, onglet Utilisé par |
| `GET /api/workspace/file/history?path=` | `{path, is_repo, commits[]}` — inspecteur, onglet Historique ; `is_repo: false` hors dépôt git |
| `GET /api/workspace/commands` | Le catalogue des sous-commandes que la Console accepte |
| `GET /api/workspace/doctor` | `{ok, code, timed_out, command, lines[], stderr}` |
| `GET /api/workspace/language?path=&text=&line=&col=` | IntelliSense de Source (issue 280) : `{path, tokens[], diagnostics[], completions[]?}` — `tokens[]` : `{line, start, end, kind, glossaryId?}` ; `diagnostics[]` : `{line, start, end, severity, family, message}` ; `completions[]` (seulement si `line`/`col` fournis) : `{label, kind, insertText, detail}`. `text` porte le brouillon en cours d'édition — omis, la lecture vient du disque comme `file` |
| `GET /api/workspace/agents` | `{agents[], skills[], entry_point}` — `agents[]` : `{name, description, definition_ref, tools[], tools_origin, affinity, entry_point, max_turns, skills[], context[], layer, use_when, dont_use_when, tool_boundary, usage: {choices, last_chosen_at}}` ; `skills[]` : le catalogue disponible pour l'assignation (#374) |
| `GET /api/workspace/assist` | Suggestions par modèle local (issue 280, voie 2), lecture sans coût — jamais d'appel au modèle : `{enabled, model, available, reason}`. `enabled: false` = opt-in absent (`source.assist.model` vide) ; `available: false` avec `enabled: true` = Ollama indisponible ou modèle absent de `ollama list` |
| `GET /api/workspace/evidence` | Panneau « Preuves » du rail, possédé par la coque (issue #534) : `{enrolled, profile?, tasks[], count?, note?}` — `enrolled: false` = pas de `grimoire standard init` (`note` nomme la commande) ; `tasks[]` : `{task_id, title, status, gates: {ok, missing[], checks[]}, pack_path, pack_exists}`, la même lecture que `grimoire standard verify`/`grimoire_standard_gate`, jamais une relecture parallèle des fichiers |

### Écritures — atelier et cockpit, projet nommé par `?project=`

| Route | Corps | Rend |
|---|---|---|
| `POST /api/workspace/tasks/<id>/claim` | `{actor?, host?}` | La tâche déplacée, ou `{blocked: true, refusals[]}` |
| `POST /api/workspace/tasks/<id>/move` | `{to, reason?, actor?}` | idem |
| `POST /api/workspace/tasks/<id>/block` | `{reason, actor?}` | idem |
| `POST /api/workspace/tasks/<id>/close` | `{actor?}` | idem |
| `POST /api/workspace/file/override` | `{path}` | `{created, override_path, from?}` |
| `POST /api/workspace/file/write` | `{path, text}` | Le fichier relu |
| `POST /api/workspace/command` | `{argv[]}` | `{ok, command, argv, code, stdout, stderr, output, timed_out, duration_ms}` |
| `POST /api/workspace/agents/<nom>/skill` | `{skill, action: "assign"\|"remove"}` | `{agents[], skills[], entry_point}` (la vue rafraîchie) — écrit toujours dans `overrides`, jamais dans le kit ; skill inconnu refusé avec le message que `collect_agents` produit déjà (#374) |
| `POST /api/workspace/agents/<nom>/fields` | Un sous-ensemble de `{use_when, dont_use_when, tool_boundary, tools[], context[]}` | idem — `tools` validé contre les verbes connus, `context` contre l'existence sur disque |
| `POST /api/workspace/assist` | `{path, text, position: {line, col}, intent: "complete-clause"\|"draft-body"\|"explain-diagnostic", diagnostic?}` | `{available, model?, intent?, suggestion?, unknown?[], reason?}` — `available: false` est une réponse normale (opt-in absent, Ollama indisponible, délai dépassé à 10 s), jamais une exception ; `unknown[]` : `{text, kind, line, start, end}`, les identifiants cités par le modèle mais absents du paquet de langage. N'écrit jamais de fichier — l'insertion reste un geste de l'éditeur |

Un gate de preuve rouge **n'est pas une erreur** : il revient en 200 avec
`blocked: true` et la preuve manquante nommée. L'interface l'affiche ; elle ne
l'avale pas.

Codes : 400 refus explicable (commande hors liste blanche, état inconnu, skill
ou contexte d'agent introuvable, `project` du corps qui contredit `?project=`),
403 chemin hors projet ou étage non éditable, 404 tâche, agent, projet ou route
inconnue.

Depuis le lot 5 (2026-11-12), `file/write`, `file/override` et `command` ne
demandent plus de confirmation nommée : sur le cockpit, tout projet ENRÔLÉ se
pilote comme le projet d'ouverture, résolu par le slug de `?project=`. Un slug
absent de l'URL est un 403 « lecture seule » (rien ne dit où écrire), un slug
inconnu du registre un 404, et un `project` de corps qui contredit l'URL un 400.
Le journal de la garde d'écriture continue de noter le projet visé de chaque
écriture. Les mutations et gestes mémoire (`delete`, `gc`, `sync`, geste P02 sur
`/api/memory`) suivent la même règle : tout projet enrôlé, nommé par le
`project` du corps (400 s'il est inconnu) ; l'application d'un geste garde son
`confirm: true`.

Les écritures d'agents (`skill`, `fields`), les mouvements de tâche, les
blueprints et `/compile` ont suivi la même ouverture au lot 1 : tout projet
enrôlé est inscriptible, le slug venant de `?project=` et jamais d'un chemin.

### Écritures d'autorité — mandat, pilote, fournisseurs (lot 3)

Depuis un seul cockpit, le mandat, le pilote automatique et les fournisseurs de
**n'importe quel projet enrôlé** se pilotent par les mêmes routes qu'avant ;
seule la résolution change. Le projet visé est nommé **dans l'URL et dans le
corps** (`{"project": "<slug>", ...}`) :

| Route | Corps (en plus de `project`) |
|---|---|
| `POST /api/workspace/autonomy/mandate/grant` | `{gestures[], task_types[], max_sessions_per_day, until, control_key}` |
| `POST /api/workspace/autonomy/mandate/revoke` | `{reason?}` |
| `POST /api/workspace/autonomy/autopilot` | `{on: bool, control_key}` |
| `POST /api/workspace/providers` | `{action: enable\|disable, provider_id, control_key}` |
| `POST /api/workspace/providers/set-key` | `{provider_id, env_var, value, control_key}` |
| `POST /api/workspace/providers` (action `add-local`) | `{action: "add-local", models: [nom Ollama détecté], control_key}` |
| `POST /api/workspace/providers/direct-use` | `{usage, models: [{key, daily_cap_tokens?}], control_key}` — remplace la liste ordonnée d'un usage (« Modèles autorisés ») |

`GET /api/workspace/providers/direct-use` lit l'inventaire détecté, les autorisations et la décision de maintenant (aucune
requête hors de la machine) ; `POST /api/workspace/providers/direct-use/verify` (`{}`, sans clé de contrôle) est le geste « Vérifier maintenant » : lecture
locale seulement, aucune clé transmise, rien d'écrit. `POST /api/workspace/providers/direct-use/verify-remote`
(`{control_key, confirmed_endpoints}`) est la vérification des connexions : sous la clé de contrôle, elle seule envoie une
clé d'API à un point d'accès, et seulement à ceux que `remote_endpoints` liste ET que la page a renvoyés dans
`confirmed_endpoints` (la liste affichée, vide comprise ; absente ou différente = 400 « la liste a changé, relis-la »,
rien n'est envoyé), et teste la connexion des agents installés.

Le slug est résolu par le registre (`registered_root`) — jamais un chemin envoyé
par le client. Un `project` de corps qui ne désigne pas la racine de `?project=`
est refusé (400), y compris pour un appel direct à la route ; absent, il ne dit
rien (compatibilité des appels historiques). Une écriture d'autorité sans slug
d'URL vaut 400 (« projet non nommé ») et un slug inconnu, non enrôlé ou dont le
dossier a disparu vaut 404 — au lieu du 403 « lecture seule » générique des
autres écritures. La garde de la clé de contrôle reste **identique** sur tous les
projets : `control_key_path()`, la même clé lue dans le terminal, les mêmes
refus (403 sans clé valide). Le front nomme le projet cible avant le champ de la
clé (carte Fournisseurs, rubrique Mandat et pilote) ; en portée « Tous les projets », il invite à choisir un projet au lieu de
deviner la cible.

## Ce que la Console accepte

`POST /api/workspace/command` n'exécute que des sous-commandes `grimoire` de
lecture, sans shell, avec un délai maximal. La saisie est un vrai champ de la
coque, sous l'onglet Console du dock (P06) : `` ` `` y place le curseur, ↑ / ↓
rappellent les commandes lancées, Échap vide le champ puis rend le focus, Tab
sort du dock. Chaque entrée de la liste est une commande feuille de la CLI,
vérifiée par `tests/unit/test_workspace_console_commands.py`, qui vérifie aussi
chaque commande « équivalente » citée par les modules. La liste vit dans
`src/grimoire/tools/workspace_exec.py` (`ALLOWED`) — l'ouvrir davantage se fait
là, avec le test qui va avec. `init`, `up`, `migrate`, `serve`, `cockpit`,
`upgrade` et `ext` en sont **volontairement absents** : ils réécrivent l'arbre
du projet ou parlent au réseau, et un terminal dans un onglet n'est pas le bon
geste pour ça.

## Où sont les anciennes pages

Elles restent servies et fonctionnelles tant que les cinq lots ne sont pas
livrés. Le basculement et les suppressions sont décrits dans l'ADR, section
« Basculement ».

## L'assistant

L'accueil du cockpit : une mascotte et la conversation, de face, comme dans un appel. Rien ne démarre tant que la personne
n'a rien écrit ni dit ; la page le dit. Le serveur est décrit dans la section suivante ; la page ne fait que raconter son flux.

| Fichier de `assistant/` | Ce qu'il fait |
|---|---|
| `thread.js` | les événements du serveur deviennent un état ; aucun DOM |
| `phrases.js` | les mots de l'assistant : ce qu'il fait, ce qu'il demande, ce que ça a coûté ; aucun DOM |
| `risk.js` | ce qu'une commande peut faire de sérieux, en quelques phrases ; des règles fixes, sans modèle, qui préviennent et ne rassurent jamais : un programme inconnu est dit tel ; aucun DOM |
| `shell_line.js` | une ligne de commande découpée comme un shell la lirait, sans rien lancer : quels programmes, avec quels mots |
| `session.js` | une conversation par projet, la même à chaque visite ; le flux n'est ouvert que s'il sert ; hors de la page, une demande qui attend garde celui de la dernière quittée, sans jamais en ouvrir ; un message écrit pendant une réponse part à sa fin, ou revient dans le champ si elle est arrêtée |
| `mascot.js` | la goutte et son humeur, déduite de l'état ; ses mouvements sont dans `assistant.css` |
| `about.js` | « On parle de : … » : le document ouvert dans l'Atelier (un chantier, pour le serveur), qui part avec le message tant qu'on ne l'enlève pas |
| `call.js` | l'appel : ce que le fil apprend au mode conversation, et tout ce qui se dit à voix haute, une seule voix à la fois |
| `stage.js`, `asks.js`, `composer.js`, `who.js`, `history.js` | la scène, les demandes, la saisie et la barre d'appel, « Qui répond ? », « Notre échange » |

`spaces/assistant.js` les assemble et redessine tout à partir de l'état. Une réponse courte s'affiche en grand (`call`),
une longue se lit en colonne (`reading`). Preuves : `tests/js/assistant_*.test.mjs`, `tests/e2e/test_workspace_assistant.py` (faux `claude`, aucun modèle).

Trois règles protègent la personne, dans `asks.js`, `session.js` et `who.js` :

- **Un accord ne part pas par accident.** Une demande montre l'action exacte et ce qu'elle a de risqué, et prend le focus sur
  sa carte, jamais sur un bouton. Une carte qui arrive n'écoute pas pendant 0,7 s, un double clic ne compte qu'une fois, et
  l'accord reste grisé tant que la fin du détail n'est pas passée à l'écran. « Toujours autoriser » se tient à part et dit
  jusqu'où il va ; « Explique-moi d'abord » n'accorde rien. Une décision réservée à la personne se confirme.
- **Rien d'écrit ne se perd, rien ne part ailleurs.** Un message part au projet affiché, ou revient dans le champ avec la
  raison ; il ne devient jamais une consigne sans que la personne l'ait choisi.
- **Regarder ne lance rien.** La page lit ce que le serveur sait déjà (`chat/hosts?quick=1`) ; les assistants installés ne
  sont essayés qu'en ouvrant « Qui répond ? ».

### Ce qui mène à la page, et ce qu'elle retire autour d'elle

La mascotte permanente, le bouton de l'Atelier, la palette et les raccourcis ouvrent cette page : il n'y a pas d'autre
conversation dans le cockpit. La mascotte permanente reçoit de `session.js` ce qui se passe (`factsOf`), et seulement après une
première visite de la page : au démarrage, rien ne lit la conversation.

- Dans l'Atelier, un document où rien n'est écrit s'ouvre sur `spaces/atelier-accueil.js` : en parler avec l'assistant (la
  demande est préparée, l'envoi reste un geste de la personne), répondre aux questions du kit sans IA, ou voir le document
  vide. L'adresse garde ce choix (`phase`, `questions`) : recharger la page ne le défait pas.
- En vue « Tous les projets », la page demande d'abord de quel projet on parle ; « Projet : … », en haut, le rappelle et en
  change.
- Grimoire absent du projet (`/api/health`, `kit.scaffolded` faux) : une ligne le dit et mène au guide.
- Sur cette page seulement, la barre du bas ne garde que le thème, et « Pilote automatique » n'apparaît dans la barre du haut
  que si un mandat existe.
- Ce qui est écrit sans être envoyé reste, même la page rechargée, et ne passe jamais à un autre projet. En changer n'arrête
  pas la réponse du premier : son message en attente part à la fin, et la page dit s'il demande quelque chose.
- Le chantier de « On parle de » est celui du projet que l'Atelier affiche : il ne se prête pas à un autre.

### L'appel

« Parler » (Alt+Maj+V) remplace le champ par une barre d'appel : ce qui se passe, « Micro ouvert » tant qu'il l'est, et
« Raccrocher ». C'est le mode conversation de l'Atelier (`conversation.js`), avec la dictée du champ (`voice.js`) et
la lecture existante (`createPlayer`, dans `voice_outbox.js`) : pas d'autre module audio, pas de route en plus. L'option `call`
de `conversation_logic.js`, que seule cette page active, en change trois règles :

- **Ce qui est dicté part seul** après trois secondes, le temps de le lire. « Attends », ou une correction au clavier, le
  retient ; juste après, « Envoyer » et Entrée sont sourds un instant, et une touche tenue ne compte qu'une fois. Dans
  l'Atelier, l'envoi reste un geste de la personne.
- **Parler coupe la lecture**, comme « Couper ». Pas quand c'est la voix du navigateur qui lit : elle s'entendrait elle-même.
- **Un accord ne se donne jamais à la voix.** Une permission, une question ou la confiance dans le dossier ferme le micro et sa
  carte prend le focus. L'appel attend, et reprend quand un clic l'a tranchée.

Échap, la fenêtre quittée, une fenêtre ouverte par-dessus la page (« Notre échange », « Qui répond ? », ⌘K) ou un long silence
raccrochent ; ce qui était dans le champ y reste, et une transcription d'avant ne s'invite pas dans l'appel suivant. « Écouter », sous une réponse ou
sur une demande, la dit à voix haute, hors appel aussi, tant que le serveur s'en souvient : un cockpit redémarré a tout oublié.
Sans le vocal, « Parler » n'est pas là : « Voix », dans « Qui répond ? », dit pourquoi et comment l'activer. Preuves :
`tests/js/conversation_call.test.mjs`, `tests/js/voice_player.test.mjs`, `tests/e2e/test_workspace_assistant_appel.py` (faux
micro, transcription et synthèse remplacées, aucun moteur).

## La conversation côté serveur (ACP2)

Une conversation par projet avec l'agent de l'hôte, lancé par le serveur du cockpit en sous-processus
(`src/grimoire/tools/workspace_chat.py`). Claude Code répond directement par la commande `claude`, sans adaptateur à installer
(`src/grimoire/acp/claude_cli.py`) ; les autres hôtes parlent ACP. Ouvrir la page montre la conversation gardée sur le poste,
hors du projet (`src/grimoire/tools/chat_journal.py`) et ne lance aucun agent : c'est le message suivant qui reprend la
session, après la question de confiance si Claude Code ne connaît pas ce dossier (`src/grimoire/tools/folder_trust.py`).
Le flux arrive en SSE (`/api/workspace/chat/stream`), les messages partent en POST sous les gardes d'écriture. Un
message est un tour humain : la coque n'écrit rien, c'est l'agent qui agit, avec ses permissions. Une demande montre
l'action exacte (commande, texte modifié, paramètres), et chaque bouton dit ce qu'il accorde ; l'étendue d'un accord
durable se lit dans les mots de l'agent. Preuves : `tests/e2e/test_workspace_chat_acp2.py` (faux agent `tests/fixtures/acp/chat_agent.py`).
