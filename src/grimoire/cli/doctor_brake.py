"""L'autonomie dans `grimoire doctor` : ses réglages se lisent-ils, et le frein de l'hôte courant est-il prouvé (P86) ?"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def _launches_sessions(results: list[dict[str, Any]], project_root: Path) -> bool:
    """Un rôle autonome est activé : Grimoire lance des sessions que personne ne regarde.

    Des réglages illisibles n'activent rien (échec fermé), mais la personne croit qu'ils comptent : c'est dit.
    """
    from grimoire.missions.orchestrator_policy import ORCHESTRATION_FILE, load_orchestrator_policy

    read = load_orchestrator_policy(project_root)
    if read.policy is None:
        results.append({
            "name": "launch_policy", "passed": True, "level": "warn",
            "detail": f"Les réglages d'autonomie sont mal écrits, Grimoire ne lance plus rien tout seul : {read.error}",
            "remedy": f"corrige {ORCHESTRATION_FILE}",
        })
        return False
    return any(role["enabled"] for role in read.policy.to_dict().values() if isinstance(role, dict) and "enabled" in role)


def apply_host_brake_check(results: list[dict[str, Any]], project_root: Path) -> None:
    """Dit si le frein de la version d'hôte courante est prouvé, et sinon comment l'obtenir.

    Jamais FAIL : un frein non prouvé est une question posée à l'humain, pas une panne. Rien n'est dit
    quand l'hôte est introuvable. Tant que Grimoire ne lance aucune session seul, un frein jamais essayé reste une
    information : l'essai est payant, personne n'a à le faire pour rien.
    """
    from grimoire.bridges.schemas import HostId
    from grimoire.hosts.contract_probe import brake_state

    launches = _launches_sessions(results, project_root)
    version, status, detail = brake_state(HostId.CLAUDE_CODE_CLI)
    if status == "absent":
        return
    entry: dict[str, Any] = {
        "name": "host_brake", "passed": True, "detail": detail, "level": "ok", "host_version": version, "status": status,
    }
    if status != "proved":
        said = "n'a pas réussi à vérifier" if status == "failed" else "n'a pas encore vérifié"
        entry["detail"] = (
            f"Grimoire {said} qu'il peut arrêter une action risquée avec ta version de Claude Code "
            f"({version}) : en cas de doute, c'est à toi de regarder."
        )
        if status == "failed" or launches:
            entry["level"] = "warn"
            entry["detail"] += " L'essai qui suit fait deux appels payants."
            entry["remedy"] = "grimoire host status --probe"
        else:
            entry["level"] = "info"
    results.append(entry)
