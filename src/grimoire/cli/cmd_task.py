"""``grimoire task`` — surface des tâches agentiques.

Premier maillon : l'export du task board depuis le Mission Ledger (ADR-005). Le
ledger est la source ; ``_grimoire/standard/task-board.yaml`` est régénéré depuis
lui, jamais l'inverse.

Les commandes d'écriture (issue #137) rendent ici ce que
:class:`grimoire.missions.service.TaskService` décide : la logique — machine à
états, gate de preuve, écriture, reprojection du board — vit dans le service,
que le serveur MCP appelle aussi (issue #138). Ce module ne fait que présenter.
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console
from rich.markup import escape

from grimoire.cli.cmd_task_portfolio import list_all_projects
from grimoire.missions.launch_gate import LaunchHeldError
from grimoire.missions.liveness import DEFAULT_ACTIVE_MINUTES

task_app = typer.Typer(
    help="Tâches agentiques : projection du Mission Ledger vers le board gouverné.",
    no_args_is_help=True,
    rich_markup_mode="rich",
)
board_app = typer.Typer(help="Le board gouverné, projeté depuis le ledger.", no_args_is_help=True)
task_app.add_typer(board_app, name="board")

# Faute de sortie (erreurs, diagnostics, transitions) sur stderr : stdout reste
# celui du rendu nominal et du JSON, seuls `out` écrivent là (issue #879).
console = Console(stderr=True)
out = Console()

_BOARD_RELPATH = Path("_grimoire/standard/task-board.yaml")
_DEFAULT_LEDGER = Path("_grimoire-runtime-output/ledger")


def _fmt(ctx: typer.Context) -> str:
    return str((ctx.obj or {}).get("output", "text"))


@board_app.command("export")
def board_export(
    ctx: typer.Context,
    project_root: Annotated[Path, typer.Argument(help="Racine du projet cible.")] = Path(),
    ledger_root: Annotated[Path, typer.Option("--ledger-root", help="Racine du Mission Ledger.")] = _DEFAULT_LEDGER,
    mission: Annotated[str | None, typer.Option("--mission", help="N'exporter qu'une mission.")] = None,
    output: Annotated[Path | None, typer.Option("--output", "-o", help="Chemin de sortie (défaut : le board du standard).")] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Afficher la projection sans écrire.")] = False,
) -> None:
    """Régénère le task board depuis le Mission Ledger.

    Le fichier produit est un artefact de sortie : l'éditer à la main ne change
    rien au ledger, et le prochain export l'écrasera. Les tâches d'un autre poste,
    que ce ledger ne connaît pas, y restent telles quelles.
    """
    from grimoire.core.exceptions import GrimoireMissionError
    from grimoire.missions.board import build_board, projected_board, write_board
    from grimoire.missions.ledger import MissionLedger

    root = project_root.resolve()
    ledger_path = ledger_root if ledger_root.is_absolute() else root / ledger_root
    if not (ledger_path / "events.jsonl").is_file():
        console.print(f"[red]✗[/red] Aucun Mission Ledger sous {ledger_path}.")
        console.print("[dim]Le board reste ce qu'il est — rien n'a été écrasé.[/dim]")
        raise typer.Exit(1)

    ledger = MissionLedger(ledger_path)
    dest = output if output is not None else root / _BOARD_RELPATH
    try:
        if output is None and mission is None:
            board = projected_board(ledger, dest, project=root.name)
        else:  # un extrait, pas le tableau de l'équipe
            board = build_board(ledger, project=root.name, mission_id=mission)
    except GrimoireMissionError as exc:
        console.print(f"[red]✗[/red] {exc}")
        raise typer.Exit(1) from None

    if dry_run:
        typer.echo(json.dumps(board, indent=2, ensure_ascii=False))
        return

    write_board(dest, board)
    if dest == root / _BOARD_RELPATH:
        # Même empreinte-invalidation que le service (issue #419, second
        # lot) : sans cet appel, seul le hook *suivant* verrait la reprojection.
        from grimoire.core.standard_state import invalidate_cache

        invalidate_cache(root)
    counts = _counts(board)
    if _fmt(ctx) == "json":
        typer.echo(json.dumps({"path": str(dest), "tasks": len(board["tasks"]), "by_status": counts}, indent=2, ensure_ascii=False))
        return
    console.print(f"[green]OK[/green] {len(board['tasks'])} tâche(s) projetée(s) → {dest}")
    if counts:
        console.print("[dim]" + " · ".join(f"{k} {v}" for k, v in counts.items()) + "[/dim]")


def _counts(board: dict[str, Any]) -> dict[str, int]:
    out: dict[str, int] = {}
    for task in board["tasks"]:
        status = str(task["status"])
        out[status] = out.get(status, 0) + 1
    return out


# ── Surface d'écriture (issue #137) ───────────────────────────────────────────
# Chaque transition franchit deux portes : la machine à états du ledger, qui dit
# si le mouvement est concevable, et le gate de preuve, qui dit s'il est mérité.
# Les deux refusent en nommant ce qui manque — un refus qu'on ne sait pas lire
# se contourne, et un gate qu'on contourne ne garde rien.

_PROJECT_ROOT = Annotated[Path, typer.Option("--project-root", help="Racine du projet (pour les gates de preuve).")]
_LEDGER_ROOT = Annotated[Path, typer.Option("--ledger-root", help="Racine du Mission Ledger.")]
_ACTOR = Annotated[str, typer.Option("--actor", help="Qui agit.")]


def _service(project_root: Path, ledger_root: Path) -> Any:
    from grimoire.missions.service import TaskService

    return TaskService(project_root, ledger_root)


def _require_task(service: Any, task_id: str) -> Any:
    from grimoire.core.exceptions import GrimoireMissionError

    try:
        return service.require(task_id)
    except GrimoireMissionError as exc:
        console.print(f"[red]✗[/red] {exc}")
        console.print("[dim]`grimoire task list` montre ce que le ledger porte.[/dim]")
        raise typer.Exit(1) from exc


def _refuse(ctx: typer.Context, refused: Any) -> None:
    """Rendre un refus de gate : en JSON tel quel, en texte preuve par preuve."""
    if _fmt(ctx) == "json":
        typer.echo(json.dumps(refused.to_dict(), indent=2, ensure_ascii=False))
        raise typer.Exit(1)
    verdict = refused.verdict
    console.print(f"[red]✗[/red] Gate de preuve « {verdict.transition_id} » : "
                  f"{len(verdict.refusals)} exigence(s) non satisfaite(s)")
    for refusal in verdict.refusals:
        console.print(f"  - {refusal.evidence} : {refusal.reason}")
        console.print(f"    [dim]{refusal.remedy}[/dim]")
    raise typer.Exit(1)


def _transition(
    ctx: typer.Context, task_id: str, target: Any, project_root: Path, ledger_root: Path,
    actor: str, reason: str = "", *, claim: Any = None, lesson: str = "",
) -> None:
    from grimoire.core.exceptions import GrimoireError
    from grimoire.missions.service import TaskRefusedError

    service = _service(project_root, ledger_root)
    _require_task(service, task_id)
    try:
        move = service.transition(task_id, target, actor, reason, claim=claim, lesson=lesson)
    except TaskRefusedError as refused:
        _refuse(ctx, refused)
    except GrimoireError as exc:
        console.print(f"[red]✗[/red] {exc}")
        raise typer.Exit(1) from exc
    _emit_move(ctx, move, service.home_root)


def _emit_move(ctx: typer.Context, move: Any, root: Path | None = None) -> None:
    if _fmt(ctx) == "json":
        typer.echo(json.dumps(move.to_dict(root), indent=2, ensure_ascii=False))
        return
    if move.advisories:
        console.print(f"[yellow]![/yellow] Gate de preuve « {move.verdict.transition_id} » : "
                      f"{len(move.advisories)} exigence(s) non satisfaite(s)")
        for line in move.advisories:
            console.print(f"  - {line}")
        console.print(f"[dim]Profil « {move.verdict.strictness} » : signalé, non bloquant.[/dim]")
    task = move.task
    move_dict = move.to_dict(root)
    verifiabilite = move_dict.get("verifiability") or {}
    # `recommended_model` est `None` sur V2 (aucun nom de modèle valide pour
    # l'outil `Agent` — #662) ; `model_hint` rend alors le palier
    # (`model_tier`) et sa consigne plutôt que d'afficher `None`.
    from grimoire.missions.dispatch_advice import model_hint

    resume = (
        f" [dim]· {verifiabilite.get('class', '?')} → modèle de sous-agent : {model_hint(move_dict)}[/dim]"
        if verifiabilite
        else ""
    )
    console.print(
        f"[green]OK[/green] {task.id} — {task.title} "
        f"[dim]({move.previous.value} → {task.status.value})[/dim]{resume}"
    )


def _emit_task(ctx: typer.Context, task: Any, note: str = "") -> None:
    if _fmt(ctx) == "json":
        typer.echo(json.dumps(task.to_dict(), indent=2, ensure_ascii=False))
        return
    console.print(f"[green]OK[/green] {task.id} — {task.title}" + (f" [dim]({note})[/dim]" if note else ""))


from grimoire.cli.cmd_task_add import register_add_command  # noqa: E402

register_add_command(task_app)  # `add` : hors de ce module (plafond de taille), enregistré à sa place d'origine


@task_app.command("list")
def task_list(
    ctx: typer.Context,
    mission: Annotated[str | None, typer.Option("--mission", help="Restreindre à une mission.")] = None,
    status: Annotated[str | None, typer.Option("--status", help="Restreindre à un état du ledger.")] = None,
    all_projects: Annotated[
        bool,
        typer.Option(
            "--all-projects",
            help="Portefeuille : les tâches de tous les projets du registre cockpit, avec leur projet (#638).",
        ),
    ] = False,
    project: Annotated[
        str | None, typer.Option("--project", help="Avec --all-projects : ne garder qu'un projet (slug).")
    ] = None,
    live: Annotated[
        bool, typer.Option("--live", help="Avec --all-projects : seules les tâches d'une session vivante.")
    ] = False,
    live_minutes: Annotated[
        int, typer.Option("--live-minutes", help="Âge maximal du journal de session pour --live (minutes).")
    ] = DEFAULT_ACTIVE_MINUTES,
    project_root: _PROJECT_ROOT = Path(),
    ledger_root: _LEDGER_ROOT = _DEFAULT_LEDGER,
) -> None:
    """Liste les tâches du ledger, avec leur colonne de board.

    ``--all-projects`` rend le portefeuille (issue #638, lot C) : la même
    agrégation que ``GET /api/workspace/portfolio/tasks`` — chaque projet du
    registre cockpit, son état ledger et sa colonne, sa priorité, son claim
    et sa session ; un projet dont le ledger est absent ou illisible est
    listé avec sa raison, jamais tu.
    """
    from grimoire.missions.board import state_word

    if all_projects:
        list_all_projects(ctx, project_root, status=status, project=project, live=live, live_minutes=live_minutes)
        return

    if project is not None or live or live_minutes != DEFAULT_ACTIVE_MINUTES:
        # `console.print` + `typer.Exit`, pas la levée nue : le rendu Rich
        # d'un `typer.BadParameter` non attrapé varie selon la largeur de
        # terminal détectée (panneau tronqué en CI, texte simple en local) —
        # même convention que `cmd_dispatch._since_iso`.
        console.print("[red]--project/--live/--live-minutes exigent --all-projects.[/red]")
        raise typer.Exit(2)

    tasks = _service(project_root, ledger_root).list_tasks(mission, status)
    if _fmt(ctx) == "json":
        typer.echo(json.dumps([t.to_dict() for t in tasks], indent=2, ensure_ascii=False))
        return
    if not tasks:
        out.print("[dim]Aucune tâche.[/dim]")
        return
    for task in tasks:
        # Sans échappement, Rich prend les crochets pour une balise de style
        # et fait disparaître l'état — la ligne restait muette sur l'essentiel.
        out.print(f"  {task.id}  {escape(f'[{state_word(task)}]')}  {escape(task.title)}")


@task_app.command("show")
def task_show(
    ctx: typer.Context,
    task_id: Annotated[str, typer.Argument(help="Identifiant de la tâche.")],
    project_root: _PROJECT_ROOT = Path(),
    ledger_root: _LEDGER_ROOT = _DEFAULT_LEDGER,
) -> None:
    """Détaille une tâche, et ce que son prochain pas exigera.

    Le dernier ``task.dispatched`` du ledger porte la relecture (#327) et les
    incertitudes déclarées (#328) : les montrer ici évite de rouvrir le
    rapport de ``dispatch`` pour savoir si le vert précédent mérite un regard.
    """
    from grimoire.missions.board import state_word
    from grimoire.missions.dispatch_advice import dispatch_advice, model_hint
    from grimoire.missions.gates import GatesFileError, declared_transitions
    from grimoire.missions.launcher import LAUNCHED_EVENT, WORKER_DEFERRED_EVENT
    from grimoire.missions.model_routing import describe_routing
    from grimoire.providers.data_policy import declared_data_class

    service = _service(project_root, ledger_root)
    task = _require_task(service, task_id)
    advice = dispatch_advice(task, service.home_root)
    verifiabilite = advice["verifiability"]
    # Le dernier lancement (ou refus de repli) dit pourquoi le worker tourne sur l'hôte, ou pourquoi il n'a pas été
    # lancé : `provider_refused` est le motif du repli (#1133), `task.worker_deferred` celui d'un repli fermé.
    last_launch = next(
        (
            event
            for event in reversed(service.ledger.list_events(task_id))
            if event.event_type in (LAUNCHED_EVENT, WORKER_DEFERRED_EVENT)
        ),
        None,
    )
    # `recommended_model` est `None` sur V2 (aucun nom de modèle valide pour
    # l'outil `Agent` — #662) ; `model_tier` reste toujours
    # renseigné. Le JSON garde les deux champs bruts, le texte passe par
    # `model_hint` pour ne jamais afficher `None` littéralement.
    dispatch_events = [e for e in service.ledger.list_events(task_id) if e.event_type == "task.dispatched"]
    last_dispatch = dispatch_events[-1].payload if dispatch_events else None
    usage = _usage_of(task, project_root.resolve())
    data_class, data_class_source = declared_data_class(project_root.resolve(), task.data_class)
    if _fmt(ctx) == "json":
        payload = task.to_dict()
        payload["data_class"] = data_class
        payload["data_class_source"] = data_class_source
        payload["verifiability"] = verifiabilite
        payload["recommended_model"] = advice["recommended_model"]
        payload["model_tier"] = advice["model_tier"]
        payload["agents_advice"] = advice["agents_advice"]
        payload["last_dispatch"] = last_dispatch
        payload["last_launch"] = last_launch.payload if last_launch is not None else None
        payload["usage"] = usage
        typer.echo(json.dumps(payload, indent=2, ensure_ascii=False))
        return
    out.print(f"[bold]{task.id}[/bold] — {task.title}")
    out.print(f"  état    : {state_word(task)} [dim]({task.status_label})[/dim]")
    if task.description:
        first, *rest = task.description.splitlines()
        out.print(f"  description : {escape(first)}")
        for line in rest:
            out.print(f"                {escape(line)}")
    out.print(f"  accepte : {', '.join(task.acceptance) or '—'}")
    out.print(f"  vérifiabilité : {verifiabilite['class']} — {verifiabilite['explanation']}")
    out.print(f"  modèle recommandé : {model_hint(advice)} [dim](palier : {advice['model_tier']})[/dim]")
    out.print(f"  agents : {advice['agents_advice']}")
    for risque in task.accepted_risks:
        out.print(
            f"  [yellow]risque accepté[/yellow] : {escape(str(risque.get('reason', '')))} "
            f"[dim]({risque.get('amendments')}/{risque.get('cap')} amendements, run {risque.get('run_id')})[/dim]"
        )
    from grimoire.cli.cmd_task_add import print_criterion_diagnostics

    print_criterion_diagnostics(task, out)
    if last_dispatch is not None:
        if last_dispatch.get("review") is not None:
            _print_review(
                last_dispatch["review"],
                [str(p) for p in last_dispatch.get("review_files") or ()],
                last_dispatch.get("review_note"),
                out,
            )
        _print_uncertainties(list(last_dispatch.get("uncertainties") or ()), out)
        for warning in last_dispatch.get("uncertainty_warnings") or ():
            out.print(f"  [yellow]![/yellow] {escape(str(warning))}")
    out.print(f"  usage   : {_usage_line(usage)}")
    if task.finition:
        out.print(f"  finition : {task.finition}")
    if data_class:
        out.print(f"  données : {escape(data_class)} [dim](déclarée par : {data_class_source})[/dim]")
    else:
        out.print("  données : classe non déclarée [dim](aucun fournisseur externe)[/dim]")
    if last_launch is not None:
        if last_launch.event_type == WORKER_DEFERRED_EVENT:
            out.print(f"  différée : {escape(str(last_launch.payload.get('reason', '')))}")
        elif last_launch.payload.get("provider_refused"):
            out.print(f"  repli sur l'hôte : {escape(str(last_launch.payload['provider_refused']))}")
        routing = last_launch.payload.get("routing")
        routed = last_launch.payload.get("sensitive_route")
        sensitive = isinstance(routed, dict) and bool(routed.get("route"))
        if isinstance(routing, dict) and not sensitive:
            out.print(f"  routage : {escape(describe_routing(routing))}")
        if isinstance(routed, dict) and routed.get("route"):
            out.print(
                f"  routage fort : {escape(str(last_launch.payload.get('model') or ''))} — "
                f"{escape(str(routed.get('reason') or ''))}"
            )
    if task.owner or task.claim:
        out.print(f"  porté par : {task.owner or (task.claim.actor_id if task.claim else '—')}")
    if task.directives:
        from grimoire.missions.recall import directive_status

        out.print("  consignes de l'orchestrateur :")
        for directive in task.directives:
            marque = escape(f"[{directive.kind}, {directive.origin}, {directive_status(directive)}]")
            out.print(
                f"    - {marque} {escape(directive.author)}, "
                f"{directive.created_at[:16]} : {escape(directive.text)}  [dim]{directive.id}[/dim]"
            )
    from grimoire.missions.board import board_status_of

    here = board_status_of(task.status)
    try:
        transitions = declared_transitions(project_root.resolve())
    except GatesFileError as exc:
        out.print(f"  [yellow]![/yellow] {exc} — aucune transition ne passera tant qu'il n'est pas réparé")
        return
    exigences = {to: e.get("required_evidence", []) for (src, to), e in transitions.items() if src == here}
    for to, req in exigences.items():
        out.print(f"  [dim]vers {to} : {', '.join(str(r) for r in req)}[/dim]")


@task_app.command("claim")
def task_claim(
    ctx: typer.Context,
    task_id: Annotated[str, typer.Argument()],
    host: Annotated[str, typer.Option("--host", help="Machine ou runtime qui prend la tâche.")] = "local",
    files: Annotated[list[str] | None, typer.Option("--file", help="Fichier réservé en exclusivité (répétable).")] = None,
    project_root: _PROJECT_ROOT = Path(),
    ledger_root: _LEDGER_ROOT = _DEFAULT_LEDGER,
    actor: _ACTOR = "cli",
) -> None:
    """Réclame une tâche prête : ready → claimed."""
    from grimoire.missions.schemas import TaskClaim, TaskState

    claim = TaskClaim.new(actor_id=actor, host_id=host, exclusive_files=tuple(files or ()))
    _transition(ctx, task_id, TaskState.CLAIMED, project_root, ledger_root, actor, claim=claim)
    # Issue #680 : un claim lancé depuis une session lui appartient — sans cela,
    # deux claims concurrents ne se distinguent plus et chaque session retombe
    # sur `bootstrap`. Silencieux quand l'environnement ne désigne aucune session.
    with contextlib.suppress(Exception):
        _service(project_root, ledger_root).attach_current_session(task_id, actor=actor)


@task_app.command("renew")
def task_renew(
    ctx: typer.Context,
    task_id: Annotated[str, typer.Argument()],
    epoch: Annotated[int | None, typer.Option("--epoch", help="Epoch du bail tenu (défaut : celui du claim de --actor).")] = None,
    project_root: _PROJECT_ROOT = Path(),
    ledger_root: _LEDGER_ROOT = _DEFAULT_LEDGER,
    actor: _ACTOR = "cli",
) -> None:
    """Renouvelle le bail d'une tâche tenue ; un epoch périmé est refusé."""
    from grimoire.core.exceptions import GrimoireError

    service = _service(project_root, ledger_root)
    _require_task(service, task_id)
    try:
        task = service.renew(task_id, actor, epoch=epoch)
    except GrimoireError as exc:
        console.print(f"[red]✗[/red] {exc}")
        raise typer.Exit(1) from exc
    claim = task.claim
    _emit_task(ctx, task, f"bail renouvelé, epoch {claim.lease_epoch}, plafond {claim.expires_at or '-'}" if claim else "")


# `task note` est défini et enregistré dans cmd_task_waiting.


@task_app.command("reap")
def task_reap(
    ctx: typer.Context,
    apply: Annotated[bool, typer.Option("--apply", help="Écrire les décisions (sinon : les montrer seulement).")] = False,
    project_root: _PROJECT_ROOT = Path(),
    ledger_root: _LEDGER_ROOT = _DEFAULT_LEDGER,
    actor: _ACTOR = "tick",
) -> None:
    """Récolte les baux perdus : relance (running → ready) ou différée nommée. Sans --apply, rien n'est écrit.

    Seul un hôte dont le refus d'outil est prouvé, à la version de la session, est relancé
    (table `hosts.capabilities`, fixtures de K0) ; tout autre pose la question à l'humain.
    """
    from grimoire.core.exceptions import GrimoireError

    service = _service(project_root, ledger_root)
    try:
        report = service.reap(apply=apply, actor=actor)
    except GrimoireError as exc:
        console.print(f"[red]✗[/red] {exc}")
        raise typer.Exit(1) from exc
    if _fmt(ctx) == "json":
        typer.echo(json.dumps({**report.to_dict(), "applied": apply}, indent=2, ensure_ascii=False))
        return
    if report.clock == "unknown":
        console.print("[yellow]![/yellow] Horloge incohérente (plus tôt que le dernier événement) : rien n'est récolté.")
        return
    if not report.decisions:
        console.print("[green]OK[/green] Aucun bail perdu.")
        return
    for d in report.decisions:
        suite = f"relancée, réadmise après {d.retry_at}" if d.action == "ready" else f"différée ({d.cause})"
        console.print(f"  - {d.task_id} epoch {d.epoch} : {suite}, tentatives {d.attempts}")
        if d.question:
            console.print(f"    ? {d.question}")
    if not apply:
        console.print("[dim]Aperçu : relancer avec --apply pour écrire.[/dim]")


@task_app.command("fence")
def task_fence(
    ctx: typer.Context,
    task_id: Annotated[str, typer.Argument()],
    worktree: Annotated[Path, typer.Option("--worktree", help="Worktree de la tâche (défaut : le dossier courant).")] = Path(),
    project_root: _PROJECT_ROOT = Path(),
    ledger_root: _LEDGER_ROOT = _DEFAULT_LEDGER,
    actor: _ACTOR = "cli",
) -> None:
    """Pose dans le worktree un pre-push qui refuse le push d'un titulaire périmé (fence git, K3)."""
    from grimoire.missions.prepush_fence import install_fence

    service = _service(project_root, ledger_root)
    task = _require_task(service, task_id)
    claim = task.claim
    if claim is None or claim.lease_epoch <= 0 or claim.actor_id != actor:
        holder = claim.actor_id if claim is not None else "personne"
        console.print(f"[red]✗[/red] {task_id} n'est pas tenue par {actor} (claim de {holder}) : pas d'epoch à fencer")
        raise typer.Exit(1)
    try:
        hook = install_fence(worktree.resolve(), service.ledger_root, task_id, claim.lease_epoch)
    except (RuntimeError, OSError) as exc:
        console.print(f"[red]✗[/red] {exc}")
        raise typer.Exit(1) from exc
    console.print(f"[green]OK[/green] fence posée (epoch {claim.lease_epoch}) : {hook}")


#: Levier 6 : seule la leçon va en mémoire — le titre, les critères et l'historique sont déjà au ledger.
_LESSON = Annotated[
    str, typer.Option("--lesson", help="La leçon à garder en mémoire : décision prise, piège rencontré (sinon rien).")
]


@task_app.command("move")
def task_move(
    ctx: typer.Context,
    task_id: Annotated[str, typer.Argument()],
    to: Annotated[str, typer.Option("--to", help="État ledger visé (ready, running, needs_verification…).")],
    reason: Annotated[str, typer.Option("--reason", help="Pourquoi.")] = "",
    lesson: _LESSON = "",
    project_root: _PROJECT_ROOT = Path(),
    ledger_root: _LEDGER_ROOT = _DEFAULT_LEDGER,
    actor: _ACTOR = "cli",
) -> None:
    """Déplace une tâche, si l'état le permet et si la preuve suit."""
    from grimoire.missions.schemas import TARGETABLE_TASK_STATES, TaskState

    try:
        target = TaskState(to)
    except ValueError:
        console.print(f"[red]✗[/red] État inconnu : {to}")
        console.print("[dim]états : " + ", ".join(s.value for s in TARGETABLE_TASK_STATES) + "[/dim]")
        raise typer.Exit(1) from None
    _transition(ctx, task_id, target, project_root, ledger_root, actor, reason, lesson=lesson)


@task_app.command("block")
def task_block(
    ctx: typer.Context,
    task_id: Annotated[str, typer.Argument()],
    reason: Annotated[str, typer.Option("--reason", help="Ce qui bloque.")],
    lesson: _LESSON = "",
    project_root: _PROJECT_ROOT = Path(),
    ledger_root: _LEDGER_ROOT = _DEFAULT_LEDGER,
    actor: _ACTOR = "cli",
) -> None:
    """Bloque une tâche en disant pourquoi."""
    from grimoire.missions.schemas import TaskState

    _transition(ctx, task_id, TaskState.BLOCKED, project_root, ledger_root, actor, reason, lesson=lesson)


@task_app.command("close")
def task_close(
    ctx: typer.Context,
    task_id: Annotated[str, typer.Argument()],
    lesson: _LESSON = "",
    project_root: _PROJECT_ROOT = Path(),
    ledger_root: _LEDGER_ROOT = _DEFAULT_LEDGER,
    actor: _ACTOR = "cli",
) -> None:
    """Ferme une tâche vérifiée.

    Le gate `review → accepted` exige un verdict de vérification accepté : sans
    lui, la fermeture est refusée. C'est la seule garantie qui empêche un board
    entièrement vert de ne rien prouver.

    Sans `--lesson`, rien n'est écrit en mémoire : le ledger garde déjà le titre,
    les critères et l'historique. La leçon, c'est ce qu'il ne sait pas.
    """
    from grimoire.missions.schemas import TaskState

    _transition(ctx, task_id, TaskState.CLOSED, project_root, ledger_root, actor, lesson=lesson)


def _emit_note(ctx: typer.Context, note: Any) -> None:
    if _fmt(ctx) == "json":
        typer.echo(json.dumps(note.to_dict(), indent=2, ensure_ascii=False))
        return
    task = note.task
    console.print(f"[green]OK[/green] {task.id} — {task.title} [dim]({note.change})[/dim]")
    if note.directive is not None:
        console.print(f"  [dim]consigne {note.directive.id}[/dim]")


def _steer(ctx: typer.Context, project_root: Path, ledger_root: Path, task_id: str, geste: Any) -> None:
    """Un geste de pilotage (issue #638) : même rendu des refus que les transitions."""
    from grimoire.core.exceptions import GrimoireError
    from grimoire.missions.service import TaskRefusedError

    service = _service(project_root, ledger_root)
    _require_task(service, task_id)
    try:
        result = geste(service)
    except TaskRefusedError as refused:
        _refuse(ctx, refused)
    except (GrimoireError, ValueError) as exc:
        console.print(f"[red]✗[/red] {exc}")
        raise typer.Exit(1) from exc
    if hasattr(result, "previous"):
        _emit_move(ctx, result, service.home_root)
    else:
        _emit_note(ctx, result)


@task_app.command("prioritize")
def task_prioritize(
    ctx: typer.Context,
    task_id: Annotated[str, typer.Argument()],
    to: Annotated[str, typer.Option("--to", help="Priorité visée : low, medium, high, critical.")],
    reason: Annotated[str, typer.Option("--reason", help="Pourquoi.")] = "",
    project_root: _PROJECT_ROOT = Path(),
    ledger_root: _LEDGER_ROOT = _DEFAULT_LEDGER,
    actor: _ACTOR = "cli",
) -> None:
    """Change la priorité d'une tâche (issue #638) — l'historique reste au ledger."""
    _steer(ctx, project_root, ledger_root, task_id, lambda s: s.prioritize(task_id, to, actor, reason))


def _comment_origin(
    question: str = "Cette note sera enregistrée au nom d'un humain. Est-ce bien toi qui la donnes ?",
) -> str:
    """Le canal de ``task comment`` : l'origine humaine exige un signal positif.

    ``agent`` : une session d'hôte (identifiant de session ou variable de terminal
    d'agent, voir ``AGENT_MARKER_ENVS``), une exécution déclarée sans humain
    (``GRIMOIRE_UNATTENDED=1``) ou une entrée qui n'est pas un terminal. Un
    terminal interactif sans aucun de ces signaux ne suffit plus : un terminal
    d'agent qui n'exporte rien (Copilot) en est indiscernable. L'humain confirme
    alors à l'écran que la note est de lui ; sans réponse positive l'origine est
    ``unverified`` (le ledger refuse alors une consigne). L'option ``--actor``
    n'y change rien (issue #706). *question* : ce qu'un geste autre qu'une note
    demande à l'écran.
    """
    import os
    import sys

    from grimoire.core.standard_state import agent_marker, current_session_id
    from grimoire.missions.schemas import ORIGIN_AGENT, ORIGIN_HUMAN, ORIGIN_UNVERIFIED

    if os.environ.get("GRIMOIRE_UNATTENDED", "").strip() == "1" or current_session_id() or agent_marker():
        return ORIGIN_AGENT
    try:
        interactive = sys.stdin.isatty() and sys.stderr.isatty()
    except (AttributeError, ValueError):
        interactive = False
    if not interactive:
        return ORIGIN_AGENT
    try:
        sys.stderr.write(f"{question} [o/N] ")
        sys.stderr.flush()
        answer = sys.stdin.readline().strip().lower()
    except (OSError, ValueError):
        return ORIGIN_UNVERIFIED
    return ORIGIN_HUMAN if answer in ("o", "oui", "y", "yes") else ORIGIN_UNVERIFIED


@task_app.command("comment")
def task_comment(
    ctx: typer.Context,
    task_id: Annotated[str, typer.Argument()],
    text: Annotated[str, typer.Argument(help="Le commentaire ou la consigne.")],
    kind: Annotated[str, typer.Option("--kind", help="`comment` (informe) ou `directive` (dirige).")] = "comment",
    project_root: _PROJECT_ROOT = Path(),
    ledger_root: _LEDGER_ROOT = _DEFAULT_LEDGER,
    actor: _ACTOR = "cli",
) -> None:
    """Pose un commentaire ou une consigne sur la tâche ; la session la lit au tour suivant."""
    _steer(ctx, project_root, ledger_root, task_id, lambda s: s.comment(task_id, text, actor, kind, origin=_comment_origin()))


@task_app.command("cancel")
def task_cancel(
    ctx: typer.Context,
    task_id: Annotated[str, typer.Argument()],
    reason: Annotated[str, typer.Option("--reason", help="Pourquoi la tâche s'arrête (obligatoire).")],
    force: Annotated[bool, typer.Option("--force", help="Annuler même si une autre session la tient.")] = False,
    lesson: _LESSON = "",
    project_root: _PROJECT_ROOT = Path(),
    ledger_root: _LEDGER_ROOT = _DEFAULT_LEDGER,
    actor: _ACTOR = "cli",
) -> None:
    """Annule une tâche avec sa raison ; tenue par une autre session, elle exige --force."""
    _steer(ctx, project_root, ledger_root, task_id,
           lambda s: s.cancel(task_id, reason, actor, force=force, lesson=lesson))


@task_app.command("ack")
def task_ack(
    ctx: typer.Context,
    task_id: Annotated[str, typer.Argument()],
    directive_id: Annotated[str, typer.Argument(help="Identifiant de la consigne (dir-…).")],
    project_root: _PROJECT_ROOT = Path(),
    ledger_root: _LEDGER_ROOT = _DEFAULT_LEDGER,
    actor: _ACTOR = "cli",
) -> None:
    """Accuse réception d'une consigne de l'orchestrateur."""
    _steer(ctx, project_root, ledger_root, task_id, lambda s: s.acknowledge(task_id, directive_id, actor))


@task_app.command("link")
def task_link(
    ctx: typer.Context,
    task_id: Annotated[str, typer.Argument()],
    depends_on: Annotated[str, typer.Option("--depends-on", help="Tâche dont celle-ci dépend.")],
    kind: Annotated[str, typer.Option("--kind", help="Nature du lien.")] = "blocks",
    project_root: _PROJECT_ROOT = Path(),
    ledger_root: _LEDGER_ROOT = _DEFAULT_LEDGER,
    actor: _ACTOR = "cli",
) -> None:
    """Déclare une dépendance entre deux tâches."""
    from grimoire.missions.schemas import DependencyKind

    service = _service(project_root, ledger_root)
    task = _require_task(service, task_id)
    _require_task(service, depends_on)
    try:
        dependency_kind = DependencyKind(kind)
    except ValueError:
        console.print(f"[red]✗[/red] Nature de lien inconnue : {kind}")
        console.print("[dim]natures : " + ", ".join(k.value for k in DependencyKind) + "[/dim]")
        raise typer.Exit(1) from None
    from grimoire.core.exceptions import GrimoireError

    try:
        service.link(task.id, depends_on, dependency_kind, actor=actor)
    except GrimoireError as exc:
        console.print(f"[red]✗[/red] {escape(str(exc))}")
        raise typer.Exit(1) from exc
    if _fmt(ctx) == "json":
        typer.echo(json.dumps({"task": task.id, "depends_on": depends_on, "kind": dependency_kind.value}, indent=2))
        return
    console.print(f"[green]OK[/green] {task.id} dépend de {depends_on} ({dependency_kind.value})")


@task_app.command("unlink")
def task_unlink(
    ctx: typer.Context,
    task_id: Annotated[str, typer.Argument()],
    depends_on: Annotated[str, typer.Option("--depends-on", help="Tâche dont celle-ci ne doit plus dépendre.")],
    reason: Annotated[str, typer.Option("--reason", help="Pourquoi le lien tombe (journalisé).")],
    kind: Annotated[str, typer.Option("--kind", help="Nature du lien.")] = "blocks",
    project_root: _PROJECT_ROOT = Path(),
    ledger_root: _LEDGER_ROOT = _DEFAULT_LEDGER,
    actor: _ACTOR = "cli",
) -> None:
    """Retire une dépendance — par exemple vers une tâche annulée et remplacée (#906)."""
    from grimoire.core.exceptions import GrimoireError
    from grimoire.missions.schemas import DependencyKind

    try:
        dependency_kind = DependencyKind(kind)
    except ValueError:
        console.print(f"[red]✗[/red] Nature de lien inconnue : {kind}")
        raise typer.Exit(1) from None
    service = _service(project_root, ledger_root)
    try:
        task = service.unlink(task_id, depends_on, dependency_kind, reason=reason, actor=actor)
    except GrimoireError as exc:
        console.print(f"[red]✗[/red] {escape(str(exc))}")
        raise typer.Exit(1) from exc
    if _fmt(ctx) == "json":
        payload = {"task": task.id, "removed": depends_on, "kind": dependency_kind.value, "reason": reason.strip()}
        typer.echo(json.dumps(payload, indent=2))
        return
    console.print(f"[green]OK[/green] {task.id} ne dépend plus de {depends_on} ({dependency_kind.value})")


@task_app.command("waves")
def task_waves(
    ctx: typer.Context,
    mission: Annotated[str | None, typer.Option("--mission", help="Restreindre à une mission.")] = None,
    project_root: _PROJECT_ROOT = Path(),
    ledger_root: _LEDGER_ROOT = _DEFAULT_LEDGER,
) -> None:
    """Les vagues du plan : ce qui peut partir en parallèle, et les fichiers que deux tâches d'une vague se disputent."""
    plan = _service(project_root, ledger_root).waves(mission)
    if _fmt(ctx) == "json":
        typer.echo(json.dumps(plan, indent=2, ensure_ascii=False))
        return
    for wave in plan["waves"]:
        console.print(f"vague {wave['wave']} : {', '.join(wave['tasks'])}")
    for overlap in plan["file_overlaps"]:
        console.print(
            f"[yellow]![/yellow] vague {overlap['wave']} : {overlap['file']} visé par {', '.join(overlap['tasks'])}"
        )
    for cp in plan.get("checkpoints", ()):
        console.print(
            f"checkpoint vague {cp['wave']} ({', '.join(cp['tasks'])}) : {cp['status']}{' (requis)' if cp['required'] else ''}"
        )
    for tid, why in plan.get("claim_blocked", {}).items():
        console.print(f"[yellow]![/yellow] {tid} : claim fermé — {why}")
    for tid, targets in plan["unresolved"].items():
        console.print(f"[yellow]![/yellow] {tid} : dépendance inconnue ou annulée ({', '.join(targets)})")
    for tid, causes in plan["blocked"].items():
        console.print(f"[yellow]![/yellow] {tid} : attend une tâche qui ne peut pas être planifiée ({', '.join(causes)})")
    if plan["cyclic"]:
        console.print(f"[red]✗[/red] tâches en cycle : {', '.join(plan['cyclic'])}")
    if not plan["waves"]:
        console.print("[dim]aucune tâche en attente[/dim]")


@task_app.command("context")
def task_context(
    ctx: typer.Context,
    task_id: Annotated[str, typer.Argument()],
    project_root: _PROJECT_ROOT = Path(),
    ledger_root: _LEDGER_ROOT = _DEFAULT_LEDGER,
) -> None:
    """Produit le context bundle de cette tâche.

    Le format existait déjà ; il fallait fournir l'identifiant à la main, donc
    rien ne garantissait qu'il désigne une tâche réelle. Ici l'identifiant vient
    du ledger, et une tâche inconnue est refusée avant tout calcul.
    """
    service = _service(project_root, ledger_root)
    _require_task(service, task_id)
    artifact = service.context(task_id)
    if _fmt(ctx) == "json":
        typer.echo(json.dumps(artifact.data, indent=2, ensure_ascii=False, default=str))
        return
    console.print(f"[green]OK[/green] context bundle de {task_id} → {artifact.path}")


@task_app.command("recall")
def task_recall(
    ctx: typer.Context,
    task_id: Annotated[str, typer.Argument(help="Identifiant de la tâche.")],
    project_root: _PROJECT_ROOT = Path(),
    ledger_root: _LEDGER_ROOT = _DEFAULT_LEDGER,
) -> None:
    """Ce que la mémoire du projet sait de cette tâche et de ses voisines.

    Même rappel que celui que le hook SessionStart injecte au claim, et que
    l'outil MCP `task_recall` — historique propre de la tâche, tâches liées ou
    au titre proche avec leurs causes d'arrêt, et ce que la mémoire du projet a
    consolidé sur des sujets voisins. Borné en tokens.
    """
    service = _service(project_root, ledger_root)
    _require_task(service, task_id)
    recall = service.recall(task_id)
    if _fmt(ctx) == "json":
        typer.echo(json.dumps(recall.to_dict(), indent=2, ensure_ascii=False, default=str))
        return
    console.print(recall.text)


@task_app.command("trace")
def task_trace(
    ctx: typer.Context,
    task_id: Annotated[str, typer.Argument(help="Identifiant de la tâche (ou `bootstrap`).")],
    project_root: _PROJECT_ROOT = Path(),
    ledger_root: _LEDGER_ROOT = _DEFAULT_LEDGER,
    kernel_root: Annotated[Path, typer.Option("--kernel-root", help="Racine du RuntimeKernel.")] = Path("_grimoire-runtime-output/runtime"),
    causes_only: Annotated[bool, typer.Option("--causes", help="N'afficher que ce qui explique un arrêt.")] = False,
) -> None:
    """Timeline unifiée d'une tâche : transitions, outils refusés, gates rouges, checkpoints, preuves.

    Lit le Mission Ledger, le TraceLedger des hooks (outils, gates, dispatch
    d'agent), le RuntimeKernel, l'EvidenceService et, s'il existe,
    l'export OTel du TraceLedger (``grimoire task trace-export --format
    otel _grimoire-output/traces/otel-export.jsonl``) — indexés par tâche et
    triés dans le temps. Une source absente est dite absente ; rien n'est
    créé, rien n'est inventé.
    """
    from grimoire.missions.trace import build_task_timeline

    timeline = build_task_timeline(project_root.resolve(), task_id, ledger_root=ledger_root, kernel_root=kernel_root)
    if timeline.is_empty:
        console.print(f"[red]✗[/red] Aucune trace de {task_id} : ni au ledger, ni dans les journaux.")
        absentes = [k for k, v in timeline.sources.items() if v is None]
        if absentes:
            console.print(f"[dim]journaux absents : {', '.join(absentes)}[/dim]")
        console.print("[dim]`grimoire task list` montre ce que le ledger porte.[/dim]")
        raise typer.Exit(1)
    if _fmt(ctx) == "json":
        typer.echo(json.dumps(timeline.to_dict(), indent=2, ensure_ascii=False, default=str))
        return

    if timeline.task is not None:
        console.print(f"[bold]{timeline.task.id}[/bold] — {timeline.task.title}  [dim]({timeline.task.status.value})[/dim]")
    else:
        console.print(f"[bold]{task_id}[/bold]  [dim](inconnue du ledger — journaux seulement)[/dim]")
    absentes = [k for k, v in timeline.sources.items() if v is None]
    if absentes:
        console.print(f"[dim]sources absentes : {', '.join(absentes)}[/dim]")

    entries = timeline.causes if causes_only else timeline.entries
    for entry in entries:
        marque = "[red]✗[/red]" if entry.failure else " "
        heure = entry.at[11:19] if len(entry.at) >= 19 else entry.at
        console.print(f"  {marque} {escape(heure)}  [dim]{entry.source:8}[/dim] {escape(entry.summary)}")

    causes = timeline.causes
    if causes:
        console.print(f"\n[red]Cause(s) d'arrêt : {len(causes)}[/red]")
        for entry in causes:
            console.print(f"  - {escape(entry.summary)}  [dim]({entry.source}, {entry.kind})[/dim]")
    else:
        console.print("\n[green]Aucune cause d'arrêt enregistrée.[/green]")


_TRACES_ROOT = Annotated[Path, typer.Option("--traces-root", help="Racine du TraceLedger.")]
_DEFAULT_TRACES = Path("_grimoire-output/traces")


def _estimate_model_cost(model: str, tokens_in: int, tokens_out: int) -> float | None:
    """Ordre de grandeur $ à partir de la table versionnée `tools.cost_model` — jamais une facture.

    Reconnaissance par version exacte (``rate_for``) : un modèle non listé, ou
    une version absente de la table, rend ``None`` (coût inconnu, W1-01), jamais
    ``0.0`` ni le tarif d'une autre version ou d'une famille.
    """
    from grimoire.tools.cost_model import rate_for

    rates = rate_for(model)
    if rates is None:
        return None
    return round((tokens_in * rates["in"] + tokens_out * rates["out"]) / 1_000_000, 6)


@task_app.command("record-model-call")
def task_record_model_call(
    ctx: typer.Context,
    task_id: Annotated[str, typer.Argument(help="Identifiant de la tâche.")],
    model: Annotated[str, typer.Option("--model", help="Nom du modèle appelé.")],
    tokens_in: Annotated[int, typer.Option("--tokens-in", min=0, help="Tokens en entrée.")] = 0,
    tokens_out: Annotated[int, typer.Option("--tokens-out", min=0, help="Tokens en sortie.")] = 0,
    mission_id: Annotated[str, typer.Option("--mission-id")] = "",
    agent_id: Annotated[str, typer.Option("--agent-id", help="Rôle ou id de l'agent appelant.")] = "",
    latency_ms: Annotated[float, typer.Option("--latency-ms", min=0)] = 0.0,
    error: Annotated[bool, typer.Option("--error", help="L'appel a échoué.")] = False,
    project_root: _PROJECT_ROOT = Path(),
    traces_root: _TRACES_ROOT = _DEFAULT_TRACES,
) -> None:
    """Journalise un appel modèle dans le TraceLedger (AG-LLM-004, AG-OBS-003).

    AG-LLM-004 nomme cinq champs : modèle, rôle, coût, latence, erreur — les
    cinq sont capturés (``model``, ``--agent-id``, coût estimé depuis
    `tools.cost_model.MODEL_RATES`, ``--latency-ms``, ``--error``).

    Le kit n'appelle jamais un modèle lui-même — c'est l'hôte (Claude Code,
    Copilot...) qui le fait. Cette commande est le point d'entrée que l'hôte
    (ou un hook) appelle après coup pour que l'appel devienne une preuve
    durable : `grimoire task trace-export --format otel|langfuse` l'exporte
    ensuite comme n'importe quelle autre trace.
    """
    from grimoire.traces.ledger import TraceLedger
    from grimoire.traces.schemas import TokenUsage, TraceOutcome

    root = project_root.resolve()
    traces_path = traces_root if traces_root.is_absolute() else root / traces_root
    cost = _estimate_model_cost(model, tokens_in, tokens_out)
    usage = TokenUsage(
        prompt_tokens=tokens_in,
        completion_tokens=tokens_out,
        total_tokens=tokens_in + tokens_out,
        estimated_cost_usd=cost,
        unpriced_calls=0 if cost is not None else 1,
    )
    ledger = TraceLedger(traces_path)
    trace = ledger.record(
        run_id=f"model-call-{task_id}",
        workflow_instance_id="",
        mission_id=mission_id,
        task_id=task_id,
        recipe_id="grimoire.model-call",
        outcome=TraceOutcome.FAILURE if error else TraceOutcome.SUCCESS,
        started_at=_now_iso(),
        agent_id=agent_id,
        model=model,
        token_usage=usage.to_dict(),
        latency_ms=latency_ms,
        error_count=1 if error else 0,
    )
    if _fmt(ctx) == "json":
        typer.echo(json.dumps(trace.to_dict(), indent=2, ensure_ascii=False, default=str))
        return
    console.print(f"[green]OK[/green] appel modèle journalisé : {model}, {tokens_in}+{tokens_out} tokens ({f'~${cost:.4f}' if cost is not None else 'coût inconnu : modèle non tarifé'})")


def _now_iso() -> str:
    from datetime import UTC, datetime

    return datetime.now(tz=UTC).isoformat()


@task_app.command("handoff")
def task_handoff(
    ctx: typer.Context,
    task_id: Annotated[str, typer.Argument(help="Identifiant de la tâche.")],
    capsule_path: Annotated[Path, typer.Argument(help="Fichier JSON de la capsule SubagentStop.")],
    project_root: _PROJECT_ROOT = Path(),
    ledger_root: _LEDGER_ROOT = _DEFAULT_LEDGER,
) -> None:
    """Dérive un handoff-packet (ORC-03) d'une capsule et le trace au Mission Ledger (AG-ORC-005).

    `tools.handoff.build_handoff` savait déjà produire le packet ; rien ne
    l'appelait. Cette commande lui donne un appelant réel, et journalise la
    communication inter-agents dans le ledger append-only puisque c'est elle
    qui alimente la décision suivante de la tâche.
    """
    from grimoire.missions.ledger import MissionLedger
    from grimoire.tools.handoff import build_handoff, is_subagent_stop

    root = project_root.resolve()
    try:
        capsule = json.loads(capsule_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        console.print(f"[red]✗[/red] Capsule illisible : {exc}")
        raise typer.Exit(1) from None
    if not is_subagent_stop(capsule):
        console.print("[red]✗[/red] Pas une capsule SubagentStop exploitable (event != 'SubagentStop').")
        raise typer.Exit(1)

    packet = build_handoff(capsule)
    ledger_path = ledger_root if ledger_root.is_absolute() else root / ledger_root
    ledger = MissionLedger(ledger_path)
    ledger.append_event("handoff", task_id, "task", actor_id=str(packet["from"].get("agent", "unknown")), payload=packet)

    if _fmt(ctx) == "json":
        typer.echo(json.dumps(packet, indent=2, ensure_ascii=False, default=str))
        return
    console.print(f"[green]OK[/green] handoff {packet['from']['agent']} → {task_id} tracé au ledger : {packet['summary']}")


_EVIDENCE_ROOT = Annotated[Path, typer.Option("--evidence-root", help="Racine de l'EvidenceService.")]
_DEFAULT_EVIDENCE = Path("_grimoire-runtime-output/evidence")


@task_app.command("pack")
def task_pack(
    ctx: typer.Context,
    task_id: Annotated[str, typer.Argument(help="Identifiant de la tâche.")],
    pack_id: Annotated[str, typer.Argument(help="Identifiant du pack de preuve (`EVD-...`), vu via `task trace`.")],
    project_root: _PROJECT_ROOT = Path(),
    evidence_root: _EVIDENCE_ROOT = _DEFAULT_EVIDENCE,
) -> None:
    """Détail d'un pack de preuve : items, couverture des critères d'acceptation.

    `grimoire task trace <task_id>` liste les identifiants de pack dans sa
    timeline (`detail.pack_id`) sans jamais en montrer le contenu ; cette
    commande lit le pack complet derrière un id.
    """
    from grimoire.evidence import EvidenceService

    root = project_root.resolve()
    evidence_path = evidence_root if evidence_root.is_absolute() else root / evidence_root
    service = EvidenceService(evidence_path)
    pack = service.get_pack(pack_id)
    if pack is None:
        console.print(f"[red]✗[/red] Pack introuvable : {pack_id}")
        raise typer.Exit(1)
    if pack.task_id != task_id:
        console.print(f"[yellow]![/yellow] Le pack {pack_id} appartient à la tâche {pack.task_id}, pas {task_id}.")

    if _fmt(ctx) == "json":
        typer.echo(json.dumps(pack.to_dict(), indent=2, ensure_ascii=False, default=str))
        return

    out.print(f"[bold]{pack.id}[/bold] — tâche {pack.task_id}, profil {pack.profile.value}  [dim]({pack.created_at})[/dim]")
    if pack.coverage is not None:
        couverts = ", ".join(pack.coverage.acceptance_covered) or "—"
        out.print(f"  Critères couverts  : {couverts}")
        if pack.coverage.acceptance_missing:
            manquants = ", ".join(pack.coverage.acceptance_missing)
            out.print(f"  [red]Critères manquants[/red] : {manquants}")
    for item in pack.items:
        out.print(f"  - [{item.kind.value}] {escape(item.summary or item.uri)}  [dim]{item.uri}[/dim]")


@task_app.command("verify")
def task_verify(
    ctx: typer.Context,
    task_id: Annotated[str, typer.Argument(help="Identifiant de la tâche.")],
    project_root: _PROJECT_ROOT = Path(),
    ledger_root: _LEDGER_ROOT = _DEFAULT_LEDGER,
    evidence_root: _EVIDENCE_ROOT = _DEFAULT_EVIDENCE,
    evidence: Annotated[list[str] | None, typer.Option(
        "--evidence", help="Tâche sans commande : fichier de preuve du projet (répétable) — pack déclaratif, verdict skipped.",
    )] = None,
) -> None:
    """Lance les commandes déclarées de la tâche, écrit le pack et le verdict (#772).

    Code de sortie 0 si le verdict est `passed`, 1 s'il est `failed` (code de
    sortie inattendu, délai, commande inexécutable), 2 si la tâche ne déclare
    aucune commande : jamais un vert à vide. Avec `--evidence` (tâche sans
    commande) : pack déclaratif des fichiers cités, haché, verdict `skipped`,
    code 4 — la revue s'ouvre, la clôture reste à un humain.
    """
    from grimoire.cli.cmd_task_approve import report_declarative, report_unapproved, verify_payload
    from grimoire.missions.verify import NoDeclaredChecksError, UnapprovedChecksError, verify_task

    root = project_root.resolve()
    service = _service(project_root, ledger_root)
    task = _require_task(service, task_id)
    evidence_path = evidence_root if evidence_root.is_absolute() else root / evidence_root
    if evidence:
        raise typer.Exit(report_declarative(task, root, evidence_path, evidence, as_json=_fmt(ctx) == "json", console=console))
    try:
        outcome = verify_task(task, root, evidence_path)
    except NoDeclaredChecksError as exc:
        console.print(f"[red]✗[/red] {exc} — preuve faite de fichiers : `--evidence <fichier>` (pack déclaratif)")
        raise typer.Exit(2) from exc
    except UnapprovedChecksError as exc:
        report_unapproved(exc, task_id, as_json=_fmt(ctx) == "json", console=console)  # W3-03 : rien n'a été lancé.
        raise typer.Exit(3) from exc

    if _fmt(ctx) == "json":
        typer.echo(json.dumps(verify_payload(outcome), indent=2, ensure_ascii=False))
    else:
        icon = "[green]OK[/green]" if outcome.passed else "[red]✗[/red]"
        console.print(f"{icon} {task_id} — verdict {outcome.verdict.verdict.value} ({outcome.pack.id}, {outcome.verdict.id})")
        for chk in outcome.verdict.checks:
            if chk.reason:
                console.print(f"  - {chk.id} : {escape(chk.reason)}")
        for criterion in outcome.uncovered:
            console.print(f"  - critère non couvert par les commandes : {escape(criterion)}")
    raise typer.Exit(0 if outcome.passed else 1)


@task_app.command("trace-export")
def task_trace_export(
    dest: Annotated[Path | None, typer.Argument(help="Fichier JSONL de sortie (inutile avec --format otlp).")] = None,
    fmt: Annotated[str, typer.Option("--format", help="otel, langfuse ou otlp.")] = "otel",
    mission_id: Annotated[str | None, typer.Option("--mission-id", help="Filtre sur une mission.")] = None,
    endpoint: Annotated[str | None, typer.Option("--endpoint", help="Collecteur OTLP/HTTP (--format otlp).")] = None,
    header: Annotated[list[str] | None, typer.Option("--header", help="En-tête NOM=VALEUR, répétable (--format otlp).")] = None,
    project_root: _PROJECT_ROOT = Path(),
) -> None:
    """Exporte le TraceLedger (traces d'outils, verdicts de policy).

    ``--format otel`` écrit du JSONL aux conventions sémantiques OTel GenAI ;
    ``--format langfuse`` le contrat REST ``/api/public/traces`` de Langfuse ;
    ``--format otlp --endpoint URL`` envoie les mêmes spans à un collecteur
    OTLP/HTTP (JSON) et échoue si le collecteur ne les accepte pas.
    Aucun SDK tiers requis. Les formats otel et otlp ajoutent les spans des runs
    de flow, lus dans le journal du RuntimeKernel (``parentSpanId`` compris, R26).
    """
    from grimoire.core.standard_generation import TRACES_DIR
    from grimoire.traces.ledger import TraceLedger
    from grimoire.traces.runtime_spans import DEFAULT_RUNTIME_RELPATH

    if fmt not in {"otel", "langfuse", "otlp"}:
        console.print(f"[red]✗[/red] Format inconnu : {fmt} (attendu : otel, langfuse, otlp)")
        raise typer.Exit(2)

    root = project_root.resolve()
    ledger = TraceLedger(root / TRACES_DIR)
    if fmt == "otlp":
        from grimoire.traces.otlp import OtlpExportError, export_otlp

        if not endpoint:
            console.print("[red]✗[/red] --format otlp exige --endpoint (ex. http://127.0.0.1:4318).")
            raise typer.Exit(2)
        headers: dict[str, str] = {}
        for item in header or []:
            name, sep, value = item.partition("=")
            if not sep or not name.strip():
                console.print(f"[red]✗[/red] --header attend NOM=VALEUR, reçu : {escape(item)}")
                raise typer.Exit(2)
            headers[name.strip()] = value
        try:
            sent = export_otlp(
                ledger, endpoint, mission_id=mission_id, headers=headers, runtime_root=root / DEFAULT_RUNTIME_RELPATH,
            )
        except OtlpExportError as exc:
            console.print(f"[red]✗[/red] {escape(str(exc))}")
            raise typer.Exit(1) from exc
        console.print(f"[green]OK[/green] {sent} span(s) acceptés par {escape(endpoint)}")
        return
    if dest is None:
        console.print(f"[red]✗[/red] Le format {fmt} écrit un fichier : passe le chemin de sortie.")
        raise typer.Exit(2)
    count = ledger.export_otel_jsonl(dest, mission_id=mission_id, runtime_root=root / DEFAULT_RUNTIME_RELPATH) if fmt == "otel" else ledger.export_langfuse(dest, mission_id=mission_id)
    console.print(f"[green]OK[/green] {count} trace(s) exportée(s) au format {fmt} → {dest}")


# ── Dispatch par cascade (issue #323) ─────────────────────────────────────────
# Le lot 3 attend le moteur de flow (#204). En attendant, la topologie hybride
# de l'épic — l'hôte tient la session, le kit remet une tranche de travail à un
# exécuteur puis applique le gate — se livre ici au niveau d'une tâche unique,
# en croisant la classe de vérifiabilité (#309) et le registre par palier de
# coût (#310). Pas de juge LLM ; le worktree par tâche et le merge vérifié sont
# `task worktree` / `task merge` (W5-02) ; c'est un `--check` mécanique qui décide.

_VERDICT_ICON: dict[str, str] = {
    "green": "[green]vert[/green]",
    "red": "[red]rouge[/red]",
    "rate_limit": "[yellow]limite/429[/yellow]",
    "quota": "[yellow]forfait épuisé[/yellow]",
    "overloaded": "[yellow]surcharge/529[/yellow]",
    "timeout": "[yellow]timeout[/yellow]",
    # « acceptance inexécutable » (issue #428) : un `--check` n'a rendu aucun
    # verdict exploitable (binaire absent, pytest 5/4, erreur d'import) — la
    # cascade s'est arrêtée net, jamais un vert.
    "unrunnable": "[red]acceptance inexécutable[/red]",
}


def _print_attempt(attempt: Any) -> None:
    icon = _VERDICT_ICON.get(attempt.verdict, attempt.verdict)
    tokens = f", {attempt.usage.render()}" if attempt.usage else ""
    console.print(
        f"  [{attempt.attempt}] {attempt.tier:6} {attempt.provider}/{attempt.model} "
        f"— {icon} [dim]({attempt.duration_s:.1f}s{tokens})[/dim]"
    )


def _emit_dispatch(ctx: typer.Context, report: Any) -> None:
    if _fmt(ctx) == "json":
        typer.echo(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
        raise typer.Exit(report.exit_code)

    if report.refusal is not None:
        console.print(f"[red]✗[/red] {report.task_id} — {report.refusal_message}")
        if report.start_tier is not None:
            console.print(
                f"[dim]  départ retenu : {report.start_tier} — {escape(report.start_tier_reason or '')}[/dim]"
            )
        elif report.start_tier_reason:  # refus du routeur (K9) : pas de palier, un motif
            console.print(f"[dim]  motif : {escape(report.start_tier_reason)}[/dim]")
        raise typer.Exit(report.exit_code)

    if report.dry_run:
        console.print(f"[bold]{report.task_id}[/bold] — vérifiabilité {report.verifiability}")
        console.print(f"  départ : {report.start_tier} [dim]({escape(report.start_tier_reason or '')})[/dim]")
        console.print(f"  chaîne prévue : {' → '.join(report.planned_chain)}")
        console.print("  [dim]" + escape(report.prompt).replace("\n", "\n  ") + "[/dim]")
        raise typer.Exit(0)

    console.print(f"[dim]départ : {report.start_tier} — {escape(report.start_tier_reason or '')}[/dim]")
    for attempt in report.attempts:
        _print_attempt(attempt)
        for check in attempt.checks:
            marque = "[green]OK[/green]" if check.ok else "[red]✗[/red]"
            console.print(f"        {marque} {escape(check.cmd)}")
        for warning in attempt.uncertainty_warnings:
            console.print(f"        [yellow]![/yellow] {escape(warning)}")

    if report.succeeded:
        console.print(f"[green]OK[/green] {report.task_id} — vert au bout de {len(report.attempts)} tentative(s)")
        if report.transitioned_to:
            console.print(f"[dim]transition : → {report.transitioned_to} (vérification requise, V1)[/dim]")
        elif report.transition_refused:
            console.print(f"[yellow]![/yellow] transition non appliquée : {report.transition_refused}")
        if report.review is not None:
            _print_review(report.review, [str(p) for p in report.review_files], report.review_note)
    elif report.unrunnable is not None:
        console.print(f"[red]✗[/red] {report.task_id} — acceptance inexécutable : {escape(report.unrunnable)}")
    else:
        console.print(
            f"[red]✗[/red] {report.task_id} — chaîne épuisée, {len(report.attempts)} tentative(s), aucun vert"
        )
    _print_uncertainties([u.to_dict() for u in report.uncertainties])
    raise typer.Exit(report.exit_code)


def _print_review(
    review: str, review_files: list[str], review_note: str | None, target: Console | None = None
) -> None:
    """Rendu texte de la classe de relisibilité (#327) — les mêmes données que ``to_dict()``.

    ``target`` : la console du rendu appelant (``out`` pour ``show``) ; défaut stderr.
    """
    cible = target or console
    label = "[red]requise[/red]" if review == "review_required" else "[dim]optionnelle[/dim]"
    cible.print(f"[bold]relecture[/bold] : {label}")
    for path in review_files:
        cible.print(f"  [dim]- {escape(path)}[/dim]")
    if review_note:
        cible.print(f"  [dim]{escape(review_note)}[/dim]")


def _print_uncertainties(uncertainties: list[dict[str, Any]], target: Console | None = None) -> None:
    """Rendu texte des incertitudes déclarées (#328) — silencieux si la liste est vide."""
    if not uncertainties:
        return
    cible = target or console
    cible.print(f"[bold]incertitudes déclarées[/bold] ({len(uncertainties)}) :")
    for item in uncertainties:
        cible.print(f"  - {escape(str(item.get('where', '')))} : {escape(str(item.get('what', '')))}")
        cible.print(f"    [dim]{escape(str(item.get('why', '')))}[/dim]")


@task_app.command("dispatch")
def task_dispatch(
    ctx: typer.Context,
    task_id: Annotated[str, typer.Argument(help="Identifiant de la tâche.")],
    check: Annotated[
        list[str] | None,
        typer.Option("--check", help="Commande dont le code de sortie 0 vaut vert (répétable, toutes doivent l'être)."),
    ] = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Montrer la classe, la chaîne et le prompt sans appeler.")
    ] = False,
    max_tier: Annotated[
        str | None, typer.Option("--max-tier", help="Ne pas dépasser ce palier (cheap, mid, strong).")
    ] = None,
    start_tier: Annotated[
        str | None,
        typer.Option(
            "--start-tier",
            help=(
                "Forcer le palier de départ (cheap, mid, strong), en ignorant la recommandation tirée de "
                "l'historique des dispatchs (`grimoire providers history`)."
            ),
        ),
    ] = None,
    provider: Annotated[str | None, typer.Option("--provider", help="Restreindre la cascade à ce fournisseur.")] = None,
    timeout: Annotated[float, typer.Option("--timeout", help="Timeout d'un appel fournisseur, en secondes.")] = 600.0,
    agent: Annotated[
        str | None,
        typer.Option(
            "--agent",
            help=(
                "Agent au nom duquel dispatcher : son `context` déclaré "
                "(frontmatter de son fichier) s'ajoute au contrat de la tâche "
                "dans le prompt, rien de plus (issue #373)."
            ),
        ),
    ] = None,
    project_root: _PROJECT_ROOT = Path(),
    ledger_root: _LEDGER_ROOT = _DEFAULT_LEDGER,
    actor: _ACTOR = "cli",
) -> None:
    """Délègue une tâche en cascade, du palier de départ au plus cher.

    La classe de vérifiabilité décide qui a le droit d'appeler : une tâche V2
    (aucun verdict mécanique ni revue reconnue) est refusée avant tout appel.
    Le palier de départ vient, sauf `--start-tier` explicite, de
    l'historique des dispatchs passés pour ce couple (type de tâche, classe)
    — voir `grimoire providers history` (issue #312) : `cheap`/`mid` pour
    V0/V1 tant que rien ne le contredit. Au vert, une tâche V1 passe en
    `needs_verification` au lieu d'être considérée close — le check
    mécanique n'est ici qu'un indice, la classe exige encore un regard
    humain.

    Sans `--check`, le dispatch est refusé : la classe dit que le verdict est
    mécanique, encore faut-il dire lequel. Un fournisseur sans `invocation`
    déclarée n'est jamais candidat.
    """
    from grimoire.missions.dispatch import run_dispatch
    from grimoire.providers.registry import SUPPORTED_MODEL_TIERS

    if max_tier is not None and max_tier not in SUPPORTED_MODEL_TIERS:
        console.print(f"[red]✗[/red] Palier inconnu : {max_tier} (attendu : {', '.join(SUPPORTED_MODEL_TIERS)})")
        raise typer.Exit(2)
    if start_tier is not None and start_tier not in SUPPORTED_MODEL_TIERS:
        console.print(f"[red]✗[/red] Palier inconnu : {start_tier} (attendu : {', '.join(SUPPORTED_MODEL_TIERS)})")
        raise typer.Exit(2)

    service = _service(project_root, ledger_root)
    _require_task(service, task_id)
    try:
        report = run_dispatch(
            service,
            task_id,
            checks=tuple(check or ()),
            max_tier=max_tier,
            start_tier=start_tier,
            provider_id=provider,
            dry_run=dry_run,
            call_timeout=timeout,
            actor=actor,
            agent=agent,
            project_root=project_root,
        )
    except LaunchHeldError as exc:  # retenu (pause, limite) : rien d'autre ne part, la tâche attend
        if _fmt(ctx) == "json":
            paid = [attempt.to_dict() for attempt in exc.paid]
            held = {"task_id": task_id, "refusal": "held", "reason": str(exc), "attempts": paid}
            typer.echo(json.dumps(held, ensure_ascii=False))
        else:
            for attempt in exc.paid:  # déjà payées avant que le frein tombe
                _print_attempt(attempt)
            console.print(f"[red]✗[/red] {task_id} — {escape(str(exc))}")
        raise typer.Exit(1) from exc
    _emit_dispatch(ctx, report)


# ── Migration depuis un board scaffoldé sans ledger (ADR-007, lot 4.1) ────────
# Additive : aucune commande existante n'est renommée ni supprimée. Ne touche
# ni `grimoire standard init` ni `grimoire up` — ce lot ne fait qu'exposer le
# moteur de migration ; les brancher au point d'entrée est le lot suivant.


@task_app.command("migrate-standard")
def task_migrate_standard(
    ctx: typer.Context,
    path: Annotated[Path, typer.Argument(help="Racine du projet à migrer.")] = Path(),
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Compter sans rien écrire.")] = False,
    restore: Annotated[str, typer.Option("--restore", help="Restaurer un instantané par son horodatage.")] = "",
    ledger_root: Annotated[
        Path | None, typer.Option("--ledger-root", help="Racine du Mission Ledger (défaut : celle du projet).")
    ] = None,
) -> None:
    """Importe dans le Mission Ledger les tâches d'un board scaffoldé sans lui.

    ADR-007 : `grimoire standard init` peut scaffolder `task-board.yaml` sans
    jamais ouvrir de ledger. Cette commande ferme l'écart pour un projet déjà
    dans cet état — idempotente (rejouer ne change rien) et réversible
    (`--restore`, même patron que `grimoire migrate`).
    """
    from grimoire.missions.task_unification import migrate_standard_tasks, restore_task_unification

    root = path.resolve()

    if restore:
        try:
            restored = restore_task_unification(root, restore)
        except FileNotFoundError as exc:
            console.print(f"[red]✗[/red] {exc}")
            raise typer.Exit(1) from exc
        if _fmt(ctx) == "json":
            typer.echo(json.dumps({"restored": restored}, indent=2, ensure_ascii=False))
            return
        if not restored:
            console.print("[dim]Rien à restaurer pour cet horodatage.[/dim]")
            return
        console.print(f"[green]OK[/green] {len(restored)} chemin(s) restauré(s) :")
        for item in restored:
            console.print(f"  - {item}")
        return

    report = migrate_standard_tasks(root, ledger_root=ledger_root, dry_run=dry_run)
    if _fmt(ctx) == "json":
        typer.echo(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
        return
    if report.tasks_read == 0:
        console.print("[dim]Aucun task-board.yaml à migrer.[/dim]")
        return
    prefix = "[dim](dry-run)[/dim] " if dry_run else ""
    console.print(
        f"{prefix}[green]OK[/green] {report.tasks_read} tâche(s) lue(s), "
        f"{report.tasks_imported} importée(s), {report.tasks_skipped} déjà présente(s)."
    )
    if not dry_run and report.snapshot_path:
        console.print(f"[dim]Instantané : {report.snapshot_path} (restaurer avec --restore {report.stamp})[/dim]")


# K6 (issue #771) : `ask`, `answer`, `wait`, `resume`, `wake`, `note`, `decisions`, `lint-decisions`
# vivent dans leur module — celui-ci porte déjà de quoi se relire.
from grimoire.cli.cmd_task_waiting import register as _register_waiting  # noqa: E402

_register_waiting(task_app)

# W5-02 : `task worktree` et `task merge`, dans leur module (plafond de taille d'un module).
from grimoire.cli.cmd_task_worktree import register_worktree_commands  # noqa: E402

register_worktree_commands(task_app)

# W3-03 : `task approve-check`, dans son module (plafond de taille d'un module).
from grimoire.cli.cmd_task_approve import register_approve_commands  # noqa: E402

register_approve_commands(task_app)

# W3-01 : `task review`, dans son module (plafond de taille d'un module).
from grimoire.cli.cmd_task_review import register_review_commands  # noqa: E402

register_review_commands(task_app)
from grimoire.cli.cmd_task_arbitrate import register_arbitrate_commands  # noqa: E402

register_arbitrate_commands(task_app)  # GAO-r-le-arbitre-001 : `task arbitrate`, hors du module (cliquet)

from grimoire.cli.cmd_task_import import register_import_command  # noqa: E402

register_import_command(task_app)

from grimoire.cli.cmd_task_wave import register_wave_commands  # noqa: E402

register_wave_commands(task_app)

# R03 : `task import-a2a`, dans son module (plafond de taille).
from grimoire.cli.cmd_task_a2a import register_a2a_commands  # noqa: E402

register_a2a_commands(task_app)

# W4-01 : `task fold-usage` et l'usage affiché par `task show`, dans leur module (plafond de taille).
from grimoire.cli.cmd_task_usage import _usage_line, _usage_of, register_usage_commands  # noqa: E402

register_usage_commands(task_app)

# `task attach` (avec --host, lot C2 de #1280) dans son module (plafond de taille).
from grimoire.cli.cmd_task_attach import register_attach_command  # noqa: E402

register_attach_command(task_app)
