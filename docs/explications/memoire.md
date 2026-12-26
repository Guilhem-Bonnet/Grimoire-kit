---
audience: utilisateur
---

# Système de mémoire

[README](https://github.com/Guilhem-Bonnet/Grimoire-kit)

Ce guide décrit l'architecture mémoire actuelle de Grimoire Kit. La source de vérité applicative n'est plus un script unique historique, mais le couple formé par `MemoryManager` et le backend configuré dans `project-context.yaml`.

Le système combine trois éléments complémentaires :

- un backend principal pour le stockage et la recherche des souvenirs
- une taxonomie de palais pour normaliser les métadonnées et les filtres
- un sidecar SQLite pour les faits temporels et les journaux d'agents
- une projection Neo4j optionnelle pour relier souvenirs, tags, faits et journaux
- une couche Redis optionnelle pour la mémoire chaude TTL, les leases et les flux transitoires

## Vue d'ensemble

```mermaid
flowchart TD
    CFG[project-context.yaml] --> MM[MemoryManager]
    CLI[grimoire memory CLI] --> MM
    MM --> TAX[Taxonomie palais]
    MM --> LOCAL[Backend local JSON]
    MM --> QDRANT[Backend Qdrant]
    MM --> WEAVIATE[Backend Weaviate]
    MM --> MEMP[Backend MemPalace]
    MM --> OLLAMA[Backend Ollama]
    MM --> SIDECAR[Sidecar SQLite]
    MM --> NEO4J[Projection Neo4j]
    MM --> REDIS[Redis hot memory]
    SIDECAR --> WAL[WAL JSONL]
    SIDECAR --> NEO4J
```

## Décisions structurantes

- L'entrée principale est `MemoryManager`, qui résout le backend, enrichit les métadonnées et expose une API unique.
- Le backend configuré reste la source de vérité pour les souvenirs textuels et la recherche.
- Le sidecar `MemorySidecar` ajoute des structures complémentaires sans remplacer le backend principal.
- La projection `Neo4jMemoryGraph` est un write-through optionnel. Elle ne bloque pas le backend principal si Neo4j est indisponible.
- La couche `RedisHotMemory` est optionnelle, TTL-bound et non autoritative. Elle sert aux états de session, aux leases et aux flux transitoires avant promotion explicite vers les stores durables.
- La taxonomie [wing, hall, room] normalise les filtres sur tous les backends qui passent par le manager.
- Le backend `mempalace` est une compatibilité expérimentale avec un stockage de type palais. Il n'embarque pas toute la stack MemPalace.

## Composants

| Composant | Rôle | Implémentation |
| --- | --- | --- |
| Configuration | Déclare le backend, les chemins et le modèle d'embedding | [core/config.py](../reference/api.md) |
| API unifiée | Charge le backend, enrichit les métadonnées, expose les opérations | [memory/manager.py](../reference/api.md) |
| Taxonomie palais | Normalise `wing`, `hall`, `room`, `palace_key` | [memory/taxonomy.py](../reference/api.md) |
| Sidecar structuré | Stocke faits temporels et journaux d'agents | [memory/sidecar.py](../reference/api.md) |
| Projection Neo4j | Synchronise souvenirs, tags, faits, journaux, code et tâches | [memory/neo4j_graph.py](../reference/api.md) |
| Mémoire chaude Redis | Stocke état transitoire TTL, leases et publications de session | [memory/hot.py](../reference/api.md) |
| Projections Agent OS | Alimente Neo4j depuis le code graph, MissionLedger et EvidenceService | [memory/projections.py](../reference/api.md) |
| CLI | Expose l'inspection et les opérations d'import/export | [cli/cmd_memory.py](../reference/cli/index.md) |

## Backends disponibles

| Backend | Usage | Dépendances optionnelles | Notes |
| --- | --- | --- | --- |
| `auto` | Résolution automatique | Selon la cible choisie | Sélectionne `weaviate-server` si `weaviate_url` est défini, sinon `ollama`, sinon `qdrant-server`, sinon `local` |
| `local` | Stockage JSON simple | Aucune | Écrit dans `_grimoire/_memory/{collection_prefix}.json` |
| `lexical` | Recherche lexicale sans vecteur | Aucune | sqlite FTS5 (BM25, accent-insensible) dans `_grimoire/_memory/memory-lexical.sqlite`. Zéro DB vectorielle, zéro service, zéro réseau |
| `qdrant-local` | Recherche sémantique locale | `grimoire-kit[qdrant]` | Utilise `qdrant-client` et fastembed |
| `qdrant-server` | Recherche sémantique via serveur Qdrant | `grimoire-kit[qdrant]` | Requiert `qdrant_url` |
| `weaviate-server` | Recherche sémantique via serveur Weaviate | `grimoire-kit[weaviate]` | Requiert `weaviate_url`; peut être couplé à Neo4j |
| `mempalace` | Backend palais expérimental | `grimoire-kit[mempalace]` | Repose sur ChromaDB et conserve les métadonnées `wing/hall/room` |
| `ollama` | Embeddings Ollama + stockage Qdrant | `grimoire-kit[qdrant,ollama]` | Utilise Ollama pour les vecteurs et Qdrant pour le stockage |

## Sans base de données vectorielle

Certains environnements (entreprises régulées, air-gapped) interdisent l'usage d'une base
de données vectorielle locale. Deux clés de `project-context.yaml` couvrent ce cas :

```yaml
memory:
  vector_database: false   # désactive toute DB vectorielle
  retrieval_mode: lexical  # hybrid | vector | lexical | none
```

Avec `vector_database: false`, `get_backend()` force le backend `lexical` et
court-circuite toute auto-détection réseau (aucune sonde Ollama ou Qdrant). La recherche
repose alors sur sqlite FTS5 (BM25, accent-insensible), un index dérivé reconstructible
stocké dans un unique fichier `.sqlite`.

Compromis : le mode lexical est purement textuel (BM25), sans similarité sémantique
(synonymes, paraphrase). La source de vérité reste le markdown ; un backend vectoriel
approuvé peut être réactivé plus tard sans migration de la source de vérité.

Pour peupler le store à partir de la connaissance déjà sur disque, depuis un
clone du dépôt du kit :

```bash
python framework/memory/mem0-bridge.py seed --no-vector
```

> Ce script n'est pas déployé dans un projet : le semis depuis le markdown n'a
> pas encore d'équivalent dans le CLI `grimoire memory`.

## Mise en place et diagnostic

Sans `--backend` explicite, `grimoire init` n'attache jamais un projet neuf à
un service détecté sur la machine (Weaviate, Qdrant, Ollama) : il écrit
`memory.backend: lexical` et se contente de *suggérer* le service trouvé dans
son rapport, avec la commande pour l'activer (issue #496 — un service de
dogfooding tournant sur l'hôte câblait silencieusement chaque nouveau projet
dessus, avec une collection partagée). Sur un backend partagé choisi
explicitement (`--backend weaviate-server`, `qdrant-local`, `qdrant-server`),
la collection est nommée d'après le projet (`collection_prefix`, dérivé de son
slug) plutôt qu'un nom générique partagé ; s'attacher à une collection déjà
peuplée exige `--memory-collection <nom>` explicite.

