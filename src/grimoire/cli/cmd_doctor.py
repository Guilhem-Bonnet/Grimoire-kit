"""``grimoire doctor`` — le projet est-il sain, et sinon quoi réparer.

Un contrôle est une fonction qui reçoit un :class:`Context` et rend des
résultats ``{"name", "passed", "detail", …}``. :data:`CHECKS` les enchaîne dans
l'ordre du rapport ; l'affichage et le JSON ne vivent qu'ici. Un contrôle qui
lève une exception inattendue rend un échec à son nom, les suivants tournent.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Iterable
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.markup import escape

from grimoire.__version__ import __version__
from grimoire.cli._shared import _log_operation, _timed_phase, output_format
from grimoire.cli.app import _MEMORY_DIR, _REQUIRED_DIRS, console
from grimoire.cli.doctor_summary import conclusion, severity, short_report, tally
from grimoire.core import layout
from grimoire.core.command_line import join_command
from grimoire.core.config import GrimoireConfig, badly_written_line
from grimoire.core.exceptions import GrimoireConfigError

Result = dict[str, Any]


@dataclass
class Context:
    """Ce qu'un contrôle reçoit. ``cfg`` est posé par ``config_valid``, ``fixed`` par ``--fix``."""

    target: Path
    fix: bool
    cfg: GrimoireConfig | None = None
    fixed: list[str] = field(default_factory=list)


def _result(name: str, detail: str, *, passed: bool = True, **extra: Any) -> Result:
    return {"name": name, "passed": passed, "detail": detail, **extra}


# ── Contrôles ────────────────────────────────────────────────────────────────


def _config_exists(ctx: Context) -> Iterable[Result]:
    found = (ctx.target / "project-context.yaml").is_file()
    if found:
        yield _result("config_exists", "project-context.yaml found")
    else:
        yield _result("config_exists", "Il n'y a pas encore de Grimoire dans ce dossier.", passed=False,
                      remedy="grimoire start")


def _config_valid(ctx: Context) -> Iterable[Result]:
    try:
        ctx.cfg = GrimoireConfig.from_yaml(ctx.target / "project-context.yaml")
    except GrimoireConfigError as exc:
        if line := badly_written_line(exc):
            detail = f"project-context.yaml est mal écrit à la ligne {line} : Grimoire ne lit plus tes réglages."
            yield _result("config_valid", detail, passed=False, remedy="corrige cette ligne, puis relance grimoire doctor")
            return
        detail = f"Grimoire ne comprend pas un réglage de project-context.yaml : {exc.args[0]}"
        yield _result("config_valid", detail, passed=False, remedy="grimoire validate")
    else:
        yield _result("config_valid", f"Config valid — project: {ctx.cfg.project.name}")


def _structure(ctx: Context) -> Iterable[Result]:
    for name in (*_REQUIRED_DIRS, _MEMORY_DIR):
        path = ctx.target / name
        present = path.is_dir()
        if not present and ctx.fix:
            path.mkdir(parents=True, exist_ok=True)
            ctx.fixed.append(name)
            yield _result(f"dir_{name}", f"{name}/ created (--fix)")
        else:
            if present:
                yield _result(f"dir_{name}", f"{name}/ present")
            else:
                yield _result(f"dir_{name}", f"Le dossier {name} manque.", passed=False,
                              remedy="grimoire doctor --fix")


def _archetype(ctx: Context) -> Iterable[Result]:
    if ctx.cfg and ctx.cfg.agents.archetype:
        yield _result("archetype", f"Archetype configured: {ctx.cfg.agents.archetype}")


def _model_rates(ctx: Context) -> Iterable[Result]:
    """Tarifs de coût datés de plus de 120 jours : avertissement, le coût reste un ordre de grandeur."""
    from grimoire.tools.cost_model import rate_card_age_warning

    if warning := rate_card_age_warning(date.today()):
        yield _result("model_rates_dated", f"avertissement : {warning}")


