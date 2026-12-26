"""``grimoire task add`` : ouvrir une tâche, ou en proposer le découpage (R07, R24).

Hors de :mod:`grimoire.cli.cmd_task` pour le plafond de taille d'un module ;
:func:`register_add_command` l'accroche au groupe ``task``, à la place d'origine.
La logique — critères, risque, finition, écriture — vit dans
:class:`grimoire.missions.service.TaskService`, que l'outil MCP ``task_add`` appelle aussi.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.markup import escape


def register_add_command(app: typer.Typer) -> None:
    """Accroche ``add`` et ``classify`` au groupe *app*."""
    app.command("add")(task_add)
    app.command("classify")(task_classify)


def task_add(
    ctx: typer.Context,
    title: Annotated[str, typer.Argument(help="Ce que la tâche accomplit (inutile avec --intake).")] = "",
    acceptance: Annotated[
        list[str] | None, typer.Option("--acceptance", "-a", help="Critère d'acceptation (répétable ; au moins un).")
    ] = None,
    mission: Annotated[str, typer.Option("--mission", help="Mission de rattachement.")] = "",
    owner: Annotated[str, typer.Option("--owner", help="Qui en répond.")] = "",
    evidence: Annotated[list[str] | None, typer.Option("--expect-evidence", help="Preuve attendue (répétable).")] = None,
    ready: Annotated[bool, typer.Option("--ready", help="La rendre réclamable tout de suite (proposed → ready, gate compris).")] = False,
    check: Annotated[
        list[str] | None,
        typer.Option("--check", help="Commande dont le code de sortie 0 rend le verdict (répétable) ; sans elle, jamais V0 (#772)."),
    ] = None,
    files: Annotated[
        list[str] | None,
        typer.Option("--file", help="Fichier que la tâche touchera (répétable) ; `task waves` signale ceux que deux tâches parallèles partagent."),
    ] = None,
    test_depth: Annotated[
        str,
        typer.Option(
            "--test-depth",
            help="Profondeur de test exigée à la fermeture : floor, standard, strict, ou auto (celle de `ceremony suggest`).",
        ),
    ] = "",
    description: Annotated[
        str,
        typer.Option("--description", "-d", help="Contexte, pourquoi, pistes : ce que l'agent qui réclame la tâche doit savoir au-delà du titre (#714)."),
    ] = "",
    description_file: Annotated[
        Path | None,
        typer.Option("--description-file", help="Même chose, lue depuis un fichier texte (brief long)."),
    ] = None,
    finition: Annotated[
        str,
        typer.Option(
            "--finition",
            help="Finition du livrable : maquette ou peaufine. Sans option, celle de la phase de project-context.yaml (R24).",
        ),
    ] = "",
    data_class: Annotated[
        str,
        typer.Option(
            "--data-class",
            help="Classe des données que la tâche fait lire. Sans option, `routing.default_data_class` du registre ; sans les deux, aucun fournisseur externe (#1133).",
        ),
    ] = "",
    requirement: Annotated[
        str,
        typer.Option(
            "--requirement",
            help="L'exigence que la tâche sert (REQ-001, ou <chantier>/REQ-001) : le gate `ready` exige qu'elle soit validée par la MOA (#1342).",
        ),
    ] = "",
    nature: Annotated[
        str,
        typer.Option(
            "--nature",
            help="Nature de la demande (anomalie, incident, question…) ; `question` et `incident` sont exemptées du gate d'exigence (#1342).",
        ),
    ] = "",
    intake: Annotated[
        str,
        typer.Option(
            "--intake",
            help="Propose, sans rien écrire, le type, le risque et les tâches d'une demande (JSON) : `task add --intake \"<texte>\"` (R07).",
        ),
    ] = "",
    create: Annotated[
        bool,
        typer.Option(
            "--create",
            help="Avec --intake : crée les tâches proposées non critiques (prêtes si une --check les vérifie) au lieu de les seulement lister.",
        ),
    ] = False,
    json_out: Annotated[
        bool, typer.Option("--json", help="Avec --intake --create : rend les ids créés en JSON (comme `-o json`)."),
    ] = False,
    project_root: Annotated[Path, typer.Option("--project-root", help="Racine du projet (pour les gates de preuve).")] = Path(),
    ledger_root: Annotated[Path, typer.Option("--ledger-root", help="Racine du Mission Ledger.")] = Path("_grimoire-runtime-output/ledger"),
    actor: Annotated[str, typer.Option("--actor", help="Qui agit.")] = "cli",
) -> None:
    """Ouvre une tâche dans le Mission Ledger.

    Un critère d'acceptation au moins est exigé — c'est le ledger qui le
    réclame, pas cette commande : une tâche dont on ne sait pas dire quand
    elle est finie ne peut pas être vérifiée, donc pas fermée. Le même
    service sert l'outil MCP ``task_add`` (issue #638).

    ``--intake`` n'ouvre rien : il classe la demande (type, risque, périmètre,
    tâches proposées) par l'intake déterministe et rend le JSON, à relire avant
    de créer les tâches une à une.
    """
    from grimoire.cli.cmd_task import _fmt, _refuse, _service, console
    from grimoire.core.exceptions import GrimoireError
    from grimoire.missions.schemas import TaskCheck
    from grimoire.missions.service import TaskRefusedError

    if intake:
        if create:
            _create_intake(
                ctx, intake, title=title, acceptance=acceptance, check=check, as_json=json_out,
                service=_service(project_root, ledger_root), actor=actor, console=console,
            )
            return
        _emit_intake(intake, title=title, acceptance=acceptance, console=console)
        return
    if not title.strip():
        console.print("[red]✗[/red] titre manquant : `grimoire task add \"<titre>\" -a \"<critère>\"`")
        raise typer.Exit(2)
    if not acceptance:
        console.print("[red]✗[/red] --acceptance manquant : au moins un critère d'acceptation est exigé")
        raise typer.Exit(2)
    if description and description_file is not None:
        console.print("[red]✗[/red] --description et --description-file sont exclusifs")
        raise typer.Exit(2)
    if description_file is not None:
        try:
            description = description_file.read_text(encoding="utf-8")
        except OSError as exc:
            console.print(f"[red]✗[/red] --description-file illisible : {exc}")
            raise typer.Exit(2) from exc
    service = _service(project_root, ledger_root)
    checks = tuple(TaskCheck(cmd=c) for c in (check or ()) if c.strip())
    if test_depth == "auto":
        test_depth = _auto_test_depth(project_root, title, tuple(acceptance), tuple(evidence or ()), bool(checks))
    try:
        added = service.add(
            title, tuple(acceptance), mission_id=mission, owner=owner,
            expected_evidence=tuple(evidence or ()), actor=actor, ready=ready,
            checks=checks, files=tuple(files or ()), test_depth=test_depth,
            description=description, finition=finition, data_class=data_class,
            requirement=requirement, nature=nature,
        )
    except TaskRefusedError as refused:
        _refuse(ctx, refused)
    except GrimoireError as exc:
        console.print(f"[red]✗[/red] {escape(str(exc))}")
        raise typer.Exit(1) from exc
    if _fmt(ctx) == "json":
        typer.echo(json.dumps(added.to_dict(), indent=2, ensure_ascii=False))
        return
    _print_added(added.task)


def _emit_intake(text: str, *, title: str, acceptance: list[str] | None, console: Any) -> None:
    """Le JSON de l'intake sur stdout ; refusé, sans rien écrire, s'il se mêle à une création."""
    from grimoire.missions.intake import intake_proposal

    if title or acceptance:
        console.print("[red]✗[/red] --intake propose sans créer : ne se combine ni avec un titre ni avec --acceptance")
        raise typer.Exit(2)
    if not text.strip():
        console.print("[red]✗[/red] --intake attend le texte de la demande")
        raise typer.Exit(2)
    typer.echo(json.dumps(intake_proposal(text), indent=2, ensure_ascii=False))


def _create_intake(
    ctx: typer.Context, text: str, *, title: str, acceptance: list[str] | None, check: list[str] | None, as_json: bool,
    service: Any, actor: str, console: Any,
) -> None:
    """`--intake --create` : crée les propositions non critiques ; les critiques sont listées, jamais créées."""
    from grimoire.missions.intake_tasks import create_from_proposals, proposals_for

    if title or acceptance:
        console.print("[red]✗[/red] --intake --create ne se combine ni avec un titre ni avec --acceptance")
        raise typer.Exit(2)
    if not text.strip():
        console.print("[red]✗[/red] --intake attend le texte de la demande")
        raise typer.Exit(2)
    proposals = proposals_for(text)
    command = next((c.strip() for c in (check or ()) if c.strip()), "")
    chosen = [p for p in proposals if p["checked"]]
    skipped = [p["title"] for p in proposals if not p["checked"]]
    try:
        created = create_from_proposals(
            service, [{**p, "check": command} for p in chosen], actor=actor, origin="cli",
        )
    except ValueError as exc:
        console.print(f"[red]✗[/red] {escape(str(exc))}")
        raise typer.Exit(1) from exc
    from grimoire.cli.cmd_task import _fmt

    if as_json or _fmt(ctx) == "json":
        typer.echo(json.dumps({"created": created, "skipped_critical": skipped}, indent=2, ensure_ascii=False))
        return
    for entry in created:
        console.print(f"[green]✓[/green] {entry['id']} ({entry['status']}) {escape(entry['title'])}")
        if entry["reason"]:
            console.print(f"    [yellow]{escape(entry['reason'])}[/yellow]")
    for name in skipped:
        console.print(f"[yellow]·[/yellow] non créée (risque critique, à décider à la main) : {escape(name)}")


def print_criterion_diagnostics(task: Any, target: Any) -> None:
    """Rend chaque critère : motif reconnu, reformulation s'il fait V2, et avertissements.

    Partagé par ``task add``, ``task show`` et ``task classify --explain`` —
    une seule lecture du classement (:func:`~grimoire.missions.verifiability.diagnose`),
    pour que les trois surfaces nomment le même critère fautif.
    """
    from grimoire.missions.verifiability import diagnose

    for conseil in diagnose(task):
        motif = conseil.pattern or "non reconnu"
        target.print(f"    [dim]- {escape(conseil.criterion)} → {motif}[/dim]")
        if conseil.verdict == "ambigu":
            target.print(f"      [yellow]fait tomber en V2[/yellow] : {escape(conseil.reformulation)}")
        for message in conseil.warning_messages:
            target.print(f"      [yellow]![/yellow] {escape(message)}")


#: Qui dira que le critère est rempli, selon le verdict de :func:`~grimoire.missions.verifiability.diagnose`.
_WHO_JUDGES = {
    "mecanique": "Grimoire lancera la commande pour le vérifier.",
    "sans_commande": "une commande peut le vérifier ; donne-la avec --check et Grimoire la lancera.",
    "revue": "quelqu'un le relira.",
    "ambigu": "aucune commande ne peut le vérifier, ce sera à toi de dire si c'est bon.",
}
#: Ce qu'il vaut mieux savoir avant de confier la tâche.
_BEFORE_YOU_HAND_IT = {
    "validation_personne": "Il attend l'avis d'une personne : un agent ne peut pas répondre à sa place.",
    "depense_payante": "Il demande une dépense : décide-la avant de confier la tâche.",
}


def _print_added(task: Any) -> None:
    """La tâche ouverte, et qui dira qu'elle est finie. Le classement complet est dans ``task classify --explain`` (#876)."""
    from grimoire.cli.cmd_task import console
    from grimoire.missions.board import state_word
    from grimoire.missions.verifiability import diagnose

    console.print(f"[green]Tâche ajoutée[/green] : {task.id} ({state_word(task)})")
    console.print(f"  {escape(task.title)}")
    criteria = diagnose(task)
    for conseil in criteria:
        judge = "sans_commande" if conseil.verdict == "mecanique" and not task.checks else conseil.verdict
        console.print(f"  Fini quand « {escape(conseil.criterion)} » : {_WHO_JUDGES[judge]}")
        for code in conseil.warnings:
            console.print(f"    [yellow]![/yellow] {_BEFORE_YOU_HAND_IT[code]}")
    if any(conseil.verdict == "ambigu" for conseil in criteria):
        console.print(f"  Pour qu'une commande s'en charge : grimoire task classify {task.id} --explain")


