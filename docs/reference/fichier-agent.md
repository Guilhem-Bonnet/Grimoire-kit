---
audience: référence
---

# Le fichier d'un agent

Un agent est un fichier Markdown : un en-tête YAML, puis ses consignes en texte libre. Pour en créer un, voir
[Créer un agent](../guides/creer-un-agent.md).

| Dossier | À qui il est |
| --- | --- |
| `_grimoire/overrides/agents/` | Au projet. Aucune mise à jour n'y touche, et un fichier y remplace l'agent de Grimoire du même nom. |
| `_grimoire/kit/agents/` | À Grimoire, qui le réécrit à chaque `grimoire up`. Ne rien y modifier. |

`grimoire up` recopie les agents dans le format de chaque assistant (`.claude/agents/`, `.github/agents/`…). Ces copies
sont refaites à chaque fois : c'est le fichier du projet qui se modifie.

## L'en-tête

| Clé | Rôle | Sans elle |
| --- | --- | --- |
| `name` | Nom de l'agent, en minuscules avec des tirets | Le nom du fichier |
| `description` | Ce que fait l'agent et quand l'appeler. C'est la seule phrase que l'assistant lit pour le choisir. | Un texte générique, que l'assistant ne sait pas utiliser |
| `tools` | Ce qu'il peut faire : `read`, `search`, `edit`, `execute`, `web` | Droits déduits du texte |
| `skills` | Compétences de cet agent, chargées seulement quand il tourne. Un nom inconnu arrête la livraison. | Aucune |
| `context` | Documents à lire au départ, par leur chemin dans le projet. Un fichier absent arrête la livraison. | `_grimoire/_memory/shared-context.md`, s'il existe |
| `model_affinity` | Le genre de modèle voulu, voir plus bas | Le modèle de la session |
| `max_turns` | Nombre d'échanges au plus, sous Claude Code | 30 |
| `hooks` | Commandes lancées autour des actions de cet agent, sous Copilot | Aucune |
| `use_when`, `dont_use_when`, `tool_boundary` | Précisions pour les personnes et pour les propositions de Grimoire ; obligatoires pour les seuls agents livrés par Grimoire | La `description` sert |
| `extends: kit` | Ne change que les clés écrites, le reste vient de Grimoire | Le fichier remplace l'agent en entier |

`grimoire host status` nomme les agents dont les droits ont été déduits.

## Le modèle d'un agent

```yaml
model_affinity:
  reasoning: high   # low, medium ou high
  cost: low         # low pour un agent appelé très souvent
```

| Déclaré | Modèle demandé |
| --- | --- |
| `reasoning: high` | Fort (`opus` sous Claude Code) |
| `reasoning: high` et `cost: low` | Moyen (`sonnet`) |
| `cost: low`, ou `reasoning: low` | Économique (`haiku`) |
| Rien, ou `reasoning: medium` | Celui de la session |

Sous Claude Code, `reasoning` règle aussi l'effort de réflexion : `high`, `medium` (le défaut) ou `low`. Un agent au
modèle économique reste à `low`.

Copilot, Cursor et les autres assistants nomment leurs modèles autrement. Tant que le projet ne donne pas la
correspondance, l'agent garde le modèle choisi dans l'assistant. La table se règle dans
[Fournisseurs](cli/fournisseurs.md#table-palier-modele-hote-fournisseur).

### Quand un assistant appelle un agent sans choisir de modèle

Sous Claude Code et Copilot, Grimoire complète l'appel :

1. la tâche prise en charge a une classe : V0 demande un modèle économique, V1 un modèle moyen, V2 garde celui de la
   session ;
2. sinon, la phrase de l'appel décide : une recherche ou une lecture demande un modèle économique, une revue simple un
   modèle moyen, et tout le reste garde le modèle de la session.

Un modèle choisi par l'assistant ou déclaré par l'agent n'est jamais remplacé. Chaque choix est affiché et noté dans le
journal. Le contrôle dure au plus trois secondes ; en cas de panne, l'appel part tel quel. Pour l'éteindre :

```yaml
# _grimoire/standard/orchestration-policy.yaml
dispatch:
  impose_model: off
```

Le détail par assistant est dans [Surfaces hôtes](hotes.md).

## Changer un agent de Grimoire

Avec `extends: kit`, le fichier ne porte que les réglages à changer, parmi `description`, `tools`, `tool_boundary`,
`use_when`, `dont_use_when`, `skills`, `context`, `model_affinity`, `max_turns` et `hooks`. Le texte de l'agent reste
celui de Grimoire et suit les mises à jour. Une valeur vide (`skills: []`) reste vide, même si Grimoire en donne une.

Un fichier sans `extends: kit` est une copie complète : il remplace l'agent, et les mises à jour de Grimoire ne
l'atteignent plus. Quand l'original change, `grimoire doctor` et le cockpit le disent. Trois suites possibles :

```bash
grimoire agent override keep <nom>                # garder la copie, après l'avoir relue
grimoire agent override convert <nom> --dry-run   # voir ce qu'il resterait avec extends: kit
grimoire agent override convert <nom>             # ne garder que les réglages
```

`convert` refuse quand le texte a été modifié, ou quand l'en-tête porte un champ ou un commentaire qu'il perdrait : rien
n'est fusionné à l'aveugle. Pour reprendre l'agent de Grimoire, la troisième suite est `grimoire remove <nom>`.

`kit_source_hash`, dans l'en-tête, dit de quelle version de l'agent la copie est partie. Une copie sans cette clé n'est
pas comparée. La liste des agents installés, que Grimoire écrit dans la fiche `concierge`, ne compte pas : ajouter un
agent ne fait pas passer une copie de `concierge` pour périmée.

Si tu as ta propre copie de `concierge`, `grimoire add` et `grimoire remove` y ajoutent ou y retirent la ligne de cet
agent. Le reste de ta copie ne change pas, les lignes que tu as récrites non plus.