def _artifact_fix(ctx: Context) -> Iterable[Result]:
    """``--fix`` : régénère wrappers d'agents et ``.mcp.json`` manquants, sans rien écraser."""
    from grimoire.cli.cmd_up import repair_project_artifacts

    try:
        regenerated = repair_project_artifacts(ctx.target)
    except OSError as exc:
        regenerated = []
        detail = f"Des fichiers du projet n'ont pas pu être recréés, la réparation est incomplète : {exc}"
        yield _result("artifact_fix", detail, passed=False)
    for label in regenerated:
        ctx.fixed.append(label)
        yield _result(f"fix_{label}", f"{label} regenerated (--fix)")


def _agents_discoverable(ctx: Context) -> Iterable[Result]:
    """#33 : des agents déployés sans wrapper VS Code sont invisibles.

    #177 : ne vaut que si Copilot est un hôte activé — un projet qui ne l'a ni
    déclaré ni détecté n'a légitimement aucun wrapper à montrer.
    """
    from grimoire.bridges.schemas import HostId
    from grimoire.hosts.detection import enabled_host_ids

    if ctx.cfg is None or HostId.GITHUB_COPILOT not in enabled_host_ids(ctx.target, ctx.cfg):
        return
    agents = [
        f for f in layout.layered_files(ctx.target, layout.AGENTS_SUBDIR).values() if not f.name.endswith(".tpl.md")
    ]
    if not agents:
        return
    wrappers_dir = ctx.target / ".github" / "agents"
    wrappers = list(wrappers_dir.glob("*.agent.md")) if wrappers_dir.is_dir() else []
    if wrappers:
        yield _result("agents_discoverable", f"{len(wrappers)} VS Code agent wrapper(s) in .github/agents/")
    else:
        yield _result(
            "agents_discoverable",
            f"{len(agents)} agent(s) installé(s), mais VS Code ne les voit pas : tu ne peux pas les y appeler.",
            passed=False,
            remedy="grimoire doctor --fix",
        )


def _kit_integrity(ctx: Context) -> Iterable[Result]:
    """Les fichiers de Grimoire sont là, les chemins qu'ils citent existent, et les agents routés sont installés."""
    from grimoire.core.integrity import integrity_checks, kit_is_missing

    if kit_is_missing(ctx.target):
        yield _result("kit_installed", "Les agents et les méthodes de Grimoire ne sont pas dans ce projet.",
                      level="warn", remedy="grimoire up")
    for name, passed, detail in integrity_checks(ctx.target):
        entry = _result(name, detail, passed=passed)
        if not passed:
            entry["remedy"] = "grimoire up"
        yield entry


def _in_a_project(ctx: Context) -> Iterable[Result]:
    """Installé dans le dossier personnel, Grimoire change ce que fait l'assistant dans tous les projets."""
    if layout.holds_every_project(ctx.target.resolve()):
        yield _result(
            "in_a_project",
            "Grimoire est installé dans le dossier qui contient tous tes projets : il change ce que fait ton assistant partout.",
            level="warn",
            remedy=f"grimoire uninstall {join_command(str(ctx.target.resolve()))}",
        )


def _tool_version(ctx: Context) -> Iterable[Result]:
    """#510 : l'outil qui pilote le projet est-il plus vieux que son kit ? Jamais FAIL."""
    from grimoire.tools.project_health import tool_version_gap

    gap = tool_version_gap(ctx.target)
    if gap is None:
        return
    if gap["outdated"]:
        yield _result(
            "tool_version",
            f"Ton outil grimoire {gap['installed']} est plus ancien que le kit du projet "
            f"{gap['aligned']} : des fonctions peuvent manquer.",
            level="warn",
            remedy="grimoire update",
        )
    else:
        yield _result(
            "tool_version",
            f"outil grimoire {gap['installed']} à jour vis-à-vis du kit du projet ({gap['aligned']})",
        )


