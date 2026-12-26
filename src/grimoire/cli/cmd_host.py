"""CLI ``grimoire host`` — projeter le projet sur les surfaces de chaque hôte.

Une seule description du projet (agents, compétences, commandes, gouvernance),
autant de rendus qu'il y a d'hôtes. ``sync`` écrit, ``status`` dit ce qui est
réellement exécuté par l'hôte courant, ``hook`` est le point d'entrée que les
configurations générées invoquent.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from grimoire.bridges.host import HostBridge
from grimoire.bridges.schemas import HostId
from grimoire.hosts import capability_probe, gemini_wire
from grimoire.hosts.capabilities import (
    GOVERNANCE_FUNCTIONS,
    GOVERNANCE_LABELS,
    HostProfile,
    ParityLevel,
    all_profiles,
    gaps_for,
    profile_for,
    resolve_host,
)
from grimoire.hosts.capability_matrix import build_capability_matrix, session_logs_status
from grimoire.hosts.capability_probe import local_probes_for
from grimoire.hosts.collect import build_surface, collect_commands, entry_agent_name
from grimoire.hosts.detection import alias_for_host, enabled_host_ids
from grimoire.hosts.emitters import (
    apply_plan,
    apply_plans,
    conflict_exits,
    emitter_for,
    owned_managed_paths,
    supported_hosts,
)
from grimoire.hosts.matrix import build_matrix
from grimoire.hosts.probe import probe_hosts
from grimoire.hosts.runtime import (
    cursor_fail_closed_output,
    cursor_fail_closed_reason,
    decode_hook_payload,
    gemini_fail_closed_reason,
    parse_event,
    payload_event_name,
    run_hook,
)
from grimoire.hosts.surface import Enforcement
from grimoire.hosts.sync import selected_host_ids

host_app = typer.Typer(help="Surfaces hôtes : agents, compétences, commandes et hooks par hôte.")
console = Console()
_err_console = Console(stderr=True)

_PROJECT_ROOT_OPTION = typer.Option(Path.cwd(), "--project-root", help="Racine du projet.", show_default=False)
_HOST_ALL_OPTION = typer.Option("all", "--host", help="claude | copilot | codex | cursor | gemini | opencode | kimi | zed | all | auto.")
_HOST_OPTION = typer.Option("auto", "--host", help="claude | copilot | codex | cursor | gemini | opencode | kimi | zed | all | auto.")
_DRY_RUN_OPTION = typer.Option(False, "--dry-run", help="Montrer sans écrire.")
_FORCE_OPTION = typer.Option(False, "--force", help="Écraser un fichier non généré occupant un chemin géré.")
_FORCE_HOST_OPTION = typer.Option(
    False, "--force-host", help="Synchroniser un hôte non activé (ignore `hosts.enabled`)."
)
_PRUNE_DISABLED_OPTION = typer.Option(
    False,
    "--prune-disabled",
    help="Supprimer les fichiers gérés des hôtes désactivés (opt-in, jamais par défaut).",
)
_HOOK_HOST_OPTION = typer.Option(..., "--host", help="Hôte appelant.")
_HOOK_EVENT_OPTION = typer.Option(..., "--event", help="Événement de cycle de vie.")
_HOOK_ROOT_OPTION = typer.Option(None, "--project-root", help="Racine du projet.")
_HOOK_DECISION_OPTION = typer.Option(None, "--decision", help="Décision explicite à exécuter.")
_RUN_SLUG_ARGUMENT = typer.Argument(..., help="Slug de la commande.")


def _get_fmt(ctx: typer.Context) -> str:
    """Output format from the root app's global ``-o/--output``."""
    return str((ctx.obj or {}).get("output", "text") or "text")


#: Ce que `host sync` dit d'un fichier qu'il n'écrase pas, selon la cause.
_CONFLICT_TEXT = {
    "edited": "fichier du kit modifié à la main depuis sa génération",
    "foreign": "fichier non généré",
    "unreadable": "fichier illisible",
}


