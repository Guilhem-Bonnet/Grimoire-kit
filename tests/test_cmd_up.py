"""Tests for cli/cmd_up.py — ``grimoire up`` one-command bring-up."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from grimoire.cli.install_choices import KNOWN_TEAMS, TEAMS

# ── Team catalog (single source of truth) ─────────────────────────────────────


class TestTeamCatalog:
    def test_every_team_appears_once(self) -> None:
        ids = [team.id for team in TEAMS]
        assert len(ids) == len(set(ids))
        assert set(ids) == KNOWN_TEAMS

    def test_every_archetype_shipped_by_the_kit_can_be_chosen(self) -> None:
        from grimoire.archetypes import bundled_path

        shipped = {dna.parent.name for dna in bundled_path().glob("*/archetype.dna.yaml")}
        assert shipped <= KNOWN_TEAMS

    def test_a_project_may_name_every_team_the_kit_offers(self) -> None:
        """`agentic-standard` se choisissait à l'installation, et `grimoire validate` refusait le projet."""
        from grimoire.core.project_types import KNOWN_ARCHETYPES
        from grimoire.core.schema import generate_schema
        from grimoire.core.validator import validate_config

        assert KNOWN_ARCHETYPES == KNOWN_TEAMS
        assert set(generate_schema()["properties"]["agents"]["properties"]["archetype"]["enum"]) == KNOWN_TEAMS
        for team in KNOWN_TEAMS:
            assert validate_config({"project": {"name": "p"}, "agents": {"archetype": team}}) == [], team

    def test_legacy_ids_still_valid_for_flags(self) -> None:
        # Backward compatibility: every historical id remains accepted.
        assert {
            "minimal", "web-app", "creative-studio", "fix-loop", "infra-ops",
            "meta", "stack", "features", "platform-engineering", "agentic-standard",
        } <= KNOWN_TEAMS

    def test_the_cli_rejects_an_archetype_absent_from_the_catalog(self) -> None:
        """La validation refuse ce que le catalogue ne connaît pas.

        La version précédente vérifiait la présence de `app._KNOWN_ARCHETYPES` :
        elle épinglait *où* vit la validation, pas ce qu'elle fait. Le contrôle
        a déménagé dans `cmd_init` — `app.py` est sous ratchet de taille — et le
        test est tombé sans qu'aucun comportement n'ait changé. Ce qui compte
        est qu'un archétype inconnu soit refusé, d'où qu'il le soit.
        """
        import typer

        from grimoire.cli.cmd_init import validate_init_flags

        with pytest.raises(typer.Exit):
            validate_init_flags("archetype-qui-nexiste-pas", "auto", "")

    def test_the_cli_accepts_every_catalogued_archetype(self) -> None:
        """Contre-épreuve : une validation qui refuserait tout passerait aussi."""
        from grimoire.cli.cmd_init import validate_init_flags

        validate_init_flags(",".join(sorted(KNOWN_TEAMS)), "auto", "")


# ── CLI integration ───────────────────────────────────────────────────────────


@pytest.fixture
def runner():
    from typer.testing import CliRunner

    return CliRunner()


@pytest.fixture
def cli_app():
    from grimoire.cli.app import app

    return app