def _trust_level(ctx: Context) -> Iterable[Result]:
    """D-03 : les fichiers installés sont-ils ceux de leur RECORD ? Hors ligne ; FAIL s'ils ont changé."""
    from grimoire.tools.install_trust import local_trust

    verdict = local_trust()
    entry = _result("trust_level", f"trust_level={verdict.level} : {verdict.detail}", passed=verdict.ok,
                    trust_level=verdict.level)
    if not verdict.ok:
        from grimoire.cli.updater import reinstall_hint

        names = [problem.partition(" : ")[2] for problem in verdict.problems]
        listed = ", ".join(names[:3]) + (" et d'autres" if len(names) > 3 else "")
        entry["detail"] = f"Des fichiers de Grimoire ont changé depuis son installation : {listed}. Ne t'y fie pas tel quel."
        entry["remedy"] = reinstall_hint()
    yield entry


def _host_brake(ctx: Context) -> Iterable[Result]:
    """P86 : le frein de la version d'hôte courante est-il prouvé ?"""
    from grimoire.cli.doctor_brake import apply_host_brake_check

    found: list[Result] = []
    apply_host_brake_check(found, ctx.target)
    return found


def _notify_command(ctx: Context) -> Iterable[Result]:
    """I1 : la commande de notification du projet existe-t-elle ?"""
    from grimoire.cli.doctor_notify import apply_notify_check

    found: list[Result] = []
    apply_notify_check(found, ctx.target)
    return found


def _moa_moe(ctx: Context) -> Iterable[Result]:
    from grimoire.cli.doctor_moa_moe import apply_moa_moe_check

    found: list[Result] = []
    apply_moa_moe_check(found, ctx.target)
    return found


def _override_drift(ctx: Context) -> Iterable[Result]:
    """#427 : un override ne reçoit plus forcément les mises à jour du kit. Une entrée par override, jamais FAIL."""
    from grimoire.core.override_drift import describe_drift, project_override_drift

    for drift in project_override_drift(ctx.target):
        if drift.status == "fresh":
            continue  # à jour : pas de bruit sur chaque `doctor`
        level, detail = describe_drift(drift)
        entry = _result(f"override_drift_{drift.name}", detail, level=level)
        if level == "warn":
            entry["remedy"] = f"grimoire agent override {'convert' if drift.convertible else 'keep'} {drift.name}"
        yield entry


def _policy_budget_guard(ctx: Context) -> Iterable[Result]:
    from grimoire.core.policy_budget_guard_check import apply_policy_budget_guard_check

    found: list[Result] = []
    apply_policy_budget_guard_check(ctx.target, found)
    return found


def _task_unification(ctx: Context) -> Iterable[Result]:
    """Board du standard et Mission Ledger divergent-ils (ADR-007, #559) ?"""
    from grimoire.core.task_unification_doctor import task_unification_entry

    if entry := task_unification_entry(ctx.target):
        yield entry


def _profile_floor(ctx: Context) -> Iterable[Result]:
    """Plancher de profil committé (W2-07)."""
    from grimoire.core.profile_floor_doctor import profile_floor_entry

    if entry := profile_floor_entry(ctx.target):
        yield entry


def _skill_spec(ctx: Context) -> Iterable[Result]:
    """Conformité des skills à la spec Agent Skills (#874)."""
    from grimoire.cli.doctor_skills import apply_skill_spec_check

    found: list[Result] = []
    apply_skill_spec_check(ctx.target, found)
    return found


def _semantic(ctx: Context) -> Iterable[Result]:
    for warning in ctx.cfg.validate() if ctx.cfg else ():
        yield _result("semantic", warning, passed=False, remedy="grimoire validate")


def _hosts_enabled(ctx: Context) -> Iterable[Result]:
    """#177 : hôtes déclarés contre fichiers émis — INFO, WARN ou FAIL selon l'écart."""
    from grimoire.hosts.collect import build_surface
    from grimoire.hosts.detection import alias_for_host, enabled_host_ids
    from grimoire.hosts.emitters import emitter_for, supported_hosts

    assert ctx.cfg is not None
    surface = build_surface(ctx.target)
    enabled = enabled_host_ids(ctx.target, ctx.cfg)
    for host_id in supported_hosts():
        emitter = emitter_for(host_id)
        if emitter is None:  # pragma: no cover - registry is complete
            continue
        plan = emitter.plan(surface, ctx.target)
        yield from _host_findings(ctx.target, plan, alias_for_host(host_id), enabled=host_id in enabled)


