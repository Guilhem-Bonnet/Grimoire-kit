"""Tests for core/scaffold.py — project scaffolding engine."""

from __future__ import annotations

from pathlib import Path

from grimoire.core.archetype_resolver import ResolvedArchetype
from grimoire.core.scaffold import (
    FileCopy,
    ProjectScaffolder,
    ScaffoldPlan,
    ScaffoldResult,
    TemplateRender,
)
from grimoire.core.scanner import ScanResult, StackDetection


def _scan(*stacks: str) -> ScanResult:
    return ScanResult(
        stacks=tuple(StackDetection(name=s, confidence=0.9, evidence=(f"{s}-marker",)) for s in stacks),
        project_type="infrastructure" if "terraform" in stacks else "generic",
        root=Path("/fake"),
    )


def _resolved(archetype: str = "minimal", stack_agents: tuple[str, ...] = (), feature_agents: tuple[str, ...] = ()) -> ResolvedArchetype:
    return ResolvedArchetype(
        archetype=archetype,
        stack_agents=stack_agents,
        feature_agents=feature_agents,
        reason="test",
    )


def _scaffolder(tmp_path: Path, *, archetype: str = "minimal", stacks: tuple[str, ...] = (), stack_agents: tuple[str, ...] = (), feature_agents: tuple[str, ...] = (), backend: str = "local") -> ProjectScaffolder:
    return ProjectScaffolder(
        tmp_path,
        project_name="test-project",
        user_name="Test User",
        language="Français",
        skill_level="intermediate",
        scan=_scan(*stacks),
        resolved=_resolved(archetype, stack_agents, feature_agents),
        backend=backend,
    )


class TestScaffoldPlan:
    def test_empty_plan(self) -> None:
        p = ScaffoldPlan()
        assert p.total_operations == 0

    def test_total_operations(self) -> None:
        p = ScaffoldPlan(
            directories=[Path("/a")],
            copies=[FileCopy(src=Path("/s"), dst=Path("/d"))],
            templates=[TemplateRender(dst=Path("/t"), content="x")],
        )
        assert p.total_operations == 3


class TestScaffoldResult:
    def test_total(self) -> None:
        r = ScaffoldResult(
            created_dirs=["a"],
            copied_files=["b", "c"],
            rendered_files=["d"],
        )
        assert r.total == 4


