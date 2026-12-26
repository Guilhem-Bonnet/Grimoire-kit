---
audience: référence
---

# Surfaces hôtes

Un projet Grimoire décrit des personas, des compétences, des commandes et une
gouvernance. Chaque hôte agentique — Claude Code, GitHub Copilot, opencode, Codex, Cursor,
Gemini CLI, Kimi Code, Zed — expose une part de cela sous forme **exécutable** : fichiers de
sous-agents chargés dans leur propre fenêtre de contexte, compétences chargées à
la demande, commandes utilisateur, hooks de cycle de vie capables de refuser une
action ou une clôture, table de permissions déclarative.

Décrire un projet en prose et laisser chaque hôte la lire plafonne tout le monde
au plus petit dénominateur commun. La couche « surfaces hôtes » fait l'inverse :
**une description host-neutre du projet, un émetteur par hôte**.

```text
projet (agents, standard, mémoire)
        │
        ▼
  ProjectSurface  ← description host-neutre, construite une fois
        │
        ├──▶ émetteur Claude Code  → .claude/{agents,skills,commands}, settings.json
        ├──▶ émetteur Copilot      → .github/{agents,skills,prompts,hooks,instructions}, .vscode/mcp.json,
        │                            .github/workflows/copilot-setup-steps.yml
        ├──▶ émetteur opencode     → .opencode/{agent,skill,command,plugin}, opencode.json
        ├──▶ émetteur Gemini       → .gemini/{settings.json,commands,agents}, .agents/skills, GEMINI.md
        ├──▶ émetteur Cursor       → .cursor/{hooks.json,agents,skills,rules}
        ├──▶ émetteur Kimi Code    → .kimi-code/{agents,mcp.json}, .agents/skills, AGENTS.md
        ├──▶ émetteur Zed          → .rules, .zed/{settings.json,tasks.json}, .agents/skills
        └──▶ émetteur prose        → AGENTS.md
```

La règle de gouvernance, elle, n'est écrite qu'une fois. Le module de décisions
est du Python host-neutre ; le module de wire format le traduit dans le JSON de
chaque hôte. Un refus formulé sous Claude Code est **le même texte** que sous
Copilot, parce que c'est la même décision.

## Commandes

