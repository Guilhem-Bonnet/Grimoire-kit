---
audience: référence
---

# La mise à jour en détail

Pour mettre à jour un projet, la page [Mettre à jour un projet](../guides/mettre-a-jour.md) suffit. Celle-ci décrit ce
que fait `grimoire upgrade-flow`, que `grimoire update` et le cockpit lancent tous les deux.

`grimoire up` réécrit les fichiers du kit et ceux des assistants : c'est une étape d'une mise à jour, pas toute la mise à
jour. `grimoire upgrade-flow run` suit `registry/blueprints/project-upgrade.blueprint.json` avec le moteur de flows
(le même que `grimoire flow run`) pour faire le reste : sauvegarder, ranger ce que le kit ne livre plus, appliquer,
vérifier, et **proposer** ce qui demande l'avis d'une personne. `grimoire upgrade` est autre chose : la migration d'un
projet de la structure v2 à la v3.

## Les étapes, dans l'ordre

| Étape | Ce qu'elle fait |
| --- | --- |
| `backup` | Archive `_grimoire/`, `project-context.yaml`, `.gitignore` et les fichiers des assistants sous `_archive/<date>-pre-<version>/`, avec les empreintes de la mémoire. Les dossiers `node_modules` et `worktrees` n'y sont pas. Un second passage le même jour ne réécrit rien. |
| `preview` | Écrit dans `_grimoire-output/upgrade/<date>/preview.md` ce qui changerait, et note les contrôles de `doctor` déjà en échec. |
| `orphans` | Range dans `_archive/…/orphans/` les agents que la nouvelle version ne livre plus. |
| `apply` | `grimoire up`, puis `grimoire doctor` et le démarrage d'une session d'assistant. |
| `overrides` | Propose d'alléger ou de comparer les copies d'agents restées entières. |
| `memory` | Propose de rattacher une note de mémoire à l'agent dont elle parle. |
| `needs-hosts` | Propose d'inscrire dans les réglages les assistants trouvés dans le projet. |
| `verify` | Compare la mémoire aux empreintes de `backup` et écrit `report.md`. |
| `destructive` | Attend la réponse d'une personne s'il y a quelque chose à supprimer ; se termine seul sinon. |

`--dry-run` s'arrête après `preview` et se ferme tout seul.

### Les anciens agents

`orphans` ne range que ce que le kit a posé lui-même :

- un agent de `_grimoire/kit/agents/` qu'une version passée livrait, avec ses copies chez les assistants ;
- un sous-dossier de `_grimoire/kit/` que le kit ne livre plus, pour les fichiers restés tels quels ;
- une copie marquée `grimoire:managed` dont l'agent n'existe plus nulle part.

Un agent écrit à la main, une copie modifiée et un agent nommé dans `agents.custom_agents` restent en place. L'étape passe
avant `apply` : `up` refuse deux agents aux mêmes droits, et un ancien agent bloquerait le nouveau.

Pour reprendre un agent rangé, copiez son fichier dans `_grimoire/overrides/agents/`, puis lancez `grimoire up`. Si un
agent personnel est supprimé, `grimoire up` range au même endroit la copie qu'en avait l'assistant.

### Un défaut d'avant la mise à jour ne la bloque pas

`apply` échoue seulement si un contrôle de `doctor` est tombé **pendant** la mise à jour. Un contrôle déjà en échec avant
devient une proposition `repair`. Pour un lien cassé, elle nomme le fichier et la ligne, et donne la nouvelle adresse
quand elle est évidente.

Quand `apply` échoue, le projet a déjà changé, et la réponse le dit. `--json` rend `ok: false`, `done` (les étapes faites),
`stopped_at`, `state: "upgraded-but-failed"`, `failing_checks` et `backup_path`. `report.md` est écrit dans tous les cas.

### Relancer

Une mise à jour en attente est reprise par la suivante : la sauvegarde, l'application et les vérifications sont rejouées,
sans créer une nouvelle attente. S'il en restait plusieurs, la plus récente est reprise et les autres se ferment,
seulement s'il n'y a rien à supprimer. Une seule mise à jour tourne à la fois sur un projet.

