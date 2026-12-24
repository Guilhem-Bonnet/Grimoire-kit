"""Ce dossier est-il de confiance ? Lancé par un programme, Claude Code ne pose plus la question lui-même.

En mode ``-p``, ``claude`` applique sans demander les réglages trouvés dans le dossier : commandes automatiques (hooks,
``apiKeyHelper``), permissions accordées d'avance, serveurs MCP. Un dépôt cloné exécuterait donc ce qu'il veut dès le
premier message. Le chat pose la question à sa place, une fois par dossier ; sans accord, l'assistant travaille avec les
seuls réglages de la personne. Le oui se range sur son poste, jamais dans le dépôt : un dépôt ne se déclare pas sûr.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from grimoire.tools.project_registry import registry_home

__all__ = ["OPTIONS", "QUESTION", "is_trusted", "trust"]

#: La question, sous la forme d'une demande de permission : la page n'a rien de plus à connaître.
QUESTION: dict[str, Any] = {
    "toolCallId": "folder-trust",
    "title": "Fais-tu confiance à ce dossier ?",
    "kind": "other",
    "content": [{"type": "content", "content": {"type": "text", "text": (
        "C'est la première conversation ici. L'assistant peut appliquer les réglages rangés dans ce dossier : commandes "
        "lancées toutes seules, autorisations données d'avance, outils ajoutés. Dis oui si tu connais son origine."
    )}}],
}
OPTIONS: tuple[dict[str, str], ...] = (
    {"option_id": "trust", "name": "Oui, j'ai confiance", "kind": "allow_always"},
    {"option_id": "distrust", "name": "Non, réponds sans ces réglages", "kind": "reject_once"},
)


def _marker(root: Path) -> Path:
    return registry_home() / "trusted" / hashlib.sha256(str(root.resolve()).encode()).hexdigest()


def trust(root: Path) -> None:
    """La personne fait confiance à *root* : la question ne revient plus."""
    marker = _marker(root)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(f"{root.resolve()}\n", encoding="utf-8")


def is_trusted(root: Path) -> bool:
    return _marker(root).is_file() or _trusted_in_claude_code(root.resolve())


def _trusted_in_claude_code(root: Path) -> bool:
    """La réponse déjà donnée à Claude Code vaut ici ; comme chez lui, un dossier approuvé couvre ses sous-dossiers."""
    home = Path.home()
    try:
        config = (Path(os.environ.get("CLAUDE_CONFIG_DIR") or home) / ".claude.json").read_text(encoding="utf-8")
        projects = json.loads(config)["projects"]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    if not isinstance(projects, dict):
        return False
    covering = [folder for folder in (root, *root.parents) if folder != home and folder.parent != folder]
    rows = [projects.get(folder.as_posix()) for folder in covering]
    return any(isinstance(row, dict) and row.get("hasTrustDialogAccepted") is True for row in rows)
