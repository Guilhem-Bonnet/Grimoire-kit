---
audience: utilisateur
---

<p align="right"><a href="../../README.md">README</a></p>

# <img src="../assets/icons/fleet.svg" width="32" height="32" alt=""> Créer un agent — Guide

> Ce guide répond au **comment**. Avant de commencer, vérifiez le **quand** dans
> [Doctrine — quand créer un artefact](../explications/quand-creer-un-artefact.md) : un agent n'est justifié que si la
> décision est impossible à écrire d'avance et qu'il a une frontière d'outils qui lui est propre.
> Sinon, un skill ou un prompt suffit et coûte moins cher.

## <img src="../assets/icons/fleet.svg" width="28" height="28" alt=""> Voie rapide — Agent Forge (BM-52)

`agent-forge.py` génère un scaffold rempli intelligemment depuis un besoin textuel ou des gaps détectés automatiquement.

```bash
# Depuis une description textuelle
bash grimoire-init.sh forge --from "je veux un agent pour les migrations de base de données"

# Depuis les requêtes inter-agents non résolues (shared-context.md)
bash grimoire-init.sh forge --from-gap

# Depuis les failures Grimoire_TRACE sans agent propriétaire
bash grimoire-init.sh forge --from-trace

# Lister les proposals en attente de review
bash grimoire-init.sh forge --list

# Installer après review du [TODO]
bash grimoire-init.sh forge --install db-migrator
```

**Pipeline :**
```
forge --from "..."
  → _grimoire-output/forge-proposals/agent-[tag].proposed.md
  → [ Réviser les [TODO] : identité, prompts métier ]
  → forge --install [tag]
  → Sentinel [AA] audit qualité
```

> **Note :** Le scaffold couvre la structure, les outils, l'icône et les protocoles inter-agents. 
> Les prompts métier (sections `[TODO]`) nécessitent votre connaissance du domaine.

> **Conseil budget :** Après avoir installé un nouvel agent, vérifiez qu'il ne sature pas la fenêtre de contexte :
> ```bash
> bash grimoire-init.sh guard --agent [id-de-votre-agent] --detail --suggest
> ```
> Seuil recommandé : < 40% de la fenêtre du modèle cible.

<img src="../assets/divider.svg" width="100%" alt="">

## <img src="../assets/icons/fleet.svg" width="28" height="28" alt=""> Anatomie d'un agent Grimoire Custom

Un agent est un fichier Markdown structuré avec des balises XML qui définissent sa personnalité, ses capacités et ses actions.

```
mon-agent.md
├── Persona (identité, principes, règles)
├── Activation (comment démarrer)
├── Menu (actions numérotées)
└── Prompts (instructions détaillées par action)
```

<img src="../assets/divider.svg" width="100%" alt="">

## <img src="../assets/icons/fleet.svg" width="28" height="28" alt=""> Créer un agent de zéro

### 1. Poser le modèle

Demandez à votre assistant : « Crée l'agent `mon-nouvel-agent` avec `grimoire_add_agent`. » Le modèle arrive
dans `_grimoire/overrides/agents/mon-nouvel-agent.md`. Sans assistant, créez ce fichier vous-même.

`_grimoire/overrides/` est à vous : aucune mise à jour n'y touche. N'écrivez pas dans `_grimoire/kit/` : ce
dossier appartient au kit, qui le réécrit.

### 2. Remplir les variables

