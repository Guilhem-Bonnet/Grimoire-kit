"""Le pas ``host_sync`` de ``grimoire up`` : les fichiers de chaque assistant suivent ceux de Grimoire.

Extrait de :mod:`grimoire.cli.cmd_up` (fichier sous cliquet de taille). Le rafraîchissement régénère
``_grimoire/kit/`` ; ``.claude/``, ``.cursor/``, ``.codex/`` et ``.gemini/`` en sont une projection, écrite par un autre
chemin (``grimoire host sync``). Sans ce pas, ``up`` disait avoir fini alors qu'il en restait des dizaines (issue #296).

Même choix d'assistants que ``host sync`` : ``hosts.enabled``, sinon ce que le dépôt laisse deviner. Jamais de
``--force`` : un fichier que la personne a modifié n'est pas touché, et le dire est un échec (D-07), car l'assistant
garderait une version périmée.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from grimoire.core.exceptions import GrimoireError

if TYPE_CHECKING:
    from pathlib import Path

    from grimoire.bridges.schemas import HostId
    from grimoire.cli.cmd_up import _UpState
    from grimoire.hosts.emitters.base import EmitResult

__all__ = ["step_host_sync"]

_SHOWN = 5


def _names(hosts: list[HostId]) -> str:
    from grimoire.hosts.capabilities import profile_for

    return ", ".join(profile_for(host).display_name for host in hosts)


def _some(paths: list[str]) -> str:
    """Les premiers chemins, et combien il en reste."""
    more = f" et {len(paths) - _SHOWN} de plus" if len(paths) > _SHOWN else ""
    return ", ".join(paths[:_SHOWN]) + more


def _untouched(results: list[EmitResult], target: Path) -> str:
    """Les fichiers laissés tels quels parce qu'ils ne sont pas, ou plus, à Grimoire ; ``""`` s'il n'y en a pas."""
    from grimoire.hosts.detection import enabled_host_ids
    from grimoire.hosts.emitters.base import conflict_path

    enabled = enabled_host_ids(target)
    labels = sorted({label for r in results if r.host_id in enabled for label in r.skipped})
    if not labels:
        return ""
    paths = ", ".join(f'"{conflict_path(label)}"' for label in labels)
    return (
        f"modifiés à la main ou écrits par un autre outil, donc pas touchés : {', '.join(labels)}. "
        f"Pour les garder, ajoute à project-context.yaml `hosts: {{preserve: [{paths}]}}` ; "
        "pour les remplacer, lance `grimoire host sync --force`"
    )


def step_host_sync(state: _UpState, target: Path, *, dry_run: bool, blocked: bool) -> None:
    """Écrit les fichiers des assistants du projet, ou dit lesquels le seraient."""
    from grimoire.cli.cmd_up import NOT_INSTALLED, StepResult
    from grimoire.cli.install_report import counted
    from grimoire.hosts.collect import build_surface
    from grimoire.hosts.emitters import apply_plans, emitter_for
    from grimoire.hosts.sync import disabled_host_orphans, selected_host_ids

    if blocked:
        state.steps.append(StepResult("host_sync", "skipped", NOT_INSTALLED))
        return
    selected = selected_host_ids(target)
    names = _names(selected) or "aucun assistant"
    try:
        surface = build_surface(target)
        orphans = disabled_host_orphans(target, surface)
        emitters = [emitter for emitter in map(emitter_for, selected) if emitter is not None]
        results = apply_plans([e.plan(surface, target) for e in emitters], target, dry_run=dry_run, force=False)
    except (OSError, GrimoireError) as exc:
        state.steps.append(StepResult("host_sync", "failed", str(exc)))
        return

    untouched = _untouched(results, target)
    if untouched:
        state.steps.append(StepResult("host_sync", "warning" if dry_run else "failed", untouched))
        if dry_run:
            state.to_watch.append(untouched)
        return
    if orphans:
        left = [path for paths in orphans.values() for path in paths]
        state.to_watch.append(
            f"ce projet n'utilise pas {_names(list(orphans))}, mais ses fichiers sont là : {_some(left)}. "
            "Pour les retirer : grimoire host sync --prune-disabled"
        )

    kept = sorted({label for result in results for label in result.preserved})
    yours = f" ; laissés à toi : {_some(kept)}" if kept else ""
    written = sum(len(result.written) + len(result.removed) for result in results)
    if not dry_run and written:
        done = counted(written, "fichier mis à jour", "fichiers mis à jour") + f" pour {names}"
        state.steps.append(StepResult("host_sync", "done", done + yours))
        state.actions.append(done)
    elif dry_run and written:
        planned = counted(written, "fichier à mettre à jour", "fichiers à mettre à jour")
        state.steps.append(StepResult("host_sync", "planned", f"{planned} pour {names}{yours}"))
    elif dry_run and any(s.step in ("team", "refresh") and s.status == "planned" for s in state.steps):
        state.steps.append(StepResult("host_sync", "planned", f"suivront ceux de Grimoire, pour {names}{yours}"))
    else:
        state.steps.append(StepResult("host_sync", "done", f"déjà à jour pour {names}{yours}"))
