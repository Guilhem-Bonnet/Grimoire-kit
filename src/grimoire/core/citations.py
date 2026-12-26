"""Qui, dans un projet, nomme un fichier que Grimoire s'apprête à ranger.

Dans le doute, le fichier est cité : le garder ne coûte rien, le ranger à tort casserait un script de la personne.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterable, Iterator
from itertools import chain, islice
from pathlib import Path

from grimoire.core import layout
from grimoire.core.safe_git import git_env

__all__ = ["cited_by_the_project"]

#: Ce que git ignore souvent et qui lance pourtant des outils : réglages des assistants et de l'éditeur, crochets git.
_LOCAL_TREES = (layout.GRIMOIRE_DIR, ".claude", ".github", ".codex", ".cursor", ".gemini", ".vscode", ".git/hooks")
#: Ni des sources ni des documents du projet.
_SKIPPED = frozenset({".git", "node_modules", ".venv", "venv", "__pycache__"})
#: Au-delà, la recherche serait longue : tout est tenu pour cité.
_MAX_FILES = 20_000
#: Au-delà, un fichier est une donnée ou un export, pas un script ni un document.
_MAX_BYTES = 1_000_000


def cited_by_the_project(project_root: Path, paths: Iterable[str]) -> set[str]:
    """Parmi *paths* (``_grimoire/kit/…``), ceux que nomme un fichier du projet, où qu'il soit.

    Toutes les écritures d'un chemin comptent : ``$PWD/_grimoire/…``, ``../kit/…``, barres et majuscules de Windows. Les
    fichiers que le kit pose hors de son dossier (``.github/``, ``.claude/``…) comptent aussi.
    """
    wanted = {path: path.removeprefix(f"{layout.GRIMOIRE_DIR}/").lower().encode() for path in paths}
    if not wanted:
        return set()
    files = list(islice(_own_files(project_root), _MAX_FILES + 1))
    if len(files) > _MAX_FILES:
        return set(wanted)
    cited: set[str] = set()
    for path in files:
        try:
            if not path.is_file() or path.stat().st_size > _MAX_BYTES:
                continue
            text = path.read_bytes().lower().replace(b"\\", b"/").replace(b"//", b"/")
        except OSError:
            continue
        cited.update(name for name, written in wanted.items() if written in text)
        if len(cited) == len(wanted):
            break
    return cited


def _own_files(project_root: Path) -> Iterator[Path]:
    """Les fichiers du projet, hors du dossier du kit. Ceux que git ignore n'en sont pas, sauf à la racine et dans `_LOCAL_TREES`."""
    kit = layout.kit_dir(project_root)
    listed = _listed_by_git(project_root)
    near = chain(project_root.iterdir(), *(_walk(project_root / tree) for tree in _LOCAL_TREES))
    seen: set[Path] = set()
    for path in chain(near, _walk(project_root) if listed is None else listed):
        if path not in seen and not path.is_relative_to(kit):
            seen.add(path)
            yield path


def _listed_by_git(project_root: Path) -> list[Path] | None:
    """Ce que git suit ou proposerait d'ajouter ; ``None`` hors d'un dépôt git."""
    command = ["git", "-c", "core.fsmonitor=false", "ls-files", "-z", "--cached", "--others", "--exclude-standard"]
    try:
        done = subprocess.run(command, cwd=project_root, env=git_env(), capture_output=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode != 0:
        return None
    names = (Path(os.fsdecode(name)) for name in done.stdout.split(b"\0") if name)
    return [project_root / name for name in names if not any(map(_aside, name.parts))]


def _walk(top: Path) -> Iterator[Path]:
    """Les fichiers sous *top*, sans entrer dans un autre dépôt git ni dans ce qui n'est pas au projet."""
    for folder, subfolders, names in os.walk(top):
        subfolders[:] = [
            name for name in subfolders if not _aside(name) and not os.path.lexists(Path(folder, name, ".git"))
        ]
        yield from (Path(folder, name) for name in names)


def _aside(name: str) -> bool:
    """Un dossier de dépendances, d'archives, ou de ce que Grimoire produit en travaillant."""
    return name in _SKIPPED or name.startswith(("_archive", "_grimoire-"))
