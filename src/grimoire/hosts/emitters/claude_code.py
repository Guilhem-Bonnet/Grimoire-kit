"""Claude Code emitter — every Grimoire surface has a native counterpart here.

Sub-agents get their own context window and tool boundary, skills load on
demand, commands are slash commands, hooks can refuse a tool call or a turn,
and permissions are declarative. Nothing degrades; what the project declares is
what the host executes.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from grimoire.bridges.schemas import HostId
from grimoire.core.config import GrimoireConfig
from grimoire.core.exceptions import GrimoireConfigError
from grimoire.core.grounding import GROUNDING_RULE, UNCERTAINTIES_BLOCK_RULE
from grimoire.hosts.decisions import DEFAULT_DECISION_BY_EVENT
from grimoire.hosts.emitters.base import (
    OWNED_COMMAND_MARKERS,
    Degradation,
    EmitPlan,
    EmittedFile,
    Emitter,
    JsonMerge,
    context_load_instruction,
    managed_header,
    map_verbs,
    parallel_brainstorm_section,
    persona_section,
)
from grimoire.hosts.emitters.rules import with_rule_layers
from grimoire.hosts.hook_launcher import BARE, HookLauncher, resolve_hook_launcher
from grimoire.hosts.model_table import CLAUDE_CODE, TIERS, load_model_table, resolve_model
from grimoire.hosts.secrets import RETIRED_SECRET_GLOBS
from grimoire.hosts.surface import (
    AgentSpec,
    CommandSpec,
    Enforcement,
    HookEvent,
    HookSpec,
    ProjectSurface,
    SkillSpec,
    ToolVerb,
)
from grimoire.missions.dispatch_advice import TIER_BY_CLASS
from grimoire.missions.verifiability import Verifiability

HOST_ALIAS = "claude"
CLAUDE_DIR = Path(".claude")

_TOOL_TABLE: dict[ToolVerb, tuple[str, ...]] = {
    ToolVerb.READ: ("Read", "Glob"),
    ToolVerb.SEARCH: ("Grep", "Glob"),
    ToolVerb.EDIT: ("Edit", "Write"),
    ToolVerb.EXECUTE: ("Bash",),
    ToolVerb.WEB: ("WebFetch", "WebSearch"),
}

#: Neutral tool family -> the tools this host would use for it. Drives hook
#: matchers, so a hook fires on the calls it is about and on no others.
_MATCHER_TABLE: dict[str, tuple[str, ...]] = {
    "write": ("Edit", "Write", "MultiEdit", "NotebookEdit"),
    "execute": ("Bash",),
    "secret": ("Read",),
    "network": ("WebFetch", "WebSearch"),
    # A sub-agent delegation call — neither a write nor an execute, so it
    # needs its own family or the PostToolUse matcher never fires for it
    # (#657). "Agent" is the tool's current name,
    # "Task" its older one — both still route to the same decision.
    "delegation": ("Task", "Agent"),
}

#: Reasoning demand -> palier, avant croisement avec ``cost`` dans
#: :func:`tier_for`. ``inherit`` reste le défaut honnête du milieu : sans
#: signal fort dans un sens ou dans l'autre, le modèle de la session est une
#: meilleure estimation que la nôtre.
_TIER_BY_REASONING = {"high": "strong", "medium": "inherit", "low": "cheap"}
#: Pas un palier : le modèle de la session (ou de l'agent parent).
INHERIT = "inherit"
#: Les ``reasoning`` d'un travail difficile ; ``extreme`` est l'ancien mot pour le plus fort.
_DEEP = frozenset({"high", "extreme"})

#: Budget de tours par défaut d'un sous-agent, faute d'un ``max_turns:``
#: déclaré dans sa fiche — assez pour une tranche de travail bornée (lire,
#: modifier, vérifier), pas assez pour une dérive silencieuse.
_DEFAULT_MAX_TURNS = 30

#: Tool families the declarative permission table covers *in full*, so a host
#: that has one gains nothing from also spawning a hook process for them. Only
#: ``secret`` qualifies: every credential family is expressed as a deny glob
#: (see :mod:`grimoire.hosts.secrets`, except neighbours of a dotenv template
#: such as ``.env.examples``, readable there). ``execute`` is deliberately absent — its
#: ask-list is a shortlist of the most common destructive commands, while the
#: decision checks a broader set of shapes the table cannot express.
#:
#: This is not a cosmetic trim. ``Read`` in the matcher means a process per file
#: read: measured at ~307 ms, on every read, in every session.
_DECLARATIVELY_COVERED = frozenset({"secret"})

#: Events whose configuration entries take no matcher.
_MATCHERLESS = {
    HookEvent.SESSION_START,
    HookEvent.USER_PROMPT_SUBMIT,
    HookEvent.PRE_COMPACT,
    # A subagent starting is not a tool call — nothing to match on.
    HookEvent.SUBAGENT_START,
}

#: Alias local vers la liste partagée : la reconnaissance d'un hook écrit par
#: le kit est la même question ici et chez Copilot, elle ne doit pas diverger.
_OWNED_COMMAND_MARKERS = OWNED_COMMAND_MARKERS

#: Rendu exact du ``CLAUDE.md`` que le kit écrivait avant d'en avoir un bloc
#: géré (scaffold seul, jusqu'à 3.84.x) : un titre et l'import du fichier
#: d'instructions Copilot. Reconnu comme sien — et remplacé par le bloc court —
#: pour qu'une mise à jour migre au lieu de préserver ce pointeur indéfiniment.
#: Le motif couvre le fichier entier : un projet qui l'a étendu garde le sien.
LEGACY_CLAUDE_MD_PATTERN = (
    r"# .+ — Claude Code\n\n"
    r"Ce projet utilise \*\*Grimoire Kit\*\*\. Les instructions agent canoniques "
    r"sont dans `\.github/copilot-instructions\.md` \(importées ci-dessous\)\.\n\n"
    r"@\.github/copilot-instructions\.md"
)


def project_language(project_root: Path) -> str:
    """La langue déclarée par le projet, ou le défaut du kit si la config manque ou se lit mal."""
    try:
        return GrimoireConfig.from_yaml(project_root / "project-context.yaml").user.language
    except (GrimoireConfigError, OSError):
        return "Français"


def claude_md_content(project_name: str, language: str) -> str:
    """Le ``CLAUDE.md`` court : ce qu'une session sans interface a besoin de savoir.

    Les instructions Copilot (démarrage ``@concierge``, tableau des workflows,
    registre des agents, arborescence) visent une interface de chat, pas un
    worker : elles coûtaient ~5,8 k caractères relus à chaque tour. Ce fichier
    ne garde que la langue, le contrat de complétion, la règle « non vérifié »
    et les pointeurs de mémoire — le détail reste dans les fichiers cités,
    lus à la demande par les agents.
    """
    return f"""{managed_header(".md")}