@pytest.fixture(autouse=True)
def _isolated_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep `up` runs hermetic: no cockpit registration, no live env probes."""
    monkeypatch.setenv("GRIMOIRE_NO_COCKPIT", "1")
    monkeypatch.setattr("grimoire.cli.cmd_up.run_env_checks", lambda target: [])


class TestUpExpress:
    def test_happy_path_full_bring_up(self, runner, cli_app, tmp_path: Path) -> None:
        target = tmp_path / "proj"
        result = runner.invoke(
            cli_app, ["up", str(target), "--backend", "local", "--name", "demo-app"],
        )
        assert result.exit_code == 0, result.output
        # init
        assert (target / "project-context.yaml").is_file()
        assert "demo-app" in (target / "project-context.yaml").read_text(encoding="utf-8")
        assert (target / "_grimoire" / "kit" / "agents").is_dir()
        # identity propagation targets exist (init generates them; step reports sync)
        assert (target / ".github" / "copilot-instructions.md").is_file()
        # standard init
        assert (target / "_grimoire" / "standard" / "standard-profile.yaml").is_file()
        # report
        assert "demo-app est prêt." in result.output
        assert "une tâche ne se ferme qu'avec une preuve (niveau starter)" in result.output

    def test_happy_path_with_archetype_flag(self, runner, cli_app, tmp_path: Path) -> None:
        target = tmp_path / "proj"
        result = runner.invoke(
            cli_app,
            ["up", str(target), "--backend", "local", "-a", "fix-loop"],
        )
        assert result.exit_code == 0, result.output
        assert "fix-loop" in (target / "project-context.yaml").read_text(encoding="utf-8")

    def test_unknown_archetype_rejected(self, runner, cli_app, tmp_path: Path) -> None:
        # Message partagé avec le wizard web (issue #171) : validate_up_inputs()
        # est la même fonction des deux côtés, voir test_project_setup.py.
        result = runner.invoke(cli_app, ["up", str(tmp_path), "-a", "not-an-archetype"])
        assert result.exit_code == 1
        assert "Équipe d'agents inconnue (--archetype)" in result.output
        assert "not-an-archetype" in result.output

    def test_unknown_backend_rejected(self, runner, cli_app, tmp_path: Path) -> None:
        result = runner.invoke(cli_app, ["up", str(tmp_path), "--backend", "bogus"])
        assert result.exit_code == 1
        assert "Mémoire inconnue (--backend)" in result.output
        assert "bogus" in result.output


class TestUpIdempotent:
    def test_second_run_skips_every_step(self, runner, cli_app, tmp_path: Path) -> None:
        target = tmp_path / "proj"
        first = runner.invoke(cli_app, ["up", str(target), "--backend", "local"])
        assert first.exit_code == 0, first.output
        config_before = (target / "project-context.yaml").read_text(encoding="utf-8")

        second = runner.invoke(cli_app, ["up", str(target), "--backend", "local"])
        assert second.exit_code == 0, second.output
        assert "déjà à jour. Rien n'a changé." in second.output
        # Nothing rewritten
        assert (target / "project-context.yaml").read_text(encoding="utf-8") == config_before

    def test_up_on_existing_project_does_not_force_reinit(self, runner, cli_app, tmp_path: Path) -> None:
        (tmp_path / "project-context.yaml").write_text(
            'project:\n  name: "existing"\nmemory:\n  backend: "local"\nagents:\n  archetype: "minimal"\n',
            encoding="utf-8",
        )
        result = runner.invoke(cli_app, ["up", str(tmp_path), "--no-standard"])
        assert result.exit_code == 0, result.output
        assert "existing" in result.output
        # init skipped — the handcrafted config was preserved
        content = (tmp_path / "project-context.yaml").read_text(encoding="utf-8")
        assert 'name: "existing"' in content
        # legacy behavior: required directories reconciled
        assert (tmp_path / "_grimoire" / "_memory").is_dir()
        assert (tmp_path / "_grimoire-output").is_dir()


class TestUpNoStandard:
    def test_no_standard_skips_the_step(self, runner, cli_app, tmp_path: Path) -> None:
        target = tmp_path / "proj"
        result = runner.invoke(
            cli_app, ["up", str(target), "--backend", "local", "--no-standard"],
        )
        assert result.exit_code == 0, result.output
        assert not (target / "_grimoire" / "standard" / "standard-profile.yaml").exists()
        assert "une tâche ne se ferme qu'avec une preuve" not in result.output
        assert "grimoire up : demande une preuve" in result.output


class TestUpUserFlag:
    def test_user_written_and_propagated(self, runner, cli_app, tmp_path: Path) -> None:
        target = tmp_path / "proj"
        result = runner.invoke(
            cli_app,
            ["up", str(target), "--backend", "local", "--user", "Alice Wonder", "--no-standard"],
        )
        assert result.exit_code == 0, result.output
        assert "Alice Wonder" in (target / "project-context.yaml").read_text(encoding="utf-8")
        copilot = target / ".github" / "copilot-instructions.md"
        assert "Alice Wonder" in copilot.read_text(encoding="utf-8")


class TestUpDryRun:
    def test_dry_run_on_fresh_dir_writes_nothing(self, runner, cli_app, tmp_path: Path) -> None:
        target = tmp_path / "proj"
        result = runner.invoke(cli_app, ["up", str(target), "--dry-run"])
        assert result.exit_code == 0, result.output
        assert "Grimoire serait installé dans ce dossier" in result.output
        assert "Rien n'a été écrit." in result.output
        assert not (target / "project-context.yaml").exists()
        assert not (target / "_grimoire" / "standard").exists()

    def test_dry_run_on_existing_project(self, runner, cli_app, tmp_path: Path) -> None:
        (tmp_path / "project-context.yaml").write_text(
            'project:\n  name: "planned"\nmemory:\n  backend: "local"\nagents:\n  archetype: "minimal"\n',
            encoding="utf-8",
        )
        result = runner.invoke(cli_app, ["up", str(tmp_path), "--dry-run"])
        assert result.exit_code == 0, result.output
        assert "Ce que grimoire up ferait dans planned" in result.output


class TestUpJson:
    def test_json_report_structure(self, runner, cli_app, tmp_path: Path) -> None:
        target = tmp_path / "proj"
        runner.invoke(cli_app, ["up", str(target), "--backend", "local"])
        result = runner.invoke(cli_app, ["-o", "json", "up", str(target), "--backend", "local"])
        assert result.exit_code == 0, result.output
        data = json.loads(result.stdout)
        assert data["ok"] is True
        assert data["dry_run"] is False
        assert isinstance(data["actions"], list)
        assert "agents_count" in data
        steps = {s["step"]: s["status"] for s in data["steps"]}
        assert steps["init"] == "skipped"
        # `up` on an initialized project is an update pass, not a no-op: the
        # standard step refreshes kit-owned artifacts (leaving project-owned
        # ones alone) instead of skipping outright.
        assert steps["standard"] == "done"
        assert steps["refresh"] == "done"

    def test_json_fresh_init_emits_single_document(self, runner, cli_app, tmp_path: Path) -> None:
        target = tmp_path / "proj"
        result = runner.invoke(
            cli_app, ["-o", "json", "up", str(target), "--backend", "local", "--no-standard"],
        )
        assert result.exit_code == 0, result.output
        # stdout must stay a single JSON document (init report goes to stderr)
        data = json.loads(result.stdout)
        steps = {s["step"]: s["status"] for s in data["steps"]}
        assert steps["init"] == "done"


class TestUpProjectKind:
    def test_json_exposes_project_kind_and_its_source(self, runner, cli_app, tmp_path: Path) -> None:
        empty = tmp_path / "empty"
        result = runner.invoke(cli_app, ["-o", "json", "up", str(empty), "--backend", "local", "--no-standard"])
        assert json.loads(result.stdout)["project_kind"] == {
            "kind": "greenfield", "source": "source-files", "evidence": [],
        }

        legacy = tmp_path / "legacy"
        (legacy / "src").mkdir(parents=True)
        (legacy / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
        result = runner.invoke(cli_app, ["-o", "json", "up", str(legacy), "--backend", "local", "--no-standard"])
        kind = json.loads(result.stdout)["project_kind"]
        assert (kind["kind"], kind["source"], kind["evidence"]) == ("brownfield", "source-files", ["src/app.py"])


class TestUpAlias:
    def test_up_registered_in_help(self, runner, cli_app) -> None:
        result = runner.invoke(cli_app, ["--help"])
        assert "up" in result.output

    def test_up_help_shows_new_flags(self, cli_app) -> None:
        """Les options existent sur la commande, quelle que soit la mise en page.

        La version précédente cherchait chaque nom d'option dans l'aide rendue
        par Rich. Elle testait donc la largeur du terminal autant que le
        contrat : sous 80 colonnes, `--interactive` est coupé en deux et
        l'assertion échoue pour une raison étrangère à ce qu'elle vérifie. Les
        paramètres déclarés sur la commande répondent à la même question sans
        passer par le rendu.
        """
        from typer.main import get_command

        # `up` is registered lazily (issue #405) — it isn't in `.commands`
        # until resolved, so go through `get_command()` like Click itself
        # does when dispatching, instead of indexing the dict directly.
        # `LazyTyperGroup.get_command` doesn't use its `ctx` argument, so a
        # real click.Context isn't needed here (and `click` itself isn't a
        # direct dependency of this project — Typer vendors its own copy).
        group = get_command(cli_app)
        up = group.get_command(None, "up")
        assert up is not None
        declared = {opt for param in up.params for opt in getattr(param, "opts", [])}
        missing = [
            flag
            for flag in ("--interactive", "--name", "--user", "--archetype",
                         "--backend", "--no-standard", "--needs")
            if flag not in declared
        ]
        assert not missing, f"options absentes de `up` : {missing}"


class TestUpPreservesStandardProfile:
    """#344 — `up` sans `--needs` ne doit jamais rétrograder le profil du standard."""

    def _artifact_count(self, target: Path) -> int:
        manifest = target / "_grimoire" / "standard" / "standard-profile.yaml"
        return manifest.read_text(encoding="utf-8").count("path:")

    def test_bare_up_preserves_the_profile_earned_by_needs(
        self, runner, cli_app, tmp_path: Path,
    ) -> None:
        target = tmp_path / "proj"
        needs = "multi-agent-orchestration,hooks-skills-governance,observability-cockpit"
        first = runner.invoke(
            cli_app, ["up", str(target), "--backend", "local", "--needs", needs],
        )
        assert first.exit_code == 0, first.output
        before = self._artifact_count(target)
        assert before > 6, "l'install --needs doit couvrir bien plus que `starter`"

        second = runner.invoke(cli_app, ["up", str(target), "--backend", "local"])
        assert second.exit_code == 0, second.output
        after = self._artifact_count(target)

        # Le manifeste ne doit pas perdre de politiques : c'est exactement la
        # rétrogradation silencieuse vers `starter` que #344 signale.
        assert after == before, (
            f"`up` nu a fait tomber le manifeste de {before} à {after} artefacts"
        )
        assert "niveau starter" not in second.output

    def test_bare_up_without_history_still_defaults_to_starter(
        self, runner, cli_app, tmp_path: Path,
    ) -> None:
        target = tmp_path / "proj"
        result = runner.invoke(cli_app, ["up", str(target), "--backend", "local"])
        assert result.exit_code == 0, result.output
        assert (target / "_grimoire" / "standard" / "standard-profile.yaml").is_file()
        assert "niveau starter" in result.output

    def test_explicit_needs_reduction_is_reported_as_a_change_not_done(
        self, runner, cli_app, tmp_path: Path,
    ) -> None:
        target = tmp_path / "proj"
        needs = "multi-agent-orchestration,hooks-skills-governance,observability-cockpit"
        first = runner.invoke(
            cli_app, ["up", str(target), "--backend", "local", "--needs", needs],
        )
        assert first.exit_code == 0, first.output

        result = runner.invoke(
            cli_app,
            ["-o", "json", "up", str(target), "--backend", "local", "--needs", "solo-prototyping"],
        )
        assert result.exit_code == 0, result.output
        data = json.loads(result.stdout)
        steps = {s["step"]: s for s in data["steps"]}
        assert steps["standard"]["status"] != "done"
        assert "governed" in steps["standard"]["detail"] or "orchestrated" in steps["standard"]["detail"]


