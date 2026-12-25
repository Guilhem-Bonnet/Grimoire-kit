"""Le frein de la version d'hôte courante dans `grimoire doctor` (P86).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def apply_host_brake_check(
    results: list[dict[str, Any]], project_root: Path | None = None,
) -> None:
    """Le frein de l'hôte (P86), puis — si le projet est donné — la commande de notification (I1)."""
    _brake(results)
    if project_root is not None:
        from grimoire.cli.doctor_notify import apply_notify_check

        apply_notify_check(results, project_root)

        from grimoire.cli.doctor_moa_moe import apply_moa_moe_check

        apply_moa_moe_check(results, project_root)


def _brake(results: list[dict[str, Any]]) -> None:
    """Dit si le frein de la version d'hôte courante est prouvé, et sinon comment l'obtenir.

    Jamais FAIL : un frein non prouvé est une question posée à l'humain, pas une panne. Rien n'est dit
    quand l'hôte est introuvable.
    """
    from grimoire.bridges.schemas import HostId
    from grimoire.hosts.contract_probe import brake_state

    version, status, detail = brake_state(HostId.CLAUDE_CODE_CLI)
    if status == "absent":
        return
    results.append({
        "name": "host_brake", "passed": True, "detail": detail, "level": "ok" if status == "proved" else "warn",
        "host_version": version, "status": status,
    })
