"""Parcourir un dossier sans jamais prendre « illisible » pour « vide »."""

from __future__ import annotations

from pathlib import Path


def _raise(exc: OSError) -> None:
    raise exc


def files_or_raise(directory: Path) -> list[Path]:
    """Les fichiers sous *directory*, aucun s'il n'existe pas ; ``OSError`` dès qu'on ne peut pas voir.

    ``glob`` et ``is_dir`` rendent « rien » pour un dossier interdit ou un lien cassé,
    ce qui se lirait « rien à retirer ».
    """
    try:
        directory.stat()
    except FileNotFoundError:
        if directory.is_symlink():
            raise
        return []
    found: list[Path] = []
    for folder, dirs, names in directory.walk(on_error=_raise):
        found.extend(folder / name for name in names)
        found.extend(folder / name for name in dirs if (folder / name).is_symlink())
    for path in found:
        path.stat()  # un lien cassé lève ici
    return found
