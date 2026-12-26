"""Le frein de la version d'hôte courante dans `grimoire doctor` (P86).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def _launches_sessions(project_root: Path) -> bool:
    """Un rôle autonome est activé : Grimoire lance des sessions que personne ne regarde."""
    from grimoire.missions.orchestrator_policy import load_orchestrator_policy

    policy = load_orchestrator_policy(project_root).policy
    return policy is not None and any(
        role["enabled"] for role in policy.to_dict().values() if isinstance(role, dict) and "enabled" in role
    )


def apply_host_brake_check(results: list[dict[str, Any]], project_root: Path) -> None:
    """Dit si le frein de la version d'hôte courante est prouvé, et sinon comment l'obtenir.

    Jamais FAIL : un frein non prouvé est une question posée à l'humain, pas une panne. Rien n'est dit
    quand l'hôte est introuvable. Tant que Grimoire ne lance aucune session seul, un frein jamais essayé reste une
    information : l'essai est payant, personne n'a à le faire pour rien.
    """
    from grimoire.bridges.schemas import HostId
    from grimoire.hosts.contract_probe import brake_state

    version, status, detail = brake_state(HostId.CLAUDE_CODE_CLI)
    if status == "absent":
        return
    entry = {
        "name": "host_brake", "passed": True, "detail": detail, "level": "ok", "host_version": version, "status": status,
    }
    if status != "proved":
        said = "n'a pas réussi à vérifier" if status == "failed" else "n'a pas encore vérifié"
        entry["detail"] = (
            f"Grimoire {said} qu'il peut arrêter une action risquée avec ta version de Claude Code "
            f"({version}) : en cas de doute, c'est à toi de regarder."
        )
        if status == "failed" or _launches_sessions(project_root):
            entry["level"] = "warn"
            entry["remedy"] = (
                "grimoire host status --probe (deux appels payants ; ou orchestrator.probe_host: true dans la politique)"
            )
        else:
            entry["level"] = "info"
    results.append(entry)
