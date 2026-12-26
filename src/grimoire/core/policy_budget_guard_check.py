"""``doctor``'s policy-budget guard.

Defect 5 of the 2026-09-12 session-budget incident (issue #463): a
`per_session` rule with no `tool_pattern` (so ``"*"``, every tool) and
`verdict_on_match: block` can end up refusing every tool in the session, hard-
coded repair exemptions aside (see :mod:`grimoire.policies.temporal`). Never
FAIL: a project may want exactly this and accept the risk — but `doctor`
names the shape instead of leaving it silent, which is what let the real
incident reach production undetected.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def apply_policy_budget_guard_check(target: Path, results: list[dict[str, Any]]) -> None:
    """Append the policy-budget guard entries to *results*."""
    from grimoire.core.exceptions import GrimoirePolicyError
    from grimoire.policies.rules_config import load_custom_rules
    from grimoire.policies.schemas import VerdictKind

    try:
        budget_rules = [r for r in load_custom_rules(target) if r.per_session is not None]
    except GrimoirePolicyError as exc:
        detail = f"_grimoire/standard/policies.yaml est invalide, tes règles de sécurité ne sont pas lues : {exc}"
        results.append({"name": "policy_budget_guard", "passed": False, "detail": detail,
                        "remedy": "corrige _grimoire/standard/policies.yaml"})
        return

    blocking_global = [r.id for r in budget_rules if r.tool_pattern == "*" and r.verdict_on_match is VerdictKind.BLOCK]
    if blocking_global:
        detail = (
            f"Une limite par session ({', '.join(blocking_global)}) peut tout bloquer : une fois atteinte, "
            "ton assistant ne peut plus rien faire."
        )
        results.append({"name": "policy_budget_guard", "passed": True, "detail": detail, "level": "warn",
                        "remedy": "dans _grimoire/standard/policies.yaml, ajoute un `tool_pattern` ciblé ou passe "
                        "`verdict_on_match` à warn (docs/reference/hotes.md)"})
    elif budget_rules:
        detail = "Aucun budget de session globalement bloquant."
        results.append({"name": "policy_budget_guard", "passed": True, "detail": detail})

    # Relapse of the 2026-09-12 incident, found 2026-09-14 on Grimoire-Forge
    # (issue #481): `max_duration_min` measures the duration since
    # `SessionStart`, not "time actually spent working" — a Claude Code
    # session left open for a few days (weekends, a paused task) crosses even
    # a generous-looking window long before any real runaway. 2880 min (48h)
    # is the threshold below which that is a live risk for a `block` verdict
    # with no `tool_pattern` to narrow its blast radius; the repair exemption
    # (`grimoire.policies.temporal._is_repair_exempt`) limits the damage but a
    # project should still see this named, exactly like `blocking_global`.
    short_duration_global = [
        r.id
        for r in budget_rules
        if r.tool_pattern == "*"
        and r.verdict_on_match is VerdictKind.BLOCK
        and r.per_session is not None
        and r.per_session.max_duration_min is not None
        and r.per_session.max_duration_min < 2880
    ]
    if short_duration_global:
        detail = (
            f"Une limite de durée de moins de 48 h ({', '.join(short_duration_global)}) bloquera tout dans une "
            "session laissée ouverte quelques jours."
        )
        results.append({"name": "policy_budget_duration_guard", "passed": True, "detail": detail, "level": "warn",
                        "remedy": "dans _grimoire/standard/policies.yaml, porte `max_duration_min` à 2880 ou plus, "
                        "ou ajoute un `tool_pattern` (docs/reference/hotes.md)"})
