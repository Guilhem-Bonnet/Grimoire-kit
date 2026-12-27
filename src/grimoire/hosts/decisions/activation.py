"""``SessionStart``: hand the agent its persona, its claim's recall, then the directive."""

from __future__ import annotations

import os
import re
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from grimoire.bridges.schemas import HostId
from grimoire.core.claude_activation import activation_context_text
from grimoire.core.standard_state import TASK_ENV, resolve_active_task
from grimoire.flows.live_runs import active_flow_lines
from grimoire.hosts.decisions._shared import Decision, HookInput, Outcome
from grimoire.hosts.decisions.enrolment import BLOCKING_PROFILES, PROMPT_TASK_KEY, link_session, no_task_context
from grimoire.hosts.decisions.profile_floor import session_profile
from grimoire.hosts.decisions.record import _record_agent_dispatch

if TYPE_CHECKING:
    from grimoire.hosts.surface import AgentSpec


def entry_persona_context(
    project_root: Path, agents: tuple[AgentSpec, ...] | None = None
) -> tuple[str, str]:
    """The session-start stand-in for an agent no host can be told to open.

    ``collect_agents`` has always marked one persona ``entry_point``, and
    ``ProjectSurface.entry_agent`` has always known how to find it — but until
    this call site existed, the designation only changed a sentence *inside*
    the sub-agent file, which nothing reads until someone has already chosen to
    route there. A point of entry nobody enters is a label.

    So the persona is handed to the main loop instead of being launched into.
    That is not a smaller version of autostart: the session keeps the host's
    full tool surface and can still dispatch sub-agents. It is the one thing
    every host with a ``session_start`` hook makes possible.

    Issue #582 lot C (three-arm bench diagnostic, §1.2.1): this used to
    mandate reading ``entry.definition_ref`` *in full* before responding, on
    every session — measured at ~2 800 tokens for the shipped ``concierge``
    persona, whose documented role ("triage an ambiguous human request") has
    nothing to act on in a batch session that already received its whole task
    in one shot. ``HookInput`` carries no reliable interactive/batch signal
    today (no TTY flag, no ``claude -p`` marker survives into the hook's own
    subprocess) to keep the full mandate for one case and not the other, so
    the summary below applies uniformly, documented here rather than guessed
    at per session. It still names the persona, its role and its tool
    boundary — enough to act in character — and asks for the full file only
    when the request truly needs triage.

    Returns ``(text, name)``; both empty when the project designates no entry.

    *agents* lets :func:`decide_activation` pass an inventory it already
    collected once (#662 — this call site and
    :func:`_claude_dispatch_context` both used to run their own
    ``collect_agents``, ~35 ms + ~16 ms measured on the Forge for the same
    project at the same ``SessionStart``). Left ``None`` — the default, and
    every direct call outside :func:`decide_activation` — this collects its
    own inventory exactly as before.
    """
    from grimoire.hosts.surface import ProjectSurface

    if agents is None:
        from grimoire.hosts.collect import collect_agents

        try:
            agents = collect_agents(project_root)
        except OSError:
            return "", ""
    entry = ProjectSurface(project_name=project_root.name, agents=agents).entry_agent()
    if entry is None:
        return "", ""
    tools = ", ".join(v.value for v in entry.tools)
    # #655 : la frontière ({tools}) ne borne que `entry.name` lancé en
    # sous-agent ; la boucle principale garde tout l'outillage de l'hôte,
    # dispatch (`Agent`) compris. La phrase ne doit pas se lire autrement.
    text = (
        f"[Grimoire — persona d'entrée] **{entry.name}** — {entry.description} "
        f"Tu gardes tous les outils de l'hôte, dont ceux de délégation ; la "
        f"frontière ({tools}) ne vaut que si {entry.name} tourne en sous-agent, "
        f"pas pour toi. Lis `{entry.definition_ref}` en entier seulement si la "
        "demande est ambiguë ou s'il faut trier entre plusieurs pistes ; sinon, "
        "ce résumé suffit pour rester dans son rôle.\n"
    )
    return text, entry.name


