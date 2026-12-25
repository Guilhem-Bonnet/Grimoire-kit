"""Lire et écrire une ligne de commande comme le shell du système, sous Linux, macOS et Windows."""

from __future__ import annotations

import re
import shlex
import subprocess
import sys

__all__ = ["join_command", "split_command"]

#: Sous Windows, un argument fait de ces seuls caractères se passe de guillemets. L'antislash n'en est pas : Git Bash
#: l'avalerait, alors qu'entre guillemets un chemin de disque se lit pareil dans ``cmd.exe``, PowerShell et Git Bash.
_WINDOWS_PLAIN = re.compile(r"[\w.:/~=+-]+")


def split_command(text: str, *, posix: bool | None = None) -> tuple[str, ...]:
    """Découpe une ligne de commande comme le shell du système : sous Windows, l'antislash n'est pas un échappement.

    ``shlex`` en mode POSIX lit ``C:\\tools\\python.exe`` comme ``C:toolspython.exe`` (CI Windows du 2026-10-28) ;
    hors POSIX, il garde les antislashs mais laisse les guillemets autour d'un argument, retirés ici.
    """
    posix = sys.platform != "win32" if posix is None else posix
    parts = shlex.split(text, posix=posix)
    if not posix:
        parts = [p[1:-1] if len(p) >= 2 and p[0] == p[-1] == '"' else p for p in parts]
    return tuple(parts)


def join_command(*parts: str, posix: bool | None = None) -> str:
    """Une ligne de commande à coller dans le terminal du système : ``cmd.exe`` ne connaît pas les apostrophes de ``shlex``.

    Aucune écriture ne convient à tous les terminaux de Windows : dans PowerShell et Git Bash, un ``$`` ou un accent
    grave d'un texte libre reste interprété, et dans PowerShell un guillemet ferme la chaîne.
    """
    posix = sys.platform != "win32" if posix is None else posix
    return shlex.join(parts) if posix else " ".join(map(_windows_argument, parts))


def _windows_argument(part: str) -> str:
    quoted = subprocess.list2cmdline([part])
    if quoted.startswith('"') or _WINDOWS_PLAIN.fullmatch(part):
        return quoted
    tail = quoted[len(quoted.rstrip("\\")):]  # doublé : un antislash final avalerait le guillemet qui ferme
    return f'"{quoted}{tail}"'
