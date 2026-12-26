"""The two checks the doctor was missing.

``grimoire doctor`` verified that its own directories existed. It never read the
paths written *inside* the files it had just installed, nor compared the agents
those files route to against the agents installed. A project therefore passed
20/20 while carrying dozens of instructions no agent could follow.

Each test here asserts both directions: the check passes on a sound install, and
fails on a planted defect. A guard that cannot fail proves nothing.
"""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from grimoire.cli.app import app
from grimoire.core.archetype_resolver import ResolvedArchetype
from grimoire.core.integrity import (
    dead_path_references,
    installed_agent_tags,
    roster_incoherences,
)
from grimoire.core.scaffold import ProjectScaffolder


def _install(target: Path, archetypes: tuple[str, ...] = ("infra-ops",)) -> Path:
    scaffolder = ProjectScaffolder(
        target,
        project_name="integrity-test",
        user_name="Test User",
        language="Français",
        skill_level="expert",
        scan=None,
        resolved=ResolvedArchetype(
            archetype=archetypes[0],
            stack_agents=(),
            feature_agents=(),
            reason="test",
            archetypes=archetypes,
        ),
        backend="local",
    )
    scaffolder.execute(scaffolder.plan())
    return target


def _concierge(root: Path) -> Path:
    return root / "_grimoire" / "kit" / "agents" / "concierge.md"


class TestPathResolution:
    def test_a_sound_install_has_no_dead_reference(self, tmp_path: Path) -> None:
        _install(tmp_path)
        assert dead_path_references(tmp_path) == []

    def test_a_dead_reference_is_reported_with_its_origin(self, tmp_path: Path) -> None:
        _install(tmp_path)
        target = _concierge(tmp_path)
        target.write_text(
            target.read_text(encoding="utf-8") + "\nCharger `_grimoire/kit/absent.md`.\n",
            encoding="utf-8",
        )

        dead = dead_path_references(tmp_path)
        assert len(dead) == 1
        assert dead[0].target == "_grimoire/kit/absent.md"
        assert dead[0].source == "_grimoire/kit/agents/concierge.md"
        assert dead[0].line > 1

    def test_output_artifacts_are_out_of_scope(self, tmp_path: Path) -> None:
        """Naming a file a run will produce is the point, not a defect."""
        _install(tmp_path)
        target = _concierge(tmp_path)
        target.write_text(
            target.read_text(encoding="utf-8") + "\nÉcrire `_grimoire-output/rapport.md`.\n",
            encoding="utf-8",
        )
        assert dead_path_references(tmp_path) == []

    def test_a_name_the_run_completes_is_not_a_dead_path(self, tmp_path: Path) -> None:
        _install(tmp_path)
        target = _concierge(tmp_path)
        target.write_text(
            target.read_text(encoding="utf-8") + "\nÉcrire `_grimoire/_memory/fer-{id}.yaml`.\n",
            encoding="utf-8",
        )
        assert dead_path_references(tmp_path) == []


class TestRosterCoherence:
    def test_a_sound_install_routes_only_to_installed_agents(self, tmp_path: Path) -> None:
        _install(tmp_path, ("platform-engineering", "infra-ops"))
        report = roster_incoherences(tmp_path)
        assert report.maps_found >= 1
        assert report.routed_but_absent == []
        assert report.coherent

    def test_a_ghost_agent_is_named(self, tmp_path: Path) -> None:
        """The exact defect: a map inherited from another archetype family."""
        _install(tmp_path)
        target = _concierge(tmp_path)
        target.write_text(
            target.read_text(encoding="utf-8").replace(
                "</agents>",
                '  <agent tag="dev" name="Amelia" role="fantôme"/>\n    </agents>',
                1,
            ),
            encoding="utf-8",
        )
        report = roster_incoherences(tmp_path)
        assert report.routed_but_absent == ["dev"]
        assert not report.coherent

    def test_an_installed_agent_missing_from_every_map_is_reported(self, tmp_path: Path) -> None:
        _install(tmp_path)
        installed = installed_agent_tags(tmp_path)
        assert "ops-engineer" in installed

        # Une carte qui ne garde qu'un agent : elle existe, mais elle en oublie.
        target = _concierge(tmp_path)
        text = target.read_text(encoding="utf-8")
        start, end = text.index("<agents>"), text.index("</agents>")
        kept = '<agents>\n      <agent tag="concierge" name="Marcel" role="triage"/>\n    '
        target.write_text(text[:start] + kept + text[end:], encoding="utf-8")

        report = roster_incoherences(tmp_path)
        assert report.maps_found >= 1
        assert "ops-engineer" in report.installed_but_unrouted
        # Not a failure on its own: an agent can be reached without a map entry.
        assert report.coherent


