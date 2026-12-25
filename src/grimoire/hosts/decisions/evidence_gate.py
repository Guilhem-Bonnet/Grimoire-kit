"""``Stop``: refuse to end a governed task whose evidence gates are red."""

from __future__ import annotations

import os
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from grimoire.core.standard_checks.evidence_journal import record_guard_error
from grimoire.core.standard_state import active_profile_id, is_standard_enrolled, resolve_active_task
from grimoire.hosts.decisions._shared import Decision, HookInput, Outcome
from grimoire.hosts.decisions.enrolment import (
    BLOCKING_PROFILES,
    LEDGER_UNVERIFIABLE,
    NO_ACTIVE_TASK,
    TASK_UNPARKED,
    acknowledge_mutations,
    acknowledged_mutation_count,
    ambiguity_text,
    expired_text,
    no_task_blocked_at,
    no_task_stop_reason,
    parked_task_of_session,
    reblock_after,
    record_no_task_block,
    record_unattached_work,
    session_mutation_count,
    stop_scope,
    unreadable_text,
)
from grimoire.hosts.decisions.gate_summary import _gate_summary
from grimoire.hosts.decisions.profile_floor import session_profile
from grimoire.policies.session_state import say_once

#: Board states that owe no evidence artifact yet. A task parked here passes
#: every gate by construction — see ``check_evidence_gates``.
_STATES_WITHOUT_EVIDENCE = {"proposed", "", None}

#: Profiles whose ``Stop`` hook refuses a closure — red gates, unevaluable
#: gates and work outside any task alike. Defined once in
#: :mod:`grimoire.hosts.decisions.enrolment` so the three paths cannot drift.
_BLOCKING_PROFILES = BLOCKING_PROFILES


def decide_evidence_gate(hook: HookInput) -> Decision:
    """Stop: refuse to end a governed task whose evidence gates are red.

    The kit's own directive says a closure without green gates is an unfinished
    task. Said in a prompt, that is a suggestion; said here, it is the rule —
    this is the only decision in the package that can make a host refuse.

    W2-08 : une panne imprévue de la garde elle-même (lecture du profil, de la
    tâche active, de la portée du ``Stop``…) ne devient jamais un ``ALLOW`` :
    voir :func:`_stop_guard_crashed`.

    W2-06 : un refus sur une tâche est levé, une fois, par un contournement
    tapé par l'humain dans la session qui tient la tâche
    (:mod:`.gate_override`), journalisé avant d'être appliqué.
    """
    return _guarded_stop(hook)


def _guarded_stop(hook: HookInput) -> Decision:
    """:func:`_decide_stop` puis la levée W2-06, sous le filet W2-08 : une panne devient un refus tracé, jamais un ALLOW."""
    from grimoire.hosts.decisions.gate_override import apply_override

    try:
        return apply_override(hook, _decide_stop(hook))
    except Exception as exc:
        return _stop_guard_crashed(hook, exc)


def _crash_profile(project_root: Path) -> str:
    """Le profil à appliquer à une garde en panne ; ``governed`` si un standard est posé mais illisible.

    Même règle que la garde d'autorité (:func:`grimoire.hosts.decisions.tool_policy._authority_guard`) :
    un profil qu'on ne peut pas lire ne relâche pas le refus. Un projet sans dossier de standard
    n'a rien à refuser (``""``).
    """
    try:
        return active_profile_id(project_root)
    except Exception:
        try:
            return "governed" if (project_root / "_grimoire" / "standard").is_dir() else ""
        except Exception:
            return "governed"