def _host_findings(target: Path, plan: Any, alias: str, *, enabled: bool) -> Iterable[Result]:
    """Un hôte activé sans fichier (WARN) ou au fichier préservé non déclaré (FAIL) ; désactivé orphelin (INFO)."""
    from grimoire.hosts.emitters import host_conflict, owned_managed_paths

    owned = owned_managed_paths(plan, target)
    if enabled:
        if conflict := host_conflict(plan, target, alias):  # D-07 : `up` échoue dessus, doctor aussi
            yield _result(f"host_sync_{alias}", conflict[0], passed=False, remedy=conflict[1])
        if not owned:
            yield _result(
                f"host_missing_{alias}",
                f"{alias} est activé, mais Grimoire n'y a rien installé : il travaille sans les règles du projet.",
                level="warn",
                remedy="grimoire host sync",
            )
    elif owned:
        rels = [p.resolve().relative_to(target.resolve()).as_posix() for p in owned]
        yield _result(
            f"host_orphan_{alias}",
            f"Hôte {alias} désactivé mais {len(rels)} fichier(s) orphelin(s) : "
            f"{', '.join(rels)} — `grimoire host sync --prune-disabled` pour les retirer",
            level="info",
        )


def _memory(ctx: Context) -> Iterable[Result]:
    """Pile mémoire non démarrée (#619), index natif de chromadb fatal (#1059)."""
    from grimoire.cli.doctor_memory import apply_memory_checks

    assert ctx.cfg is not None
    found: list[Result] = []
    apply_memory_checks(ctx.cfg, found)
    return found


def _voice(ctx: Context) -> Iterable[Result]:
    """Vocal (#1343) : réglages, extra voice, moteurs — rien n'est chargé."""
    from grimoire.cli.doctor_voice import apply_voice_check

    assert ctx.cfg is not None
    found: list[Result] = []
    apply_voice_check(ctx.cfg.extra, found)
    return found


def _optional_dependencies(ctx: Context) -> Iterable[Result]:
    from importlib.metadata import PackageNotFoundError
    from importlib.metadata import version as pkg_version

    for package in ("qdrant-client", "ollama"):
        try:
            yield _result(f"optional_{package}", f"Optional: {package} {pkg_version(package)}")
        except PackageNotFoundError:
            yield _result(f"optional_{package}", f"Optional: {package} not installed", optional=True)


def _environment(ctx: Context) -> Iterable[Result]:
    """Sondes rapides (socket 0,5 s, sous-processus 2 s), jamais bloquantes."""
    from grimoire.cli.cmd_up import run_env_checks

    for chk in run_env_checks(ctx.target):
        entry = _result(chk.name, chk.detail, passed=chk.passed, level=chk.level, optional=chk.optional)
        if chk.remedy:
            entry["remedy"] = chk.remedy
        yield entry


def _agent_freshness(ctx: Context) -> Iterable[Result]:
    """#396 : dette d'usage, jamais FAIL ; sans données (journal absent ou trop jeune), INFO."""
    from grimoire.core.agent_freshness import format_freshness_detail, project_agent_freshness
    from grimoire.core.exceptions import GrimoireAgentError

    try:
        freshness = project_agent_freshness(ctx.target, ctx.cfg)
    except GrimoireAgentError as exc:
        yield _result("agent_freshness", f"Fraîcheur des agents non évaluée : {exc}", level="info")
        return
    level, detail = format_freshness_detail(freshness)
    entry = _result("agent_freshness", detail, level=level)
    if level == "warn":
        entry["stale_agents"] = [
            {"name": e.name, "last_seen": e.last_seen, "days_since": e.days_since} for e in freshness.stale_entries
        ]
    if freshness.too_recent_entries:
        entry["too_recent_agents"] = [e.name for e in freshness.too_recent_entries]
    yield entry