class TestUpAgenticStandardArchetype:
    """#295 — `up` sur un projet qui déclare déjà l'archétype `agentic-standard`
    ne doit pas laisser `doctor` en FAIL permanent (profil `starter` ne couvre
    pas les acceptance criteria hard de la DNA de cet archétype)."""

    def test_up_then_doctor_is_green_with_agentic_standard_archetype(
        self, runner, cli_app, tmp_path: Path,
    ) -> None:
        target = tmp_path / "proj"
        init_result = runner.invoke(
            cli_app,
            ["init", str(target), "-y", "--backend", "local", "-a", "agentic-standard"],
        )
        assert init_result.exit_code == 0, init_result.output

        up_result = runner.invoke(cli_app, ["up", str(target), "--backend", "local"])
        assert up_result.exit_code == 0, up_result.output
        assert "niveau starter" not in up_result.output

        doctor_result = runner.invoke(cli_app, ["doctor", str(target)])
        assert doctor_result.exit_code == 0, doctor_result.output
        assert "FAIL" not in doctor_result.output

    def test_up_resolves_provider_neutral_need_for_declared_archetype(
        self, runner, cli_app, tmp_path: Path,
    ) -> None:
        """The default needs implied by `agentic-standard` must write the
        artifacts its own DNA cites as hard requirements."""
        target = tmp_path / "proj"
        init_result = runner.invoke(
            cli_app,
            ["init", str(target), "-y", "--backend", "local", "-a", "agentic-standard"],
        )
        assert init_result.exit_code == 0, init_result.output

        result = runner.invoke(cli_app, ["up", str(target), "--backend", "local"])
        assert result.exit_code == 0, result.output
        assert (target / "_grimoire" / "standard" / "llm-provider-registry.yaml").is_file()


