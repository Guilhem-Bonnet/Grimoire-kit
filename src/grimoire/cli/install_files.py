"""Les fichiers qu'une installation pose dans un projet : les compter après, et les annoncer avant, sans écrire.

Tout se constate en comparant le projet avant et après, dans les dossiers où Grimoire écrit : une liste tenue à la main
oublierait un jour ceux d'un assistant.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from grimoire.cli.uninstall_plan import HOST_DIRS, files_in_reach

__all__ = ["Placed", "Seen", "TooManyFilesError", "by_place", "look", "placed_since", "rehearse"]

#: Chaque fichier déjà là : sa taille et sa date.
Seen = Mapping[str, tuple[int, int]]

#: Une installation n'écrit jamais dans un fichier plus gros : c'est une base de mémoire, ou un journal.
_LARGEST = 1_000_000
#: Un projet compte quelques centaines de fichiers d'assistants. Au-delà, c'est un dossier personnel.
_MOST = 5_000
#: Ce que le travail a produit : une installation n'y touche pas.
_WORK = ("_grimoire-output/", "_grimoire-runtime-output/")


class TooManyFilesError(Exception):
    """Trop de fichiers à recopier : ce dossier n'est pas celui d'un projet."""


@dataclass(frozen=True, slots=True)
class Placed:
    """Chemins relatifs au projet, triés."""

    added: tuple[str, ...]
    #: Des fichiers qui existaient déjà.
    changed: tuple[str, ...]


def look(root: Path) -> Seen:
    """Ce que *root* contient, dans les endroits où Grimoire écrit."""
    seen = {}
    for rel in files_in_reach(root):
        with contextlib.suppress(OSError):  # un lien cassé, un fichier parti entre-temps
            stat = (root / rel).stat()
            seen[rel] = (stat.st_size, stat.st_mtime_ns)
    return seen


def placed_since(root: Path, before: Seen) -> Placed:
    """Ce qui est arrivé dans *root* depuis *before* (:func:`look`)."""
    after = look(root)
    return Placed(
        added=tuple(sorted(after.keys() - before.keys())),
        changed=tuple(sorted(rel for rel in after.keys() & before.keys() if after[rel] != before[rel])),
    )


def rehearse(root: Path, install: Callable[[Path], None]) -> Placed:
    """Ce que *install* poserait dans *root* : jouée pour de vrai, dans une copie jetable de ce qu'elle pourrait modifier.

    Ce qu'un lien atteint n'est pas recopié, et le lien non plus : écrire à travers sortirait de la copie.
    """
    present = [rel for rel in look(root) if not rel.startswith(_WORK)]
    if len(present) > _MOST:
        raise TooManyFilesError
    with tempfile.TemporaryDirectory(prefix="grimoire-") as place:
        copy = Path(place).resolve() / root.name
        for folder in (".", ".github/agents", *HOST_DIRS):  # leur présence, même vides, dit quels assistants servir
            if (root / folder).is_dir():
                (copy / folder).mkdir(parents=True, exist_ok=True)
        for rel in present:
            _copied(root / rel, copy / rel)
        before = look(copy)
        install(copy)
        placed = placed_since(copy, before)
    return Placed(added=tuple(rel for rel in placed.added if not os.path.lexists(root / rel)), changed=placed.changed)


def _copied(source: Path, to: Path) -> None:
    if not source.is_file():
        return
    to.parent.mkdir(parents=True, exist_ok=True)
    to.touch()
    if source.stat().st_size <= _LARGEST:
        with contextlib.suppress(OSError):  # illisible : l'installation non plus ne pourra pas le lire
            shutil.copyfile(source, to)


def by_place(files: Iterable[str]) -> str:
    """« _grimoire/ (57), .claude/ (20), CLAUDE.md » : le dossier le plus rempli d'abord."""
    places = Counter(f"{top}/" if rest else top for top, _, rest in (rel.partition("/") for rel in sorted(files)))
    return ", ".join(f"{place} ({count})" if place.endswith("/") else place for place, count in places.most_common())