Dans tous les cas, `grimoire init` s'arrête aux couches de base : les clés de
graphe et de mémoire chaude restent commentées dans le template. `grimoire
memory up` comble cet écart, en calculant `layer_profile`/`retrieval_mode`
d'après ce que la machine sert réellement.

```bash
grimoire memory up                    # plan, rien n'est écrit
grimoire memory up --apply            # écrit le bloc memory:
grimoire memory up --profile vector   # vecteurs sans graphe
```

| Profil | Couvre |
| --- | --- |
| `lexical` | FTS5 BM25, aucune dépendance, aucun service |
| `vector` | backend vectoriel seul |
| `full` | vecteurs + graphe + code + tâches + mémoire chaude |

**On n'active que ce qui répond.** Écrire `memory_graph: neo4j` alors que Neo4j
est éteint produirait une config qui échoue silencieusement au runtime : un
service injoignable est signalé avec sa commande de démarrage, pas activé. La
commande distingue « service éteint » de « extra pip absent », parce que le
remède diffère.

La comparaison porte sur ce qui est écrit dans le fichier, pas sur les valeurs
par défaut de la configuration. Sans cela `neo4j_password_env` — qui vaut déjà
`GRIMOIRE_NEO4J_PASSWORD` par défaut — ne serait jamais écrit, et rien
n'indiquerait à l'opérateur quelle variable exporter. L'écriture préserve les
commentaires du YAML et est idempotente.

### Ce que `memory status` révèle

`grimoire memory status` ne sort jamais en erreur, même quand le backend ne peut
pas démarrer : un diagnostic qui meurt avec son sujet ne sert à rien. Il dit en
quelques lignes si la mémoire marche, combien de souvenirs elle garde et où.
`--details` ajoute le contrat des sept couches, calculé depuis la configuration,
et la raison d'une indisponibilité.

Le bloc `parity` compare trois compteurs :

| Compteur | Source |
| --- | --- |
| `store` | entrées du backend durable |
| `graph` | nœuds `GrimoireMemory` dans Neo4j |
| `vectors` | références `WeaviateObject` dans Neo4j |

Un écart signale un objet écrit d'un côté sans contrepartie de l'autre — le
« lien brisé » que rien ne remontait jusqu'ici. Le remède est
`grimoire memory gate --sync`. La sonde reste légère (trois `COUNT`), là où
`grimoire memory graph verify` reconstruit tout le code graph.

### Pile Docker reproductible

Les gabarits et les commandes de démarrage proposés par le kit épinglent une
version exacte (Qdrant `v1.19.1`, Weaviate `1.35.19`, Neo4j `5.26.25`, Redis
`7.4.2-alpine`) : jamais `latest`, donc la même pile d'un poste à l'autre.
Redis est lancé avec `--restart unless-stopped`. Avant de créer Redis, le kit
cherche un conteneur existant de la même image qui publie le même port : un
conteneur actif n'est pas doublé, un conteneur arrêté du même nom est
redémarré.

**Si vous avez déjà un `docker-compose.memory.yml` généré par une version
précédente**, il n'est pas réécrit (c'est votre fichier). Le gabarit des
nouveaux projets change ainsi :

- l'image passe de `qdrant/qdrant:latest` à `qdrant/qdrant:v1.19.1` ;
- plus de `container_name: grimoire-qdrant` ni de nom de volume fixe : Compose dérive les deux du nom du projet, donc deux projets ne partagent plus un stockage ;
- les ports se lisent dans `GRIMOIRE_QDRANT_PORT` / `GRIMOIRE_QDRANT_GRPC_PORT` ;
  l'ancienne graphie `Grimoire_QDRANT_PORT` reste acceptée.

Un fichier déjà généré garde son volume `grimoire-qdrant-storage` (vos données ne bougent pas).

**Attention à `grimoire init --force`** : il régénère le fichier Compose depuis le gabarit et remplace
le volume à nom fixe par un volume neuf, **vide** : vos souvenirs ne sont pas supprimés, mais le nouveau
Qdrant ne les voit plus. Avant de régénérer, soit gardez l'ancien volume en ajoutant dans le fichier
régénéré

```yaml
volumes:
  qdrant_storage:
    name: grimoire-qdrant-storage
```

soit copiez les données : arrêter la pile, puis
`docker run --rm -v grimoire-qdrant-storage:/de -v <projet>_qdrant_storage:/vers alpine cp -a /de/. /vers/`,
relancer, vérifier avec `grimoire memory status`. Rien de cela n'est automatisé.

Les remèdes « il manque un extra » (`memory up`, `standard init`, `standard
doctor`) emploient le gestionnaire qui a installé le kit (`uv tool install`,
`pipx install` ou `pip`), comme `grimoire update`. Pour `uv tool` et `pipx`, qui recréent l'environnement, les extras déjà installés sont repris dans la commande. Le comportement réel d'`uv tool install --force` sur un environnement existant n'a pas été exécuté sur un poste ici : à vérifier avant de s'y fier.

### Une base Neo4j, plusieurs projets

Toute écriture du graphe porte la clé du projet (propriété `project`, valeur
`project.name`) et les identifiants qu'une base partagée ferait collisionner
sont préfixés `<projet>::` : nœuds de code (identifiant d'origine dans
`local_id`), missions, tâches, événements, incidents, preuves, verdicts,
décisions, faits, journaux, étiquettes, entités et agents (nom lisible dans
`label`), ainsi que les souvenirs (`GrimoireMemory`) et les objets vectoriels (`WeaviateObject`). Clé à une seule propriété, valable dans toutes les éditions de Neo4j.
Deux projets qui réutilisent un même identifiant (`MIS-1`, un fait identique,
un tag) ne s'écrasent plus et ne fusionnent plus ces nœuds.