class TestUpScaffoldsCadrage:
    """#173 — le need et la commande se parlent par code : `--needs
    project-discovery` doit réellement poser `_grimoire/cadrage/`, pas
    seulement l'écrire dans une phrase de suggestion."""

    def test_needs_project_discovery_scaffolds_cadrage(
        self, runner, cli_app, tmp_path: Path,
    ) -> None:
        target = tmp_path / "proj"
        result = runner.invoke(
            cli_app, ["up", str(target), "--backend", "local", "--needs", "project-discovery"],
        )
        assert result.exit_code == 0, result.output
        cadrage_dir = target / "_grimoire" / "cadrage"
        assert cadrage_dir.is_dir()
        assert (cadrage_dir / "04-exigences.md").is_file()
        assert (cadrage_dir / "05-cahier-des-charges.md").is_file()
        assert "5 pages à remplir dans _grimoire/cadrage/" in result.output

    def test_an_unrelated_need_does_not_scaffold_cadrage(
        self, runner, cli_app, tmp_path: Path,
    ) -> None:
        target = tmp_path / "proj"
        result = runner.invoke(
            cli_app, ["up", str(target), "--backend", "local", "--needs", "solo-prototyping"],
        )
        assert result.exit_code == 0, result.output
        assert not (target / "_grimoire" / "cadrage").exists()

    def test_second_up_does_not_rewrite_an_edited_phase(
        self, runner, cli_app, tmp_path: Path,
    ) -> None:
        """Idempotent : un `up` répété (même sans `--needs`, re-résolu depuis
        le manifeste — #344) ne doit jamais écraser une phase déjà éditée."""
        target = tmp_path / "proj"
        first = runner.invoke(
            cli_app, ["up", str(target), "--backend", "local", "--needs", "project-discovery"],
        )
        assert first.exit_code == 0, first.output
        brief = target / "_grimoire" / "cadrage" / "01-brief.md"
        brief.write_text(brief.read_text(encoding="utf-8") + "\nédité à la main.\n", encoding="utf-8")
        edited = brief.read_text(encoding="utf-8")

        second = runner.invoke(cli_app, ["up", str(target), "--backend", "local"])
        assert second.exit_code == 0, second.output
        assert brief.read_text(encoding="utf-8") == edited
        assert (target / "_grimoire" / "standard" / "compliance-declaration.md").is_file()

    def test_up_without_agentic_standard_still_defaults_to_starter(
        self, runner, cli_app, tmp_path: Path,
    ) -> None:
        """Unrelated archetypes must not be pulled into a bigger default profile."""
        target = tmp_path / "proj"
        result = runner.invoke(
            cli_app, ["up", str(target), "--backend", "local", "-a", "web-app"],
        )
        assert result.exit_code == 0, result.output
        assert "niveau starter" in result.output