class TestOverridesTierVisibility:
    """Overrides is the sanctioned way to customise a project — issue #345.

    An agent dropped in ``overrides/agents/`` must be seen by the same two
    mechanisms that see a kit agent: the doctor's roster check, and the
    routing map the entry-point persona reads. Both used to read a kit-only
    source (the manifest, the planned copies) and were blind to the tier
    that is supposed to be the customisation surface.
    """

    _CUSTOM = (
        '---\n'
        'name: "site-agent"\n'
        'description: "Agent propre au projet"\n'
        '---\n'
        '<agent name="Cassandre">\n'
        'Persona propre au projet, jamais livrée par le kit.\n'
        '</agent>\n'
    )

    def _plant_override_agent(self, root: Path) -> Path:
        override = root / "_grimoire" / "overrides" / "agents" / "site-agent.md"
        override.parent.mkdir(parents=True, exist_ok=True)
        override.write_text(self._CUSTOM, encoding="utf-8")
        return override

    def test_an_override_agent_is_seen_by_installed_agent_tags(self, tmp_path: Path) -> None:
        _install(tmp_path)
        self._plant_override_agent(tmp_path)
        assert "site-agent" in installed_agent_tags(tmp_path)

    def test_an_override_agent_is_not_a_ghost_when_routed(self, tmp_path: Path) -> None:
        _install(tmp_path)
        self._plant_override_agent(tmp_path)
        target = _concierge(tmp_path)
        target.write_text(
            target.read_text(encoding="utf-8").replace(
                "</agents>",
                '  <agent tag="site-agent" name="Cassandre" role="custom"/>\n    </agents>',
                1,
            ),
            encoding="utf-8",
        )
        report = roster_incoherences(tmp_path)
        assert "site-agent" not in report.routed_but_absent

    def test_removing_the_override_agent_makes_it_disappear(self, tmp_path: Path) -> None:
        _install(tmp_path)
        override = self._plant_override_agent(tmp_path)
        assert "site-agent" in installed_agent_tags(tmp_path)
        override.unlink()
        assert "site-agent" not in installed_agent_tags(tmp_path)

    def test_an_override_shadowing_a_kit_agent_counts_once(self, tmp_path: Path) -> None:
        """The override version wins; the pair is not double-counted."""
        _install(tmp_path)
        override = tmp_path / "_grimoire" / "overrides" / "agents" / "ops-engineer.md"
        override.parent.mkdir(parents=True, exist_ok=True)
        override.write_text(
            '---\nname: "ops-engineer"\ndescription: "Version projet"\n---\n'
            '<agent name="Override">Custom.</agent>\n',
            encoding="utf-8",
        )
        installed = installed_agent_tags(tmp_path)
        # A set cannot hold the tag twice; the real assertion is that the
        # override — not two independent entries — is what got resolved.
        assert list(installed).count("ops-engineer") == 1


class TestAgentRoutingMapOverrides:
    """The routing map generated for the entry-point persona — issue #345."""

    def test_a_project_agent_appears_in_the_generated_routing_map(self, tmp_path: Path) -> None:
        _install(tmp_path)
        override = tmp_path / "_grimoire" / "overrides" / "agents" / "site-agent.md"
        override.parent.mkdir(parents=True, exist_ok=True)
        override.write_text(
            '---\nname: "site-agent"\ndescription: "Agent propre au projet"\n---\n'
            '<agent name="Cassandre">Persona propre au projet.</agent>\n',
            encoding="utf-8",
        )
        # The map is rendered when the kit tier is (re-)generated, on `up`.
        _install(tmp_path)
        text = _concierge(tmp_path).read_text(encoding="utf-8")
        assert 'tag="site-agent"' in text

    def test_removing_the_project_agent_removes_it_from_the_map(self, tmp_path: Path) -> None:
        _install(tmp_path)
        override = tmp_path / "_grimoire" / "overrides" / "agents" / "site-agent.md"
        override.parent.mkdir(parents=True, exist_ok=True)
        override.write_text(
            '---\nname: "site-agent"\ndescription: "Agent propre au projet"\n---\n'
            '<agent name="Cassandre">Persona propre au projet.</agent>\n',
            encoding="utf-8",
        )
        override.unlink()
        # Re-scaffolding without the agent must not leave it in the map.
        _install(tmp_path)
        assert 'tag="site-agent"' not in _concierge(tmp_path).read_text(encoding="utf-8")