class TestProjectScaffolder:
    def test_plan_creates_directories(self, tmp_path: Path) -> None:
        s = _scaffolder(tmp_path)
        plan = s.plan()
        dir_strs = [str(d) for d in plan.directories]
        assert any("_grimoire" in d for d in dir_strs)
        assert any("_grimoire-output" in d for d in dir_strs)
        assert any("agents" in d for d in dir_strs)

    def test_plan_includes_meta_agents(self, tmp_path: Path) -> None:
        s = _scaffolder(tmp_path)
        plan = s.plan()
        labels = [fc.label for fc in plan.copies]
        meta_labels = [lb for lb in labels if lb.startswith("meta/")]
        assert len(meta_labels) >= 3, f"Expected >=3 meta agents, got {meta_labels}"

    def test_plan_includes_archetype_agents(self, tmp_path: Path) -> None:
        s = _scaffolder(tmp_path, archetype="infra-ops")
        plan = s.plan()
        labels = [fc.label for fc in plan.copies]
        infra_labels = [lb for lb in labels if lb.startswith("infra-ops/")]
        assert len(infra_labels) >= 5, f"Expected >=5 infra agents, got {infra_labels}"

    def test_plan_includes_stack_agents(self, tmp_path: Path) -> None:
        # Grimoire-kit#375 : les sept experts par techno (go-expert, docker-expert,
        # etc.) sont devenus des skills attachés au généraliste stack-engineer.
        # Le mécanisme de copie par nom (_plan_stack_agents) reste générique ;
        # on le vérifie sur le seul agent stack livré aujourd'hui.
        s = _scaffolder(tmp_path, stack_agents=("stack-engineer",))
        plan = s.plan()
        labels = [fc.label for fc in plan.copies]
        assert "stack/stack-engineer" in labels

    def test_plan_includes_vectus(self, tmp_path: Path) -> None:
        s = _scaffolder(tmp_path, feature_agents=("vectus",))
        plan = s.plan()
        labels = [fc.label for fc in plan.copies]
        assert "feature/vectus" in labels

    def test_plan_no_vectus_for_local_backend(self, tmp_path: Path) -> None:
        s = _scaffolder(tmp_path, feature_agents=())
        plan = s.plan()
        labels = [fc.label for fc in plan.copies]
        assert "feature/vectus" not in labels

    def test_plan_includes_framework(self, tmp_path: Path) -> None:
        s = _scaffolder(tmp_path)
        plan = s.plan()
        labels = [fc.label for fc in plan.copies]
        assert "framework/agent-base.md" in labels
        assert "framework/cc-verify.sh" in labels
        # Rien dans un projet ne charge ces fichiers : ils ne sont plus copiés.
        assert not {"framework/agentic-industry-reference.md", "framework/orchestrator-gateway.md",
                    "memory/session-save.py", "memory/backends/"} & set(labels)
        assert "memory/maintenance.py" in labels

    def test_plan_includes_project_context(self, tmp_path: Path) -> None:
        s = _scaffolder(tmp_path)
        plan = s.plan()
        tpl_labels = [t.label for t in plan.templates]
        assert "project-context.yaml" in tpl_labels

    def test_plan_includes_memory_config(self, tmp_path: Path) -> None:
        s = _scaffolder(tmp_path)
        plan = s.plan()
        tpl_labels = [t.label for t in plan.templates]
        assert "_grimoire/_memory/config.yaml" in tpl_labels

    def test_plan_includes_agent_manifest(self, tmp_path: Path) -> None:
        s = _scaffolder(tmp_path)
        plan = s.plan()
        tpl_labels = [t.label for t in plan.templates]
        assert "agent-manifest.csv" in tpl_labels

    def test_plan_includes_shared_context(self, tmp_path: Path) -> None:
        s = _scaffolder(tmp_path)
        plan = s.plan()
        tpl_labels = [t.label for t in plan.templates]
        shared = [lb for lb in tpl_labels if "shared-context" in lb]
        assert len(shared) == 1

    def test_plan_archetype_shared_context_takes_priority(self, tmp_path: Path) -> None:
        """Archetypes with shared-context.tpl.md should override the default."""
        s = _scaffolder(tmp_path, archetype="infra-ops")
        plan = s.plan()
        tpl_labels = [t.label for t in plan.templates]
        # Should have the archetype one, not the default
        assert "shared-context.md (archetype)" in tpl_labels
        assert "shared-context.md (default)" not in tpl_labels

    # ── Execute ───────────────────────────────────────────────────────

    def test_execute_creates_directories(self, tmp_path: Path) -> None:
        s = _scaffolder(tmp_path)
        plan = s.plan()
        res = s.execute(plan)
        assert len(res.created_dirs) >= 10
        assert (tmp_path / "_grimoire" / "kit" / "agents").is_dir()

    def test_execute_copies_agents(self, tmp_path: Path) -> None:
        s = _scaffolder(tmp_path)
        plan = s.plan()
        s.execute(plan)
        agents_dir = tmp_path / "_grimoire" / "kit" / "agents"
        assert agents_dir.is_dir()
        md_files = list(agents_dir.glob("*.md"))
        assert len(md_files) >= 3, f"Expected >=3 agent files, got {len(md_files)}"

    def test_execute_writes_project_context(self, tmp_path: Path) -> None:
        s = _scaffolder(tmp_path)
        plan = s.plan()
        s.execute(plan)
        ctx_file = tmp_path / "project-context.yaml"
        assert ctx_file.is_file()
        content = ctx_file.read_text(encoding="utf-8")
        assert "test-project" in content
        assert "Test User" in content
        assert "minimal" in content

    def test_execute_writes_memory_config(self, tmp_path: Path) -> None:
        s = _scaffolder(tmp_path)
        plan = s.plan()
        s.execute(plan)
        cfg = tmp_path / "_grimoire" / "_memory" / "config.yaml"
        assert cfg.is_file()
        content = cfg.read_text(encoding="utf-8")
        assert "Test User" in content

    def test_execute_writes_manifest(self, tmp_path: Path) -> None:
        s = _scaffolder(tmp_path)
        plan = s.plan()
        s.execute(plan)
        manifest = tmp_path / "_grimoire" / "kit" / "agent-manifest.csv"
        assert manifest.is_file()
        content = manifest.read_text(encoding="utf-8")
        assert "name,file,category,description,icon" in content

    def test_plan_includes_up_version_marker(self, tmp_path: Path) -> None:
        """Régression #519 : sans ce marqueur, rien ne dit quel outil a fait
        le dernier `up` — `kit_alignment()` retombait sur le catalogue de
        digests, qui date un contenu à sa première introduction, pas au
        dernier passage réel de l'outil."""
        s = _scaffolder(tmp_path)
        plan = s.plan()
        tpl_labels = [t.label for t in plan.templates]
        assert "_grimoire/kit/.up-version" in tpl_labels

    def test_execute_writes_up_version_marker_with_the_running_kit_version(self, tmp_path: Path) -> None:
        from grimoire.__version__ import __version__

        s = _scaffolder(tmp_path)
        s.execute(s.plan())
        marker = tmp_path / "_grimoire" / "kit" / ".up-version"
        assert marker.is_file()
        assert marker.read_text(encoding="utf-8").strip() == __version__

    def test_up_version_marker_is_kit_tier_not_seed(self, tmp_path: Path) -> None:
        """Le marqueur doit être réécrit à CHAQUE `up`, jamais figé au premier
        (contrairement à `project-context.yaml`, tier seed) — sinon un projet
        qui a tourné une fois avec ce correctif garderait pour toujours la
        version du premier `up`, exactement le piège que ce correctif répare."""
        s = _scaffolder(tmp_path)
        s.execute(s.plan())
        marker = tmp_path / "_grimoire" / "kit" / ".up-version"
        marker.write_text("0.0.1\n", encoding="utf-8")

        s.execute(s.plan())

        from grimoire.__version__ import __version__

        assert marker.read_text(encoding="utf-8").strip() == __version__

    def test_le_manifeste_doutils_envoie_les_agents_vers_lentree_enveloppee(self, tmp_path: Path) -> None:
        """Le navigateur ne doit pas être proposé nu à un agent.

        Sa sortie est une page : collée telle quelle dans un contexte, rien ne
        la distingue d'une consigne (OWASP LLM01). La colonne `entrypoint` du
        manifeste envoie donc vers `grimoire web fetch`, qui enveloppe — et
        `grimoire standard verify` refuse un manifeste qui pointe encore vers le
        script nu.
        """
        from grimoire.tools.untrusted import UNTRUSTED_OUTPUT_ENTRYPOINTS

        s = _scaffolder(tmp_path)
        s.execute(s.plan())
        manifest = tmp_path / "_grimoire" / "kit" / "tool-manifest.csv"
        assert manifest.is_file()
        lines = manifest.read_text(encoding="utf-8").splitlines()
        assert lines[0] == "name,file,description,entrypoint"
        rows = {line.split(",")[1]: line.split(",")[-1] for line in lines[1:] if "," in line}
        for tool, expected in UNTRUSTED_OUTPUT_ENTRYPOINTS.items():
            if tool in rows:
                assert rows[tool] == expected, f"{tool} livré sans entrée enveloppée"
        # Un outil ordinaire garde une colonne vide : rien à envelopper.
        ordinaires = [f for f, e in rows.items() if f not in UNTRUSTED_OUTPUT_ENTRYPOINTS]
        assert ordinaires, "aucun outil livré : la fixture ne prouve rien"
        assert all(rows[f] == "" for f in ordinaires)

    def test_le_resolver_livre_envoie_vers_lentree_enveloppee(self, tmp_path: Path) -> None:
        """Le catalogue livré, pas seulement le manifeste.

        Un agent qui doit lire une page interroge `tool-resolver.py`, pas le
        manifeste : le manifeste dit quels outils existent, le catalogue dit
        lequel appeler. Si le second envoie encore sur `web-browser.py`, le
        premier a beau être câblé, le flux brut entre quand même dans le
        contexte.
        """
        from grimoire.core.standard_checks.controls import capability_resolves_wrapped

        s = _scaffolder(tmp_path)
        s.execute(s.plan())
        resolver = tmp_path / "_grimoire" / "kit" / "tools" / "tool-resolver.py"
        assert resolver.is_file(), "tool-resolver.py fait partie du socle livré"
        source = resolver.read_text(encoding="utf-8")
        assert "grimoire web fetch" in source
        assert capability_resolves_wrapped(source), (
            "le catalogue livré résout web-browsing vers le script nu"
        )

    def test_execute_result_counts_match(self, tmp_path: Path) -> None:
        s = _scaffolder(tmp_path)
        plan = s.plan()
        result = s.execute(plan)
        assert result.total == plan.total_operations

    def test_full_infra_ops_scaffold(self, tmp_path: Path) -> None:
        """Integration test: full infra-ops scaffold with stack agents."""
        s = _scaffolder(
            tmp_path,
            archetype="infra-ops",
            stacks=("go", "terraform", "docker", "kubernetes"),
            stack_agents=("stack-engineer",),
            feature_agents=("vectus",),
            backend="qdrant-local",
        )
        plan = s.plan()
        s.execute(plan)

        # Agents directory should have meta + infra-ops + stack + feature agents
        agents_dir = tmp_path / "_grimoire" / "kit" / "agents"
        md_files = list(agents_dir.glob("*.md"))
        agent_names = {f.stem for f in md_files}

        # Meta agents — Grimoire-kit#375 : project-navigator et memory-keeper
        # sont devenus des skills attachés à agent-optimizer.
        assert "agent-optimizer" in agent_names
        assert "concierge" in agent_names
        skill_names = {f.stem for f in (tmp_path / "_grimoire" / "kit" / "skills").glob("*.md")}
        assert "meta-project-navigation" in skill_names
        assert "meta-memory-quality" in skill_names

        # Infra-ops agents — Grimoire-kit#375 : k8s-navigator (comme
        # pipeline-architect, security-hardener, backup-dr-specialist) est
        # devenu un skill attaché à ops-engineer, plus un agent séparé.
        assert "ops-engineer" in agent_names
        assert "monitoring-specialist" in agent_names
        assert "systems-debugger" in agent_names

        skills_dir = tmp_path / "_grimoire" / "kit" / "skills"
        skill_names = {f.stem for f in skills_dir.glob("*.md")}
        assert "infra-k8s-gitops" in skill_names

        # Stack generalist (Grimoire-kit#375 : les experts par techno sont des
        # skills attachés, plus des agents séparés)
        assert "stack-engineer" in agent_names

        # Feature agent
        assert "vectus" in agent_names

        # Project context should mention infra-ops
        ctx = (tmp_path / "project-context.yaml").read_text(encoding="utf-8")
        assert "infra-ops" in ctx
        assert "qdrant-local" in ctx

    def test_idempotent_execute(self, tmp_path: Path) -> None:
        """A second run writes nothing: everything is already current.

        This is the property that makes ``grimoire up`` runnable at any time —
        it reports work only when a new kit version actually brings some.
        """
        s = _scaffolder(tmp_path)
        plan = s.plan()
        s.execute(plan)
        result2 = s.execute(plan)
        assert result2.copied_files == []
        assert result2.rendered_files == []
        assert result2.total == 0


    def test_plan_includes_copilot_instructions(self, tmp_path: Path) -> None:
        """Scaffold must generate .github/copilot-instructions.md."""
        s = _scaffolder(tmp_path)
        plan = s.plan()
        tpl_labels = [t.label for t in plan.templates]
        assert ".github/copilot-instructions.md" in tpl_labels

    def test_copilot_instructions_name_each_agent_once(self, tmp_path: Path) -> None:
        """Un projet Python ou Node installe l'archétype ``stack`` et détecte sa pile : le même agent, une fois."""
        s = _scaffolder(tmp_path, archetype="stack", stacks=("python",), stack_agents=("stack-engineer",))
        s.execute(s.plan())
        table = (tmp_path / ".github" / "copilot-instructions.md").read_text(encoding="utf-8")
        assert table.count("| stack-engineer |") == 1

    def test_copilot_instructions_contains_agents_table(self, tmp_path: Path) -> None:
        """Generated copilot-instructions should list installed agents."""
        s = _scaffolder(tmp_path)
        plan = s.plan()
        s.execute(plan)
        ci = (tmp_path / ".github" / "copilot-instructions.md").read_text(encoding="utf-8")
        assert "| Agent |" in ci
        assert "concierge" in ci

    def test_copilot_instructions_are_not_overwritten(self, tmp_path: Path) -> None:
        """The project's instruction file survives an update.

        It is seeded by the kit, then owned by the project: conventions, house
        rules, doctrine all live here. Regenerating it once cut a real
        project's file from 227 lines to 112 and dropped its governing
        doctrine. The installed-agents table goes stale as a result — that is
        the price of the file belonging to the project.
        """
        gh = tmp_path / ".github"
        gh.mkdir()
        existing = gh / "copilot-instructions.md"
        existing.write_text("# Doctrine du projet\n", encoding="utf-8")
        s = _scaffolder(tmp_path)
        s.execute(s.plan())
        assert existing.read_text(encoding="utf-8") == "# Doctrine du projet\n"

    def test_assistant_bridges_are_not_overwritten(self, tmp_path: Path) -> None:
        """CLAUDE.md and friends are entrypoints projects extend."""
        claude = tmp_path / "CLAUDE.md"
        claude.write_text(
            "@.github/copilot-instructions.md\n@mes-regles.md\n", encoding="utf-8",
        )
        s = _scaffolder(tmp_path)
        s.execute(s.plan())
        assert "mes-regles" in claude.read_text(encoding="utf-8")

    def test_copilot_instructions_mentions_at_concierge(self, tmp_path: Path) -> None:
        """copilot-instructions.md should tell users about @concierge."""
        s = _scaffolder(tmp_path)
        plan = s.plan()
        s.execute(plan)
        ci = (tmp_path / ".github" / "copilot-instructions.md").read_text(encoding="utf-8")
        assert "@concierge" in ci

    # ── UX improvements (P1-P6) ──────────────────────────────────────

    def test_copilot_instructions_has_quick_start(self, tmp_path: Path) -> None:
        """copilot-instructions.md should have a Quick Start section."""
        s = _scaffolder(tmp_path)
        plan = s.plan()
        s.execute(plan)
        ci = (tmp_path / ".github" / "copilot-instructions.md").read_text(encoding="utf-8")
        assert "## Quick Start" in ci
        assert "Copilot Chat" in ci

    def test_copilot_instructions_has_file_ownership(self, tmp_path: Path) -> None:
        """copilot-instructions.md should have a File Ownership section."""
        s = _scaffolder(tmp_path)
        plan = s.plan()
        s.execute(plan)
        ci = (tmp_path / ".github" / "copilot-instructions.md").read_text(encoding="utf-8")
        assert "## File Ownership" in ci
        assert "shared-context.md" in ci

    def test_agents_table_has_description_column(self, tmp_path: Path) -> None:
        """Agents table in copilot-instructions should have a Description column."""
        s = _scaffolder(tmp_path)
        plan = s.plan()
        s.execute(plan)
        ci = (tmp_path / ".github" / "copilot-instructions.md").read_text(encoding="utf-8")
        assert "| Agent | Role | Description |" in ci

    def test_decisions_log_has_format_guide(self, tmp_path: Path) -> None:
        """decisions-log.md should have a format guide with example template."""
        s = _scaffolder(tmp_path)
        plan = s.plan()
        s.execute(plan)
        dl = (tmp_path / "_grimoire" / "_memory" / "decisions-log.md").read_text(encoding="utf-8")
        assert "## Format" in dl
        assert "Contexte" in dl
        assert "Alternatives" in dl

    def test_session_state_has_first_run_flag(self, tmp_path: Path) -> None:
        """session-state.md should contain first_run: true for onboarding."""
        s = _scaffolder(tmp_path)
        plan = s.plan()
        s.execute(plan)
        ss = (tmp_path / "_grimoire" / "_memory" / "session-state.md").read_text(encoding="utf-8")
        assert "first_run: true" in ss

    def test_copilot_instructions_has_no_hallucination_rule(self, tmp_path: Path) -> None:
        """copilot-instructions conventions should include no-hallucination rule."""
        s = _scaffolder(tmp_path)
        plan = s.plan()
        s.execute(plan)
        ci = (tmp_path / ".github" / "copilot-instructions.md").read_text(encoding="utf-8")
        assert "hallucination" in ci.lower()

    # ── Batch 2 improvements ───────────────────────────────────────

    def test_archetype_dna_deployed(self, tmp_path: Path) -> None:
        """Archetype with DNA file should deploy it to _grimoire/_config/."""
        s = _scaffolder(tmp_path, archetype="infra-ops")
        plan = s.plan()
        labels = [fc.label for fc in plan.copies]
        assert any("archetype.dna.yaml" in lb for lb in labels)

    def test_archetype_dna_written_to_disk(self, tmp_path: Path) -> None:
        """Archetype DNA file should be written during execute."""
        s = _scaffolder(tmp_path, archetype="infra-ops")
        plan = s.plan()
        s.execute(plan)
        dna = tmp_path / "_grimoire" / "kit" / "archetype.dna.yaml"
        assert dna.is_file()
        content = dna.read_text(encoding="utf-8")
        assert "infra-ops" in content or "traits" in content

    def test_gitignore_generated(self, tmp_path: Path) -> None:
        """.gitignore with grimoire patterns should be generated."""
        s = _scaffolder(tmp_path)
        plan = s.plan()
        s.execute(plan)
        gi = tmp_path / ".gitignore"
        assert gi.is_file()
        content = gi.read_text(encoding="utf-8")
        assert "Grimoire Kit" in content
        assert "_grimoire-output/.runs/" in content

    def test_gitignore_appends_to_existing(self, tmp_path: Path) -> None:
        """Existing .gitignore should be preserved with grimoire patterns appended."""
        gi = tmp_path / ".gitignore"
        gi.write_text("node_modules/\n.env\n", encoding="utf-8")
        s = _scaffolder(tmp_path)
        plan = s.plan()
        s.execute(plan)
        content = gi.read_text(encoding="utf-8")
        assert "node_modules/" in content
        assert "Grimoire Kit" in content

    def test_gitignore_not_duplicated(self, tmp_path: Path) -> None:
        """Grimoire section should not be added twice."""
        gi = tmp_path / ".gitignore"
        gi.write_text("# --- Grimoire Kit ---\n_grimoire-output/.runs/\n", encoding="utf-8")
        s = _scaffolder(tmp_path)
        plan = s.plan()
        tpl_labels = [t.label for t in plan.templates]
        assert ".gitignore" not in " ".join(tpl_labels)

    def test_agent_manifest_has_descriptions(self, tmp_path: Path) -> None:
        """Agent manifest CSV should include category and description columns."""
        s = _scaffolder(tmp_path)
        plan = s.plan()
        s.execute(plan)
        manifest = tmp_path / "_grimoire" / "kit" / "agent-manifest.csv"
        content = manifest.read_text(encoding="utf-8")
        assert "name,file,category,description,icon" in content
        lines = content.strip().splitlines()
        assert len(lines) >= 4  # header + at least 3 meta agents
        # Each data line should have 5 columns
        for line in lines[1:]:
            assert line.count(",") == 4, f"Expected 5 columns: {line}"

    def test_copilot_instructions_references_dna(self, tmp_path: Path) -> None:
        """copilot-instructions should mention archetype DNA."""
        s = _scaffolder(tmp_path)
        plan = s.plan()
        s.execute(plan)
        ci = (tmp_path / ".github" / "copilot-instructions.md").read_text(encoding="utf-8")
        assert "archetype.dna.yaml" in ci

    def test_copilot_instructions_has_grimoire_init_in_cli(self, tmp_path: Path) -> None:
        """CLI reference should include grimoire init."""
        s = _scaffolder(tmp_path)
        plan = s.plan()
        s.execute(plan)
        ci = (tmp_path / ".github" / "copilot-instructions.md").read_text(encoding="utf-8")
        assert "grimoire init" in ci