@dataclass(slots=True)
class _HostStatus:
    """One host's answer to: does this project run here as it claims to?"""

    host: str
    display_name: str
    in_sync: bool
    pending: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    #: Cause de chaque conflit : ``edited`` (fichier du kit modifié depuis son émission),
    #: ``foreign`` (jamais écrit par le kit) ou ``unreadable``.
    conflict_causes: dict[str, str] = field(default_factory=dict)
    #: Hooks bloquants du projet que l'hôte refuse réellement (capture à l'appui).
    blocking_hooks: list[str] = field(default_factory=list)
    #: Hooks bloquants du projet que l'hôte déclenche sans refus prouvé (#1281) : écrits, consultatifs.
    advisory_blocking_hooks: list[str] = field(default_factory=list)
    unsupported_events: list[str] = field(default_factory=list)
    degradations: list[dict[str, str]] = field(default_factory=list)
    capability_gaps: list[str] = field(default_factory=list)
    agents_with_inferred_tools: list[str] = field(default_factory=list)
    #: Persona d'entrée retenue ; vide si le projet n'en veut aucune ou si la
    #: clé nomme un agent qui n'existe pas. La clé déclarée est gardée à part
    #: pour que l'écart soit visible.
    entry_agent: str = ""
    entry_agent_declared: str = ""
    #: Version d'hôte installée et preuve du frein qui la couvre (#876) ; vides si l'hôte n'est pas sondable.
    host_version: str = ""
    brake_proof: dict[str, Any] = field(default_factory=dict)
    #: Ce que l'utilisateur doit faire pour que l'hôte exécute les hooks du projet
    #: (Codex : approbation via /hooks) ; vide si l'hôte n'en demande pas ou si
    #: aucun hook n'est émis. Le kit ne lit pas cette approbation : il la rappelle.
    hook_approval: str = ""
    #: Dernières sondes de capacités locales (#1281, L7) : date, version, verdict. Informatif :
    #: seule une capture versée sous ``tests/fixtures/hosts/`` change une annonce.
    local_probes: list[dict[str, Any]] = field(default_factory=list)
    #: Matrice de capacités système par système et surface par surface (C4), dérivée du code :
    #: ``proven`` / ``unverified`` / ``degraded`` / ``unsupported``, rien de promu.
    capability_matrix: dict[str, Any] = field(default_factory=dict)
    #: Emplacement des journaux de session Copilot (Copilot seulement) : configuré ou non, jamais deviné.
    session_logs: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "host": self.host,
            "display_name": self.display_name,
            "in_sync": self.in_sync,
            "pending": self.pending,
            "conflicts": self.conflicts,
            "conflict_causes": self.conflict_causes,
            "blocking_hooks": self.blocking_hooks,
            "advisory_blocking_hooks": self.advisory_blocking_hooks,
            "unsupported_events": self.unsupported_events,
            "degradations": self.degradations,
            "capability_gaps": self.capability_gaps,
            "agents_with_inferred_tools": self.agents_with_inferred_tools,
            "entry_agent": self.entry_agent,
            "entry_agent_declared": self.entry_agent_declared,
            "host_version": self.host_version,
            "brake_proof": self.brake_proof,
            "hook_approval": self.hook_approval,
            "local_probes": self.local_probes,
            "capability_matrix": self.capability_matrix,
            "session_logs": self.session_logs,
        }


_STATE_STYLE = {"proven": "green", "unverified": "yellow", "degraded": "yellow", "unsupported": "red"}


def _matrix_lines(matrix: dict[str, Any]) -> list[str]:
    """La matrice de capacités en lignes Rich : un système, puis son état sur chaque surface."""
    if not matrix:
        return []
    labels = {s["id"]: s["label"] for s in matrix["surfaces"]}
    lines = ["  [bold]Capacités par système[/bold] (dérivées du code ; « prouvé » exige une capture, rien n'est promu) :"]
    for system in matrix["systems"]:
        lines.append(f"  {escape(system['label'])}")
        for surface_id, cell in system["cells"].items():
            style = _STATE_STYLE[cell["state"]]
            tail = f" — repli : {escape(cell['fallback'])}" if cell["fallback"] else ""
            lines.append(
                f"    [dim]{escape(labels[surface_id])}[/dim] [{style}]{cell['label']}[/{style}] — {escape(cell['detail'])}{tail}"
            )
    for problem in matrix["problems"]:
        lines.append(f"  [red]incohérence[/red] : {escape(problem)}")
    return lines


def _brake_status(host_id: HostId, *, probe: bool, project_root: Path | None = None) -> tuple[str, dict[str, Any]]:
    """``(version installée, preuve du frein)`` pour *host_id* (#876) ; ``("", {})`` si non sondable.

    ``probe`` lance la sonde si la version n'est couverte par aucune preuve. Une preuve n'est pas annoncée
    quand la configuration effective de l'hôte coupe les hooks (même verdict que ``contract_for``, #886).
    """
    from grimoire.hosts.capabilities import recorded_contract
    from grimoire.hosts.contract_probe import hooks_disabled_reason, installed_version, probe_host, proof_for

    version = installed_version(host_id)
    if not version:
        return "", {}
    if host_id is HostId.CLAUDE_CODE_CLI and (reason := hooks_disabled_reason(project_root)):
        return version, {"status": "unverified", "source": "", "version": version, "probed_at": "", "reason": reason}
    if recorded_contract(host_id).host_version == version:
        return version, {"status": "verified", "source": "fixtures", "version": version, "probed_at": ""}
    proof = proof_for(host_id, version)
    if proof is None and probe:
        proof = probe_host(host_id, version, project_root=project_root)
    if proof is None or (not proof.ok and not proof.probed_at):  # pas sondé (retenu, binaire absent) : ni prouvé ni réfuté
        why: dict[str, str] = {"reason": proof.reason} if proof is not None else {}
        return version, {"status": "unverified", "source": "", "version": version, "probed_at": "", **why}
    return version, {
        "status": "verified" if proof.ok else "failed",
        "source": "probe",
        "version": version,
        "probed_at": proof.probed_at,
        "reason": proof.reason,
    }


def _detected_host() -> HostId:
    return HostBridge().detect().host_id


def _resolve_targets(host: str, project_root: Path) -> list[HostId]:
    """Hôtes ciblés par *host*.

    ``"all"`` se filtre sur ``hosts.enabled`` (issue #177) — jamais la
    totalité des hôtes connus par défaut. ``"auto"`` reste la détection de
    l'hôte CLI courant (le processus qui appelle), une notion distincte de la
    déclaration projet, volontairement non filtrée.
    """
    key = host.strip().lower()
    if key == "all":
        return selected_host_ids(project_root)
    if key == "auto":
        detected = _detected_host()
        if emitter_for(detected) is None:
            console.print(
                "[yellow]Hôte non détecté[/yellow] — précisez `--host claude|copilot|codex|cursor|gemini|opencode|kimi|zed|all`."
            )
            raise typer.Exit(code=1)
        return [detected]
    resolved = resolve_host(key)
    if resolved is None or emitter_for(resolved) is None:
        console.print(f"[red]Hôte inconnu : {host}[/red]")
        raise typer.Exit(code=1)
    return [resolved]