def task_classify(
    ctx: typer.Context,
    task_id: Annotated[str, typer.Argument(help="Identifiant de la tâche.")],
    explain: Annotated[
        bool,
        typer.Option(
            "--explain",
            help="Détail critère par critère : motif, verdict, reformulation et avertissements.",
        ),
    ] = False,
    project_root: Annotated[Path, typer.Option("--project-root", help="Racine du projet.")] = Path(),
    ledger_root: Annotated[Path, typer.Option("--ledger-root", help="Racine du Mission Ledger.")] = Path("_grimoire-runtime-output/ledger"),
) -> None:
    """Explique le classement de vérifiabilité d'une tâche (texte et JSON).

    Nomme les critères qui font tomber la tâche en V2, propose leur
    reformulation, et signale ceux qui attendent une personne ou une dépense
    payante. Même calcul que ``task show`` et ``task dispatch`` — jamais une
    seconde classification. Sans ``--explain``, le résumé suffit ; avec, le
    diagnostic critère par critère est rendu.
    """
    from grimoire.cli.cmd_task import _fmt, _require_task, _service, console
    from grimoire.missions.dispatch_advice import dispatch_advice, model_hint
    from grimoire.missions.verifiability import as_dict, diagnose

    service = _service(project_root, ledger_root)
    task = _require_task(service, task_id)
    advice = dispatch_advice(task, service.home_root)
    verifiabilite = as_dict(task)
    if _fmt(ctx) == "json":
        payload = {
            "task_id": task.id,
            "class": verifiabilite["class"],
            "explanation": verifiabilite["explanation"],
            "reason": verifiabilite["reason"],
            "recommended_model": advice["recommended_model"],
            "model_tier": advice["model_tier"],
            "agents_advice": advice["agents_advice"],
            "v2_causes": verifiabilite["v2_causes"],
            "warnings": verifiabilite["warnings"],
            "criteria": [conseil.to_dict() for conseil in diagnose(task)],
        }
        typer.echo(json.dumps(payload, indent=2, ensure_ascii=False))
        return
    console.print(f"[bold]{task.id}[/bold] — vérifiabilité {verifiabilite['class']}")
    console.print(f"  {escape(verifiabilite['explanation'])}")
    console.print(f"  motif : {escape(verifiabilite['reason'])}")
    console.print(f"  modèle recommandé : {model_hint(advice)} [dim](palier : {advice['model_tier']})[/dim]")
    console.print(f"  agents : {advice['agents_advice']}")
    if explain:
        print_criterion_diagnostics(task, console)
    else:
        for cause in verifiabilite["v2_causes"]:
            console.print(
                f"  [yellow]→ V2[/yellow] : {escape(cause['criterion'])} — {escape(cause['reformulation'])}"
            )
    for warning in verifiabilite["warnings"]:
        console.print(f"  [yellow]![/yellow] {escape(warning['criterion'])} : {escape(warning['message'])}")


def _auto_test_depth(
    project_root: Path, title: str, acceptance: tuple[str, ...], evidence: tuple[str, ...], has_checks: bool,
) -> str:
    """La profondeur de la route que `ceremony suggest` calcule pour cette tâche (W6-01).

    Les fichiers touchés ne sont pas connus à la création : la route ne descend
    pas sous `checked`, donc jamais sous `standard`.
    """
    from grimoire.core.execution_needs import resolve_need
    from grimoire.missions.ceremony import inputs_for, suggest

    inputs = inputs_for(
        title=title, acceptance=acceptance, expected_evidence=evidence, has_checks=has_checks, files=None,
        test_runner=resolve_need("test-runner", project_root.resolve()).command, impact_files=None,
    )
    return suggest(inputs).route.test_depth.value