def test_la_detection_de_pile_livre_le_generaliste_avec_ses_skills(tmp_path: Path) -> None:
    """#375 : un agent de pile détecté sans l'archétype installé partait seul,
    et son frontmatter `skills:` désignait des fichiers absents du projet."""
    s = _scaffolder(tmp_path, stacks=("python", "go"), stack_agents=("stack-engineer",))
    plan = s.plan()
    labels = {fc.label for fc in plan.copies}
    assert "stack/stack-engineer" in labels
    assert "stack/skills/stack-python" in labels
    assert "stack/skills/stack-go" in labels


def test_un_python_nu_n_attache_pas_les_six_autres_skills_de_pile(tmp_path: Path) -> None:
    """#616 : les sept skills `stack-*` s'attachaient en bloc dès que
    `stack-engineer` était livré, qu'ils servent ou non — un projet Python nu
    payait stack-go, stack-typescript, stack-docker, stack-terraform,
    stack-ansible et stack-k8s comme skills transversales (aucun agent ne les
    référençait par leur slug), chargées à chaque tour de la session pour
    rien. Seule la détection réelle du projet doit copier un skill par
    défaut ; le reste reste disponible via `grimoire expertise add <id>`
    (:mod:`grimoire.core.expertises`), jamais perdu."""
    s = _scaffolder(tmp_path, stacks=("python",), stack_agents=("stack-engineer",))
    plan = s.plan()
    labels = {fc.label for fc in plan.copies}
    assert "stack/stack-engineer" in labels
    assert "stack/skills/stack-python" in labels
    for undetected in ("go", "typescript", "docker", "terraform", "ansible", "k8s"):
        assert f"stack/skills/stack-{undetected}" not in labels