def _claude_dispatch_context(project_root: Path, agents: tuple[AgentSpec, ...]) -> str:
    """La "Politique de dispatch" + le répertoire routable, pour la boucle principale (#655).

    ``.claude/agents/<entrée>.md`` porte déjà cette règle
    (:func:`grimoire.hosts.emitters.claude_code._dispatch_policy_section`),
    mais la boucle principale ne lit ce fichier en entier que si une demande
    est assez ambiguë pour le justifier (voir :func:`entry_persona_context`
    ci-dessus) — sur toute autre session, la règle n'atteint jamais la seule
    chose qui appelle vraiment ``Agent``. La mesure du 2026-09-28 sur les
    transcripts (98 sessions) : modèle explicite `sonnet` dans 92 % des
    dispatchs, `haiku` presque jamais — la règle n'était pas lue. Elle va donc aussi
    dans le contexte ``SessionStart``, importée plutôt que retapée : le
    libellé V0/V1/V2 reste le travail d'une seule fonction.

    Gardé pour ce seul hôte : ``subagent_type`` et les identifiants de
    modèle Claude (`haiku`/`sonnet`/`opus`/`inherit`) ne veulent rien dire
    pour un autre hôte, et :func:`decide_activation` tourne pour chacun
    d'eux. Best-effort comme le reste de ce module : un inventaire d'agents
    illisible dégrade en absence de ligne, jamais en hook cassé.

    Le roster (`subagent_type` → modèle *par défaut de la persona*, ex.
    `scribe` → `haiku`) est injecté juste sous la politique (classe de la
    tâche → modèle) sans qu'aucune phrase ne les départage — #662 :
    les deux se lisent comme deux règles concurrentes pour qui ne devine pas
    que le roster n'est qu'un repli hors tâche réclamée. Une phrase le dit
    maintenant explicitement, dans l'ordre où les deux blocs apparaissent.

    *agents* — voir le docstring de :func:`entry_persona_context` : même
    inventaire, passé une fois par :func:`decide_activation` plutôt que
    recollecté ici (#662).
    """
    from grimoire.hosts.collect import delegation_mode
    from grimoire.hosts.emitters.claude_code import _dispatch_policy_section, _model_for, claude_models

    routable = [agent for agent in agents if not agent.entry_point]
    if not routable:
        return ""
    models = claude_models(project_root)
    roster = "\n".join(f"- `{agent.name}` → {_model_for(agent, models)}" for agent in routable)
    return (
        f"{_dispatch_policy_section(models, delegation_mode(project_root))}\nPersonas routables (`subagent_type` → modèle) :\n{roster}\n"
        "Ce modèle n'est que le défaut de la persona, appliqué si tu omets `model=` ; la classe "
        "de la sous-tâche déléguée prime : passe toujours `model=` selon la politique ci-dessus.\n"
    )


def _claimed_task_recall(project_root: Path, task_id: str) -> str:
    """The claim's recall — only for a task someone has actually claimed.

    A task resolved from the board or a bare ``GRIMOIRE_TASK_ID`` override may
    not carry a claim at all (``proposed``, ``ready``, or an operator naming a
    task nobody has taken yet); recalling siblings for those would be reading
    material for a task that has not started, not the reminder a claim earns.
    ``task.claim`` is set once by :meth:`TaskService.claim` and survives every
    later transition, so its presence is the one honest signal here.

    Pending notes are left out (:func:`build_task_recall`'s
    ``include_pending_directives=False``): they are about to be delivered,
    marked and acknowledged by :func:`_steering` in the same ``SessionStart``.
    Rendering them here too was the duplication GAO-hook-session-001 measured.
    Only already-delivered notes remain — they are the task's durable context.
    """
    try:
        from grimoire.missions.recall import build_task_recall
        from grimoire.missions.service import TaskService

        service = TaskService(project_root)
        if not service.has_ledger:
            return ""
        task = service.ledger.get_task(task_id)
        if task is None or task.claim is None:
            return ""
        # Appel direct à ``build_task_recall`` : ``TaskService.recall`` n'expose
        # pas ce drapeau (``service.py`` est sous cliquet de taille), et le
        # chemin ci-dessus a déjà vérifié le ledger et le claim.
        return build_task_recall(
            project_root,
            task_id,
            ledger_root=service.ledger_root,
            memory_manager=service.memory,
            include_pending_directives=False,
        ).text
    except Exception:
        return ""