| Variable | Description | Exemple |
|----------|-------------|---------|
| `{{agent_name}}` | Nom affiché | "Gardien" |
| `{{agent_icon}}` | Emoji | "" |
| `{{agent_tag}}` | Tag court (minuscule) | "gardien" |
| `{{agent_role}}` | Rôle en une phrase | "Sécurité applicative" |
| `{{domain}}` | Domaine d'expertise | "sécurité, authentification, RBAC" |
| `{{learnings_file}}` | Nom du fichier learnings | "security-app" |
| `{{domain_word}}` | Mot-clé pour decisions-log | "sécurité" |
| `{{use_when}}` | Champ obligatoire — situation qui justifie cet agent | "Audit d'un flux OAuth2/RBAC" |
| `{{dont_use_when}}` | Champ obligatoire — cas hors périmètre | "Sécurité infra, voir infra-ops" |
| `{{tools}}` | Champ obligatoire — capacités (peut-il éditer, exécuter ?) | "read, edit" |
| `{{tool_boundary}}` | Champ obligatoire — périmètre fin, chemins/commandes propres | "Endpoints /api/auth/*, pas d'accès infra" |

`tools` et `tool_boundary` ne se devinent pas par copie du voisin : un agent qui hérite des mêmes
capacités que le généraliste sans périmètre distinct n'a pas de frontière propre au sens de la
doctrine — c'est un signal pour le retirer, pas un champ à remplir par défaut.

### 2b. Configurer model_affinity (optionnel)

Déclarez les besoins LLM de votre agent dans le frontmatter YAML :

```yaml
---
name: "mon-agent"
description: "Mon Agent — Alias"
model_affinity:
  reasoning: high       # low | medium | high | extreme
  context_window: medium  # small (≤32K) | medium (≤128K) | large (≤200K) | massive (>1M)
  speed: fast           # fast | medium | slow-ok
  cost: medium          # low | medium | any
---
```

| Axe | Quand utiliser `extreme`/`massive` | Quand utiliser `low`/`small` |
|---|---|---|
| **reasoning** | Debug deep, audit sécurité, architecture | CRUD, mémoire, monitoring |
| **context_window** | Scan codebase entier, refactoring large | Tâches ciblées, corrections ponctuelles |
| **speed** | Boucles rapides fix→test, CI | Décisions stratégiques, audits |
| **cost** | Tâches critiques, sécurité | Tâches répétitives, consolidation |

Vérifiez la recommandation : `bash grimoire-init.sh guard --recommend-models`