@host_app.command("list")
def host_list(ctx: typer.Context) -> None:
    """Lister les hôtes connus et ce qu'ils savent exécuter."""
    detected = _detected_host()
    profiles = all_profiles()
    if _get_fmt(ctx) == "json":
        typer.echo(
            json.dumps(
                {"detected": detected.value, "hosts": [p.to_dict() for p in profiles]},
                indent=2,
                ensure_ascii=False,
            )
        )
        return
    table = Table(title="Hôtes connus")
    for column in ("Hôte", "Sous-agents", "Skills", "Commandes", "Hooks bloquants", "Permissions"):
        table.add_column(column)

    def mark(value: bool) -> str:
        return "[green]oui[/green]" if value else "[yellow]non[/yellow]"

    def mark_blocking(profile: HostProfile) -> str:
        # Un hôte qui documente des refus sans qu'aucune capture ne les prouve
        # (Codex, Cursor, Gemini, Copilot) est consultatif, pas « oui » (#1281).
        if not profile.enforces_blocking and profile.documented_blocking_events:
            return "[yellow]consultatif[/yellow]"
        return mark(profile.enforces_blocking)

    for profile in profiles:
        name = profile.display_name + (" [cyan](détecté)[/cyan]" if profile.host_id == detected else "")
        table.add_row(
            name,
            mark(profile.subagents_native),
            mark(profile.skills_native),
            mark(profile.commands_native),
            mark_blocking(profile),
            mark(profile.permissions_native),
        )
    console.print(table)


@host_app.command("surface")
def host_surface(ctx: typer.Context, project_root: Path = _PROJECT_ROOT_OPTION) -> None:
    """Afficher la description host-neutre du projet."""
    surface = build_surface(project_root)
    if _get_fmt(ctx) == "json":
        typer.echo(json.dumps(surface.to_dict(), indent=2, ensure_ascii=False))
        return
    console.print(f"[bold]{surface.project_name}[/bold] — standard {'gouverné' if surface.governed else 'non enrôlé'}")
    console.print(
        f"  agents {len(surface.agents)} · compétences {len(surface.skills)} · "
        f"commandes {len(surface.commands)} · hooks {len(surface.hooks)}"
    )
    for hook in surface.hooks:
        tag = "[red]bloquant[/red]" if hook.enforcement is Enforcement.BLOCKING else "[dim]indicatif[/dim]"
        console.print(f"  {hook.event.value} {tag} — {hook.rationale}")


@host_app.command("sync")
def host_sync(
    ctx: typer.Context,
    project_root: Path = _PROJECT_ROOT_OPTION,
    host: str = _HOST_OPTION,
    dry_run: bool = _DRY_RUN_OPTION,
    force: bool = _FORCE_OPTION,
    force_host: bool = _FORCE_HOST_OPTION,
    prune_disabled: bool = _PRUNE_DISABLED_OPTION,
) -> None:
    """Générer les surfaces d'un hôte (ou de tous) depuis le projet.

    Un ``--host`` explicite non activé (``hosts.enabled`` dans
    ``project-context.yaml``) est un refus nommé, sauf ``--force-host``
    (issue #177) : un hôte désactivé n'est jamais synchronisé sans le dire.
    """
    key = host.strip().lower()
    if key not in ("all", "auto"):
        resolved = resolve_host(key)
        known = resolved is not None and resolved in supported_hosts()
        refused = known and resolved not in enabled_host_ids(project_root) and not force_host
        if refused:
            assert resolved is not None  # narrowed by `known` above
            alias = alias_for_host(resolved)
            console.print(
                f"[red]Hôte {alias} non activé[/red] — ajoute-le à `hosts.enabled` dans "
                "project-context.yaml, ou relance avec --force-host."
            )
            raise typer.Exit(code=1)

    surface = build_surface(project_root)
    plans = []
    for host_id in _resolve_targets(host, project_root):
        emitter = emitter_for(host_id)
        if emitter is None:  # pragma: no cover - filtered by _resolve_targets
            continue
        plans.append(emitter.plan(surface, project_root))
    # Tous les hôtes dans une seule transaction : une panne laisse l'arbre comme il était.
    results = apply_plans(plans, project_root, dry_run=dry_run, force=force)

    pruned: list[str] = []
    if prune_disabled:
        enabled = enabled_host_ids(project_root)
        for host_id in supported_hosts():
            if host_id in enabled:
                continue
            emitter = emitter_for(host_id)
            if emitter is None:  # pragma: no cover - registry is complete
                continue
            plan = emitter.plan(surface, project_root)
            for path in owned_managed_paths(plan, project_root):
                label = path.resolve().relative_to(project_root.resolve()).as_posix()
                if not dry_run:
                    path.unlink()
                pruned.append(label)

    if _get_fmt(ctx) == "json":
        payload: dict[str, Any] = {"hosts": [r.to_dict() for r in results]}
        if surface.notes:
            # #1179 : le dépassement de plafond d'intégration, comme les autres
            # constats non bloquants, doit être lisible sans relancer `host surface`.
            payload["notes"] = list(surface.notes)
        if prune_disabled:
            payload["pruned"] = pruned
        typer.echo(json.dumps(payload, indent=2, ensure_ascii=False))
        raise typer.Exit(0 if all(r.ok for r in results) else 1)

    for note in surface.notes:
        console.print(f"[dim][!][/dim] {note}")

    action = "Écrirait" if dry_run else "Écrit"
    for result in results:
        console.print(f"[bold]{profile_for(result.host_id).display_name}[/bold]")
        console.print(f"  [green]{action}[/green] {len(result.written)} · inchangé {len(result.unchanged)}")
        for label in result.written:
            console.print(f"    [green][OK][/green] {label}")
        for label in result.skipped:
            cause = _CONFLICT_TEXT.get(result.conflicts.get(label, ""), "conflit")
            console.print(f"    [yellow][!][/yellow] {label} — {cause}, préservé ({conflict_exits([label])})")
        for label in result.preserved:
            console.print(f"    [dim]{label} — à l'utilisateur, non écrit[/dim]")
        for label in result.removed:
            console.print(f"    [yellow][-][/yellow] {label} — {'retirerait' if dry_run else 'retiré'} : la règle source n'existe plus")
        for degradation in result.degradations:
            console.print(f"    [dim]dégradé[/dim] {degradation.surface} — repli : {degradation.fallback}")
    if prune_disabled:
        prune_action = "Retirerait" if dry_run else "Retiré"
        console.print(f"[bold]Hôtes désactivés[/bold] — {prune_action} {len(pruned)} fichier(s) orphelin(s)")
        for label in pruned:
            console.print(f"    [yellow][-][/yellow] {label}")
    raise typer.Exit(0 if all(r.ok for r in results) else 1)


