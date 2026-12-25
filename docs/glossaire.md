---
audience: référence
---

# Glossaire

> Page générée depuis `framework/glossary.yaml` (source unique). Régénérer
> via `python scripts/gen-glossaire-doc.py`. C'est aussi le fichier que lisent
> les infobulles épinglables de la vue de travail
> (`web/workspace/glossary.js`, spécification §3.2) : éditer une définition ici
> n'aurait aucun effet, éditer le YAML met à jour les deux.

**68 concepts.**

## Espace de travail {: #espace-de-travail }

Une des six entrées de la barre du haut, d'Assistant à Réglages, chacune avec sa page, ses rubriques et son panneau de détail.

Raccourci : `⌘1 … ⌘5`

Termes liés : [Toile](#toile), [Inspecteur](#inspecteur), [Dock](#dock)

## Toile {: #toile }

La surface centrale d'une page, où le document du projet affiché se manipule directement.

Termes liés : [Projet affiché](#portee), [Vue](#vue), [Niveau de zoom](#niveau-de-zoom)

## Rail {: #rail }

La colonne d'icônes de 44 px qui ouvre les panneaux latéraux sans jamais les épingler d'elle-même.

Raccourci : `1 … 5`

Termes liés : [Panneau](#panneau), [Explorateur](#explorateur), [Inspecteur](#inspecteur)

## Panneau {: #panneau }

Une surface latérale à trois états — repliée, entrouverte en surimpression, épinglée dans la grille — dont l'état est mémorisé par espace de travail et par projet.

Raccourci : `1 … 5`

Termes liés : [Rail](#rail), [Plein écran](#plein-ecran), [Densité](#densite)

## Explorateur {: #explorateur }

Le panneau gauche : l'arbre du projet servi — agents, workflows, parcours, tâches, preuves, mémoire.

Raccourci : `1`

Termes liés : [Panneau](#panneau), [Projet](#projet)

## Inspecteur {: #inspecteur }

Le panneau droit : les propriétés, la validation, le coût et les preuves de ce qui est sélectionné sur la toile.

Raccourci : `4`

Termes liés : [Panneau](#panneau), [Toile](#toile), [Porte de preuve](#porte-de-preuve)

## Dock {: #dock }

La bande basse commune à tous les espaces : Console, Traces, Timeline, Problèmes.

Raccourci : `5`

Termes liés : [Console](#console), [Trace](#trace), [Timeline](#timeline), [Problème](#probleme)

## Console {: #console }

Le terminal du dock, qui exécute les sous-commandes `grimoire` du projet servi et refuse tout le reste.

Raccourci : ```

Termes liés : [Dock](#dock), [Commande équivalente](#commande-equivalente)

Documentation : [reference/cli/index.md](/reference/cli/index.md)

## Orchestrateur {: #orchestrateur }

L'agent de ton outil (Claude Code d'abord), lancé dans le dossier du projet : la page « Assistant » lui relaie un tour humain, et c'est lui qui agit, avec ses permissions.

Termes liés : [Dock](#dock)

## Commande équivalente {: #commande-equivalente }

La commande `grimoire …` qu'une action à la souris aurait produite, affichée dans le dock pour que le clavier s'apprenne sans être imposé.

Termes liés : [Console](#console), [Palette de commandes](#palette-de-commandes)

Documentation : [reference/cli/index.md](/reference/cli/index.md)

## Palette de commandes {: #palette-de-commandes }

La recherche unique qui atteint projets, espaces, workflows, agents, tâches, fichiers et commandes du kit, chaque entrée montrant sa commande équivalente.

Raccourci : `⌘K`

Termes liés : [Commande équivalente](#commande-equivalente), [Espace de travail](#espace-de-travail)

## Infobulle épinglable {: #infobulle }

Une bulle de définition qu'Alt fige, dans laquelle le pointeur peut entrer, et dont les termes soulignés ouvrent une bulle enfant — trois niveaux au plus, Échap ferme la pile.

Raccourci : `Alt`

Termes liés : [Glossaire](#glossaire), [Densité](#densite)

## Glossaire {: #glossaire }

Le fichier `framework/glossary.yaml` : une entrée par concept, source unique des infobulles et de la documentation.

Raccourci : `F1`

Termes liés : [Infobulle épinglable](#infobulle)

## Plein écran {: #plein-ecran }

Le réglage qui efface les panneaux épinglés et le dock pour donner la toile à l'écran entier, sans toucher à la densité.

Raccourci : `⇧⌘F`

Termes liés : [Densité](#densite), [Panneau](#panneau), [Toile](#toile)

## Densité {: #densite }

Un des deux réglages d'affichage — confortable, aérée et bavarde, ou compacte, resserrée et muette — choisi par l'utilisateur, jamais deviné.

Termes liés : [Plein écran](#plein-ecran), [Infobulle épinglable](#infobulle)

## Niveau de zoom {: #niveau-de-zoom }

Un des trois grains de la page Parcours — Parcours, Workflow, Nœud — qui changent ce qui est montré, pas seulement sa taille.

Termes liés : [Toile](#toile), [Workflow](#workflow), [Projet affiché](#portee)

## Vue {: #vue }

La forme sous laquelle une collection se lit — Carte, Board ou Liste — la Liste étant celle qui sert à gérer flows et groupes.

Raccourci : `V`

Termes liés : [Toile](#toile), [Board gouverné](#board-gouverne)

## Atelier {: #atelier }

La vue d'un seul projet, servie par `grimoire cockpit serve` lancé depuis ce projet.

Termes liés : [Cockpit](#cockpit), [Projet](#projet), [Kit](#kit)

Documentation : [reference/cli/index.md](/reference/cli/index.md)

## Cockpit {: #cockpit }

La page de tous les projets, servie par `grimoire cockpit serve` : la même que celle d'un projet, plus le choix « Tous les projets ».

Termes liés : [Atelier](#atelier), [Projets](#flotte), [Projet affiché](#portee)

Documentation : [reference/cli/index.md](/reference/cli/index.md)

## Projets {: #flotte }

Les projets ajoutés au cockpit, et l'entrée qui les liste quand « Tous les projets » est affiché ou montre la fiche d'un seul.

Raccourci : `⌘3`

Termes liés : [Cockpit](#cockpit), [Projet](#projet), [Projet affiché](#portee)

## Projet affiché {: #portee }

Le choix unique, en haut de la page, entre « Tous les projets » et un projet, appliqué à toutes les entrées et écrit dans l'adresse.

Termes liés : [Projet](#projet), [Projets](#flotte), [Lecture seule](#lecture-seule)

## Lecture seule {: #lecture-seule }

L'état d'un projet consulté depuis un cockpit ouvert ailleurs : la coque le dit en tête et offre de revenir au projet ouvert, seul à accepter une écriture.

Termes liés : [Cockpit](#cockpit), [Projet affiché](#portee)

## À traiter {: #a-traiter }

La page qui range par urgence ce qui attend une décision humaine dans le projet affiché.

Raccourci : `⌘1`

Termes liés : [Projet affiché](#portee), [Tâche](#tache), [Porte de preuve](#porte-de-preuve)

## Réglages {: #configuration }

L'entrée des réglages durables du projet et de l'écran : modèles, dépenses, apparence, puis le groupe « Avancé ».

Raccourci : `⌘5`

Termes liés : [Étage](#etage), [Parcours](#blueprint), [Densité](#densite)

## Projet {: #projet }

Un dépôt initialisé par le kit, reconnaissable à son dossier `_grimoire/`, et l'unité que l'atelier sert et que le cockpit gouverne.

Termes liés : [Kit](#kit), [Étage](#etage), [Standard agentique](#standard-agentique)

## Kit {: #kit }

Le paquet `grimoire-kit` lui-même, dont la version décide de ce que `grimoire up` régénère dans un projet.

Termes liés : [Étage](#etage), [Override](#override), [Empreinte](#empreinte)

## Outil {: #hote }

Un assistant de développement que le kit sait équiper — Claude Code, Copilot, Cursor — et vers lequel il copie agents, workflows et hooks.

Termes liés : [Projection](#projection), [Agent](#agent)

## Étage {: #etage }

Une des trois couches auxquelles appartient tout fichier d'un projet — kit régénéré, overrides possédés, projections des outils — et qui décide qui a le droit de l'écrire.

Termes liés : [Override](#override), [Projection](#projection), [Kit](#kit)

## Override {: #override }

Une copie d'un fichier du kit placée sous `_grimoire/overrides/`, qui prime sur son homologue et survit à toutes les mises à jour.

Termes liés : [Étage](#etage), [Kit](#kit), [Empreinte](#empreinte)

## Projection {: #projection }

Un fichier écrit par le kit dans le format d'un outil — `.claude/`, `.github/` — régénéré à chaque synchronisation et jamais édité à la main.

Termes liés : [Outil](#hote), [Étage](#etage)

## Empreinte {: #empreinte }

Le SHA-256 d'un fichier, comparé au catalogue des digests livrés par le kit pour décider si le projet l'a écrit ou si une version du kit l'a livré.

Termes liés : [Kit](#kit), [Override](#override), [Étage](#etage), [Digest](#digest)

## Digest {: #digest }

L'entrée du catalogue `registry/kit-file-hashes.json` qui associe l'empreinte d'un fichier livré à son chemin et à la version du kit qui l'a écrit.

Termes liés : [Empreinte](#empreinte), [Kit](#kit)

## Tâche {: #tache }

L'unité de travail de la liste des tâches, avec ses critères d'acceptation, son propriétaire et les contrôles de preuve qu'elle doit franchir.

Termes liés : [Liste des tâches](#mission-ledger), [Porte de preuve](#porte-de-preuve), [Board gouverné](#board-gouverne), [Rappel de tâche](#rappel-de-tache)

Documentation : [reference/cli/index.md](/reference/cli/index.md)

## Liste des tâches {: #mission-ledger }

Le journal en ajout seul qui est la source de vérité des missions, des tâches et de leurs transitions ; le tableau n'en est qu'une projection.

Termes liés : [Tâche](#tache), [Board gouverné](#board-gouverne), [Journal des traces](#trace-ledger)

Documentation : [explications/decisions/adr-005-mission-ledger-source-of-truth.md](/explications/decisions/adr-005-mission-ledger-source-of-truth.md)

## Board gouverné {: #board-gouverne }

La projection de la liste des tâches en huit colonnes — proposed, ready, in_progress, blocked, review, accepted, released, archived — repliables en quatre.

Termes liés : [Liste des tâches](#mission-ledger), [Tâche](#tache), [Porte de preuve](#porte-de-preuve)

Documentation : [reference/cli/index.md](/reference/cli/index.md)

## Porte de preuve {: #porte-de-preuve }

La règle qui refuse une transition de tâche tant que les preuves déclarées ne sont pas là, et dont le refus nomme la preuve manquante et son remède.

Termes liés : [Tâche](#tache), [Evidence pack](#evidence-pack), [Decision trace](#decision-trace), [Task envelope](#task-envelope), [Claim ledger](#claim-ledger)

## Claim ledger {: #claim-ledger }

Le relevé qui associe chaque affirmation d'une tâche à sa preuve — une affirmation sans preuve reste une hypothèse (AG-QUA-002) — sous `_grimoire-output/evidence/<tâche>/claim-ledger.md`.

Termes liés : [Porte de preuve](#porte-de-preuve), [Evidence pack](#evidence-pack), [Standard agentique](#standard-agentique)

Documentation : [guides/rendre-la-preuve-bloquante.md](/guides/rendre-la-preuve-bloquante.md)

## Evidence pack {: #evidence-pack }

L'inventaire des preuves d'une tâche — commande, test, diff — écrit sous `_grimoire-runtime-output/evidence/`.

Termes liés : [Porte de preuve](#porte-de-preuve), [Tâche](#tache)

## Decision trace {: #decision-trace }

Le relevé des décisions prises pendant une tâche : ce qui a été choisi, contre quoi, et sur quelle base.

Termes liés : [Porte de preuve](#porte-de-preuve), [Evidence pack](#evidence-pack)

## Task envelope {: #task-envelope }

Le contrat d'entrée d'une tâche : ce qu'elle vise, ses critères d'acceptation et ce qu'elle a le droit de toucher.

Termes liés : [Tâche](#tache), [Porte de preuve](#porte-de-preuve)

## Context bundle {: #context-bundle }

Le paquet de contexte qu'un agent reçoit pour une tâche donnée, calculé depuis le projet et non recopié à la main.

Termes liés : [Tâche](#tache), [Agent](#agent)

## Rappel de tâche {: #rappel-de-tache }

Ce que la liste des tâches et la mémoire du projet savent d'une tâche et de ses voisines au moment où elle est prise — historique propre, cause d'arrêt d'une jumelle, mémoire consolidée à une clôture ou un blocage passés. Borné en jetons, injecté au début de la session pour une tâche réclamée seulement.

Termes liés : [Tâche](#tache), [Liste des tâches](#mission-ledger), [Evidence pack](#evidence-pack)

Documentation : [reference/cli/index.md](/reference/cli/index.md)

## Standard agentique {: #standard-agentique }

Le corps de règles que `_grimoire/standard/` déclare pour un projet — profil, contrôles, politique mémoire, registre de hooks.

Termes liés : [Profil](#profil), [Porte de preuve](#porte-de-preuve), [Projet](#projet)

## Profil {: #profil }

Le niveau d'exigence du standard — `observed`, `activated`, `governed`, `enforced` — qui décide si une porte avertit ou bloque.

Termes liés : [Standard agentique](#standard-agentique), [Porte de preuve](#porte-de-preuve)

## Trace {: #trace }

Un enregistrement d'exécution du runtime — appels d'outils, verdicts de policy, durées — écrit au journal des traces.

Termes liés : [Journal des traces](#trace-ledger), [Span](#span), [Timeline](#timeline)

## Journal des traces {: #trace-ledger }

Le journal d'observabilité du projet, sous `_grimoire/standard/traces/` : ce que les hooks ont autorisé ou refusé, et les contrôles rouges.

Termes liés : [Trace](#trace), [Porte de preuve](#porte-de-preuve), [Liste des tâches](#mission-ledger)

## Span {: #span }

Un intervalle mesuré à l'intérieur d'une trace : une étape, un appel d'outil, avec sa durée et son issue.

Termes liés : [Trace](#trace), [Timeline](#timeline)

## Timeline {: #timeline }

La chronologie unifiée d'une tâche, qui recoud liste des tâches, journal des traces, runtime et preuves en une seule suite d'événements datés.

Termes liés : [Tâche](#tache), [Trace](#trace), [Liste des tâches](#mission-ledger)

Documentation : [reference/cli/index.md](/reference/cli/index.md)

## Problème {: #probleme }

Un constat de `grimoire doctor` ou de la validation d'un workflow, montré dans le dock avec ce qu'il faut faire pour le lever.

Termes liés : [Doctor](#doctor), [Dock](#dock), [Validation](#validation)

## Doctor {: #doctor }

Le diagnostic du kit sur un projet : chemins qui ne se résolvent pas, outils désynchronisés, standard incomplet.

Termes liés : [Problème](#probleme), [Projet](#projet), [Outil](#hote)

Documentation : [reference/cli/index.md](/reference/cli/index.md)

## Validation {: #validation }

Le verdict statique sur un workflow ou un parcours : agents absents du manifeste, nœuds orphelins, portes sans preuve déclarée.

Termes liés : [Workflow](#workflow), [Parcours](#blueprint), [Problème](#probleme)

## Antifragilité {: #antifragilite }

Le score qui mesure ce qu'un projet apprend de ses incidents ; `null` signifie « pas encore mesurée », jamais zéro.

Termes liés : [Projet](#projet), [Trace](#trace)

## Coût {: #cout }

La dépense en jetons d'un span ou d'une trace, convertie en devise par le modèle de coût du projet — jamais estimée quand aucune trace n'existe.

Termes liés : [Trace](#trace), [Série](#serie)

## Série {: #serie }

Une des trois couleurs `--s1`, `--s2`, `--s3` réservées aux graphes — coût par modèle, latence — jamais réutilisées pour un état ; une seule série reste neutre.

Termes liés : [Coût](#cout)

## Agent {: #agent }

Une persona exécutable — rôle, outils autorisés, protocole d'activation — déployée dans les outils du projet.

Termes liés : [Outil](#hote), [Équipe](#equipe), [Workflow](#workflow)

## Workflow {: #workflow }

Un enchaînement de nœuds — agents, portes, décisions — que le projet peut valider, simuler puis compiler.

Termes liés : [Nœud](#noeud), [Parcours](#blueprint), [Validation](#validation)

Documentation : [explications/taxonomie-des-workflows.md](/explications/taxonomie-des-workflows.md)

## Nœud {: #noeud }

Une étape d'un workflow, avec son genre, son équipe, son déclencheur et la preuve qu'elle exige à la porte suivante.

Raccourci : `Z puis N`

Termes liés : [Workflow](#workflow), [Porte de preuve](#porte-de-preuve), [Équipe](#equipe)

## Parcours {: #blueprint }

La description éditable d'un système d'agents, d'où sont compilés agents, workflows et équipes.

Termes liés : [Workflow](#workflow), [Agent](#agent), [Pattern](#pattern)

## Pattern {: #pattern }

Une forme d'orchestration éprouvée et nommée, référencée par un nœud plutôt que recopiée.

Termes liés : [Nœud](#noeud), [Parcours](#blueprint), [Workflow](#workflow)

## Équipe {: #equipe }

Un groupe d'agents désigné par un nom, qu'un nœud invoque d'un bloc.

Termes liés : [Agent](#agent), [Nœud](#noeud)

## Extension {: #extension }

Un paquet installable qui ajoute des agents, des workflows ou des outils à un projet sans modifier le kit.

Termes liés : [Projet](#projet), [Kit](#kit), [Archétype](#archetype)

## Archétype {: #archetype }

Le jeu d'agents et de workflows que `grimoire init` déploie selon la nature du projet détectée.

Termes liés : [Projet](#projet), [Agent](#agent), [Extension](#extension)

## Mémoire {: #memoire }

Ce que le projet retient entre les sessions : un store d'entrées et un graphe de relations, servis par un ou plusieurs backends.

Termes liés : [Store](#store), [Graphe](#graphe), [Backend](#backend)

## Store {: #store }

La collection d'entrées de mémoire du projet, chacune datée, typée et attribuée.

Termes liés : [Mémoire](#memoire), [Graphe](#graphe), [Backend](#backend)

## Graphe {: #graphe }

Les relations entre entrées de mémoire, entités et décisions, lues comme un réseau plutôt que comme une liste.

Termes liés : [Mémoire](#memoire), [Store](#store)

## Backend {: #backend }

Le moteur qui stocke et interroge une couche de mémoire — local, lexical, vectoriel ou graphe.

Termes liés : [Mémoire](#memoire), [Store](#store), [Graphe](#graphe)

## Démo {: #demo }

Le jeu de données de démonstration, toujours explicitement demandé et toujours marqué comme tel : une vue sans donnée reste vide.

Termes liés : [Projet](#projet)

## Coût {: #cout }

La dépense en tokens d'un span ou d'une trace, convertie en devise par le modèle de coût du projet — jamais estimée quand aucune trace n'existe.

Termes liés : [Span](#span), [Trace](#trace), [Agent](#agent)