# {project_name} — Claude Code

Tu travailles dans un projet **Grimoire Kit**. Réponds en {language}.

## Contrat de complétion

Avant de conclure, lance la vérification du projet et corrige tout échec :
`grimoire standard gate check --strict` pour un projet gouverné,
sinon `bash _grimoire/kit/framework/cc-verify.sh` avant un commit.
Une clôture sans vérification verte est une tâche non terminée.

## Règle « non vérifié »

{GROUNDING_RULE}

## Mémoire du projet

- `_grimoire/_memory/shared-context.md` — état courant, à lire au démarrage
- `_grimoire/_memory/decisions-log.md` — décisions prises
- `_grimoire/_memory/failure-museum.md` — erreurs passées
- `_grimoire/_memory/session-state.md` — état de session
- `project-context.yaml` — configuration du projet
"""


def claude_models(project_root: Path | None = None) -> dict[str, str]:
    """Palier -> modèle Claude Code, lu dans la table du projet (défaut du kit : ``haiku``/``sonnet``/``opus``).

    Un palier sans correspondance est absent du résultat (jamais un nom inventé).
    """
    table = load_model_table(project_root) if project_root is not None else None
    choices = (resolve_model(tier, CLAUDE_CODE, table=table) for tier in TIERS)
    return {choice.tier: choice.model for choice in choices if choice.model}


def tier_for(agent: AgentSpec) -> str:
    """Croise ``reasoning`` et ``cost`` : le premier signal fort gagne.

    ``reasoning: high`` donne ``strong`` (``opus`` sous Claude Code), sauf s'il est aussi
    déclaré ``cost: low`` : un agent invoqué souvent (le concierge, qui trie en
    lecture seule) prend alors ``mid`` (``sonnet``), le palier qui raisonne sans payer
    le palier fort à chaque appel — mesuré le 2026-10-12, 54 % des délégations sans
    ``model=`` tombaient sur ce défaut (#740). En dessous de ce plancher,
    `cost: low` prime sur `reasoning` : un agent qu'on veut bon marché doit
    rester bon marché même à raisonnement moyen. Ce n'est qu'en l'absence de
    tout signal fort — ni gros raisonnement, ni petit coût, ni petit
    raisonnement — que le modèle de la session (`inherit`) reste le défaut
    honnête du milieu.
    """
    reasoning = agent.affinity.reasoning.lower()
    if reasoning in _DEEP:
        return "mid" if agent.affinity.cost.lower() == "low" else "strong"
    if agent.affinity.cost.lower() == "low":
        return "cheap"
    return _TIER_BY_REASONING.get(reasoning, INHERIT)


def _model_for(agent: AgentSpec, models: dict[str, str] | None = None) -> str:
    """Le ``model:`` Claude Code de *agent* : son palier (:func:`tier_for`) traduit par *models*.

    *models* vient de :func:`claude_models` (table du projet) ; absent, les défauts du kit.
    Palier ``inherit`` ou sans correspondance : ``inherit``.
    """
    tier = tier_for(agent)
    if tier == INHERIT:
        return INHERIT
    return (models if models is not None else claude_models()).get(tier, INHERIT)


def _effort_for(agent: AgentSpec) -> str:
    """L'effort suit ``reasoning`` : ``high``, ``medium`` (aussi quand rien n'est déclaré) ou ``low``.

    Un agent au palier économique reste à ``low``. L'effort de la session n'est jamais laissé à l'agent : réglée au
    maximum, elle ferait payer ce maximum à chaque délégation.
    """
    if agent.affinity.reasoning.lower() in _DEEP:
        return "high"
    return "low" if tier_for(agent) == "cheap" else "medium"


def _max_turns_for(agent: AgentSpec) -> int:
    """La fiche d'agent l'emporte quand elle déclare ``max_turns:`` ; sinon le
    défaut borné (:data:`_DEFAULT_MAX_TURNS`)."""
    return agent.max_turns if agent.max_turns is not None else _DEFAULT_MAX_TURNS


_SESSION_LABEL = "le modèle de la session (le tien)"


def _model_label(verifiability: Verifiability, models: dict[str, str] | None = None) -> str:
    """Le modèle d'une classe : son palier (``TIER_BY_CLASS``, #654) traduit par la table (lot L5)."""
    model = (models if models is not None else claude_models()).get(TIER_BY_CLASS[verifiability], "")
    return f"`{model}`" if model else _SESSION_LABEL