def _stop_guard_crashed(hook: HookInput, exc: Exception) -> Decision:
    """W2-08 : le ``Stop`` a planté hors des gates — tracé, puis refusé là où le profil le promet.

    Avant, l'exception remontait à :func:`grimoire.hosts.decisions.run_decision`, qui rend
    ``ALLOW`` sur tout événement autre que ``PreToolUse`` : sur ``Stop`` aucun hôte ne lit
    le contexte, donc une lecture de profil ou de tâche en panne clôturait en silence une
    tâche gouvernée aux gates rouges. Un profil bloquant refuse maintenant, avec la cause ;
    les autres sont prévenus. Le ``Stop`` continué passe toujours (``stop_active`` est testé
    avant tout) : la panne coûte un tour, jamais la session.
    """
    cause = f"{type(exc).__name__}: {exc}"
    profile = _crash_profile(hook.project_root)
    record_guard_error(hook.project_root, "bootstrap", "evidence_gate", type(exc).__name__, str(exc))
    detail = {"error": cause, "profile": profile, "ok": False, "guard_error": "evidence_gate"}
    if profile in _BLOCKING_PROFILES:
        return Decision(
            outcome=Outcome.BLOCK,
            reason=(
                f"[Grimoire] Garde de clôture en erreur (profil {profile}) — {cause}\n"
                "Elle n'a pas pu juger la tâche : ce n'est pas un vert. Cette panne est tracée "
                "(guard.error). Corrige la cause ; si la tâche doit rester ouverte, dis-le "
                "explicitement à l'utilisateur au lieu de conclure. Le Stop suivant passe."
            ),
            detail=detail,
        )
    if not profile:
        return Decision(detail={**detail, "skipped": "project_not_enrolled"})
    return Decision(
        context=f"[Grimoire] Garde de clôture en erreur (profil {profile}, non bloquant) : {cause}",
        detail=detail,
    )


def _decide_stop(hook: HookInput) -> Decision:
    """The body of :func:`decide_evidence_gate`, split out so one ``try`` covers every unforeseen failure."""
    if hook.stop_active:
        # The host is already re-running us after a previous block. Blocking
        # again without limit is how a session becomes unexitable : W2-02 keeps
        # the refusal only while the progress signature changes, under a cap.
        return _continued_stop(hook)
    if not is_standard_enrolled(hook.project_root):
        return Decision(detail={"skipped": "project_not_enrolled"})

    active = stop_scope(hook, resolve_active_task(hook.project_root, session_id=hook.session_id, agent_id=hook.agent_id))
    task_id = active.task_id
    profile = session_profile(hook)
    if active.is_fallback:
        parked = _parked_task(hook, profile)
        if parked is not None:
            return parked
        no_task = _no_task_closure(hook, profile, active.candidates, active.expired, active.unreadable)
        if no_task is not None:
            return no_task
        if active.source == "unreadable":
            # Tri R38/R39 : un ledger ou un board corrompu n'est pas « aucune tâche », et la tâche
            # fantôme `bootstrap` n'est pas jugée. Même règle qu'un gate non évaluable
            # (`_unevaluable_gate`) : les profils bloquants refusent une fois (`stop_active` laisse
            # passer le second Stop), les autres sont prévenus.
            reason = (
                f"[Grimoire] Tâche {task_id} : gates de preuve non évaluables (profil {profile}). "
                f"{unreadable_text(active.unreadable)}"
            )
            detail = {"task_id": task_id, "task_source": active.source, "unreadable": list(active.unreadable)}
            # Une session qui a écrit sans tâche est déjà refusée plus haut (_no_task_closure). Ici elle n'a
            # rien écrit : un ledger durablement corrompu ne bloque pas chaque session à vide, il le dit.
            # Le board illisible garde son refus d'origine (gates non évaluables), une fois.
            if profile in _BLOCKING_PROFILES and (
                any(item.startswith("board") for item in active.unreadable)
                or (_designated_ledger_lost(active.unreadable) and _session_held_a_lease(hook))
            ):
                # #1259 : un ledger désigné par le marqueur d'un worktree mais invérifiable, alors que la session
                # a tenu un bail (epoch noté à son journal), cache peut-être une tâche encore tenue : même refus
                # unique qu'un board illisible, jamais le silence d'un « aucune tâche ».
                return Decision(outcome=Outcome.BLOCK, reason=reason, detail=detail)
            return Decision(context=reason, detail=detail)
        if active.source == "ambiguous":
            # Issue #692 : rien n'a été écrit, la session n'est pas bloquée —
            # mais juger la tâche fantôme `bootstrap` (« encore en état
            # proposed ») dirait faux. Même résolution et même message que
            # UserPromptSubmit : les claims concurrents et `task attach`.
            return Decision(
                context=f"[Grimoire] {ambiguity_text(active.candidates)}",
                detail={"task_id": task_id, "task_source": active.source, "candidates": list(active.candidates)},
            )
        if active.expired:
            # Issue #710 : même logique que #692 — rien d'écrit, pas de blocage,
            # mais dire « claim expiré » plutôt que juger la tâche fantôme.
            return Decision(
                context=f"[Grimoire] {expired_text(active.expired)}",
                detail={"task_id": task_id, "task_source": active.source, "expired": list(active.expired)},
            )
    try:
        ok, summary, detail = _gate_summary(hook.project_root, task_id)
    except Exception as exc:
        return _unevaluable_gate(task_id, profile, exc)

    if ok:
        unparked = _unparked_task(hook, active, profile, detail)
        if unparked is not None and detail.get("state") != "archived":
            return unparked
        if detail.get("state") == "archived":
            # Issue #638 lot B : une tâche annulée depuis le cockpit (ou
            # archivée) n'a plus de gate à réclamer — dit en clair plutôt
            # qu'un vert muet qui ressemblerait à une preuve acceptée.
            return Decision(
                context=f"[Grimoire] Tâche {task_id} annulée ou archivée : aucun gate de preuve n'est réclamé.",
                detail=detail,
            )
        if detail.get("state") in _STATES_WITHOUT_EVIDENCE:
            # Green because nothing is owed yet, not because the work is proven.
            # Saying so is the difference between a guardrail and a placebo —
            # once per session and state (« dire une fois »), not at every Stop.
            if not say_once(hook.project_root, hook.session_id, f"stop.no_evidence:{task_id}", str(detail.get("state"))):
                return Decision(detail={**detail, "reminder": "already_said"})
            return Decision(
                context=(
                    f"[Grimoire] Tâche {task_id} encore en état « {detail.get('state') or 'non défini'} » : "
                    "aucun artefact de preuve n'est exigé à ce stade, donc le gate ne protège rien. "
                    "Passe la tâche à `in_progress` dans _grimoire/standard/task-board.yaml pour "
                    "que la preuve devienne opposable."
                ),
                detail=detail,
            )
        return _with_done_gate(Decision(detail=detail), hook, task_id, profile)
    if profile not in _BLOCKING_PROFILES:
        return _with_done_gate(
            Decision(
                context=(
                    f"[Grimoire] Gates de preuve rouges pour {task_id} (profil {profile}, non bloquant) :\n{summary}"
                ),
                detail=detail,
            ),
            hook,
            task_id,
            profile,
        )
    reason = (
        f"[Grimoire] Tâche {task_id} non terminée : les gates de preuve sont rouges (profil {profile}).\n"
        f"{summary}\n"
        f"Complète _grimoire-output/evidence/{task_id}/ puis relance "
        f"`grimoire standard gate check --task-id {task_id} --strict`. "
        "Si la tâche doit rester ouverte, dis-le explicitement à l'utilisateur au lieu de conclure."
        f"{_override_hint(hook, task_id)}"
    )
    _open_stop_chain(hook, task_id, summary, detail)
    return _with_done_gate(Decision(outcome=Outcome.BLOCK, reason=reason, detail=detail), hook, task_id, profile)