@host_app.command("status")
def host_status(
    ctx: typer.Context,
    project_root: Path = _PROJECT_ROOT_OPTION,
    host: str = _HOST_OPTION,
    probe: bool = typer.Option(False, "--probe", help="Sonder le frein de la version installée si aucune preuve ne la couvre."),
) -> None:
    """Comparer ce que le projet déclare à ce que l'hôte exécute vraiment."""
    surface = build_surface(project_root)
    payload: list[_HostStatus] = []
    for host_id in _resolve_targets(host, project_root):
        emitter = emitter_for(host_id)
        if emitter is None:  # pragma: no cover
            continue
        profile = profile_for(host_id)
        plan = emitter.plan(surface, project_root)
        pending = apply_plan(plan, project_root, dry_run=True)
        host_version, brake_proof = _brake_status(host_id, probe=probe, project_root=project_root)
        blocking = [h for h in surface.hooks if h.enforcement is Enforcement.BLOCKING]
        payload.append(
            _HostStatus(
                host=host_id.value,
                display_name=profile.display_name,
                in_sync=not pending.written and not pending.skipped and not pending.removed,
                pending=[*pending.written, *pending.removed],
                conflicts=list(pending.skipped),
                conflict_causes=dict(pending.conflicts),
                blocking_hooks=[h.event.value for h in blocking if profile.blocks(h.event)],
                advisory_blocking_hooks=[
                    h.event.value for h in blocking if profile.supports_event(h.event) and not profile.blocks(h.event)
                ],
                unsupported_events=[h.event.value for h in surface.hooks if not profile.supports_event(h.event)],
                degradations=[d.to_dict() for d in plan.degradations],
                capability_gaps=[g.surface for g in gaps_for(profile)],
                agents_with_inferred_tools=[a.name for a in surface.agents if a.tools_origin == "inferred"],
                entry_agent=(entry.name if (entry := surface.entry_agent()) else ""),
                entry_agent_declared=entry_agent_name(project_root),
                host_version=host_version,
                brake_proof=brake_proof,
                hook_approval=profile.hook_approval if plan.merges and surface.hooks else "",
                local_probes=local_probes_for(project_root, host_id),
                capability_matrix=build_capability_matrix(host_id, degradations=plan.degradations).to_dict(),
                session_logs=session_logs_status(project_root, host_id),
            )
        )

    # Orphelins d'un hôte désactivé (issue #177) — seulement pertinent quand on
    # regarde tous les hôtes ; un `--host <x>` explicite garde la forme JSON
    # historique (liste nue), pour ne rien casser côté consommateurs existants.
    orphans: list[dict[str, Any]] = []
    if host.strip().lower() == "all":
        enabled = enabled_host_ids(project_root)
        for host_id in supported_hosts():
            if host_id in enabled:
                continue
            emitter = emitter_for(host_id)
            if emitter is None:  # pragma: no cover - registry is complete
                continue
            plan = emitter.plan(surface, project_root)
            files = [
                p.resolve().relative_to(project_root.resolve()).as_posix()
                for p in owned_managed_paths(plan, project_root)
            ]
            if files:
                orphans.append({"host": host_id.value, "display_name": profile_for(host_id).display_name, "files": files})

    if _get_fmt(ctx) == "json":
        if host.strip().lower() == "all":
            typer.echo(
                json.dumps(
                    {"hosts": [item.to_dict() for item in payload], "orphans": orphans},
                    indent=2,
                    ensure_ascii=False,
                )
            )
        else:
            typer.echo(json.dumps([item.to_dict() for item in payload], indent=2, ensure_ascii=False))
        raise typer.Exit(0 if all(item.in_sync for item in payload) else 1)

    for note in surface.notes:
        console.print(f"[dim][!][/dim] {note}")

    for item in payload:
        state = "[green]à jour[/green]" if item.in_sync else "[yellow]désynchronisé[/yellow]"
        console.print(f"[bold]{item.display_name}[/bold] {state}")
        if item.pending:
            console.print(f"  {len(item.pending)} fichier(s) à régénérer — `grimoire host sync`")
        for label in item.conflicts:
            cause = _CONFLICT_TEXT.get(item.conflict_causes.get(label, ""), "conflit")
            console.print(f"  [yellow][!][/yellow] {label} — {cause}, au chemin géré")
        if item.brake_proof:
            proof = item.brake_proof
            when = f", sondé le {proof['probed_at']}" if proof.get("probed_at") else ""
            label = {"verified": "prouvé", "failed": "[red]sonde échouée[/red]", "unverified": "[yellow]non prouvé[/yellow]"}[proof["status"]]
            console.print(f"  frein PreToolUse {label} pour la version {proof['version']}{when}")
        for probe_line in _local_probe_lines(item.local_probes):
            console.print(f"  {probe_line}")
        if item.session_logs:
            console.print(f"  {escape(item.session_logs['message'])}")
        if len(payload) == 1:
            for matrix_line in _matrix_lines(item.capability_matrix):
                console.print(matrix_line)
        if item.hook_approval:
            console.print(f"  [yellow]hooks non exécutés sans approbation[/yellow] — {item.hook_approval} (non vérifiable par le kit)")
        if item.blocking_hooks:
            console.print(f"  hooks bloquants : {', '.join(item.blocking_hooks)}")
        if item.advisory_blocking_hooks:
            console.print(
                "  [yellow]hooks consultatifs[/yellow] (refus non prouvé sur cet hôte) : "
                + ", ".join(item.advisory_blocking_hooks)
            )
        if item.unsupported_events:
            console.print(f"  [yellow]non supporté par cet hôte[/yellow] : {', '.join(item.unsupported_events)}")
        for degradation in item.degradations:
            console.print(f"  [dim]dégradé[/dim] {degradation['surface']} — repli : {degradation['fallback']}")
        if item.agents_with_inferred_tools:
            console.print(
                "  [dim]frontière d'outils déduite (ajoutez `tools:` au fichier d'agent pour la fixer) :[/dim] "
                + ", ".join(item.agents_with_inferred_tools)
            )
        if item.entry_agent:
            console.print(f"  persona d'entrée : {item.entry_agent}")
        elif item.entry_agent_declared:
            console.print(
                f"  [yellow]persona d'entrée `{item.entry_agent_declared}` déclarée dans "
                "project-context.yaml, mais aucun agent ne porte ce nom[/yellow]"
            )
        else:
            console.print("  [dim]aucune persona d'entrée (agents.entry vide)[/dim]")
    for orphan in orphans:
        console.print(
            f"[dim]{orphan['display_name']} désactivé[/dim] — {len(orphan['files'])} fichier(s) orphelin(s) : "
            + ", ".join(orphan["files"])
            + " — `grimoire host sync --prune-disabled` pour les retirer"
        )
    raise typer.Exit(0 if all(item.in_sync for item in payload) else 1)