def test_stack_engineer_sans_aucune_pile_detectee_n_attache_aucun_skill(tmp_path: Path) -> None:
    """Un projet totalement vide (aucun marqueur) ne reçoit aucun skill de
    pile par défaut — pas même stack-python en repli arbitraire : la
    doctrine des artefacts n'attache que ce qui est choisi ou détecté."""
    s = _scaffolder(tmp_path, stack_agents=("stack-engineer",))
    plan = s.plan()
    labels = {fc.label for fc in plan.copies}
    assert "stack/stack-engineer" in labels
    assert not any(label.startswith("stack/skills/") for label in labels)


def test_grimoire_up_ne_regresse_pas_la_selection_de_skills_de_pile(tmp_path: Path) -> None:
    """`grimoire up` construit son scaffolder avec `scan=None` (cmd_up.py ne
    re-détecte pas la pile à chaque rafraîchissement). Sans repli, recalculer
    depuis une détection absente aurait lu « rien de détecté » et vidé le
    `skills:` par défaut d'un projet déjà installé à chaque `up` — une
    régression que le mécanisme de #616 introduirait sur le propre refresh
    du kit s'il ne préservait pas ce que le fichier kit-tier déclare déjà."""
    # 1. Premier `plan()`, avec une vraie détection (équivalent de `init`) :
    #    installe stack-engineer avec `skills: ["stack-python"]`.
    first = _scaffolder(tmp_path, stacks=("python",), stack_agents=("stack-engineer",))
    plan = first.plan()
    first.execute(plan)
    kit_agent = tmp_path / "_grimoire" / "kit" / "agents" / "stack-engineer.md"
    assert '"stack-python"' in kit_agent.read_text(encoding="utf-8")

    # 2. Second `plan()`, sans détection (équivalent de `grimoire up`) :
    #    la sélection déjà installée doit survivre, pas se réduire à [].
    second = ProjectScaffolder(
        tmp_path,
        project_name="test-project",
        user_name="Test User",
        language="Français",
        skill_level="intermediate",
        scan=None,
        resolved=_resolved(stack_agents=("stack-engineer",)),
        backend="local",
    )
    refreshed_plan = second.plan()
    labels = {fc.label for fc in refreshed_plan.copies}
    assert "stack/skills/stack-python" in labels
    second.execute(refreshed_plan)
    assert '"stack-python"' in kit_agent.read_text(encoding="utf-8")