def _providers_status_line(project_root: Path) -> str:
    """One-line summary of LLM provider availability, for session start (issue #329).

    Dispatching a sub-agent at the right cost tier (see the Claude Code
    "Politique de dispatch") only works if the orchestrator knows which
    provider is actually reachable *right now* — the registry says what a
    project is entitled to call, but a cooldown from a recent 429 can take
    the cheapest one out of rotation for the next few minutes. Nothing is
    added when the project has never run ``grimoire standard init``: a
    routing surface that does not exist cannot be summarised, and a blank
    line here would look like a probe that ran and found nothing rather than
    a surface that was never adopted.

    Best-effort like every other piece of this context: a registry that fails
    to parse degrades to no line at all, never to a crashed hook.
    """
    try:
        from grimoire.providers.registry import REGISTRY_FILE, read_registry
        from grimoire.providers.routing import choose
        from grimoire.providers.state import load_state

        if not (project_root / REGISTRY_FILE).is_file():
            return ""
        providers = read_registry(project_root)
        now = datetime.now(UTC)
        state = load_state(project_root)
        cooling = 0
        available = 0
        for provider in providers:
            entry = state.get(provider.id)
            is_cooling = entry is not None and entry.is_cooling_down(now=now)
            if is_cooling:
                cooling += 1
            elif provider.enabled:
                available += 1
        cheapest = choose(project_root, "cheap", now=now)
        cheap_id = cheapest.id if cheapest is not None else "aucun"
        return f"Fournisseurs : {available} disponibles, {cooling} refroidis, prochain cheap={cheap_id}"
    except Exception:
        return ""


def _proposals_status_line(project_root: Path) -> str:
    """One-line pointer to pending artifact proposals, for session start (issue #395).

    Pure disk read — :func:`grimoire.proposals.count_pending` never touches
    the trace ledger, so a session start never depends on it being writable,
    same guarantee as every other piece of this context. Silent at zero: an
    empty line every session for a project with nothing pending would be
    noise, not a signal, and a project that never ran the déclencheur (no
    ``_grimoire-output/proposals/`` at all) must read exactly like one that
    ran it and found nothing — never like a probe that failed.
    """
    try:
        from grimoire.proposals import count_pending

        pending = count_pending(project_root)
        if not pending:
            return ""
        return f"{pending} proposition(s) d'artefact en attente, voir le cockpit ou `grimoire proposals`"
    except Exception:
        return ""


def _decisions_line(project_root: Path) -> str:
    """One-line pointer to the decisions waiting for a human, for session start (K6, issue #771).

    A question the agent asked is a task parked as ``waiting(human)``: the next session on the
    project should learn that someone is still owed an answer, not discover it in the cockpit.
    Silent at zero, and silent when the ledger cannot be read — best-effort like every other line.
    """
    try:
        from grimoire.missions.decisions import decisions_summary

        summary = decisions_summary(project_root)
    except Exception:
        return ""
    if not summary["count"]:
        return ""
    return f"{summary['line']} — voir le cockpit ou `grimoire task decisions`"


def _pause_line(hook: HookInput, task_id: str) -> str:
    """The pause in force for this session at start (K11, plan §5.1): drain, hold, degraded hold or unreadable flag."""
    from grimoire.hosts.decisions.pause_brake import pause_context

    return pause_context(hook, task_id)