def _dispatch_policy_section(models: dict[str, str] | None = None, delegation: str = "demander") -> str:
    """Section "Politique de dispatch" (issue #329, révisée #655) — quel
    modèle pour quelle tâche.

    Only the entry persona dispatches other personas as sub-agents (every
    other role "ne clos pas la tâche globale" — see the ``role`` branch
    below), so only its file needs the rule. But that file has two readers,
    not one: the main loop reads it *in full*, in character, only when a
    request is ambiguous enough to warrant it (see
    ``grimoire.hosts.decisions.activation.entry_persona_context``) — there it
    keeps the host's whole tool surface, including ``Agent``, and can act on
    the rule below directly. The rarer path — Claude Code running this same
    file as an isolated sub-agent — has no ``Agent`` tool at all: it cannot
    dispatch, only *recommend* a model in its own final answer for whoever
    dispatched it to act on. The wording covers both without two rules to
    keep in sync: "choisis" reads as an instruction in the first case, a
    recommendation in the second.

    The three labels are quoted from
    :class:`~grimoire.missions.verifiability.Verifiability`, not paraphrased:
    the tier a sub-agent gets must never drift from what ``grimoire task
    dispatch`` already computes for the same task from the same source of
    truth. ``grimoire.hosts.decisions.activation._claude_dispatch_context``
    imports this very function for the copy injected at every
    ``SessionStart`` — the one the main loop actually sees on every session,
    not only when it reads this file in full — so the two can never drift
    apart either.

    *models* : palier -> modèle de la table du projet (:func:`claude_models`) ; absent,
    les défauts du kit (``haiku``, ``sonnet``).
    """
    models = models if models is not None else claude_models()
    cheap = models.get("cheap", "")
    mid = models.get("mid", "")
    fallback = (
        f"une recherche, une lecture ou une mesure part en `{cheap}`, une revue ou une analyse\nen `{mid}`."
        if cheap and mid
        else "choisis le palier le plus bas qui suffit (recherche, lecture, mesure : cheap ;\nrevue, analyse : mid)."
    )
    return f"""## Politique de dispatch

Avant de dispatcher un sous-agent — ou, si cette persona tourne elle-même en
sous-agent sans l'outil `Agent`, avant de recommander une persona dans ta
réponse finale — choisis son modèle selon la classe de
vérifiabilité de la tâche (celle que `grimoire task dispatch` calcule) :

- **V0** — {Verifiability.V0.explanation} → {_model_label(Verifiability.V0, models)}.
- **V1** — {Verifiability.V1.explanation} → {_model_label(Verifiability.V1, models)}.
- **V2** — {Verifiability.V2.explanation} → {_model_label(Verifiability.V2, models)}.

Sur une tâche réclamée, `task_claim` et `task_context` rendent déjà cette classe
et `recommended_model` : suis-les plutôt que de reclasser. Sans classe calculée,
{fallback} N'omets `model=` que si la sous-tâche exige ton propre jugement :
l'omettre la fait tourner sur ton modèle, ou sur le défaut de la persona.

Exige de chaque sous-agent, en fin de réponse, un bloc ```grimoire-uncertainties```
portant une liste JSON d'objets `{{"where": ..., "what": ..., "why": ...}}` —
un par point qu'il n'a pas pu vérifier. Un sous-agent qui clôt sans ce bloc
n'a pas rendu un résultat vérifiable, il a rendu une opinion.

{parallel_brainstorm_section("modèle selon la classe ci-dessus", delegation)}"""