class TestUpHostSync:
    """#296 — `up` annonçait `refresh: done` alors que `host sync --dry-run`
    trouvait encore des fichiers à écrire juste après."""

    def test_up_leaves_nothing_for_host_sync_dry_run(
        self, runner, cli_app, tmp_path: Path,
    ) -> None:
        target = tmp_path / "proj"
        up_result = runner.invoke(
            cli_app, ["up", str(target), "--backend", "local", "-a", "agentic-standard", "--details"],
        )
        assert up_result.exit_code == 0, up_result.output
        assert "Fichiers des assistants" in up_result.output

        dry_run = runner.invoke(
            cli_app,
            ["host", "sync", "--host", "all", "--dry-run", "--project-root", str(target)],
        )
        assert dry_run.exit_code == 0, dry_run.output
        assert "Écrirait 0" in dry_run.output or "Écrirait 0" in dry_run.stdout

    def test_up_dry_run_reports_host_sync_as_planned_without_writing(
        self, runner, cli_app, tmp_path: Path,
    ) -> None:
        target = tmp_path / "proj"
        assert runner.invoke(cli_app, ["up", str(target), "--backend", "local"]).exit_code == 0
        agent = sorted((target / ".claude" / "agents").glob("*.md"))[0]
        agent.unlink()

        result = runner.invoke(cli_app, ["up", str(target), "--dry-run"])

        assert result.exit_code == 0, result.output
        assert "Fichiers des assistants : 1 fichier à mettre à jour pour Claude Code" in result.output
        assert not agent.exists()

    def test_second_up_reports_hosts_already_in_sync(
        self, runner, cli_app, tmp_path: Path,
    ) -> None:
        target = tmp_path / "proj"
        first = runner.invoke(cli_app, ["up", str(target), "--backend", "local"])
        assert first.exit_code == 0, first.output

        second = runner.invoke(
            cli_app, ["-o", "json", "up", str(target), "--backend", "local"],
        )
        assert second.exit_code == 0, second.output
        data = json.loads(second.stdout)
        steps = {s["step"]: s for s in data["steps"]}
        assert steps["host_sync"]["status"] == "done"
        assert steps["host_sync"]["detail"] == "déjà à jour pour Claude Code"