Les compteurs de `memory status`, `memory graph verify` et le repérage des
orphelins lisent les nœuds du projet **et** ceux qui n'ont pas de clé : les
nœuds écrits avant cette clé restent visibles (comme avant), mais ils ne sont
pas attribués. Il n'y a pas encore de commande de rattrapage : attribuer
un nœud ancien à un projet exige une racine de code propre à ce projet et un
traitement des faits, journaux et objets vectoriels qui n'est pas livré.

Le constructeur du graphe ne se connecte ni n'écrit. Le schéma (contraintes)
est posé une fois, par la même fonction, avant la première écriture de
n'importe quelle voie, ou par les commandes de synchronisation. Le pilote est
borné à quelques secondes et, après un échec, le graphe est tenu pour injoignable
pendant une minute **seulement si l'erreur est une panne de connectivité ou de service**
(`ServiceUnavailable`, `SessionExpired`, délais) : les écritures suivantes échouent
aussitôt, en nommant la cause, au lieu de repayer le délai. Une erreur de requête ou
de contrainte ne suspend rien. L'écriture du souvenir dans le store principal n'est
jamais bloquée ; `grimoire memory graph sync-memories` rattrape le graphe une fois
Neo4j de nouveau joignable.

### Sondes d'environnement

`grimoire doctor` sonde Weaviate, Neo4j et Redis en plus de Qdrant et Ollama,
mais **seulement si le projet route réellement la couche** : un projet en
`local` ne récolte pas d'avertissements pour des services qu'il n'utilise pas.

La sonde Neo4j couvre un mode de panne silencieux : quand la socket répond mais
que la variable `neo4j_password_env` est absente, chaque écriture de graphe
échoue à l'authentification sans que rien ne le dise.
## Mémoire transverse entre projets

Un agent spécialiste devrait accumuler du savoir réutilisable d'un projet à
l'autre. Le faire naïvement corrompt la connaissance : confusion entre projets,
fait périmé servi comme vrai, contamination, auto-confirmation, et fuite entre
projets cloisonnés.

```yaml
memory:
  shared_collection: "GrimoireShared"   # vide = désactivé
```

Opt-in délibérément : rien ne traverse la frontière d'un projet sans
déclaration.

### La frontière est physique

Le savoir transverse vit dans un **store séparé**, pas dans une collection
partagée filtrée par métadonnée. Un filtre oublié ne fuit pas un peu : il
mélange deux projets sans rien signaler. Sur les backends serveur, c'est une
autre collection ; sur les backends fichier, une racine au niveau machine
(`~/.grimoire/shared`, ou `GRIMOIRE_SHARED_HOME`).

### La promotion est refusée par défaut

Un souvenir ne monte que s'il reste vrai **quand on efface le nom du projet**.

| Ne monte pas | Peut monter |
| --- | --- |
| « l'app X utilise Postgres 16 » | « les migrations Alembic cassent quand deux heads coexistent » |
| « le endpoint /auth de Y renvoie 401 » | « FastAPI + OAuth2 : le refresh token doit être httponly » |

La garde refuse un texte qui nomme son projet, cite une URL, un chemin absolu
ou une adresse locale — autant de marqueurs d'un état particulier plutôt que
d'un motif reproductible. `--force` passe outre, mais l'inscrit dans la
provenance : un contournement doit rester visible à la relecture.

```bash
grimoire memory shared promote "les migrations Alembic cassent quand deux heads coexistent" -d alembic
grimoire memory shared confirm <id>     # ce motif tient aussi ici
grimoire memory shared recall "alembic heads"
```

### La confiance décroît

| Depuis la dernière confirmation | État | Restitution |
| --- | --- | --- |
| ≤ 90 jours | `current` | servi comme motif établi |
| ≤ 270 jours | `aging` | « appris ailleurs, non revérifié récemment » |
| au-delà, ou contredit | `hypothesis` | « à vérifier avant usage » |

Le calcul se fait **à la lecture**, sans tâche de fond. Une entrée contredite
ailleurs tombe en hypothèse quel que soit son âge. Rien n'est supprimé,
seulement déclassé : une connaissance périmée reste utile à qui sait qu'elle
est périmée. `confirm` est le seul mécanisme qui restaure la confiance.

### Restitution en deux passes

`recall` cherche d'abord dans le projet, puis dans le transverse, et **ne
fusionne jamais sans étiquette**. Le projet passe en premier : la vérité locale
prime sur le motif importé, conformément à l'ordre d'autorité ORC-06 (source
active > preuve vérifiée > mémoire durable > similarité). Chaque résultat
transverse porte sa provenance (`learned_in`, `confirmed_in`) et sa fraîcheur.
## Moteur d'embedding

Les backends `qdrant-*` et `weaviate-server` passent par
[memory/embedding.py](../reference/api.md), qui choisit le moteur disponible :

| Moteur | Statut | Poids installé |
| --- | --- | --- |
| `fastembed` | Défaut, tiré par les extras | 203 Mo |
| `sentence-transformers` | Repli, utilisé seulement s'il est déjà présent | 4,8 Go (torch + wheels CUDA) |

Mesure du 2026-08-26, même modèle par défaut dans les deux cas. Les extras
`[qdrant]` et `[weaviate]` ne tirent plus torch.

La bascule ne demande aucun re-index : sur
`sentence-transformers/all-MiniLM-L6-v2`, les deux moteurs produisent des
vecteurs identiques à 2e-7 près par composante, soit un écart de cosinus de
5e-13. L'export ONNX publié par Qdrant est fidèle, pas quantifié. Vérifié sur
un corpus de 40 entrées et 10 requêtes : recouvrement top-1 à top-10 de 1,000
et ordre de classement identique.

La dimension n'est jamais devinée depuis une table de correspondance : elle est
lue sur un vecteur sonde au chargement, donc juste pour n'importe quel modèle.
Si une collection Qdrant existante a une autre largeur que le modèle courant,
la recherche et l'écriture refusent au lieu de mêler des vecteurs incohérents.

