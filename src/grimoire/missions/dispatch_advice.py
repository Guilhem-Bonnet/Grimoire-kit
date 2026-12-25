"""Le conseil de dispatch d'une tâche — vérifiabilité et modèle recommandé (#654).

Le mode interactif (Claude Code, Copilot — l'hôte tient la session, le défaut)
n'appelle jamais ``grimoire task dispatch`` ni ``grimoire flow run --executor
dispatch`` : c'est l'hôte lui-même qui exécute, et qui décide seul, en prose,
quel modèle donner à un sous-agent. La correspondance classe → modèle
n'existait jusqu'ici que dans le texte que ``hosts.emitters.claude_code``
injecte dans la persona d'entrée (``_dispatch_policy_section``) — un LLM devait
la lire et l'appliquer lui-même, sans qu'aucun outil ne la calcule pour lui.

Ce module ferme cet écart côté outil : une fonction unique qui rend, pour une
tâche, sa classe de vérifiabilité et le modèle que cette classe recommande —
calculées par :func:`grimoire.missions.verifiability.classify`, la même
fonction que celle que ``grimoire task dispatch`` (``missions.dispatch``)
consulte pour poser le plancher de sa cascade de paliers. Jamais de seconde
classification : un texte de critère n'a qu'une lecture possible dans tout le
kit.

``TIER_BY_CLASS`` est la table opposable — V0 → palier ``cheap`` (un
verdict mécanique n'exige pas de jugement), V1 → palier ``mid`` (une revue humaine
suit, un modèle plus capable dès le premier essai limite les allers-retours),
V2 → ``session`` (aucun verdict n'existe encore : seul le modèle qui tient
déjà la session, capable de clarifier avant de déléguer, a le droit d'y
toucher). Le nom du modèle vient de la table palier x hôte x fournisseur
(:mod:`grimoire.hosts.model_table`, lot L5) : ``RECOMMENDED_MODEL_BY_CLASS`` en
est la lecture pour Claude Code x Anthropic, ``haiku`` et ``sonnet`` par défaut.
Elle reprend exactement la prose de
``hosts.emitters.claude_code._dispatch_policy_section`` — ce module ne la
recopie pas — et :func:`~grimoire.hosts.emitters.claude_code._model_label` la
lit toujours telle quelle, ``"session"`` compris : c'est le contrat *interne*,
qui vaut pour composer une phrase à l'attention d'un humain ou d'une persona.

Le contrat *externe* — ce que ``dispatch_advice()`` rend, et que MCP/CLI
sérialisent tel quel — diverge sur ce seul point. ``"session"`` n'est pas une
valeur que l'outil ``Agent`` de Claude Code accepte pour son paramètre
``model`` : ce n'est le nom d'aucun modèle, c'est une consigne (« garde celui
de la session en cours »). Le rendre en ``recommended_model`` invitait
l'appelant à le passer tel quel à ``model=`` — un agent qui suit la donnée
plutôt que la prose (la politique dit justement de préférer la donnée, voir
``_dispatch_policy_section``) passerait une valeur qu'aucun host n'accepte.
Le contrat externe distingue donc :

- ``recommended_model`` : un nom de modèle valide pour ``model=`` (``haiku``,
  ``sonnet``), ou ``None`` quand aucun n'existe (V2) — ``None`` se lit sans
  ambiguïté comme « omets le paramètre ``model`` », jamais comme une valeur à
  transmettre.
- ``model_tier`` : le palier, toujours renseigné, dans le même vocabulaire que
  :func:`grimoire.missions.dispatch.start_tier_for` (``cheap``/``mid``) plus
  ``session`` pour V2 — que ``start_tier_for`` refuse (``None``, aucun palier
  automatique) alors qu'un dispatch interactif a toujours un repli : le
  modèle qui tient déjà la session.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from grimoire.hosts.model_table import CLAUDE_CODE, host_id, kit_model, load_model_table, resolve_model
from grimoire.missions.verifiability import Verifiability, as_dict, classify

if TYPE_CHECKING:
    from pathlib import Path

    from grimoire.missions.schemas import MissionTask

__all__ = [
    "RECOMMENDED_MODEL_BY_CLASS",
    "TIER_BY_CLASS",
    "dispatch_advice",
    "model_hint",
    "model_tier_for",
    "recommended_model_for",
]

#: Plusieurs agents coûtent plusieurs contextes et ne font pas mieux sur une seule tâche.
AGENTS_ADVICE = "un seul agent ; plusieurs seulement pour des tâches indépendantes"

#: Le modèle que chaque classe de vérifiabilité recommande pour un sous-agent
#: dispatché en mode interactif (#654) — table opposable, à réutiliser
#: plutôt qu'à recopier (voir le docstring du module). Contrat *interne* :
#: ``_model_label`` (``hosts.emitters.claude_code``) la lit telle quelle,
#: ``"session"`` compris. Le contrat *externe* (:func:`recommended_model_for`,
#: :func:`dispatch_advice`) traduit ``"session"`` en ``None`` — voir le
#: docstring du module.
#: Le palier de chaque classe ; ``session`` n'est pas un palier (le modèle qui tient la session).
TIER_BY_CLASS: dict[Verifiability, str] = {
    Verifiability.V0: "cheap",
    Verifiability.V1: "mid",
    Verifiability.V2: "session",
}
RECOMMENDED_MODEL_BY_CLASS: dict[Verifiability, str] = {
    cls: "session" if tier == "session" else kit_model(tier) for cls, tier in TIER_BY_CLASS.items()
}


def recommended_model_for(
    verifiability: Verifiability, project_root: Path | None = None, host: str = ""
) -> str | None:
    """Le nom de modèle à passer à ``model=`` pour cette classe, ``None`` si aucun (V2).

    Sans *project_root* : ``RECOMMENDED_MODEL_BY_CLASS[verifiability]`` (défaut du kit
    pour Claude Code) ; ``"session"`` devient ``None`` — jamais une valeur qu'aucun
    host n'accepterait pour ce paramètre. Avec *project_root* : le palier de la classe
    passe par la table du projet (:func:`grimoire.hosts.model_table.resolve_model`),
    comme dans le hook ``dispatch-model``, pour *host* (Claude Code s'il est vide ou
    inconnu) ; un palier sans correspondance sur cet hôte donne ``None``.
    """
    tier = TIER_BY_CLASS[verifiability]
    if tier == "session":
        return None
    if project_root is None:
        return RECOMMENDED_MODEL_BY_CLASS[verifiability]
    target = host_id(host) or CLAUDE_CODE
    return resolve_model(tier, target, table=load_model_table(project_root)).model


def model_tier_for(verifiability: Verifiability) -> str:
    """Le palier de cette classe, lu dans ``start_tier_for`` (``grimoire task dispatch``) ; ``session`` s'il n'y en a pas (V2)."""
    from grimoire.missions.dispatch import start_tier_for

    return start_tier_for(verifiability) or "session"


def model_hint(advice: dict[str, Any]) -> str:
    """Texte humain pour l'``advice`` rendu par :func:`dispatch_advice` — jamais ``None`` affiché tel quel.

    Utilisé par les surfaces texte (``grimoire task show``/``claim``/``move``
    ...) pour ne jamais imprimer littéralement ``recommended_model: None`` :
    la consigne qui l'accompagne (omettre ``model=``) doit être lisible sans
    relire ce module.
    """
    model = advice.get("recommended_model")
    if model:
        return str(model)
    return "aucun conseillé pour un sous-agent — omets le paramètre model, il garde celui de la session"


def _task_host(task: MissionTask) -> str:
    """L'hôte de la session rattachée au claim (``session_host``), ou ``""``."""
    claim = task.claim
    return claim.session_host if claim is not None and claim.session_host else ""