def _attached_skill_section(skill: SkillSpec) -> str:
    """Render *skill*'s body inline, into the file of the agent that owns it.

    Claude Code has no notion of a skill scoped to one sub-agent — skills are
    a project-level surface, auto-discovered from ``.claude/skills/`` and
    their descriptions loaded into every turn regardless of which agent (if
    any) is working. There is no configuration knob that says "only load
    this skill when sub-agent X runs".

    What the host *does* do lazily is the sub-agent file itself: the main
    session only pays the short ``name``/``description`` pair for routing,
    and the full body of ``.claude/agents/<name>.md`` is read only when that
    sub-agent is actually dispatched, in its own context window. Folding a
    skill's body into that file — instead of ``.claude/skills/<slug>/``,
    which is auto-loaded independently of who is running — moves its cost
    onto the same lazy path: paid once, when the owning agent's turn starts,
    never before, never on any other agent's turn. This is the kit emulating
    an attachment the host does not offer natively (issue #372, decided in
    #371's third comment).
    """
    header = Emitter.frontmatter({"allowed-tools": ", ".join(map_verbs(skill.tools, _TOOL_TABLE))})
    return f"""
## Compétence attachée : {skill.name}

{header}
{skill.body}"""


def _agent_file(
    agent: AgentSpec,
    surface: ProjectSurface,
    owned_skills: tuple[SkillSpec, ...] = (),
    models: dict[str, str] | None = None,
) -> EmittedFile:
    tools = map_verbs(agent.tools, _TOOL_TABLE)
    models = models if models is not None else claude_models()
    fields: dict[str, Any] = {
        "name": agent.name,
        "description": agent.description,
        "tools": ", ".join(tools),
        "model": _model_for(agent, models),
        "effort": _effort_for(agent),
        "maxTurns": _max_turns_for(agent),
    }
    if not agent.entry_point:
        # Seul le point d'entrée tourne en avant-plan, attendu par l'humain ;
        # tout autre sous-agent est dispatché en invisible et peut tourner en
        # tâche de fond sans qu'on l'attende.
        fields["background"] = True
    header = Emitter.frontmatter(fields)
    role = (
        "Tu es le point d'entrée : quand la demande ne désigne pas clairement un rôle, c'est toi qui tranches."
        if agent.entry_point
        else "Tu es dispatché sur une tranche de travail précise ; tu ne clos pas la tâche globale."
    )
    persona = persona_section(agent)
    body = f"""{header}
{managed_header(".md")}

Tu incarnes la persona Grimoire **{agent.name}** du projet {surface.project_name}.

{persona}

1. {context_load_instruction(agent)}
2. {role}
3. Ne sors pas de ta frontière d'outils : {", ".join(v.value for v in agent.tools)}.
4. {GROUNDING_RULE}
"""
    body = (
        f"{body}\n{_dispatch_policy_section(models, surface.delegation)}" if agent.entry_point else f"{body}5. {UNCERTAINTIES_BLOCK_RULE}\n"
    )
    for skill in owned_skills:
        body = f"{body}\n{_attached_skill_section(skill)}"
    return EmittedFile(relpath=CLAUDE_DIR / "agents" / f"{agent.name}.md", content=body)