def _parked_task(hook: HookInput, profile: str) -> Decision | None:
    """La tâche de la session n'est plus tenue mais garée ou rendue — la session peut s'arrêter, et le dit.

    K6 : une session qui vient de poser sa question (``task ask``) ou son attente (``task wait``) était
    refusée au ``Stop`` en profil gouverné comme un travail hors tâche. D-12 : de même pour une tâche
    rendue pour vérification — le geste que le refus de ``Stop`` demande lui-même —, bloquée, échouée,
    annulée ou fermée. Rendue, elle reste jugée sur ses gates de preuve : rouges, le refus la nomme.
    """
    task = parked_task_of_session(hook)
    if task is None:
        return None
    state = task.status.value
    info: dict[str, Any] = {"task_id": task.id, "task_state": state, "parked": True}
    if state == "waiting":
        reason = task.waiting.reason if task.waiting is not None else "?"
        return Decision(
            context=(
                f"[Grimoire] Tâche {task.id} garée en attente ({reason}) : la session peut s'arrêter ; "
                "elle reprendra avec `grimoire task resume` ou par un nouveau claim une fois l'attente levée."
            ),
            detail={**info, "waiting_reason": reason},
        )
    if state != "needs_verification":
        return Decision(context=f"[Grimoire] Tâche {task.id} {state} : la session l'a lâchée, elle peut s'arrêter.", detail=info)
    try:
        ok, summary, detail = _gate_summary(hook.project_root, task.id)
    except Exception as exc:
        return _unevaluable_gate(task.id, profile, exc)
    info = {**detail, **info}
    if ok:
        return Decision(
            context=f"[Grimoire] Tâche {task.id} rendue pour vérification, gates de preuve verts : la session peut s'arrêter.",
            detail=info,
        )
    reason = (
        f"[Grimoire] Tâche {task.id} rendue pour vérification, mais ses gates de preuve sont rouges (profil {profile}).\n"
        f"{summary}\n"
        f"Complète _grimoire-output/evidence/{task.id}/ puis relance "
        f"`grimoire standard gate check --task-id {task.id} --strict`."
    )
    if profile in _BLOCKING_PROFILES:
        return Decision(outcome=Outcome.BLOCK, reason=reason, detail=info)
    return Decision(context=reason, detail=info)