@host_app.command("matrix")
def host_matrix(
    ctx: typer.Context,
    project_root: Path = _PROJECT_ROOT_OPTION,
    host: str = _HOST_ALL_OPTION,
) -> None:
    """Matrice règle × hôte, calculée depuis ce que chaque émetteur écrit réellement.

    Sort en 1 si une règle n'est ni appliquée ni déclarée dégradée (`undeclared`),
    écrite pour un événement que l'hôte ne déclenche pas (`inert`) ou écrite sans sa portée (`misscoped`).
    """
    targets = tuple(_resolve_targets(host, project_root))
    matrix = build_matrix(project_root, targets)
    probes = {h.value: found for h in matrix.hosts if (found := local_probes_for(project_root, h))}
    if _get_fmt(ctx) == "json":
        typer.echo(json.dumps({**matrix.to_dict(), "local_probes": probes}, indent=2, ensure_ascii=False))
        raise typer.Exit(0 if matrix.ok and matrix.hosts else 1)
    if not matrix.hosts:
        console.print("[red]Aucun hôte activé[/red] : rien n'a été calculé.")
        raise typer.Exit(1)
    table = Table(title="Matrice règle × hôte")
    table.add_column("Règle")
    for host_id in matrix.hosts:
        table.add_column(profile_for(host_id).display_name)
    subjects = list(dict.fromkeys(c.subject for c in matrix.cells))
    for subject in subjects:
        row = [subject]
        for host_id in matrix.hosts:
            cell = next((c for c in matrix.for_host(host_id) if c.subject == subject), None)
            row.append("" if cell is None else (cell.status if cell.ok else f"[red]{cell.status}[/red]"))
        table.add_row(*row)
    console.print(table)
    for cell in matrix.failing:
        console.print(f"  [red][!][/red] {cell.host} {cell.subject} — {cell.status} : {cell.reason}")

    # État de chaque fonction de gouvernance, par hôte (GAO-parit-d-h-te-001) :
    # la matrice des règles dit ce que le rendu promet ; celle-ci dit ce que
    # l'hôte fait d'une fonction livrée ailleurs, et pourquoi.
    parity = Table(title="Fonctions de gouvernance × hôte")
    parity.add_column("Fonction")
    for host_id in matrix.hosts:
        parity.add_column(profile_for(host_id).display_name)
    styles = {
        ParityLevel.RICH: "[green]rich[/green]",
        ParityLevel.DEGRADED: "[yellow]degraded[/yellow]",
        ParityLevel.ABSENT: "[red]absent[/red]",
    }
    for function in GOVERNANCE_FUNCTIONS:
        row = [GOVERNANCE_LABELS[function]]
        for host_id in matrix.hosts:
            function_cell = matrix.function_for(host_id, function)
            row.append(styles.get(ParityLevel(function_cell.state), function_cell.state))
        parity.add_row(*row)
    console.print(parity)
    for field_cell in matrix.functions:
        if not field_cell.rich:
            console.print(
                f"  [dim]{field_cell.host} {field_cell.label} — {field_cell.state} : {field_cell.reason}[/dim]"
            )
    for host_value, found in probes.items():
        for probe_line in _local_probe_lines(found):
            console.print(f"  [dim]{host_value}[/dim] {probe_line}")
    raise typer.Exit(0 if matrix.ok else 1)