Si la liste des fichiers à supprimer ne peut pas être lue (dossier interdit, lien cassé), la mise à jour reste en attente
et dit pourquoi. Une pause `hold` l'arrête aussi.

## Les propositions

Une proposition est un fichier `_grimoire-output/proposals/<nom>.yaml`. Rien n'est changé tant qu'elle n'est pas
acceptée, dans le cockpit ou avec `grimoire proposals accept <nom>`.

| `artifact_type` | Quand elle apparaît | Accepter |
| --- | --- | --- |
| `override-migration` | Une copie d'agent complète dont le texte est encore celui du kit, dont l'original a changé, ou dont l'origine n'est pas notée | Ne garde que les réglages (`extends: kit`). Refusé si les deux textes diffèrent : rien n'est fusionné à l'aveugle. |
| `memory-link` | Une note de `_grimoire/_memory/` que personne ne consulte, et qui porte le nom d'un agent, ou un mot du métier (`use_when`) d'un seul | Ajoute la note au `context:` de cet agent. |
| `needs-hosts` | `hosts.enabled` absent de `project-context.yaml` | Écrit les assistants trouvés ; les commentaires du fichier restent. |
| `repair` | Un défaut d'avant la mise à jour | Corrige le lien cité, si la nouvelle adresse est évidente. |

Quand accepter ne peut rien faire, `grimoire proposals list` et le cockpit renvoient vers l'assistant. Une note sans agent
et un besoin sans commande connue ne donnent pas de proposition ; celles que les anciennes versions avaient laissées se
ferment seules.

## Rien n'est supprimé sans réponse

L'étape `destructive` existe pour cela. Aucun exécuteur ne décide à la place d'une personne : un `approve` n'y passe que
soumis depuis la session d'assistant qui a montré la liste, après une réponse humaine dans cette session. Sinon la mise à
jour reste en attente, avec le motif `awaiting_human`. Cette règle rend une fausse réponse plus coûteuse et visible ; elle
ne la rend pas impossible.

La décision est liée à la liste présentée. Si la liste change entre-temps, elle est à redemander (`plan_drifted`).

## Revoir ce qui attend

- **Dans le cockpit** : « Demander à l'assistant » prépare la question dans la conversation du projet.
- **Dans Claude Code ou Copilot** : `/grimoire-upgrade-review` lit, explique, puis pose les questions en une fois.
- **Dans un terminal** : `grimoire upgrade-flow review` donne le même contexte, en lecture seule.

```bash
grimoire upgrade-flow review --project-root . --json
```

La réponse porte `tool_version`, `last_run`, `checkpoint_pending`, `checkpoint_plan` et `pending_proposals`. La commande
refuse de répondre si l'outil est plus ancien que le kit du projet : lancez alors `grimoire self update`.

Pour répondre à l'étape `destructive` : `grimoire flow resume <run-id> --result <fichier.json>`, avec
`{"pins": {"out": {"contract": "upgrade-complete"}}, "checkpoint_decision": "approve"|"reject", "checkpoint_reason": "…"}`.

## Commandes

```bash
# Aperçu seul
grimoire upgrade-flow run --project-root . --dry-run

# Tout le flow, sans appel à un fournisseur
grimoire upgrade-flow run --project-root . --json

# Les mêmes étapes confiées à un fournisseur, chacune vérifiée
grimoire upgrade-flow run --project-root . --executor dispatch

# L'état d'un passage
grimoire flow status <run-id> --project-root .
```

`--dry-run` ne se combine pas avec `--executor dispatch`.

Le contrôle d'une étape seule :

```bash
grimoire upgrade-flow check <backup|preview|orphans|apply|overrides|memory|needs-hosts|verify> --project-root .
```

## La route du cockpit

`POST /api/projects/update` lance `grimoire upgrade-flow run` dans un processus à part.

- Sans `confirm`, ou `confirm: false` : l'aperçu. La réponse porte `nodes`, `preview` (le contenu de `preview.md`),
  `previewTable` et `backupPath`.
- `confirm: true` : toute la mise à jour. La réponse porte `state`, `report`, `moved`, `removals` et `proposals`.
- Un projet absent du cockpit est refusé (404).

`GET /api/workspace/proposals` rend chaque proposition avec les phrases montrées à l'écran (`title`, `what`).