**Ce que `grimoire host sync` en fait par hôte :** Claude Code croise `reasoning`
et `cost` pour choisir un modèle (`reasoning: high` → `opus` quoi qu'il arrive ;
sinon `cost: low` → `haiku` ; sinon `reasoning: low` → `haiku` ; sinon `inherit`,
le modèle de la session). Le concierge illustre le premier cas : raisonnement
élevé pour trier juste, mais invoqué à chaque tour — `cost: low` ne le
rétrograde pas. Copilot reçoit la même affinité, traduite : `model:` n'est émis dans
`.github/agents/*.agent.md` que si la persona a un palier (`opus`, `sonnet`,
`haiku`) ET que `dispatch.copilot_models.<palier>` donne le nom Copilot de ce
palier. Sans correspondance, ou pour `inherit`, rien n'est émis (le modèle du
sélecteur s'applique) et `grimoire host sync --host copilot` signale l'écart
comme dégradation « model affinity ». Cursor suit la même règle avec
`dispatch.cursor_models.<palier>` (champ `model` de `.cursor/agents/*.md`, défaut
`inherit`). `model-policy` n'est pas émis : sa valeur
par défaut (`preferred`) laisse l'utilisateur changer de modèle, et le harness
Copilot ne le transmet pas à son SDK (référence du fichier d'agent VS Code). Le fichier de l'agent d'entrée émis pour
Claude Code porte en plus une « Politique de dispatch » (issue #329) : le
modèle d'un sous-agent suit la classe de vérifiabilité de sa tâche
(V0 → `haiku`, V1 → `sonnet`, V2 → le modèle de la session) et chaque
sous-agent doit clore sa réponse par un bloc ```grimoire-uncertainties``` ;
Copilot documente la même règle sans nom de modèle dans son README de
surface, pour la raison ci-dessus.

**La politique de dispatch est appliquée, pas seulement écrite.** Sous Claude
Code, `grimoire host sync` (et donc `grimoire up`) émet un hook `PreToolUse`
consultatif sur l'outil `Agent` (et `Task`, son ancien nom). Quand un appel
omet `model`, le hook le complète :

1. tâche réclamée de classe V0 ou V1 : le `recommended_model` de la classe,
   le même que rendent `task_claim` et `task_context` ; classe V2 : rien n'est
   imposé, le sous-agent garde le modèle de la session ;
2. sans classe calculée, une heuristique sur la description de l'appel :
   recherche, lecture ou mesure → `haiku` ; revue ou analyse simple →
   `sonnet` ; écriture, sujet de jugement fort (audit, sécurité, architecture,
   plan, conception) ou rien de reconnu → aucun modèle n'est imposé.

Le hook ne remplace jamais un `model` explicite, ne touche pas un
`subagent_type: "fork"` (qui hérite toujours du modèle parent) ni un agent de
plugin (`plugin:agent`), et garde le `model:` d'une persona qui en déclare un
autre que `inherit`, dans `.claude/agents/` du projet ou de l'utilisateur. Chaque
modèle imposé est signalé à l'agent principal (`additionalContext`), affiché à
l'utilisateur et noté au journal des traces (étiquettes `dispatch_model:<modèle>`
et `dispatch_source:class|heuristic`). Le hook est borné à 3 s et sans
`onFailure: block` : une panne ou un dépassement laisse passer l'appel tel quel.

Pour le désactiver, dans `_grimoire/standard/orchestration-policy.yaml` :

```yaml
dispatch:
  impose_model: off   # défaut : on
```

Toute valeur autre que `on`/`true`/`yes`, ou un fichier illisible, désactive le
réglage : dans le doute, le hook n'impose rien.

Sous GitHub Copilot, la même décision s'applique aux outils `task` et
`runSubagent` (et `Agent`/`Task`), avec les mêmes exclusions. Elle garde aussi
le `model:` d'un agent `.github/agents/<nom>.agent.md`. Copilot ne connaît pas
les alias `haiku`/`sonnet` : le modèle n'est imposé que si le projet nomme le
modèle Copilot de chaque palier sous `dispatch.copilot_models`. Sinon le palier
recommandé est seulement dit à l'agent. Le détail par harness est dans
[Hôtes](../reference/hotes.md).

**Ce que `context:` change à l'émission (issue #379) :** sans cette clé, le
fichier d'agent émis dit toujours à l'hôte de lire `_grimoire/_memory/shared-
context.md` s'il existe — le comportement d'avant #379, inchangé bit à bit.
Un agent qui déclare `context:` remplace cette étape par une instruction qui
ne nomme que ses propres chemins déclarés, vérifiés à l'existence au moment
de la collecte : le contexte partagé du projet disparaît de son activation
s'il ne l'a pas demandé. C'est un rétrécissement volontaire, jamais une
amputation par défaut — un agent muet sur `context:` ne perd rien.

### 3. Écrire l'identité

La section `<identity>` est la plus importante. Elle doit :
- Décrire l'expertise spécifique au projet
- Mentionner les outils/technologies maîtrisés
- Référencer `shared-context.md` pour le contexte d'infra

```markdown
<identity>
Tu es Gardien, expert en sécurité applicative pour le projet {{project_name}}.
Tu maîtrises OAuth2/OIDC, RBAC, rate-limiting, WAF, et les headers de sécurité.
Consulte shared-context.md pour l'architecture complète.
</identity>
```

### 4. Définir les prompts

Chaque action du menu pointe vers un `<prompt>`. Structure recommandée :

```markdown
<prompt id="audit-auth" title="Audit Authentification">
### Audit du système d'authentification

**Étapes :**
1. Scanner les endpoints d'authentification
2. Vérifier la configuration JWT/OAuth2
3. Tester les flux de login/logout
4. Vérifier les rate-limits

**Output :**
- Rapport dans decisions-log.md
- Actions correctives si trouvées

<example>
Vérifier que le endpoint /api/auth/login :
- Accepte uniquement POST
- Rate-limité à 5 tentatives/min
- Retourne 401 avec body générique (pas de leak d'info)
</example>
</prompt>
```

### 5. Livrer l'agent à vos assistants

```bash
grimoire up        # le pose chez Claude Code, Copilot et vos autres outils
grimoire doctor    # confirme qu'il est installé
```

Ajouter dans `_grimoire/_memory/shared-context.md` (table équipe) :

```markdown
| mon-nouvel-agent | Gardien | shield-pulse | Sécurité applicative |
```

Créer le fichier learnings :

```bash
echo "# Learnings — Gardien" > _grimoire/_memory/agent-learnings/security-app.md
```

<img src="../assets/divider.svg" width="100%" alt="">

## Clause "Use when"

Depuis la doctrine d'emploi (voir [artifact-doctrine.md](../explications/quand-creer-un-artefact.md)), la clause n'est
plus une suggestion : `use_when`, `dont_use_when`, `tools` et `tool_boundary` sont des champs
**obligatoires** du frontmatter de chaque agent livré par le kit —
`tests/unit/test_artifact_employment_clause.py` échoue sinon.

```yaml
use_when: "Situation précise où invoquer cet agent."
dont_use_when: "Cas hors périmètre — nommez l'agent compétent si possible."
tools: "read, edit, execute — la capacité grossière de l'agent."
tool_boundary: "Périmètre fin — chemins, commandes, propres à cet agent."
```

Le commentaire `USE WHEN` / `DON'T USE WHEN` en en-tête reste utile en complément : il donne à
l'orchestrateur une version plus riche, multi-lignes, pour le routage.

```markdown
<!--
USE WHEN:
- [Situation ou besoin 1]
- [Situation ou besoin 2]
- [Situation ou besoin 3]
DON'T USE WHEN:
- [Cas hors-périmètre]
-->
```

**Exemples :**

```markdown
<!--
USE WHEN:
- Besoin de diagnostiquer un problème technique récurrent
- Besoin de preuves d'exécution avant de claimer "done"
- Fix qui a échoué plusieurs fois sans explication claire
DON'T USE WHEN:
- Exploration exploratoire (pas de bug précis à corriger)
- Questions de design ou d'architecture (voir Atlas ou Sentinel)
-->
```

Cette clause est lue par l'orchestrateur au moment du routage.

<img src="../assets/divider.svg" width="100%" alt="">

## <img src="../assets/icons/fleet.svg" width="28" height="28" alt=""> Personnaliser un agent du kit (override)

Un fichier sous `_grimoire/overrides/agents/<nom>.md` prime sur son homologue
`_grimoire/kit/agents/<nom>.md` — c'est la seule façon sanctionnée de
personnaliser un agent livré par le kit sans le forker en entier. Deux formes
existent (issue #427) : la copie intégrale et l'override **partiel**.

### Copie intégrale

Un fichier qui reprend tout le contenu du fichier kit, avec une ou deux
lignes changées. Fonctionne, mais **masque totalement** les mises à niveau
futures de cet agent : quand le kit refait cet agent (nouveaux `skills:`,
`use_when` reformulé, corps réécrit), la copie ne bouge pas — rien ne
l'indique tant que personne ne compare les deux fichiers à la main.

### Override partiel (`extends: kit`)

```yaml
---
extends: kit
model_affinity:
  reasoning: high
---
```

Un override partiel ne redéfinit que les champs de frontmatter qu'il liste
explicitement, parmi : `model_affinity`, `context`, `skills`, `tools`,
`use_when`, `dont_use_when`, `max_turns`, `description`, `tool_boundary`.
Tout le reste — le corps de l'agent compris — est lu depuis le fichier kit de
même nom à chaque `grimoire host sync` / `grimoire doctor` / `grimoire up`.
Assigner un skill ou modifier une clause d'emploi depuis le cockpit produit
désormais un override partiel de ce type dès qu'un agent kit du même nom
existe ; une copie intégrale ne reste automatique que pour un agent sans
contrepartie kit (répertoire hérité, ou identité forkée volontairement).

Une valeur explicitement vidée (`skills: []`, `use_when: ""`, un skill
retiré) reste vide même si le kit, lui, déclare une valeur pour ce champ —
une clé absente du tout, en revanche, suit le kit. `extends: kit` sans agent
kit de même nom refuse au chargement, nommant l'agent : rien ne retombe
silencieusement sur une persona vide.

### Dérive : quand le kit a changé sous une copie intégrale

Chaque override écrit par le kit (cockpit, `grimoire agent override
convert`) enregistre `kit_source_hash:` — une empreinte du fichier kit au
moment de l'écriture. `grimoire doctor` et le cockpit comparent cette
empreinte à celle du fichier kit actuel :

- **absente** (override antérieur à cette issue) → INFO « empreinte
  inconnue, revoir à la main » ;
- **différente** → WARN nommant l'agent, avec un résumé (champs ajoutés
  ou retirés dans le kit, lignes en plus ou en moins pour une copie intégrale ;
  champs figés pour un override partiel). Jamais FAIL : une
  dérive d'override est une dette à revoir, pas une panne.

`grimoire up` liste, après avoir rafraîchi le palier kit, les overrides à
revoir — sans jamais les toucher. Trois choix, à faire à la main :

```bash
# Garder ta version telle quelle, après l'avoir relue
grimoire agent override keep <nom>

# Voir ce que donnerait la conversion sans rien écrire
grimoire agent override convert <nom> --dry-run

# Convertir réellement une copie intégrale en override partiel équivalent
grimoire agent override convert <nom>
```

`keep` remet seulement l'empreinte à jour : `grimoire doctor` n'en parle plus,
jusqu'au prochain changement de cet agent dans le kit.

`convert` refuse — en nommant les lignes qui diffèrent — quand le corps de
la copie a été modifié par rapport au kit : convertir fusionnerait alors du
texte, ce que cette commande ne fait jamais. Même refus quand l'en-tête porte un
champ (`name`, `icon`…) ou un commentaire qu'une version partielle ne saurait
pas garder. Le troisième choix, retirer
l'override, se fait en supprimant le fichier `_grimoire/overrides/agents/<nom>.md`.

<img src="../assets/divider.svg" width="100%" alt="">

## Bonnes pratiques

### Scope strict
Chaque agent doit avoir un périmètre clair. Si deux agents se chevauchent, c'est un signe qu'il faut fusionner ou clarifier les frontières.

### Exemples concrets
Les `<example>` dans les prompts sont essentiels. Un agent sans exemples produit des résultats génériques. Incluez des commandes, chemins et valeurs spécifiques à votre projet.

### Keywords pour le dispatch
Le routage lit la clause `USE WHEN` / `DON'T USE WHEN` de l'agent lui-même (voir plus haut), pas `project-context.yaml` : `agents.custom_agents` n'est qu'une liste de noms suivie par `grimoire add`/`grimoire remove`, elle n'influence ni le dispatch ni le chargement. Décrivez donc les cas d'usage directement dans le fichier de l'agent :

```markdown
<!--
USE WHEN:
- Question de sécurité applicative (oauth, jwt, rbac, permissions, headers)
DON'T USE WHEN:
- Sécurité infrastructure (voir infra-ops)
-->
```

### Test de l'agent

```bash
# Vérifier la cohérence
python _grimoire/kit/memory/maintenance.py context-drift

# Tester le dispatch
grimoire memory search "vérifier la sécurité des endpoints API"
```
