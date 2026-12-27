---
audience: contributeur
---

<!-- markdownlint-disable MD013 -->
# Matrice de couverture — cockpit (contrôles × états, routes × codes)

Inventaire exhaustif construit depuis le code (`web/workspace/`, `src/grimoire/tools/*_routes.py`,
`src/grimoire/tools/project_update.py`, `src/grimoire/cli/cmd_cockpit.py`, `src/grimoire/proposals.py`)
et confronté aux tests réels du dépôt (`tests/e2e/*.py`, `tests/unit/test_workspace_*.py`,
`tests/unit/cli/test_cmd_cockpit*.py`, `tests/unit/test_project_upgrade.py`). Le résumé chiffré
ci-dessous est régénéré par `python scripts/cockpit-coverage.py` — jamais compté à la main :
lancer le script après toute modification de ce fichier, coller sa sortie dans le bloc « Résumé ».

## Méthodologie et un correctif en cours de route

Première version de cet inventaire construite par erreur sur un clone partagé resté à la version
3.49.0 du kit (`/mnt/Travail/Projets/Dev/Grimoire-Forge/grimoire-kit`) au lieu d'un worktree sur
`origin/main` (3.52.1). Corrigé avant publication : `git diff` entre les deux arbres a montré que
5 fichiers backend (`cmd_cockpit.py`, `workspace_routes.py`, `project_update.py`, `proposals.py`,
`project_registry.py`) et une partie du frontend (`piloter.js`, `observer.js`, `shell.js`) avaient
changé depuis (issues #490, #506, #510, #511, #513, #524) — les lignes concernées de ce document
ont été relues directement sur le worktree à jour, pas recopiées du premier passage. Deux
affirmations d'un premier inventaire automatique se sont révélées fausses une fois vérifiées sur le
code actuel (`#project-chip` a un handler, `Observer.setViews` passe bien `onPick`, la troncature de
preview à 2000 caractères et la navigation par `location.search` sur « Ouvrir ce projet » n'existent
plus — corrigées par les revues du 2026-09-14/15) ; deux autres se sont confirmées et ont chacune reçu
une issue (voir plus bas). La liste des fichiers de test elle-même a dû être redressée pour la même
raison : le clone périmé ne connaissait pas `tests/e2e/test_workspace_controls.py`,
`tests/e2e/test_workspace_cockpit_upgrade_flow.py`, `tests/e2e/test_workspace_piloter_review_button.py`,
`tests/e2e/test_workspace_piloter_upgrade_checkpoint_badge.py`, `tests/e2e/test_workspace_piloter_fleet_cache.py`,
`tests/unit/cli/test_cmd_cockpit_proposals.py` ni `tests/unit/cli/test_cmd_upgrade_flow*.py` — tous
présents sur `origin/main` et tous lus pour cette matrice.

Convention de lecture : une ligne = un couple (contrôle, état) ou (route, code/état de données).
« Couvert = oui » exige un test qui échoue si le comportement décrit disparaît — pas seulement un
test qui rend la page. Glisser-déposer et menu contextuel : recherche `draggable`/`dragstart`/
`contextmenu` sur tout `web/workspace/` → aucune occurrence, ces deux catégories de contrôle
n'existent pas dans le cockpit (case vide légitime, pas un oubli).

Revue #546 : `grimoire blueprint evals` (`cmd_blueprint.py::blueprint_evals`) est une commande CLI
qui rejoue les évals déclarées d'un blueprint contre un enregistrement d'exécution — vérifié dans
`forge_http.py` et `cmd_cockpit.py` qu'elle n'a jamais été exposée comme route HTTP, ni sur
l'atelier ni sur le cockpit. Ce n'est pas une ligne manquante de la table « Routes API » ci-dessous
(qui ne recense que des routes réellement câblées ou attendues) : rien à câbler, rien à compter.

## Résumé

<!-- BEGIN:cockpit-coverage-summary -->
| Section | Lignes | Couvertes | % |
|---|---:|---:|---:|
| Coque (shell.js) | 32 | 32 | 100% |
| Projets › Vue d'ensemble | 36 | 36 | 100% |
| Réglages › Parcours | 23 | 23 | 100% |
| Travail | 18 | 18 | 100% |
| Mémoire › Journal | 8 | 8 | 100% |
| Mémoire › Recherche | 20 | 20 | 100% |
| Mémoire › Santé et carte (P25) | 4 | 4 | 100% |
| Réglages › Fichiers | 17 | 17 | 100% |
| Contrôles × états (coque) | 80 | 80 | 100% |
| Routes API | 29 | 29 | 100% |
| **TOTAL** | **267** | **267** | **100%** |
<!-- END:cockpit-coverage-summary -->

*(régénéré par `python scripts/cockpit-coverage.py` — recopier sa sortie ici après toute modification des tables ci-dessous ; la CI de PR 1 le vérifie via `--check`.)*

## Bugs trouvés en construisant cette matrice

- **#534** — le bouton de rail « Preuves » (touche `3`, `triggerRailAction('evidence')`,
  `shell.js:454`) n'est enregistré par aucun espace (`ctx.rail.on('evidence', …)` : zéro occurrence
  sous `web/workspace/spaces/*.js`, seul `library` l'est, dans `concevoir.js:295`). Clic ou touche
  `3` : aucun effet, aucune erreur. **Corrigé par PR #539** : `evidence` rejoint `PANELS` (tenu par
  la coque, comme Explorateur/Inspecteur, jamais par un espace), nouveau panneau alimenté par
  `GET /api/workspace/evidence`.