def _skill_file(skill: SkillSpec) -> EmittedFile:
    header = Emitter.frontmatter(
        {
            "name": skill.slug,
            "description": skill.description,
            "allowed-tools": ", ".join(map_verbs(skill.tools, _TOOL_TABLE)),
            "license": skill.license,
            "compatibility": skill.compatibility,
        }
    )
    content = f"{header}\n{managed_header('.md')}\n\n{skill.body}"
    return EmittedFile(relpath=CLAUDE_DIR / "skills" / skill.slug / "SKILL.md", content=content)


def _command_file(command: CommandSpec) -> EmittedFile:
    header = Emitter.frontmatter(
        {
            "description": command.description,
            "argument-hint": command.argument_hint,
            "allowed-tools": ", ".join(map_verbs(command.tools, _TOOL_TABLE)),
        }
    )
    body = command.body
    if command.argument_hint and "$ARGUMENTS" not in body:
        body = body.rstrip() + "\n\nArgument fourni : $ARGUMENTS\n"
    content = f"{header}\n{managed_header('.md')}\n\n{body}"
    return EmittedFile(relpath=CLAUDE_DIR / "commands" / f"{command.slug}.md", content=content)


def _matcher(hook: HookSpec, *, covered: frozenset[str] = frozenset()) -> str:
    """Host tool pattern for *hook*, minus families already enforced declaratively."""
    tools: list[str] = []
    for family in hook.matcher:
        if family in covered:
            continue
        for tool in _MATCHER_TABLE.get(family, ()):
            if tool not in tools:
                tools.append(tool)
    return "|".join(tools)


def _hook_program(launcher: HookLauncher) -> str:
    """Le programme d'un hook Claude Code (issue #760).

    Claude Code lance ses hooks dans un shell POSIX (Git Bash sous Windows) et
    exporte ``CLAUDE_PROJECT_DIR`` : un venv du projet s'écrit donc depuis
    cette variable, et non depuis le répertoire courant qui suit les ``cd``.
    """
    if launcher.project_relative and launcher.windows:
        tail = launcher.windows.replace("\\", "/") if os.name == "nt" else launcher.posix
        return f'"$CLAUDE_PROJECT_DIR"/{tail}'
    return Emitter.quoted_program(launcher.posix)


#: Événements dont un hook de garde échoue fermé (``"onFailure": "block"``,
#: Claude Code v2.1.295+, champ du gestionnaire ``command``). Sans lui, un hook
#: qui plante, sort hors de 0/2 ou dépasse son ``timeout`` laisse passer l'outil.
#: Seul ``PreToolUse`` : la référence exclut ``Stop``/``SubagentStop`` (sans
#: effet), et un ``SessionStart``, un ``UserPromptSubmit`` ou un ``PostToolUse``
#: consultatif qui bloquerait sur une panne gênerait sans rien protéger.
_FAIL_CLOSED_EVENTS = frozenset({HookEvent.PRE_TOOL_USE})

#: Délai minimal (secondes, unité du champ ``timeout`` de Claude Code) d'une
#: garde en échec fermé. Un dépassement y vaut refus : le délai doit couvrir le
#: pire cas réaliste et non le cas moyen. Au repos, ``grimoire-hook`` répond en
#: ~0,2 s ; son pire cas borné est l'analyse (budget interne de 3 s) plus
#: l'attente du verrou du journal de traces (2 s, voir ``runtime``), soit ~5 s
#: de travail, qu'une machine saturée (charge ≥ cœurs) étire d'un facteur 3 à 5.
#: 30 s couvre ce pire cas et reste loin des 600 s par défaut de l'hôte : une
#: garde réellement bloquée refuse encore en un temps supportable.
FAIL_CLOSED_TIMEOUT = 30


def fails_closed(hook: HookSpec) -> bool:
    """Le hook *hook* est-il une garde à émettre en échec fermé ?"""
    return hook.enforcement is Enforcement.BLOCKING and hook.event in _FAIL_CLOSED_EVENTS