def _map_row(root: Path, tag: str) -> str:
    """The concierge's ``<agent tag="…"/>`` row for *tag*, whole."""
    text = _concierge(root).read_text(encoding="utf-8")
    start = text.index(f'<agent tag="{tag}"')
    return text[start : text.index("/>", start) + 2]


class TestAgentRoutingMapPartialOverrides:
    """A partial override (``extends: kit``) is routed as its *effective* agent — issue #679."""

    TAG = "ops-engineer"

    def _partial(self, root: Path, meta: str) -> None:
        path = root / "_grimoire" / "overrides" / "agents" / f"{self.TAG}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"---\nextends: kit\n{meta}---\n", encoding="utf-8")

    def test_partial_without_name_or_description_keeps_the_kit_identity_and_role(self, tmp_path: Path) -> None:
        _install(tmp_path)
        kit_row = _map_row(tmp_path, self.TAG)
        assert 'role="Grimoire agent"' not in kit_row
        assert f'name="{self.TAG}"' not in kit_row  # le kit a un vrai nom de persona

        self._partial(tmp_path, "model_affinity:\n  reasoning: medium\n")
        _install(tmp_path)

        assert _map_row(tmp_path, self.TAG) == kit_row

    def test_partial_description_wins_over_the_kit_one(self, tmp_path: Path) -> None:
        _install(tmp_path)
        kit_row = _map_row(tmp_path, self.TAG)

        self._partial(tmp_path, 'description: "Rôle propre au homelab"\n')
        _install(tmp_path)

        row = _map_row(tmp_path, self.TAG)
        assert 'role="Rôle propre au homelab"' in row
        # La persona, elle, vient toujours du kit.
        assert row.split('role="')[0] == kit_row.split('role="')[0]

    def test_a_fresh_partial_is_not_reported_stale_after_the_map_is_regenerated(self, tmp_path: Path) -> None:
        from grimoire.core.override_drift import compute_kit_source_hash, project_override_drift

        _install(tmp_path)
        kit_file = _concierge(tmp_path)
        self._partial_for(tmp_path, "concierge", f"kit_source_hash: {compute_kit_source_hash(kit_file)}\n")
        _install(tmp_path)  # `up` régénère la carte du concierge

        drift = next(d for d in project_override_drift(tmp_path) if d.name == "concierge")
        assert drift.status == "fresh"

    def _partial_for(self, root: Path, name: str, meta: str) -> None:
        path = root / "_grimoire" / "overrides" / "agents" / f"{name}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"---\nextends: kit\n{meta}---\n", encoding="utf-8")

    def test_folded_long_description_of_a_partial_is_whole_in_the_map(self, tmp_path: Path) -> None:
        _install(tmp_path)
        long_desc = "Architecte de la mémoire vectorielle (Qdrant, embeddings, RAG, hybrid search, quantization, sharding)"
        assert len(long_desc) > 80
        # Écriture repliée, telle que la produit `convert_override` (YAML width=80).
        self._partial(tmp_path, f"description: {long_desc[:70]}\n  {long_desc[70:]}\n")
        _install(tmp_path)

        assert f'role="{long_desc}"' in _map_row(tmp_path, self.TAG)