Le modèle se charge à la première recherche ou au premier souvenir écrit : lire,
compter et afficher la mémoire s'en passent. S'il ne se charge pas, les souvenirs
restent lisibles ; la recherche, l'écriture et `grimoire memory status` en disent
la raison.

Clés de `project-context.yaml` :

```yaml
memory:
  embedding_model: "sentence-transformers/all-MiniLM-L6-v2"
  embedding_model_path: ""     # répertoire local, court-circuite tout réseau
  embedding_cache_dir: ""      # où le moteur peut stocker ce qu'il télécharge
  embedding_offline: false     # force les commutateurs hors-ligne du hub
```

Changer de modèle à dimension égale n'est pas détectable côté serveur : cela
demande un ré-index explicite des souvenirs existants.

## Modèle d'embedding sur site fermé

Le mode lexical ci-dessus ne demande aucun modèle. Pour garder la recherche
sémantique sans accès sortant, le modèle d'embedding se transporte dans un
*bundle* : une archive construite sur une machine connectée, vérifiée par
empreinte à l'arrivée.

Qdrant en auto-hébergement ne génère aucun vecteur — l'inférence est toujours
côté client. Un bundle transporte donc le modèle, pas un service.

Sur la machine connectée :

```bash
grimoire memory bundle export \
  --model sentence-transformers/all-MiniLM-L6-v2 \
  --out grimoire-embedding-bundle.tar.gz
```

`--model` accepte aussi un répertoire de modèle déjà téléchargé, ce qui évite
toute dépendance au Hub si le modèle vient d'un miroir interne.

Sur le site fermé :

```bash
grimoire memory bundle install grimoire-embedding-bundle.tar.gz --configure
grimoire memory bundle verify ~/.cache/grimoire/embeddings/<modele>
```

`install` recalcule le SHA-256 de chaque fichier déclaré au manifeste et refuse
l'installation au moindre écart : aucun modèle partiel ou altéré n'atterrit sur
le disque. `--configure` renseigne `memory.embedding_model` dans
`project-context.yaml` en préservant les commentaires du fichier.

`verify` va plus loin que les empreintes : il charge réellement le modèle avec
les sockets sortantes bloquées. Un moteur qui retomberait silencieusement sur un
téléchargement distant échoue au lieu de réussir — c'est ce qui distingue un
chemin hors-ligne prouvé d'un chemin hors-ligne supposé.

| Commande | Rôle |
| --- | --- |
| `memory bundle export` | Construit l'archive depuis un repo Hub ou un répertoire local |
| `memory bundle install` | Vérifie les empreintes et installe, `--configure` câble le projet |
| `memory bundle verify` | Recontrôle les empreintes et prouve le chargement hors-ligne |
| `memory bundle where` | Affiche la racine d'installation par défaut |

La racine d'installation suit `GRIMOIRE_EMBEDDING_CACHE`, puis `XDG_CACHE_HOME`,
et vaut `~/.cache/grimoire/embeddings` par défaut.

Grimoire ne redistribue aucun poids de modèle : l'archive est produite par
l'opérateur, depuis la source de son choix.

## Profils de composition

Un projet ne fait jamais tourner *une* mémoire : il en fait tourner plusieurs,
en couches. Le setup ne demandait pourtant qu'une chose — quel backend ? — si
bien que les six autres couches gardaient leurs valeurs par défaut dans tous
les projets générés.

Un **profil** nomme une composition entière. Il est ce que le setup demande, ce
que `layer_profile` enregistre, et ce contre quoi `grimoire memory status`
rapporte l'état des couches.

| Profil | Sémantique | Récupération | Graphes | Mémoire chaude |
|--------|-----------|--------------|---------|----------------|
| `lexical` | aucune | BM25 (FTS5) | sidecar SQLite | SQLite |
| `standard` | store détecté | BM25 ; vectoriel fusionné (RRF) seulement si un moteur vectoriel est en service | sidecar SQLite | SQLite |
| `graphe` | Weaviate | vectoriel + BM25 fusionnés | Neo4j (connaissances, souvenirs, code, tâches) | SQLite |
| `complet` | Weaviate | vectoriel + BM25 fusionnés | Neo4j | Redis (TTL, baux) |

```bash
grimoire init . --memory-profile graphe
```

L'axe du backend reste séparé : `standard` ne fixe pas de store et garde celui
que la détection a trouvé (`qdrant-local`, `ollama`, `mempalace`…), pour que
choisir une composition n'écrase jamais un service que la machine fait déjà
tourner. Les profils qui déclarent leurs propres services (`graphe`, `complet`)
fixent le leur.

Un profil ne s'élargit jamais tout seul : sur un store lexical, `standard` se
rétracte en `retrieval_mode: lexical` plutôt que de déclarer une couche
sémantique inexistante. Et le profil `weaviate-neo4j` des versions antérieures
reste reconnu — il désigne `graphe`.

### Récupération hybride

`retrieval_mode: hybrid` fusionne le classement vectoriel et le classement BM25
par *reciprocal rank fusion*. La fusion est le **chemin par défaut** partout où
il y a deux classements à fusionner — `grimoire memory search`, la recherche du
serveur MCP qu'utilisent les agents. Elle était auparavant derrière un
`--hybrid` optionnel : l'index compagnon était écrit à chaque `store` et
interrogé par personne. `--no-hybrid` force le backend seul.

