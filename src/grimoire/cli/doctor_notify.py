"""La commande de notification dans `grimoire doctor` (I1).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def apply_notify_check(results: list[dict[str, Any]], project_root: Path) -> None:
    """Signale une ``notify.command`` illisible (guillemets non fermés). Rien n'est dit sans commande.

    WARN, jamais FAIL : la notification est au mieux, une commande cassée ne bloque rien mais ne prévient personne.
    """
    from grimoire.missions.decisions import load_notify_command
    from grimoire.tools.workspace_notify import command_problem

    command = load_notify_command(project_root)
    if not command:
        return
    problem = command_problem(command)
    detail = (
        f"La commande d'alerte du projet (notify.command) est illisible, tu ne seras pas prévenu : {problem}"
        if problem else "notify.command lisible"
    )
    results.append({"name": "notify_command", "passed": not problem, "detail": detail, "level": "warn" if problem else "ok",
                    **({"remedy": "corrige la commande de notification dans les réglages du cockpit"} if problem else {})})