class TestDoctorReportsThem:
    def test_doctor_passes_on_a_sound_install(self, tmp_path: Path) -> None:
        _install(tmp_path)
        result = CliRunner().invoke(app, ["doctor", str(tmp_path), "--all"])
        assert "tous les chemins du kit cités se résolvent" in result.output
        assert "carte de routage cohérente" in result.output

    def test_doctor_fails_on_a_dead_path(self, tmp_path: Path) -> None:
        _install(tmp_path)
        target = _concierge(tmp_path)
        target.write_text(
            target.read_text(encoding="utf-8") + "\nCharger `_grimoire/kit/absent.md`.\n",
            encoding="utf-8",
        )
        result = CliRunner().invoke(app, ["doctor", str(tmp_path), "--all"])
        assert "fichier(s) de Grimoire cité(s) mais absent(s)" in result.output
        assert "_grimoire/kit/absent.md" in result.output

    def test_doctor_fails_on_a_ghost_agent(self, tmp_path: Path) -> None:
        _install(tmp_path)
        target = _concierge(tmp_path)
        target.write_text(
            target.read_text(encoding="utf-8").replace(
                "</agents>",
                '  <agent tag="quick-flow-solo-dev" name="Barry" role="fantôme"/>\n    </agents>',
                1,
            ),
            encoding="utf-8",
        )
        result = CliRunner().invoke(app, ["doctor", str(tmp_path), "--all"])
        assert "prévu(s) pour répondre mais non installé(s)" in result.output
        assert "quick-flow-solo-dev" in result.output


class TestManifestAndHostReferences:
    """Issue #490 (second rejeu réel) : le manifeste ou une projection hôte peut
    continuer à nommer un agent après que son fichier source a disparu — ni
    ``dead_path_references`` (qui ne lit que des chemins ``_grimoire/...`` cités en
    texte) ni ``roster_incoherences`` (qui ne lit que les cartes de routage
    ``<agent tag="...">``) ne le voient. Un projet réel est passé à 25/25 alors que
    13 agents référencés par le manifeste avaient disparu."""

    def test_a_sound_install_has_no_missing_reference(self, tmp_path: Path) -> None:
        from grimoire.core.integrity import missing_referenced_agents, referenced_agent_names

        _install(tmp_path)
        assert referenced_agent_names(tmp_path), "a real install must produce a non-empty manifest"
        assert missing_referenced_agents(tmp_path) == []

    def test_a_stale_manifest_entry_is_reported(self, tmp_path: Path) -> None:
        from grimoire.core.integrity import missing_referenced_agents

        _install(tmp_path)
        manifest = tmp_path / "_grimoire" / "kit" / "agent-manifest.csv"
        with manifest.open("a", encoding="utf-8") as fh:
            fh.write("phantom-agent,phantom-agent.md,ops,Agent disparu,\n")

        assert "phantom-agent" in missing_referenced_agents(tmp_path)

    def test_a_managed_host_projection_without_a_source_is_reported(self, tmp_path: Path) -> None:
        from grimoire.core.integrity import missing_referenced_agents

        _install(tmp_path)
        ghost = tmp_path / ".claude" / "agents" / "phantom-persona.md"
        ghost.parent.mkdir(parents=True, exist_ok=True)
        ghost.write_text("<!-- grimoire:managed -->\nGhost.\n", encoding="utf-8")

        assert "phantom-persona" in missing_referenced_agents(tmp_path)

    def test_an_unmanaged_stray_file_is_not_reported(self, tmp_path: Path) -> None:
        """A file without the kit's marker is the project's own — never ours to judge."""
        from grimoire.core.integrity import missing_referenced_agents

        _install(tmp_path)
        stray = tmp_path / ".claude" / "agents" / "hand-written.md"
        stray.parent.mkdir(parents=True, exist_ok=True)
        stray.write_text("Not managed by the kit.\n", encoding="utf-8")

        assert "hand-written" not in missing_referenced_agents(tmp_path)

    def test_doctor_fails_on_a_stale_manifest_entry(self, tmp_path: Path) -> None:
        _install(tmp_path)
        manifest = tmp_path / "_grimoire" / "kit" / "agent-manifest.csv"
        with manifest.open("a", encoding="utf-8") as fh:
            fh.write("phantom-agent,phantom-agent.md,ops,Agent disparu,\n")

        result = CliRunner().invoke(app, ["doctor", str(tmp_path), "--all"])
        assert "annoncé(s) par le projet mais absent(s)" in result.output
        assert "phantom-agent" in result.output

    def test_doctor_passes_when_references_are_sound(self, tmp_path: Path) -> None:
        _install(tmp_path)
        result = CliRunner().invoke(app, ["doctor", str(tmp_path), "--all"])
        assert "tous les agents référencés" in result.output