def _local_probe_lines(probes: list[dict[str, Any]]) -> list[str]:
    """Une ligne par sonde locale : date, version, verdict ; jamais une annonce. Champs échappés (markup rich)."""
    return [
        f"[dim]dernière sonde locale ({escape(str(p['host']))}) : {escape(str(p['probed_at']))}, "
        f"version {escape(str(p['host_version'] or 'inconnue'))}, verdict {escape(str(p['verdict']))} "
        "— non versée, ne change aucune annonce[/dim]"
        for p in probes
    ]


_CAPABILITIES_OPTION = typer.Option(
    False, "--capabilities", help="Détecter les hôtes installés (binaire, version) au lieu de sonder le disque."
)
_RUN_OPTION = typer.Option(
    False, "--run", help="Avec --capabilities : lancer UNE session par hôte (appels modèle payants) avec un hook témoin."
)
_YES_OPTION = typer.Option(False, "--yes", help="Avec --run : ne pas demander de confirmation (exigé hors terminal).")
_PROMOTE_OPTION = typer.Option(
    None, "--promote", help="Verser une capture vérifiée sous tests/fixtures/hosts/ (geste humain, clone du kit)."
)
_REPLACE_OPTION = typer.Option(
    False, "--replace", help="Avec --promote : remplacer une preuve pretooluse_deny d'une autre version."
)
_FIXTURES_ROOT_OPTION = typer.Option(
    None, "--fixtures-root", help="Dossier des fixtures d'hôte (défaut : <projet>/tests/fixtures/hosts)."
)
_TIMEOUT_OPTION = typer.Option(
    capability_probe.DEFAULT_TIMEOUT, "--timeout", help=f"Délai d'une session, en secondes (plafond {capability_probe.MAX_TIMEOUT})."
)


def _interactive() -> bool:
    """Un humain peut-il répondre à une confirmation ? (stdin et stdout reliés à un terminal)"""
    return sys.stdin.isatty() and sys.stdout.isatty()


def _probe_promote(ctx: typer.Context, capture: Path, project_root: Path, fixtures_root: Path | None, *, replace: bool) -> None:
    root = fixtures_root or project_root / "tests" / "fixtures" / "hosts"
    try:
        result = capability_probe.promote(capture, root, replace=replace)
    except capability_probe.PromotionRefusedError as exc:
        if _get_fmt(ctx) == "json":
            typer.echo(json.dumps({"promoted": False, "reason": str(exc)}, ensure_ascii=False))
        else:
            console.print(f"[red]Promotion refusée[/red] : {escape(str(exc))}")
        raise typer.Exit(1) from exc
    if _get_fmt(ctx) == "json":
        payload = {
            "promoted": True,
            "fixture": result.relpath,
            "manifest": str(result.manifest),
            "todo": list(result.instructions),
            "content": json.loads(result.content),
        }
        typer.echo(json.dumps(payload, indent=2, ensure_ascii=False))
        return
    console.print(f"[green]Capture versée[/green] : {escape(result.relpath)} ; manifeste mis à jour ({escape(str(result.manifest))})")
    console.print("Contenu versé, à relire avant tout commit :")
    console.print(result.content, markup=False, highlight=False)
    console.print("Rien n'est encore annoncé : reste à faire à la main, puis relire le diff :")
    for line in result.instructions:
        console.print(f"  - {escape(line)}")


def _confirm_run(plans: list[dict[str, Any]], *, yes: bool, timeout: int) -> None:
    """Montre ce que ``--run`` va faire et demande confirmation ; refuse hors terminal sans ``--yes``.

    Le plan part sur stderr : la sortie JSON de ``-o json`` reste lisible.
    """
    console = _err_console
    console.print(
        f"[bold]--run[/bold] lance {len(plans)} session(s) réelle(s), une par hôte : appels modèle payants, "
        f"avec vos identifiants, {timeout} s au plus chacune."
    )
    for plan in plans:
        flags = ", ".join(plan["auto_approve"]) or "aucun"
        model = plan["model"] or "défaut de l'hôte"
        console.print(f"  {escape(plan['display_name'])} : modèle {escape(model)} ; auto-approbation : {escape(flags)}")
        console.print(f"    variables transmises : {escape(', '.join(plan['env']) or 'aucune')}")
    console.print(
        "[dim]Les drapeaux ne valent que pour le projet jetable ; l'hôte garde votre HOME (lecture et écriture) "
        "et charge vos configurations globales.[/dim]"
    )
    if yes:
        return
    if not _interactive():
        console.print("[red]Confirmation impossible hors terminal[/red] : relancez avec --yes pour accepter ces sessions.")
        raise typer.Exit(2)
    if not typer.confirm("Lancer ces sessions ?", default=False):
        console.print("Rien n'a été lancé.")
        raise typer.Exit(1)


