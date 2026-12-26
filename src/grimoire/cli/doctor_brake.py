"""Le frein de la version d'hôte courante dans `grimoire doctor` (P86).
"""

from __future__ import annotations

from typing import Any


def apply_host_brake_check(results: list[dict[str, Any]]) -> None:
    """Dit si le frein de la version d'hôte courante est prouvé, et sinon comment l'obtenir.

    Jamais FAIL : un frein non prouvé est une question posée à l'humain, pas une panne. Rien n'est dit
    quand l'hôte est introuvable.
    """
    from grimoire.bridges.schemas import HostId
    from grimoire.hosts.contract_probe import brake_state

    version, status, detail = brake_state(HostId.CLAUDE_CODE_CLI)
    if status == "absent":
        return
    entry = {
        "name": "host_brake", "passed": True, "detail": detail, "level": "ok" if status == "proved" else "warn",
        "host_version": version, "status": status,
    }
    if status != "proved":
        entry["detail"] = (
            f"Grimoire n'a pas encore vérifié qu'il peut arrêter une action risquée avec ta version de Claude Code "
            f"({version}) : en cas de doute, c'est à toi de regarder."
        )
        entry["remedy"] = "grimoire host status --probe (deux appels payants ; ou orchestrator.probe_host: true dans la politique)"
    results.append(entry)
