"""``grimoire up -a <équipe>`` sur un projet déjà installé : changer d'équipe d'agents.

L'option n'avait d'effet qu'à la première installation : ensuite la commande répondait que tout allait bien, sans rien
changer. Ce pas écrit la nouvelle équipe dans ``project-context.yaml`` ; le rafraîchissement qui le suit pose ses
fichiers. Ce que seule l'ancienne équipe apportait est rangé dans ``_archive/``, jamais supprimé, et rien de ce que la
personne a écrit ou modifié ne bouge.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from grimoire.core import layout

if TYPE_CHECKING:
    from pathlib import Path

    from grimoire.cli.cmd_up import _UpState
    from grimoire.core.config import GrimoireConfig

__all__ = ["installed_teams", "step_team"]


def installed_teams(cfg: GrimoireConfig) -> tuple[str, ...]:
    """L'équipe (ou les équipes) que le projet déclare."""
    return tuple(cfg.installed_archetypes) or (cfg.agents.archetype or "minimal",)


def _write_teams(config_path: Path, teams: Sequence[str]) -> None:
    """Pose *teams* dans la configuration sans toucher à ses commentaires ni au reste."""
    from grimoire.tools._common import load_yaml_roundtrip, save_yaml

    data = load_yaml_roundtrip(config_path)
    data.setdefault("agents", {})["archetype"] = ", ".join(teams)
    data["installed_archetypes"] = list(teams)
    save_yaml(data, config_path)


def _kit_files(target: Path) -> set[Path]:
    """Les fichiers que le kit installé pose dans son dossier pour l'équipe déclarée en ce moment."""
    from grimoire.cli.cmd_up import kit_refresh_plan

    plan = kit_refresh_plan(target)
    kit = layout.kit_dir(target)
    return {item.dst for item in (*plan.copies, *plan.templates) if item.dst.is_relative_to(kit)}


def _put_away(target: Path, left: set[Path], why: str) -> int:
    """Range ce que la nouvelle équipe n'apporte plus ; un fichier que la personne a modifié reste en place."""
    from grimoire.core.kit_hashes import shipped_by_kit
    from grimoire.tools.project_upgrade import OrphanAgent, OrphanReport, archive_orphans, find_orphans

    agents = {path.stem for path in left if path.parent.name == layout.AGENTS_SUBDIR}
    report = OrphanReport(orphans=[o for o in find_orphans(target).orphans if o.name in agents])
    report.orphans.extend(
        OrphanAgent(name=path.name, paths=(path,))
        for path in sorted(left)
        if path.parent.name != layout.AGENTS_SUBDIR and shipped_by_kit(path) is not None
    )
    return len(archive_orphans(target, report, why=why))


def step_team(state: _UpState, target: Path, wanted: Sequence[str], *, dry_run: bool, blocked: bool) -> None:
    """Donne au projet l'équipe *wanted*, à la place de la sienne ; ne fait rien si c'est déjà la bonne."""
    from grimoire.cli.cmd_up import StepResult, _load_config_quiet
    from grimoire.cli.install_report import counted

    cfg = None if blocked or not wanted else _load_config_quiet(target)
    if cfg is None:
        return
    before, after = installed_teams(cfg), tuple(wanted)
    if set(before) == set(after):
        state.steps.append(StepResult("team", "skipped", f"déjà en place : {', '.join(after)}"))
        return
    change = f"{', '.join(before)} → {', '.join(after)}"
    if dry_run:
        state.steps.append(StepResult("team", "planned", change))
        return
    try:
        brought = _kit_files(target)
        _write_teams(target / "project-context.yaml", after)
        moved = _put_away(target, brought - _kit_files(target), f"L'équipe d'agents du projet a changé ({change}).")
    except OSError as exc:
        state.steps.append(StepResult("team", "failed", f"changement d'équipe interrompu : {exc}"))
        return
    put_away = counted(moved, "fichier de l'ancienne équipe rangé", "fichiers de l'ancienne équipe rangés")
    kept = f" ; {put_away} dans _archive/" if moved else ""
    state.steps.append(StepResult("team", "done", f"{change}{kept}"))
    state.actions.append(f"équipe d'agents : {change}{kept}")