def _unparked_task(hook: HookInput, active: Any, profile: str, detail: dict[str, Any]) -> Decision | None:
    """§5.1 : une tâche rattachée à la session n'est quittée que fermée ou garée avec une raison.

    Les gates de preuve sont verts, mais le ledger tient encore la tâche (``claimed`` ou
    ``running``) : ni rendue pour vérification, ni bloquée, ni échouée, ni annulée. Un profil
    bloquant refuse la clôture en nommant les gestes qui la garent ; les autres le disent.
    « Garée » : ``needs_verification``/``blocked``/``failed``/``cancelled``, ou ``waiting`` (K6,
    :func:`_parked_task`). ``stop_hook_active`` passe avant ce contrôle : le second ``Stop`` sort toujours.
    """
    if active.source not in ("session_claim", "env", "ledger_claim"):
        return None
    from grimoire.core.standard_state import ledger_location

    location = ledger_location(hook.project_root)  # #1259 : le ledger du projet d'origine dans un worktree de tâche
    if location.root is None:
        return _unverifiable_hold(active.task_id, location.problem, profile, detail)
    try:
        from grimoire.missions.ledger import MissionLedger
        from grimoire.missions.schemas import TaskState

        events = location.root / "events.jsonl"
        task = MissionLedger(events.parent).get_task(active.task_id) if events.is_file() else None
    except Exception:
        return None
    if task is None or task.status not in (TaskState.CLAIMED, TaskState.RUNNING):
        return None
    # D-12 : `claimed → needs_verification` est une transition refusée par le ledger ; le geste passe par `running`.
    hand_over = (
        f"`grimoire task move {task.id} --to running` puis `--to needs_verification`"
        if task.status is TaskState.CLAIMED
        else f"`grimoire task move {task.id} --to needs_verification`"
    )
    message = (
        f"[Grimoire] Tâche {task.id} encore {task.status.value} : cette session la tient toujours, "
        "sans l'avoir fermée ni rendue.\n"
        "Avant de conclure, choisis ce qui est vrai :\n"
        f"- travail fini, preuve remise : {hand_over}\n"
        f"- bloquée : `grimoire task block {task.id} --reason ...`\n"
        f"- une décision attend la personne : `grimoire task ask {task.id} \"...\"`\n"
        f"- attente (CI, quota, pause) : `grimoire task wait {task.id} --reason ci|quota|paused`\n"
        f"- abandon : `grimoire task cancel {task.id} --reason ...`\n"
        "Si elle doit rester en cours, dis-le explicitement à l'utilisateur au lieu de conclure."
    )
    info = {**detail, "blocked_on": TASK_UNPARKED, "task_id": task.id, "task_state": task.status.value}
    if profile in _BLOCKING_PROFILES:
        return Decision(outcome=Outcome.BLOCK, reason=message + _override_hint(hook, task.id), detail=info)
    return Decision(context=message, detail=info)


def _override_hint(hook: HookInput, task_id: str) -> str:
    """La dérogation n'est reçue que de la session qui tient la tâche : la citer ailleurs mènerait à un refus."""
    from grimoire.hosts.decisions.gate_override import _held_claim
    from grimoire.hosts.decisions.human_turns import UNATTENDED_ENV

    claim = _held_claim(hook.project_root, task_id)
    if claim is None or not hook.session_id.strip() or claim.session_id != hook.session_id or os.environ.get(UNATTENDED_ENV) == "1":
        return ""
    return (
        "\nPour passer outre, seule la personne peut le décider, en tapant ce message seul : "
        f"Override Gate {task_id}: <raison>"
    )


def _unverifiable_hold(task_id: str, problem: str, profile: str, detail: dict[str, Any]) -> Decision:
    """#1259 : la tâche nommée est peut-être encore tenue, mais son ledger est invérifiable — refus unique, jamais le silence."""
    message = (
        f"[Grimoire] Tâche {task_id} : impossible de vérifier qu'elle est fermée ou garée — {problem}.\n"
        "Recrée le worktree (`grimoire task worktree`) ou travaille depuis le projet d'origine, puis rends la tâche ; "
        "si elle doit rester en cours, dis-le explicitement à l'utilisateur au lieu de conclure."
    )
    info = {**detail, "blocked_on": LEDGER_UNVERIFIABLE, "task_id": task_id, "ledger_problem": problem}
    if profile in _BLOCKING_PROFILES:
        return Decision(outcome=Outcome.BLOCK, reason=message, detail=info)
    return Decision(context=message, detail=info)