class TestUpNoCockpit:
    """#305 — `up` enrôle aussi via son étape `init` ; `--no-cockpit` doit
    couvrir ce chemin exactement comme `grimoire init --no-cockpit`."""

    @pytest.fixture
    def simulated_real_home(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        cockpit_home = tmp_path / "simulated-home" / ".grimoire" / "cockpit"
        cockpit_home.mkdir(parents=True)
        registry = cockpit_home / "registry.json"
        registry.write_text("[]", encoding="utf-8")
        # This file's autouse fixture forces GRIMOIRE_NO_COCKPIT=1 for every
        # test — undo it here so the flag under test is what actually decides
        # the outcome, not the ambient isolation.
        monkeypatch.delenv("GRIMOIRE_NO_COCKPIT", raising=False)
        monkeypatch.setenv("GRIMOIRE_COCKPIT_HOME", str(cockpit_home))
        return registry

    def test_up_no_cockpit_leaves_the_registry_untouched(
        self, runner, cli_app, tmp_path: Path, simulated_real_home: Path,
    ) -> None:
        target = tmp_path / "throwaway"
        before = simulated_real_home.read_bytes()

        result = runner.invoke(
            cli_app, ["up", str(target), "--backend", "local", "--no-cockpit"],
        )

        assert result.exit_code == 0, result.output
        assert simulated_real_home.read_bytes() == before

    def test_up_without_the_flag_still_enrols(
        self, runner, cli_app, tmp_path: Path, simulated_real_home: Path,
    ) -> None:
        """Control: the flag is what changes the outcome, not the fixture."""
        target = tmp_path / "real-project"

        result = runner.invoke(cli_app, ["up", str(target), "--backend", "local"])

        assert result.exit_code == 0, result.output
        import json
        registered = json.loads(simulated_real_home.read_text(encoding="utf-8"))
        assert any(p.get("path") == str(target) for p in registered)

    def test_up_no_cockpit_documented_in_help(self, cli_app) -> None:
        """Same lesson as `TestUpAlias.test_up_help_shows_new_flags`: check the
        declared option and the raw docstring, not the Rich-rendered
        `--help` text — a long option name can wrap or hyphenate under a
        narrow terminal width, which is what turned this test red on
        windows-latest CI."""
        from typer.main import get_command

        group = get_command(cli_app)
        up = group.get_command(None, "up")
        assert up is not None
        declared = {opt for param in up.params for opt in getattr(param, "opts", [])}
        assert "--no-cockpit" in declared
        described = next(p.help for p in up.params if "--no-cockpit" in getattr(p, "opts", []))
        assert "GRIMOIRE_NO_COCKPIT" in described


class TestUpTaskUnification:
    """ADR-007 point 3 — `grimoire up` migre en meilleur effort un board
    scaffoldé sans Mission Ledger (issue #559, constat #521)."""

    def _write_legacy_project(self, target: Path) -> None:
        """Un projet enrôlé comme une version antérieure du kit l'aurait laissé :
        board du standard présent, jamais de Mission Ledger ouvert."""
        target.mkdir(parents=True, exist_ok=True)
        (target / "project-context.yaml").write_text(
            'project:\n  name: "legacy"\nmemory:\n  backend: "local"\nagents:\n  archetype: "minimal"\n',
            encoding="utf-8",
        )
        board_dir = target / "_grimoire" / "standard"
        board_dir.mkdir(parents=True, exist_ok=True)
        (board_dir / "task-board.yaml").write_text(
            "$schema: grimoire-agentic-standard-task-board/v1\n"
            "metadata:\n  project: legacy\n"
            "states: [proposed, ready, in_progress, blocked, review, accepted, released, archived]\n"
            "transitions: {}\n"
            "tasks:\n"
            "  - task_id: legacy-1\n"
            "    title: Legacy task\n"
            "    status: proposed\n"
            "    acceptance_criteria: ['done']\n",
            encoding="utf-8",
        )

    def test_up_migrates_a_board_without_a_ledger(self, runner, cli_app, tmp_path: Path) -> None:
        from grimoire.missions.ledger import MissionLedger
        from grimoire.missions.service import DEFAULT_LEDGER_RELPATH

        target = tmp_path / "legacy-project"
        self._write_legacy_project(target)

        # Rouge avant le correctif : aucun ledger tant que rien ne l'ouvre (#521).
        assert not (target / DEFAULT_LEDGER_RELPATH / "events.jsonl").is_file()

        result = runner.invoke(cli_app, ["up", str(target), "--no-standard"])
        assert result.exit_code == 0, result.output
        assert "1 tâche reprise de task-board.yaml" in result.output
        assert "pour annuler : grimoire task migrate-standard --restore" in result.output

        ledger = MissionLedger(target / DEFAULT_LEDGER_RELPATH)
        migrated = ledger.get_task("legacy-1")
        assert migrated is not None
        assert migrated.title == "Legacy task"

    def test_up_migration_is_idempotent(self, runner, cli_app, tmp_path: Path) -> None:
        from grimoire.missions.ledger import MissionLedger
        from grimoire.missions.service import DEFAULT_LEDGER_RELPATH

        target = tmp_path / "legacy-project"
        self._write_legacy_project(target)

        first = runner.invoke(cli_app, ["up", str(target), "--no-standard"])
        assert first.exit_code == 0, first.output

        second = runner.invoke(cli_app, ["up", str(target), "--no-standard"])
        assert second.exit_code == 0, second.output

        ledger = MissionLedger(target / DEFAULT_LEDGER_RELPATH)
        matching = [t for t in ledger.list_tasks() if t.id == "legacy-1"]
        assert len(matching) == 1

    def test_up_reports_nothing_to_migrate_for_a_fresh_project(self, runner, cli_app, tmp_path: Path) -> None:
        """Un projet fraîchement initialisé via `up` a déjà un ledger (point 1) —
        `task_unification` ne doit rien trouver à migrer."""
        target = tmp_path / "fresh-project"
        result = runner.invoke(cli_app, ["-o", "json", "up", str(target), "--backend", "local"])
        assert result.exit_code == 0, result.output
        steps = {s["step"]: s for s in json.loads(result.stdout)["steps"]}
        assert steps["task_unification"] == {
            "step": "task_unification", "status": "done", "detail": "toutes les tâches du tableau y sont",
        }


# ── Activation context ownership (issue #582, lot G4) ─────────────────────────
#
# `.claude/activation-context.md` is a kit-owned file, tracked the same way
# as the other standard artifacts. Before this lot, `install_claude_activation`
# only ever checked whether the file existed: a project enrolled under an
# older kit version kept whatever wording was current on enrollment day
# forever, and neither `grimoire up` nor `host sync` ever touched it.

#: Verbatim wording shipped between #585 (lot B) and #597 (lot G1) — 824
#: characters, `{task_id}` placeholder literal exactly as it was written to
#: disk by that era's `install_claude_activation`. Frozen here independently
#: of `claude_activation._HISTORICAL_DIRECTIVE_TEMPLATES`: this test must keep
#: failing if that list ever loses the entry, not silently pass because both
#: sides drifted together.
_STALE_824_CHAR_ACTIVATION_CONTEXT = (
    "[Grimoire Standard — activation]\n"
    "Ce projet est gouverné par le standard agentique Grimoire. Ces étapes font\n"
    "partie de la tâche demandée :\n"
    "1. AVANT toute modification de code : remplis\n"
    "   `_grimoire-output/evidence/{task_id}/task-envelope.md` — objectif,\n"
    "   périmètre outillé (tool boundary) concret, critères de sortie.\n"
    "2. PENDANT le travail : consigne chaque preuve (commande exécutée, test\n"
    "   vert, diff clé) comme ligne concrète de l'inventaire dans\n"
    "   `_grimoire-output/evidence/{task_id}/evidence-pack.md`, et remplace le\n"
    "   résumé placeholder.\n"
    "3. AVANT de conclure : exécute\n"
    "   `grimoire standard gate run-tests --task-id {task_id}` puis\n"
    "   `grimoire standard gate check --task-id {task_id} --strict` puis\n"
    "   `grimoire standard verify .` et corrige tout échec.\n"
    "Une clôture sans gates verts est une tâche non terminée.\n"
)


def _seed_legacy_claude_activation(target: Path, content: str) -> Path:
    """Write *content* as an already-enrolled project's activation context,
    with the SessionStart hook already registered — the shape a project
    enrolled under a past kit version has, predating the generation
    manifest entirely."""
    claude_dir = target / ".claude"
    claude_dir.mkdir(parents=True, exist_ok=True)
    context_path = claude_dir / "activation-context.md"
    context_path.write_text(content, encoding="utf-8")
    (claude_dir / "settings.json").write_text(
        json.dumps({
            "hooks": {
                "SessionStart": [
                    {"hooks": [{"type": "command", "command": "grimoire standard activation-context"}]},
                ],
            },
        }),
        encoding="utf-8",
    )
    return context_path


class TestUpActivationContextRefresh:
    def test_up_refreshes_a_stale_but_untouched_activation_context(self, runner, cli_app, tmp_path: Path) -> None:
        target = tmp_path / "proj"
        first = runner.invoke(cli_app, ["up", str(target), "--backend", "local"])
        assert first.exit_code == 0, first.output

        assert len(_STALE_824_CHAR_ACTIVATION_CONTEXT) == 824
        context_path = _seed_legacy_claude_activation(target, _STALE_824_CHAR_ACTIVATION_CONTEXT)

        second = runner.invoke(cli_app, ["up", str(target), "--backend", "local"])
        assert second.exit_code == 0, second.output
        refreshed = context_path.read_text(encoding="utf-8")
        assert len(refreshed) == 396, refreshed
        assert "activation-context.md remis à jour" in second.output

    def test_up_leaves_a_hand_edited_activation_context_alone_and_flags_it(
        self, runner, cli_app, tmp_path: Path,
    ) -> None:
        target = tmp_path / "proj"
        first = runner.invoke(cli_app, ["up", str(target), "--backend", "local"])
        assert first.exit_code == 0, first.output

        custom = "Notre directive maison, jamais générée par le kit.\n"
        context_path = _seed_legacy_claude_activation(target, custom)

        second = runner.invoke(cli_app, ["up", str(target), "--backend", "local"])
        assert second.exit_code == 0, second.output
        assert context_path.read_text(encoding="utf-8") == custom
        assert "à revoir" in second.output

    def test_dry_run_reports_a_pending_refresh_without_writing(self, runner, cli_app, tmp_path: Path) -> None:
        target = tmp_path / "proj"
        first = runner.invoke(cli_app, ["up", str(target), "--backend", "local"])
        assert first.exit_code == 0, first.output

        context_path = _seed_legacy_claude_activation(target, _STALE_824_CHAR_ACTIVATION_CONTEXT)

        result = runner.invoke(cli_app, ["up", str(target), "--dry-run"])
        assert result.exit_code == 0, result.output
        assert "activation-context.md" in result.output
        # Read-only: the file on disk is untouched.
        assert context_path.read_text(encoding="utf-8") == _STALE_824_CHAR_ACTIVATION_CONTEXT


class TestUpRespectsEnabledHosts:
    """`up` applique la sélection de `host sync` : jamais un hôte non déclaré."""

    _OTHERS = (".zed", ".kimi-code", ".opencode", ".codex", ".rules")

    @staticmethod
    def _declare(target: Path, enabled: str | None) -> None:
        import re

        cfg = target / "project-context.yaml"
        text = re.sub(r"^hosts:\n  enabled:.*\n", "", cfg.read_text(encoding="utf-8"), flags=re.MULTILINE)
        if enabled is not None:
            text = text.rstrip("\n") + f"\n\nhosts:\n  enabled: {enabled}\n"
        cfg.write_text(text, encoding="utf-8")

    @staticmethod
    def _purge(target: Path, names: tuple[str, ...]) -> None:
        import shutil

        for name in names:
            path = target / name
            if path.is_dir():
                shutil.rmtree(path)
            elif path.exists():
                path.unlink()

    def _up(self, runner, cli_app, target: Path, *extra: str):
        return runner.invoke(cli_app, ["-o", "json", "up", str(target), "--backend", "local", *extra])

    def test_declared_hosts_only_are_written(self, runner, cli_app, tmp_path: Path) -> None:
        target = tmp_path / "proj"
        assert self._up(runner, cli_app, target).exit_code == 0
        self._declare(target, "[claude]")
        self._purge(target, self._OTHERS)

        result = self._up(runner, cli_app, target)
        assert result.exit_code == 0, result.output
        assert (target / ".claude").is_dir()
        for name in self._OTHERS:
            assert not (target / name).exists(), name

    def test_dry_run_names_the_selected_hosts(self, runner, cli_app, tmp_path: Path) -> None:
        target = tmp_path / "proj"
        assert self._up(runner, cli_app, target).exit_code == 0
        self._declare(target, "[claude]")
        result = self._up(runner, cli_app, target, "--dry-run")
        steps = {s["step"]: s for s in json.loads(result.stdout)["steps"]}
        assert steps["host_sync"]["detail"] == "déjà à jour pour Claude Code"

    def test_dry_run_with_no_enabled_host_says_so(self, runner, cli_app, tmp_path: Path) -> None:
        target = tmp_path / "proj"
        assert self._up(runner, cli_app, target).exit_code == 0
        self._declare(target, "[]")
        result = self._up(runner, cli_app, target, "--dry-run")
        steps = {s["step"]: s for s in json.loads(result.stdout)["steps"]}
        assert steps["host_sync"]["detail"] == "déjà à jour pour aucun assistant"

    def test_files_of_an_undeclared_host_are_reported_not_removed(
        self,
        runner,
        cli_app,
        tmp_path: Path,
    ) -> None:
        target = tmp_path / "proj"
        assert self._up(runner, cli_app, target).exit_code == 0
        self._declare(target, "[claude]")
        self._purge(target, self._OTHERS)
        forced = runner.invoke(
            cli_app,
            ["host", "sync", "--host", "zed", "--force-host", "--project-root", str(target)],
        )
        assert forced.exit_code == 0, forced.output
        written = sorted(p for p in target.rglob("*") if p.is_file() and ".zed" in p.parts)
        assert written

        result = self._up(runner, cli_app, target)
        assert result.exit_code == 0, result.output
        (note,) = [n for n in json.loads(result.stdout)["notes"] if "Zed" in n]
        assert note.startswith("fichiers posés pour ") and ", que ce projet n'utilise pas : " in note
        assert "grimoire host sync --prune-disabled" in note
        assert all(p.exists() for p in written)

    def test_without_the_key_up_and_host_sync_select_the_same_hosts(
        self,
        runner,
        cli_app,
        tmp_path: Path,
    ) -> None:
        from grimoire.hosts.detection import enabled_host_ids
        from grimoire.hosts.emitters import supported_hosts
        from grimoire.hosts.sync import selected_host_ids

        target = tmp_path / "proj"
        assert self._up(runner, cli_app, target).exit_code == 0
        self._declare(target, None)
        (target / ".gemini").mkdir(exist_ok=True)

        expected = [h for h in supported_hosts() if h in enabled_host_ids(target)]
        assert selected_host_ids(target) == expected
        assert selected_host_ids(target, frozenset(expected[:1])) == expected[:1]

        steps = {s["step"]: s for s in json.loads(self._up(runner, cli_app, target, "--dry-run").stdout)["steps"]}
        from grimoire.hosts.capabilities import profile_for

        assert len(expected) > 1
        assert steps["host_sync"]["detail"].endswith(
            " pour " + ", ".join(profile_for(h).display_name for h in expected)
        )

    @pytest.mark.parametrize("enabled", ["[claude]", "[claude, cursor]", "[]"])
    def test_up_and_host_sync_write_the_same_files(
        self,
        runner,
        cli_app,
        tmp_path: Path,
        enabled: str,
    ) -> None:
        a, b = tmp_path / "a", tmp_path / "b"
        for target in (a, b):
            assert self._up(runner, cli_app, target).exit_code == 0
            self._declare(target, enabled)
            self._purge(target, (".claude", ".cursor", *self._OTHERS, ".gemini", ".github/copilot-instructions.md"))
        assert self._up(runner, cli_app, a).exit_code == 0
        sync = runner.invoke(cli_app, ["host", "sync", "--host", "all", "--project-root", str(b)])
        assert sync.exit_code == 0, sync.output

        def tops(root: Path) -> set[str]:
            return {
                p.name
                for p in root.iterdir()
                if p.name.startswith(".")
                and p.name in {".claude", ".cursor", ".zed", ".kimi-code", ".opencode", ".codex", ".rules", ".gemini"}
            }

        assert tops(a) == tops(b)
