"""``grimoire upgrade-flow`` — updating a project is a flow, not a bare `up` (issue #490).

Named ``upgrade-flow`` rather than ``upgrade``: that name is already taken
by :mod:`grimoire.cli.cmd_upgrade` (the v2 → v3 structure migration). Two
unrelated meanings of "upgrade" needed two commands, not one overloaded one.

``run`` drives ``registry/blueprints/project-upgrade.blueprint.json``
through the real flow engine (:mod:`grimoire.flows.engine`) — the same
primitives ``grimoire flow run``/``resume`` expose for any blueprint. Its
default, ``--executor interactive``, submits each mechanical/proposal
node's output *itself*, calling straight into
:mod:`grimoire.tools.project_upgrade` — no LLM involved, because none of
backup/preview/apply/orphans or the three proposal-writers need judgment to
execute (the judgment is "which proposal to write", not "how to write a
proposal"). ``--executor dispatch`` instead delegates every node to the
provider cascade, exactly like ``grimoire flow run --executor dispatch``
would for this same blueprint file — useful when a host wants a model to
attempt ad hoc remediation beyond what the mechanical default does. At the
``destructive`` checkpoint node the flow stops, undecided, unless there is
nothing to remove: this command never submits a ``checkpoint_decision`` on
anyone's behalf.

``probe-hook``, ``orphans``, ``backup``, ``preview``, ``apply``, ``propose``
and ``check`` are the utility subcommands the blueprint's own acceptance
commands invoke (``python -m grimoire upgrade-flow check <node>``) — they
are not a second implementation, they call the exact same
:mod:`grimoire.tools.project_upgrade` functions ``run`` uses as its
interactive node handlers.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console
from rich.markup import escape

from grimoire.core.exceptions import GrimoireRuntimeError

console = Console(stderr=True)

upgrade_flow_app = typer.Typer(
    help=(
        "Mettre à jour un projet comme un flow, pas un `up` nu : sauvegarde, aperçu, "
        "orphelins, application, propositions, vérification.\n\n"
        "Ordre des 9 nœuds (`run` les exécute dans cet ordre, jamais un autre) : "
        "backup -> preview -> orphans -> apply -> overrides -> memory -> needs-hosts "
        "-> verify -> destructive.\n\n"
        "Trois catégories :\n"
        "V0 (mécanique, appliqué directement) : backup, preview, orphans, apply, verify.\n"
        "V1 (jugement, ne fait jamais qu'écrire une proposition — jamais l'artefact) : "
        "overrides, memory, needs-hosts.\n"
        "V2 (checkpoint humain) : destructive — s'il y a quelque chose à retirer, `run` s'y "
        "arrête, non décidé ; personne ne soumet de décision à la place d'un humain.\n\n"
        "Sauvegarde : tarball + manifeste mémoire sous "
        "`_archive/<date>-pre-<version>/` à la racine du projet (jamais écrasés — un "
        "second `backup` le même jour dont le contenu a changé prend un suffixe "
        "`-2`, `-3`, …)."
    ),
    no_args_is_help=False,
)

_PROJECT_ROOT = Annotated[Path, typer.Option("--project-root", help="Racine du projet cible.")]
_JSON_OPTION = Annotated[bool, typer.Option("--json", help="Sortie JSON.")]


def _fmt(ctx: typer.Context, *, json_flag: bool = False) -> str:
    return "json" if json_flag or (ctx.obj or {}).get("output") == "json" else "text"


def _fail(ctx: typer.Context, message: str, *, json_flag: bool = False) -> None:
    if _fmt(ctx, json_flag=json_flag) == "json":
        typer.echo(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    else:
        console.print(f"[red]refusé[/red] : {message}")
    raise typer.Exit(1)


def set_aside_line(count: int, folder: str) -> str:
    old = f"{count} anciens fichiers du kit rangés" if count > 1 else "1 ancien fichier du kit rangé"
    return f"{old} dans {folder}"


def _tarball(outputs: dict[str, dict[str, Any]]) -> str | None:
    return (outputs.get("backup") or {}).get("tarball")


def _undoable(outputs: dict[str, dict[str, Any]]) -> bool:
    """``grimoire update --undo`` a de quoi revenir en arrière (faux après une relance à version égale)."""
    return bool((outputs.get("backup") or {}).get("undoable"))


def _moved(outputs: dict[str, dict[str, Any]]) -> list[str]:
    """Ce que cette exécution a rangé, et elle seule."""
    return (outputs.get("orphans") or {}).get("moved") or []


def _print_moved(root: Path, moved: list[str]) -> None:
    from grimoire.tools.project_upgrade import archive_root

    if moved:
        folder = archive_root(root).relative_to(root).as_posix()
        console.print(set_aside_line(len(moved), f"{folder}/orphans/"), soft_wrap=True)


def _fail_run(
    ctx: typer.Context,
    message: str,
    *,
    json_flag: bool,
    run_id: str,
    done: list[str],
    failed_node: str,
    root: Path,
    outputs: dict[str, dict[str, Any]],
) -> None:
    """Même contrat que :func:`_fail`, mais pour un échec DANS la boucle de
    `run` (issue #506, PR B) : un nœud qui lève ou qu'`engine.resume` refuse
    perdait jusqu'ici tout ce que la boucle savait déjà — `done` et le nœud
    fautif ne survivaient pas à `_fail`, qui ne prend qu'un message. Un
    consommateur JSON (le cockpit) n'a alors aucun moyen de distinguer
    « rien n'a tourné » de « huit nœuds sur neuf ont réussi » : il ne voit
    qu'un texte d'erreur, jamais où s'arrêter dans le déroulé.

    *outputs* : ce que les nœuds passés ont rendu. L'échec dit quand même où
    est la sauvegarde (panne réelle du 2026-09-17 : `backupPath: null` côté
    cockpit alors que `backup` avait réussi) et ce qui a déjà été rangé :
    la reprise, elle, n'aura plus rien à ranger, donc plus rien à en dire.
    """
    moved = _moved(outputs)
    if _fmt(ctx, json_flag=json_flag) == "json":
        typer.echo(json.dumps(
            {
                "ok": False,
                "error": message,
                "run_id": run_id,
                "done": list(done),
                "failed_node": failed_node,
                "backup_path": _tarball(outputs),
                "undoable": _undoable(outputs),
                "moved": moved,
            },
            ensure_ascii=False,
        ))
    else:
        console.print(f"[red]refusé[/red] : {message}")
        _print_moved(root, moved)
    raise typer.Exit(1)


# ── utility subcommands — also what the blueprint's own acceptances call ────


@upgrade_flow_app.command("backup")
def upgrade_flow_backup(ctx: typer.Context, project_root: _PROJECT_ROOT = Path(), json_flag: _JSON_OPTION = False) -> None:
    """Tarball + manifeste SHA-256 de la mémoire, sous `_archive/<date>-pre-<version>/`."""
    from grimoire.tools.project_upgrade import backup_project

    result = backup_project(project_root.resolve())
    if _fmt(ctx, json_flag=json_flag) == "json":
        typer.echo(json.dumps({"ok": True, **result.to_dict()}, ensure_ascii=False))
        return
    console.print(f"[green]OK[/green] tarball : {result.tarball} ({result.tarball_entries} entrée(s))")
    console.print(f"[green]OK[/green] manifeste : {result.manifest} ({result.memory_files} fichier(s))")


@upgrade_flow_app.command("preview")
def upgrade_flow_preview(ctx: typer.Context, project_root: _PROJECT_ROOT = Path(), json_flag: _JSON_OPTION = False) -> None:
    """`up --dry-run` + `host sync --dry-run`, écrits dans `_grimoire-output/upgrade/<date>/preview.md`."""
    from grimoire.tools.project_upgrade import preview_upgrade

    result = preview_upgrade(project_root.resolve())
    if _fmt(ctx, json_flag=json_flag) == "json":
        typer.echo(json.dumps({"ok": True, **result.to_dict()}, ensure_ascii=False))
        return
    console.print(f"[green]OK[/green] aperçu écrit : {result.report_path}")


@upgrade_flow_app.command("apply")
def upgrade_flow_apply(ctx: typer.Context, project_root: _PROJECT_ROOT = Path(), json_flag: _JSON_OPTION = False) -> None:
    """`grimoire up`, puis `doctor -o json` et le hook SessionStart rejoué comme acceptance."""
    from grimoire.tools.project_upgrade import apply_upgrade

    result = apply_upgrade(project_root.resolve())
    if _fmt(ctx, json_flag=json_flag) == "json":
        typer.echo(json.dumps({"ok": result.ok, **result.to_dict()}, ensure_ascii=False))
    elif result.ok:
        if result.repairs_proposed:
            console.print(
                f"[green]OK[/green] mis à niveau, {result.repairs_proposed} défaut(s) préexistant(s) en proposition "
                "(`grimoire proposals list`)"
            )
        else:
            console.print("[green]OK[/green] up appliqué, doctor vert, hook sans erreur")
    else:
        console.print(f"[red]La mise à niveau n'est pas acceptée[/red] : {escape(result.reason)}", soft_wrap=True)
    if not result.ok:
        raise typer.Exit(1)


@upgrade_flow_app.command("probe-hook")
def upgrade_flow_probe_hook(
    ctx: typer.Context,
    project_root: _PROJECT_ROOT = Path(),
    host: Annotated[str, typer.Option("--host", help="Hôte dont le hook est rejoué.")] = "claude",
    json_flag: _JSON_OPTION = False,
) -> None:
    """Rejoue le hook SessionStart et refuse si sa réponse porte une mention d'erreur (régression #423)."""
    from grimoire.tools.project_upgrade import probe_hook

    result = probe_hook(project_root.resolve(), host=host)
    if _fmt(ctx, json_flag=json_flag) == "json":
        typer.echo(json.dumps({"ok": result.ok, **result.to_dict()}, ensure_ascii=False))
    else:
        tag = "[green]OK[/green]" if result.ok else "[red]FAIL[/red]"
        console.print(f"{tag} {result.detail}")
    if not result.ok:
        raise typer.Exit(1)


@upgrade_flow_app.command("orphans")
def upgrade_flow_orphans(
    ctx: typer.Context,
    project_root: _PROJECT_ROOT = Path(),
    apply_flag: Annotated[bool, typer.Option("--apply", help="Archive réellement les orphelins (sinon : liste seule).")] = False,
    json_flag: _JSON_OPTION = False,
) -> None:
    """Liste les agents/wrappers que le kit installé ne livre plus ; `--apply` les déplace vers `_archive/.../orphans/` (jamais de suppression)."""
    from grimoire.tools.project_upgrade import archive_orphans, find_orphans

    root = project_root.resolve()
    report = find_orphans(root)
    moved: list[str] = []
    if apply_flag and report.orphans:
        moved = archive_orphans(root, report)

    if _fmt(ctx, json_flag=json_flag) == "json":
        typer.echo(json.dumps({"ok": True, "orphans": report.to_dict()["orphans"], "kept": report.to_dict()["kept"], "archived": moved}, ensure_ascii=False))
        return
    for kept in report.kept:
        console.print(f"[yellow]Laissé en place (modifié ou ajouté par le projet) :[/yellow] {kept}")
    if not report.orphans:
        console.print("[green]Aucun orphelin.[/green]")
        return
    for orphan in report.orphans:
        console.print(f"  {orphan.name} : {', '.join(str(p) for p in orphan.paths)}")
    if apply_flag:
        console.print(f"[green]OK[/green] {len(moved)} fichier(s) archivé(s)")
    else:
        console.print(f"[yellow]{len(report.orphans)} orphelin(s)[/yellow] — relance avec --apply pour archiver")


@upgrade_flow_app.command("propose")
def upgrade_flow_propose(
    ctx: typer.Context,
    node: Annotated[str, typer.Argument(help="overrides | memory | needs-hosts")],
    project_root: _PROJECT_ROOT = Path(),
    json_flag: _JSON_OPTION = False,
) -> None:
    """Écrit les propositions (jamais l'artefact) du nœud de jugement nommé."""
    from grimoire.proposal_words import proposal_words
    from grimoire.tools.project_upgrade import propose_memory_links, propose_needs_hosts, propose_override_migrations

    handlers = {
        "overrides": propose_override_migrations,
        "memory": propose_memory_links,
        "needs-hosts": propose_needs_hosts,
    }
    handler = handlers.get(node)
    if handler is None:
        _fail(ctx, f"nœud de jugement inconnu : {node!r} (attendu : {', '.join(handlers)})", json_flag=json_flag)
        return

    proposals = handler(project_root.resolve())
    if _fmt(ctx, json_flag=json_flag) == "json":
        typer.echo(json.dumps({"ok": True, "proposals": [p.slug for p in proposals]}, ensure_ascii=False))
        return
    if not proposals:
        console.print("[green]Rien à proposer.[/green]")
        return
    for proposal in proposals:
        console.print(f"  {proposal.slug} : {escape(proposal_words(proposal)[0])}")


@upgrade_flow_app.command("verify")
def upgrade_flow_verify(ctx: typer.Context, project_root: _PROJECT_ROOT = Path(), json_flag: _JSON_OPTION = False) -> None:
    """Recompare le manifeste mémoire pris par `backup` ; seuls les écarts attendus (config.yaml) sont tolérés."""
    from grimoire.tools.project_upgrade import latest_backup_manifest, verify_upgrade

    root = project_root.resolve()
    manifest = latest_backup_manifest(root)
    try:
        result = verify_upgrade(root, manifest)
    except GrimoireRuntimeError as exc:
        _fail(ctx, str(exc), json_flag=json_flag)
        return

    if _fmt(ctx, json_flag=json_flag) == "json":
        typer.echo(json.dumps({"ok": result.ok, **result.to_dict()}, ensure_ascii=False))
    elif result.ok:
        console.print(f"[green]OK[/green] rapport : {result.report_path}")
        if result.live_diffs:
            console.print(f"[dim]état vivant réécrit par une session (toléré) : {list(result.live_diffs)}[/dim]")
    else:
        console.print(f"[red]anomalie[/red] {result.summary()}")
    if not result.ok:
        raise typer.Exit(1)


# ── check — the blueprint's own acceptance commands ─────────────────────────


def _check_backup(root: Path) -> tuple[bool, str]:
    from grimoire.tools.project_upgrade import backup_project

    result = backup_project(root)
    ok = result.tarball.is_file() and result.manifest.is_file()
    return ok, f"tarball={result.tarball.is_file()} manifest={result.manifest.is_file()}"


def _check_preview(root: Path) -> tuple[bool, str]:
    from grimoire.tools.project_upgrade import run_output_dir

    report = run_output_dir(root) / "preview.md"
    return report.is_file(), str(report)


def _check_apply(root: Path) -> tuple[bool, str]:
    from grimoire.tools.project_upgrade import apply_upgrade

    result = apply_upgrade(root)
    return result.ok, f"doctor_failures={list(result.doctor_failures)} hook_ok={result.hook.ok}"


def _check_orphans(root: Path) -> tuple[bool, str]:
    from grimoire.tools.project_upgrade import find_orphans

    report = find_orphans(root)
    return not report.orphans, f"orphans={report.names}"


def _check_proposed(artifact_type: str) -> Any:
    def _check(root: Path) -> tuple[bool, str]:
        from grimoire.proposals import list_proposals

        proposals = [p for p in list_proposals(root) if p.artifact_type == artifact_type]
        # Rien à proposer est un succès légitime — l'acceptance ne juge que
        # "la proposition existe si l'état du projet en réclame une", jamais
        # "il doit toujours y en avoir au moins une".
        return True, f"{len(proposals)} proposition(s) `{artifact_type}`"

    return _check


def _check_verify(root: Path) -> tuple[bool, str]:
    from grimoire.tools.project_upgrade import latest_backup_manifest, verify_upgrade

    manifest = latest_backup_manifest(root)
    try:
        result = verify_upgrade(root, manifest)
    except GrimoireRuntimeError as exc:
        return False, str(exc)
    return result.ok, result.summary()


_CHECKS: dict[str, Any] = {
    "backup": _check_backup,
    "preview": _check_preview,
    "apply": _check_apply,
    "orphans": _check_orphans,
    "overrides": _check_proposed("override-migration"),
    "memory": _check_proposed("memory-link"),
    "needs-hosts": _check_proposed("needs-hosts"),
    "verify": _check_verify,
}


@upgrade_flow_app.command("check")
def upgrade_flow_check(
    ctx: typer.Context,
    node: Annotated[str, typer.Argument(help="Node id du blueprint project-upgrade.")],
    project_root: _PROJECT_ROOT = Path(),
) -> None:
    """Ré-exécute l'acceptance mécanique du nœud nommé — sortie 0/1, c'est ce que les nœuds du blueprint invoquent."""
    check_fn = _CHECKS.get(node)
    if check_fn is None:
        console.print(f"[red]node inconnu[/red] : {node!r}")
        raise typer.Exit(1)
    ok, detail = check_fn(project_root.resolve())
    tag = "[green]OK[/green]" if ok else "[red]FAIL[/red]"
    console.print(f"{tag} {node} : {detail}")
    if not ok:
        raise typer.Exit(1)


# ── review — read-only context for a human deciding what `run` left pending ──


def _pending_checkpoint_plan(root: Path, last_run: dict[str, Any]) -> dict[str, Any] | None:
    """Le plan de retrait inscrit dans le challenge ouvert du checkpoint ``destructive`` (W2-11), lecture seule."""
    from grimoire.flows.attestation import CheckpointJournal

    challenge = CheckpointJournal(root / "_grimoire-runtime-output" / "flows", str(last_run.get("runId", ""))).open_challenge(
        "destructive"
    )
    plan = (challenge or {}).get("plan")
    return plan if isinstance(plan, dict) else None


@upgrade_flow_app.command("review")
def upgrade_flow_review(
    ctx: typer.Context,
    project_root: _PROJECT_ROOT = Path(),
    json_flag: _JSON_OPTION = False,
) -> None:
    """Contexte prêt à coller pour décider ce qu'un `run` a laissé en attente (issues #490/#506/#510).

    Lecture seule : n'accepte, ne refuse, ni ne lance jamais rien elle-même —
    rassemble ce qu'un humain (ou le skill `upgrade-review`) doit lire avant
    de décider : écart d'outil (`grimoire.tools.project_health.tool_version_gap`,
    issue #515), dernier run `project-upgrade`
    (`grimoire.tools.flow_runs.list_flow_runs` — le même mécanisme que le badge
    « checkpoint destructif en attente » du cockpit, jamais réimporté) et
    propositions en attente (`grimoire.proposals.list_proposals`, lecture pure
    du disque : `sync=False`, jamais un déclenchement de ledger ici).

    Refuse de tourner si l'outil CLI qui l'exécute est plus ancien que le kit
    aligné du projet : un outil en retard peut ne pas connaître les mêmes
    catégories de proposition que celles déjà écrites par un kit plus récent,
    et une décision prise avec le mauvais vocabulaire vaut moins que pas de
    décision. Jamais de décision soumise ici, sur `--json` ou pas :
    `grimoire proposals accept|reject <slug>` et
    `grimoire flow resume <run_id> --result <fichier.json>` restent les deux
    seules portes.
    """
    from grimoire.proposal_words import proposal_words
    from grimoire.proposals import list_proposals
    from grimoire.tools.flow_runs import list_flow_runs
    from grimoire.tools.project_health import tool_version_gap

    root = project_root.resolve()
    gap = tool_version_gap(root)
    if gap is not None and gap["outdated"]:
        _fail(
            ctx,
            f"outil grimoire {gap['installed']} plus ancien que le kit du projet {gap['aligned']} : "
            "lance `grimoire self update` avant de revoir les décisions "
            "— un outil en retard peut ignorer des catégories de proposition qu'un kit plus récent écrit déjà.",
            json_flag=json_flag,
        )
        return

    # Une mise à jour plus ancienne peut attendre alors que la dernière est terminée.
    runs = list_flow_runs(root, blueprint_id="project-upgrade", limit=1000)
    waiting = next((r for r in runs if r.get("currentNode") == "destructive"), None)
    last_run = waiting or (runs[0] if runs else None)
    checkpoint_pending = waiting is not None
    proposals = [p for p in list_proposals(root, sync=False) if p.status == "pending"]
    checkpoint_plan = _pending_checkpoint_plan(root, last_run) if checkpoint_pending and last_run else None

    payload: dict[str, Any] = {
        "ok": True,
        "tool_version": gap,
        "last_run": last_run,
        "checkpoint_pending": checkpoint_pending,
        "checkpoint_plan": checkpoint_plan,
        "pending_proposals": [p.to_dict() for p in proposals],
    }
    if _fmt(ctx, json_flag=json_flag) == "json":
        typer.echo(json.dumps(payload, ensure_ascii=False))
        return

    console.print("[bold]Revue de mise à jour — contexte[/bold]")
    if gap is not None:
        console.print(f"Outil : grimoire {gap['installed']} — kit aligné {gap['aligned']} (à jour)")
    if last_run is None:
        console.print("Aucun run `project-upgrade` connu.")
    else:
        console.print(
            f"Dernier run `project-upgrade` : {last_run['runId']} — statut {last_run.get('status')}, "
            f"nœud courant {last_run.get('currentNode')}"
        )
        if checkpoint_pending:
            console.print(
                "[yellow]checkpoint destructif en attente[/yellow] — décider avec "
                f"`grimoire flow resume {last_run['runId']} --result <fichier.json>` "
                "(`{\"pins\": {\"out\": {\"contract\": \"upgrade-complete\"}}, "
                "\"checkpoint_decision\": \"approve\"|\"reject\", \"checkpoint_reason\": \"...\"}`) — "
                "un `approve` n'est accepté qu'attesté : soumis depuis la session d'hôte qui a présenté "
                "le checkpoint, après un tour humain de cette session"
            )
            if checkpoint_plan is not None:
                items = checkpoint_plan.get("items") or []
                console.print(
                    f"plan de retrait présenté : {len(items)} élément(s), empreinte "
                    f"{str(checkpoint_plan.get('sha256') or 'indisponible')[:12]} — la décision y est liée "
                    "(écart = `plan_drifted`, nouveau tour humain exigé)"
                    + ("".join(f"\n  - {i}" for i in items[:20]))
                )
    if not proposals:
        console.print("Aucune proposition en attente (`grimoire proposals list`).")
    else:
        console.print(f"{len(proposals)} proposition(s) en attente (`grimoire proposals accept|reject <slug>`) :")
        for p in proposals:
            console.print(f"  - {p.slug} : " + escape(". ".join(proposal_words(p))))


# ── run — drives the real flow engine ────────────────────────────────────────


def _pending_runs(engine: Any) -> list[tuple[str, bool]]:
    """Les mises à jour restées ouvertes, la plus récente d'abord : ``(run_id, est_un_aperçu)``."""
    found: list[tuple[str, str, bool]] = []
    for run_id in engine.list_run_ids():
        try:
            meta = engine.run_meta(run_id)
            waiting = engine.status(run_id, include_contract=False).current_node
        except Exception:  # un run illisible reste tel quel, il ne bloque pas la mise à jour
            waiting = None
        if waiting and meta.blueprint_id == "project-upgrade" and not meta.parent_run_id:
            found.append((meta.created_at, run_id, meta.preview))
    return [(run_id, preview) for _, run_id, preview in sorted(found, reverse=True)]


def _resumable_run(engine: Any, pending: list[tuple[str, bool]]) -> str | None:
    """La plus récente qu'on peut reprendre : ni un aperçu, ni un run dont le parcours a changé depuis."""
    for run_id, preview in pending:
        try:
            usable = not preview and engine.blueprint_drift(run_id) is None
        except Exception:  # parcours disparu ou illisible : on ne le reprend pas
            usable = False
        if usable:
            return run_id
    return None


def unfinished_update(root: Path) -> bool:
    """Une mise à jour restée en route avant la décision humaine : elle n'a pas abouti."""
    from grimoire.flows.engine import FlowEngine

    flows = root / "_grimoire-runtime-output" / "flows"
    if not flows.is_dir():
        return False
    engine = FlowEngine(kernel_root=flows.parent / "runtime", flows_root=flows, project_root=root)
    run_id = _resumable_run(engine, _pending_runs(engine))
    return run_id is not None and engine.status(run_id, include_contract=False).current_node != "destructive"


def _close_replaced(engine: Any, root: Path, run_ids: list[str]) -> None:
    """Ferme les anciennes mises à jour ouvertes, seulement quand il n'y a rien à retirer."""
    from grimoire.flows.attestation import project_plan

    for run_id in run_ids:
        plan = project_plan("upgrade-removals", root)  # relu à chaque fois : le disque a pu changer
        if plan.get("error") or plan["items"]:
            return
        try:
            engine.abort(run_id, reason="remplacée")
        except GrimoireRuntimeError as exc:
            console.print(f"[yellow]non fermée[/yellow] {run_id} : {exc}")


def _print_decision(run_id: str, plan: dict[str, Any] | None) -> None:
    """Ce qui serait supprimé, en entier, et le geste pour décider."""
    if plan is None or plan.get("error"):
        reason = (plan or {}).get("error") or "liste indisponible"
        console.print(f"Impossible de lister ce qui serait supprimé ({reason}).", markup=False)
    else:
        console.print("Il reste une décision à prendre. Voici ce qui serait supprimé :")
        for item in plan["items"]:
            console.print(f"  - {str(item).partition(':')[2]}", markup=False, highlight=False, soft_wrap=True)
    if plan is None or plan.get("error"):
        gesture = "corrige ce qui empêche la lecture, puis relance la mise à jour"
    else:
        gesture = "pour décider, lance /grimoire-upgrade-review dans Claude Code et réponds toi-même"
    console.print(f"Rien n'est supprimé sans toi : {gesture}. Mise à jour concernée : {run_id}", soft_wrap=True)


def _node_handlers(node_outputs: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """One handler per node this command can execute itself under ``--executor interactive``.

    Every node except the ``destructive`` checkpoint, which this command never
    decides (it only closes it when there is nothing to remove) — the
    loop in :func:`upgrade_flow_run` stops the moment ``contract.node_id``
    is not a key here. The dict's own order is documentation only; the real
    sequence — backup, preview, orphans (before ``apply``: a leftover
    orphan trips ``up``'s/``host sync``'s distinction guard, per the
    2026-09-11 migration report), apply, overrides, memory, needs-hosts,
    verify — comes from the blueprint's edges via ``topo_order``, never
    re-declared here.

    *node_outputs* is the same dict :func:`upgrade_flow_run`'s loop fills in
    as each node finishes — passed in here (rather than closed over from an
    enclosing scope) so ``_verify`` can read the exact manifest path
    ``backup`` produced *this run*, never a reconstructed guess (2026-09-17
    repro, kit 3.55.0: a hand-made archive already sitting in today's
    archive dir pushes ``backup``'s own manifest onto a ``-2`` suffix, and
    a hardcoded canonical name then finds nothing at all).
    """
    from grimoire.tools.project_upgrade import (
        apply_upgrade,
        archive_orphans,
        backup_project,
        find_orphans,
        latest_backup_manifest,
        preview_upgrade,
        propose_memory_links,
        propose_needs_hosts,
        propose_override_migrations,
        verify_upgrade,
    )

    def _backup(root: Path) -> dict[str, Any]:
        return backup_project(root).to_dict()

    def _preview(root: Path) -> dict[str, Any]:
        return preview_upgrade(root).to_dict()

    def _apply(root: Path) -> dict[str, Any]:
        # Never raises on refusal (issue #510, point 3): the caller
        # (`upgrade_flow_run`'s main loop) special-cases this one node's
        # failure to report `done`/`backup_path`/`state` instead of
        # discarding them the way `GrimoireRuntimeError` used to.
        return apply_upgrade(root).to_dict()

    def _orphans(root: Path) -> dict[str, Any]:
        report = find_orphans(root)
        return {**report.to_dict(), "moved": archive_orphans(root, report)}

    def _overrides(root: Path) -> dict[str, Any]:
        return {"proposals": [p.slug for p in propose_override_migrations(root)]}

    def _memory(root: Path) -> dict[str, Any]:
        return {"proposals": [p.slug for p in propose_memory_links(root)]}

    def _needs_hosts(root: Path) -> dict[str, Any]:
        return {"proposals": [p.slug for p in propose_needs_hosts(root)]}

    def _verify(root: Path) -> dict[str, Any]:
        # The literal path `backup` (already run earlier in this same loop,
        # per the fixed node order) reported — never recomputed. Falls back
        # to disk discovery only if `backup`'s own detail is somehow absent
        # (should not happen given the blueprint's fixed order, but a wrong
        # guess here must never be worse than the pre-fix behaviour).
        backup_manifest = (node_outputs.get("backup") or {}).get("manifest")
        manifest = Path(backup_manifest) if backup_manifest else latest_backup_manifest(root)
        result = verify_upgrade(root, manifest)
        if not result.ok:
            raise GrimoireRuntimeError(f"verify refusé : {result.summary()}")
        return result.to_dict()

    return {
        "backup": _backup,
        "preview": _preview,
        "apply": _apply,
        "orphans": _orphans,
        "overrides": _overrides,
        "memory": _memory,
        "needs-hosts": _needs_hosts,
        "verify": _verify,
    }


def _submit_envelope(contract: Any, detail: dict[str, Any]) -> dict[str, Any]:
    return {"pins": {pin.pin_id: {"contract": pin.contract, "detail": detail} for pin in contract.outputs}}


@upgrade_flow_app.command("run")
def upgrade_flow_run(
    ctx: typer.Context,
    project_root: _PROJECT_ROOT = Path(),
    dry_run: Annotated[bool, typer.Option("--dry-run", help="S'arrête après le nœud `preview` (backup + preview seuls).")] = False,
    executor: Annotated[str, typer.Option("--executor", help="interactive (défaut, mécanique) ou dispatch (cascade).")] = "interactive",
    json_flag: _JSON_OPTION = False,
) -> None:
    """Lance le blueprint `project-upgrade` — mécanique par défaut, jamais d'écriture au-delà de ce que chaque nœud documente.

    Neuf nœuds, toujours dans cet ordre (jamais un autre — orphans avant
    apply, jamais l'inverse, cf. la migration du 2026-09-11) :

    \b
    1. backup       (V0) tarball + manifeste mémoire, sous
                     `_archive/<date>-pre-<version>/` à la racine du projet
                     (jamais écrasés — suffixe `-2`, `-3`, … si le contenu a
                     changé depuis une snapshot déjà prise aujourd'hui).
    2. preview      (V0) `up --dry-run` + `host sync --dry-run`.
    3. orphans      (V0) archive les agents/wrappers qu'un kit antérieur a
                     laissés — jamais un agent encore livré, déclaré ou
                     surchargé par le projet.
    4. apply        (V0) `grimoire up` réel, puis `doctor` et le hook rejoué
                     comme acceptance.
    5. overrides    (V1) propose les migrations d'overrides en dérive —
                     n'écrit jamais l'override lui-même.
    6. memory       (V1) propose de raccorder les fiches mémoire orphelines.
    7. needs-hosts  (V1) propose de déclarer besoins/hôtes non résolus.
    8. verify       (V0) recompare le manifeste mémoire pris par `backup`.
    9. destructive  (V2) checkpoint humain — s'il y a quelque chose à
                     retirer, le flow s'arrête ici, non décidé ; sinon il se
                     termine seul (« rien à retirer » au journal).

    V0 = mécanique, appliqué directement par cette commande. V1 = jugement,
    ne fait jamais qu'écrire une proposition (`grimoire proposals accept`
    est la seule porte vers l'artefact). V2 = jamais décidé ici : cette
    commande ne soumet jamais de `checkpoint_decision` à la place d'un humain.
    Une mise à jour restée ouverte est reprise au lieu d'en créer une autre.
    `--dry-run` s'arrête plus tôt, juste après `preview`, et ferme son aperçu.
    """
    from grimoire.cli.update_undo import mark_update
    from grimoire.core.fsio import locked
    from grimoire.flows.engine import FlowEngine, log_repairs
    from grimoire.flows.executor import InteractiveNodeExecutor
    from grimoire.proposals import list_proposals
    from grimoire.tools.project_upgrade import bundled_blueprint_path

    if executor not in ("interactive", "dispatch"):
        _fail(ctx, f"--executor inconnu : {executor!r} (attendu : interactive, dispatch)", json_flag=json_flag)
        return
    if dry_run and executor == "dispatch":
        _fail(ctx, "--dry-run n'est pris en charge qu'avec --executor interactive", json_flag=json_flag)
        return

    root = project_root.resolve()
    blueprint = bundled_blueprint_path()
    # Un second lancement reprendrait l'exécution du premier en plein travail.
    try:
        ctx.with_resource(
            locked(root / "_grimoire-runtime-output" / "flows" / "upgrade-flow", timeout=0, keepalive=True)
        )
    except TimeoutError:
        _fail(
            ctx,
            "une mise à jour est déjà en cours sur ce projet : attends qu'elle finisse, puis relance",
            json_flag=json_flag,
        )
        return

    if executor == "dispatch":
        from grimoire.flows.dispatch_executor import run_with_dispatch

        try:
            dispatch_outcome = run_with_dispatch(FlowEngine(
                kernel_root=root / "_grimoire-runtime-output" / "runtime",
                flows_root=root / "_grimoire-runtime-output" / "flows",
                project_root=root,
            ), blueprint, project_root=root)
        except GrimoireRuntimeError as exc:
            _fail(ctx, str(exc), json_flag=json_flag)
            return
        if _fmt(ctx, json_flag=json_flag) == "json":
            typer.echo(json.dumps(dispatch_outcome.to_dict(), ensure_ascii=False))
        else:
            for note in dispatch_outcome.repaired:
                console.print(f"[yellow]réparé[/yellow] {dispatch_outcome.run_id} — {note}")
            console.print(f"[bold]{dispatch_outcome.run_id}[/bold] — {dispatch_outcome.status}")
        if dispatch_outcome.status == "blocked":
            raise typer.Exit(1)
        return

    engine = FlowEngine(
        kernel_root=root / "_grimoire-runtime-output" / "runtime",
        flows_root=root / "_grimoire-runtime-output" / "flows",
        project_root=root,
    )
    # Declared before `_node_handlers()` — `_verify`'s closure reads this
    # same dict to find the manifest `backup` actually wrote this run,
    # never a reconstructed path (2026-09-17 repro, kit 3.55.0).
    node_outputs: dict[str, dict[str, Any]] = {}
    handlers = _node_handlers(node_outputs)

    def _silent_executor() -> InteractiveNodeExecutor:
        return InteractiveNodeExecutor(json_output=False, stream=io.StringIO())

    pending = [] if dry_run else _pending_runs(engine)
    resumed = _resumable_run(engine, pending)
    #: Les nœuds déjà franchis par le run repris : rejoués pour de vrai (sauvegarde, `up`…), pas resoumis.
    replay: list[str] = []
    try:
        if resumed is None:
            wfi, contract = engine.run(blueprint, executor=_silent_executor(), preview=dry_run)
            run_id = wfi.id
        else:
            if held := engine.hold_reason(resumed):
                raise GrimoireRuntimeError(f"{held} : `grimoire orchestrate resume`, puis relance")
            view = engine.status(resumed)
            if view.contract is None:  # pause posée entre les deux lectures
                raise GrimoireRuntimeError(f"mise à jour {resumed} en pause : `grimoire orchestrate resume`, puis relance")
            run_id, contract, replay = resumed, view.contract, list(view.completed_nodes)
    except GrimoireRuntimeError as exc:
        _fail(ctx, str(exc), json_flag=json_flag)
        return

    done: list[str] = []
    stopped_at: str | None = None
    repairs_proposed = 0
    unfinished = resumed is not None and contract.node_id != "destructive"
    while True:
        node_id = replay[0] if replay else contract.node_id
        # Les nodes rejoués ne repassent pas par le moteur, seul à respecter la pause.
        if resumed and (held := engine.hold_reason(run_id)):
            _fail_run(
                ctx, f"{held} : `grimoire orchestrate resume`, puis relance",
                json_flag=json_flag, run_id=run_id, done=done, failed_node=node_id,
                root=root, outputs=node_outputs,
            )
            return
        if node_id not in handlers:
            stopped_at = node_id
            break
        if dry_run and node_id == "orphans":
            stopped_at = "orphans (--dry-run : arrêté après preview)"
            break
        try:
            detail = handlers[node_id](root)
        except GrimoireRuntimeError as exc:
            _fail_run(
                ctx, f"node {node_id} : {exc}", json_flag=json_flag, run_id=run_id, done=done, failed_node=node_id,
                root=root, outputs=node_outputs,
            )
            return
        if node_id == "apply":
            repairs_proposed = int(detail.get("repairs_proposed") or 0)
            if not detail.get("ok", True):
                # issue #510, point 3 — `apply` refusing after `up` already
                # ran leaves the project genuinely upgraded, just stuck: the
                # report and the JSON payload both say so explicitly, rather
                # than discarding `done`/the backup path the way raising
                # `GrimoireRuntimeError` (and `_fail`) used to.
                from grimoire.tools.project_upgrade import write_apply_failure_report

                backup_path = _tarball(node_outputs)
                report_path = write_apply_failure_report(root, detail, backup_path=backup_path)
                error = str(detail.get("reason") or "raison inconnue")
                if _fmt(ctx, json_flag=json_flag) == "json":
                    typer.echo(json.dumps(
                        {
                            "ok": False,
                            "run_id": run_id,
                            "done": done,
                            "stopped_at": "apply",
                            "state": "upgraded-but-failed",
                            "failing_checks": detail.get("failing_checks") or [],
                            "backup_path": backup_path,
                            "undoable": _undoable(node_outputs),
                            "moved": _moved(node_outputs),
                            "repairs_proposed": repairs_proposed,
                            "report_path": str(report_path),
                            "error": error,
                        },
                        ensure_ascii=False,
                    ))
                else:
                    control = ", ".join(detail.get("failing_checks") or []) or "apply"
                    console.print(
                        f"[red]anomalie[/red] mis à niveau, flow en échec sur {control} — "
                        f"terminé avant : {', '.join(done) or 'rien'} (rapport : {report_path})"
                    )
                    _print_moved(root, _moved(node_outputs))
                raise typer.Exit(1)
        # `node_outputs` (issue #510) garde le `detail` de chaque nœud déjà
        # exécuté — réutilisé ici (issue #506, PR B) pour retrouver le
        # tarball du nœud `backup` sur le chemin de succès aussi, sans
        # dupliquer sa capture : la même clé, la même forme, que le chemin de
        # refus d'`apply` ci-dessus.
        node_outputs[node_id] = detail
        tarball = detail.get("tarball") if node_id == "backup" and not dry_run else None
        if tarball and (seal := mark_update(root, Path(tarball), unfinished=unfinished)):
            ctx.call_on_close(seal)  # même en échec : `--undo` en a besoin
            node_outputs[node_id] = {**detail, "undoable": True}
        if replay:
            done.append(replay.pop(0))
            continue
        output = _submit_envelope(contract, detail)
        outcome = engine.resume(run_id, output=output, executor=_silent_executor(), allow_replay=False)
        log_repairs(run_id, outcome.repaired)
        if not outcome.ok:
            _fail_run(
                ctx, f"node {node_id} refusé : {list(outcome.faults)}",
                json_flag=json_flag, run_id=run_id, done=done, failed_node=node_id,
                root=root, outputs=node_outputs,
            )
            return
        done.append(node_id)
        if outcome.finished:
            stopped_at = None
            break
        if outcome.paused:
            _fail_run(
                ctx, f"pause en vigueur après le node {node_id} : {list(outcome.warnings)}",
                json_flag=json_flag, run_id=run_id, done=done, failed_node=node_id,
                root=root, outputs=node_outputs,
            )
            return
        assert outcome.contract is not None
        contract = outcome.contract

    plan: dict[str, Any] | None = None
    try:
        if dry_run:
            engine.abort(run_id, reason="aperçu terminé")  # un aperçu n'attend aucune décision
        elif stopped_at == "destructive":
            closed, plan = engine.close_if_nothing_to_remove(run_id, executor=_silent_executor())
            if closed:
                done.append("destructive")
                stopped_at = None
    except GrimoireRuntimeError as exc:
        _fail_run(
            ctx, str(exc), json_flag=json_flag, run_id=run_id, done=done, failed_node=str(stopped_at),
            root=root, outputs=node_outputs,
        )
        return
    if not dry_run:
        _close_replaced(engine, root, [other for other, _ in pending if other != run_id])

    if _fmt(ctx, json_flag=json_flag) == "json":
        typer.echo(json.dumps(
            {
                "ok": True, "run_id": run_id, "done": done, "stopped_at": stopped_at,
                "repairs_proposed": repairs_proposed,
                "backup_path": _tarball(node_outputs),
                "undoable": _undoable(node_outputs),
                "moved": _moved(node_outputs),
                "removals": (plan or {}).get("items") or [],
                "removals_error": (plan or {}).get("error"),
            },
            ensure_ascii=False,
        ))
        return
    if repairs_proposed:
        console.print(
            f"[bold]{run_id}[/bold] — mis à niveau, {repairs_proposed} défaut(s) préexistant(s) en proposition "
            f"(`grimoire proposals list`) — étapes faites : {', '.join(done)}"
        )
    else:
        console.print(f"[bold]{run_id}[/bold] — étapes faites : {', '.join(done)}")
    if dry_run:
        console.print("Aperçu terminé : rien n'a été mis à jour.")
    elif stopped_at:
        _print_decision(run_id, plan)
    else:
        console.print("Mise à jour terminée.")
    _print_moved(root, _moved(node_outputs))
    if not dry_run and (waiting := sum(p.status == "pending" for p in list_proposals(root, sync=False))):
        console.print(f"{waiting} proposition(s) attendent ta réponse : `grimoire proposals list`.")