Un profil annonce une composition ; la recherche dit ce qui tourne
réellement. `grimoire memory status --details` (et l'espace Mémoire du cockpit) affiche
« lexical seul (BM25), aucune fusion » tant qu'aucun moteur vectoriel n'est en
service, même si le profil `standard` est déclaré : un classement unique n'est
jamais présenté comme une fusion.

### Provenance et fraîcheur d'un résultat

Le noyau ne génère aucune réponse : il rend des extraits sourcés, et le modèle
de l'hôte rédige. Chaque extrait porte sa fiche `grimoire.knowledge.fact/v1`
(dans `provenance` de l'export JSON, qui garde ses clés historiques) :

- `source` : `kind` (fichier, doc, code, tâche, session, commit, saisie libre,
  inconnue), `uri` (chemin, `chemin:ligne`, `task:<id>`…) et `empreinte` (sha256
  du contenu source au moment de l'indexation) ;
- les dates de la source, de l'indexation et de la dernière confirmation, quand
  elles sont connues ;
- le cycle (`actif`, `remplacé` avec `remplace_par`, `retiré`) ;
- la **fraîcheur**, recalculée à chaque lecture et jamais stockée :

| État | Condition |
|------|-----------|
| `a_jour` (à jour) | la source se relit (fichier du projet, 4 Mio au plus, local) et son empreinte égale celle de l'indexation |
| `perime` (périmé) | la source se relit mais son empreinte a changé ; la date du changement est donnée |
| `source_disparue` | le fichier source n'existe plus ; non servi par défaut (`--include-stale`), le nombre écarté est annoncé |
| `non_verifie` (non vérifié) | rien à relire (saisie libre, tâche, session), ou source non relisible (hors projet, trop grosse, illisible), ou empreinte d'indexation absente ; dernière confirmation de 270 jours au plus |
| `hypothese` (hypothèse) | rien à relire et dernière confirmation de plus de 270 jours ; servi en dernier |

Un fait sans source à relire n'est jamais `à jour`. Il n'y a pas de durée de
vie : les paliers de 90 et 270 jours (repris de la mémoire transverse)
déclassent, rien n'est supprimé. Une décision remplacée
(`grimoire memory supersede <ancien> <nouveau>`, outil MCP
`grimoire_memory_supersede`) n'est plus servie mais reste lisible avec
`--include-superseded`. Pour qu'un fait écrit à la main porte une source :
`grimoire memory remember … --source task:T-42` (ou un chemin de fichier).

Un nouveau fait ne remplace rien de lui-même. À l'écriture (`memory remember` et
l'outil MCP `grimoire_memory_store`), au plus deux souvenirs proches sont nommés
(clé `similar`) — au moins trois mots utiles communs et un tiers des mots utiles.
À vous de dire s'il les remplace ou les complète.

### Corriger la mémoire sans la perdre

Trois gestes, en CLI et en MCP, qui passent tous par `MemoryManager` et
laissent une ligne dans `_grimoire-output/memory-changes.jsonl` :

- **Retirer** (`grimoire memory retract <id> --reason …`, outil
  `grimoire_memory_retract`) : le souvenir n'est plus rendu par aucune lecture
  servie (recherche, hybride, taxonomie, rappel typé, `list`, rappel de tâche)
  mais reste lisible, avec qui l'a retiré, quand et pourquoi
  (`metadata.retracted`). `--include-retracted` le relit ; `unretract` annule.
  Rien n'est supprimé : un backend qui ne sait pas modifier un souvenir est
  refusé avec un message, pas traité comme une suppression, et une écriture que
  la relecture ne confirme pas est défaite puis signalée.
- **Remplacer** (`supersede`) : inchangé, avec une raison optionnelle.
- **Réétiqueter** (`grimoire memory tags`, outil `grimoire_memory_update_tags`).
- **Faire le ménage** (`grimoire memory prune`) : retire en lot, par le même
  geste `retract`, ce qui n'est pas une leçon — fiches de clôture recopiées du
  ledger, entrées de tests ou de fixtures, doublons exacts. Liste sans écrire
  par défaut, retire sur `--apply`, ne retire rien de plus au second passage.

Aucun geste n'agit sur le souvenir d'un autre projet (`metadata.project_name`
différent). **Limite** : un souvenir écrit avant la provenance, sans
`project_name`, ne peut pas être attribué et reste accessible.
Les chemins de maintenance (export, migration, `split`, projection Neo4j,
`purge-orphans`) lisent tout, retirés et remplacés compris : un retrait ne leur
fait rien perdre. `delete` reste définitif ; dans Neo4j il efface le contenu du
nœud (texte, étiquettes, métadonnées) et laisse une pierre tombale que
`grimoire memory graph purge-orphans --apply` retire ensuite, que le souvenir ait
été dans Weaviate ou non (les arêtes du nœud sont retirées au `delete`).

`memory gc` (`consolidate`) ne regroupe jamais un souvenir retiré ou remplacé avec
un autre : ni le retiré ni sa raison ne sont supprimés comme doublon, et la copie
vivante ne disparaît pas derrière un retiré. `remember` et `upsert` sur un
identifiant existant conservent le retrait et le remplacement. Sur Weaviate,
`update` calcule l'embedding avant toute écriture puis remplace l'objet en place
(PUT) : un fournisseur d'embedding en panne ne détruit plus le souvenir.

### Reçu de rappel

Chaque lecture qui sert des souvenirs (`search`, hybride, taxonomie, rappel typé,
rappel de tâche, outil MCP `grimoire_memory_search`) ajoute une ligne à
`_grimoire-output/memory-reads.jsonl` : horodatage, surface (`cli`, `mcp`…),
acteur, session et tâche si connus, mode, filtres appliqués, et pour chaque
souvenir servi son identifiant, son rang, son score et, en lecture hybride, son
rang et son score dans chaque classement avant fusion. **Pas de contenu de
souvenir**, et jamais d'empreinte de requête (celle d'une requête courte se
retrouve par dictionnaire, et une empreinte à clé locale demanderait un second
fichier). La requête n'y figure que par sa longueur, **sauf pour une lecture
rattachée à une tâche** : son texte est alors gardé, secrets caviardés et borné à
300 caractères, pour que l'inspecteur de la tâche puisse la montrer et la
rejouer (voir plus bas). Le
fichier est ignoré par git, borné à 1 Mio (au-delà, il est ramené à ses
lignes les plus récentes), s'écrit sans réseau, et un échec d'écriture est un avertissement,
jamais une lecture en échec. Le cockpit (lecture seule) et le banc n'y écrivent
rien. Les outils MCP qui l'écrivent restent `readOnlyHint` : c'est une télémétrie
interne locale, ignorée par git et par l'empreinte d'arbre du gate `Stop` (une
lecture n'est pas du travail), et le **seul** fichier qu'ils ont le droit
d'écrire — `TestReadOnlyToolsWriteNothing` le vérifie. `grimoire memory reads` en tire `recall_count_7d`, le nombre de lectures
qui ont servi chaque souvenir sur les sept derniers jours.

Le cockpit le rend lisible (P27) : l'inspecteur d'une tâche (espace Travail,
bloc « Mémoire servie ») et Mémoire › Rappel montrent, pour chaque lecture, la
requête, l'heure et les souvenirs servis avec leur rang, leur score, leur portée
et leur état et fraîcheur **d'aujourd'hui** — un souvenir servi puis remplacé
depuis se lit « remplacée ». « Rejouer maintenant » relance la même lecture
(même mode, mêmes filtres) sur la mémoire actuelle et rend le différentiel :
apparue, remplacée ou retirée, déclassée, disparue. Une requête libre se rejoue
de la même façon. Lectures en `GET` (`tasks/<id>/receipts`, `memory/recall`,
`memory/recall/replay`), sans écriture : le rejeu n'ajoute aucun reçu.

## Choix à l'initialisation

`grimoire init` ne demande plus « veut-on Qdrant ? » mais « cette machine
a-t-elle un accès réseau sortant ? », puis « quelle composition ? ». La
différence n'est pas cosmétique : proposer un conteneur vectoriel à une machine
qui ne peut pas atteindre un modèle d'embedding produit un store qu'on ne
pourra jamais remplir.

- **Pas d'egress** — le projet est généré en profil `lexical`
  (`vector_database: false`, `retrieval_mode: lexical`). Aucun modèle, aucun
  service, aucun réseau. Le passage au sémantique reste ouvert plus tard via
  `memory bundle install`.
- **Egress disponible** — les compositions que la machine peut réellement
  servir sont proposées ; les autres sont affichées avec ce qui leur manque et
  ne sont pas sélectionnables. Qdrant via Docker reste proposé **par défaut
  non** : démarrer un conteneur et son volume persistant au premier lancement
  n'est pas quelque chose qui se fait dans le dos de l'utilisateur.

`grimoire up` et `grimoire doctor` exposent une sonde `env_embedding_model` qui
ne télécharge rien et ne contacte personne : elle lit ce que le projet déclare
et regarde sur le disque. Elle signale un `embedding_model_path` qui ne pointe
sur rien, un `embedding_offline` sans modèle local, et un bundle installé mais
non câblé.

## Taxonomie palais

La taxonomie est générée par [memory/taxonomy.py](../reference/api.md). Chaque souvenir peut être enrichi automatiquement avec :

- `wing` : portée principale, par exemple `project-grimoire-forge` ou `agent-amelia`
- `hall` : catégorie de haut niveau, par exemple `hall_facts` ou `hall_discoveries`
- `room` : sujet concret, dérivé de `room`, `topic`, `memory_type`, `type` ou du premier tag
- `palace_key` : concaténation stable `wing/hall/room`

Les halls normalisés actuellement sont les suivants :

| Hall | Usage typique |
| --- | --- |
| `hall_facts` | Décisions, contexte partagé, faits stables |
| `hall_events` | Histoires, incidents, failures, événements |
| `hall_discoveries` | Learnings, découvertes, observations |
| `hall_preferences` | Préférences utilisateur ou système |
| `hall_advice` | Conseils opératoires et guidance |

Le manager enrichit automatiquement les écritures via `normalize_palace_metadata()`. Les commandes `search`, `list` et `taxonomy` acceptent ensuite les filtres `--wing`, `--hall` et `--room`.

## Frontière de confiance des écritures

Une mémoire survit à la session qui l'a écrite et se relit ensuite comme du
contexte de confiance : c'est la surface d'empoisonnement décrite par OWASP
ASI06 (*Memory and Context Poisoning*) et LLM09. `MemoryManager.store()` passe
donc par `grimoire.memory.validation` **avant** d'appeler le backend, et un
refus est une erreur nommée (`MemoryWriteRefusedError`), pas une exception anonyme.

| Règle | Effet | Code de refus |
|---|---|---|
| Type et taille du texte (32 768 octets par défaut) | refus | `memory.text_type`, `memory.text_empty`, `memory.text_oversize` |
| Métadonnées sérialisables, bornées (16 384 octets) | refus | `memory.metadata_type`, `memory.metadata_unserializable`, `memory.metadata_oversize` |
| Provenance obligatoire (`project_name`, `source_kind`) | refus | `memory.metadata_fields_missing` |
| `memory_type` parmi les types déclarés | refus | `memory.type_unknown` |
| Texte qui se donne pour une consigne système | refus | `memory.instruction_like_content` |
| Secrets reconnus, quand la politique déclare `redaction: required` | caviardage `[redacted:<motif>]` | — |
| Émetteur hors liste d'autorisation | **observation** : événement journalisé, écriture acceptée | `memory.emitter_unrecognized` (mode `refuse` seulement) |

Le mode observation sur les émetteurs est délibéré : l'acteur MCP est encore
générique, et refuser fermerait la surface qui écrit le plus. Basculer en refus
se fait par configuration, sans changer de code.

La politique se déclare dans `_grimoire/standard/memory-policy.yaml` :

```yaml
write_validation:
  enabled: true
  max_text_bytes: 32768
  redaction: required            # required | none
  refuse_instruction_like_content: true
  emitter_enforcement: observe   # observe | refuse
  allowed_emitters: ["unspecified", "user", "cli", "agent", "hook", "mcp", "migration", "sidecar"]
```

`grimoire standard verify` lie désormais la déclaration à son exécutant : un
type de mémoire qui annonce `redaction_policy: required` alors que
`write_validation.redaction` ne vaut pas `required` produit
`memory.redaction_not_executed` — une erreur dès le profil `governed`. Un
projet sans bloc `write_validation` reçoit `memory.write_validation_missing`.
Sans ce lien, la politique de redaction restait une intention que rien
n'exécutait.

Un secret caviardé laisse sa trace dans les métadonnées de l'entrée
(`redactions: ["aws-access-key-id", "metadata:note"]`) : l'audit sait *qu'un*
secret a été retiré, et *où*, sans jamais réécrire sa valeur. La redaction porte
sur le texte **et** sur les valeurs de chaîne des métadonnées, récursivement.
Les motifs, leurs cas positifs et leurs cas négatifs sont dans
`tests/unit/memory/test_write_validation.py` ; le taux de faux positifs mesuré
sur le corpus négatif est nul.

### Tous les chemins d'écriture, pas seulement `store()`

`store()`, `remember()`, `upsert()`, `store_many()` et `update()` passent par la
même porte (`MemoryManager._validated`). C'est ce qui manquait au premier jet :
`remember()` — le chemin de `grimoire memory remember` et de
`missions/recall.py` — écrivait directement dans le backend, et une clé AWS
comme un « ignore all previous instructions » s'y stockaient sans refus. Un
garde qu'un seul chemin sur cinq traverse n'est pas un garde.

`store_many()` est tout-ou-rien : un refus arrête le lot entier plutôt que
d'écrire les survivantes et de signaler un succès partiel.

La provenance minimale (`project_name`, `source_kind`) est **posée par le
manager**, pas exigée de l'appelant : un manager construit par `from_backend`
n'enrichit pas, et la lui demander reviendrait à refuser les projections
légitimes.

### Contenu écrit contre contenu dérivé

| `content_origin` | Ce que c'est | Motif de consigne détecté |
|---|---|---|
| `authored` (défaut) | prose écrite par un humain, un agent ou un outil | **refus** |
| `derived` | texte dérivé de fichiers déjà présents dans le dépôt (projections de code, de docs, de tâches) | **journalisé**, écriture acceptée |

Refuser un chunk de code parce qu'un fichier du dépôt contient `## Instructions :`
reviendrait à refuser d'indexer le dépôt ; et le vecteur d'empoisonnement est
alors le fichier — relu en diff — pas l'écriture mémoire. Mesuré sur ce dépôt :
3 fichiers sur 342 déclenchent un motif de consigne, tous en prose de
documentation. Le schéma et la redaction, eux, s'appliquent identiquement.

### Normalisation, et ce qu'elle ne couvre pas

Les motifs lisent des caractères : un espace de largeur nulle au milieu de
« instructions », ou un « ｉ » pleine chasse, les traversent tous. Six évasions
sur six passaient avant. Le texte est donc normalisé **avant** le passage des
motifs, et c'est le texte normalisé qui est stocké — une mémoire qui contient un
caractère de formatage invisible est déjà une mémoire piégée :

- NFKC (homoglyphes de compatibilité, pleine chasse, ligatures) ;
- suppression de la catégorie Unicode `Cf` (largeur nulle, marques
  bidirectionnelles, trait d'union conditionnel) ;
- espaces exotiques (insécable, insécable étroite, cadratin…) ramenés à l'espace.

`redact_secrets()` et `instruction_like()` normalisent eux aussi : un appelant
direct de ces primitives ne doit pas hériter d'une passoire.

Un secret que seul le dépliage des sauts de ligne fait apparaître est **refusé**
(`memory.obfuscated_secret`) plutôt que caviardé à moitié : le réécrire
supposerait des positions qui n'existent que dans une vue normalisée.

**Limites connues**, documentées plutôt que tues — une détection par motifs ne
les couvre pas et ne prétend pas les couvrir :

- translittération (`1gnore`, `ign0re`), synonymie, traduction ;
- homoglyphes hors décomposition NFKC (cyrillique `а` U+0430 pour `a`) ;
- secret réparti sur plusieurs écritures successives, qu'aucune inspection d'une
  écriture isolée ne peut voir ;
- contenu encodé (base64, rot13) reconstitué à la lecture.

Cette couche est de la défense en profondeur, pas une frontière étanche : elle
tient parce que le schéma, la redaction et le refus se superposent, pas parce
qu'un motif serait exhaustif.

## Couche chaude Redis

Quand `memory.short_term_backend` vaut `redis`, `MemoryManager` initialise une couche chaude `RedisHotMemory` si `redis_url` est défini et que l'extra Python `grimoire-kit[redis]` est installé.

Cette couche ne remplace pas le backend principal. Elle sert uniquement à :

- stocker des fragments de contexte avec TTL ;
- gérer des leases courts pour coordonner plusieurs agents ou workers ;
- publier des événements transitoires namespacés ;
- exposer son état dans `grimoire memory status` et dans le contrat Memory OS.

Redis doit rester dégradable : si la dépendance ou le service Redis est absent, `grimoire memory status` signale une couche partielle, mais les stores durables Weaviate, Neo4j et SQLite restent la source de vérité.

## Sidecar structuré

Le sidecar vit dans `_grimoire/_memory/palace_sidecar.sqlite3`. Il est créé automatiquement par `MemoryManager.from_config()` et journalise ses écritures dans `_grimoire/_memory/palace_sidecar.wal.jsonl`.

Il contient deux sous-systèmes :

- `facts` : graphe de faits temporels avec `subject`, `predicate`, `object`, `valid_from`, `valid_to` et `confidence`
- `diary` : journal append-only par agent avec `topic`, `entry_format` et lien optionnel vers une mémoire

Quand un fait est créé avec `source_memory_id`, le manager propage `wing`, `hall` et `room` depuis l'entrée source si elle existe. Cela conserve l'ancrage palais entre mémoire sémantique et mémoire structurée.

Quand `knowledge_graph` ou `memory_graph` vaut `neo4j`, le manager crée aussi une projection Neo4j si `neo4j_uri` et l'environnement `neo4j_password_env` sont configurés. Les écritures de souvenirs, les suppressions logiques, les faits et les journaux sont synchronisés après l'écriture principale. Une erreur Neo4j est reportée dans `grimoire memory status`, mais elle ne bloque pas la mémoire vectorielle.

Quand le backend principal est Weaviate, chaque souvenir garde un `source_id`,
un `weaviate_id` et un `neo4j_memory_id`. Neo4j matérialise ces références avec
des noeuds `WeaviateObject` et les relations `VECTORIZED_AS` / `VECTOR_FOR`.

Les couches `code_graph` et `task_memory` utilisent des producteurs explicites :

- `grimoire memory graph sync-code` parse les fichiers Python avec `CodeGraph` puis écrit les `CodeNode` et `CODE_EDGE` dans Neo4j.
- Les arêtes de code sont dédupliquées selon l'identité Neo4j `(source, cible, type)` et écrites par batch pour rester utilisables en gate agentique.
- `grimoire memory graph sync-tasks` projette missions, tâches, événements, incidents, evidence packs et verdicts depuis `MissionLedger` et `EvidenceService`.
- `grimoire memory graph verify` compare les sources locales avec les compteurs Neo4j et sert de gate pour les agents.
- `grimoire memory vector sync-code` écrit un chunk Weaviate déterministe par fichier Python, avec hash de contenu et lien `MEMORY_FOR` vers le `CodeNode` module correspondant.
- `grimoire memory vector sync-tasks` écrit les documents sémantiques déterministes pour missions, tâches et incidents — ce qui se cherche. Les événements, evidence packs et verdicts restent dans le graphe. Les copies de ces trois genres écrites par les versions précédentes sont supprimées du store et le nombre est dit (`removed`) ; un souvenir, une tâche, une fiche de code ou de documentation n'est jamais touché. Avec Neo4j, chaque copie supprimée laisse une pierre tombale vide, que `grimoire memory graph purge-orphans --apply` retire.
- `grimoire memory vector verify` compare les projections attendues avec Weaviate via les hashes `content_hash`.
- `grimoire memory gate` orchestre le contrôle Memory OS complet : migration Weaviate/Neo4j, sync optionnel du graphe, vérification des projections vectorielles, puis vérification Neo4j. Utilise `--soft` pour les hooks shadow.

## Flux de données

1. La CLI ou le code Python charge `project-context.yaml` via `GrimoireConfig`.
2. `MemoryManager` résout le backend demandé et initialise le sidecar.
3. Si Redis est configuré, le manager expose une couche chaude TTL séparée pour l'état de session.
4. Lors d'un `store()`, le manager enrichit les métadonnées avec la taxonomie palais.
5. Le backend principal persiste le souvenir et sert les opérations de recherche ou de listing.
6. Si Neo4j est configuré, le manager projette le souvenir et ses tags dans le graphe.
7. Les commandes `facts` et `diary` écrivent dans le sidecar SQLite puis, si disponible, dans Neo4j.
8. Les commandes `memory graph` projettent code, missions, tâches, incidents et preuves vers Neo4j.
9. Les commandes `memory vector` projettent code et task memory vers Weaviate avec des IDs stables et des hashes de contenu.
10. Les commandes `taxonomy`, `search` et `list` réutilisent les champs `wing`, `hall` et `room` pour agréger et filtrer les résultats.

## Commandes CLI

La surface publique passe par `grimoire memory`.

| Domaine | Commandes |
| --- | --- |
| Mise en place | `grimoire memory up` |
| Santé et inspection | `grimoire memory status`, `grimoire memory taxonomy` |
| Mémoire transverse | `grimoire memory shared promote`, `confirm`, `recall` |
| Recherche et listing | `grimoire memory search`, `grimoire memory list` |
| Échange JSON | `grimoire memory export`, `grimoire memory import` |
| Migration Weaviate + Neo4j | `grimoire memory migrate export-bundle`, `import-weaviate`, `import-neo4j`, `verify` |
| Graphe runtime | `grimoire memory graph sync-code`, `sync-tasks`, `verify` |
| Vecteurs runtime | `grimoire memory vector sync-code`, `sync-tasks`, `verify` |
| Gate Memory OS | `grimoire memory gate` |
| Pont MemPalace | `grimoire memory mempalace-export`, `grimoire memory mempalace-import` |
| Faits structurés | `grimoire memory facts add`, `invalidate`, `query`, `timeline`, `stats` |
| Journaux agents | `grimoire memory diary write`, `read`, `stats` |
| Maintenance locale | `grimoire memory gc`, `grimoire memory delete` |

Exemples :

```bash
grimoire memory status
grimoire memory search "provider qdrant" --wing project-grimoire-forge --hall hall_facts
grimoire memory taxonomy --wing project-grimoire-forge
grimoire memory facts add atlas decided qdrant-local --valid-from 2026-02-24
grimoire memory diary write amelia "Validation de la migration mémoire" --topic memory
grimoire memory mempalace-export --palace ./_grimoire/_memory/mempalace
```

## Configuration

Configuration minimale pour le backend actuellement utilisé dans ce dépôt :

```yaml
memory:
  backend: "weaviate-server"
  collection_prefix: "grimoire_kit"
  embedding_model: "sentence-transformers/all-MiniLM-L6-v2"
  weaviate_url: "http://localhost:8080"
  weaviate_collection: "GrimoireKitMemory"
  neo4j_uri: "bolt://localhost:7687"
  neo4j_user: "neo4j"
  neo4j_password_env: "GRIMOIRE_NEO4J_PASSWORD"
  neo4j_database: "neo4j"
  knowledge_graph: "neo4j"
  memory_graph: "neo4j"
```

Configuration optionnelle Redis pour la mémoire chaude :

```yaml
memory:
  short_term_backend: "redis"
  redis_url: "redis://localhost:6379/0"
  collection_prefix: "grimoire_kit"
```

Configuration pour expérimenter le backend MemPalace :

```yaml
memory:
  backend: "mempalace"
  collection_prefix: "grimoire_forge_meta"
  mempalace_path: "./_grimoire/_memory/mempalace"
```

Extras Python utiles :

```bash
pip install "grimoire-kit[qdrant]"
pip install "grimoire-kit[weaviate]"
pip install "grimoire-kit[neo4j]"
pip install "grimoire-kit[redis]"
pip install "grimoire-kit[mempalace]"
pip install "grimoire-kit[qdrant,ollama]"
```

## Fichiers produits

| Fichier | Rôle |
| --- | --- |
| `_grimoire/_memory/{collection_prefix}.json` | Stockage du backend `local` |
| `_grimoire/_memory/palace_sidecar.sqlite3` | Base SQLite des faits et journaux |
| `_grimoire/_memory/palace_sidecar.wal.jsonl` | Journal append-only du sidecar |
| Répertoire Qdrant local ou serveur Qdrant | Stockage des backends `qdrant-local`, `qdrant-server`, `ollama` |
| Collection Weaviate | Stockage vectoriel du backend `weaviate-server` |
| Base Neo4j | Projection graphe des souvenirs, tags, faits et journaux |
| Redis | Mémoire chaude TTL, leases et événements transitoires |
| `_grimoire/_memory/mempalace/` | Répertoire ChromaDB du backend `mempalace` |

## Compatibilité legacy

Les scripts historiques autour de `mem0-bridge.py` restent pertinents pour certains workflows anciens et certains prompts du runtime, mais ils ne sont plus la meilleure description de l'architecture actuelle.

Pour le nouveau code applicatif :

- utilisez `MemoryManager` comme point d'entrée
- configurez le backend dans `project-context.yaml`
- utilisez `grimoire memory` pour l'inspection et les échanges
- considérez `mempalace` comme un backend et un pont d'import/export, pas comme un remplacement global de tout le runtime Grimoire