def _designated_ledger_lost(unreadable: tuple[str, ...]) -> bool:
    from grimoire.core.standard_state import DESIGNATED_LEDGER_PROBLEM

    return any(item.startswith(DESIGNATED_LEDGER_PROBLEM) for item in unreadable)


def _session_held_a_lease(hook: HookInput) -> bool:
    """Le journal de la session note un epoch : elle a réclamé une tâche (#1259). Illisible : ``False``."""
    if not hook.session_id:
        return False
    try:
        from grimoire.policies.session_state import load_session_state

        return load_session_state(hook.project_root, hook.session_id, now_iso="").lease_epoch > 0
    except Exception:
        return False


def _signature_of(hook: HookInput, task_id: str, summary: str, detail: dict[str, Any]) -> str:
    from grimoire.hosts.decisions.done_gate import stop_signature

    return stop_signature(hook.project_root, task_id, summary, [str(m) for m in detail.get("missing") or []])


def _open_stop_chain(hook: HookInput, task_id: str, summary: str, detail: dict[str, Any]) -> None:
    """W2-02 : un premier refus ouvre la chaîne que les ``Stop`` continués jugeront. Best-effort."""
    from grimoire.hosts.decisions.done_gate import record_stop_block

    try:
        if not record_stop_block(hook.project_root, task_id, _signature_of(hook, task_id, summary, detail)):
            # W2-02-S2 : la chaîne n'existe pas sur disque, le Stop continué sortira par ``no_chain`` — dit, pas tu.
            record_guard_error(
                hook.project_root, task_id, "done_gate.stop_chain", "OSError", "chaîne du Stop non inscriptible"
            )
    except Exception as exc:
        record_guard_error(hook.project_root, task_id, "done_gate.stop_chain", type(exc).__name__, str(exc))


def _continued_stop(hook: HookInput) -> Decision:
    """W2-02 : ``Stop`` rejoué par l'hôte après un refus — maintenu tant que la session progresse.

    Tout ce qui n'est pas « gates rouges en profil bloquant avec une chaîne de
    refus connue » sort comme avant (``stop_hook_already_active``). Sinon la
    signature de progrès décide : changée et sous le plafond du profil, le refus
    est maintenu ; identique ou plafond atteint, la session sort et
    ``stop.released`` est tracé (journal de garde de la tâche).

    Shadow d'abord (W2-02-S3) : tant que le gate « fini » n'est pas armé (même
    interrupteur : ``GRIMOIRE_DONE_GATE=enforce``, ``options.done_gate: enforce`` ou la
    date d'armement, ``resolve_done_gate_mode``), le refus maintenu n'est pas émis : il est calculé, compté et tracé
    (``stop.would_block``), la session sort comme avant.
    """
    skipped = Decision(detail={"skipped": "stop_hook_already_active"})
    try:
        if not is_standard_enrolled(hook.project_root):
            return skipped
        active = resolve_active_task(hook.project_root, session_id=hook.session_id, agent_id=hook.agent_id)
        profile = session_profile(hook)
        if active.is_fallback or profile not in _BLOCKING_PROFILES:
            return skipped
        task_id = active.task_id
        ok, summary, detail = _gate_summary(hook.project_root, task_id)
        if ok:
            return skipped
        from grimoire.hosts.decisions.done_gate import record_stop_would_block, resolve_done_gate_mode, stop_step

        signature = _signature_of(hook, task_id, summary, detail)
        now_iso = datetime.now(UTC).isoformat()
        step = stop_step(hook.project_root, task_id, profile, signature, summary, now_iso)
        shadow = not step.release and not resolve_done_gate_mode(hook.project_root, task_id, profile, now_iso).enforce
        if shadow:
            record_stop_would_block(hook.project_root, task_id, profile, step, signature, summary, now_iso)
    except Exception as exc:
        # Un échec ici ne doit jamais rendre la session inquittable : elle sort, et c'est tracé.
        record_guard_error(hook.project_root, "bootstrap", "done_gate.stop_signature", type(exc).__name__, str(exc))
        return skipped
    detail = {**detail, "stop_signature": {"release": step.release, "reason": step.reason, "blocks": step.count, "cap": step.cap}}
    if step.release:
        return Decision(detail={**detail, "skipped": "stop_hook_already_active"})
    if shadow:
        detail["stop_signature"]["shadow"] = True
        return Decision(detail={**detail, "skipped": "stop_hook_already_active"})
    reason = (
        f"[Grimoire] Tâche {task_id} non terminée : les gates de preuve sont encore rouges (profil {profile}), "
        f"mais la session a progressé depuis le refus précédent (refus {step.count}/{step.cap}).\n"
        f"{summary}\n"
        f"Complète _grimoire-output/evidence/{task_id}/ puis relance "
        f"`grimoire standard gate check --task-id {task_id} --strict`. "
        "Si la tâche doit rester ouverte, dis-le explicitement à l'utilisateur au lieu de conclure."
        f"{_override_hint(hook, task_id)}"
    )
    return Decision(outcome=Outcome.BLOCK, reason=reason, detail=detail)


