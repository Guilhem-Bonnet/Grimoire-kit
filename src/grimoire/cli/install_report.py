"""Ce que ``grimoire init`` et ``grimoire up`` répondent après une installation : quelques lignes, en mots simples.

D'abord ce que Grimoire a compris du projet, ensuite ce que la personne peut faire. Le déroulé étape par étape reste à
``grimoire up --details``, les données à ``-o json``.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rich.console import Console
from rich.markup import escape

from grimoire.cli.install_choices import purpose_of
from grimoire.cli.install_files import Seen, by_place, placed_since
from grimoire.core.onboarding_panel import next_steps
from grimoire.hosts.session_weight import added_tokens_text
from grimoire.memory import profiles as memory_profiles

if TYPE_CHECKING:
    from grimoire.core.scanner import ScanResult

__all__ = [
    "InstallFacts", "assistants_of", "counted", "named_teams", "recognised_in", "render_install", "say", "say_rows",
]

#: Les noms que ``str.capitalize`` écrirait mal.
_SPELLING = {
    "javascript": "JavaScript", "typescript": "TypeScript", "fastapi": "FastAPI", "csharp": "C#",
}


@dataclass(frozen=True, slots=True)
class InstallFacts:
    """Ce qu'une installation a compris et posé."""

    name: str
    teams: tuple[str, ...]
    #: Aucun indice ne désignait cette équipe : on le dit, avec la commande pour en changer.
    team_guessed: bool = False
    recognised: tuple[str, ...] = ()
    assistants: tuple[str, ...] = ()
    #: Le bilan de :func:`grimoire.cli.init_memory.memory_step_summary`.
    memory: dict[str, Any] = field(default_factory=dict)
    memory_notes: tuple[str, ...] = ()
    #: Nom lu dans git, que personne n'a confirmé ; vide si une personne l'a saisi.
    approver: str = ""
    existing_code: bool = False
    cockpit: bool = True
    #: Le projet, et ce qu'il contenait avant (:func:`grimoire.cli.install_files.look`) : le rapport compte ce qui a été posé.
    root: Path | None = None
    before: Seen = field(default_factory=dict)


def recognised_in(scan: ScanResult | None) -> tuple[str, ...]:
    """Les langages et outils trouvés, écrits comme leurs auteurs les écrivent."""
    return tuple(_SPELLING.get(d.name, d.name.capitalize()) for d in scan.stacks) if scan else ()


def assistants_of(target: Path) -> tuple[str, ...]:
    """Les assistants pour lesquels le projet est réglé, par leur nom public."""
    from grimoire.hosts.capabilities import profile_for
    from grimoire.hosts.detection import enabled_host_ids

    return tuple(sorted(profile_for(host).display_name for host in enabled_host_ids(target)))


def say(console: Console, text: str = "") -> None:
    """Écrit sans couper les lignes : une commande coupée en deux ne se copie plus."""
    console.print(text, soft_wrap=True, highlight=False)


def say_rows(console: Console, rows: Iterable[tuple[str, list[str]]]) -> None:
    """Des lignes « titre, valeur » alignées ; une valeur peut tenir sur plusieurs lignes."""
    for label, lines in rows:
        for title, line in zip([label, *[""] * (len(lines) - 1)], lines, strict=True):
            say(console, f"  [bold]{title:<11}[/bold]{line}")


def counted(n: int, one: str, many: str) -> str:
    """``3 fichiers``, ``1 fichier`` : le nombre et le mot qui s'accorde avec lui."""
    return f"{n} {one if n < 2 else many}"


def named_teams(teams: Iterable[str]) -> str:
    """Chaque équipe avec ce à quoi elle sert."""
    return " + ".join(f"{team} ({purpose_of(team)})" if purpose_of(team) else team for team in teams)


def _team_lines(facts: InstallFacts) -> list[str]:
    lines = [escape(named_teams(facts.teams))]
    if facts.team_guessed:
        lines.append(
            "c'est une supposition. En changer : [cyan]grimoire up -a <équipe>[/cyan], "
            "la liste : [cyan]grimoire registry list[/cyan]"
        )
    return lines


def _memory_lines(facts: InstallFacts) -> list[str]:
    profile = memory_profiles.resolve(str(facts.memory.get("served") or "lexical"))
    lines = [f"{profile.label.lower()} : {profile.summary}"]
    stopped = facts.memory.get("not_started") or []
    if stopped:
        lines.append(f"pas encore démarré : {escape(', '.join(map(str, stopped)))}")
    return [*lines, *(escape(note) for note in facts.memory_notes)]


def _file_lines(root: Path, before: Seen) -> list[str]:
    placed = placed_since(root, before)
    lines = [f"{counted(len(placed.added), 'ajouté', 'ajoutés')} : {escape(by_place(placed.added))}"]
    if placed.changed:
        lines.append(f"{counted(len(placed.changed), 'modifié', 'modifiés')} : {escape(by_place(placed.changed))}")
    if any((folder / ".git").exists() for folder in (root, *root.parents)):
        lines.append("à enregistrer dans git avec ton code ; les fichiers temporaires sont déjà ignorés")
    return lines


def render_install(
    facts: InstallFacts,
    console: Console,
    *,
    control: str = "",
    proved: str = "",
    cadrage: str = "",
    to_watch: Iterable[str] = (),
) -> None:
    """Écrit le rapport.

    *control* : le niveau du contrôle des preuves ; *proved* : ce que ``--prove`` en a vérifié ; *cadrage* : ses pages.
    """
    nothing = "du code, dans un langage que je ne connais pas encore" if facts.existing_code else "rien encore, le projet est vide"
    rows: list[tuple[str, list[str]]] = [
        ("Reconnu", [escape(", ".join(facts.recognised)) or nothing]),
        ("Assistant", [escape(", ".join(facts.assistants)) or "aucun trouvé ; Claude Code, Codex et d'autres conviennent"]),
        ("Équipe", _team_lines(facts)),
        ("Mémoire", _memory_lines(facts)),
        *([("Fichiers", _file_lines(facts.root, facts.before))] if facts.root else []),
    ]
    if facts.root and (weight := added_tokens_text(facts.root)):
        rows.append(("Poids", [weight]))
    if control:
        rows.append(("Contrôle", [
            f"une tâche ne se ferme qu'avec une preuve (niveau {escape(control)})", *([f"vérifié : il {proved}"] if proved else []),
        ]))
    if cadrage:
        rows.append(("Cadrage", [escape(cadrage)]))
    if facts.approver:
        rows.append(("Validation", [
            f"{escape(facts.approver)} valide les besoins, d'après git",
            "si c'est quelqu'un d'autre : governance.roles.moa, dans project-context.yaml",
        ]))

    say(console, f"\n[bold green]{escape(facts.name)} est prêt.[/bold green]\n")
    say_rows(console, rows)

    say(console, "\nEnsuite :")
    steps = next_steps(
        cockpit=facts.cockpit,
        existing_code=facts.existing_code,
        governed=bool(control),
        memory_to_start=str(facts.memory.get("served") or "") if facts.memory.get("not_started") else "",
        richer_memory=str(facts.memory.get("upgrade_to") or ""),
    )
    for step in steps:
        say(console, f"  [cyan]{escape(step.command)}[/cyan] : {step.why}")
    for line in to_watch:
        say(console, f"  [yellow]À savoir :[/yellow] {escape(line)}")
    say(console, (
        "\n[dim]Toutes les commandes : grimoire --all --help. Tout retirer : grimoire uninstall.[/dim]"
    ))