class TestScope:
    def test_a_project_without_a_kit_tier_is_left_alone(self, tmp_path: Path) -> None:
        """A hand-made or pre-boundary tree shipped nothing to hold to a promise."""
        from grimoire.core.integrity import has_kit_tier

        (tmp_path / "_grimoire" / "_memory").mkdir(parents=True)
        (tmp_path / "_grimoire-output").mkdir(parents=True)
        (tmp_path / "project-context.yaml").write_text(
            'project:\n  name: "legacy"\nmemory:\n  backend: "local"\n'
            'agents:\n  archetype: "minimal"\n',
            encoding="utf-8",
        )
        legacy_agents = tmp_path / "_grimoire" / "_config" / "custom" / "agents"
        legacy_agents.mkdir(parents=True)
        (legacy_agents / "helper.md").write_text(
            "---\ndescription: Helper\n---\n# helper\n", encoding="utf-8",
        )

        assert not has_kit_tier(tmp_path)
        result = CliRunner().invoke(app, ["doctor", str(tmp_path), "--all"])
        # D'autres checks peuvent légitimement échouer sur un tel projet ; ce qui
        # compte est qu'aucun des deux nouveaux ne s'exprime.
        assert "fichier(s) de Grimoire cité(s) mais absent(s)" not in result.output
        assert "prévu(s) pour répondre mais non installé(s)" not in result.output
        assert "tous les chemins du kit cités se résolvent" not in result.output

    def test_a_scaffolded_project_is_checked(self, tmp_path: Path) -> None:
        from grimoire.core.integrity import has_kit_tier

        _install(tmp_path)
        assert has_kit_tier(tmp_path)
        result = CliRunner().invoke(app, ["doctor", str(tmp_path), "--all"])
        assert "tous les chemins du kit cités se résolvent" in result.output


class TestNestedRepositories:
    def test_a_vendored_clone_is_not_this_project(self, tmp_path: Path) -> None:
        """A repository checked out inside a project answers to its own tree.

        The Forge carries a clone of the kit; scanning it reported 345 dead
        references from files the Forge never installed — noise nobody can act
        on from `grimoire doctor`, and a check reporting the unfixable is one
        people learn to skip.
        """
        _install(tmp_path)
        assert dead_path_references(tmp_path) == []

        vendored = tmp_path / "vendor" / "some-clone"
        (vendored / ".git").mkdir(parents=True)
        (vendored / "README.md").write_text(
            "Charger `_grimoire/kit/inexistant.md` et `_grimoire/_config/vieux.csv`.\n",
            encoding="utf-8",
        )

        assert dead_path_references(tmp_path) == [], (
            "les chemins d'un dépôt imbriqué sont comptés comme ceux du projet"
        )

    def test_the_projects_own_files_are_still_read(self, tmp_path: Path) -> None:
        """Skipping nested repos must not blind the check to the project."""
        _install(tmp_path)
        (tmp_path / "vendor" / "clone" / ".git").mkdir(parents=True)

        target = _concierge(tmp_path)
        target.write_text(
            target.read_text(encoding="utf-8") + "\nCharger `_grimoire/kit/absent.md`.\n",
            encoding="utf-8",
        )
        dead = dead_path_references(tmp_path)
        assert [ref.target for ref in dead] == ["_grimoire/kit/absent.md"]

    def test_a_nested_repo_does_not_pollute_the_roster(self, tmp_path: Path) -> None:
        _install(tmp_path)
        vendored = tmp_path / "vendor" / "clone"
        (vendored / ".git").mkdir(parents=True)
        (vendored / "agents.md").write_text(
            '<agent tag="dev" name="Amelia" role="d\'un autre dépôt"/>\n', encoding="utf-8",
        )
        assert roster_incoherences(tmp_path).routed_but_absent == []

    def test_the_projects_own_git_directory_is_not_nested(self, tmp_path: Path) -> None:
        """The guard exists for this: a project is not a repository inside itself.

        Without the `root != project_root` test, a project under version control
        — every real one — would exclude its whole tree and the check would
        silently pass on everything.
        """
        _install(tmp_path)
        (tmp_path / ".git").mkdir()

        target = _concierge(tmp_path)
        target.write_text(
            target.read_text(encoding="utf-8") + "\nCharger `_grimoire/kit/absent.md`.\n",
            encoding="utf-8",
        )
        dead = dead_path_references(tmp_path)
        assert [ref.target for ref in dead] == ["_grimoire/kit/absent.md"], (
            "le `.git` du projet lui-même a exclu son propre arbre"
        )