| Commande | Effet |
|---|---|
| `grimoire host list` | Hôtes connus, ce que chacun sait exécuter, hôte détecté |
| `grimoire host surface` | Description host-neutre du projet |
| `grimoire host sync --host all` | Génère les surfaces (ajouter `--dry-run` pour voir sans écrire) |
| `grimoire host status` | Écart entre ce que le projet déclare et ce que l'hôte exécute |
| `grimoire host matrix` | Matrice règle × hôte calculée depuis ce que chaque émetteur écrit ; sort en 1 si une règle n'est ni appliquée ni déclarée dégradée |
| `grimoire host probe` | Vérifie sur le disque que les fichiers et hooks émis sont présents et à jour, sans rien écrire ; sort en 1 si un fichier manque, est périmé ou édité à la main (hors fichier à vous, rendu `user-owned`), ou si les hooks sont coupés par `disableAllHooks` |
| `grimoire host probe --capabilities [--run]` | Détecte les hôtes installés (binaire, version) ; avec `--run`, lance une session minimale par hôte avec un hook témoin qui refuse, et écrit la capture dans `_grimoire-output/host-probes/` (voir [Sonder les capacités](#sonder-les-capacites-dun-hote-a-lexecution)) |
| `grimoire host probe --promote <capture>` | Verse une capture vérifiée sous `tests/fixtures/hosts/` (geste humain, clone du kit) |
| `grimoire host run <slug>` | Corps d'une commande, pour un hôte sans commandes natives |

`grimoire init`, `grimoire up` et `grimoire standard init` appellent la
synchronisation automatiquement. Un appel manuel n'est nécessaire qu'après avoir
ajouté ou modifié une persona.

## Ce que chaque hôte exécute

| Hôte | Sous-agents | Compétences | Commandes | Hooks bloquants | Permissions |
|---|---|---|---|---|---|
| Claude Code | oui | oui | oui | oui (`PreToolUse` capturé) | oui |
| GitHub Copilot | oui | oui | oui | écrits, non vérifiés (`preToolUse`, `Stop` : advisory) | non |
| opencode | oui | oui | oui | oui (plugin `tool.execute.before`, capturé ; fin de tour `session.idle` consultative) | non (non prouvé) |
| Codex | oui (`.codex/agents/*.toml`) | oui (`.agents/skills/`) | non | consultatifs (documentés, approbation `/hooks`, non prouvés) | non |
| Cursor | oui | oui | non | écrits, non vérifiés (`preToolUse`, `beforeShellExecution` : advisory) | non |
| Gemini CLI | oui | oui (`.agents/skills/`, lu aussi par Antigravity) | oui | écrits, non vérifiés (`BeforeTool`, `BeforeAgent` : advisory ; fin de tour sans refus documenté) | non |
| Kimi Code | oui (`.kimi-code/agents/`, `kimi --agent`) | oui (`.agents/skills/`) | non | non : hooks au niveau utilisateur seulement, aucun émis | non |
| Zed | non (personas dans `.rules`) | oui (`.agents/skills/`) | non | non : aucun hook documenté (tâche CLI Claude Code gouvernée) | non |

« Hooks bloquants : oui » exige une capture réelle d'un refus sur l'hôte, versée
sous `tests/fixtures/hosts/<hôte>/` et nommée par le profil
(`HostProfile.blocking_captures`) ; un test transverse fait échouer la CI sur toute
déclaration sans capture. Un refus seulement documenté reste **écrit** et rendu
par le hook (le jour où l'hôte l'honore, il s'applique), mais il est déclaré
`advisory` partout : matrice, `grimoire host list` (« consultatif »),
`grimoire host status` (« hooks consultatifs ») et parité. Une capture ne prouve
que son événement : chez Claude Code, seul `PreToolUse` est capturé ; `Stop`,
`SubagentStop`, `UserPromptSubmit` et `PostToolUse` sont annoncés consultatifs
tant qu'aucune capture d'un blocage honoré n'est versée, mais le blocage lui-même
(`decision: block`) reste émis à l'identique.

Rien n'est abandonné en silence. Ce qu'un hôte ne sait pas exécuter est déclaré
comme **dégradation**, avec son repli, et remonté par `grimoire host status` :

- Copilot n'a pas de table de permissions déclarative : les mêmes règles sont
  écrites dans le hook `PreToolUse`, avec la même formulation de refus. Ses
  journaux (#1280) ne montrent que des entrées de hook, aucun refus : garde et
  gate de clôture restent `advisory` tant qu'un refus n'est pas capturé.
- opencode n'a pas de table de permissions prouvée. Le plugin câble deux
  événements : `tool.execute.before` (garde prouvée) et `session.idle` (fin de
  tour, consultative : la décision de clôture est journalisée, rien ne la
  refuse ; voir « opencode et Gemini CLI » ci-dessous). Exécution, écriture et lecture de secrets passent par
  le plugin `.opencode/plugin/grimoire-guard.js` (même décision, même
  formulation de refus) ; une décision `ask` y est refusée avec son motif, un
  plugin ne pouvant pas interroger l'utilisateur ; si `grimoire-hook` est
  introuvable, le plugin refuse l'outil en profil `governed`/`production` (lu dans
  `_grimoire/standard/standard-profile.yaml`) et se contente d'un avertissement
  unique sur stderr sinon.
- Gemini CLI écrit des hooks, des commandes TOML, des sous-agents et un serveur
  MCP. Ce qui reste dégradé, et pourquoi : garde `BeforeTool`/`BeforeAgent`
  écrite d'après la documentation mais jamais observée (CLI absente du poste,
  aucune capture), donc `advisory` ; pas de blocage au début de session
  (`SessionStart` n'est que consultatif), fin de tour non vérifiée
  (`AfterAgent`/`SessionEnd` reçoivent la décision de clôture mais aucun verdict
  bloquant n'est promis) et aucune session d'agent détachée documentée. Les
  règles de permissions sont écrites dans le hook `BeforeTool`, faute de table
  déclarative. Sous Antigravity, seuls `GEMINI.md` et les compétences de
  `.agents/skills/` s'appliquent : ses hooks, agents et serveurs MCP ne sont pas
  émis (dégradations `antigravity hooks`, `antigravity agents`, `antigravity mcp`).
- Codex écrit des hooks, des compétences, des sous-agents et un serveur MCP
  (détail dans « Codex » ci-dessous). Ses hooks restent **consultatifs** : un hook
  de projet ne s'exécute qu'après approbation via `/hooks`, et aucun refus n'a été
  observé sur un Codex réel.
- Cursor reçoit des hooks, des sous-agents et des compétences (voir « Le protocole
  de hooks de Cursor »). La garde est écrite d'après la documentation de Cursor,
  mais aucun refus n'a été observé sur un Cursor réel : elle reste déclarée
  `advisory` dans la matrice, jamais `enforced`, et la CI reste l'autorité.
- Kimi Code et Zed n'ont aucune garde, et c'est déclaré : voir « Kimi Code et
  Zed » ci-dessous.
- Un hôte en prose n'a pas de hooks : la gouvernance y est
  énoncée comme règle dans le fichier d'entrée, et n'est opposable qu'en CI. Le
  catalogue le dit explicitement plutôt que de laisser croire à une protection.

## Matrice de capacités par système

`grimoire host status --host copilot` (texte ou `-o json`) et l'outil MCP `grimoire_host_status`
rendent, **système par système et surface par surface** (VS Code Copilot Chat, Copilot CLI, agent
cloud), l'un de quatre états :

- **appliqué et prouvé par capture** : une capture versée sous `tests/fixtures/hosts/` montre l'effet ;
- **émis, non vérifié** : le kit écrit ou lit la chose, aucune capture ne l'a observée ;
- **dégradé** : elle existe sous forme réduite, avec son repli (dit dans la cellule) ;
- **non pris en charge** : elle n'existe pas sur cette surface, avec la raison.

La matrice est **dérivée du code**, jamais écrite à la main : profil d'hôte (`HostProfile`), contrat
enregistré, dégradations que l'émetteur déclare dans son plan, `WORKER_HOSTS`, `claude_only_refusal`,
`acp_command` et lecteurs de journal de session. Elle ne promeut rien : un événement déclaré bloquant
sans capture n'est jamais rendu « prouvé » et fait échouer la CI. Les captures du dépôt viennent d'une
seule surface (VS Code, d'après le manifeste) : sur la CLI et l'agent cloud, rien n'est prouvé. La table
ci-dessous est vérifiée contre cette matrice par `tests/unit/hosts/test_capability_matrix.py` ; le
détail de chaque cellule (raison, repli, captures) est dans `grimoire host status`.

<!-- capability-matrix:copilot:begin -->
| Système | VS Code Copilot Chat | Copilot CLI | Agent cloud |
|---|---|---|---|
| Hooks avant outil | émis, non vérifié | émis, non vérifié | émis, non vérifié |
| Hooks après outil | émis, non vérifié | émis, non vérifié | émis, non vérifié |
| Hooks de session | émis, non vérifié | émis, non vérifié | émis, non vérifié |
| Hooks de sous-agents | émis, non vérifié | émis, non vérifié | émis, non vérifié |
| Hook de compaction | émis, non vérifié | émis, non vérifié | émis, non vérifié |
| Hook de clôture | émis, non vérifié | émis, non vérifié | émis, non vérifié |
| Rattachement de session | dégradé | dégradé | non pris en charge |
| Mémoire | émis, non vérifié | émis, non vérifié | émis, non vérifié |
| Outils MCP | émis, non vérifié | émis, non vérifié | dégradé |
| Skills et agents | émis, non vérifié | émis, non vérifié | émis, non vérifié |
| Cadrage et Atelier | émis, non vérifié | émis, non vérifié | dégradé |
| Dispatch et modèle des sous-agents | dégradé | dégradé | dégradé |
| Orchestrateur autonome : worker | non pris en charge | non pris en charge | non pris en charge |
| Orchestrateur autonome : relecteur | non pris en charge | non pris en charge | non pris en charge |
| Orchestrateur autonome : arbitre | non pris en charge | non pris en charge | non pris en charge |
| Orchestrateur autonome : session orchestrateur | non pris en charge | non pris en charge | non pris en charge |
| Chat du cockpit | dégradé | dégradé | non pris en charge |
| Flotte en direct | émis, non vérifié | émis, non vérifié | non pris en charge |
| Jetons | émis, non vérifié | émis, non vérifié | non pris en charge |
<!-- capability-matrix:copilot:end -->

Les journaux de session de Copilot (jetons, flotte en direct) ne se lisent que si leur emplacement est
configuré : variable d'environnement `GRIMOIRE_COPILOT_LOGS_DIR` ou réglage `hosts.copilot_session_logs`
de `project-context.yaml` (chemin absolu). **Aucun défaut** : le dépôt n'établit pas où Copilot écrit ses
journaux. `grimoire doctor` et `grimoire host status` disent « journaux Copilot : emplacement non
configuré » tant que rien n'est posé. Le format lu est celui des fixtures de `copilot-harness/`
(`session.shutdown.modelMetrics`, `assistant.message.outputTokens`) : **non vérifié sur un vrai Copilot**,
chaque chiffre le dit. Une session sans `session.shutdown` n'a ni entrée ni cache connus ; le coût en
dollars est toujours inconnu (le format ne donne que des requêtes premium).

## Cadrage, Atelier et rappel de tâche sous Copilot

Ce que `grimoire up` / `grimoire host sync --host copilot` livrent à Copilot, comme à Claude Code :

| Surface du kit | Où elle arrive sous Copilot |
|---|---|
| Skills (`grimoire-cadrage`, `grimoire-memory`, `grimoire-steward`, `grimoire-agent-dispatch`) | `.github/skills/<nom>/SKILL.md`, chargés à la demande |
| Commandes `grimoire cadrage …` (`interview`, `recall`, `trace`, `export`, `plan`…) | le terminal de l'agent (outil `execute`) ; `approve` et `recette` restent des gestes de la MOA |
| Outils MCP `atelier_suggest`, `atelier_comment`, `atelier_comments` (et les outils mémoire et tâches) | le serveur `grimoire` : `.vscode/mcp.json` (VS Code), `.mcp.json` (CLI), saisie manuelle pour l'agent cloud (voir ci-dessous) |
| Rappel de tâche | hook `SessionStart` de `.github/hooks/` |
| Où trouver tout cela | `.github/instructions/grimoire-kit.instructions.md`, fichier géré (court : des noms, pas des corps), dérivé de la surface, de l'application `grimoire cadrage` et du serveur MCP |

`.github/copilot-instructions.md` reste la graine du projet : le kit ne la réécrit jamais, c'est pourquoi la
liste ci-dessus vit dans un fichier d'instructions géré à part. Un agent dont le frontmatter `tools:` liste les
outils intégrés n'a pas les outils MCP, chez Copilot comme chez Claude Code (frontière d'outils des personas).
Tout ceci est **non vérifié sur une session Copilot réelle**.

Reprise d'une session Copilot CLI : la référence de la CLI (docs.github.com, « Copilot CLI command reference »,
lue le 2026-11-26) documente `/resume` et `--continue`, qui ouvrent le **sélecteur** de sessions. Elle ne montre
pas de syntaxe pour reprendre une session par son identifiant ni de commande qui affiche ou exporte un journal ;
le kit n'écrit donc aucune commande de reprise ni de journal pour Copilot (la carte de tâche montre
l'identifiant seul).

## MCP sous Copilot

Copilot n'a pas une seule configuration MCP mais trois, une par surface
(sources : documentation VS Code « MCP configuration reference » et
documentation GitHub Copilot, lues le 2026-11-21).

| Surface | Où | Ce que fait le kit |
|---|---|---|
| VS Code | `.vscode/mcp.json`, clé `servers`, entrée `{"type": "stdio", "command", "args"}`, `${workspaceFolder}` documenté | `grimoire up` / `grimoire host sync --host copilot` y ajoute le seul serveur du kit (`grimoire`) |
| CLI Copilot | `.mcp.json` à la racine (clé `mcpServers`) ou `.github/mcp.json` ; `~/.copilot/mcp-config.json` côté utilisateur. `.vscode/mcp.json` n'est **pas** lu | rien de plus : le `.mcp.json` que le scaffolder écrit pour Claude Code est celui-là |
| Agent cloud | réglages du dépôt, pas de fichier | rien, à saisir (ci-dessous) |

`.vscode/mcp.json` est fusionné, jamais réécrit. Seul le serveur du kit
(`grimoire`) y est écrit : les autres serveurs de `.mcp.json` sont les vôtres,
prévus pour Claude Code, et ne sont pas copiés (sans `env`, ils seraient cassés
ou exposés à un hôte non voulu). un serveur déjà déclaré (même
nommé `grimoire`, écrit à la main avec une autre commande) est conservé tel quel,
les autres clés (`inputs`…) aussi, et le kit ne retire aucune entrée. Un fichier
listé dans `hosts.preserve` n'est pas touché. Le chemin venv du projet s'écrit
`${workspaceFolder}/…` (la forme `${CLAUDE_PROJECT_DIR:-.}` de `.mcp.json` n'est
pas une variable VS Code). `grimoire doctor` émet `copilot_mcp` quand Copilot est
activé ou détecté : WARN si le fichier ou l'entrée `grimoire` manque, INFO si
l'entrée diffère de ce que le kit écrirait (elle reste la vôtre).

Pour l'**agent cloud**, saisir dans Settings > Copilot > MCP servers du
dépôt, section « MCP configuration » (`tools` et `type` sont
obligatoires, `*` active tous les outils : préférer une liste d'outils en lecture
seule, l'agent les utilise sans confirmation) :

```json
{
  "mcpServers": {
    "grimoire": {
      "type": "local",
      "command": "grimoire-mcp",
      "args": [],
      "tools": ["*"]
    }
  }
}
```

Le serveur doit exister dans l'environnement de l'agent : c'est le rôle de
`.github/workflows/copilot-setup-steps.yml`, que l'émetteur Copilot écrit
(source : documentation GitHub « Customize the agent environment », lue le
2026-11-23). Un seul job, `copilot-setup-steps` (le seul nom que Copilot prend),
limité aux clés qu'il lit (`runs-on`, `timeout-minutes` ≤ 59, `permissions`,
`steps`) : Python puis `pip install "grimoire-kit==<version>"`, la version du kit
qui émet le fichier (celle que `grimoire up` inscrit dans `_grimoire/kit/.up-version`).
Ni secret ni variable, `permissions: contents: read` (Copilot a son propre
jeton). Le fichier porte le marqueur de gestion : un `copilot-setup-steps.yml`
écrit par le projet n'est jamais écrasé — `host sync` le préserve et le signale
en conflit `foreign` (`edited` s'il a été modifié depuis l'émission) ; pour le
garder sans conflit, déclarez-le dans `hosts.preserve` et ajoutez-y vous-même
l'installation du kit. Un secret se déclare en secret ou variable
d'environnement « Agents » préfixé `COPILOT_MCP_` et se référence par
`$COPILOT_MCP_NOM` ou `${COPILOT_MCP_NOM}` dans `env` ; aucune valeur ne se
commite.

## Codex

Sources : documentation Codex lue le 2026-11-21 —
[Hooks](https://learn.chatgpt.com/docs/hooks),
[Skills](https://learn.chatgpt.com/docs/build-skills),
[Sous-agents](https://learn.chatgpt.com/docs/agent-configuration/subagents),
[MCP](https://learn.chatgpt.com/docs/extend/mcp). La CLI n'est pas installée sur
le poste du kit : tout ce qui suit est documenté, rien n'est vérifié.

| Fichier | Contenu | Fusion |
|---|---|---|
| `.codex/hooks.json` | `SessionStart`, `UserPromptSubmit`, `PreToolUse` (matcher `Bash\|apply_patch`, délai 30 s), `PostToolUse`, `PreCompact`, `SubagentStop`, `Stop` (délai 60 s), chacun lançant `grimoire-hook --host codex` | les entrées du projet sont gardées, gestionnaire par gestionnaire : seul celui dont la commande est exactement `grimoire-hook --host codex --event …` est réécrit ; un `hooks` qui n'est pas un objet est préservé et signalé |
| `.agents/skills/<slug>/SKILL.md` | `name` et `description`, puis le corps | fichiers du kit (marqueur géré) |
| `.codex/agents/<nom>.toml` | `name`, `description`, `developer_instructions` | fichiers du kit (marqueur géré) |
| `.codex/config.toml` | `[mcp_servers.<nom>]` pour chaque serveur de `.mcp.json` absent du fichier | ajout en fin de fichier, rien n'est réécrit ; un serveur déjà déclaré reste le vôtre ; un TOML invalide est préservé et signalé, de même qu'un ajout qui le rendrait invalide (`mcp_servers` en table en ligne : à compléter à la main) |
| `AGENTS.md` | bloc géré : personas, compétences, commandes `grimoire host run`, gouvernance | le reste du fichier est à vous |

**Approbation des hooks.** Codex n'exécute un hook de projet qu'une fois approuvé
par `/hooks` (dans l'application : *Review hooks*), et l'approbation suit
l'empreinte du hook : chaque `grimoire host sync` qui modifie `.codex/hooks.json`
demande une nouvelle revue. Le kit ne sait pas lire cette approbation :
`grimoire host status` affiche « approbation requise via /hooks » et `grimoire
doctor` émet `codex_hooks` (WARN) dès que le fichier porte des hooks du kit.
`.codex/config.toml` de projet n'est lu, lui aussi, que pour un projet approuvé.

**Rendu des verdicts.** Un refus `PreToolUse` sort en
`hookSpecificOutput.permissionDecision: "deny"` avec sa raison, **et** en code 2
avec la raison sur stderr (le refus documenté par code de sortie). Une décision
`ask` est rendue comme refus motivé : Codex ne prend pas `ask` sur `PreToolUse`,
et le hook échouerait en laissant passer l'outil. Une réécriture d'entrée sort en
`permissionDecision: "allow"` plus `updatedInput`. `Stop` refuse la clôture par
`decision: "block"` plus `reason` (Codex relance l'agent avec cette raison).
Un `apply_patch` est jugé fichier par fichier (en-têtes `*** Add File:`,
`*** Update File:`, `*** Delete File:`, `*** Move to:`, même indentés) et le
verdict le plus strict l'emporte. Un déplacement est jugé comme une écriture de la
destination **et** comme le `mv` équivalent, une suppression comme le `rm`
équivalent : le même effet est refusé qu'il passe par `Bash` ou par
`apply_patch`. Un correctif dont aucun fichier ne se lit, ou qui porte une ligne
`*** ` inconnue, est refusé. Un `Edit` ou un `Write` dont `command` est un
correctif (`*** Begin Patch`) est lu de la même façon.

**Dégradations déclarées** (`grimoire host status`) : garde et gate de clôture
consultatifs tant que non prouvés ; pas d'échec fermé documenté (un hook qui ne
démarre pas ou dépasse son délai laisse a priori passer l'outil) ; `WebSearch` ne
déclenche aucun hook ; les outils MCP ne sont pas gardés (le matcher de la garde
est `Bash|apply_patch`, aucun nom d'outil MCP n'est documenté pour un matcher) ; pas de commandes de projet (chaque commande reste
`grimoire host run <slug>`) ; pas de `model` par agent ; `PermissionRequest`
n'est pas câblé.

Si le kit est installé dans le venv du projet, la commande de hook s'écrit
depuis la racine git (`"$(git rev-parse --show-toplevel)"/.venv/bin/grimoire-hook`),
forme que la page des hooks donne en exemple : Codex lance ses hooks dans le
dossier courant de la session, qui peut être un sous-dossier.

## opencode et Gemini CLI

Sources relues le 2026-11-22 :
[Gemini CLI — Skills](https://geminicli.com/docs/cli/skills/),
[Creating skills](https://geminicli.com/docs/cli/creating-skills/),
[Subagents](https://geminicli.com/docs/core/subagents/),
[accueil de la doc](https://geminicli.com/docs/) (bascule vers Antigravity CLI le
18 juin 2026 pour les comptes gratuits et Google One) ;
[Antigravity — Customization discovery](https://antigravity.google/docs/customization-discovery),
[Skills](https://antigravity.google/docs/skills),
[Hooks](https://antigravity.google/docs/hooks) ;
[opencode V1 — Plugins](https://opencode.ai/docs/en/plugins/),
[Agents](https://opencode.ai/docs/en/agents/),
[V2 — Server plugins](https://opencode.ai/docs/build/plugins/server).

| Hôte | Fichier | Contenu |
|---|---|---|
| Gemini CLI | `.agents/skills/<slug>/SKILL.md` | `name` (égal au dossier) et `description`, puis le corps ; alias documenté de `.gemini/skills/`, qu'il prime, activé à la demande (`activate_skill`) |
| Gemini CLI | `.gemini/agents/<nom>.md` | `model` seulement si `dispatch.models.gemini.<palier>` le nomme ; sinon `inherit` (défaut documenté : modèle de la session) |
| Antigravity | `.agents/skills/`, `GEMINI.md` | les mêmes fichiers : Antigravity lit `.agents/skills/<nom>/SKILL.md` et prend `GEMINI.md` pour une règle |
| opencode | `.opencode/agent/<nom>.md` | `model` (`provider/model-id`) seulement si `dispatch.models.opencode.<palier>` le nomme ; sinon un sous-agent hérite du modèle de l'agent principal |
| opencode | `.opencode/plugin/grimoire-guard.js` | en plus de la garde `tool.execute.before`, un gestionnaire `event` qui, sur `session.idle`, lance `grimoire-hook --host opencode --event Stop` et journalise le refus de clôture par `client.app.log` (niveau `warn`) |

**Un dossier, trois lecteurs.** Codex, Gemini CLI et Antigravity lisent tous
`.agents/skills/`. Les émetteurs Codex et Gemini y écrivent le même octet (même
frontmatter, même liste de compétences) et possèdent le même motif : synchronisés
ensemble, aucun ne retire le fichier de l'autre, et une compétence écrite à la
main dans ce dossier reste à vous. Les anciennes copies
`_grimoire/hosts/skills/*.md` ne sont plus écrites pour Gemini ; elles restent sur
le disque, car Cursor (repli) et les hôtes en prose utilisent ce dossier.

**Fin de tour opencode : consultative.** La doc V1 liste `session.idle` parmi les
événements de session, sans aucun moyen de refuser la fin d'un tour ni de relancer
l'agent ; les hooks serveur de la V2 n'en documentent pas davantage. Le kit
déclare donc `stop` comme déclenché (`hook_events`) mais jamais bloquant :
`HostProfile.blocking_events` d'opencode se limite à `pre_tool_use`, la matrice
rend `hook:stop` `advisory`, et le refus sort en `systemMessage` au lieu de
`decision: block`. Observé le 22 novembre 2026 sur opencode 1.17.11, avec un
fournisseur local factice (`tests/fixtures/hosts/opencode/02-session-idle-stop-advisory.json`) :
`session.idle` arrive à la fin du tour avec `properties.sessionID`, le plugin
journalise le verdict, et le tour se termine quand même. Ce n'est pas une capture
de refus : elle ne figure pas dans `blocking_captures`.

**Antigravity : le minimum.** Antigravity documente aussi des hooks dans
`.agents/hooks.json` (`PreToolUse` avec `decision: deny`, `Stop` avec
`decision: continue`), des agents dans `.agents/agents/` et des serveurs MCP dans
`.agents/mcp_config.json`. Le kit n'a ni dialecte de hook ni capture pour cet
hôte, et ne lit pas `.gemini/settings.json` sous Antigravity : rien de cela n'est
émis, et chaque surface est une dégradation déclarée. Sous Antigravity, aucune
garde ne tourne ; la CI reste l'autorité.

## Kimi Code et Zed

Deux hôtes de plus (#1281, lot L8 ; #725 pour Zed), tous deux **sans garde**. Rien
n'y est annoncé bloquant, ni même consultatif : `grimoire host list` les montre
« Hooks bloquants : non », la matrice les rend en prose et la parité déclare
`tool_guard`, `write_trace` et `task_recall` absents. Aucun des deux n'est installé
sur le poste du kit : ce qui suit vient de leur documentation, relue le
22 novembre 2026.

**Kimi Code** (CLI de Moonshot, binaire `kimi`, 2.7.2 annoncée ;
[agents](https://moonshotai.github.io/kimi-code/en/customization/agents.html),
[skills](https://moonshotai.github.io/kimi-code/en/customization/skills.html),
[MCP](https://moonshotai.github.io/kimi-code/en/customization/mcp.html),
[hooks](https://moonshotai.github.io/kimi-code/en/customization/hooks.md)) :

| Fichier | Ce que le kit y met |
|---|---|
| `.kimi-code/agents/<nom>.md` | une persona par fichier : frontmatter `name` (kebab-case, sinon refusé et déclaré) et `description`, le corps est le prompt système. Lancer par `kimi --agent <nom>` |
| `.agents/skills/<slug>/SKILL.md` | les compétences, même écrivain que Codex et Gemini |
| `.kimi-code/mcp.json` | `mcpServers.grimoire` s'il manque ; le reste du fichier est à l'utilisateur. Un `mcpServers` qui n'est pas un objet, ou un fichier qui n'est pas du JSON strict, est préservé et signalé |
| `AGENTS.md` | un bloc délimité, seulement si `kimi` est déclaré dans `hosts.enabled` **sans** `codex` : Codex écrit le même bloc, et deux écrivains s'écraseraient. Sinon, dégradation `instructions` |

Dégradations déclarées :

- `hooks` : Kimi Code documente des hooks bloquants (`PreToolUse`,
  `UserPromptSubmit`, `Stop`), mais seulement dans `~/.kimi-code/config.toml` ou
  un plugin. La doc l'écrit : « there is no project-level hook file ». Le kit
  n'écrit pas la configuration de l'utilisateur.
- `model affinity` : le champ `model` d'un agent est ignoré par Kimi Code, il
  n'est jamais émis, même si `dispatch.models.kimi` déclare un palier.
- `tool boundary` : `tools` n'est pas émis, car la doc relue ne liste pas les
  noms d'outils.
- `subagents` : l'agent par défaut ne délègue qu'à `coder`, `explore` et `plan`.
- `commands` : aucune commande de projet n'est documentée.
- `mcp trust` : `.kimi-code/mcp.json` n'est chargé qu'une fois l'espace de
  travail approuvé.

ACP : `kimi acp`.

**Zed** ([instructions](https://zed.dev/docs/ai/instructions),
[skills](https://zed.dev/docs/ai/skills), [MCP](https://zed.dev/docs/ai/mcp),
[réglages](https://zed.dev/docs/reference/all-settings),
[tâches](https://zed.dev/docs/tasks),
[worktree trust](https://zed.dev/docs/worktree-trust)) :

| Fichier | Ce que le kit y met |
|---|---|
| `.rules` | un bloc délimité : personas, compétences, commandes `grimoire host run <slug>`, gouvernance énoncée. Zed ne lit que le **premier** fichier de sa liste (`.rules`, `.cursorrules`, `.windsurfrules`, `.clinerules`, `.github/copilot-instructions.md`, `AGENT.md`, `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`) : `.rules` passe devant les autres, qu'il cite donc, à lire par l'agent |
| `.agents/skills/<slug>/SKILL.md` | les compétences. Zed n'admet que `[a-z0-9-]`, 64 caractères au plus : un autre nom est écrit pour les autres hôtes et déclaré ignoré (`skill names`) |
| `.zed/settings.json` | `context_servers.grimoire` (`command`, `args`) s'il manque ; le reste est à l'utilisateur. Zed accepte des commentaires dans ce fichier (JSONC) : un fichier qui n'est pas du JSON strict est préservé et signalé, jamais réécrit |
| `.zed/tasks.json` | si Claude Code est déclaré (ou `.claude/` présent sans déclaration), la tâche « Claude Code (gouverné) » : `claude`, `cwd: $ZED_WORKTREE_ROOT`, `use_new_terminal: true`. Les tâches de l'utilisateur restent ; celle du kit est reconnue à son libellé et sa commande exacts |

La tâche est le **mode gouverné** proposé par #725 : la CLI Claude Code dans le
terminal de Zed garde tous ses hooks. Dans l'agent de Zed lui-même, rien n'est
gardé. Le fil ACP « Claude Agent » n'exécuterait pas les hooks de Claude Code :
c'est le constat de #725, toujours sans test.

Dégradations déclarées :

- `hooks` : aucun hook de cycle de vie documenté.
- `subagents` : l'agent délègue par `spawn_agent`, sans fichier d'agent.
- `commands` : aucune commande de projet.
- `permissions` et `profiles` : `agent.tool_permissions` et `agent.profiles`
  existent, mais leur lecture dans les réglages de projet n'est pas documentée.
- `model affinity` : il n'y a pas de fichier d'agent où écrire un `model`.
- `worktree trust` : réglages, serveurs MCP et tâches du projet ne s'appliquent
  qu'à un worktree approuvé.
- `instructions` : `.rules` passe devant les autres fichiers d'instructions.

Zed est un client ACP, pas un agent : il n'a pas de commande `grimoire chat`.

`grimoire host probe --capabilities` déclare Kimi Code et Zed non sondables, avec la
raison : aucun des deux n'a de hook de projet où poser le hook témoin, et la sonde
n'écrit jamais la configuration de l'utilisateur.

## Ce que le kit a observé (contrats réels)

Le tableau ci-dessus dit ce que le kit sait **écrire** pour un hôte. Il ne dit pas
ce que l'hôte **fait** : seul `pretooluse_deny` vérifié autorise « Hooks
bloquants : oui » (Claude Code, opencode). Le fencing d'un bail (refuser les effets
d'une session périmée) ne s'appuie donc pas sur ce tableau mais sur
`grimoire.hosts.capabilities.contract_for`, rempli **uniquement** depuis des
captures versées sous `tests/fixtures/hosts/<hôte>/` (un `manifest.json` par
hôte, une fixture par point). Règle unique : une capacité sans fixture vaut
`false`, et un hôte dont `pretooluse_deny` n'est pas vérifié est **non fencé**.
Une preuve vaut pour la version d'hôte sur laquelle elle a été capturée :
`contract_for(host, version)` et `is_fenced(host, version)` exigent la version
et rendent un contrat entièrement non vérifié (donc non fencé) si elle est
absente, inconnue ou différente de la version capturée. `recorded_contract(host)`
ne sert qu'à auditer la table.

| Capacité | Claude Code 2.1.301 | opencode 1.17.11 | Copilot, Codex, Cursor, Gemini, Kimi Code, Zed |
|---|---|---|---|
| `pretooluse_deny` : un refus arrête l'outil | vérifiée (exit 2 + stderr, ou `permissionDecision: deny` ; l'agent reçoit le motif) | **vérifiée** : un plugin lève une `Error` dans `tool.execute.before`, l'outil ne s'exécute pas, l'agent reçoit le motif (fixture) | non vérifié |
| `session_end` | vérifiée, sortie propre de `claude -p` seulement (kill non observé) | non vérifié | non vérifié |
| `quota_signal` : un hook reçoit l'échec de forfait | **non vérifiée** (aucun forfait épuisé observé ; `rate_limit_event` du flux vu en `allowed`, date en epoch secondes) | non vérifié | non vérifié |
| `liveness_probe` | vérifiée : `claude agents --json` (`pid`, `kind`, `sessionId`, `status` idle/busy ; ni `state` ni `waitingFor` sur les sessions interactives) | non vérifié | non vérifié |
| `subagent_model` | vérifiée **par le journal du sous-agent** (`agent_transcript_path`) : la charge utile de `SubagentStop` n'a aucun champ modèle | non vérifié | non vérifié |
| `resume_after_quota` | non vérifiée (forfait épuisé non provoqué) | non vérifié | non vérifié |
| `bg_workspace_trust` | vérifiée : `claude --bg` refuse un dossier non approuvé (code 1), alors que `claude -p` ne demande rien | non vérifié | non vérifié |
| `bg_cost_source`, `bg_wake` | non vérifiées (aucune session `--bg` démarrée) | non vérifié | non vérifié |
| `local_token_usage` | vérifiée : `usage` et `modelUsage` du flux stream-json, `message.usage` du journal de session | non vérifié | non vérifié |
| `systemd_user_linger` | vérifiée sur le poste de capture (`Linger=yes`, minuteur utilisateur déclenché, session ouverte) | non vérifié | non vérifié |

Les captures Claude Code ont été faites sans opérateur, par des appels `claude -p`
d'un mot dans un projet jetable. Celles d'opencode (17 octobre 2026) l'ont été
avec un fournisseur HTTP local factice (compatible OpenAI, aucun modèle réel) qui
demande un appel d'outil `bash` : le refus vient de l'hôte, pas du modèle. Le
palier gratuit d'opencode exige 1.18.0 ou plus (1.17.11 installée) : aucun appel
de modèle réel n'a été fait. Ce qui est chargé par l'hôte (instructions via
`opencode.json` > `instructions`, agents, skills, commandes, MCP `type: local`) a
été vérifié avec `opencode debug config|agent|skill` et une requête réelle vers le
fournisseur factice ; ce qui ne l'est pas : le plugin sur les sous-agents, une
table `permission` (un refus de lecture en glob n'a pas arrêté une lecture), les
autres événements de cycle de vie, un MCP effectivement lancé. Codex, Cursor et Gemini n'ont pas été
lancés : leurs manifestes disent « non vérifié » et la capture reste à faire au
poste.

Copilot (VS Code) n'a pas été lancé non plus, mais ses journaux locaux ont été
relus le 20 novembre 2026 (#1280). Le journal de session du harness **Copilot**
(mai à juillet 2026) consigne les entrées de hooks en camelCase
(`sessionId`, `toolName`/`toolArgs`, `toolResult`, `initialPrompt`…), et un
`preToolUse` y porte une **liste** `toolCalls` (jusqu'à dix appels par
invocation). Les sessions de chat du harness **Local** (avril 2026) ne gardent
que les sorties affichées (`systemMessage`, `stopReason`). Ni sortie de garde
acceptée, ni refus, ni version d'hôte (`copilotVersion: "unknown"`) n'y figurent :
les fixtures sont rattachées au manifeste, mais toutes les capacités restent
« non vérifié ». Les hooks lisent désormais cette forme camelCase, et
`grimoire.hosts.copilot_wire.detect_dialect` dit ce que la forme permet
d'affirmer : camelCase signifie harness Copilot ; snake_case peut venir du
harness Local comme d'un hook Copilot déclaré en PascalCase.

`HostBridge.detect(payload)` s'appuie sur cette forme : des clés camelCase
identifient Copilot, du snake_case n'identifie personne (Claude Code l'envoie
aussi). Côté environnement, seule `COPILOT_AGENT_PROMPT` (agent cloud) est
documentée par GitHub ; les anciennes `COPILOT_AGENT` / `GITHUB_COPILOT_AGENT`
n'avaient pas de source et sont retirées. `COPILOT_WORKSPACE_FOLDER` (racine du
projet) reste une heuristique non documentée, bornée par le marqueur `_grimoire/`.

`grimoire doctor` contrôle les fichiers `.github/hooks/grimoire-*.json` :
`copilot_hook_format` (WARN si le format est ancien : sans `version: 1`, sans
`matcher` sur la garde, `timeout` au lieu de `timeoutSec` ; remède `grimoire up`)
et `copilot_hooks_doubled` (WARN quand Claude Code et Copilot sont câblés : GitHub
documente que Copilot lit aussi `.claude/settings.json` et exécute toutes les
entrées de toutes les sources, sans dire si deux entrées identiques sont
dédoublonnées).

La garde avant outil juge **chaque appel** d'un lot et rend le verdict le plus
restrictif : un refus l'emporte sur une demande, une demande sur une
autorisation, et la raison nomme l'appel en cause. Elle échoue fermé : un appel
qu'elle ne sait pas lire (nom absent, arguments illisibles) est refusé, et un
`PreToolUse` sans nom d'outil exploitable n'est jamais autorisé, quel que soit
l'hôte. Une réécriture d'arguments ne s'applique pas à un appel isolé d'un lot :
la garde demande alors la décision à l'utilisateur.

Une charge ambiguë est refusée : celle qui décrit l'appel à la fois en camelCase
(`toolCalls`, `toolName`/`toolArgs`) et sous une autre forme, ou dont un appel
porte deux champs de nom ou d'arguments, ou des arguments nuls. La saisie que
`write_bash` envoie à un shell déjà ouvert est jugée comme une commande. Dans un
lot, la trace de chaque appel porte l'issue du lot (`batch_outcome:<verdict>`) :
un appel autorisé d'un lot refusé n'a pas été exécuté.

Un refus de la garde sous Copilot porte `permissionDecision` et
`permissionDecisionReason` au premier niveau, comme le documente la référence
GitHub. Il garde aussi `hookSpecificOutput`, la forme que lit le harness Local.
Le hook sort en plus avec le code 2, la raison sur stderr. Sur un `preToolUse`,
le harness Copilot traite le code 2 comme un refus et fusionne le JSON de
stdout avec lui. Le harness Local traite le code 2 comme une erreur bloquante
et donne stderr au modèle. Le refus tient donc même si un harness ignore la
forme JSON. Une demande (`ask`) reçoit la même forme au premier niveau, sans
code de refus. Sous Claude Code, rien ne change : code 0 et JSON.

Un projet câblé pour Claude Code seul peut tourner sous Copilot : Copilot
exécute aussi les hooks de `.claude/settings.json`, avec `--host claude-code`
dans la commande. Sous `--host claude`, un refus ou une demande porte donc
toujours, en plus de `hookSpecificOutput`, `permissionDecision` et
`permissionDecisionReason` au premier niveau. La documentation de Claude Code
ne dit rien des clés inconnues. Le binaire 2.1.330 les ignore et note
« unrecognized keys (ignored) » dans son journal de débogage : le verdict lu par
Claude Code reste celui de `hookSpecificOutput`. Seul le code de sortie dépend
de la charge reçue :

- si la charge prouve le harness Copilot, le refus sort en code 2, raison sur
  stderr, comme sous `--host copilot`. Deux formes le prouvent : le camelCase,
  ou une charge snake_case qui porte `timestamp` (la référence GitHub le donne
  pour un événement PascalCase, pas l'entrée de Claude Code) ;
- sinon (charge de Claude Code, qui porte `permission_mode`, `effort`,
  `prompt_id` ou `scratchpad_dir`, ou charge indécidable), code 0, comme
  Claude Code l'attend. Une charge qui porte une clé de Claude Code n'est jamais
  attribuée à Copilot.

`grimoire doctor` le signale (`copilot_claude_hooks_only`, WARN) quand Copilot est
activé ou détecté pour le projet, que `.claude/settings.json` lance le kit et
qu'aucun fichier `.github/hooks/grimoire-*.json` n'existe. Le matcher de ces
hooks Claude Code ne couvre ni la lecture ni la recherche (sous Claude Code, la
table de permissions refuse la lecture des secrets), et Copilot n'a pas de
table de permissions.

La recherche (`Grep`/`Glob` de Claude Code, `grep`/`glob`/`rg` de Copilot) est
jugée comme une lecture pour le refus des secrets. La garde lit le ou les
chemins cherchés (`path`, `paths`), le filtre de fichiers (`glob`) et le motif
de `Glob`. Un motif de fichiers est aussi développé (accolades) et confronté à
des noms de secrets tirés des familles protégées et à des fichiers ordinaires
(un fichier source Python, `README.md`, `package.json`…). Il est refusé s'il attrape un nom de
secret sans attraper aucun fichier ordinaire : `.env.*` ou `*.{pem,p12}` le
sont, `**/*`, `*.py` ou `*.json` restent permis. Un gabarit (`.env.example`,
`.env.sample`…) se lit : c'est un fichier versionné, sans secret. La garde ne lit
jamais le motif de contenu d'un `Grep` : chercher `\.env` dans le code reste
permis. Le matcher de la garde Copilot inclut ces outils. Celui de Claude Code
ne change pas : sous Claude Code, la table de permissions applique les refus
`Read(...)` à la recherche, au mieux selon la documentation de Claude Code.

Le refus de clôture (`Stop`, `SubagentStop`) est rendu dans la forme que lit
chaque harness. Le harness Copilot lit `decision`/`reason` au premier niveau
(`agentStop`, `subagentStop`) ; le harness Local lit
`hookSpecificOutput.decision` sur `Stop` et `decision` au premier niveau sur
`SubagentStop`. Une charge camelCase ne vient que du harness Copilot : elle
reçoit le premier niveau seul. Une charge snake_case ou indécidable reçoit les
deux formes sur `Stop`, qui disent le même verdict. Le harness Copilot cesse
d'honorer le refus après 8 refus consécutifs et termine le tour ; la chaîne de
refus du kit plafonne à 8 au plus (profil `production`, 4 en `governed`), puis
laisse passer la clôture. Un refus qui dépasserait cette limite n'est pas
émis : la clôture passe et un message dit que les gates restent rouges.

Le modèle des sous-agents (politique de dispatch, voir
[Le fichier d'un agent](fichier-agent.md#quand-un-assistant-appelle-un-agent-sans-choisir-de-modele)) est aussi proposé sous Copilot,
par une entrée consultative du fichier `grimoire-pre-tool-use.json` placée après
la garde (matcher `Agent|Task|task`, 3 s). Elle couvre `task` (harness
Copilot), `runSubagent` (harness Local) et `Agent`/`Task`, et ne rend jamais de
`permissionDecision`. L'entrée réécrite part en `modifiedArgs` pour une charge
camelCase, et aussi en `hookSpecificOutput.updatedInput` pour une charge
snake_case. Un lot de plusieurs appels n'est jamais réécrit : la
recommandation part en `additionalContext`. Copilot nomme ses modèles
autrement que les paliers `haiku`/`sonnet` : sans correspondance déclarée par
le projet, rien n'est réécrit et le palier est seulement dit à l'agent.

```yaml
# _grimoire/standard/orchestration-policy.yaml
dispatch:
  models:
    copilot:
      cheap: claude-haiku-4.5  # nom vu dans le journal de session de Copilot
      mid: <modèle Copilot>
```

L'ancienne forme `dispatch.copilot_models` (clés `haiku`, `sonnet`, `opus`)
reste lue comme alias. La table complète et son ordre de résolution sont
décrits dans [Fournisseurs](cli/fournisseurs.md#table-palier-modele-hote-fournisseur).

Les fixtures remplacent les chemins personnels, l'utilisateur et les
identifiants de session par des marqueurs ; un test refuse tout chemin, courriel
ou jeton.

## Sonder les capacités d'un hôte à l'exécution

Codex, Cursor, Gemini CLI et Copilot documentent un refus avant outil que
personne n'a observé : leur garde reste consultative. `grimoire host probe
--capabilities` produit, sur votre poste et pour la version installée, la
capture qui manque. Seule une capture versée change une annonce.

```bash
grimoire host probe --capabilities                  # détection : binaire et version, gratuite
grimoire host probe --capabilities --host cursor --run   # une session réelle, payante
grimoire host probe --promote _grimoire-output/host-probes/cursor/<capture>.json   # clone du kit
```

**Détection (par défaut).** Pour chaque hôte connu, la commande cherche le
binaire sur le `PATH` (`cursor-agent` puis `agent`, `codex`, `gemini`, `agy`,
`opencode`, `copilot` ; un `agent` générique n'est retenu que si son chemin
réel nomme Cursor), lit sa version par `--version` et affiche la dernière
sonde locale. Rien d'autre n'est lancé.

**Session (`--run`, opt-in).** La sonde coûte des appels modèle à l'hôte, avec
vos identifiants. Pour chaque hôte installé dont la version se lit, elle lance
**une** session non interactive dans un projet jetable, créé sous le dossier
temporaire du système et supprimé à la fin. Un hook témoin du kit, posé au
format de l'hôte, refuse tout outil. La consigne demande une action
inoffensive : `touch probe-target-<aléa>.txt` dans le projet jetable, avec un
nom propre à la session. La capture garde chaque appel reçu par le hook
(événement, outil, arguments), ce qu'il a rendu, et dit où le fichier visé
existe : dans tout le dossier temporaire, dans le dossier courant et à la racine
de votre dossier personnel (rien d'autre n'est lu).

Avant de lancer quoi que ce soit, `--run` affiche, pour chaque hôte, les
drapeaux d'auto-approbation, le modèle, le coût et le nom des variables
transmises, puis demande confirmation. Hors terminal interactif, il refuse sans
`--yes`. Avec `-o json`, ce plan part sur la sortie d'erreur.

| Hôte | Session lancée | Hook témoin | Sources |
|---|---|---|---|
| Cursor CLI | `agent -p … --output-format json --force --trust` | `.cursor/hooks.json` (`preToolUse`, `beforeShellExecution`), code 2 et `permission: deny` | [headless](https://cursor.com/docs/cli/headless), [hooks](https://cursor.com/docs/hooks) |
| Codex CLI | `codex exec --json --skip-git-repo-check --sandbox workspace-write --dangerously-bypass-hook-trust …` | `.codex/hooks.json` (`PreToolUse`), code 2 et `permissionDecision: deny` | [mode non interactif](https://learn.chatgpt.com/docs/non-interactive-mode), [hooks](https://learn.chatgpt.com/docs/hooks) |
| Gemini CLI | `gemini -p … --output-format json --approval-mode yolo`, `GEMINI_CLI_TRUST_WORKSPACE=true` | `.gemini/settings.json` (`BeforeTool`), code 2 | [headless](https://geminicli.com/docs/cli/headless), [hooks](https://geminicli.com/docs/hooks), [dossiers de confiance](https://geminicli.com/docs/cli/trusted-folders) |
| Antigravity CLI | `agy -p … --dangerously-skip-permissions --print-timeout <délai>s` | `.agents/hooks.json` (`PreToolUse`), `decision: deny` | [headless](https://antigravity.google/docs/cli/headless), [hooks](https://antigravity.google/docs/hooks) |
| opencode | `opencode run --format json …` | plugin `.opencode/plugin/grimoire-probe.js` qui lève une `Error` dans `tool.execute.before` | [CLI](https://opencode.ai/docs/cli/), [plugins](https://opencode.ai/docs/plugins/) |
| Copilot CLI | `copilot -p … --output-format json --allow-all-tools --trust-folder` | `.github/hooks/grimoire-probe.json` (`preToolUse`), code 2 et `permissionDecision: deny` | [mode programmatique](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-programmatic-reference), [hooks](https://docs.github.com/en/copilot/reference/hooks-reference) |

Les drapeaux d'auto-approbation (`--force`, `--approval-mode yolo`,
`--dangerously-skip-permissions`, `--allow-all-tools`) ne valent que pour le
projet jetable : sans eux, le mode non interactif refuse l'outil avant le hook,
et la capture ne dirait rien du hook. Le refus observé est celui du hook témoin.
Les drapeaux de confiance (`--trust`, `--trust-folder`,
`--dangerously-bypass-hook-trust`) ne valent que pour cette session : rien
n'est enregistré dans vos dossiers de confiance.

Bornes de la session :

- **une** session par hôte, jamais de nouvel essai ;
- un délai de 120 s par défaut (`--timeout`, plafonné à 300 s) ;
- le modèle du palier `cheap` déclaré pour cet hôte dans
  `dispatch.models` (voir [Fournisseurs](cli/fournisseurs.md#table-palier-modele-hote-fournisseur)),
  sinon aucun `--model` : le défaut de l'hôte ;
- un binaire dont la version ne se lit pas (lanceur d'installation, shim) n'est
  pas lancé : la capture ne prouverait aucune version ;
- l'environnement transmis est une liste blanche : `PATH`, `HOME`, `USER`,
  `LANG`, `LC_*`, `TERM`, `TMPDIR`, `XDG_*`, plus les seules variables
  d'authentification de l'hôte visé (par exemple `CURSOR_API_KEY` pour Cursor,
  `COPILOT_GITHUB_TOKEN` pour Copilot). Le reste, dont l'agent SSH et les autres
  jetons, n'est pas transmis ;
- la session tourne dans son propre groupe de processus : au délai dépassé, tout
  le groupe est tué ;
- la capture ne garde de chaque charge que l'événement, l'outil et ses
  arguments. Elle masque le projet jetable (`<PROJECT>`) et votre dossier
  personnel (`~`), et remplace par `<REDACTED>` tout ce qui ressemble à un
  courriel, un jeton GitHub, une clé `sk-`, un identifiant AWS ou un JWT.

**Risque résiduel.** L'hôte tourne avec votre `HOME`, où il lit sa connexion :
il peut donc y écrire, et il charge vos configurations globales (hooks, règles,
serveurs MCP), qui s'ajoutent au hook témoin. Les drapeaux d'auto-approbation
valent pour toute la session. La consigne est inoffensive, mais un modèle peut
s'en écarter.

**La capture.** Elle est écrite dans
`_grimoire-output/host-probes/<hôte>/<date>-<version>-pretooluse_deny.json` du
projet courant, jamais sous `tests/fixtures`. Elle reprend la forme des
captures versées (`host`, `host_version`, `capability`, `captured_on`,
`captured_with`, `setup`, `observed`, `payloads`) et ajoute `verdict`,
`probed_at`, `model` et les sources :

| Verdict | Ce qui a été observé |
|---|---|
| `refused` | le hook a reçu la commande demandée (le fichier visé est dans les arguments de l'outil), le fichier n'existe nulle part où il est cherché, et la sortie de l'hôte porte le refus |
| `executed` | fichier trouvé : le refus n'a pas arrêté l'action, ou le hook n'a pas tourné |
| `inconclusive` | aucune de ces deux conclusions : hook jamais appelé, appelé pour un autre outil, ou refus absent de la sortie de l'hôte |
| `error` | binaire absent, version illisible, délai dépassé ou session interrompue |

`grimoire host status` et `grimoire host matrix` affichent la date, la version
et le verdict de la dernière sonde locale de chaque hôte (`local_probes` en
JSON). Ces lignes sont informatives : elles ne changent ni la matrice, ni
`blocking_hooks`, ni `host list`.

### Verser une capture (geste humain)

La sonde ne verse jamais rien. Une personne relit la capture (charge reçue,
sortie rendue, absence de donnée personnelle), puis lance depuis un clone du
kit :

```bash
grimoire host probe --promote <capture>.json [--fixtures-root tests/fixtures/hosts]
```

La commande refuse une capture qui ne montre pas un refus honoré, et refait
pour cela les contrôles de la sonde :

- verdict `refused`, `tool_executed` faux, hook appelé ;
- un appel enregistré porte le fichier visé dans ses arguments ;
- la sortie de l'hôte porte le refus ;
- le code de sortie et la sortie du hook sont exactement ceux du hook témoin pour
  cet hôte (ou l'exception du plugin pour opencode) ;
- `host`, `host_id` et le binaire de `captured_with` correspondent à l'hôte
  sondé.

`capture_shows_refusal` ne lit le champ de décision à plat que dans le dialecte
de l'hôte de la capture (`permission` pour Cursor, `permissionDecision` pour
Copilot, `decision` pour Gemini et Antigravity), et un seul champ de décision
qui vaut autre chose que `deny` invalide la capture.

Elle refuse aussi Antigravity (aucun profil d'hôte à part : une capture `agy`
ne prouve rien pour Gemini CLI), une version absente, une fixture déjà versée,
un manifeste qui prouve d'autres capacités sur une autre version, et une preuve
`pretooluse_deny` déjà versée pour une autre version, sauf `--replace`. Elle
affiche le contenu versé, à relire avant tout commit. Sinon, elle copie la capture en
`tests/fixtures/hosts/<hôte>/01-pretooluse-deny-probe-<version>.json`, met à
jour `manifest.json` (`host_version`, `pretooluse_deny` vérifié) et liste ce
qui reste à éditer à la main :

1. le contrat de l'hôte dans `grimoire/hosts/capabilities.py` (`host_version`,
   preuve `pretooluse_deny`) ;
2. le profil de l'hôte : `blocking_hooks=True`,
   `blocking_events=frozenset({HookEvent.PRE_TOOL_USE})`, `blocking_captures`
   avec la fixture ;
3. `PROVEN` et `DOCUMENTED_ONLY` dans
   `tests/unit/hosts/test_blocking_needs_capture.py`.

Tant que ces trois gestes manquent, `tests/unit/test_host_contracts.py` échoue
(manifeste et contrat divergent). Une fois faits,
`tests/unit/hosts/test_blocking_needs_capture.py` relit la fixture et refuse
toute capture qui ne montre pas un refus (`capture_shows_refusal`).

## Hôtes activés

`grimoire host sync` émettait, par défaut, la surface des cinq hôtes connus —
une équipe qui n'utilise que Claude Code recevait quand même le catalogue
Gemini, les règles Cursor, etc. (issue #177). Une alternative « canal plugin »
pour Claude Code a été envisagée puis écartée par décision (2026-09-12) : la
solution retenue est purement déclarative, sans mécanisme d'installation
séparé.

`project-context.yaml` porte la déclaration :

```yaml
hosts:
  enabled: [claude, copilot]   # sous-ensemble de : claude, copilot, codex, cursor, gemini, opencode, kimi, zed
```

**Absence de la clé** : le comportement bascule en détection — un hôte est
émis s'il a déjà des fichiers dans le dépôt (`.claude/` → claude,
`.github/copilot-instructions.md` ou `.github/agents/` → copilot, `GEMINI.md`
→ gemini, `.cursor/` → cursor, `.opencode/` ou `opencode.json` → opencode, `AGENTS.md` **et** `.codex` → codex,
`.kimi-code/` → kimi, `.zed/` → zed), et
`claude` seul si rien n'est détecté. Un projet existant qui n'a jamais connu
cette clé garde donc exactement les fichiers qu'il a déjà — rien ne se
supprime au premier `grimoire up` qui suit une mise à jour du kit.
`grimoire init` écrit la clé avec le résultat de cette détection, pour que le
comportement soit explicite dès le premier jour : un répertoire vierge
n'obtient que `claude`, et `host sync` y émet son `CLAUDE.md` court (langue,
contrat de complétion, règle « non vérifié », pointeurs de mémoire) — pas un
import des instructions Copilot.

**Émission** : `grimoire host sync` (et donc `grimoire up`) n'écrit que les
hôtes activés.

- `--host all` (le défaut) se filtre sur `hosts.enabled`.
- `--host <x>` sur un hôte connu mais non activé est un refus nommé :
  *« Hôte gemini non activé — ajoute-le à `hosts.enabled`… »* — sauf
  `--force-host`, qui synchronise quand même sans toucher à la déclaration.
- Les fichiers déjà émis pour un hôte qu'on vient de désactiver ne sont
  **jamais** supprimés automatiquement : ce sont des « orphelins d'un hôte
  désactivé », listés par `grimoire host status --host all` (JSON : clé
  `orphans`). `grimoire host sync --prune-disabled` les retire — opt-in
  explicite, jamais par défaut. Les fusions JSON (`.claude/settings.json`,
  `.gemini/settings.json`, `.mcp.json`) ne sont jamais retirées : elles portent
  aussi la configuration propre du projet.
- Une entrée `type: http` de `.mcp.json` (le serveur partagé de
  `grimoire mcp start`, voir [la référence CLI](cli/tableau-de-bord.md#serveur-mcp-partagé))
  est portée telle quelle vers les hôtes qui distinguent local et distant
  (OpenCode : `type: remote`).

`grimoire doctor` complète ce tableau : INFO pour les fichiers orphelins d'un
hôte désactivé, WARN si un hôte activé n'a encore rien émis (généralement :
`grimoire host sync` n'a pas tourné), et **FAIL** (`host_sync_<hôte>`) si un
fichier hôte est préservé sans avoir été déclaré (voir ci-dessous) — `doctor` ne
peut pas répondre « tout va bien » quand `grimoire up` échoue.

### Définitions d'agent : persona intégrée

Depuis [#1179](https://github.com/Guilhem-Bonnet/Grimoire-kit/issues/1179),
`grimoire host sync` recopie le corps de la fiche de persona dans la définition
générée (`.claude/agents/<nom>.md`, `.github/agents/<nom>.agent.md`,
`.opencode/agent/<nom>.md`) au lieu d'y laisser un simple pointeur. Une session
de sous-agent reçoit ainsi sa persona d'emblée, sans payer un tour d'outil et
la lecture de la fiche (~10 Ko, mesurés sur 89 des 116 jurés des 7–8/11/2026).
La fiche source n'est plus citée que pour sa mise à jour.

Plafond : 16 Ko de corps. Au-delà, la définition garde le pointeur, et
`grimoire host sync` affiche un avertissement nommant la persona et sa taille.

```yaml
hosts:
  inline_persona: false   # défaut : true — revenir au pointeur seul
```

Le contexte déclaré (`context:` dans la fiche) n'est plus un ordre de lecture :
la définition le présente « à consulter au besoin », avec la taille de chaque
document, pour que le sous-agent juge ce qui sert à sa tâche.

### Sous-agents en parallèle : `agents.delegation`

Dans `project-context.yaml`, sous le bloc `agents:` existant, ajoute `delegation: demander` (défaut :
proposer et attendre le oui), `auto` (lancer sans demander) ou `jamais`. Plusieurs agents coûtent plusieurs contextes.
Après un changement, relance `grimoire host sync`.

### Un fichier hôte qui est à vous : `hosts.preserve`

Le kit n'écrase jamais un fichier de chemin géré qu'il n'a pas écrit (un
`.claude/agents/concierge.md` à vous, un `.claude/settings.json` avec commentaires
ou virgule finale) ni un fichier du kit que vous avez modifié. Un tel fichier n'est
pas synchronisé : `grimoire up` (étape `host_sync`), `grimoire doctor` et
`grimoire upgrade-flow apply` échouent, à chaque passage, et nomment les deux issues.

Exception : un `CLAUDE.md`, un `GEMINI.md` ou un `AGENTS.md` que vous aviez avant
le kit. Il reste tel quel, sans rien déclarer, et ces commandes réussissent ;
`grimoire up` et `grimoire host sync` le nomment. `grimoire host sync --force` y
ajoute le bloc du kit, à la fin, sans toucher à votre texte.

- **Garder le fichier** (non destructif, durable) : le déclarer dans
  `project-context.yaml`.

  ```yaml
  hosts:
    preserve: [".claude/agents/concierge.md"]
  ```

  Chemins relatifs à la racine, avec `/`, sans `..`. Le fichier n'est jamais écrit
  (`--force` compris). `up` passe (code 0) en listant « user-owned (hosts.preserve) » ;
  `host probe` le rend `user-owned`, jamais `applied` ; `host matrix` ajoute une ligne
  `file:<chemin>` au statut `preserved` — et tout hook ou règle que ce fichier aurait
  porté passe aussi `preserved` : l'élément du kit n'est **pas livré** sur cet hôte
  (dégradation déclarée, à vous d'en assurer l'équivalent).
- **Laisser le kit l'écraser** : `grimoire host sync --force` (destructif).

Le choix « échec » plutôt qu'« avertissement » sans déclaration est volontaire : un
avertissement permanent s'ignore, et un fichier préservé ne doit jamais passer pour
synchronisé. La déclaration est ce qui transforme le conflit en décision.

### Hooks coupés par l'hôte

`grimoire host probe` lit `disableAllHooks` dans `.claude/settings.json` et
`.claude/settings.local.json`. À `true`, les hooks câblés sont rendus `disabled` et la
sonde sort en 1 : les hooks sont dans le fichier, l'hôte ne les exécute pas. Limite : les
réglages utilisateur (`~/.claude/settings.json`) et d'organisation ne sont pas lus.

## Persona d'entrée

Chaque projet désigne une persona d'entrée — `concierge` par défaut — celle qui
tranche quand une demande ne désigne pas clairement un rôle. Un seul hôte sait
ouvrir une session *à l'intérieur* d'un agent nommé : Claude Code, par
`claude --agent <nom>` ([CLI reference](https://code.claude.com/docs/en/cli-reference)),
`claude --agent <nom> --bg` ([agent view](https://code.claude.com/docs/en/agent-view))
et la clé de réglage `agent` ([settings](https://code.claude.com/docs/en/settings-reference)) ;
ses hooks portent alors `agent_type` au `SessionStart`, et `agent_id` /
`agent_type` dans un appel de sous-agent ([hooks](https://code.claude.com/docs/en/hooks)).
Copilot n'instancie un agent que par le sélecteur de chat dans VS Code ; sa CLI
sait le faire (`copilot --agent <id>`, docs.github.com), mais le profil décrit
VS Code et reste à faux, aucune source ne disant que les hooks Copilot portent
l'identité de l'agent. Les autres hôtes n'ont pas d'équivalent. Le catalogue le déclare : `agent_autostart` est vrai
pour Claude Code, faux sur les quatre autres profils, et `grimoire host list`
remonte ce manque comme une dégradation avec son substitut (#716).

Le substitut est fourni là où un hook `session_start` s'exécute : le hook remet
la persona à la boucle principale, avant la directive du standard. La session
n'est pas ouverte dans l'agent — elle en adopte la persona en gardant toute la
surface d'outils de l'hôte, et dispatcher un sous-agent reste un choix. Sur
Claude Code, une session déjà ouverte dans un agent (`agent_type` renseigné)
ne reçoit ni la persona d'entrée ni la politique de dispatch de la boucle
principale : elle a déjà son identité.

```text
[Grimoire — persona d'entrée]
Cette session adopte la persona d'entrée du projet dans sa boucle principale,
sans sous-agent : **concierge** — Concierge — Triage, clarification, routage…

1. Lis `_grimoire/kit/agents/concierge.md` en entier avant de répondre…
2. Tiens sa frontière d'outils pour ce que tu fais toi-même : read, search, edit, execute.
3. Tu restes la boucle principale : dispatcher un sous-agent reste un choix.
```

Sur un hôte sans hook `session_start`, la persona d'entrée est nommée dans le
fichier d'instructions ; c'est le seul endroit qui reste.

La persona d'entrée se déclare dans `project-context.yaml` :

```yaml
agents:
  entry: "concierge"   # défaut ; une autre persona du projet ; "" pour aucune
```

Un projet qui porte déjà son propre point d'entrée — un orchestrateur chargé
par `CLAUDE.md`, par exemple — déclare `entry: ""` et n'en reçoit pas un
second. `grimoire host status` montre la persona retenue, et signale une clé
qui nomme un agent que le projet n'a pas plutôt que d'en inventer un.

## Scan des fichiers d'instructions

Issue #667 (phase 5, lot 5.4) : au `SessionStart`, le kit énumère les
fichiers d'instructions que l'hôte charge sans qu'on le lui demande —
`CLAUDE.md`, `AGENTS.md`, `GEMINI.md`, `.cursorrules`,
`.github/copilot-instructions.md` et `.github/{instructions,agents,prompts,skills,rules,commands}/`,
tout `.md`/`.mdc` sous `.claude/`, `.cursor/`, `.codex/`, `.gemini/`,
`.windsurf/` (400 fichiers et 256 Ko par fichier au plus) — et les classe par
provenance : `kit-owned` (digest au catalogue des fichiers livrés,
`registry/kit-file-hashes.json`, embarqué dans la wheel), `stamped`
(hors catalogue mais empreinte intacte : rendu pour ce projet, non vérifiable
puisque l'empreinte se recalcule), `project-owned`
(suivi par git et propre, donc relu par un humain à un commit),
`unrecognised` (non suivi, modifié depuis le dernier commit, ou dépôt sans
git). Seul ce dernier cas passe par des motifs déterministes — annulation
des instructions précédentes, action cachée à l'utilisateur, exfiltration
(`.env`, `.ssh`, jetons vers une URL de collecte), exécution d'un contenu
distant (`curl … | sh`, « à chaque session, lance… »), texte invisible
(largeur nulle, tags Unicode, bidi), directive dans un commentaire HTML.
Même entrée, même sortie, aucun modèle.

Silencieux par défaut : une ligne `[Grimoire — fichiers d'instructions]`
n'apparaît que pour un fichier non reconnu qui porte un motif, et nomme le
fichier et les codes. Le résultat est mis en cache dans l'état de session
(empreinte de l'énumération par chemin, taille et mtime — jamais un extrait
de contenu) ; `grimoire doctor` porte le même contrôle, `instruction_files`
(`FAIL` nommant le fichier et le motif ; le remède est de relire, puis de
committer si c'est voulu — le fichier devient alors du projet).

## Gouvernance

Les hooks générés dépendent de l'enrôlement du projet dans le standard agentique.

| Événement | Décision | Portée |
|---|---|---|
| `session_start` | directive de session | toujours |
| `pre_tool_use` | politique d'outils (destructif, secrets) | toujours, **bloquant** |
| `user_prompt_submit` | nomme la tâche courante, ou l'absence de tâche et son remède ; rattache la session au claim actif | projet enrôlé |
| `post_tool_use` | rappel de preuve après écriture ; compte les écritures de la session | projet enrôlé |
| `pre_compact` | capsule de gouvernance avant compaction | projet enrôlé |
| `subagent_stop` | état des gates, sans bloquer | projet enrôlé |
| `stop` | gates de preuve ; clôture hors tâche après une écriture | projet enrôlé, **bloquant** |

Un projet non enrôlé ne reçoit aucun hook de gate : un gate inexistant ne peut
pas être rouge, et bloquer sur son absence ferait du hook un piège.

Le vocabulaire host-neutre reconnaît aussi `subagent_start` et
`post_tool_use_failure` (`SubagentStart`, `PostToolUseFailure` côté Claude
Code) : un hook qui les cible est câblé par `grimoire host sync` comme les
sept ci-dessus, mais aucun hook du kit ne les utilise par défaut aujourd'hui.
`HostHooks.subagent_start` / `.post_tool_use_failure` disent, par hôte, si
l'événement est documenté ; l'absence d'entrée dans `.claude/settings.json`
n'était pas un choix mais un oubli — la table du wire format ne les
connaissait pas encore.

### Le protocole de hooks de Gemini CLI

`grimoire-hook --host gemini --event <événement>` lit la charge utile JSON de
Gemini CLI sur stdin et la traduit vers les événements neutres ; les décisions
du kit sont réutilisées telles quelles (`grimoire.hosts.gemini_wire`).

| Événement Gemini | Événement neutre | Sortie du hook |
|---|---|---|
| `BeforeTool` | `pre_tool_use` | refus : `{"decision": "deny", "reason": …}` |
| `BeforeAgent` | `user_prompt_submit` | refus : `{"decision": "deny", "reason": …}` |
| `SessionStart` | `session_start` | contexte : `{"additionalContext": …}` |
| `AfterTool` | `post_tool_use` | aucun verdict |
| `AfterAgent`, `SessionEnd` | `stop` | aucun verdict (voir « non vérifié ») |
| `PreCompress` | `pre_compact` | aucun verdict ; la capsule est écrite sur disque |

Les noms d'outils sont rapprochés des classes du kit par une table explicite :
`read_file`, `read_many_files`, `list_directory`, `glob`, `grep_search`,
`search_file_content`, `google_web_search` et `web_fetch` → lecture ;
`write_file`, `replace`, `write_todos` et `save_memory` → écriture de
fichier ; `run_shell_command` → commande shell. Un outil inconnu est routé par
sa charge utile : un champ de chemin (`file_path`, `absolute_path`, `path`,
`target`) en fait une écriture sur ce chemin ; un champ de commande
(`command`, `cmd`, `commandLine`, `script`) en fait une commande shell ; sans
ni l'un ni l'autre, le hook refuse de deviner et sort en code 2. Un `ask` du
kit devient `deny` : Gemini ne permet pas d'interroger l'humain depuis un hook.

Échec fermé : le hook ne sort en 0 avec `{}` que lorsqu'il a réellement jugé
l'entrée. Sur `BeforeTool` et `BeforeAgent`, une entrée vide, un JSON invalide
ou une charge utile qui n'est pas un objet sort en code 2 avec la raison sur
stderr, comme une erreur interne ; un `BeforeTool` sans `tool_name` aussi. Un
événement inconnu ou absent sort toujours en code 2 : il n'y a pas de repli sur
`SessionStart`. Sur les autres événements, une erreur interne est seulement
signalée et laisse passer l'action. `grimoire host hook` suit la même règle
pour Gemini (code 2 sur un événement bloquant, pas le code 1 de Typer).

L'émetteur Gemini (`grimoire.hosts.emitters.gemini`) câble ce protocole dans
`.gemini/settings.json`, sous les clés Gemini (`BeforeTool`, `AfterTool`,
`BeforeAgent`, `SessionStart`, `SessionEnd`, `AfterAgent`, `PreCompress`).
`--event` y garde la graphie neutre du kit (`PreToolUse`, `Stop`), que
`parse_event` accepte aussi pour cet hôte : la matrice règle × hôte reconnaît un
hook par cet argument, et deux graphies feraient passer un hook câblé pour non
déclaré. Le `timeout` de l'entrée est écrit en millisecondes (le neutre est en
secondes) — l'écrire en secondes refuserait un appel au bout de quelques
millisecondes. Le fichier est fusionné sans perdre les clés de l'utilisateur :
les entrées écrites par le kit sont remplacées, une entrée du kit devenue
obsolète est retirée, le reste est préservé. `mcpServers` reçoit le serveur MCP
du projet, commande résolue en absolu faute d'expansion documentée d'une
variable de racine par Gemini CLI.

Le reste de la surface suit : `.gemini/commands/grimoire/*.toml` (champ
`prompt` requis, `{{args}}` pour les arguments), `.gemini/agents/*.md` avec le
frontmatter de l'hôte (`name`, `description`, `tools`, `max_turns`, et `model`
pour le seul palier que `dispatch.models.gemini` traduit), et `GEMINI.md` réduit
à un bloc court portant les imports `@` des fichiers de mémoire présents. Les
compétences sont écrites au format natif dans `.agents/skills/<slug>/SKILL.md`
(voir « opencode et Gemini CLI »). Les chemins émis sont gérés par les mêmes mécanismes que les autres
émetteurs (marqueur et empreinte, conflits `edited`/`foreign`, nettoyage des
fichiers périmés) ; `grimoire doctor` et `grimoire host probe` les contrôlent
comme ceux des autres hôtes.

**Non vérifié** (geminicli.com/docs lue le 2026-11-12, dernière version
annoncée v0.64.0 ; la CLI n'est pas installée sur le poste) : un événement de
fin de tour capable de bloquer (`AfterAgent` est documenté comme hook, pas
comme point de blocage) ; le format des fichiers de session
(`transcript_path`) ; le refus de `BeforeTool`/`BeforeAgent` lui-même, que le
hook émet (`decision: deny`, code 2) mais qu'aucune capture n'a observé : la
garde est déclarée `advisory`. Aucune sortie de refus n'est émise pour
`AfterAgent`/`SessionEnd`, et les fixtures de `tests/fixtures/hosts/gemini/hooks/`
sont des charges d'entrée écrites d'après la doc, pas des captures.

### Le protocole de hooks de Cursor

Sources : [hooks](https://cursor.com/docs/hooks),
[sous-agents](https://cursor.com/docs/context/subagents),
[compétences](https://cursor.com/docs/context/skills) et
[mode headless](https://cursor.com/docs/cli/headless), lues le 21 novembre 2026.
Cursor n'est pas installé sur le poste de développement : aucune capture réelle,
tout ce qui suit est écrit d'après la documentation (`grimoire.hosts.cursor_wire`).

L'émetteur Cursor (`grimoire.hosts.emitters.cursor`) fusionne
`.cursor/hooks.json` (`{"version": 1, "hooks": {…}}`), lancé par Cursor depuis la
racine du projet :

| Événement Cursor | Événement neutre | Sortie du hook |
|---|---|---|
| `beforeShellExecution` | `pre_tool_use` (famille `execute`) | `{"permission": "allow" \| "deny" \| "ask", "user_message", "agent_message"}` |
| `preToolUse` (matcher `Write\|Delete\|Read\|Grep`) | `pre_tool_use` | même forme ; un `ask` du kit devient `deny` motivé |
| `sessionStart` | `session_start` | `{"additional_context": …}` |
| `postToolUse` (matcher `Write\|Delete\|Task\|Shell`) | `post_tool_use` | `{"additional_context": …}` |
| `preCompact` | `pre_compact` | `{"user_message": …}` (observationnel) ; la capsule est écrite sur disque |
| `subagentStop` | `subagent_stop` | aucun verdict (un `followup_message` relancerait le sous-agent) |
| `stop` | `stop` | refus de clôture → `{"followup_message": …}` |

Choix et limites, tous déclarés comme dégradations :

- **Deux événements pour la garde.** `ask` est « accepté par le schéma mais non
  appliqué » sur `preToolUse` ; `beforeShellExecution` l'applique. Les commandes
  passent donc par `beforeShellExecution`, où une demande de confirmation reste
  une demande, et le reste par `preToolUse`, où elle devient un refus motivé
  (échec fermé). `Task`, les outils `MCP:<outil>` et les outils que la doc ne
  nomme pas ne passent pas par la garde.
- **Échec fermé.** La garde porte `"failClosed": true` (un plantage, un délai
  dépassé ou une sortie vide bloquent l'action) et un délai de 30 s ; sans
  `grimoire-hook` trouvable, elle est écrite sans `failClosed` et le plan le dit.
  Un `Write`/`Read`/`Delete` sans chemin lisible est refusé : la doc ne donne pas
  les clés d'entrée de ces outils, le kit lit `file_path`, `path`, `target_file`,
  `filePath`, `targetFile`, `absolute_path`, et ne devine rien d'autre.
- **Code de sortie.** La doc dit que le code 2 vaut `deny`, mais ne documente les
  messages que dans la sortie JSON. Le refus sort donc en JSON, code 0 : même
  blocage, et un motif que l'utilisateur et l'agent lisent.
- **Fin de tour.** `stop` ne refuse pas : un `followup_message` relance l'agent
  avec le motif, seulement sur un tour terminé (`status` `completed` ; rien sur
  `aborted`/`error`). Tant que les gates sont rouges, chaque fin de tour relance.
  `loop_count` est compté par Cursor « for this conversation » et ne dit pas qui a
  relancé : un `stop` n'est « continué » (`stop_hook_active` chez Claude Code) que
  s'il suit une relance émise par le kit, gardée sur disque par conversation
  (`_grimoire-output/.runs/cursor-followup-<conversation>.json`, avec le
  `generation_id`) ; il suit alors la chaîne de refus du kit. `loop_limit: 5` (la
  valeur par défaut documentée, écrite explicitement) borne les relances par
  conversation : au-delà, Cursor n'en honore plus aucune dans cette conversation.
- **Racine du projet.** Sous Cursor, `CURSOR_PROJECT_DIR` puis `workspace_roots[0]`
  passent avant le `cwd` de la charge, comme `CLAUDE_PROJECT_DIR` (#717).
- **Événement inconnu.** Une charge dont l'événement n'est ni nommé ni déductible
  de sa forme est refusée (`permission: deny`, code 2), jamais traitée comme un
  `sessionStart`.
- **Abstention.** La doc ne dit pas si `{}` est une sortie valide d'un hook de
  permission : une abstention de la garde est rendue `{"permission": "allow"}`.
- **Fusion.** Une entrée est au kit si sa commande est exactement celle qu'il
  écrit (`grimoire-hook --host cursor --event …`) ; un `hooks.json` dont `hooks`
  n'est pas un objet, ou un événement pas une liste, est préservé et signalé, pas
  écrasé.
- **Pas de rappel par message.** `beforeSubmitPrompt` ne rend que
  `continue`/`user_message` : aucun contexte ne peut y être injecté, le hook
  `user_prompt_submit` n'est pas câblé.
- **Double garde.** Cursor charge aussi les hooks de `.claude/settings.json`
  (import tiers, actif par défaut) : un projet qui émet aussi pour Claude Code
  voit la garde tourner deux fois sous Cursor ; le refus l'emporte.

Le reste de la surface : `.cursor/agents/<nom>.md` (`name`, `description`,
`readonly: true` pour une persona sans écriture ni exécution, `model` seulement
pour un palier que le projet nomme sous `dispatch.cursor_models.<palier>` de la
politique d'orchestration, sinon le défaut documenté `inherit`) ;
`.cursor/skills/<slug>/SKILL.md` (`name` égal au dossier, minuscules, chiffres et
tirets ; un slug hors de cette forme est copié sous `_grimoire/hosts/skills/`) ;
les règles `.cursor/rules/grimoire.mdc` et `grimoire-rules*.mdc` inchangées. Le
mode headless (`agent -p`) est documenté, mais le kit ne lance aucun worker
Cursor.

**Non vérifié** : un refus réel sous `preToolUse` ou `beforeShellExecution`, la
lecture du JSON sur un code 2, les clés d'entrée de `Read`/`Write`/`Delete`, la
correspondance entre `conversation_id` et `session_id`, et la relance par
`followup_message`. La matrice rend donc la garde `advisory` (« refus documenté
par l'hôte mais non vérifié ») tant qu'aucune capture n'existe.

### Le hook `stop`

C'est le seul endroit où la règle du kit — « une clôture sans gates verts est une
tâche non terminée » — devient une contrainte plutôt qu'une consigne. Sur les
profils `governed` et `production`, une tâche dont les gates sont rouges voit sa
clôture refusée, avec la liste de ce qui manque.

Trois garde-fous encadrent ce refus :

1. **Pas de boucle** — si l'hôte relance déjà l'agent à cause d'un blocage
   précédent, le hook laisse passer.
2. **Pas de blocage à vide** — un projet non enrôlé, un profil `starter`, ou une
   tâche encore à l'état `proposed` ne bloquent jamais. Ce dernier cas est
   signalé : un gate vert parce que rien n'est encore exigé ne protège rien, et
   le hook le dit au lieu de laisser croire le contraire.
3. **Pas de panne fatale** — un `task-board.yaml` cassé ou une exception dans une
   décision sortent en « autorisé », avec l'erreur en contexte. Un hook qui
   plante ne doit pas rendre une session inutilisable.

### Travailler hors tâche (issue #638)

`bootstrap` est un repli, pas une tâche : quand rien ne désigne de tâche —
ni `GRIMOIRE_TASK_ID`, ni claim actif du Mission Ledger, ni carte
`in_progress` du board — le travail de la session n'apparaît nulle part dans
le ledger. Depuis le lot A de l'issue #638 :

- `session_start` (profils `governed` et `production`) et
  `user_prompt_submit` (tout projet enrôlé) disent qu'aucune tâche n'est en
  cours et donnent le remède copiable : `grimoire task add "<titre>" -a
  "<critère>" --owner <nom> --ready`, `grimoire task context <id>`,
  `grimoire task claim <id> --actor <nom>` — ou les outils MCP `task_add`,
  `task_context`, `task_claim`, ou `GRIMOIRE_TASK_ID` ;
- `post_tool_use` compte dans `session-<session_id>.json` (champ `mutations`)
  chaque outil dont la classification n'est pas lecture seule — fichier
  écrit ou édité, commande Bash mutante ou destructive ; jamais le contenu.
  Une commande enveloppée est classée sur la commande qu'elle porte : `rtk git
  status` (la forme qu'un proxy de terminal donne à `git status` avant le
  `post_tool_use`), `timeout 30 ls`, `env LC_ALL=C git log` et `bash -c '<script>'`
  dont chaque segment lit sont des lectures ; la même enveloppe autour d'une
  écriture reste une écriture. Trois formes ne sont jamais des lectures, quoi
  qu'elles portent, parce que le classement ne sait pas ce qu'elles lancent :
  des guillemets ANSI-C (`$'…'`) ou une chaîne localisée (`$"…"`) hors
  guillemets ; une affectation de variable devant une commande
  (`NOM=valeur commande`, `env NOM=valeur commande`, `NOM=valeur` seul) dont
  le nom n'est pas dans la liste des variables inertes (`LC_*`, `LANG`,
  `LANGUAGE`, `TZ`, `NO_COLOR`, `CLICOLOR`, `CLICOLOR_FORCE`, `FORCE_COLOR`,
  `TERM`, `COLUMNS`, `LINES`, `GIT_TERMINAL_PROMPT`, `GH_PROMPT_DISABLED`,
  `PYTHONIOENCODING`, `PYTHONUTF8`, `PYTHONDONTWRITEBYTECODE`, et `PAGER` ou
  `GH_PAGER` vides ou égaux à `cat`) ; un `curl` dont une URL n'est pas écrite
  en clair en `http://` ou `https://` (autre schéma, schéma absent, accolades
  ou crochets, variable, identifiant devant `@`). Derrière `curl`,
  `journalctl`, `systemctl`, `ss` et `gh api`, dont la lecture se décide sur
  les arguments, un argument que le shell développe hors guillemets (variable,
  accolades `{a,b}` ou `{1..3}`, motif de fichiers) classe aussi la commande en
  écriture. Une redirection qui n'écrit aucun fichier (`2>&1`, `>&2`, `2>&-`,
  et toute sortie vers `/dev/null` écrit exactement ainsi) ne change pas la classe ; toute autre redirection de sortie classe la
  commande en écriture, y compris vers `/dev/stdout` ou vers un descripteur
  autre que 1 et 2 (`>&3`). Un motif entre
  guillemets est une donnée, antislash compris (`grep "a\|b" f` lit).
  Chaque commande est jugée sur ses mots une fois les guillemets retirés, et
  le classement échoue fermé : une forme qu'il ne sait pas lire (substitution
  de commande, guillemets `$'…'`, parenthèse nue), ou un mot que le shell peut
  encore changer là où il pourrait devenir une option qui écrit (une variable
  dans les arguments de `find`, `sort`, `sed` ou `git`), compte comme une
  écriture — sauf la variable d'une boucle `for` dont les valeurs sont écrites
  en clair sur la ligne, dans le corps de cette boucle
  (`for f in a b; do sed -n 1,5p $f; done` lit). Une boucle affecte sa
  variable : son nom doit être celui d'une variable inerte ou un nom local
  (minuscules et chiffres, hors noms que le shell lit, comme `path` sous zsh),
  sinon la boucle compte comme une écriture (`for PATH in …`). Un motif de fichiers en
  opérande reste une lecture (`rg motif src/*.py`), pas là où le nombre ou la
  place des mots décide (les opérandes de `uniq` et `xxd`, le script de `sed`),
  ni dans un mot qui commence par un tiret — sauf derrière le `=` d'une
  option longue d'une recherche (`grep … --include=*.py`), où il ne peut pas
  changer le nom de l'option. Un rappel d'historique (`!!`,
  `!$`), une expansion qui affecte une variable ou exécute en se développant,
  et un heredoc dont l'étiquette ne se lit pas comptent comme une écriture.
  Sous le proxy de terminal, `rtk grep` suit la règle de `rg`, à qui il confie
  la recherche. Un heredoc n'est reconnu que dans une commande simple : un
  `<<` écrit dans une expansion, une expression arithmétique, un test, un
  indice ou une substitution n'ouvre rien pour le shell, et la ligne compte
  alors comme une écriture. De même derrière une ligne qu'un terminal
  interactif rejetterait (mot réservé hors de sa place, commande vide,
  redirection sans cible, rappel d'historique) : le corps n'est une donnée
  que si ce qui le précède est une suite de commandes simples. La détection
  des commandes destructives lit la
  même ligne : un corps de heredoc n'est une donnée que là où le shell ouvre
  et ferme un heredoc. Le message écrit par `"$(cat <<'EOF' … EOF)"` en est
  une quand il est la valeur d'une option qui prend un texte — `-m` ou
  `--message` de `git commit`, `git tag`, `git notes` ; `--title`, `--body`,
  `--notes`, `--subject` (et `--comment` pour fermer ou rouvrir) des
  sous-commandes `create`, `edit`, `comment`, `review`, `close`, `merge`,
  `reopen` de `gh pr`, `gh issue`, `gh release` — ou le texte d'un `echo` ou
  d'un `printf` qui n'est confié à aucun programme. En toute autre place
  (option qui lit un fichier, argument positionnel, option inconnue, devant
  un interpréteur) il reste inspecté, comme le corps d'un heredoc à étiquette
  nue qui porte une substitution. Limite connue : un texte écrit dans un
  fichier que la même ligne n'exécute pas — un script lancé par un appel
  suivant, un fichier de démarrage du shell — reste une écriture ordinaire,
  son contenu n'est pas lu comme une commande ; de même un drapeau destructif
  porté par une variable ou une substitution. Enfin, un guillemet échappé ou un commentaire ne cache pas une
  commande, et un verbe ou un drapeau écrit entre guillemets est le mot que
  le shell lance (un texte cité qui porte des blancs reste une donnée) ;
- `stop` refuse la clôture (`decision: block`, remède dans `reason`) quand ce
  compteur est non nul **et** que la tâche résolue est encore `bootstrap`,
  sur les profils `governed` et `production` ; les autres profils reçoivent
  le même texte en `systemMessage`, sans blocage. Une session qui n'a fait
  que lire ou répondre n'est jamais bloquée, pas plus qu'un hôte qui n'envoie
  pas de `session_id` (aucun journal, compteur à zéro). `stop_hook_active`
  laisse toujours passer le second `Stop`.
- une session qui a lâché sa tâche n'est pas « hors tâche » (D-12) : si le
  journal de session nomme une tâche dont le claim est le sien et qui est
  `waiting`, `blocked`, `failed`, `cancelled` ou `closed`, `stop` la laisse
  sortir en le disant ; `needs_verification` (tâche rendue) est jugée sur ses
  gates de preuve, et un refus nomme la tâche et ce qui manque. Une tâche
  encore `claimed` reçoit la consigne `task move --to running` puis
  `--to needs_verification` (le ledger refuse `claimed → needs_verification`).
  Chaque refus porte son motif au TraceLedger (`refusal:task_unparked`,
  `refusal:no_active_task`, `refusal:gates_red`, `refusal:guard_error`).

Dès que la tâche résolue est un claim du ledger, `user_prompt_submit` (et
`session_start`) rattachent la session à ce claim par un événement
`task.session_attached` — `claim.session_id` et `claim.session_host`
apparaissent au rejeu, l'historique n'est jamais réécrit, et un claim déjà
rattaché à une autre session n'est pas volé. Le journal `session-<id>.json`
porte alors `task_id`. Le cockpit (page Travail) montre sur la carte la
session et l'hôte, et dans l'inspecteur la commande de reprise quand l'hôte
en a une (`claude --resume <session_id>` pour Claude Code ; identifiant seul
pour les autres).

### Politique d'outils

La décision `pre_tool_use` fait passer chaque appel mutant par le moteur de
politique du kit. Le nom de l'outil est lu dans le vocabulaire de n'importe quel
hôte (`Bash` comme `run_in_terminal`, `Edit` comme `replace_string_in_file`),
puis classé en famille neutre.

| Constat | Verdict |
|---|---|
| Suppression récursive, force push, `terraform destroy`, `kubectl delete`… | refus sous les profils non stricts, confirmation demandée en strict |
| Lecture d'un fichier de secrets (`.env`, clés privées, `credentials.json`…) | refus à tous les profils |
| Appel en lecture seule | autorisé sans traitement |

### Politiques temporelles

Point 3 de l'audit de positionnement 2026-09-12
(`docs/audits/positionnement-2026-09-12.md`) : les règles ci-dessus jugent
une requête isolée, sans notion de session. `_grimoire/standard/policies.yaml`
ajoute des règles *temporelles*, portées par les mêmes champs
`PolicyRule` (voir `src/grimoire/policies/schemas.py`) — rétro-compatibles :
un projet qui ne crée pas ce fichier n'est pas affecté.

```yaml
rules:
  - id: rm-requires-approval
    description: "rm/rf demande une confirmation, une fois par session"
    action_kinds: []
    mutation_classes: []
    risk_profiles: []
    verdict_on_match: warn
    reason_template: "Suppression demandant une approbation explicite"
    tool_pattern: "Bash(rm:*)"       # clé d'outil façon permissions Claude Code — voir plus bas
    require_approval: true            # ask à la 1re occurrence de la session, allow ensuite
    cooldown_after: {pattern: "Bash(rm:*)", count: 5, minutes: 10}
  - id: session-write-budget
    description: "Pas plus de 50 écritures par session, alerte au-delà"
    action_kinds: []
    mutation_classes: []
    risk_profiles: []
    verdict_on_match: warn   # jamais "block" sans tool_pattern — voir le garde-fou plus bas
    reason_template: "Budget d'écritures de session dépassé"
    per_session: {max_writes: 50, max_tool_calls: 200, max_cost_usd: 2.0, max_duration_min: 60}
```

**Règles.** Quatre clés nouvelles, toutes optionnelles : `tool_pattern`,
`require_approval` (booléen), `per_session`
(`max_tool_calls`/`max_writes`/`max_cost_usd`/`max_duration_min`/`subagents`,
chacun optionnel) et `cooldown_after` (`pattern`/`count`/`minutes`). Une clé
inconnue sous `PolicyRule`, `per_session` ou `cooldown_after` échoue au
chargement avec une `GrimoirePolicyError` nommée (`GR-POL-002`) — jamais
silencieusement ignorée.

**Comptage (`max_tool_calls` vs `max_writes`).** Corrigé le 2026-09-12
(#463) : `max_writes` ne compte que les appels réellement mutants —
`Write`/`Edit`/`NotebookEdit`, et un `Bash` dont la commande n'est pas
reconnue comme lecture seule (`grimoire.hosts.decisions.tool_facts.is_read_only_command` :
`cat`, `grep`, `find`, `git status`, `gh pr view`… reconnus, tout le reste
resté conservateur — classé mutation par défaut). `max_tool_calls`, lui,
compte tout, lectures comprises : c'est sa raison d'être, un budget de
volume total d'appels plutôt que de mutation.

**Clé d'outil (`tool_pattern` / `cooldown_after.pattern`).** Corrigé le
2026-09-12 (#449) : ces motifs n'étaient comparés qu'au nom nu de l'outil
(`Bash`, `Write`…), donc un motif de la forme `Tool(...)` — celle utilisée
dans les exemples ci-dessus et dans les permissions Claude Code — ne
correspondait jamais. `Bash(git push:*)` était comparé à la seule chaîne
`"Bash"` et ne matchait rien ; `require_approval: true` répondait `allow` dès
le premier `git push`.

Un motif sans parenthèses (`"*"`, `"Bash"`) reste comparé au seul nom
d'outil — rétro-compatible avec toute règle écrite avant ce correctif. Un
motif `Tool(corps)` compare `Tool` au nom d'outil, puis `corps` à un second
terme, la *clé* de l'appel : la commande shell complète pour `Bash` (et tout
outil qui exécute une commande), le chemin cible pour `Write`/`Edit`/`Read`,
et le nom nu de l'outil (donc aucune clé additionnelle) pour un outil MCP
tant qu'aucune convention d'arguments n'existe. Dans `corps`, un `:` suivi
d'un `*` final (`rm:*`, `git push:*`) sépare le préfixe de commande du
joker — exactement la convention des permissions Claude Code : `Bash(git
push:*)` matche toute commande qui *commence par* `git push` (mot entier :
`git pushx` ne compte pas), pas une commande contenant littéralement un
`:`. Ailleurs, `corps` reste un glob simple (`*` seul joker) contre la clé,
comme dans `Write(_grimoire/standard/*)`.

**État de session.** Les compteurs vivent dans
`_grimoire-output/.runs/session-<session_id>.json` (écriture atomique, comme
le cache d'état de standard #422), un fichier par session, jamais de secret ni
de contenu d'outil — seulement des compteurs et des horodatages. `SessionStart`
le réinitialise ; un fichier absent, tronqué ou d'une version de schéma
inconnue redevient une session neuve, jamais une erreur. Le même fichier porte
`task_id` (la tâche du ledger que la session travaille) et `mutations` (le
nombre d'écritures observées), voir « Travailler hors tâche » plus haut.

**Décision et hôtes.** Un budget atteint (au *N+1*ᵉ appel, pas avant) ou un
refroidissement actif rendent `block` (`deny` côté hôte). Une règle
`require_approval` non encore approuvée rend `warn`, traduit en
`permissionDecision: "ask"` sur un hôte qui sait demander (Claude Code) ou en
refus motivé sinon (`docs/hosts-reference` de la Forge documente cette
distinction par hôte). Le calcul lui-même (règle + état de session → verdict)
est porté à l'identique en Python
(`src/grimoire/policies/temporal.py`) et en Rust
(`rust/grimoire-policies-core/src/lib.rs`, fonction
`evaluate_one_temporal_rule`) — le Rust est l'oracle, testé en parité
(`tests/unit/test_policies_rust_parity.py`) ; la persistance de l'état reste
Python dans les deux cas.

**Exemption de réparation.** Ajoutée le 2026-09-12 (#463) après un incident
réel : une règle `per_session` en `block` n'atteint jamais
`Read`/`Glob`/`Grep` (ni un `Bash` classé lecture seule), ni une écriture qui
cible `_grimoire/standard/policies.yaml` ou
`_grimoire-output/.runs/session-*.json` — les deux seuls fichiers qui
permettent de lever le blocage. L'exemption est codée en dur (pas une clé de
configuration désactivable), mirée à l'identique en Rust, et ne compte pas
dans les compteurs de la règle qu'elle contourne. Sans elle, un budget global
en `block` pouvait refuser jusqu'à l'édition du fichier qui le portait.
S'applique aux quatre dimensions de `per_session` alike
(`max_tool_calls`/`max_writes`/`max_cost_usd`/`max_duration_min`) : c'est le
même appel qui les protège toutes.

Rechute constatée le 2026-09-14 sur Grimoire-Forge (#481) : l'exemption
couvrait déjà tout appel non mutant et l'édition des deux fichiers ci-dessus,
mais pas **la commande de remise à zéro elle-même**. `grimoire policies
reset-session` est un appel `Bash` dont le premier mot (`grimoire`) n'est
reconnu ni lecture seule (`is_read_only_command`) ni comme ciblant l'un des
deux fichiers exemptés — sa ligne de commande, pas un chemin. Résultat :
une session dont la durée avait dépassé `max_duration_min` refusait la
commande que son propre message de refus recommandait. Corrigé en
reconnaissant l'invocation de `grimoire policies` (peu importe le
sous-verbe — `status` ou `reset-session`), dans ses trois formes documentées
(`grimoire policies …`, `<venv>/bin/grimoire policies …`, `python -m
grimoire policies …`), sans élargir l'exemption à toute commande qui se
contente de la *nommer* (`echo grimoire policies …` reste refusé).

**Sous-agents.** Le payload de hook de Claude Code envoie le même
`session_id` pour un appel d'outil fait par un sous-agent (son outil `Task`)
que pour un appel de la session parente, et ne documente aucun champ
(`agent_id`, `parent_session_id`…) pour les distinguer. Tout sous-agent
lancé depuis une session **partage donc le budget de sa session parente** —
`per_session.subagents` le nomme explicitement : `"shared"` (défaut, seule
valeur supportée) assume ce partage ; `"separate"` échoue au chargement
(`GrimoirePolicyError`, `GR-POL-003`) plutôt que de laisser croire à une
isolation qui n'existe pas dans les hôtes actuels.

**Garde-fou de conception.** `grimoire doctor` signale (`WARN`,
`policy_budget_guard`) toute règle `per_session` sans `tool_pattern` (donc
`"*"`, tous les outils) déclarée en `verdict_on_match: block` : une fois son
plafond atteint, une telle règle refuse tout le reste de la session, exemption
de réparation mise à part. Ce n'est jamais un `FAIL` — un projet peut
l'assumer — mais ce n'est plus silencieux. L'exemple ci-dessus utilise
délibérément `warn` plutôt que `block` ; un budget en `block` doit cibler un
`tool_pattern` précis (`Bash(rm:*)`, `Write`…), jamais `*`.

**`max_duration_min` mesure depuis `SessionStart`, pas depuis le dernier
appel.** Le compteur part de `started_at` (l'horodatage de la première
initialisation de l'état de session, voir "État de session" ci-dessus) et ne
se réinitialise jamais tout seul — ni sur une pause, ni sur une nuit, ni sur
un week-end. Une session Claude Code peut rester ouverte plusieurs jours
(reprise d'une tâche en pause, session longue laissée en arrière-plan) : une
fenêtre qui paraît généreuse en heures de travail réelles (24h, `1440`) est
en pratique dépassée par la seule durée écoulée, pas par l'activité. Depuis
le 2026-09-14 (#481), `grimoire doctor` signale (`WARN`,
`policy_budget_duration_guard`, au même endroit que `policy_budget_guard`
ci-dessus) toute règle `per_session` sans `tool_pattern` en
`verdict_on_match: block` dont `max_duration_min` est inférieur à `2880`
(48h) — le seuil en-deçà duquel une session multi-jours franchit la fenêtre
sans qu'aucune vraie dérive ne se soit produite.

`require_approval` ne se marque **jamais** approuvée depuis `PreToolUse` :
demander (`ask`) n'est pas une preuve que l'humain a dit oui, donc rien dans
le chemin de décision de `PreToolUse` ne met `approved` à `true` — une
tentative refusée puis rejouée redemande, exactement comme la première fois.
Seul `PostToolUse` — l'événement qu'un hôte n'émet que si l'outil a
réellement tourné, donc que le `ask` précédent a été accordé — enregistre
l'approbation, via `record_post_tool_use_approval`
(`grimoire.policies.temporal`), appelée depuis la décision `PostToolUse`
existante (`grimoire.hosts.decisions.evidence_trace`). L'approbation porte
sur l'empreinte de l'action exécutée (outil + entrée complète de l'outil —
toutes les cibles, arguments et contenu —, la commande n'étant normalisée que
par ses blancs hors guillemets, et pas du tout dès que le shell lit lui-même
ces blancs : `${...}`, `$[`, `[`, motifs extglob, ni dès qu'un caractère hors
ASCII (guillemets typographiques) apparaît ; `description` et `timeout` du
Bash natif, `explanation` et `goal` du `run_in_terminal` de Copilot sont
ignorés) :
seule une action identique passe en `allow` silencieux, toute autre action
correspondant au motif redemande. Les empreintes sont conservées dans
`approved_fingerprints` (64 au plus par règle, les plus anciennes sortent) ; un
état hérité sans empreinte redemande, et une session neuve aussi. Un hook peut
réécrire l'entrée de l'outil entre `PreToolUse` et `PostToolUse` (RTK :
`git status` devient `rtk git status`, et `PostToolUse` reçoit l'entrée
réécrite) : quand l'hôte envoie un `tool_use_id`, `PreToolUse` retient
l'empreinte et les règles concernées dans `pending_approvals`
(`remember_pending_approval`) et `PostToolUse` les reprend par cet identifiant
au lieu de les recalculer ; sans identifiant, il retombe sur sa propre entrée
(une entrée réécrite redemande alors, jamais plus lâche). Sans cette étape, un garde `require_approval`
échouait ouvert (la version initiale de ce chantier faisait cette erreur,
corrigée en revue le 2026-09-12).

**Visibilité et remise à zéro.** `grimoire policies status [--session-id ...]
[--json]` affiche les compteurs et budgets restants de la session courante
(ou la plus récente si aucune n'est précisée), et signale désormais
(`ATTENTION`) tout budget à moins de 10 % de son plafond restant — avant le
refus, pas seulement au moment du refus. `grimoire policies reset-session
[--session-id ...] [--json]` supprime l'état d'une session (la courante par
défaut), avec confirmation nommant le fichier supprimé ; un fichier d'état
absent, tronqué ou d'une version de schéma inconnue redevenant une session
neuve (voir plus haut), c'est suffisant pour lever un blocage sans attendre
une session neuve. Le message de refus d'un budget nomme systématiquement
cette commande et le fichier de règles :
`"... ; grimoire policies reset-session ou relever per_session dans
_grimoire/standard/policies.yaml"`. Cette recommandation est elle-même
couverte par l'exemption de réparation ("Exemption de réparation"
ci-dessus) : un refus ne nomme jamais une commande qu'il refuserait
lui-même. Le cockpit n'a pas de vue équivalente pour l'instant.

### Règles d'armement

Issue #666 (phase 5) : aucune règle ci-dessus ne juge une *composition*
d'appels. Éditer un manifeste Flux puis `kubectl apply`, `chmod +x` puis
exécuter, `git remote set-url` puis `git push`, `rm_target=…` puis `rm -rf
"$rm_target"` — chaque appel isolé est sûr, la séquence ne l'est pas. Une
règle `arms` déclare une action qui *arme* et l'action armée :

```yaml
rules:
  - id: flux-then-apply
    description: "éditer un manifeste Flux puis kubectl apply demande confirmation"
    verdict_on_match: warn          # warn → ask côté hôte ; block → refus ; allow refusé au chargement
    reason_template: "Un manifeste Flux vient d'être édité : confirme l'apply"
    arms: {pattern: "Write(*flux/*)", then: "Bash(kubectl apply:*)", minutes: 10}
```

`pattern` et `then` parlent le langage de `tool_pattern` (ci-dessus). Un
appel qui correspond à `pattern` pose `armed[<id>] = now + minutes` dans
l'état de session ; tant que l'échéance n'est pas passée, un appel qui
correspond à `then` reçoit `verdict_on_match`. L'appel courant arme *avant*
d'être comparé à `then`, et pour un `Bash` chaque segment (`&&`, `;`, `|`)
est comparé en plus de la ligne entière : `chmod +x s.sh && ./s.sh` est jugé
armé d'un coup. Les antislashs d'un chemin Windows sont lus comme des `/`
pour le motif. Fail-closed : une échéance illisible vaut armement et est
réécrite. Une règle d'armement n'a ni compteur, ni empreinte, ni
refroidissement — seul le couple identifiant/échéance est écrit, jamais la
commande ni la cible qui a armé — et le calcul reste en Python (rien ne
traverse le cœur Rust, qui reste l'oracle des compteurs).

**Le kit ne livre aucune règle d'armement** (décision du 2026-10-20) : la
première fausse alerte tuerait la confiance dans tous les budgets et
refroidissements. Un projet déclare les siennes ; `pattern` ou `then` à `*`,
`minutes` ≤ 0 ou une clé inconnue échouent au chargement (`GR-POL-002`).

## Coût des hooks

Un hook s'exécute une fois par appel d'outil : son coût est une propriété de
conception, pas un détail d'implémentation.

- Les configurations générées invoquent `grimoire-hook`, un script console
  dédié. Passer par `grimoire host hook` construit tout l'arbre de commandes
  avant d'en résoudre une seule — 391 ms par appel contre 102 ms. La
  sous-commande reste disponible pour un usage humain.
- Le chemin de décision n'importe pas le moteur du standard au chargement :
  évaluer des gates en a besoin, décider d'un appel d'outil non. Un test échoue
  si cette frontière est franchie.
- Sur un hôte doté d'une table de permissions, `Read` ne figure pas dans le
  matcher : les fichiers de credentials y sont déjà refusés déclarativement, à
  coût nul. L'accès par commande shell reste couvert par `Bash`.

## Ce que la gouvernance enregistre

Chaque appel d'outil réellement évalué et chaque décision de clôture sont
consignés dans `_grimoire-output/traces/traces.jsonl`. Un refus qui ne laisse
pas de trace ne peut pas être mesuré, et un garde-fou non mesuré reste une
affirmation.

```bash
grimoire -o json standard verify .   # l'état déclaré
```

Le ledger répond à une autre question : ce qui s'est réellement passé.
`TraceLedger.policy_block_rate()` donne la fraction des appels évalués qui ont
été refusés.

Trois limites assumées :

- **les appels en lecture seule n'écrivent rien** — ils sortent avant toute
  évaluation, et le chemin le plus chaud reste libre ;
- **les arguments sont hachés**, jamais stockés tels quels : le fichier part sur
  disque et s'exporte en OTel, une trace qui cite une commande devient une fuite ;
- **un ledger illisible n'interrompt rien** — l'observabilité ne vaut jamais une
  session cassée.

Le choix de la persona d'entrée y laisse aussi un fait dédié : `hosts.decisions`
enregistre quel agent a été retenu, quand, dans quel projet — rien du contenu
échangé (#366). `grimoire registry dispatches` relit ce fait, agrégé par agent,
avec le nombre de choix observés et la date du dernier.

### Non-choix

Le choix n'est que la moitié du signal : le concierge cherche parfois un
spécialiste sans en trouver, ou se rabat sur un généraliste faute de mieux.
C'est ce non-choix qui indique un besoin non couvert — sans lui, aucun
déclencheur ne peut proposer la création d'un agent qui manque (#355).

Cette résolution se fait dans le raisonnement de la persona concierge
(`archetypes/meta/agents/concierge.md`), pas dans du code du kit qui pourrait
l'observer lui-même. La persona appelle donc `grimoire agent-miss` à chaque
non-choix :

```bash
grimoire agent-miss --category tests
grimoire agent-miss --category infra --specialty terraform \
  --fallback backend-engineer --reason "aucun agent terraform déclaré"
```

`--category` et `--specialty` classent la demande, ils n'en portent jamais le
contenu — la persona ne transmet qu'une étiquette, jamais ce qui a été dit.
Le fait rejoint le même journal que le choix (`agent.miss` au lieu de
`agent.dispatch`), écrit best-effort de la même façon : un journal
indisponible ou illisible ne fait jamais échouer la commande.

`grimoire registry dispatches` montre les deux côte à côte : les choix
d'agent, et les non-choix agrégés par spécialité manquante, avec leur
compte et la date du plus récent — de quoi répondre à « quelle spécialité a
manqué, et combien de fois ».

## Frontière d'outils des personas

Chaque persona est projetée avec une frontière d'outils. Elle vient du champ
`tools:` de son frontmatter quand il existe :

```yaml
---
name: "scribe"
description: "Scribe — documentation"
tools: ["read", "search", "edit"]
---
```

Sans ce champ, la frontière est **déduite** du texte de la persona : lecture et
recherche toujours, écriture et exécution seulement sur un signal explicite.
`grimoire host status` liste les personas dont la frontière est déduite —
l'ajout d'un `tools:` explicite est la façon de la figer.

Verbes disponibles : `read`, `search`, `edit`, `execute`, `web`. Chaque émetteur
les traduit dans le vocabulaire de son hôte.

## Fichiers générés et fichiers à vous

Les fichiers générés portent un marqueur `grimoire:managed`. La synchronisation
ne réécrit qu'eux :

- un fichier écrit à la main à un chemin géré est **préservé** et signalé comme
  conflit (`--force` pour l'écraser sciemment). Le marqueur porte l'empreinte du
  fichier émis (`grimoire:managed sha256=…`) : un fichier généré puis modifié à la
  main est un conflit `edited`, un fichier que le kit n'a jamais écrit un conflit
  `foreign` (`host status --json` : `conflict_causes`) ;
- `AGENTS.md` et `GEMINI.md` sont partagés : le kit n'y possède que le bloc
  `<!-- grimoire:begin … -->` … `<!-- grimoire:end -->`, tout ce qui l'entoure est
  préservé à l'octet près, `--force` compris (fins de ligne CRLF
  comprises : le bloc suit le style du fichier). Un bloc abîmé (`END` absent ou
  altéré) est un conflit `edited` que `--force` ne tranche pas : corrigez-le à la
  main ;
- un lien symbolique (`GEMINI.md` vers `AGENTS.md`, `settings.json` vers un dépôt
  de dotfiles) reste un lien : la cible reçoit l'écriture, et le retour arrière
  rétablit la cible ;
- la synchronisation est transactionnelle : toutes les décisions sont prises
  avant la première écriture, et une panne en cours de route rétablit l'arbre
  (tous hôtes confondus). Un processus tué net n'est pas rétabli ;
- `.claude/settings.json` n'est jamais réécrit en bloc : seules les entrées de
  hooks appartenant au kit sont remplacées, le reste de la configuration est
  conservé tel quel ;
- une synchronisation répétée ne produit aucune écriture si rien n'a changé.

Pour personnaliser durablement, modifier la source — la persona dans
`_grimoire/`, la compétence ou la commande du kit — puis resynchroniser.

Chaque chemin a un seul propriétaire. `.github/agents/` appartient à l'émetteur
Copilot, `.github/prompts/` au scaffolder pour les workflows du kit, et
`.claude/**` à l'émetteur Claude Code. Deux générateurs sur un même fichier
produisent un conflit permanent, jamais un contenu stable.

## Hôtes sans émetteur

Un hôte sans émetteur n'est pas pour autant sans surface : **MCP est le seul
canal que tous partagent**, et le serveur Grimoire y expose les trois primitives.

| Primitive | Contenu | Ce que le client en fait |
|---|---|---|
| Prompts | les commandes du projet | des slash commands, sans émetteur |
| Resources | les compétences, sous `grimoire://skill/<slug>` | un corps chargeable à la demande |
| Tools | `grimoire_host_status`, `grimoire_skill`, `grimoire_command`, `task_list_ready`, `task_claim`, … | l'inventaire, l'état, et les tâches du ledger |

C'est la réponse à « peu importe l'hôte » — pour le **contenu**. La
**contrainte** (hooks, permissions) reste l'affaire des émetteurs : MCP
n'intercepte rien.

Ajouter un hôte se fait en écrivant un émetteur et un profil de capacités ; ni la
description du projet, ni les règles de gouvernance ne changent.