def _with_done_gate(decision: Decision, hook: HookInput, task_id: str, profile: str) -> Decision:
    """Attach the issue #644 "done" gate verdict, and escalate to ``BLOCK`` only if enforced.

    Called only on the two paths above where the task's board state owes
    evidence at all (:data:`_STATES_WITHOUT_EVIDENCE` and ``archived`` return
    before reaching here) — the same condition the issue asks this path to
    share with the existing gate. Never called on the ``stop_active``,
    unenrolled, unevaluable-gate or no-task-closure early returns: those
    already decide the turn on their own, and a project whose board could not
    even be read has nothing reliable to say about mutation order either.

    Best-effort in the same sense as the rest of this package: a crash inside
    :func:`grimoire.hosts.decisions.done_gate.evaluate_done_gate` must not
    turn an otherwise-fine ``Stop`` into a broken hook, so it is caught here
    and traced as a ``guard.error`` (W1-06). It is never reported as a stale
    verdict (no mutation was observed to be stale), but it is not a silent
    ``ALLOW`` either: see :func:`_done_gate_unevaluable`.
    """
    from grimoire.hosts.decisions.done_gate import evaluate_done_gate

    try:
        verdict = evaluate_done_gate(hook, task_id, profile)
    except Exception as exc:
        return _done_gate_unevaluable(decision, hook, task_id, profile, exc)
    detail = {**decision.detail, "done_gate": verdict.to_dict()}
    if not verdict.stale:
        return replace(decision, detail=detail)
    _record_done_gate_hold(hook, task_id, verdict.to_dict())
    if verdict.blocked and decision.outcome is not Outcome.BLOCK:
        reason = (
            f"[Grimoire] Tâche {task_id} : une mutation est postérieure au dernier check vert (profil {profile}).\n"
            f"Relance `{verdict.command_hint}` ; si c'est vert, conclus. Sinon, dis-le explicitement à "
            "l'utilisateur au lieu de conclure."
        )
        if verdict.mode_source.endswith("_dated"):
            reason += f"\n(Gate « fini » armé depuis le {verdict.armed_from} ; au plus 3 refus par session.)"
        return replace(decision, outcome=Outcome.BLOCK, reason=reason, detail=detail)
    if profile in _BLOCKING_PROFILES and decision.outcome is not Outcome.BLOCK:
        # « Dire une fois » : l'avertissement shadow n'est redit que pour une nouvelle mutation.
        mutation_key = verdict.last_mutation_ts or "?"
        if not say_once(hook.project_root, hook.session_id, f"stop.done_gate_shadow:{task_id}", mutation_key):
            return replace(decision, detail={**detail, "reminder": "already_said"})
        warning = (
            f"[Grimoire] Avertissement (gate « fini », shadow) : une mutation pour {task_id} est postérieure "
            f"au dernier check vert. Relance `{verdict.command_hint}` avant de conclure."
        )
        if verdict.mode_source == "default" and verdict.armed_from:
            warning += f" Le gate sera armé le {verdict.armed_from}."
        context = f"{decision.context}\n{warning}" if decision.context else warning
        return replace(decision, context=context, detail=detail)
    return replace(decision, detail=detail)


