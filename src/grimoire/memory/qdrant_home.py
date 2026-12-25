"""Où vit la mémoire vectorielle d'un projet : un serveur Qdrant, ou un stockage local dans le projet.

Le stockage local s'ouvrait dans ``./qdrant_data`` : une commande lancée d'un sous-dossier trouvait une mémoire
vide, et les projets d'un même cockpit partageaient la leur. Il ne dépend plus du dossier d'où part la commande.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from grimoire.memory.backends.base import MemoryBackend

__all__ = ["location", "open_store"]

logger = logging.getLogger(__name__)


def _home(root: Path) -> Path:
    return root / "_grimoire" / "_memory" / "qdrant_data"


def _holds(store: Path, collection: str) -> bool:
    """*store* contient la mémoire de ce projet : un autre Qdrant local (celui de son application) n'est pas à nous."""
    try:
        return collection in json.loads((store / "meta.json").read_text(encoding="utf-8"))["collections"]
    except (OSError, ValueError, KeyError, TypeError):
        return False


def location(url: str, root: Path, collection: str) -> tuple[str, str]:
    """``("qdrant_url", serveur)`` ou ``("qdrant_path", dossier)``, sans rien ouvrir.

    Une mémoire écrite à la racine du projet par une version précédente y reste, tant que le dossier du kit
    n'en a pas.
    """
    if url := url or os.environ.get("GRIMOIRE_QDRANT_URL", ""):
        return "qdrant_url", url
    if forced := os.environ.get("GRIMOIRE_QDRANT_PATH", ""):
        return "qdrant_path", str(Path(forced).resolve())
    former = root / "qdrant_data"
    kept = _holds(former, collection) and not _holds(_home(root), collection)
    return "qdrant_path", str(former if kept else _home(root))


def open_store(
    backend: Callable[..., MemoryBackend], url: str, root: Path, collection: str, **options: Any
) -> MemoryBackend:
    """Ouvre *backend* sur la mémoire du projet ; dit si une ancienne est restée dans le dossier courant."""
    kind, where = location(url, root, collection)
    left = Path("qdrant_data").resolve()
    if kind == "qdrant_path" and str(left) != where and _holds(left, collection) and not _holds(Path(where), collection):
        logger.warning("Une mémoire de ce projet est restée dans %s. Pour la retrouver, copie le contenu de ce dossier dans %s.", left, where)
    opened = backend(collection=collection, **{kind: where}, **options)
    ignore = _home(root) / ".gitignore"  # la mémoire ne part pas dans un commit
    if ignore.parent.is_dir() and not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")
    return opened