def dispatch_advice(task: MissionTask, project_root: Path | None = None) -> dict[str, Any]:
    """Vérifiabilité, modèle recommandé et palier pour *task* — un seul calcul, une seule fois.

    ``verifiability`` reprend le format de :func:`grimoire.missions.
    verifiability.as_dict` (classe, explication, détail par critère) : c'est
    déjà ce que ``task show`` et l'outil MCP ``task_show`` sérialisent, inutile
    d'en inventer un second format pour ``task_claim``/``task_context``.
    ``recommended_model``/``model_tier`` sont déduits de la même classe,
    jamais reclassée — voir le docstring du module pour le contrat exact
    (``recommended_model`` peut être ``None``, ``model_tier`` jamais).

    Une tâche sans critère exploitable (aucun critère du tout, ou un critère
    ambigu) est V2 par construction (voir ``classify_criteria`` — un faux V0
    est pire qu'un faux V2) : elle reçoit ici le palier le plus prudent,
    ``session`` (``recommended_model: None``), jamais une exception.

    *project_root* : la table palier → modèle du projet s'applique (lot L5), pour
    l'hôte de la session rattachée au claim s'il est connu ; sans elle, le défaut du kit.
    """
    verifiability = classify(task)
    return {
        "verifiability": as_dict(task),
        "recommended_model": recommended_model_for(verifiability, project_root, _task_host(task)),
        "model_tier": model_tier_for(verifiability),
        "agents_advice": AGENTS_ADVICE,
    }