def _python_version(ctx: Context) -> Iterable[Result]:
    yield _result("python", f"Python {sys.version.split()[0]}")


@dataclass(frozen=True)
class Check:
    """Un contrôle et la façon de le lancer. ``phase`` est le nom que ``--profile`` affiche."""

    name: str
    run: Callable[[Context], Iterable[Result]]
    phase: str | None = None
    needs: str = ""  # attribut du contexte qui doit être vrai pour que le contrôle tourne


#: L'ordre est celui du rapport.
CHECKS: tuple[Check, ...] = (
    Check("config_exists", _config_exists, "config_check"),
    Check("config_valid", _config_valid, "config_parse"),
    Check("structure", _structure, "structure_check"),
    Check("archetype", _archetype),
    Check("model_rates_dated", _model_rates),
    Check("artifact_fix", _artifact_fix, "artifact_fix", needs="fix"),
    Check("agents_discoverable", _agents_discoverable, "agents_discoverable"),
    Check("kit_integrity", _kit_integrity, "kit_integrity"),
    Check("in_a_project", _in_a_project, "in_a_project"),
    Check("tool_version", _tool_version, "tool_version"),
    Check("trust_level", _trust_level, "trust_level"),
    Check("host_brake", _host_brake, "host_brake"),
    Check("notify_command", _notify_command, "notify_command"),
    Check("moa_moe", _moa_moe, "moa_moe"),
    Check("override_drift", _override_drift, "override_drift"),
    Check("policy_budget_guard", _policy_budget_guard, "policy_budget_guard"),
    Check("task_unification", _task_unification, "task_unification"),
    Check("profile_floor", _profile_floor, "profile_floor"),
    Check("skill_spec", _skill_spec, "skill_spec"),
    Check("semantic", _semantic),
    Check("hosts_enabled", _hosts_enabled, "hosts_enabled", needs="cfg"),
    Check("memory_checks", _memory, "memory_checks", needs="cfg"),
    Check("voice", _voice, "voice", needs="cfg"),
    Check("dependency_scan", _optional_dependencies, "dependency_scan"),
    Check("env_scan", _environment, "env_scan"),
    Check("agent_freshness", _agent_freshness, "agent_freshness"),
    Check("python", _python_version),
)


# ── Exécution et affichage ───────────────────────────────────────────────────

_TAGS = {"warn": "[yellow]WARN[/yellow]", "info": "[dim]○[/dim]"}


def render(result: Result, out: Console) -> None:
    """La ligne texte d'un résultat ; un paquet optionnel absent se lit « ○ »."""
    level = result["level"] if "level" in result else ("info" if result.get("optional") else "ok")
    failed = severity(result) == "fix"
    tag = "[red]FAIL[/red]" if failed else _TAGS.get(level, "[green]OK[/green]")
    out.print(f"  {tag}  {escape(result['detail'] or result['name'])}")
    if result.get("remedy") and (not result["passed"] or level != "ok"):
        out.print(f"        [dim]remedy:[/dim] [cyan]{escape(result['remedy'])}[/cyan]")


def run_check(check: Check, ctx: Context, emit: Callable[[Result], None]) -> None:
    """Lance *check* ; une exception inattendue devient un échec qui le nomme."""
    try:
        for result in check.run(ctx):
            emit(result)
    except Exception as exc:
        detail = f"Ce point n'est pas vérifié, contrôle {check.name} interrompu : {type(exc).__name__} : {exc}"
        emit(_result(check.name, detail, passed=False))


def _print_footer(ctx: Context) -> None:
    """La ligne « à découvrir » : ce que le projet n'exploite pas encore."""
    if ctx.cfg is None:
        return
    from grimoire.core.project_capabilities import discover_footer_line, unexploited_hints

    footer = discover_footer_line(
        unexploited_hints(
            ctx.target,
            archetype=ctx.cfg.agents.archetype,
            backend=ctx.cfg.memory.backend,
            layer_profile=ctx.cfg.memory.layer_profile,
            no_cockpit=bool(os.environ.get("GRIMOIRE_NO_COCKPIT")),
        )
    )
    if footer:
        console.print(f"[dim]{footer}[/dim]")