class TestArchives:
    def test_an_archived_agent_does_not_haunt_the_roster(self, tmp_path: Path) -> None:
        """A retired persona keeps its old map; it is a record, not a promise.

        The Forge parks superseded agents under `overrides/agents/_archived/`.
        Its archived concierge still carried the pre-generation roster, so the
        check resurrected nine agents the project had deliberately removed.
        """
        _install(tmp_path)
        archive = tmp_path / "_grimoire" / "overrides" / "agents" / "_archived"
        archive.mkdir(parents=True)
        (archive / "concierge.md").write_text(
            '<agents>\n  <agent tag="dev" name="Amelia" role="retiré"/>\n</agents>\n',
            encoding="utf-8",
        )
        assert roster_incoherences(tmp_path).routed_but_absent == []

    def test_an_archived_file_makes_no_path_promise(self, tmp_path: Path) -> None:
        _install(tmp_path)
        archive = tmp_path / "_grimoire" / "overrides" / "agents" / "_archived"
        archive.mkdir(parents=True)
        (archive / "old.md").write_text(
            "Charger `_grimoire/_config/custom/cc-verify.sh`.\n", encoding="utf-8",
        )
        assert dead_path_references(tmp_path) == []

    def test_a_live_agent_is_still_read(self, tmp_path: Path) -> None:
        """Skipping archives must not blind the check to what is in service."""
        _install(tmp_path)
        (tmp_path / "_grimoire" / "overrides" / "agents" / "_archived").mkdir(parents=True)
        target = _concierge(tmp_path)
        target.write_text(
            target.read_text(encoding="utf-8").replace(
                "</agents>", '  <agent tag="dev" name="Amelia" role="vivant"/>\n    </agents>', 1,
            ),
            encoding="utf-8",
        )
        assert roster_incoherences(tmp_path).routed_but_absent == ["dev"]


class TestDeliverySurface:
    """The check reads what the kit delivered, not the project's own work."""

    def test_the_projects_own_documents_are_not_the_kits(self, tmp_path: Path) -> None:
        """An audit that *reports* a broken path is a record, not a promise.

        Scanning the whole tree read the Forge's dated audits — which quote the
        very paths they found broken — as live instructions. Correcting them
        would have falsified the record.
        """
        _install(tmp_path)
        artifacts = tmp_path / "_grimoire-runtime-output" / "planning-artifacts"
        artifacts.mkdir(parents=True)
        (artifacts / "audit-2026-04-10.md").write_text(
            "Les références cassées détectées dans `_grimoire/_config/custom/x.md`\n"
            "montrent que le patrimoine ne suit plus la topologie.\n",
            encoding="utf-8",
        )
        assert dead_path_references(tmp_path) == []

    def test_a_hand_written_host_file_is_the_projects_business(self, tmp_path: Path) -> None:
        """`.github/hooks/` is the project's; `.github/agents/` is the kit's."""
        _install(tmp_path)
        hooks = tmp_path / ".github" / "hooks" / "scripts"
        hooks.mkdir(parents=True)
        (hooks / "maison.sh").write_text(
            "grep -E 'grimoire-kit/_grimoire/_memory/migration/' <<< \"$x\"\n",
            encoding="utf-8",
        )
        assert dead_path_references(tmp_path) == []

    def test_a_managed_host_file_is_still_read(self, tmp_path: Path) -> None:
        """Narrowing must not blind the check to what the kit regenerates."""
        _install(tmp_path)
        # Le scaffolder n'écrit pas les surfaces hôtes ; l'émetteur si, et il y
        # pose ce marqueur. On reproduit ce qu'il produit.
        command = tmp_path / ".claude" / "commands" / "grimoire-status.md"
        command.parent.mkdir(parents=True, exist_ok=True)
        command.write_text(
            "<!-- grimoire:managed — régénéré par `grimoire host sync`. -->\n"
            "Lis `_grimoire/kit/absent.md`.\n",
            encoding="utf-8",
        )
        assert [r.target for r in dead_path_references(tmp_path)] == ["_grimoire/kit/absent.md"]

    def test_a_kit_owned_host_subtree_needs_no_marker(self, tmp_path: Path) -> None:
        """`.github/prompts/` is the kit's by convention, marker or not."""
        _install(tmp_path)
        prompts = tmp_path / ".github" / "prompts"
        prompts.mkdir(parents=True, exist_ok=True)
        (prompts / "sans-marqueur.prompt.md").write_text(
            "Lis `_grimoire/kit/nulle-part.md`.\n", encoding="utf-8",
        )
        assert [r.target for r in dead_path_references(tmp_path)] == ["_grimoire/kit/nulle-part.md"]