def _reset_temporal_session(hook: HookInput) -> None:
    """Drop the previous temporal-policy session state, if any (issue #429, point 3).

    A ``SessionStart`` is the one event guaranteed to fire before the first
    ``PreToolUse`` of a new session (and a host is expected to hand out a
    fresh ``session_id`` per session — see
    ``grimoire.policies.session_state.reset_session_state``'s own docstring
    for the one case that cannot paper over a reused id). Best-effort by
    construction: a failed reset never blocks a session start, and a hook
    with no ``session_id`` (a host that never sends one) has nothing to key
    a file on, so it is a silent no-op rather than a fabricated identifier.
    """
    if not hook.session_id:
        return
    try:
        from grimoire.policies.session_state import reset_session_state

        reset_session_state(hook.project_root, hook.session_id)
    except Exception:
        return


#: Le retard, en versions mineures, à partir duquel les protections de ce poste se disent trop vieilles.
OUTDATED_AFTER = 5


def _outdated_line(project_root: Path) -> str:
    """Ce Grimoire est bien plus ancien que celui qui a préparé le projet : le dire, au lieu de garder en silence.

    Un éditeur qui active un vieil environnement, un coéquipier qui n'a pas mis son outil à jour : les protections
    tournent, sans les corrections faites depuis. Le fichier lu vient du projet : on n'en croit qu'un numéro de version
    finale, écrit seul dans un vrai fichier (un lien vers ``/dev/zero`` ne se lit pas).
    """
    from grimoire import __version__
    from grimoire.core.command_line import join_command
    from grimoire.core.layout import kit_up_version_marker
    from grimoire.core.regular_file import open_regular

    try:
        with open_regular(kit_up_version_marker(project_root)) as handle:
            prepared_by = handle.read(32).decode("ascii").strip()
    except (OSError, ValueError):
        return ""
    mine, theirs = (re.match(r"([0-9]{1,4})\.([0-9]{1,4})\.[0-9]{1,4}", text) for text in (__version__, prepared_by))
    if mine is None or theirs is None or theirs[0] != prepared_by:
        return ""
    major, minor = int(theirs[1]) - int(mine[1]), int(theirs[2]) - int(mine[2])
    if major < 0 or (major == 0 and minor < OUTDATED_AFTER):
        return ""
    # Un autre Grimoire peut répondre à ce nom dans le terminal de la personne : on nomme celui qui sert ici.
    this_one = shutil.which("grimoire", path=str(Path(sys.executable).parent)) or "grimoire"
    return (
        f"[Grimoire] Les protections de cette session viennent de Grimoire {mine[0]}, bien plus ancien que celui qui a "
        f"préparé ce projet ({theirs[0]}) : il leur manque les corrections faites depuis. Leurs refus restent valables. "
        "Dis-le à la personne dans ta première réponse, sans rien lancer toi-même. Le remède, dans un terminal du projet, "
        f"puis en rouvrant la session : {join_command(this_one, 'update')}"
    )


_SHORT_ACTIVATION_CONTEXT = """[Grimoire — projet non gouverné]
Ce projet n'a pas adopté le standard agentique Grimoire (`_grimoire/standard/`
absent, incomplet, ou dépôt sans CI/tests) : `grimoire standard init` l'active
si besoin ; aucune enveloppe ni pack de preuve n'est exigé ici.
"""


def _is_governed(project_root: Path) -> bool:
    """Whether *project_root* has actually adopted the standard, not merely brushed it.

    The 2026-09-17 three-arm bench (diagnostic-surcout-kit-2026-09-17.md)
    measured what the campaign before it only implied: the full activation
    directive — task envelope, evidence pack, ``gate check --strict`` then
    ``verify .`` — was going out on *every* session, including ones on a
    project that never ran ``grimoire standard init``. ``verify`` then fails
    on artifacts nobody was ever told to create, and the session spends its
    turns chasing a compliance surface that does not exist. The 40/40
    campaign this directive was validated against always ran it on a
    governed project; nothing ever measured it against an unenrolled one,
    so nothing caught this until the bench did.

    "Adopted" means a real board or profile under ``STANDARD_DIR``, not just
    the directory: a project can carry a stray ``_grimoire/standard/`` (a
    half-finished init, a copied template) with nothing in it to act on. A
    task board is the strongest signal there is — a team that has one is
    working the standard, CI markers or not — so it settles the question by
    itself. A recorded profile with no board is weaker: it can be the one
    file ``grimoire standard init`` writes before a run is cancelled, or a
    template copied in wholesale. For that weaker signal only, the same
    playground heuristic ``grimoire init`` uses to suggest ``--lite`` (no CI
    marker, no non-empty test directory) breaks the tie: a minimal standard
    directory dropped into an exploration repo is not a team that adopted
    the protocol.
    """
    from grimoire.cli.cmd_init import _looks_like_a_playground
    from grimoire.core.agentic_standard import _read_manifest_profile
    from grimoire.core.standard_generation import STANDARD_DIR

    standard_dir = project_root / STANDARD_DIR
    if not standard_dir.is_dir():
        return False
    if (standard_dir / "task-board.yaml").is_file():
        return True
    if _read_manifest_profile(project_root) is None:
        return False
    return not _looks_like_a_playground(project_root)


