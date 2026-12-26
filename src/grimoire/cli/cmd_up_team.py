"""``grimoire up -a <équipe>`` sur un projet déjà installé : changer d'équipe d'agents.

L'option n'avait d'effet qu'à la première installation : ensuite la commande répondait que tout allait bien, sans rien
changer. Ce pas écrit la nouvelle équipe dans ``project-context.yaml`` et range dans ``_archive/`` ce que seule
l'ancienne apportait ; le rafraîchissement qui le suit pose les fichiers. Rien n'est supprimé, et rien de ce que la
personne a écrit ne bouge. Un changement qui n'aboutit pas laisse l'ancienne équipe en place.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from typing import TYPE_CHECKING

from grimoire.core import layout
from grimoire.core.exceptions import GrimoireError

if TYPE_CHECKING:
    from pathlib import Path

    from grimoire.cli.cmd_up import _UpState
    from grimoire.core.archetype_resolver import ResolvedArchetype
    from grimoire.core.config import GrimoireConfig
    from grimoire.tools.project_upgrade import OrphanReport

__all__ = ["installed_teams", "step_team"]


def installed_teams(cfg: GrimoireConfig) -> tuple[str, ...]:
    """L'équipe (ou les équipes) que le projet déclare."""
    return tuple(cfg.installed_archetypes) or (cfg.agents.archetype or "minimal",)


@contextmanager
def _teams_written(config_path: Path, teams: Sequence[str]) -> Iterator[None]:
    """Pose *teams* dans la configuration, sans toucher à ses commentaires ; la remet comme avant si la suite échoue."""
    from grimoire.tools._common import load_yaml_roundtrip, save_yaml

    before = config_path.read_bytes()
    data = load_yaml_roundtrip(config_path)
    if not data.get("agents"):
        data["agents"] = {}
    data["agents"]["archetype"] = teams[0]
    if isinstance(data.get("installed_archetypes"), list):
        data["installed_archetypes"][:] = teams
    else:
        data["installed_archetypes"] = list(teams)
    save_yaml(data, config_path)
    try:
        yield
    except OSError:
        config_path.write_bytes(before)
        raise


def _as_installed_with(target: Path, teams: Sequence[str], now: ResolvedArchetype) -> ResolvedArchetype:
    """Ce qu'une installation neuve de *teams* choisirait ici ; les options du projet (*now*) ne changent pas."""
    from grimoire.core.archetype_resolver import ArchetypeResolver
    from grimoire.core.scanner import StackScanner

    chosen = ArchetypeResolver().resolve(StackScanner(target).scan(), archetypes_override=list(teams))
    return replace(chosen, feature_agents=now.feature_agents)


def _kit_files(target: Path, resolved: ResolvedArchetype) -> set[Path]:
    """Les fichiers que le kit installé pose dans son dossier pour *resolved*."""
    from grimoire.cli.cmd_up import kit_refresh_plan

    plan = kit_refresh_plan(target, resolved)
    kit = layout.kit_dir(target)
    return {item.dst for item in (*plan.copies, *plan.templates) if item.dst.is_relative_to(kit)}


def _leaving(target: Path, now: ResolvedArchetype, new: ResolvedArchetype, declared: Sequence[str]) -> OrphanReport:
    """Ce que seule l'ancienne équipe apportait, sauf ce dont un agent qui reste a besoin.

    Restent aussi : un agent demandé par ``agents.custom_agents``, un agent que la personne a repris dans
    ``_grimoire/overrides/`` (sa version peut compter sur celle du kit), un savoir-faire qu'elle a modifié.
    """
    from grimoire.core.integrity import host_copies
    from grimoire.core.kit_hashes import shipped_by_kit
    from grimoire.tools.project_upgrade import OrphanAgent, OrphanReport

    left = {path for path in _kit_files(target, now) - _kit_files(target, new) if path.is_file()}
    installed = layout.installed_agents(target)
    agents = {
        path for path in left
        if path.parent.name == layout.AGENTS_SUBDIR
        and path.stem not in declared
        and installed.get(path.stem, ("", path))[1] == path
    }
    staying = [path for folder in layout.agent_dirs(target) for path in folder.glob("*.md") if path not in agents]
    cited = "\n".join(path.read_text(encoding="utf-8", errors="replace") for path in staying)
    others = [
        path for path in left
        if path.parent.name != layout.AGENTS_SUBDIR and path.stem not in cited and shipped_by_kit(path) is not None
    ]
    copies = host_copies(target)
    return OrphanReport(orphans=[
        *(OrphanAgent(name=path.stem, paths=(path, *copies.get(path.stem, ()))) for path in sorted(agents)),
        *(OrphanAgent(name=path.name, paths=(path,)) for path in sorted(others)),
    ])


def step_team(state: _UpState, target: Path, wanted: Sequence[str], *, dry_run: bool, blocked: bool) -> None:
    """Donne au projet l'équipe *wanted*, à la place de la sienne ; ne fait rien si c'est déjà la bonne."""
    from grimoire.cli.cmd_up import StepResult, _infer_resolved, _load_config_quiet
    from grimoire.cli.install_report import counted
    from grimoire.tools.project_upgrade import archive_orphans

    cfg = None if blocked or not wanted else _load_config_quiet(target)
    if cfg is None:
        return
    before, after = installed_teams(cfg), tuple(wanted)
    if set(before) == set(after):
        state.steps.append(StepResult("team", "skipped", f"déjà en place : {', '.join(after)}"))
        return
    change = f"{', '.join(before)} → {', '.join(after)}"
    now = _infer_resolved(target, cfg)
    try:
        new = _as_installed_with(target, after, now)
        leaving = _leaving(target, now, new, cfg.agents.custom_agents)
        moved = sum(len(orphan.paths) for orphan in leaving.orphans)
        if not dry_run:
            with _teams_written(target / "project-context.yaml", after):
                archive_orphans(target, leaving, why=f"L'équipe d'agents du projet a changé ({change}).")
    except (OSError, ValueError, GrimoireError) as exc:
        state.team = now  # le rafraîchissement remet ce qui aurait déjà été rangé
        state.steps.append(StepResult("team", "failed", f"l'équipe n'a pas changé : {exc}"))
        return
    state.team = new
    put_away = counted(moved, "fichier de l'ancienne équipe", "fichiers de l'ancienne équipe")
    verb = "à ranger" if dry_run else "rangé" if moved == 1 else "rangés"
    change += f" ; {put_away} {verb} dans _archive/" if moved else ""
    state.steps.append(StepResult("team", "planned" if dry_run else "done", change))
    if not dry_run:
        state.actions.append(f"équipe d'agents : {change}")
