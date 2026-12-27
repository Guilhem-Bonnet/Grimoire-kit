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

__all__ = ["OPTIONS", "is_blank", "is_trusted", "question", "trust"]

#: Ce qu'un assistant va chercher en remontant les dossiers : ceux du dessus peuvent apporter leurs réglages et leurs consignes.
_READ_FROM_ABOVE = (
    ".git", ".mcp.json", "CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".claude/CLAUDE.md", ".claude/AGENTS.md",
)

OPTIONS: tuple[dict[str, str], ...] = (
    {"option_id": "trust", "name": "Oui, j'ai confiance", "kind": "allow_always"},
    {"option_id": "distrust", "name": "Non, réponds sans ces réglages", "kind": "reject_once"},
)


def question(root: Path) -> dict[str, Any]:
    """La question sur *root*, sous la forme d'une demande de permission : la page n'a rien de plus à connaître."""
    folder = root.resolve()
    text = (
        "C'est notre première conversation ici. Les réglages rangés dans ce dossier peuvent me faire agir sans te demander. "
        "Dis oui si tu sais d'où il vient."
    )
    return {
        "toolCallId": "folder-trust",
        "title": f"Fais-tu confiance au dossier « {folder.name} » ?",
        "kind": "other",
        "content": [{"type": "content", "content": {"type": "text", "text": text}}],
        "locations": [{"path": str(folder)}],
    }


def _marker(root: Path) -> Path:
    return registry_home() / "trusted" / hashlib.sha256(os.fsencode(root.resolve())).hexdigest()


def trust(root: Path) -> None:
    """La personne fait confiance à *root* : la question ne revient plus."""
    marker = _marker(root)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_bytes(os.fsencode(root.resolve()) + b"\n")


def is_blank(root: Path) -> bool:
    """*root* est-il vide ou absent, et hors de tout dépôt ? Ce que Grimoire y installe vient alors de lui seul."""
    root = root.resolve()
    own = Path.home().resolve() / ".claude"  # les consignes de la personne pour tous ses projets
    above = (parent / name for parent in root.parents for name in _READ_FROM_ABOVE)
    try:
        if any(found.exists() for found in above if found.parent != own):
            return False
        return not any(root.iterdir())
    except FileNotFoundError:
        return True
    except OSError:
        return False


def is_trusted(root: Path) -> bool:
    return _marker(root).is_file() or _trusted_in_claude_code(root.resolve())


def _trusted_in_claude_code(root: Path) -> bool:
    """La réponse déjà donnée à Claude Code vaut ici ; comme chez lui, un dossier approuvé couvre ses sous-dossiers."""
    home = Path.home().resolve()
    folder = Path(os.environ.get("CLAUDE_CONFIG_DIR") or home)
    if not folder.is_absolute():
        return False  # il désignerait le dossier courant, peut-être ce dépôt
    try:
        config = (folder / ".claude.json").read_text(encoding="utf-8")
        projects = json.loads(config)["projects"]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    if not isinstance(projects, dict):
        return False
    covering = [parent for parent in (root, *root.parents) if parent != home and parent.parent != parent]
    rows = [projects.get(parent.as_posix()) for parent in covering]
    return any(isinstance(row, dict) and row.get("hasTrustDialogAccepted") is True for row in rows)