def _scaffold_active_task(project_root: Path, task_id: str) -> dict[str, Any]:
    """Issue #582 lot G1 : les artefacts que le gate réclamera existent dès la première commande.

    Idempotent (:func:`grimoire.core.standard_task_scaffold.scaffold_task_artifacts`
    ne réécrit jamais un fichier présent) et silencieux : rien n'est ajouté au
    contexte de session, seul ``detail`` dit ce qui a été créé. Quand tout
    existe déjà — le cas de chaque session après la première — le coût se
    limite à six ``stat`` (voir ``missing_task_artifacts``), mesuré par
    ``test_session_start_scaffold_noop_stays_under_budget``. Best-effort comme
    le reste de ce contexte : une tâche inconnue du ledger (``bootstrap`` de
    repli sur un board qui ne le déclare pas) ou un disque en lecture seule
    dégradent en « rien scaffoldé », jamais en session cassée.
    """
    try:
        from grimoire.core.standard_task_scaffold import scaffold_task_artifacts

        result = scaffold_task_artifacts(project_root, task_id=task_id)
    except Exception as exc:
        return {"scaffolded": [], "scaffold_skipped": type(exc).__name__}
    return {"scaffolded": [path.as_posix() for path in result.written]}


def decide_activation(hook: HookInput) -> Decision:
    """Session start: hand the agent its persona, its claim's recall, then the directive.

    The directive was validated 40/40 by the 2026-07-09 campaign against 0/40
    without it — an unread standard is an inert standard. It stays last on
    purpose: it is the part measured, and the part closest to the user's first
    message. The persona goes first because identity frames the protocol, not
    the reverse; the recall sits between the two — it is about the work, not
    the identity, but it belongs before the standing directive all the same.

    The providers line (issue #329) comes last of all: it is operational
    status, not identity or protocol, and it is the one part of this context
    that can legitimately be empty (no registry) without that being a defect.
    The proposals line (issue #395) sits right next to it — same register,
    operational rather than protocol — and is silent just as often (no
    proposal ever crossed the repetition threshold).

    GAO-hook-session-001: on a worker session (``GRIMOIRE_TASK_ID`` set), both
    the providers and proposals lines are omitted — a worker cannot act on
    either, and on a 37-hook sample they were pure per-session noise. An
    interactive session with no task keeps them.

    It also resets the temporal-policy session state (issue #429, point 3):
    a new session starts with empty budgets, no cooldown history and no
    rule marked "already approved" — that is the whole point of scoping
    those to a session rather than to the project.

    Since the 2026-09-17 bench diagnostic (Grimoire-kit#551 #552), the full
    directive is built only for a project :func:`_is_governed` recognises —
    an unenrolled project gets the two-line notice instead. This is the
    single change the diagnostic asked for: everything else about this
    function's shape (order, best-effort lines, session reset) is unchanged.

    #655 adds one more, Claude-only, part:
    :func:`_claude_dispatch_context` — the "Politique de dispatch" plus the
    routable roster, gated on ``hook.host`` because this decision runs for
    every host and the content (``subagent_type``, Claude's own model ids)
    means nothing to any other one. It sits right after the persona: same
    register (how the main loop should act), read before anything about the
    current task.

    #662: :func:`entry_persona_context` and
    :func:`_claude_dispatch_context` both used to call ``collect_agents`` on
    their own — the same inventory, twice, at the same ``SessionStart``
    (~35 ms + ~16 ms measured on the Forge). Collected once here instead and
    handed to both; an unreadable inventory (``OSError``) degrades to an
    empty tuple, the same "no line" outcome either function already produced
    on its own failed collection.
    """
    _reset_temporal_session(hook)
    active = resolve_active_task(hook.project_root, session_id=hook.session_id, agent_id=hook.agent_id)
    task_id = active.task_id
    governed = _is_governed(hook.project_root)
    scaffold_detail = _scaffold_active_task(hook.project_root, task_id) if governed else {}
    # Issue #638 lot A : sous un profil qui refuse la clôture hors tâche, la
    # session apprend dès son premier souffle qu'aucune tâche n'est en cours
    # et comment en ouvrir une ; sinon, le claim actif apprend sa session.
    enrolment = ""
    link: dict[str, Any] = {}
    if governed:
        if active.is_fallback:
            profile = session_profile(hook)
            # Une source illisible se dit quel que soit le profil : ce n'est pas « aucune tâche ».
            if profile in BLOCKING_PROFILES or active.unreadable:
                enrolment = no_task_context(profile, active.candidates, active.expired, active.unreadable)
                # « Dire une fois » : le premier prompt ne redit pas ce que le démarrage vient de dire.
                from grimoire.policies.session_state import say_once

                say_once(hook.project_root, hook.session_id, PROMPT_TASK_KEY, enrolment)
        else:
            link = link_session(hook, active)
    directive = (
        activation_context_text(hook.project_root, task_id=task_id)
        if governed
        else _SHORT_ACTIVATION_CONTEXT
    )
    from grimoire.hosts.collect import collect_agents

    try:
        agents = collect_agents(hook.project_root)
    except OSError:
        agents = ()
    # Reprise : la capsule écrite au PreCompact ou par `grimoire host handoff`.
    # Sans capsule, rien ne change : aucune ligne n'est retirée ci-dessous.
    source = str(hook.raw.get("source") or "")
    resumed = source in ("compact", "resume")
    live_flow = resumed and bool(active_flow_lines(hook.project_root))
    resume_part = _resume_capsule(
        hook.project_root, task_id, source, session_id=hook.session_id, task_is_real=not active.is_fallback, live_flow=live_flow
    )
    # Issue #716 : une session ouverte dans un agent nommé (``claude --agent
    # <nom>``, clé ``agent``) l'a déjà pour identité — lui remettre en plus la
    # persona d'entrée et la politique de dispatch de la boucle principale,
    # c'est deux identités pour une session. La substitution par persona reste
    # pour les sessions démarrées sans ``--agent`` (``agent_type`` vide).
    # Sur `resume` d'un hôte qui restaure le transcript (Claude Code), la persona et la
    # politique de dispatch y sont déjà : les redonner serait payer ~900 tokens pour rien.
    # Tout autre hôte garde le préambule complet.
    transcript_restored = bool(resume_part) and source == "resume" and hook.host == HostId.CLAUDE_CODE_CLI.value
    if hook.agent_type or transcript_restored:
        persona, entry_name = "", ""
        dispatch_context = ""
    else:
        persona, entry_name = entry_persona_context(hook.project_root, agents)
        if entry_name:
            _record_agent_dispatch(hook.project_root, entry_name, task_id)
        dispatch_context = (
            _claude_dispatch_context(hook.project_root, agents) if hook.host == HostId.CLAUDE_CODE_CLI.value else ""
        )
    recall = _claimed_task_recall(hook.project_root, task_id)
    stigmergy_part = _stigmergy_context(hook.project_root)
    # W2-05 : après une compaction, la fenêtre repart de zéro ; le run de flow
    # en vol (run_id, nœud) n'est plus nulle part dans le contexte. Seule cette
    # source le réinjecte : une session neuve n'a rien à reprendre.
    flow_part = "\n".join(active_flow_lines(hook.project_root)) if resumed else ""
    steering, steering_detail = _steering(hook, task_id)
    # GAO-hook-session-001 : une session de worker (``GRIMOIRE_TASK_ID`` posé)
    # ne peut rien faire des fournisseurs disponibles ni des propositions
    # d'artefact en attente — c'est du pilotage de projet, pas son travail.
    # Une session interactive sans tâche les garde : c'est là qu'ils servent.
    worker_session = bool(os.environ.get(TASK_ENV, "").strip())
    providers_line = "" if worker_session else _providers_status_line(hook.project_root)
    proposals_line = "" if worker_session else _proposals_status_line(hook.project_root)
    decisions_line = _decisions_line(hook.project_root)
    pause_line = _pause_line(hook, task_id)
    # #667 : les fichiers d'instructions que l'hôte charge, classés par
    # provenance ; seule une paire (non reconnu, motif d'injection) parle.
    from grimoire.hosts.decisions.instruction_scan import session_scan_line

    instructions_line, scan_detail = session_scan_line(
        hook.project_root, hook.session_id, now_iso=datetime.now(UTC).isoformat()
    )
    context = "\n".join(
        part
        for part in (
            persona,
            dispatch_context,
            recall,
            stigmergy_part,
            resume_part,
            flow_part,
            enrolment,
            steering,
            directive,
            providers_line,
            proposals_line,
            decisions_line,
            pause_line,
            instructions_line,
            "" if resumed else _outdated_line(hook.project_root),
        )
        if part
    )
    return Decision(
        outcome=Outcome.ALLOW,
        context=context,
        detail={
            "task_id": task_id,
            "task_source": active.source,
            "entry_agent": entry_name,
            "session_agent": hook.agent_type,
            "recall_injected": bool(recall),
            "stigmergy_injected": bool(stigmergy_part),
            "flow_lines_injected": bool(flow_part),
            "resume_capsule_injected": bool(resume_part),
            "dispatch_context_injected": bool(dispatch_context),
            "governed": governed,
            **scaffold_detail,
            **link,
            **steering_detail,
            **scan_detail,
        },
    )