- **#535** — dans Parcours, `addNode()` (`concevoir.js:625`) n'écrit que `state.blueprint` en
  mémoire puis journalise « nœud ajouté » dans le dock : aucun appel d'écriture
  (`blueprintPut` n'existe même pas côté client, commentaire `concevoir.js:284`). Le nœud disparaît
  au rechargement malgré le message de succès affiché. **Corrigé par #535** : indicateur « modifié,
  non enregistré » dans la barre d'outils, bouton « Enregistrer » qui appelle `blueprintPut`
  (`PUT /api/blueprints/<id>`, déjà servi côté serveur — jamais d'écriture automatique), confirmation
  avant de rouvrir un blueprint modifié (même mécanisme que Fichiers). `blueprint_put` gagne au passage
  une garde structurelle : un corps invalide (`nodes` non-liste…) levait une `AttributeError` non
  rattrapée (500) au lieu d'un refus explicite (400).

## Constat (lot B, pas un bug) : la palette ne se reconstruit qu'au chargement

`buildPalette()` (`shell.js:886`) n'est appelée qu'une fois, dans `main()` — jamais depuis
`openPalette()`. Une tâche ou un blueprint créé après le chargement de la page (le cas courant sur un
poste réel : on ouvre le cockpit, puis on travaille) n'apparaît dans les sections « Tâches »/
« Workflows » de la palette qu'après un rechargement complet. Découvert en écrivant les tests
d'exécution de ces deux sections (`tests/e2e/test_workspace_shell_palette_actions.py`), qui doivent
recharger explicitement après avoir écrit la donnée pour la voir. Comportement cohérent avec le reste
de la palette (« Projets », « Fichiers » ont la même limite), donc pas traité comme une régression —
mais à garder en tête si Guilhem constate un jour « la palette ne voit pas ma tâche toute fraîche ».

### Espace : Coque (shell.js)

| Contrôle | Sélecteur | Handler | Route | État | Test(s) | Couvert |
|---|---|---|---|---|---|---|
| Onglet d'espace | `#spaces .tab` | `goto(space.id)` | aucune | sélection change de canvas | `test_chaque_espace_s_ouvre_sur_un_projet_reel` | oui |
| Onglet d'espace | `#spaces .tab` | idem | aucune | exactement 6, pas 1 de plus | `test_la_coque_annonce_les_six_espaces_et_pas_un_de_plus` | oui |
| Raccourci `⌘1`–`⌘7` | `document keydown` | `goto(SPACES[n-1].id)` | aucune | sélectionne l'espace n | `test_le_raccourci_meta_chiffre_change_d_espace` (paramétré sur les 6) | oui |
| Bouton de rail (clic) | `.rail-btn[data-panel]` | ouvre en surimpression (`peek`) | aucune | peek, sans redimensionner la grille | `test_le_clic_sur_le_rail_ouvre_en_surimpression` | oui |
| Survol de rail (450 ms) | `.rail-btn` `pointerenter` | ouvre en `peek` après délai | aucune | rien avant 450 ms, peek après | `test_le_survol_du_rail_450ms_entrouvre` | oui |
| Survol du contenu | `#canvas` `pointerenter`(indirect) | n'ouvre jamais de panneau | aucune | jamais d'ouverture | `test_le_survol_du_contenu_n_ouvre_jamais_un_panneau` | oui |
| Cadenas de panneau | `[data-pin]` | épingle dans la grille | aucune | pinned, redimensionne le centre | `test_le_cadenas_epingle_dans_la_grille` | oui |
| `⌘/Ctrl`+clic sur rail | `.rail-btn` | épingle direct sans passer par peek | aucune | pinned | `test_le_cmd_clic_sur_le_rail_epingle_sans_passer_par_l_entrouvert` | oui |
| Poignée de redimension | `.panel-resize` | drag largeur panneau | aucune | largeur augmente | `test_la_poignee_redimensionne_le_panneau_epingle` | oui |
| Raccourci panneau `1`/`4` | `document keydown` | `togglePanel(id)` | aucune | bascule explorer/inspector | `test_les_raccourcis_de_panneau_basculent` | oui |
| Raccourci panneau `2` (bibliothèque) | `document keydown` | `triggerRailAction('library')` | aucune | délégué à Parcours seul | `test_le_raccourci_2_du_rail_ouvre_la_bibliotheque_de_noeuds` | oui |
| Raccourci panneau `3` (preuves) | `document keydown` | `togglePanel('evidence')` (`evidence` a rejoint `PANELS`, corrigé par #534/PR #539) | `GET /api/workspace/evidence` | ouvre le panneau Preuves, tenu par la coque comme Explorateur/Inspecteur | `test_le_raccourci_3_ouvre_les_preuves_depuis_l_espace_par_defaut` | oui |
| Raccourci panneau `5` (dock) | `document keydown` | bascule `#dock` pinned/collapsed | aucune | bascule | `tests/e2e/test_workspace_shell.py::test_le_raccourci_5_bascule_le_dock_et_le_bouton_du_rail` | oui |
| Raccourci backtick `` ` `` | `document keydown` | `selectDockTab('console')` + pin | aucune | ouvre le dock sur Console | `test_le_raccourci_accent_grave_ouvre_la_console_du_dock` | oui |
| Mode concentration `⇧⌘F` | `document keydown` | `toggleFocus()` | aucune | replie tout, toile plein écran | `test_le_mode_concentration_replie_tout` | oui |
| Palette : ouverture `⌘K` | `document keydown` | `openPalette()` | `GET /api/workspace/commands` `+projects+blueprints+tasks+files` | ouverte, sections visibles | `test_la_palette_s_ouvre_au_clavier_et_montre_les_commandes` | oui |
| Palette : navigation clavier | `#palette-list li` | `ArrowUp`/`ArrowDown`/`Escape` | aucune | sélection se déplace, ferme sur Échap | `test_la_palette_se_navigue_au_clavier` | oui |
| Palette : exécution `Enter` | `#palette-input` | `item.run()` | dépend de la section | exécute l'entrée sélectionnée | `test_la_palette_execute_l_entree_selectionnee_a_l_entree` | oui |
| Palette section Espaces | `#palette-list li` | `goto(space)` | aucune | change d'espace | `test_la_palette_execute_l_entree_selectionnee_a_l_entree` | oui |
| Palette section Commandes | `#palette-list li` | `runCommand(key)` | `POST /api/workspace/command` | libellé `grimoire …` | `test_la_palette_s_ouvre_au_clavier_et_montre_les_commandes` | oui |
| Palette section Projets (liste) | `#palette-list li` | — | `GET /api/projects` | en tête quand ouverte depuis le chip | `test_le_chip_projet_ouvre_la_palette_sur_la_section_projets` | oui |
| Palette section Projets (sélection) | `#palette-list li` | `location.search = '?project=' + slug` | rechargement complet | change de projet servi | `test_choisir_un_projet_dans_la_palette_recharge_sur_ce_projet` | oui |
| Palette section Tâches (sélection) | `#palette-list li` | `runCommand(['task','show',id])` | `POST /api/workspace/command` | exécute `task show` | `test_choisir_une_tache_dans_la_palette_execute_task_show` | oui |
| Palette section Workflows (sélection) | `#palette-list li` | `goto('concevoir')` | aucune | va sur Parcours | `test_choisir_un_workflow_dans_la_palette_va_sur_concevoir` | oui |
| Palette section Fichiers | `#palette-list li` | `goto('source', {file})` | `GET /api/workspace/files` | ouvre le fichier dans Fichiers | `test_la_palette_atteint_les_fichiers_de_source`, `test_choisir_un_fichier_dans_la_palette_l_ouvre_dans_source` | oui |
| Chip projet | `#project-chip` | `openPalette('Projets')` | aucune | ouvre palette, section Projets en tête | `test_le_chip_projet_ouvre_la_palette_sur_la_section_projets` | oui |
| Chip projet — indice visuel | `#project-chip` | curseur/chevron/survol | aucune | curseur pointer, chevron, fond change au survol | `test_le_chip_projet_a_un_indice_visuel_de_clic` | oui |
| Bouton thème | `#st-theme` | `toggleTheme()` | aucune (client, `localStorage`) | bascule + survit au rechargement | `test_le_theme_et_la_densite_se_choisissent_et_survivent_au_rechargement` | oui |
| Bouton densité | `#st-density` | `toggleDensity()` | aucune | bascule + survit au rechargement | `test_la_densite_se_choisit_et_survit_au_rechargement` | oui |
| État panneaux mémorisé par espace | (interne) | `localStorage` par espace/projet | aucune | 2 espaces gardent des états distincts après reload | `test_l_etat_des_panneaux_est_memorise_par_espace_et_survit_au_rechargement` | oui |
| Infobulle glossaire (survol/Alt/pile) | `.tip` | `glossary.open(...)` | `GET /api/workspace/glossary` | ouvre, empile (3 niveaux max), ferme sur Échap | `test_une_bulle_s_ouvre_se_fige_et_la_pile_se_ferme` | oui |
| Absence d'erreur console au boot | — | — | — | 0 erreur sur les 6 espaces | `test_aucune_erreur_de_console_a_l_amorcage` | oui |

### Espace : Projets › Vue d'ensemble

Note (lot A) : « garde d'écriture 403 » pour le bouton « Mettre à jour » n'apparaît pas ci-dessous —
vérifié sur le code, `POST /api/projects/update` n'est délibérément **pas** soumise à la garde
d'écriture de la vue de travail (`_enrolled_write_root()`, ex-`_is_home_request()`) : sa résolution
passe par le registre seul (portée flotte assumée, cf. section Routes API) : il n'y a pas de 403 à
tester pour ce contrôle précis.

| Contrôle | Sélecteur | Handler | Route | État | Test(s) | Couvert |
|---|---|---|---|---|---|---|
| Zoom Flotte/Projet | `#zoom-seg button` | `setZoom` | — | bascule visuelle (aria-pressed) | `test_piloter_zoom_seg_bascule_correctement` | oui |
| Rafraîchir les projets | `.btn` « Rafraîchir » | `refreshBtn.click` → `forceFleet` | `GET /api/projects` (+ health par projet) | invalide le cache 60 s | `test_revenir_sur_la_flotte_sert_le_cache_dans_la_fenetre_de_60s`, `test_le_changement_de_projet_n_interroge_que_le_projet_cible` | oui |
| Ligne projet (Projets) | `tr[data-project]`/`.pl-card` | `onSelect(slug)` | — | ouvre le niveau Projet ; un dossier introuvable ne s'ouvre pas | `test_piloter_cockpit_flotte_montre_un_tableau_avec_inconnue`, `tests/e2e/test_workspace_flotte_p65.py::test_un_dossier_disparu_ne_s_ouvre_pas_et_se_retire` | oui |
| Nouveau projet | `.btn.pri` « Nouveau projet » | `newProject()` (`spaces/nouveau-projet.js`) | `POST /api/projects/create` | un nom et un dossier proposé ; le reste avec les détails techniques ; ouvre l'assistant du projet créé | `tests/e2e/test_workspace_piloter_create_project.py` | oui |
| Choisir le projet d'une page | `[data-role="project-question"] .btn` | `projectQuestion()` (`project_choice.js`) | — | en portée « Tous les projets », une page qui ne concerne qu'un projet demande lequel | `tests/e2e/test_workspace_pilotage_globale.py`, `tests/e2e/test_workspace_flotte_p65.py::test_a_390_px_la_question_du_projet_ne_colle_pas_au_bord` | oui |
| Bouton « Ouvrir ce projet » | `.btn` texte « Ouvrir ce projet » | `ctx.goto('piloter', {openProject})` | — | affiché seulement si cockpit + slug ≠ projet servi | `tests/e2e/test_workspace_lot4_spaces.py::test_ouvrir_ce_projet_reste_sur_l_ecran_projet_sans_recharger` | oui |
| Voir la mise à jour | `.btn` « Voir la mise à jour » | `updateScreen().open` (`spaces/mise-a-jour.js`) | `POST /api/projects/update` `{confirm:false}` | aperçu : ce qui va changer, un bouton | `test_mettre_a_jour_depuis_piloter_ne_repond_pas_404_sur_un_projet_selectionne`, `test_l_apercu_s_ouvre_en_plein_canevas_et_les_etapes_non_jouees_le_disent` | oui |
| Voir la mise à jour | idem | idem | idem | échec (erreur affichée, bouton réactivé) | `test_apercu_en_echec_affiche_l_erreur_et_reactive_le_bouton` | oui |
| Voir la mise à jour | idem | idem | idem | projet hors registre → 404 | `test_the_cockpit_refuses_an_unknown_project` (route directe, `tests/unit/test_project_update.py`) | oui |
| Voir la mise à jour | idem | `emptyPreview` (`spaces/mise-a-jour-logic.js`) | idem | aucun fichier à écrire : « Rien à faire », ou « La reprendre » quand une mise à jour attend une réponse | `tests/js/mise_a_jour.test.mjs`, `test_un_apercu_apres_un_checkpoint_pendant_garde_le_signal_et_ne_compte_aucun_run` | oui |
| Mettre à jour maintenant | `.btn.pri` « Mettre à jour maintenant » | `updateProject(slug, true)` | `POST /api/projects/update` `{confirm:true}` | succès : carte de résultat, que « Fermer » retire ; badge posé si une décision attend | `test_confirmer_depuis_piloter_fait_apparaitre_une_proposition`, `test_the_checkpoint_badge_survives_a_fleet_then_project_navigation` | oui |
| Mettre à jour maintenant | idem | idem | idem | échec `upgraded-but-failed` : la raison et le nombre de propositions sont dits, la section se rafraîchit ; `report.md` reste sur disque (#538) | `tests/e2e/test_workspace_cockpit_upgrade_flow_states.py::test_confirmer_upgraded_but_failed_devrait_rafraichir_les_propositions` | oui |
| Demander à l'assistant (mise à jour) | `[data-role="ask-review"]` (Actions) | `askAssistant` | aucune écriture | absent sans travail en attente | `test_sans_travail_en_attente_la_fiche_ne_propose_pas_l_assistant` | oui |
| Demander à l'assistant (mise à jour) | idem | idem | aucune | une proposition seule n'ajoute rien aux actions : elle a sa ligne | `test_une_proposition_sans_run_arrete_n_ajoute_rien_aux_actions` | oui |
| Demander à l'assistant (mise à jour) | idem | idem | aucune | décision en attente : la question nomme le passage et attend dans la conversation, sans être envoyée | `test_un_run_arrete_sur_sa_decision_prepare_la_question_sans_l_envoyer` | oui |
| Accepter une proposition | `[data-proposal] .btn` « Accepter » | `proposalRow` (`spaces/propositions.js`) | `POST /api/workspace/proposals/<slug>/accept` | type `agent` (déclencheur) | `test_lister_accepter_et_refuser_une_proposition` | oui |
| Accepter une proposition | idem | idem | idem | type `skill` | `test_accepter_une_proposition_type_skill_cree_le_fichier_et_l_attache` | oui |
| Accepter une proposition | idem | idem | idem | type `repair`, avec substitution évidente | `test_accepter_une_proposition_repair_avec_substitution_corrige_le_fichier` | oui |
| Accepter une proposition | idem | idem | idem | rien ne se fait en un clic (`repair` sans substitution, `override-migration` à comparer) : « Demander à l'assistant » et « Ignorer » | `test_une_proposition_repair_sans_substitution_n_offre_pas_accepter`, `test_une_migration_override_en_revue_passe_par_l_assistant` | oui |
| Accepter une proposition | idem | idem | idem | acceptation refusée par le serveur : le motif est sur la ligne | `test_une_acceptation_refusee_affiche_le_motif_sur_la_ligne` | oui |
| Accepter une proposition | — | `_asks_nothing` (`grimoire.proposals`) | — | anciennes propositions sans rien à accepter : refermées, plus montrées | `test_les_anciennes_propositions_impossibles_a_accepter_ne_sont_plus_montrees` | oui |
| Accepter une proposition | `[data-proposal] .btn` « Accepter » | `proposalRow` | `POST /api/workspace/proposals/<slug>/accept` | type `needs-hosts` | `test_accepter_une_proposition_type_needs_hosts_declare_les_hotes_actives` | oui |
| Accepter une proposition | idem | idem | idem | sur un projet non-home de la page Projets (dérogation #490) | `test_accept_works_on_a_non_home_project_even_when_another_is_home` (HTTP direct) et, par le clic dans Projets, `tests/e2e/test_workspace_piloter_proposal_gaps.py::test_accepter_une_proposition_depuis_un_projet_qui_n_est_pas_le_projet_de_lancement` | oui |
| Refuser une proposition | `[data-proposal] .btn` « Refuser » ou « Ignorer » | `proposalRow` | `POST /api/workspace/proposals/<slug>/reject` | disparaît de la liste « en attente » | `test_lister_accepter_et_refuser_une_proposition` | oui |
| Ouvrir le fichier (proposition `repair`) | `[data-proposal] .btn` « Ouvrir le fichier » | `ctx.goto('source', {file, line})` | — | ouvre le fichier citant à la ligne | `tests/e2e/test_workspace_piloter_proposal_gaps.py::test_ouvrir_le_fichier_d_une_reparation_selectionne_la_ligne_citee` | oui |
| Ligne d'agent (table) | `tr` | `onSelect(agent.name)` | `GET /api/workspace/agents` | ouvre l'inspecteur agent | `test_la_vue_expose_la_clause_d_emploi_et_la_couche` | oui |
| Sauver la clause d'emploi | `.btn` « Sauver » (clause) | `saveClauseBtn.click` | `POST /api/workspace/agents/<name>/fields` | succès + refus champ inconnu | `test_modifier_la_clause_d_emploi_et_les_outils`, `test_un_champ_non_modifiable_est_refuse` | oui |
| Sauver les outils | `.btn` « Sauver » (outils) | `saveToolsBtn.click` | idem | succès + outil inconnu refusé | `test_un_outil_inconnu_est_refuse_sans_toucher_le_disque` | oui |
| Sauver le contexte | `.btn` « Sauver » (contexte) | `saveContextBtn.click` | idem | succès + chemin inexistant refusé | `test_un_contexte_existant_est_accepte_et_efface_ensuite`, `test_un_contexte_inexistant_sur_disque_est_refuse_avec_le_message_de_collect` | oui |
| Assigner un skill | `.btn` « Assigner » | `assignBtn.click` | `POST /api/workspace/agents/<name>/skill` `{action:"assign"}` | crée l'override | `test_assigner_un_skill_cree_l_override_vu_par_le_diagnostic` | oui |
| Retirer un skill | `.chip` bouton retrait | `remove.click` | idem `{action:"remove"}` | override disparaît | `test_retirer_le_skill_fait_disparaitre_le_chip_et_la_declaration` | oui |
| Créer un projet | `.btn` « Créer » (Projets) | `createBtn.click` | `POST /api/projects/create` | succès, apparaît dans la liste | `test_creating_a_project_from_the_fleet_makes_it_appear` | oui |
| Créer un projet | idem | idem | idem | chemin déjà existant → 409 refusé | `test_creating_a_project_on_an_existing_path_is_refused` | oui |
| Créer un projet | idem | idem | idem | archétype inconnu / chemin hors racines → 400/403 | `test_refuses_an_unknown_archetype_before_writing`, `test_refuses_a_path_outside_allowed_roots` (route directe, `tests/unit/cli/test_cmd_cockpit_create_project.py` — correction : marqué à tort « non » dans la première version de cette matrice) | oui |
| Wizard — lancer une étape | `.btn` « Lancer » (wizard) | `runBtn.click` | `POST /api/setup` | succès bout en bout | `test_wizard_initializes_a_blank_project_end_to_end` | oui |
| Wizard — repli (fallback) | `.btn` (fallback) | `fallbackBtn.click` | `POST /api/setup` | plan écrit + commande à copier sans rien exécuter ; refus du serveur lisible, bouton réactivé | `tests/e2e/test_workspace_piloter_setup_wizard.py::test_wizard_fallback_rend_la_commande_sans_rien_executer`, `tests/e2e/test_workspace_piloter_setup_wizard.py::test_wizard_fallback_en_erreur_est_refuse_lisiblement` | oui |

### Espace : Réglages › Parcours

| Contrôle | Sélecteur | Handler | Route | État | Test(s) | Couvert |
|---|---|---|---|---|---|---|
| Vue (Carte/Board/Liste) | `#view-seg button` | `setView` | — | bascule visuelle + contenu | `test_concevoir_view_seg_bascule_correctement`, `test_la_vue_liste_montre_les_six_colonnes_de_la_spec`, `test_la_vue_board_groupe_par_genre` | oui |
| Vue — état vide | `#view-seg button` | idem | `GET /api/workspace/blueprints` (vide) | 3 boutons visibles mais désactivés | `test_concevoir_etat_vide_montre_la_commande_et_desactive_les_vues` | oui |
| Carte de container (clic) | `.card`/`tr` | `selectContainer(id)` | `GET /api/blueprints/<id>` | remplit l'inspecteur | `test_la_selection_d_un_container_remplit_l_inspecteur` | oui |
| Carte de container (double-clic) | idem | `zoomToWorkflow(id)` | idem + validate/simulate | dessine le graphe niveau Workflow | `test_le_double_clic_zoome_sur_le_workflow_et_dessine_le_graphe` | oui |
| Carte de container (clavier `Enter`) | idem | idem | idem | même effet au clavier | `tests/e2e/test_workspace_concevoir_navigation.py::test_entree_sur_une_carte_ouvre_le_workflow` | oui |
| Carte projet (Projets) | `.card` | `location.search = '?project='+slug` | rechargement | choisir un projet ouvre sa fiche, par son nom (le zoom Flotte/Projet a quitté Parcours, P31) | `tests/e2e/test_workspace_coque_p31.py::test_choisir_un_projet_ouvre_sa_fiche_nom_et_non_slug` | oui |
| Ouvrir le workflow (bouton) | `.btn` « Ouvrir le workflow → » (inspecteur) | `zoomToWorkflow(id)` | idem | équivalent bouton du double-clic | `tests/e2e/test_workspace_concevoir_navigation.py::test_le_bouton_ouvrir_le_workflow_de_l_inspecteur_equivaut_au_double_clic` | oui |
| Valider (bouton) | `.btn` « Valider » | `runValidate` | `POST /api/blueprints/<id>/validate` | verdict écrit dans le dock Problèmes | `test_valider_ecrit_le_verdict_dans_le_dock_problemes` | oui |
| Simuler (bouton) | `.btn` « Simuler » | `runSimulate` | `POST /api/blueprints/<id>/simulate` | verdict écrit dans le dock Problèmes ; refus du serveur dit (`simulation refusée`) | `tests/e2e/test_workspace_concevoir_navigation.py::test_simuler_ecrit_le_verdict_dans_le_dock_problemes`, `tests/e2e/test_workspace_concevoir_navigation.py::test_simuler_refuse_est_dit_dans_le_dock` | oui |
| Compiler (bouton) | `.btn` « Compiler » | `runCompile` | `POST /api/blueprints/<id>/compile` | artefact nommé, câblée sur le cockpit depuis #546 (manquait — même défaut que `PUT` avant #543) | `tests/unit/cli/test_cmd_cockpit_blueprint_writes.py` | oui |
| Bibliothèque (rail 2 / bouton toolbar) | `.rail-btn`/`btnLib` | ouvre/ferme `state.paletteOpen` | `GET /api/primitives` | 7 primitives listées | `test_la_bibliotheque_de_noeuds_liste_les_sept_primitives`, `test_le_raccourci_2_du_rail_ouvre_la_bibliotheque_de_noeuds` | oui |
| Primitive de la Bibliothèque (clic) | `.cv-prim` | `addNode(name)` | `PUT /api/blueprints/<id>` via le bouton « Enregistrer » (corrigé par #535 — n'écrit plus automatiquement) | nœud ajouté au brouillon, indicateur « modifié », persiste après « Enregistrer » + rechargement | `test_ajouter_un_noeud_affiche_modifie_non_enregistre`, `test_enregistrer_apres_ajout_de_noeud_persiste_apres_rechargement` | oui |
| Enregistrer (bouton toolbar, nouveau — #535) | `.cv-toolbar button` « Enregistrer » | `saveBlueprint()` | `PUT /api/blueprints/<id>` | désactivé sans modification, écrit et retire l'indicateur « modifié » | `test_enregistrer_apres_ajout_de_noeud_persiste_apres_rechargement` | oui |
| Changer de blueprint avec modifications non enregistrées (nouveau — #535) | `.cv-card` double-clic | `zoomToWorkflow(id)` | — | confirmation avant d'écraser le brouillon (même mécanisme que Fichiers) | `test_changer_de_blueprint_avec_des_modifications_non_enregistrees_demande_confirmation` | oui |
| Nœud du graphe (clic) | `.node`/box | `selectedNodeId = id` | — | sélection + 4 onglets inspecteur | `test_le_niveau_noeud_montre_un_inspecteur_a_quatre_onglets` | oui |
| Nœud du graphe (double-clic) | idem | `zoomToNode(id)` | — | zoom niveau Nœud | `tests/e2e/test_workspace_concevoir_navigation.py::test_le_double_clic_sur_un_noeud_zoome_au_niveau_noeud` | oui |
| Nœud du graphe (clavier `Enter`) | idem | idem | — | équivalent clavier | `tests/e2e/test_workspace_concevoir_navigation.py::test_entree_sur_un_noeud_zoome_au_niveau_noeud` | oui |
| Onglet nœud (4 onglets) | `.tab` inspecteur nœud | change `_cvTab` | — | contenu change par onglet | `test_les_quatre_onglets_du_noeud_changent_le_contenu_affiche` | oui |
| Aucun texte sous le plancher sombre | — | — | — | contraste/tailles du graphe | `test_aucun_texte_du_graphe_sous_le_plancher_dark` | oui |
| Rail « Preuves » depuis Parcours | `.rail-btn[data-panel=evidence]` | `togglePanel('evidence')` (corrigé par #534/PR #539, `evidence` tenu par la coque) | `GET /api/workspace/evidence` | ouvre le panneau Preuves comme dans les cinq autres espaces | `test_le_raccourci_3_ouvre_les_preuves_depuis_l_espace_par_defaut` (couvre le comportement générique, pas un test dédié à Parcours) | oui |
| Zoom Parcours/Workflow/Nœud | `#zoom-seg button` | `setZoom` | — | 3 niveaux depuis P31 (Flotte et Projet ont quitté le zoom) ; « Workflow » charge le blueprint sélectionné d'un simple clic (corrigé : restait sur « Chargement… ») | `tests/e2e/test_workspace_concevoir_zoom.py::test_les_segments_du_zoom_changent_de_niveau`, `tests/unit/test_concevoir_zoom_source.py::test_chaque_segment_du_zoom_passe_par_pick_zoom`, `tests/unit/test_concevoir_zoom_source.py::test_pick_zoom_charge_le_blueprint_selectionne_avant_workflow` | oui |
| Trois vues au niveau Projet | `#view-seg` | — | — | présence des 3 vues | `test_les_trois_vues_sont_proposees_au_niveau_projet` | oui |
| Blueprint réel s'ouvre | — | `mount` | `GET /api/workspace/blueprints` | rend un blueprint réel, jamais démo | `test_concevoir_s_ouvre_sur_le_blueprint_reel_du_projet` | oui |

### Espace : Travail

| Contrôle | Sélecteur | Handler | Route | État | Test(s) | Couvert |
|---|---|---|---|---|---|---|
| Vue (Carte/Liste/Board) | `#view-seg button` | `setView` | `GET /api/workspace/tasks` | bascule, Board par défaut | `test_executer_propose_trois_vues_et_le_board_par_defaut`, `test_executer_view_seg_bascule_correctement` | oui |
| Vue — état vide | `#view-seg button` | idem | idem (0 tâche) | 4 vues visibles mais désactivées | `test_executer_etat_vide_montre_la_commande_et_desactive_les_vues` | oui |
| Carte de tâche (clic/Enter) | `.card` | `onSelect(id)` | `GET /api/workspace/tasks/<id>` | ouvre l'inspecteur | (via `test_executer_l_inspecteur_ne_montre_pas_de_rappel_vide`) | oui |
| Bouton d'action rapide sur carte | `.btn` (carte) | `onSelect` + `stopPropagation` | idem | ne déclenche pas le clic parent | `tests/e2e/test_workspace_executer_inspector_gaps.py::test_les_boutons_d_action_rapide_d_une_carte_ne_propagent_pas_le_clic`, `tests/e2e/test_workspace_executer_inspector_gaps.py::test_un_clic_sur_la_carte_elle_meme_selectionne_la_tache` | oui |
| Ligne de tâche (Liste) | `tr` | `onSelect(id)` | idem | ouvre l'inspecteur | `tests/e2e/test_workspace_executer_inspector_gaps.py::test_cliquer_une_ligne_de_la_liste_ouvre_la_tache_dans_l_inspecteur` | oui |
| Filtre timeline — source | `select` (source) | `timelineFilter.source` | `GET /api/workspace/tasks/<id>/trace` | filtre affiché | `test_executer_timeline_montre_dispatch_et_refus_et_se_filtre_par_source` | oui |
| Filtre timeline — gravité | `select` (gravité) | `timelineFilter.gravite` | idem | filtre affiché | `tests/e2e/test_workspace_executer_inspector_gaps.py::test_le_filtre_de_gravite_ne_garde_que_les_causes` | oui |
| Bouton Timeline | `.btn` « Timeline » | `onTimeline(taskId)` | idem | ouvre le dock Traces | `test_executer_timeline_montre_dispatch_et_refus_et_se_filtre_par_source` | oui |
| Réaliser (transition de gate) | `.btn.pri` « Réaliser » | `taskAction(id, action)` | `POST /api/workspace/tasks/<id>/{claim,move,block,close}` | succès (transition) | `test_executer_un_move_reussi_deplace_la_carte_puis_un_claim_est_refuse` | oui |
| Réaliser (transition de gate) | idem | idem | idem | refusé (`blocked:true`, preuve manquante) | `test_executer_un_move_reussi_deplace_la_carte_puis_un_claim_est_refuse` | oui |
| Réaliser — projet enrôlé cockpit | idem | idem | idem | bouton actif, texte « Réaliser : … » (lot 1 : plus de verrou hors projet d'ouverture) | `test_cockpit_autorise_les_ecritures_d_executer` | oui |
| Champ « raison du blocage » | `input` (blocked) | valeur passée à `block` | `POST .../block` | requis pour la transition `blocked` | `tests/e2e/test_workspace_executer_inspector_gaps.py::test_bloquer_sans_raison_est_refuse_et_ne_bouge_pas_la_tache`, `tests/e2e/test_workspace_executer_inspector_gaps.py::test_bloquer_avec_une_raison_passe_la_tache_en_bloquee`, `tests/unit/cli/test_cmd_cockpit_workspace_errors.py::test_bloquer_sans_raison_est_un_400_et_ne_bouge_pas_la_tache` (HTTP) | oui |
| Board — changement de projet | — | `mount` re-fetch | `GET /api/workspace/tasks` | board se recharge par projet | `test_executer_le_board_change_quand_on_change_de_projet` | oui |
| Review sans evidence pack | — | affichage refus | `GET /api/workspace/tasks/<id>` | nomme l'artefact manquant | `test_executer_review_sans_evidence_pack_est_refuse_et_nomme_l_artefact` | oui |
| Anneau de porte d'une carte (`expected_evidence` en pastilles avant #915) | `[data-role='proof']` | affichage seul | — | « n/m » conditions de passage réunies, titre nommant la colonne suivante | `tests/e2e/test_workspace_executer_inspector_gaps.py::test_la_carte_rend_la_progression_de_sa_porte_en_anneau` | oui |
| Colonnes de gate (bandeau) | `.ex-col-gate` | affichage seul | — | nomme les preuves requises par colonne | `tests/e2e/test_workspace_executer_inspector_gaps.py::test_le_bandeau_de_colonne_nomme_les_preuves_requises`, `tests/e2e/test_workspace_executer_inspector_gaps.py::test_une_colonne_sans_preuve_declaree_le_dit`, `tests/e2e/test_workspace_executer_inspector_gaps.py::test_une_colonne_repliee_du_board_4_nomme_ses_colonnes` | oui |
| Migrer les tâches (ADR-007, #559) | `button` « Migrer les tâches » (état vide) | `migrateStandardTasks()` | `POST /api/workspace/tasks/migrate-standard` | board sans ledger enrôlé → bouton visible, migration réelle, board recharge | `test_executer_etat_non_migre_propose_le_bouton_migrer_les_taches` | oui |
| Finition (lecture seule, lot 4.3, #561) | `.ex-insp-block` (inspecteur) | affichage seul | `GET /api/workspace/tasks/<id>` | absente tant que non posée, sinon libellé (Maquette/Peaufinée) | `test_task_view_expose_le_champ_finition_en_lecture_seule` (unitaire, pas d'e2e : aucun chemin d'écriture avant le lot 4.3) | oui |

### Espace : Mémoire › Journal

| Contrôle | Sélecteur | Handler | Route | État | Test(s) | Couvert |
|---|---|---|---|---|---|---|
| Vue (Runtime/Activité) | `#view-seg button` | `setView` (callback repassé à chaque `draw`, bug historique corrigé) | `GET /api/otel`, `/api/workspace/flows/runs`, `/api/events/log` | bascule visuelle + contenu | `test_observer_view_seg_bascule_correctement` | oui |
| Vue Activité — jamais muette | idem | idem | idem | jamais un écran vide silencieux | `test_observer_activite_ne_reste_jamais_muet` | oui |
| Span OTel (ligne, clic) | `tr` | `onSelect(span)` | `GET /api/otel` | sélection dans l'inspecteur | `tests/e2e/test_workspace_observer_selection.py::test_le_clic_sur_un_span_lent_le_montre_dans_l_inspecteur`, `tests/e2e/test_workspace_observer_selection.py::test_un_span_en_erreur_affiche_son_message` | oui |
| Ligne d'agent (« Traces par agent », clic) | `.ob-bar-row` | `onSelect(list[0])` | `GET /api/otel` | sélectionne le premier span de l'agent | `tests/e2e/test_workspace_observer_selection.py::test_la_ligne_d_un_agent_selectionne_son_premier_span` | oui |
| Bouton « Voir la timeline de <tâche> » (inspecteur de span) | `.btn` | `goto('executer', {task, view:'timeline'})` | — | navigue vers Travail sur la Chronologie ; absent sans `grimoire.task_id` | `tests/e2e/test_workspace_observer_selection.py::test_voir_la_timeline_d_une_tache_ouvre_executer_sur_la_timeline`, `tests/e2e/test_workspace_observer_selection.py::test_le_clic_sur_un_span_lent_le_montre_dans_l_inspecteur` (absence du bouton) | oui |
| Run de flow visible sans TraceLedger | — | `mount` | `GET /api/workspace/flows/runs` | affiche le run même TraceLedger vide | `test_observer_montre_le_run_de_flow_meme_traceledger_vide` | oui |
| Sans trace — bloc vide unique | — | `mount` | toutes routes vides | un seul bloc vide, 0 erreur console | `test_observer_sans_trace_rend_un_seul_bloc_vide_sans_erreur_console` | oui |
| Aucune donnée de démo | — | — | — | jamais le mot « démo » | `test_chaque_espace_s_ouvre_sur_un_projet_reel` (paramétré) | oui |

### Espace : Mémoire › Recherche

| Contrôle | Sélecteur | Handler | Route | État | Test(s) | Couvert |
|---|---|---|---|---|---|---|
| Écran d'entrée = recherche (P24), sans onglets Store / Graphe / Couches | `.kn-searchbar input` | `mount` | `GET /api/workspace/memory/entries` | filtres Type, Source, Projet, Date | `tests/e2e/test_workspace_savoir_p24.py::test_l_ecran_d_entree_est_la_recherche_avec_ses_filtres`, `tests/e2e/test_workspace_memoire_overview.py::test_memoire_s_ouvre_sur_la_recherche_sans_onglets_de_vue`, `tests/e2e/test_workspace_lot4_spaces.py::test_memoire_s_ouvre_sur_la_recherche` | oui |
| Filtre projet multiple (portée « Tous les projets ») | `.kn-filters fieldset` (Projet) | `refresh` | `GET /api/workspace/memory/search?projects=` | un projet décoché disparaît des résultats | `tests/e2e/test_workspace_savoir_p24.py::test_les_filtres_type_projet_et_remplacees`, `tests/e2e/test_workspace_memoire_overview.py::test_switching_to_all_projects_offers_a_multiple_project_filter` | oui |
| Filtres Type, « Inclure les décisions remplacées » | `.kn-filters input` | `refresh` | idem | les copies de code et de tâches sont décochées par défaut ; la remplacée dit « remplacée par … » | `tests/e2e/test_workspace_savoir_p24.py::test_les_filtres_type_projet_et_remplacees` | oui |
| Filtre Date (période) | `select[aria-label='Période']` | `refresh` | `GET /api/workspace/memory/entries?since=` | filtre serveur | `tests/e2e/test_workspace_savoir_p24.py::test_la_periode_passe_au_serveur_et_filtre_les_dates` | oui |
| Recherche (Entrée clavier) | `.kn-searchbar input` keydown | `run` | `GET /api/workspace/memory/search` | classée par rang fusionné (RRF) ; puce projet, type, date, provenance, supersession | `tests/e2e/test_workspace_memoire_fleet_states.py::test_la_touche_entree_lance_la_recherche`, `tests/e2e/test_workspace_memoire_overview.py::test_cross_project_search_labels_the_matching_project_only` | oui |
| Recherche — requête vide | idem | idem | aucune recherche | la liste des entrées reste | `tests/e2e/test_workspace_memoire_fleet_states.py::test_une_requete_vide_n_appelle_pas_la_recherche` | oui |
| Résultat (clic) | `.kn-res` | `select` | `GET /api/workspace/memory/entry` | détail : badges type et état, Décidé le, Par, Remplace, Tâche liée, historique | `tests/e2e/test_workspace_memoire_fleet_states.py::test_le_clic_sur_un_resultat_l_ouvre_dans_le_detail`, `tests/e2e/test_workspace_savoir_p24.py::test_le_detail_montre_provenance_et_chaine` | oui |
| Résultat (clavier Enter/Espace) | idem | idem | — | équivalent clavier | `tests/e2e/test_workspace_memoire_fleet_states.py::test_le_clavier_ouvre_un_resultat_dans_le_detail` | oui |
| Emplacement partagé, portée Projet X | `.kn-note[data-note='others']` | `drawResults` | `GET /api/workspace/memory/entries`, `/entry` | les entrées des autres projets du même store : comptes seulement, jamais de contenu | `tests/e2e/test_workspace_savoir_p24.py::test_en_portee_projet_les_entrees_de_l_autre_projet_ne_sont_que_comptees` | oui |
| Supprimer… (confirmation dans la page) | `#inspector-body .kn-confirm` | `confirmDelete` | `POST /api/memory` (`delete`) | « Entrée supprimée. » sur place ; absent hors du projet servi | `tests/e2e/test_workspace_savoir_p24.py::test_la_suppression_se_confirme_dans_la_page`, `tests/e2e/test_workspace_savoir_p24.py::test_hors_du_projet_servi_la_suppression_n_est_pas_proposee` | oui |
| Corriger › Étiquettes (aperçu avant/après) | `#inspector-body .kn-gesture` | `openGesture` | `POST /api/memory` (`gesture: tags`, `preview` puis `apply`) | aperçu des étiquettes avant/après, « Étiquettes corrigées. » sur place, journal `update_tags` | `tests/e2e/test_workspace_memoire_p34.py::test_corriger_les_etiquettes_avec_apercu_puis_annuler_depuis_l_historique` | oui |
| Marquer remplacée… (raison exigée) | `#inspector-body .kn-gesture select[name='replacement']` | `openGesture` | `POST /api/memory` (`gesture: supersede`) | sans raison : refus sur place, rien d'écrit ; journal `supersede` | `tests/e2e/test_workspace_memoire_p34.py::test_marquer_remplacee_exige_une_raison_et_s_annule` | oui |
| Corriger › Retirer, Rendre au service… | `.kn-gesture .seg button` (Retirer) | `openGesture` | `POST /api/memory` (`gesture: retract`, `unretract`) | état « retirée », l'entrée reste ouverte ; journal `retract` | `tests/e2e/test_workspace_memoire_p34.py::test_retirer_avec_raison_puis_rendre_au_service_depuis_l_historique` | oui |
| Corriger › Fusionner | `.kn-gesture input[type='checkbox']` | `openGesture` | `POST /api/memory` (`gesture: merge`) | aperçu par entrée en jeu ; `update` de la survivante puis `supersede` des autres | `tests/e2e/test_workspace_memoire_p34.py::test_fusionner_met_a_jour_la_survivante_puis_remplace_les_autres` | oui |
| Corriger › Source (tâche, session, fichier et ligne, commit) | `.kn-gesture select[name='source-kind']` | `openGesture` | `POST /api/memory` (`gesture: source`) | « Source rattachée : … » ; fichier haché, fraîcheur recalculée | `tests/e2e/test_workspace_memoire_p34.py::test_rattacher_une_source_tache_session_fichier_et_ligne_commit` | oui |
| Historique › Annuler… | `#inspector-body .kn-hist .kn-undo` | `historyList` | `POST /api/memory` (`gesture: undo`) | aperçu de l'annulation puis application ; l'annulation se défait à son tour | `tests/e2e/test_workspace_memoire_p34.py::test_corriger_les_etiquettes_avec_apercu_puis_annuler_depuis_l_historique`, `tests/e2e/test_workspace_memoire_p34.py::test_marquer_remplacee_exige_une_raison_et_s_annule` | oui |
| Aperçu périmé | `.kn-gesture .action-status[data-tone='bad']` | `apply` | `POST /api/memory` (409, `stale`) | refus sur place, aperçu recalculé (version des entrées) | `tests/e2e/test_workspace_memoire_p34.py::test_un_apercu_perime_est_refuse_puis_recalcule` | oui |
| Projection › Corriger la source | `#inspector-body .kn-fix[data-fix='source']` | `sourceFix` | — (navigation vers Fichiers ou Travail) | aucun geste d'édition ; commande de régénération à copier | `tests/e2e/test_workspace_memoire_p34.py::test_une_projection_montre_corriger_la_source` | oui |
| Gestes hors du projet servi | `.kn-note[data-note='readonly']` | `drawDetail` | `POST /api/memory` (403 hors projet servi) | gestes absents, raison écrite | `tests/e2e/test_workspace_memoire_p34.py::test_hors_du_projet_servi_les_gestes_sont_absents_avec_leur_raison`, `tests/unit/cli/test_cmd_cockpit_memory_gestures.py::test_another_project_is_read_only_even_for_a_preview` | oui |
| Projet illisible ou non initialisé | `.kn-note[data-note='failed']` | `drawResults` | `memory/search`, `memory/entries` (`reason`) | motif nommé, jamais un zéro muet | `tests/e2e/test_workspace_memoire_fleet_states.py::test_un_projet_illisible_est_nomme_avec_son_motif`, `tests/e2e/test_workspace_memoire_fleet_states.py::test_un_projet_sans_memoire_dit_pourquoi_au_lieu_d_une_liste_vide` | oui |

### Espace : Mémoire › Santé et carte (P25)

| Contrôle | Sélecteur | Handler | Route | État | Test(s) | Couvert |
|---|---|---|---|---|---|---|
| Segmenté de Mémoire : Santé et carte, Recherche, Journal ; entrée par la Recherche | `#section-tabs [data-section='sante']` | `goto` | — | aucune vue qui ne marche pas encore | `tests/e2e/test_workspace_sante_p25.py::test_le_segmente_de_savoir_et_l_entree_par_la_recherche` | oui |
| Carte « Santé de la mémoire » | `.sm-crit[data-criterion]` | `load` | `GET /api/workspace/memory/quality` | chaque critère en échec / réussi / inconnu avec sa mesure ; projet en alerte | `tests/e2e/test_workspace_sante_p25.py::test_la_sante_rend_chaque_critere_et_le_projet_sort_en_alerte` | oui |
| File d'hygiène : aperçu puis commande à copier | `.sm-hyg button[aria-expanded]`, `.sm-preview` | `toggle` | idem | ce qui sera touché, export avant purge, « Commande copiée » sur place | `tests/e2e/test_workspace_sante_p25.py::test_le_geste_passe_par_un_apercu_puis_la_commande_a_copier` | oui |
| Alerte mémoire dans À traiter | `.at-row[data-kind='memory_quality']` | `open` | `GET /api/workspace/attention` | l'action ouvre la Santé sur le constat, aperçu ouvert | `tests/e2e/test_workspace_sante_p25.py::test_a_traiter_montre_l_alerte_memoire_et_ouvre_la_sante` | oui |

### Espace : Réglages › Fichiers

| Contrôle | Sélecteur | Handler | Route | État | Test(s) | Couvert |
|---|---|---|---|---|---|---|
| Étage (dossier racine) | `dirBtn` | ouvre/ferme | `GET /api/workspace/files?tier=` | 3 étages listés | `test_l_espace_source_liste_les_trois_etages` | oui |
| Fichier (ligne, clic) | `.sr-tree-file` | `openFile` | `GET /api/workspace/file?path=` | ouvre, bandeau lecture seule si étage kit | `test_ouvrir_un_fichier_du_kit_montre_le_bandeau_lecture_seule` | oui |
| Prendre un override | `.sr-banner .btn.pri` | `createOverrideAndOpen` | `POST /api/workspace/file/override` | crée puis rend éditable | `test_editer_un_fichier_du_kit_cree_l_override_diffuse_et_laisse_doctor_vert` | oui |
| Enregistrer (bouton) | `.btn` « Enregistrer » | `saveCurrent` | `POST /api/workspace/file/write` | succès | `test_l_enregistrement_reste_fonctionnel_avec_l_editeur_colore` | oui |
| Enregistrer — conflit/étage non éditable | idem | idem | idem | 403 nommant l'override à créer | `tests/e2e/test_workspace_source_save_refusals.py::test_enregistrer_vers_l_etage_kit_est_refuse_et_nomme_l_override`, `tests/unit/cli/test_cmd_cockpit_workspace_errors.py::test_ecrire_dans_l_etage_kit_est_un_403_qui_nomme_l_override` (HTTP) | oui |
| Enregistrer — fichier hors racine | idem | idem | idem | chemin refusé (`WorkspacePathError`) | `tests/e2e/test_workspace_source_save_refusals.py::test_enregistrer_hors_de_la_racine_est_refuse`, `tests/unit/cli/test_cmd_cockpit_workspace_errors.py::test_ecrire_hors_de_la_racine_est_un_403_et_n_ecrit_rien` (HTTP) | oui |
| Onglet inspecteur (Fichier/Usage/Historique) | `.tab` | change `inspectorTab` | `GET /api/workspace/file/{usage,history}` | contenu par onglet | `test_l_inspecteur_expose_fichier_usage_et_historique` | oui |
| Console — commande autorisée | `input` console | `keydown` → exécute | `POST /api/workspace/command` | sortie affichée | `test_la_console_execute_grimoire_status_et_refuse_rm` | oui |
| Console — commande refusée (`rm`) | idem | idem | idem | refus explicite | `test_la_console_execute_grimoire_status_et_refuse_rm` | oui |
| Colorisation syntaxique | — | `source-editor.js` | — | tokens visibles | `test_la_colorisation_est_visible` | oui |
| Diagnostic sur chemin mort | — | éditeur | `GET /api/workspace/language` | souligné + message | `test_un_diagnostic_apparait_sur_un_chemin_mort` | oui |
| Complétion (agent) | — | éditeur | `GET /api/workspace/language?line&col` | insertion au choix | `test_la_completion_d_un_agent_s_insere` | oui |
| Infobulle glossaire depuis l'éditeur | — | éditeur | `GET /api/workspace/glossary` | ouverture bulle | `test_l_infobulle_du_glossaire_s_ouvre_depuis_l_editeur` | oui |
| Bouton Suggérer — aide permanente | `.sr-assist-help` | affichage | `GET /api/workspace/assist` | visible sans survol | `test_suggerer_a_une_aide_permanente_visible_sans_survol` | oui |
| Bouton Suggérer — indisponible | `.sr-assist-btn` | `disabled` | idem (`available:false`) | statut lisible sans survol, raison affichée | `test_suggerer_indisponible_est_lisible_sans_survol` | oui |
| Bouton Suggérer — clic (insérer) | `.sr-assist-btn` | `insérer` | `POST /api/workspace/assist` | aperçu + diagnostics recalculés | `test_suggerer_affiche_l_apercu_et_inserer_recalcule_les_diagnostics` | oui |
| Bouton Suggérer — pendant chargement | idem | `disabled` puis réactivé | idem (`loading:true`) | désactivé puis réactivé | `test_bouton_desactive_pendant_le_chargement_puis_reactive` | oui |

### Espace : Contrôles × états (coque)

Lot E (#536) : chaque primitive de `shell.css` croisée avec chaque état qui
s'y applique, rendue dans la surface que la feuille suppose et mesurée dans
les deux thèmes par `tests/e2e/test_workspace_control_states.py` (état forcé
par CDP `CSS.forcePseudoState` ou par attribut) et, sur les valeurs
déclarées, par `tests/unit/test_workspace_control_states.py`. Les états sans
règle propre (survol du rail, de l'épingle, du segment, du select) rendent
comme l'état normal et sont mesurés tels quels. Le lien en ligne est exempté
de la cible de 24 px (WCAG 2.5.8) ; sa couleur est celle du navigateur
(`color-scheme`), mesurée ≥ 4,5:1 dans les deux thèmes mais hors tokens. Le
chargement est un squelette décoratif plus un `.sr-only` : seule la présence
du texte lecteur d'écran est vérifiée. Deux paires trouvées défaillantes et
corrigées : `select` natif rendu à 21 px (cible 24 px) et placeholder à
3,55:1 en sombre (encre du navigateur) — captures avant/après dans le
rapport du lot.

| Contrôle | Surface hôte | État | Mesure | Thèmes | Test(s) | Couvert |
|---|---|---|---|---|---|---|
| `btn` | `#canvas` | normal (`—`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[btn-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `btn` | `#canvas` | survol (`hover`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[btn-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `btn` | `#canvas` | focus visible (`focus, focus-visible`) | contraste ≥ 4,5:1 ; cible ≥ 24 px ; anneau visible ≥ 3:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[btn-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `btn` | `#canvas` | actif (`aria-pressed=true`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[btn-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `btn` | `#canvas` | désactivé (`disabled=∅`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[btn-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `btn` | `#canvas` | chargement (`aria-busy=true`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[btn-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `btn.pri` | `#canvas` | normal (`—`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[btn.pri-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `btn.pri` | `#canvas` | survol (`hover`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[btn.pri-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `btn.pri` | `#canvas` | focus visible (`focus, focus-visible`) | contraste ≥ 4,5:1 ; cible ≥ 24 px ; anneau visible ≥ 3:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[btn.pri-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `btn.pri` | `#canvas` | désactivé (`disabled=∅`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[btn.pri-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `btn.pri` | `#canvas` | chargement (`aria-busy=true`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[btn.pri-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `btn.on` | `#canvas` | normal (`—`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[btn.on-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `btn.on` | `#canvas` | survol (`hover`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[btn.on-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `btn.on` | `#canvas` | focus visible (`focus, focus-visible`) | contraste ≥ 4,5:1 ; cible ≥ 24 px ; anneau visible ≥ 3:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[btn.on-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `btn.on` | `#canvas` | désactivé (`disabled=∅`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[btn.on-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `chip` | `#docbar` | normal (`—`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[chip-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `chip` | `#docbar` | survol (`hover`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[chip-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `chip` | `#docbar` | focus visible (`focus, focus-visible`) | contraste ≥ 4,5:1 ; cible ≥ 24 px ; anneau visible ≥ 3:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[chip-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `chip` | `#docbar` | désactivé (`disabled=∅`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[chip-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `chip.pill.ok` | `#docbar` | normal (`—`) | contraste ≥ 4,5:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[chip.pill.ok-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `chip.pill.warn` | `#docbar` | normal (`—`) | contraste ≥ 4,5:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[chip.pill.warn-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `chip.pill.bad` | `#docbar` | normal (`—`) | contraste ≥ 4,5:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[chip.pill.bad-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `chip.pill.acc` | `#docbar` | normal (`—`) | contraste ≥ 4,5:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[chip.pill.acc-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `chip.pill.s1` | `#docbar` | normal (`—`) | contraste ≥ 4,5:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[chip.pill.s1-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `chip.pill.s2` | `#docbar` | normal (`—`) | contraste ≥ 4,5:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[chip.pill.s2-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `chip.pill.s3` | `#docbar` | normal (`—`) | contraste ≥ 4,5:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[chip.pill.s3-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `select` | `#canvas` | normal (`—`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[select-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `select` | `#canvas` | survol (`hover`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[select-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `select` | `#canvas` | focus visible (`focus, focus-visible`) | contraste ≥ 4,5:1 ; cible ≥ 24 px ; anneau visible ≥ 3:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[select-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `select` | `#canvas` | désactivé (`disabled=∅`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[select-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `input` | `#canvas` | normal (`—`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[input-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `input` | `#canvas` | survol (`hover`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[input-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `input` | `#canvas` | focus visible (`focus, focus-visible`) | contraste ≥ 4,5:1 ; cible ≥ 24 px ; anneau visible ≥ 3:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[input-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `input` | `#canvas` | désactivé (`disabled=∅`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[input-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `input` | `#canvas` | erreur (`aria-invalid=true`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[input-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `input.vide` | `#canvas` | normal (`—`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[input.vide-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `input.vide` | `#canvas` | focus visible (`focus, focus-visible`) | contraste ≥ 4,5:1 ; cible ≥ 24 px ; anneau visible ≥ 3:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[input.vide-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `.input` | `.panel-body` | normal (`—`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[.input-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `.input` | `.panel-body` | focus visible (`focus-within`) | contraste ≥ 4,5:1 ; cible ≥ 24 px ; anneau visible ≥ 3:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[.input-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `lien` | `#canvas` | normal (`—`) | contraste ≥ 4,5:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[lien-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `lien` | `#canvas` | survol (`hover`) | contraste ≥ 4,5:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[lien-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `lien` | `#canvas` | focus visible (`focus, focus-visible`) | contraste ≥ 4,5:1 ; anneau visible ≥ 3:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[lien-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `lien.panneau` | `.panel-body` | normal (`—`) | contraste ≥ 4,5:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[lien.panneau-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `lien.panneau` | `.panel-body` | survol (`hover`) | contraste ≥ 4,5:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[lien.panneau-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `lien.panneau` | `.panel-body` | focus visible (`focus, focus-visible`) | contraste ≥ 4,5:1 ; anneau visible ≥ 3:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[lien.panneau-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `pin` | `.panel-head` | normal (`—`) | icône ≥ 3:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[pin-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `pin` | `.panel-head` | survol (`hover`) | icône ≥ 3:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[pin-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `pin` | `.panel-head` | focus visible (`focus, focus-visible`) | icône ≥ 3:1 ; cible ≥ 24 px ; anneau visible ≥ 3:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[pin-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `pin` | `.panel-head` | actif (`aria-pressed=true`) | icône ≥ 3:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[pin-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `tab` | `#spaces` | normal (`—`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[tab-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `tab` | `#spaces` | survol (`hover`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[tab-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `tab` | `#spaces` | focus visible (`focus, focus-visible`) | contraste ≥ 4,5:1 ; cible ≥ 24 px ; anneau visible ≥ 3:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[tab-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `tab` | `#spaces` | actif (`aria-selected=true`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[tab-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `seg` | `#docbar` | normal (`—`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[seg-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `seg` | `#docbar` | survol (`hover`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[seg-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `seg` | `#docbar` | focus visible (`focus, focus-visible`) | contraste ≥ 4,5:1 ; cible ≥ 24 px ; anneau visible ≥ 3:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[seg-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `seg` | `#docbar` | actif (`aria-pressed=true`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[seg-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `seg` | `#docbar` | désactivé (`disabled=∅`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[seg-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `seg-s` | `#statusbar` | normal (`—`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[seg-s-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `seg-s` | `#statusbar` | focus visible (`focus, focus-visible`) | contraste ≥ 4,5:1 ; cible ≥ 24 px ; anneau visible ≥ 3:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[seg-s-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `seg-s` | `#statusbar` | actif (`aria-pressed=true`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[seg-s-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `seg-s` | `#statusbar` | désactivé (`disabled=∅`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[seg-s-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `rail-btn` | `#rail` | normal (`—`) | icône ≥ 3:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[rail-btn-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `rail-btn` | `#rail` | survol (`hover`) | icône ≥ 3:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[rail-btn-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `rail-btn` | `#rail` | focus visible (`focus, focus-visible`) | icône ≥ 3:1 ; cible ≥ 24 px ; anneau visible ≥ 3:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[rail-btn-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `rail-btn` | `#rail` | actif (`aria-pressed=true`) | icône ≥ 3:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[rail-btn-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `tree` | `.panel-body` | normal (`—`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[tree-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `tree` | `.panel-body` | survol (`hover`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[tree-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `tree` | `.panel-body` | focus visible (`focus, focus-visible`) | contraste ≥ 4,5:1 ; cible ≥ 24 px ; anneau visible ≥ 3:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[tree-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `tree` | `.panel-body` | actif (`aria-current=true`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[tree-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `ev-row` | `.panel-body` | normal (`—`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[ev-row-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `ev-row` | `.panel-body` | survol (`hover`) | contraste ≥ 4,5:1 ; cible ≥ 24 px | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[ev-row-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `ev-row` | `.panel-body` | focus visible (`focus, focus-visible`) | contraste ≥ 4,5:1 ; cible ≥ 24 px ; anneau visible ≥ 3:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[ev-row-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `kbd` | `.panel-head` | normal (`—`) | contraste ≥ 4,5:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[kbd-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `lbl` | `.panel-body` | normal (`—`) | contraste ≥ 4,5:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[lbl-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `empty` | `#canvas` | normal (`—`) | contraste ≥ 4,5:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[empty-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `status.erreur` | `#statusbar` | normal (`—`) | contraste ≥ 4,5:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[status.erreur-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `status.pause` | `#statusbar` | normal (`—`) | contraste ≥ 4,5:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[status.pause-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `tip` | `#canvas` | normal (`—`) | contraste ≥ 4,5:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[tip-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |
| `chargement` | `#canvas` | normal (`—`) | icône ≥ 3:1 | sombre, clair | `test_chaque_etat_du_controle_tient_contraste_cible_et_focus[chargement-*]`, `test_chaque_paire_controle_etat_tient_son_contraste` (unit) | oui |

## Routes API

| Route | Fichier | Code | État de données | Test(s) | Couvert |
|---|---|---|---|---|---|
| GET /api/projects | cmd_cockpit.py:278 | 200 | liste vide / peuplée | `tests/test_cmd_cockpit.py::test_add_and_list` | oui |
| GET /api/fs/browse | cmd_cockpit.py:281 | 200/403/404 | dossier permis (cachés écartés), hors racines, fichier au lieu d'un dossier | `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_browse_liste_les_sous_dossiers_d_un_dossier_permis`, `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_browse_hors_des_racines_autorisees_est_un_403`, `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_browse_d_un_fichier_est_un_404` | oui |
| POST /api/projects/select | cmd_cockpit.py:352 | 200/400/404 | par slug, par chemin historique, projet inconnu, corps non JSON | `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_select_par_slug_retient_le_projet`, `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_select_par_chemin_historique_retrouve_le_slug`, `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_select_d_un_projet_inconnu_est_un_404`, `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_select_avec_un_corps_non_json_est_un_400` | oui |
| POST /api/projects/update | cmd_cockpit.py:372 → project_update.py | 200 (`ok` variable) | `preview-only`, `completed`, `upgraded-checkpoint-pending`, `upgraded-but-failed`, `failed`, verrou concurrent, timeout 600 s | `test_mettre_a_jour_depuis_piloter_ne_repond_pas_404_sur_un_projet_selectionne`, `test_confirmer_depuis_piloter_fait_apparaitre_une_proposition`, `tests/unit/cli/test_cmd_upgrade_flow_run.py` (CLI, pas la route HTTP elle-même) | oui |
| POST /api/projects/update | idem | 404 (projet hors registre), 400 (corps non JSON) ; aperçu tant que `confirm` n'est pas exactement `true` | — | `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_update_d_un_projet_hors_registre_est_un_404`, `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_update_est_un_apercu_tant_que_confirm_n_est_pas_vrai`, `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_update_avec_un_corps_non_json_est_un_400` | oui |
| POST /api/projects/add / scan | cmd_cockpit.py:389 | 200/400/403/404 | scan tronqué (`MAX_SCAN_RESULTS`), le scan n'enrôle jamais | `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_add_enregistre_un_dossier_permis`, `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_add_hors_des_racines_autorisees_est_un_403`, `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_add_d_un_fichier_est_un_404`, `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_add_avec_un_corps_non_json_est_un_400`, `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_scan_propose_sans_enroler`, `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_scan_tronque_a_max_scan_results`, `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_scan_hors_racines_est_un_403_et_racine_fichier_un_404` | oui |
| POST /api/setup / setup/plan | cmd_cockpit.py:423 | 200/400/403/404 | extensions partiellement échouées (200) | `test_wizard_initializes_a_blank_project_end_to_end` | oui |
| POST /api/projects/create | cmd_cockpit.py:451 | 200/400/403/409 | — | `test_creating_a_project_from_the_fleet_makes_it_appear`, `test_creating_a_project_on_an_existing_path_is_refused` | oui |
| POST /api/workspace/* (garde) | cmd_cockpit.py:494 | 403 si `?project=` ne nomme aucun projet ; 404 si le slug est nommé mais inconnu du registre ; 400 si le `project` du corps contredit `?project=` ; lot 5 : `file/write`, `file/override` et `command` pilotent n'importe quel projet ENRÔLÉ comme le projet d'ouverture, sans `confirm_project` (un `confirm_project` résiduel est ignoré) ; traversée de chemin toujours refusée ; le journal `write-guard.jsonl` note toujours le projet visé | — | `test_the_write_guard_refuses_a_foreign_host_exactly_like_update`, `tests/unit/tools/test_cockpit_any_project.py::test_file_write_on_another_enrolled_project_needs_no_confirmation`, `tests/unit/tools/test_cockpit_any_project.py::test_command_on_another_enrolled_project_needs_no_confirmation`, `tests/unit/tools/test_cockpit_any_project.py::test_an_unknown_slug_stays_refused_with_404`, `tests/unit/tools/test_cockpit_any_project.py::test_a_body_project_that_contradicts_the_url_stays_refused_with_400`, `tests/unit/cli/test_cmd_cockpit_multi_project_writes.py::test_une_ecriture_sensible_sur_un_autre_projet_est_acceptee`, `tests/unit/cli/test_cmd_cockpit_multi_project_writes.py::test_la_traversee_de_chemin_reste_refusee`, `tests/unit/cli/test_cmd_cockpit_multi_project_writes.py::test_le_projet_d_ouverture_garde_son_geste` | oui |
| POST /api/blueprints/<id>/validate / simulate | cmd_cockpit.py:534 | 200/400/404 ; `ValueError` d'id malformé non catché ici ; SANS garde d'écriture enrôlée (calcul pur, jamais d'écriture), vérifié avec un vrai handler sur un projet foreign (#546) | erreurs/avertissements dans un 200 | `test_valider_ecrit_le_verdict_dans_le_dock_problemes`, `tests/unit/cli/test_cmd_cockpit_blueprint_writes.py` (#546) | oui |
| POST /api/blueprints/<id>/compile | cmd_cockpit.py (câblée par #546 — manquait, 404 « route inconnue » avant même une garde, même défaut que `PUT` avant #543) | 200 (artefact + section `compiled` persistée) ; 400 blueprint bloqué ; 403 slug absent ou hors registre ; 404 blueprint inconnu | artefact `.prompt.md` sur disque | `tests/unit/cli/test_cmd_cockpit_blueprint_writes.py` (#546) | oui |
| PUT /api/blueprints/<id> (#535/#543) | cmd_cockpit.py `do_PUT`, `forge_server.py::blueprint_put` (câblée sur le cockpit ET l'atelier depuis #543 — l'étiquette « atelier only » d'une version antérieure de cette matrice était déjà périmée) | 200 (même corps incomplet — brouillon) ; 400 sur corps structurellement invalide (avant #535 : `AttributeError` non rattrapée → 500) ; 403 slug absent ou hors registre | brouillon `ref` vide accepté, lint informatif jamais bloquant | `test_blueprint_put_then_get`, `test_blueprint_put_refuses_a_structurally_invalid_body_with_400`, `test_blueprint_put_accepts_an_incomplete_draft_node`, `tests/unit/cli/test_cmd_cockpit_blueprint_put.py` | oui |
| POST /api/memory | cmd_cockpit.py:569 | 200/400/403/404/409/504 | mutation sans confirm → 403 (y compris `confirm` non booléen), action inconnue, requête vide, projet inconnu → 400, délai dépassé → 504 ; lot 5 : mutation ET geste (P34, `action: gesture`) acceptent tout projet enrôlé, cible = slug du corps résolu par le registre (aucun chemin client, `confirm_project` ignoré) ; application d'un geste sans `confirm` → 403, entrée changée depuis l'aperçu → 409 avec l'aperçu recalculé | `tests/unit/cli/test_cmd_cockpit_memory_gestures.py::test_preview_then_apply_on_the_served_project`, `tests/unit/cli/test_cmd_cockpit_memory_gestures.py::test_another_project_accepts_a_preview`, `tests/unit/tools/test_cockpit_any_project.py::test_memory_mutation_on_another_enrolled_project_needs_no_confirmation`, `tests/unit/tools/test_cockpit_any_project.py::test_memory_gesture_p02_on_another_enrolled_project_is_accepted`, `tests/unit/tools/test_workspace_memory_gestures.py::test_stale_preview_is_refused_and_recomputed`, `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_memory_une_mutation_sans_confirmation_est_un_403`, `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_memory_confirm_doit_valoir_true_exactement`, `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_memory_resout_le_slug_du_corps_par_le_registre`, `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_memory_une_action_inconnue_est_un_400`, `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_memory_une_recherche_sans_requete_est_un_400`, `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_memory_un_projet_inconnu_est_un_400`, `tests/unit/cli/test_cmd_cockpit_routes_restantes.py::test_memory_une_commande_trop_lente_est_un_504` | oui |
| GET catch-all /api/* | cmd_cockpit.py:302 | 404 | — | `tests/unit/test_workspace_routes.py::test_une_route_inconnue_sous_le_prefixe_reste_un_404` | oui |
| GET /api/status, /api/setup, /api/archetypes, /api/needs, /api/setup/run, /api/extensions, /api/blueprints, /api/events/log, /api/stigmergy, /api/features, /api/cost-model, /api/otel, /api/primitives, /api/backends, /api/memory/status, /api/health | forge_routes.py (inchangé depuis 3.49.0, vérifié par diff) | 200 quasi toujours (repli interne documenté par module) | vides/partiels documentés par route (voir `forge_server.py`) | `tests/unit/test_workspace_api.py` (couverture large, non ligne-à-ligne ici) | oui |
| GET /api/blueprints/<id>[/diff] | cmd_cockpit.py:311 | 200/404 | — | `test_concevoir_s_ouvre_sur_le_blueprint_reel_du_projet` (indirect) | oui |
| GET lectures `/api/workspace/*` en erreur (404/403/400, 500 réservé aux pannes) | cmd_cockpit.py `do_GET` | 404 `FileNotFoundError`, 403 `PermissionError`, 400 `ValueError`, 500 `OSError`/`RuntimeError`/`JSONDecodeError` (corrigé : tout tombait dans le 500 générique) | toute lecture `/api/workspace/*` en erreur | `tests/unit/cli/test_cmd_cockpit_workspace_errors.py::test_une_tache_inconnue_est_un_404_pas_un_500`, `tests/unit/cli/test_cmd_cockpit_workspace_errors.py::test_un_identifiant_de_tache_malforme_est_un_400`, `tests/unit/cli/test_cmd_cockpit_workspace_errors.py::test_un_chemin_refuse_par_la_lecture_de_fichier_est_un_403` | oui |
| GET /api/workspace/glossary | workspace_routes.py | 200 | vide / erreur dans le 200 | `test_le_glossaire_est_charge_depuis_l_api` | oui |
| GET /api/workspace/tasks | workspace_routes.py | 200 (collapse 500 si erreur) | `ledger:false`, filtré par mission/statut | `test_un_projet_sans_ledger_le_dit_au_lieu_de_rendre_un_board_vide` | oui |
| GET /api/workspace/tasks/<id> | workspace_routes.py | 200/404/400 (tâche inconnue → 404, id malformé → 400) | `next_moves_require` | `tests/unit/cli/test_cmd_cockpit_workspace_errors.py::test_une_tache_connue_est_rendue_avec_son_etat_de_board`, `tests/unit/cli/test_cmd_cockpit_workspace_errors.py::test_une_tache_inconnue_est_un_404_pas_un_500`, `tests/unit/cli/test_cmd_cockpit_workspace_errors.py::test_un_identifiant_de_tache_malforme_est_un_400` | oui |
| GET /api/workspace/memory/entries | workspace_routes.py → workspace_knowledge.py (P24) | 200 (motif dans `reason`) | page par tranches et curseur `nextOffset`, jamais `get_all` complet ; souvenir/projection, types, `since` ; entrées d'autres projets d'un store partagé comptées | `tests/unit/tools/test_workspace_knowledge.py::TestEntriesPage`, `tests/unit/tools/test_workspace_knowledge.py::TestSharedLocation` | oui |
| GET /api/workspace/memory/entry | workspace_routes.py → workspace_knowledge.py (P24) | 200 (`found`/`hidden`/`reason`) | provenance, chaîne de remplacement, ce qu'elle remplace (journal P14), nœuds liés ; entrée d'un autre projet jamais rendue | `tests/unit/tools/test_workspace_knowledge.py::TestEntryDetail` | oui |
| GET /api/workspace/memory/quality | workspace_routes.py → workspace_hygiene.py (P25) | 200 (motif dans `reason`, critère `unknown` sinon) | textes distincts, utilisateurs, provenance, projections, dérive store / lexical / graphe par collection, `memory lint`, hygiène typée | `tests/unit/tools/test_workspace_hygiene.py::TestQualityRoute`, `tests/unit/tools/test_workspace_hygiene.py::TestUnknownIsNotZero` | oui |
| GET /api/workspace/flows/runs | workspace_routes.py (nouvelle route, issue #506) | 200 | filtrée par `blueprint` | `test_observer_montre_le_run_de_flow_meme_traceledger_vide` | oui |
| GET /api/workspace/evidence | workspace_routes.py (nouvelle route, issue #534) | 200 | `enrolled:false` sans standard, sinon tâches + gates + pack par tâche du board | `test_le_standard_enrole_liste_ses_taches_avec_gates_et_pack`, `test_un_projet_sans_standard_le_dit_au_lieu_de_rendre_un_board_vide` | oui |
| GET /api/workspace/agents | workspace_routes.py | 200/500 (`collect_agents` en erreur → 500 réel) | `freshness` par agent | `test_lire_les_agents_a_travers_le_cockpit` | oui |
| POST /api/workspace/proposals/<slug>/accept | workspace_routes.py → proposals.py | 200 toujours (jamais d'exception) | 6 `artifact_type` distincts (agent/skill/override-migration/memory-link/needs-hosts/repair) | les 6, via un vrai clic dans Projets : `tests/e2e/test_workspace_proposals.py` (agent), `tests/e2e/test_workspace_proposals_types.py` (les 5 autres) | oui |
| POST /api/workspace/proposals/<slug>/reject | workspace_routes.py → proposals.py | 200 toujours | déjà acceptée → `ok:false` sans erreur HTTP | `test_reject_marks_without_writing_an_artifact` | oui |
| POST /api/workspace/tasks/migrate-standard (ADR-007, #559, #560) | workspace_routes.py → missions/task_unification.py | 200 (rapport `migrate_standard_tasks`) ; 403 slug absent ou hors registre ; lot 1 : porte commune des projets enrôlés (résolue par le registre pour n'importe quel projet), `is_registry_scoped_write` ne nomme plus qu'un contrat de route | idempotent (0 importée si déjà migré) | `test_post_migrate_standard_importe_le_board_non_migre_sur_le_projet_de_lancement`, `test_post_migrate_standard_fonctionne_sur_un_projet_du_registre_hors_lancement`, `test_post_migrate_standard_sur_un_slug_inconnu_est_un_403`, `test_post_migrate_standard_sur_un_slug_malforme_reste_refuse`, `test_is_registry_scoped_write_ne_reconnait_que_migrate_standard`, `test_executer_etat_non_migre_propose_le_bouton_migrer_les_taches` | oui |