def _print_short(ctx: Context, results: list[Result]) -> None:
    """La vue par défaut : affichée à la fin, le nom du projet venant de la configuration lue en route."""
    name = (ctx.cfg.project.name if ctx.cfg else "") or ctx.target.name
    lines = [f"Grimoire {__version__}, projet « {name} »"]
    if ctx.fixed:
        lines.append(f"Réparé : {', '.join(ctx.fixed)}")
    for line in [*lines, *short_report(results)]:
        console.print(line, markup=False, highlight=False, soft_wrap=True)


def _report(ctx: Context, results: list[Result], *, as_json: bool, show_all: bool) -> None:
    """La conclusion : objet JSON complet, vue courte, ou dernières lignes de la liste."""
    if as_json:
        passed, failed, warned = tally(results)
        data: Result = {"project": str(ctx.target), "checks": results, "passed": passed, "failed": failed,
                        "warnings": warned}
        if ctx.fixed:
            data["fixed"] = ctx.fixed
        typer.echo(json.dumps(data, indent=2))
        return
    if not show_all:
        _print_short(ctx, results)
        return
    if ctx.fixed:
        console.print(f"\n[green]Fixed {len(ctx.fixed)} issue(s):[/green] {', '.join(ctx.fixed)}")
    console.print(f"\n[bold]{conclusion(results)}[/bold]")
    _print_footer(ctx)


def _stop_without_config(ctx: Context, results: list[Result], *, as_json: bool, show_all: bool) -> None:
    """Sans ``project-context.yaml`` rien d'autre n'a de sens : rapport réduit, code 1."""
    if as_json:
        typer.echo(json.dumps({"project": str(ctx.target), "checks": results, "passed": 0, "failed": 1}, indent=2))
    elif show_all:
        console.print(f"\n[bold]{conclusion(results)}[/bold]")
    else:
        _print_short(ctx, results)
    raise typer.Exit(1)


_path_arg = typer.Argument(Path(), help="Dossier du projet.")
_fix_opt = typer.Option(False, "--fix", help="Réparer ce qui peut l'être seul (dossiers manquants, fichiers des agents, .mcp.json).")
_output_opt = typer.Option(
    "", "--output", "-o",
    help="Format de sortie : text ou json.",
)
_all_opt = typer.Option(False, "--all", help="Montrer chaque contrôle, pas seulement ce qui demande ton attention.")


def doctor(
    ctx: typer.Context,
    path: Path = _path_arg,
    fix: bool = _fix_opt,
    output: str = _output_opt,
    show_all: bool = _all_opt,
) -> None:
    """Dire ce qui va, et ce qu'il faut réparer dans ce projet.

    [cyan]grimoire doctor[/cyan]          Ce qui demande ton attention, avec la commande à lancer
    [cyan]grimoire doctor --fix[/cyan]    Réparer ce qui peut l'être seul
    [cyan]grimoire doctor --all[/cyan]    La liste complète
    """
    context = Context(path.resolve(), fix)
    as_json = (output or output_format(ctx)) == "json"
    results: list[Result] = []
    listing = show_all and not as_json
    if listing:
        console.print(f"[bold]Grimoire Doctor[/bold] — grimoire-kit {__version__}")
        console.print(f"Project: {context.target}\n")

    for check in CHECKS:
        if check.needs and not getattr(context, check.needs):
            continue

        def emit(result: Result) -> None:
            results.append(result)
            if listing:
                render(result, console)

        with _timed_phase(check.phase) if check.phase else nullcontext():
            run_check(check, context, emit)
            # Dans la phase : un arrêt ici ne laisse aucune durée à ``--profile``.
            if check.name == "config_exists" and not results[-1]["passed"]:
                _stop_without_config(context, results, as_json=as_json, show_all=show_all)

    _report(context, results, as_json=as_json, show_all=show_all)
    if context.fixed:
        _log_operation("doctor", {"fixed": context.fixed})
    if any(not r["passed"] for r in results):
        raise typer.Exit(1)