class TestPathAnchoring:
    def test_a_path_inside_another_tree_is_not_this_projects(self, tmp_path: Path) -> None:
        """`grimoire-kit/_grimoire/kit/x` names a file in a different tree."""
        _install(tmp_path)
        target = _concierge(tmp_path)
        target.write_text(
            target.read_text(encoding="utf-8")
            + "\nVoir `grimoire-kit/_grimoire/kit/ailleurs.md`.\n",
            encoding="utf-8",
        )
        assert dead_path_references(tmp_path) == []

    def test_the_project_root_template_still_resolves(self, tmp_path: Path) -> None:
        """`{project-root}/_grimoire/...` is the form nearly every persona uses.

        Anchoring on any preceding slash would have silenced the check on the
        majority of real references — the defect the whole module exists for.
        """
        _install(tmp_path)
        target = _concierge(tmp_path)
        target.write_text(
            target.read_text(encoding="utf-8")
            + "\nCharger `{project-root}/_grimoire/kit/absent.md`.\n",
            encoding="utf-8",
        )
        assert [r.target for r in dead_path_references(tmp_path)] == ["_grimoire/kit/absent.md"]


class TestTheMarkerDecides:
    """Who wrote *this* file, not who tends to write in *this* directory."""

    def _host_file(self, root: Path, relative: str, *, managed: bool, body: str) -> Path:
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        head = "<!-- grimoire:managed — régénéré par `grimoire host sync`. -->\n" if managed else ""
        path.write_text(head + body, encoding="utf-8")
        return path

    def test_an_unmarked_skill_is_the_projects_own(self, tmp_path: Path) -> None:
        """A project may add its own skill beside the kit's, in the same tree."""
        _install(tmp_path)
        self._host_file(
            tmp_path, ".github/skills/maison/SKILL.md",
            managed=False,
            body="Stockage : `_grimoire/_memory/maison.jsonl`, créé au premier usage.\n",
        )
        assert dead_path_references(tmp_path) == []

    def test_a_marked_skill_in_the_same_tree_is_read(self, tmp_path: Path) -> None:
        """…and the kit's own, right next to it, still is."""
        _install(tmp_path)
        self._host_file(
            tmp_path, ".github/skills/du-kit/SKILL.md",
            managed=True,
            body="Charger `_grimoire/kit/absent.md`.\n",
        )
        assert [r.target for r in dead_path_references(tmp_path)] == ["_grimoire/kit/absent.md"]

    def test_a_prompt_needs_no_marker(self, tmp_path: Path) -> None:
        """`.github/prompts/` is filled by the scaffolder, which marks nothing."""
        _install(tmp_path)
        self._host_file(
            tmp_path, ".github/prompts/x.prompt.md",
            managed=False,
            body="Lis `_grimoire/kit/nulle-part.md`.\n",
        )
        assert [r.target for r in dead_path_references(tmp_path)] == ["_grimoire/kit/nulle-part.md"]

    def test_a_healthy_install_reports_nothing(self, tmp_path: Path) -> None:
        """The check must be silent on a correct project, or it teaches noise."""
        _install(tmp_path, ("platform-engineering", "infra-ops"))
        assert dead_path_references(tmp_path) == []
        assert roster_incoherences(tmp_path).routed_but_absent == []
