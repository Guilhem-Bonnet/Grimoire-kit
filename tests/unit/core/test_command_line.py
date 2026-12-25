"""Une commande proposée à la personne se colle telle quelle dans son terminal, Windows compris."""

from __future__ import annotations

import pytest

from grimoire.core.command_line import join_command, split_command


@pytest.mark.parametrize(
    ("part", "shown"),
    [
        ("mon-projet", "mon-projet"),
        (r"C:\Users\moi\mon-projet", r'"C:\Users\moi\mon-projet"'),  # nu, Git Bash lirait C:Usersmoimon-projet
        (r"C:\Users\moi\Mes projets", r'"C:\Users\moi\Mes projets"'),
        (r"D:\R&D\kit", r'"D:\R&D\kit"'),  # hors guillemets, `&` lancerait une seconde commande
        ("D:\\R&D\\", '"D:\\R&D\\\\"'),
        ("grimoire-kit[mcp]", '"grimoire-kit[mcp]"'),
        ("", '""'),
        ("100%", '"100%"'),
        ('dit "non"', r'"dit \"non\""'),
    ],
)
def test_windows_uses_double_quotes_and_only_when_needed(part: str, shown: str) -> None:
    assert join_command("grimoire", part, posix=False) == f"grimoire {shown}"


def test_elsewhere_it_is_what_a_posix_shell_reads() -> None:
    assert join_command("grimoire", "start", "/home/moi/l'atelier", posix=True) == """grimoire start '/home/moi/l'"'"'atelier'"""


@pytest.mark.parametrize("posix", [True, False])
def test_what_is_joined_splits_back(posix: bool) -> None:
    parts = ("claude", "Reprise de la tâche : lis l'état", r"C:\Mes projets\kit", "a&b", "--bg")
    assert split_command(join_command(*parts, posix=posix), posix=posix) == parts