#: Le hook qui rend mécanique la « Politique de dispatch » (leviers 2-3 de
#: l'audit de coût) : un appel ``Agent`` sans ``model`` reçoit le modèle de la
#: classe de la tâche, ou celui d'une heuristique — voir
#: :mod:`grimoire.hosts.decisions.dispatch_model`. Propre à Claude Code : les
#: autres hôtes n'ont pas d'outil ``Agent`` dont on puisse réécrire l'entrée, et
#: un matcher ``delegation`` sans nom d'outil y élargirait le hook à tous les
#: outils. Consultatif — jamais ``onFailure: block`` — et borné à 3 s : un
#: dépassement ou une panne laisse passer l'appel tel quel.
DISPATCH_MODEL_HOOK = HookSpec(
    event=HookEvent.PRE_TOOL_USE,
    decision="grimoire.dispatch-model",
    enforcement=Enforcement.ADVISORY,
    matcher=("delegation",),
    timeout=3,
    rationale=(
        "Impose au sous-agent le modèle de la politique de dispatch quand l'appel Agent omet model= "
        "(classe de la tâche, sinon heuristique) ; `dispatch.impose_model: off` le désactive."
    ),
)


def _hook_entry(hook: HookSpec, launcher: HookLauncher = BARE) -> dict[str, Any]:
    entry: dict[str, Any] = {}
    if hook.event not in _MATCHERLESS:
        matcher = _matcher(hook, covered=_DECLARATIVELY_COVERED)
        if matcher:
            entry["matcher"] = matcher
    wire = _WIRE_NAMES[hook.event]
    program = _hook_program(launcher)
    command = (
        Emitter.hook_command(HOST_ALIAS, wire, program)
        if hook.decision == DEFAULT_DECISION_BY_EVENT.get(hook.event)
        else Emitter.hook_command_for_decision(HOST_ALIAS, wire, program, hook.decision)
    )
    handler: dict[str, Any] = {
        "type": "command",
        "command": command,
        "timeout": hook.timeout,
    }
    # Un lanceur introuvable bloquerait tout appel d'outil gardé : la garde reste
    # alors en échec ouvert, et le plan le dit (:func:`_fail_closed_degradations`).
    if launcher.found and fails_closed(hook):
        handler["onFailure"] = "block"
        handler["timeout"] = max(hook.timeout, FAIL_CLOSED_TIMEOUT)
    entry["hooks"] = [handler]
    return entry


def _fail_closed_degradations(surface: ProjectSurface, launcher: HookLauncher) -> tuple[Degradation, ...]:
    if launcher.found or not any(fails_closed(hook) for hook in surface.hooks):
        return ()
    return (
        Degradation(
            surface="hook onFailure",
            reason=(
                "grimoire-hook est introuvable : la garde PreToolUse est émise sans "
                '"onFailure": "block", sinon chaque appel d\'outil gardé serait refusé.'
            ),
            fallback="installer le kit (`uv tool install grimoire-kit` ou pipx) puis relancer `grimoire up`.",
        ),
    )


def _permission_rules(surface: ProjectSurface) -> dict[str, list[str]]:
    """Translate neutral ``verb:target`` rules into this host's syntax."""

    def render(rule: str) -> str | None:
        verb, _, target = rule.partition(":")
        if not target:
            return None
        if verb == "read":
            return f"Read(./{target.lstrip('./')})"
        if verb == "execute":
            if target.endswith("*"):
                return f"Bash({target.rstrip('*').rstrip()}:*)"
            return f"Bash({target})"
        return None

    out: dict[str, list[str]] = {}
    for bucket, rules in (
        ("deny", surface.permissions.deny),
        ("ask", surface.permissions.ask),
        ("allow", surface.permissions.allow),
    ):
        rendered = [r for r in (render(rule) for rule in rules) if r]
        if rendered:
            out[bucket] = rendered
    return out


def claude_hooks(surface: ProjectSurface) -> tuple[HookSpec, ...]:
    """Les hooks que Claude Code reçoit : ceux de la surface, plus :data:`DISPATCH_MODEL_HOOK`."""
    return (*surface.hooks, DISPATCH_MODEL_HOOK)