def _done_gate_unevaluable(decision: Decision, hook: HookInput, task_id: str, profile: str, exc: Exception) -> Decision:
    """W1-06: le gate « fini » a planté — tracé, puis fail-closed là où le profil le promet.

    Même règle que pour une mutation périmée (pas de verdict ``stale``
    inventé, pas de ``policy.hold``) : un refus seulement dans un profil
    bloquant avec l'opt-in ``enforce``, via le refroidissement et le plafond de
    session ; sinon un avertissement, jamais un ``BLOCK``.
    """
    from grimoire.hosts.decisions.done_gate import (
        DoneGateVerdict,
        caps_state_relpath,
        resolve_done_gate_block,
        resolve_done_gate_block_after_crash,
    )

    cause = f"{type(exc).__name__}: {exc}"
    record_guard_error(hook.project_root, task_id, "done_gate", type(exc).__name__, str(exc))
    now_iso = datetime.now(UTC).isoformat()
    remedy = ""
    try:
        enforce, blocked, capped = resolve_done_gate_block(
            hook.project_root, task_id, hook.session_id, profile, now_iso
        )
    except Exception as resolution_exc:
        # Pas de silence (W1-06) : la panne de la résolution est tracée, et l'opt-in
        # ``enforce`` n'est pas réécrit à False — fail-closed en profil bloquant.
        record_guard_error(
            hook.project_root, task_id, "done_gate.resolution", type(resolution_exc).__name__, str(resolution_exc)
        )
        enforce, blocked, capped = resolve_done_gate_block_after_crash(
            hook.project_root, task_id, profile, hook.session_id
        )
        remedy = (
            f"\nL'état de refroidissement et de plafond {caps_state_relpath(task_id).as_posix()} est illisible "
            f"({type(resolution_exc).__name__}) : supprime ce fichier pour le réarmer."
        )
    verdict = DoneGateVerdict(
        stale=False,
        reason=f"error:{type(exc).__name__}",
        enforce=enforce,
        blocked=blocked,
        capped=capped,
        mode="enforce" if enforce else "shadow",
        mode_source="after_error",
    )
    detail = {**decision.detail, "done_gate": verdict.to_dict()}
    if blocked and decision.outcome is not Outcome.BLOCK:
        reason = (
            f"[Grimoire] Tâche {task_id} : gate « fini » non évaluable (profil {profile}) — {cause}{remedy}\n"
            f"Cette panne est tracée (guard.error, visible via `grimoire standard verify --task-id {task_id}`). "
            "Si la tâche doit rester ouverte, dis-le explicitement à l'utilisateur au lieu de conclure."
        )
        return replace(decision, outcome=Outcome.BLOCK, reason=reason, detail=detail)
    warning = (
        f"[Grimoire] Avertissement : gate « fini » non évaluable pour {task_id} (profil {profile}) — {cause}{remedy}"
    )
    context = f"{decision.context}\n{warning}" if decision.context else warning
    return replace(decision, context=context, detail=detail)


def _record_done_gate_hold(hook: HookInput, task_id: str, done_gate: dict[str, Any] | None = None) -> None:
    """Calibration (Refs #644): journal a stale ``done_gate`` verdict as a ``policy.hold``.

    Written whenever :func:`~grimoire.hosts.decisions.done_gate.
    evaluate_done_gate` reports ``stale`` — shadow (unenforced) sessions
    included: that is exactly the data the party-mode design needs before
    deciding whether ``GRIMOIRE_DONE_GATE=enforce`` is safe to widen. The
    fingerprint/target key are keyed on the task, not on a command or path
    — the "action" a done-gate hold is about is "close this task", not any
    one tool call. The verdict's mode (``done_gate_mode:``, ``done_gate_source:``,
    ``done_gate_armed_from:``) rides on the hold itself (W2-09-S1-01) : the release in
    shadow is measured by these holds, which must tell a shadow hold from an armed one.
    Best-effort, same contract as
    :mod:`.tool_policy`'s own ``_record_hold``.
    """
    try:
        from grimoire.hosts.decisions.calibration import action_fingerprint, record_policy_hold, target_key
        from grimoire.hosts.decisions.done_gate import done_gate_mode_tags

        record_policy_hold(
            hook.project_root,
            session_id=hook.session_id,
            task_id=task_id,
            hook_id="grimoire.evidence-gate",
            reason="done_gate:stale",
            fingerprint=action_fingerprint("done_gate", task_id),
            target=target_key("done_gate", task_id),
            extra_tags=done_gate_mode_tags(done_gate),
        )
    except Exception:  # noqa: S110 — observabilité : jamais au prix de la décision elle-même
        pass