def _probe_capabilities(ctx: typer.Context, host: str, project_root: Path, *, run: bool, timeout: int, yes: bool) -> None:
    targets = capability_probe.select_targets(host)
    if not targets:
        known = ", ".join(t.key for t in capability_probe.TARGETS)
        reason = capability_probe.unprobeable_reason(host)
        detail = f" — {escape(reason)}" if reason else ""
        console.print(f"[red]Hôte non sondable : {escape(host)}[/red]{detail} (sondables : {known})")
        raise typer.Exit(1)
    detections = capability_probe.detect(targets, project_root)
    captures: list[dict[str, Any]] = []
    runnable = [d for d in detections if d.installed and d.version]
    if run and runnable:
        _confirm_run([capability_probe.session_plan(d.target, project_root) for d in runnable], yes=yes, timeout=timeout)
        for found in runnable:
            capture, path = capability_probe.run_probe(
                found.target, project_root, binary=found.binary, version=found.version, timeout=timeout
            )
            captures.append({"host": found.target.key, "path": str(path), "verdict": capture["verdict"], "reason": capture["reason"]})
    if _get_fmt(ctx) == "json":
        typer.echo(json.dumps({"hosts": [d.to_dict() for d in detections], "captures": captures}, indent=2, ensure_ascii=False))
        return
    table = Table(title="Capacités des hôtes installés")
    for column in ("Hôte", "Binaire", "Version", "Mode non interactif", "Dernière sonde locale"):
        table.add_column(column)
    for found in detections:
        last = found.to_dict()["last_probe"]
        summary = f"{last['probed_at']} ({last['host_version'] or '?'}, {last['verdict']})" if last else ""
        table.add_row(
            found.target.display_name,
            escape(Path(found.binary).name) if found.binary else "[dim]absent[/dim]",
            escape(found.version) if found.version else "[dim]—[/dim]",
            found.target.source,
            escape(summary) if last else "[dim]aucune[/dim]",
        )
    console.print(table)
    for item in captures:
        why = f" — {escape(str(item['reason']))}" if item["reason"] else ""
        console.print(f"  {item['host']} : verdict [bold]{escape(str(item['verdict']))}[/bold]{why} → {escape(item['path'])}")
    if not run:
        console.print("[dim]`--run` lance une session par hôte installé (appels modèle payants) ; rien n'est annoncé sans promotion.[/dim]")
    elif captures:
        console.print("Une capture `refused` se verse à la main : `grimoire host probe --promote <fichier>` depuis un clone du kit.")