def _settings_merge(surface: ProjectSurface, launcher: HookLauncher = BARE) -> JsonMerge:
    hooks_by_event: dict[str, list[dict[str, Any]]] = {}
    for hook in claude_hooks(surface):
        hooks_by_event.setdefault(_WIRE_NAMES[hook.event], []).append(_hook_entry(hook, launcher))
    permissions = _permission_rules(surface)

    def merge(data: dict[str, Any]) -> dict[str, Any]:
        hooks = data.get("hooks")
        if not isinstance(hooks, dict):
            hooks = {}
        for event, entries in hooks_by_event.items():
            existing = hooks.get(event)
            previous = existing if isinstance(existing, list) else []
            kept = [entry for entry in previous if not _owned_entry(entry)]
            hooks[event] = kept + [_keep_raised_timeout(entry, previous) for entry in entries]
        # An event we no longer install must lose its stale entry, or a project
        # keeps firing a rule its surface has dropped.
        for event, existing in list(hooks.items()):
            if event in hooks_by_event or not isinstance(existing, list):
                continue
            kept = [entry for entry in existing if not _owned_entry(entry)]
            if kept:
                hooks[event] = kept
            else:
                hooks.pop(event)
        data["hooks"] = hooks

        if permissions:
            current = data.get("permissions")
            if not isinstance(current, dict):
                current = {}
            for bucket, rules in permissions.items():
                existing_rules = current.get(bucket)
                merged = list(existing_rules) if isinstance(existing_rules, list) else []
                # Une règle retirée ne part qu'au passage qui pose sa remplaçante : remise à la main ensuite,
                # elle reste.
                if bucket == "deny":
                    for old, new in RETIRED_SECRET_GLOBS.items():
                        if f"Read(./{new})" not in merged:
                            merged = [rule for rule in merged if rule != f"Read(./{old})"]
                for rule in rules:
                    if rule not in merged:
                        merged.append(rule)
                current[bucket] = merged
            data["permissions"] = current
        return data

    return JsonMerge(relpath=CLAUDE_DIR / "settings.json", merge=merge, label=".claude/settings.json")


def _hook_identity(entry: Any) -> tuple[str, str] | None:
    """Ce qui désigne une entrée gérée d'un ``up`` à l'autre : son matcher et sa commande sans le lanceur.

    Le lanceur (nom nu ou chemin du venv, voir :func:`_hook_program`) peut
    changer entre deux ``up`` sans que le hook change : seule la queue
    ``--host … --event … [--decision …]`` identifie la décision appelée.
    """
    if not isinstance(entry, dict):
        return None
    handlers = entry.get("hooks")
    if not isinstance(handlers, list) or len(handlers) != 1 or not isinstance(handlers[0], dict):
        return None
    command = handlers[0].get("command")
    if not isinstance(command, str) or " --host " not in command:
        return None
    matcher = entry.get("matcher", "")
    return (matcher if isinstance(matcher, str) else "", command[command.index(" --host ") :])


def _keep_raised_timeout(entry: dict[str, Any], previous: list[Any]) -> dict[str, Any]:
    """*entry* émise, avec le délai de son entrée en place s'il est plus long (#1277).

    Pour une garde en échec fermé un dépassement vaut refus : un délai relevé à
    la main (machine lente, CI chargée) ne doit pas redescendre à chaque ``up``.
    Un délai plus court que celui émis remonte, lui : c'est le plancher
    :data:`FAIL_CLOSED_TIMEOUT`. Un hook consultatif reprend son délai émis.
    """
    (handler,) = entry["hooks"]
    if handler.get("onFailure") != "block":
        return entry
    identity = _hook_identity(entry)
    raised = handler["timeout"]
    for candidate in previous:
        if not _owned_entry(candidate) or _hook_identity(candidate) != identity:
            continue
        timeout = candidate["hooks"][0].get("timeout")
        # ``bool`` est un ``int`` : ``true`` n'est pas un délai.
        if isinstance(timeout, int) and not isinstance(timeout, bool) and timeout > raised:
            raised = timeout
    if raised == handler["timeout"]:
        return entry
    return {**entry, "hooks": [{**handler, "timeout": raised}]}


