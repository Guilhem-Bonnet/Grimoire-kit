"""Conclusion de ``grimoire doctor`` : ce qui est à réparer, ce qui est à surveiller, le reste.

La même phrase ferme la vue courte et la liste ``--all``. Elle se lit sans rien connaître du kit.
"""

from __future__ import annotations

from typing import Any

__all__ = ["conclusion", "severity", "short_report", "tally"]

#: Comptés comme échecs mais à surveiller : une notification cassée ne bloque rien.
_WARN_WHEN_FAILED = frozenset({"notify_command"})


def severity(result: dict[str, Any]) -> str:
    """``"fix"``, ``"watch"`` ou ``""`` (rien à faire)."""
    warn = result.get("level") == "warn"
    if not result["passed"] and not (warn and result["name"] in _WARN_WHEN_FAILED):
        return "fix"
    return "watch" if warn else ""


def tally(results: list[dict[str, Any]]) -> tuple[int, int, int]:
    """``(réussis, échoués, avertissements)`` pour le JSON ; les avertissements sont inclus dans les réussis."""
    passed = sum(1 for r in results if r["passed"])
    failed = len(results) - passed
    warned = sum(1 for r in results if r["passed"] and r.get("level") == "warn")
    return passed, failed, warned


def conclusion(results: list[dict[str, Any]]) -> str:
    """La dernière phrase, commune aux deux vues."""
    found = [severity(r) for r in results]
    fix, watch = found.count("fix"), found.count("watch")
    ok = len(results) - fix - watch
    checks = f"{ok} contrôle{'s passés' if ok > 1 else ' passé'}"
    if not fix and not watch:
        return f"Tout va bien : {checks}."
    parts = [f"{fix} chose{'s' if fix > 1 else ''} à réparer"] if fix else []
    if watch:
        parts.append(f"{watch} à surveiller")
    if ok:
        parts.append(checks)
    return ", ".join(parts) + "."


def short_report(results: list[dict[str, Any]]) -> list[str]:
    """Les lignes de la vue courte, sous l'en-tête : les problèmes avec leur commande, puis la conclusion.

    Sans réglages lisibles, les avertissements portent sur les réglages par défaut, pas sur ceux du projet : ils attendent.
    """
    lines: list[str] = []
    blind = any(r["name"] == "config_valid" and not r["passed"] for r in results)
    for wanted, title in (("fix", "À réparer"), *(() if blind else (("watch", "À surveiller"),))):
        found = [r for r in results if severity(r) == wanted]
        if not found:
            continue
        lines += ["", title]
        for result in found:
            lines.append(f"  {' '.join(result['detail'].split()) or result['name']}")  # une erreur citée tient sur sa ligne
            if result.get("remedy"):
                lines.append(f"    → {result['remedy']}")
    if not lines:
        return [conclusion(results), "Pour les voir un par un : grimoire doctor --all"]
    said = "Répare ça d'abord : le reste en dépend." if blind else conclusion(results)
    return [*lines, "", f"{said} Tout voir : grimoire doctor --all"]