@host_app.command("probe")
def host_probe(
    ctx: typer.Context,
    project_root: Path = _PROJECT_ROOT_OPTION,
    host: str = _HOST_ALL_OPTION,
    capabilities: bool = _CAPABILITIES_OPTION,
    run: bool = _RUN_OPTION,
    yes: bool = _YES_OPTION,
    promote: Path | None = _PROMOTE_OPTION,
    replace: bool = _REPLACE_OPTION,
    fixtures_root: Path | None = _FIXTURES_ROOT_OPTION,
    timeout: int = _TIMEOUT_OPTION,
) -> None:
    """Vérifier sur le disque que ce que chaque hôte doit appliquer l'est, à jour. N'écrit rien.

    Sort en 1 si un fichier émis manque, est périmé ou modifié à la main, si une règle n'est
    plus dans le fichier de l'hôte, ou si aucun hôte n'a pu être sondé (inconnu n'est pas OK).

    ``--capabilities`` détecte les hôtes installés (binaire, version) ; avec ``--run``, lance une
    session minimale par hôte avec un hook témoin qui refuse, après confirmation (``--yes`` hors
    terminal), et écrit la capture dans ``_grimoire-output/host-probes/<hôte>/``.
    ``--promote <fichier>`` verse une capture vérifiée.
    """
    if promote is not None:
        _probe_promote(ctx, promote, project_root, fixtures_root, replace=replace)
        return
    if run and not capabilities:
        console.print("[red]--run exige --capabilities[/red] (la sonde de disque ne lance rien).")
        raise typer.Exit(2)
    if capabilities:
        _probe_capabilities(ctx, host, project_root, run=run, timeout=timeout, yes=yes)
        return
    targets = tuple(_resolve_targets(host, project_root))
    report = probe_hosts(project_root, targets)
    if _get_fmt(ctx) == "json":
        typer.echo(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
        raise typer.Exit(0 if report.ok else 1)
    if not report.verified:
        console.print("[red]Aucun hôte activé[/red] : rien n'a été vérifié.")
        raise typer.Exit(1)
    for item in report.hosts:
        state = "[green]appliqué[/green]" if item.ok else "[red]non conforme[/red]"
        console.print(f"[bold]{item.display_name}[/bold] {state}")
        for file in item.files:
            if file.state == "user-owned":
                console.print(f"  [dim]{file.path} — à l'utilisateur, non livré par le kit[/dim]")
            elif not file.ok:
                console.print(f"  [red][!][/red] {file.path} — {file.state}{f' ({file.cause})' if file.cause else ''}")
        for probed in item.cells:
            if not probed.ok:
                why = probed.cell.reason or ("hooks coupés par `disableAllHooks` dans les réglages de l'hôte" if probed.disk == "disabled" else "")
                console.print(f"  [red][!][/red] {probed.cell.subject} — {probed.cell.status}/{probed.disk} {why}".rstrip())
    if not report.ok:
        console.print("`grimoire host sync` régénère ce qui manque ou est périmé ; un fichier modifié à la main reste préservé.")
        if report.conflicts:
            console.print(conflict_exits(list(report.conflicts)))
    raise typer.Exit(0 if report.ok else 1)


@host_app.command("run")
def host_run(
    slug: str = _RUN_SLUG_ARGUMENT,
    project_root: Path = _PROJECT_ROOT_OPTION,
) -> None:
    """Afficher le corps d'une commande (pour les hôtes sans commandes natives)."""
    for command in collect_commands(project_root):
        if command.slug == slug:
            typer.echo(command.body, nl=False)
            return
    console.print(f"[red]Commande inconnue : {slug}[/red]")
    raise typer.Exit(code=1)


@host_app.command("hook", context_settings={"ignore_unknown_options": True})
def host_hook(
    host: str = _HOOK_HOST_OPTION,
    event: str = _HOOK_EVENT_OPTION,
    project_root: Path | None = _HOOK_ROOT_OPTION,
    decision: str | None = _HOOK_DECISION_OPTION,
) -> None:
    """Exécuter une décision de gouvernance sur une charge utile de hook (stdin -> stdout).

    Sortie 0 quand un verdict est rendu : il est dans le JSON. Pour Gemini,
    une entrée injugeable ou une panne sur un événement bloquant sort en code 2
    avec la raison sur stderr (échec fermé, comme ``grimoire-hook``) ; sur les
    autres hôtes, une panne remonte comme avant.
    """
    host_id = resolve_host(host) or HostId.UNKNOWN
    parsed = parse_event(event, host_id=host_id)
    raw = sys.stdin.read() if not sys.stdin.isatty() else ""
    payload, payload_problem = decode_hook_payload(raw)
    wire_event = payload_event_name(payload, host_id)
    if parsed is None and wire_event:
        parsed = parse_event(wire_event, host_id=host_id)
    if refusal := cursor_fail_closed_reason(host_id, parsed, payload_problem):
        output = cursor_fail_closed_output(refusal, event or wire_event or "événement inconnu")
        typer.echo(json.dumps(output, ensure_ascii=False), nl=False)
        typer.echo(output["user_message"], err=True)
        raise typer.Exit(code=2)
    if refusal := gemini_fail_closed_reason(host_id, parsed, payload_problem):
        typer.echo(f"[Grimoire] hook Gemini en échec sur {event} ({refusal}) : action refusée par défaut.", err=True)
        raise typer.Exit(code=2)
    try:
        result, _decision, _hook_input = run_hook(
            payload, host_id=host_id, event=parsed, project_root=project_root, decision_id=decision
        )
    except Exception as exc:
        if host_id is not HostId.GEMINI_CLI:
            raise
        blocked_event = parsed if parsed in gemini_wire.BLOCKING_EVENTS else None
        cause = f"{type(exc).__name__}: {exc}"
        typer.echo(
            f"[Grimoire] hook Gemini en échec sur {event} ({cause}) : "
            f"{'action refusée par défaut' if blocked_event else 'action laissée passer (événement non bloquant)'}.",
            err=True,
        )
        if blocked_event is not None:
            raise typer.Exit(code=2) from exc
        result = {}
    typer.echo(json.dumps(result, ensure_ascii=False), nl=False)


@host_app.command("handoff")
def host_handoff(
    project_root: Path = _PROJECT_ROOT_OPTION,
    task: str = typer.Option("", "--task", help="Tâche à reprendre (défaut : la tâche active du projet)."),
    session_id: str = typer.Option("", "--session-id", help="Session dont lire le dernier message (défaut : GRIMOIRE_SESSION_ID, sinon la plus récente)."),
) -> None:
    """Écrire la capsule de reprise maintenant et imprimer la ligne pour repartir en session neuve.

    La capsule (~1 500 caractères : objectif, fichiers touchés, dernier test, branche et PR,
    prochaine étape) est celle que le hook PreCompact écrit ; une session neuve ouverte sur
    la même tâche la reçoit au démarrage, dans les 24 h.
    """
    from grimoire.core.command_line import join_command
    from grimoire.core.standard_state import current_session_id, is_standard_enrolled, resolve_active_task
    from grimoire.hosts.decisions.resume_capsule import capsule_path, latest_memory_session, write_capsule
    from grimoire.hosts.events import HookEvent

    if not is_standard_enrolled(project_root):
        console.print("[red]Projet non gouverné : pas de capsule de reprise (grimoire standard init).[/red]")
        raise typer.Exit(code=1)
    sid = session_id.strip() or current_session_id() or latest_memory_session(project_root)
    task_id = task.strip() or resolve_active_task(project_root, session_id=sid).task_id
    from grimoire.hosts.decisions._shared import HookInput
    from grimoire.hosts.decisions.context_capsule import decide_context_capsule

    decision = decide_context_capsule(
        HookInput(event=HookEvent.PRE_COMPACT, project_root=project_root, session_id=sid)
    )
    if not decision.context:
        console.print("[red]Rien à écrire : aucune capsule n'a pu être assemblée.[/red]")
        raise typer.Exit(code=1)
    try:
        dest = write_capsule(project_root, task_id, decision.context, session_id=sid)
    except OSError as exc:
        console.print(f"[red]Capsule non écrite : {type(exc).__name__}: {exc}[/red]")
        raise typer.Exit(code=1) from exc
    rel = capsule_path(project_root, task_id).relative_to(project_root).as_posix()
    typer.echo(f"Capsule écrite : {dest} ({dest.stat().st_size} octets)")
    prompt = f"Reprise de la tâche {task_id} : lis {rel} (état de reprise) puis continue sans refaire ce qui est fait."
    typer.echo("Pour repartir dans une session neuve :")
    typer.echo(join_command("claude", prompt))