def _owned_entry(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    for hook in entry.get("hooks", []) if isinstance(entry.get("hooks"), list) else []:
        command = hook.get("command") if isinstance(hook, dict) else ""
        if isinstance(command, str) and any(marker in command for marker in _OWNED_COMMAND_MARKERS):
            return True
    command = entry.get("command")
    return isinstance(command, str) and any(marker in command for marker in _OWNED_COMMAND_MARKERS)


_WIRE_NAMES: dict[HookEvent, str] = {
    HookEvent.SESSION_START: "SessionStart",
    HookEvent.USER_PROMPT_SUBMIT: "UserPromptSubmit",
    HookEvent.PRE_TOOL_USE: "PreToolUse",
    HookEvent.POST_TOOL_USE: "PostToolUse",
    HookEvent.POST_TOOL_USE_FAILURE: "PostToolUseFailure",
    HookEvent.SUBAGENT_START: "SubagentStart",
    HookEvent.SUBAGENT_STOP: "SubagentStop",
    HookEvent.PRE_COMPACT: "PreCompact",
    HookEvent.STOP: "Stop",
}


class ClaudeCodeEmitter(Emitter):
    host_id = HostId.CLAUDE_CODE_CLI

    def plan(self, surface: ProjectSurface, project_root: Path) -> EmitPlan:
        launcher = resolve_hook_launcher(project_root)
        files: list[EmittedFile] = []
        by_slug = {skill.slug: skill for skill in surface.skills}
        attached_slugs = {slug for agent in surface.agents for slug in agent.skills}
        models = claude_models(project_root)
        files.extend(
            _agent_file(
                agent,
                surface,
                owned_skills=tuple(by_slug[slug] for slug in agent.skills if slug in by_slug),
                models=models,
            )
            for agent in surface.agents
        )
        # A skill an agent owns is folded into that agent's own file above —
        # emitting it again here would defeat the whole point (issue #372):
        # only skills nobody declared stay transversal, at project scope.
        files.extend(_skill_file(skill) for skill in surface.skills if skill.slug not in attached_slugs)
        files.extend(_command_file(command) for command in surface.commands)
        # Entre les commandes et le README : le fichier que Claude Code lit à
        # chaque session d'abord, la documentation de la surface ensuite.
        files.append(_claude_md(surface, project_root))
        blocking = [h for h in surface.hooks if h.enforcement is Enforcement.BLOCKING]
        files.append(_readme(surface, blocking))
        return with_rule_layers(
            EmitPlan(
                host_id=self.host_id,
                files=tuple(files),
                merges=(_settings_merge(surface, launcher),),
                degradations=(
                    *Emitter.launcher_degradations(launcher),
                    *_fail_closed_degradations(surface, launcher),
                ),
            ),
            project_root,
        )


def _claude_md(surface: ProjectSurface, project_root: Path) -> EmittedFile:
    """Le ``CLAUDE.md`` court, bloc géré : le reste du fichier reste au projet."""
    return EmittedFile(
        relpath=Path("CLAUDE.md"),
        content=claude_md_content(surface.project_name, project_language(project_root)),
        block=True,
        legacy_pattern=LEGACY_CLAUDE_MD_PATTERN,
    )


def _readme(surface: ProjectSurface, blocking: list[HookSpec]) -> EmittedFile:
    attached = sum(len(agent.skills) for agent in surface.agents)
    transversal = len(surface.skills) - len({slug for agent in surface.agents for slug in agent.skills})
    lines = [
        managed_header(".md"),
        "",
        f"# Surface Claude Code — {surface.project_name}",
        "",
        "Fichiers générés par `grimoire host sync --host claude`. Les éditer ici est",
        "sans effet durable : la prochaine synchronisation les régénère. Pour",
        "personnaliser, modifiez la source (persona dans `_grimoire/`, skill ou",
        "commande dans le kit) puis resynchronisez.",
        "",
        "| Surface | Contenu |",
        "|---|---|",
        f"| Sous-agents | {len(surface.agents)} — `.claude/agents/` |",
        f"| Skills transversales | {transversal} — `.claude/skills/`, chargées toutes sessions |",
        f"| Skills attachées | {attached} — repliées dans le fichier de leur agent, payées seulement quand il tourne |",
        f"| Commandes | {len(surface.commands)} — `.claude/commands/` |",
        f"| Hooks | {len(claude_hooks(surface))} — `.claude/settings.json` |",
        "",
    ]
    if blocking:
        lines.append("## Hooks bloquants")
        lines.append("")
        for hook in blocking:
            lines.append(f"- `{_WIRE_NAMES[hook.event]}` — {hook.rationale}")
        lines.append("")
        lines.append(
            "Un hook bloquant refuse une action ou une clôture. Pour désactiver "
            "temporairement la gouvernance, retirez l'entrée de `.claude/settings.json` "
            "et n'exécutez pas `grimoire host sync` avant de l'avoir remise."
        )
        lines.append("")
    return EmittedFile(relpath=CLAUDE_DIR / "README.md", content="\n".join(lines))