def _unevaluable_gate(task_id: str, profile: str, exc: Exception) -> Decision:
    """A gate that cannot be evaluated is not a green gate.

    It used to render ``ALLOW`` with an explanatory context — and on ``Stop``
    no host reads that context, so an unreadable task board closed a governed
    task in silence, exactly where the profile promises a refusal. The rule is
    now the same as for red gates: the profiles that block, block, with the
    cause in the reason; the others are told. ``stop_active`` still guarantees
    the second ``Stop`` goes through, so a broken board costs one turn, never
    the session.
    """
    cause = f"{type(exc).__name__}: {exc}"
    detail = {"task_id": task_id, "profile": profile, "error": cause, "ok": False}
    remedy = (
        f"Répare _grimoire/standard/task-board.yaml (ou l'artefact nommé ci-dessus) puis relance "
        f"`grimoire standard gate check --task-id {task_id} --strict`."
    )
    if profile in _BLOCKING_PROFILES:
        return Decision(
            outcome=Outcome.BLOCK,
            reason=(
                f"[Grimoire] Tâche {task_id} : gates de preuve non évaluables (profil {profile}) — {cause}\n"
                f"{remedy} Si la tâche doit rester ouverte, dis-le explicitement à l'utilisateur au lieu de conclure."
            ),
            detail=detail,
        )
    return Decision(
        context=f"[Grimoire] Gates de preuve non évaluables pour {task_id} (profil {profile}, non bloquant) : {cause}\n{remedy}",
        detail=detail,
    )


def _no_task_closure(
    hook: HookInput,
    profile: str,
    candidates: tuple[str, ...] = (),
    expired: tuple[str, ...] = (),
    unreadable: tuple[str, ...] = (),
) -> Decision | None:
    """Issue #638 lot A: a session that wrote without a task is not a finished task.

    ``bootstrap`` is a fallback, not a task: nothing in the Mission Ledger
    will ever show this work. The session journal (``session-<id>.json``,
    written by ``PostToolUse``) says whether the session wrote anything at
    all — a session that only read or answered owes nothing and is never
    blocked, which is also what happens when the host sends no ``session_id``
    (no journal, count ``0``). The profiles that block, block, with the
    remedy in the reason; the others are told, in the one field a host shows
    on ``Stop`` (``systemMessage``, see :func:`grimoire.hosts.runtime.render`).
    ``stop_active`` is checked by the caller, so the second ``Stop`` always
    goes through. Returns ``None`` when there is nothing to say.
    """
    mutations = session_mutation_count(hook)
    acknowledged = acknowledged_mutation_count(hook)
    blocked_at = no_task_blocked_at(hook)
    if acknowledged > mutations or blocked_at > mutations:
        # Le journal dit avoir acquitté plus d'écritures qu'il n'en compte : il a été réécrit
        # (il est modifiable par l'agent). Un marqueur incohérent ne vaut rien : refus complet.
        acknowledged = blocked_at = 0
    if mutations <= 0 or mutations <= acknowledged:
        return None  # rien écrit, ou rappel déjà rendu pour ces écritures (issue #1126)
    detail = {"task_id": "bootstrap", "profile": profile, "blocked_on": NO_ACTIVE_TASK, "mutations": mutations}
    detail["unattached_work"] = record_unattached_work(hook, mutations)
    threshold = reblock_after(hook)
    if blocked_at > 0 and mutations - blocked_at < threshold:
        # Le refus complet, remède compris, a été rendu il y a moins de *threshold* écritures : le
        # redire à l'identique coûte un tour sans rien apprendre de neuf. Signalé en une ligne ;
        # au-delà du seuil, le refus complet revient (le gate n'est pas désarmé).
        acknowledge_mutations(hook, mutations)
        detail |= {"repeat": True, "reblock_after": threshold, "since_block": mutations - blocked_at}
        return Decision(
            context=(
                f"[Grimoire] Toujours hors tâche (profil {profile}) : {mutations - blocked_at} écriture(s) "
                f"depuis le refus précédent ({mutations} au total) ; le refus revient à {threshold}. "
                "Enrôle le chantier, ou dis explicitement à l'utilisateur qu'il reste hors ledger."
            ),
            detail=detail,
        )
    reason = no_task_stop_reason(profile, mutations, candidates, expired, unreadable)
    record_no_task_block(hook, mutations)
    if profile in _BLOCKING_PROFILES:
        return Decision(outcome=Outcome.BLOCK, reason=reason, detail=detail)
    return Decision(context=reason, detail=detail)