def test_un_slug_de_traversee_dans_le_frontmatter_installe_ne_sort_jamais_du_dossier_de_skills(
    tmp_path: Path,
) -> None:
    """CodeQL py/path-injection, alertes 599/600 — `scaffold.py:624`/`:628`.

    `_detected_stack_skill_slugs()` relit, sans re-détection (`scan=None`,
    cas `grimoire up`), le `skills:` déjà installé dans le frontmatter YAML
    de `stack-engineer.md` — un fichier projet, modifiable à la main. Un
    slug de traversée de chemin injecté là (`../../../evil`) ne doit ni
    planter le scaffolder ni faire sortir un `FileCopy` de
    `archetypes/stack/skills/` : la garde de forme (`_SKILL_SLUG_RE`) et le
    confinement (`_ensure_inside_root`, `_safe_skill_source`) l'écartent
    avant toute opération filesystem.
    """
    first = _scaffolder(tmp_path, stacks=("python",), stack_agents=("stack-engineer",))
    plan = first.plan()
    first.execute(plan)
    kit_agent = tmp_path / "_grimoire" / "kit" / "agents" / "stack-engineer.md"
    tampered = kit_agent.read_text(encoding="utf-8").replace(
        '["stack-python"]', '["stack-python", "../../../evil"]'
    )
    assert tampered != kit_agent.read_text(encoding="utf-8")
    kit_agent.write_text(tampered, encoding="utf-8")

    second = ProjectScaffolder(
        tmp_path,
        project_name="test-project",
        user_name="Test User",
        language="Français",
        skill_level="intermediate",
        scan=None,
        resolved=_resolved(stack_agents=("stack-engineer",)),
        backend="local",
    )
    detected = second._detected_stack_skill_slugs()
    assert "../../../evil" not in detected

    refreshed_plan = second.plan()
    for fc in refreshed_plan.copies:
        assert ".." not in fc.dst.relative_to(tmp_path).as_posix()
    labels = {fc.label for fc in refreshed_plan.copies}
    assert "stack/skills/stack-python" in labels
    assert not any("evil" in label for label in labels)