def _resume_capsule(
    project_root: Path, task_id: str, source: str, *, session_id: str, task_is_real: bool, live_flow: bool
) -> str:
    """La capsule de reprise de la tâche (voir :func:`read_resume_capsule` pour la règle), best-effort."""
    try:
        from grimoire.hosts.decisions.resume_capsule import read_resume_capsule

        return read_resume_capsule(
            project_root, task_id, source=source, session_id=session_id, task_is_real=task_is_real, live_flow=live_flow
        )
    except Exception:
        return ""


def _stigmergy_context(project_root: Path) -> str:
    """Issue #703 : the active stigmergic signals, when the feature is on.

    ``grimoire stigmergy install-hooks`` only writes Copilot-format hooks under
    ``.github/hooks/``; on Claude Code the ``SessionStart`` emitter is this
    decision, which injected nothing — the feature was "enabled" with no
    effect on that host. Gated on the ``stigmergy-hooks`` feature flag (the
    same toggle the Copilot hook honours), best-effort: a missing or
    unreadable board is simply no line.
    """
    try:
        from grimoire.tools.features import is_enabled

        if not is_enabled(project_root, "stigmergy-hooks"):
            return ""
        from grimoire.tools.stigmergy import sense_context

        return sense_context(project_root)
    except Exception:  # best-effort context, never blocks a session
        return ""


def _steering(hook: HookInput, task_id: str) -> tuple[str, dict[str, Any]]:
    """Issue #638 lot B : consignes non livrées et annulation, dites dès l'ouverture.

    Même helper que ``UserPromptSubmit`` (:mod:`.steering`) : une consigne
    posée entre deux sessions est lue à la première occasion, pas au premier
    prompt seulement. Best-effort, comme le rappel juste au-dessus.
    """
    try:
        from grimoire.hosts.decisions.steering import steering_context

        return steering_context(hook.project_root, task_id, hook.session_id)
    except Exception:
        return "", {}
