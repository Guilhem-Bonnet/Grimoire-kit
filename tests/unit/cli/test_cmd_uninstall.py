"""``grimoire uninstall`` : après ``init`` puis retrait, le projet redevient celui d'avant."""

from __future__ import annotations

import json
import re
import subprocess
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from grimoire.cli import cmd_task, cmd_uninstall, uninstall_plan, updater
from grimoire.cli.app import app
from grimoire.hosts.sync import sync_host_surfaces
from grimoire.missions.schemas import ORIGIN_HUMAN, ORIGIN_UNVERIFIED
from grimoire.tools.project_registry import load_registry, register_project

runner = CliRunner()

HOSTS = ("claude", "copilot", "codex", "cursor", "gemini", "opencode", "kimi", "zed")

#: Des fichiers que la personne avait avant le kit, dont ceux que le kit partage avec elle.
USER_FILES = {
    "README.md": "# Mon projet\n",
    "src/main.py": "print(1)\n",
    ".gitignore": "node_modules/\n",
    ".claude/settings.json": json.dumps(
        {"permissions": {"allow": ["Bash(ls)"], "deny": ["Read(./secret)"]}, "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "x.sh"}]}]}},
        indent=2,
    )
    + "\n",
    ".vscode/mcp.json": json.dumps({"servers": {"a-moi": {"type": "stdio", "command": "a"}}}, indent=2) + "\n",
    ".gemini/settings.json": json.dumps({"theme": "dark"}, indent=2) + "\n",
    ".codex/config.toml": '# mes réglages\nmodel = "x"\n',
    ".zed/settings.json": json.dumps({"tab_size": 2}, indent=2) + "\n",
    "opencode.json": json.dumps({"$schema": "https://opencode.ai/config.json", "theme": "a"}, indent=2) + "\n",
}

DATA = ("_grimoire", "_grimoire-output", "_grimoire-runtime-output", "project-context.yaml")


#: Un fichier que seul cet hôte reçoit : sans lui, l'aller-retour ne prouverait rien pour cet hôte.
SIGNATURE = {
    "claude": ".claude/agents", "copilot": ".github/agents", "codex": ".codex/agents", "cursor": ".cursor/agents",
    "gemini": ".gemini/agents", "opencode": ".opencode/agent", "kimi": ".kimi-code/agents", "zed": ".rules",
}


def _tree(root: Path) -> dict[str, bytes | None]:
    """Fichiers et dossiers (``None``), hors l'archive que le retrait ajoute."""
    return {
        rel: p.read_bytes() if p.is_file() else None
        for p in root.rglob("*")
        if (rel := p.relative_to(root).as_posix()).split("/")[0] != "_archive"
    }


def _without_guards(after: dict[str, bytes | None], before: dict[str, bytes | None]) -> dict[str, bytes | None]:
    """*after* où les réglages Claude reprennent leur état d'avant si seules des protections s'y sont ajoutées."""
    rel = ".claude/settings.json"
    if rel not in before:
        return after
    old, new = json.loads(before[rel] or b"{}"), json.loads(after[rel] or b"{}")
    for bucket in ("deny", "ask"):
        kept = new["permissions"].pop(bucket, [])
        assert set(old["permissions"].get(bucket, [])) <= set(kept)
        if bucket in old["permissions"]:
            new["permissions"][bucket] = old["permissions"][bucket]
    assert new == old
    return {**after, rel: before[rel]}


@pytest.fixture(autouse=True)
def _no_package_manager(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(updater, "_detect_manager", lambda: ("pip", None))
    monkeypatch.setattr(updater, "find_spec", lambda _name: object())


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(text.encode("utf-8"))


def _install(root: Path, host: str) -> None:
    (root / SIGNATURE[host]).parent.mkdir(exist_ok=True)  # l'hôte est là avant ``init``, comme chez la personne
    result = runner.invoke(app, ["init", str(root), "--name", "p", "--backend", "local", "--no-cockpit"])
    assert result.exit_code == 0, result.output
    context = root / "project-context.yaml"
    lines = [ln for ln in context.read_text(encoding="utf-8").splitlines() if not ln.startswith("  enabled:")]
    text = "\n".join(lines).replace("\nhosts:", f'\nhosts:\n  enabled: ["{host}"]')
    context.write_text(text + "\n", encoding="utf-8")
    outcome = sync_host_surfaces(root)
    assert not outcome.error, outcome.error
    assert (root / SIGNATURE[host]).exists(), f"{host} n'a rien reçu"
    if host == "cursor":
        assert (root / ".cursorrules").is_file()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "projet"
    _write(root, USER_FILES)
    return root


@pytest.mark.parametrize("host", HOSTS)
def test_round_trip_with_data_gives_the_tree_back(project: Path, host: str) -> None:
    before = _tree(project)
    _install(project, host)

    result = runner.invoke(app, ["uninstall", str(project), "--yes", "--with-data"])

    assert result.exit_code == 0, result.output
    assert _without_guards(_tree(project), before) == before
    assert not (project / "_grimoire").exists()
    assert list((project / "_archive").rglob("grimoire-state*.tar.gz"))


@pytest.mark.parametrize("eol", [b"\n", b"\r\n"])
def test_init_keeps_the_line_endings_of_the_user_gitignore(tmp_path: Path, eol: bytes) -> None:
    (tmp_path / ".gitignore").write_bytes(b"node_modules/" + eol)

    result = runner.invoke(app, ["init", str(tmp_path), "--name", "p", "--backend", "local", "--no-cockpit"])

    assert result.exit_code == 0, result.output
    written = (tmp_path / ".gitignore").read_bytes()
    assert written.count(eol) == written.count(b"\n") > 1
    assert written.startswith(b"node_modules/" + eol)


@pytest.mark.parametrize("host", HOSTS)
def test_data_stays_without_with_data(project: Path, host: str) -> None:
    before = _tree(project)
    _install(project, host)
    memory = project / "_grimoire/_memory/decisions-log.md"
    memory.write_text(memory.read_text(encoding="utf-8") + "\n- Les prix sont en euros.\n", encoding="utf-8")
    kept = memory.read_bytes()

    result = runner.invoke(app, ["uninstall", str(project), "--yes"])

    assert result.exit_code == 0, result.output
    after = _tree(project)
    assert {r: d for r, d in _without_guards(after, before).items() if r.split("/")[0] not in DATA} == before
    assert memory.read_bytes() == kept
    assert (project / "project-context.yaml").is_file()
    assert not (project / "_grimoire/kit").exists()


def test_forms_nobody_filled_are_not_data(project: Path) -> None:
    """Les modèles que le kit pose (journal des décisions, gabarits) partent tant que personne n'y a écrit."""
    before = _tree(project)
    _install(project, "claude")
    museum = project / "_grimoire/_memory/failure-museum.md"
    text = museum.read_text(encoding="utf-8")
    old = re.sub(r"(Initialisé le : )[0-9-]{10}", r"\g<1>2026-01-02", text)
    assert old != text
    museum.write_text(old, encoding="utf-8")  # installé il y a longtemps

    _uninstall(project)

    after = _without_guards(_tree(project), before)
    assert set(after) - set(before) == {"project-context.yaml"}, "seuls les réglages du projet restent"


def test_the_settings_stay_even_written_the_way_the_kit_writes_them(tmp_path: Path) -> None:
    """``up`` rend ce fichier depuis lui-même : il lui ressemble toujours, y compris avec les choix de la personne."""
    result = runner.invoke(app, ["init", str(tmp_path), "--name", "p", "--backend", "local", "--no-cockpit"])
    assert result.exit_code == 0, result.output
    context = tmp_path / "project-context.yaml"
    text = context.read_text(encoding="utf-8")
    context.write_text(re.sub(r"(?m)^  stack: .*$", '  stack: ["godot"]', text), encoding="utf-8")
    context.write_bytes(uninstall_plan._kit_writes(tmp_path)[0]["project-context.yaml"])
    chosen = context.read_text(encoding="utf-8")
    assert "godot" in chosen

    _, staying = _sides(runner.invoke(app, ["uninstall", str(tmp_path)]).output)
    _uninstall(tmp_path)

    assert "les réglages du projet : project-context.yaml" in staying
    assert context.read_text(encoding="utf-8") == chosen


def test_what_the_sessions_wrote_is_data(project: Path) -> None:
    """Les journaux de preuve et les livrables de session vivent à côté du cache : seul le cache part."""
    _install(project, "claude")
    runs = "_grimoire-output/.runs"
    written = {f"{runs}/evidence/GAO-1/evidence-log.jsonl": "{}\n", f"{runs}/essai/notes.md": "Mes notes.\n"}
    _write(project, {**written, f"{runs}/standard-state-cache.json": "{}"})

    _, staying = _sides(runner.invoke(app, ["uninstall", str(project)]).output)
    _uninstall(project)

    assert f"les preuves : {runs}/evidence/ (1 fichier)" in staying
    assert f"l'historique des sessions : {runs}/ (1 fichier)" in staying
    left = {rel for rel, content in _tree(project).items() if rel.startswith(runs) and content is not None}
    assert left == set(written)


def _sides(output: str) -> tuple[str, str]:
    """« Ce qui part » et « Ce qui reste », tels que l'aperçu les montre."""
    leaving, _, staying = output.partition("Ce qui reste")
    return leaving, staying


def test_the_preview_counts_what_leaves_and_names_what_stays(project: Path) -> None:
    _install(project, "claude")
    note = "_grimoire/_memory/decisions-log.md"
    (project / note).write_text("- Les prix sont en euros.\n", encoding="utf-8")

    leaving, staying = _sides(runner.invoke(app, ["uninstall", str(project)]).output)

    count, among = map(int, re.search(r"_grimoire/ \((\d+) fichiers sur (\d+)\)", leaving).groups())  # type: ignore[union-attr]
    assert among == count + 1, "le dossier dit combien de ses fichiers partent"
    assert "la mémoire : _grimoire/_memory/ (1 fichier)" in staying
    assert "les réglages du projet : project-context.yaml" in staying
    assert "_grimoire-output/" not in staying, "rien n'y est à la personne"
    assert re.search(r"\b1 fichiers", leaving + staying) is None


def test_the_preview_counts_the_files_the_kit_does_not_know(project: Path) -> None:
    _install(project, "claude")
    _write(project, {".claude/a-moi.md": "x\n", ".claude/commands/a-moi.md": "x\n"})

    leaving, _ = _sides(runner.invoke(app, ["uninstall", str(project)]).output)

    count, among = map(int, re.search(r"\.claude/ \((\d+) fichiers sur (\d+)\)", leaving).groups())  # type: ignore[union-attr]
    assert among == sum(path.is_file() for path in (project / ".claude").rglob("*"))
    assert among == count + 3, "les deux miens, et settings.json qui ne perd que la part de Grimoire"


def test_the_preview_with_data_says_whose_files_leave(project: Path) -> None:
    _install(project, "claude")
    (project / "_grimoire/_memory/decisions-log.md").write_text("- Les prix sont en euros.\n", encoding="utf-8")

    leaving, staying = _sides(runner.invoke(app, ["uninstall", str(project), "--with-data"]).output)

    assert re.search(r"_grimoire/ \(\d+ fichiers\)", leaving), "tout le dossier part, tes données sont comptées à part"
    assert "et tes données (--with-data)" in leaving
    assert "la mémoire : _grimoire/_memory/ (1 fichier)" in leaving
    assert "mémoire" not in staying


def test_git_sees_the_repository_as_it_was(tmp_path: Path) -> None:
    _write(tmp_path, {".gitignore": "node_modules/\n", "README.md": "# Mon appli\n", "CLAUDE.md": "Mes consignes.\n"})

    def git(*args: str) -> str:
        identity = ("-c", "user.name=a", "-c", "user.email=a@exemple.test")
        return subprocess.run(["git", "-C", str(tmp_path), *identity, *args], capture_output=True, text=True, check=True).stdout

    git("init", "-q")
    git("add", ".")
    git("commit", "-qm", "départ")
    _install(tmp_path, "claude")
    assert git("status", "--porcelain")

    output = _uninstall(tmp_path, "--with-data")

    assert git("status", "--porcelain") == "", "ni reste, ni archive à enregistrer par mégarde"
    assert "gitignore n'écarte plus" not in output, "rien ne reste : rien à surveiller"


def test_preview_alone_touches_nothing_without_a_terminal(project: Path) -> None:
    _install(project, "claude")
    register_project(project)
    before, registry = _tree(project), load_registry()

    result = runner.invoke(app, ["uninstall", str(project)])

    assert result.exit_code == 0, result.output
    assert "Rien n'a été touché" in result.output
    assert _tree(project) == before
    assert load_registry() == registry
    assert not (project / "_archive").exists()


def test_modified_files_stay_and_are_named(project: Path) -> None:
    _install(project, "claude")
    register_project(project)
    skill = next((project / ".claude/skills").rglob("SKILL.md"))
    skill.write_text(skill.read_text(encoding="utf-8") + "à moi\n", encoding="utf-8")
    claude = project / "CLAUDE.md"
    claude.write_text("# mes règles\n\n" + claude.read_text(encoding="utf-8") + "\nfin\n", encoding="utf-8")

    result = runner.invoke(app, ["uninstall", str(project), "--yes"])

    assert result.exit_code == 0, result.output
    assert skill.is_file()
    assert skill.relative_to(project).as_posix() in result.output
    assert claude.read_text(encoding="utf-8") == "# mes règles\n\n\nfin\n"
    assert str(project.resolve()) not in [p["path"] for p in load_registry()]
    assert "uninstall grimoire-kit" in result.output


def test_symlinks_are_never_followed(project: Path, tmp_path: Path) -> None:
    _install(project, "claude")
    outside = tmp_path / "ailleurs"
    _write(outside, {"agents/x.md": "<!-- grimoire:managed -->\n"})
    (project / ".cursor").symlink_to(outside)

    result = runner.invoke(app, ["uninstall", str(project), "--yes", "--with-data"])

    assert result.exit_code == 0, result.output
    assert (outside / "agents/x.md").is_file()
    assert (project / ".cursor").is_symlink()


def test_backup_holds_what_left(project: Path) -> None:
    _install(project, "claude")
    settings = (project / ".claude/settings.json").read_bytes()

    runner.invoke(app, ["uninstall", str(project), "--yes"])

    [archive] = (project / "_archive").rglob("grimoire-state*.tar.gz")
    with tarfile.open(archive) as tar:
        member = tar.extractfile(".claude/settings.json")
        assert member is not None
        assert member.read() == settings


def test_a_memory_note_quoting_the_marker_is_still_data(project: Path) -> None:
    _install(project, "claude")
    note = project / "_grimoire/_memory/note.md"
    note.write_text("# grimoire:managed, c'est quoi ?\n", encoding="utf-8")

    result = runner.invoke(app, ["uninstall", str(project), "--yes"])

    assert result.exit_code == 0, result.output
    assert note.is_file()


def test_overrides_stay_even_with_data(project: Path) -> None:
    _install(project, "claude")
    mine = project / "_grimoire/overrides/agents/moi.md"
    mine.parent.mkdir(parents=True, exist_ok=True)
    mine.write_text("à moi\n", encoding="utf-8")

    result = runner.invoke(app, ["uninstall", str(project), "--yes", "--with-data"])

    assert mine.is_file()
    assert "ta personnalisation" in result.output


@pytest.mark.parametrize(
    ("kind", "command"),
    [("uv", "uv tool uninstall"), ("pipx", "pipx uninstall"), ("pip", "-m pip uninstall")],
)
def test_uninstall_hint_follows_the_install(monkeypatch: pytest.MonkeyPatch, kind: str, command: str) -> None:
    monkeypatch.setattr(updater, "_detect_manager", lambda: (kind, None))

    assert f"{command} grimoire-kit" in updater.uninstall_hint()


def test_a_folder_without_grimoire_is_left_alone(project: Path) -> None:
    before = _tree(project)

    result = runner.invoke(app, ["uninstall", str(project), "--yes", "--with-data"])

    assert result.exit_code == 0, result.output
    assert "Rien à retirer" in result.output
    assert _tree(project) == before


def _uninstall(root: Path, *args: str) -> str:
    result = runner.invoke(app, ["uninstall", str(root), "--yes", *args])
    assert result.exit_code == 0, result.output
    return result.output


def test_a_marker_without_digest_is_not_a_proof(project: Path) -> None:
    _install(project, "claude")
    old = project / ".claude/agents/ancien.md"
    old.write_text("<!-- grimoire:managed -->\nune ligne à moi\n", encoding="utf-8")

    output = _uninstall(project)

    assert old.is_file()
    assert "ancienne version" in output


def test_user_hooks_whose_name_contains_grimoire_hook_stay(project: Path) -> None:
    _install(project, "codex")
    mine = {"type": "command", "command": "./scripts/journal-grimoire-hook.sh"}
    wrapper = {"command": "./my-grimoire-hook-wrapper.sh --host cursor"}
    _write(
        project,
        {
            ".codex/hooks.json": json.dumps({"hooks": {"Stop": [{"hooks": [mine]}]}}),
            ".cursor/hooks.json": json.dumps({"version": 1, "hooks": {"stop": [wrapper]}}),
        },
    )

    _uninstall(project)

    assert "journal-grimoire-hook" in (project / ".codex/hooks.json").read_text(encoding="utf-8")
    assert "my-grimoire-hook-wrapper" in (project / ".cursor/hooks.json").read_text(encoding="utf-8")


def test_hooks_behind_a_link_are_named_and_the_tool_is_kept(project: Path, tmp_path: Path) -> None:
    settings = project / ".claude/settings.json"
    shared = tmp_path / "partage.json"
    shared.write_bytes(settings.read_bytes())
    settings.unlink()
    settings.symlink_to(shared)
    _install(project, "claude")
    before = shared.read_bytes()

    output = _uninstall(project, "--with-data")

    assert shared.read_bytes() == before
    assert "settings.json passe par un lien" in output
    assert "pas entièrement retiré" in output
    assert "uninstall grimoire-kit" not in output


def test_protections_stay_and_are_named(project: Path) -> None:
    _install(project, "claude")
    settings = project / ".claude/settings.json"
    guards = json.loads(settings.read_text(encoding="utf-8"))["permissions"]["deny"]

    output = _uninstall(project)

    assert json.loads(settings.read_text(encoding="utf-8"))["permissions"]["deny"] == guards
    assert "règles restent" in output and guards[-1] not in output, "leur nombre, pas leur liste"


@pytest.mark.parametrize("backend", ["qdrant-server", "weaviate-server"])
def test_memory_compose_file_leaves(tmp_path: Path, backend: str) -> None:
    root = tmp_path / "p"
    root.mkdir()
    result = runner.invoke(app, ["init", str(root), "--name", "p", "--backend", backend, "--no-cockpit"])
    assert result.exit_code == 0, result.output
    assert list(root.glob("docker-compose.memory*.yml"))

    _uninstall(root)

    assert not list(root.glob("docker-compose.memory*.yml"))


def test_copilot_instructions_leave_without_a_known_stack_and_after_an_update(tmp_path: Path) -> None:
    root = tmp_path / "p"
    _write(root, {"README.md": "# x\n"})
    assert runner.invoke(app, ["init", str(root), "--name", "p", "--backend", "local", "--no-cockpit"]).exit_code == 0
    instructions = root / ".github/copilot-instructions.md"
    text = re.sub(r"\n<!-- grimoire:seed \S+ -->\n\Z", "", instructions.read_text(encoding="utf-8"))  # comme avant la 3.138
    instructions.write_text(re.sub(r"Grimoire Kit v\S+", "Grimoire Kit v3.0.0", text), encoding="utf-8")

    _uninstall(root)

    assert not instructions.exists()


def test_copilot_instructions_the_person_edited_stay(tmp_path: Path) -> None:
    root = tmp_path / "p"
    _write(root, {"README.md": "# x\n"})
    assert runner.invoke(app, ["init", str(root), "--name", "p", "--backend", "local", "--no-cockpit"]).exit_code == 0
    instructions = root / ".github/copilot-instructions.md"
    mine = instructions.read_text(encoding="utf-8").replace("## ", "## Nos règles, ", 1)
    instructions.write_text(mine, encoding="utf-8")

    output = _uninstall(root)

    assert instructions.read_text(encoding="utf-8") == mine
    assert ".github/copilot-instructions.md : tu l'as modifié" in output


def test_with_data_names_the_long_documents(project: Path) -> None:
    _install(project, "claude")
    _write(project, {"_grimoire/cadrage/brief.md": "x\n", "_grimoire/_config/custom/agents/moi.md": "x\n"})

    output = runner.invoke(app, ["uninstall", str(project), "--with-data"]).output

    assert "cahier des charges" in output
    assert "agents maison" in output


def test_an_agent_cannot_remove_a_governed_project(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install(project, "claude")
    (project / "_grimoire/standard").mkdir()
    monkeypatch.setenv("CLAUDECODE", "1")
    before = _tree(project)

    result = runner.invoke(app, ["uninstall", str(project), "--yes", "--with-data"])

    assert result.exit_code == 1
    assert "seule une personne" in result.output
    assert _tree(project) == before


def test_git_hooks_are_named_and_keep_their_scripts(project: Path) -> None:
    _install(project, "claude")
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    assert runner.invoke(app, ["hooks", "install", str(project)]).exit_code == 0

    output = _uninstall(project)

    assert ".git/hooks" in output
    assert (project / "_grimoire/kit/hooks/mnemo-consolidate.sh").is_file()


def test_from_a_subfolder_the_project_is_pointed_at(project: Path) -> None:
    _install(project, "claude")

    assert str(project.resolve()) in _uninstall(project / "src")


def test_claude_settings_created_by_the_kit_leave_entirely(tmp_path: Path) -> None:
    root = tmp_path / "p"
    _write(root, {"README.md": "# x\n"})
    before = _tree(root)
    _install(root, "claude")

    _uninstall(root, "--with-data")

    assert _tree(root) == before


def test_a_human_can_remove_a_governed_project(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install(project, "claude")
    (project / "_grimoire/standard").mkdir()
    monkeypatch.setattr(cmd_task, "_comment_origin", lambda _question: ORIGIN_HUMAN)

    _uninstall(project, "--with-data")

    assert not (project / "_grimoire").exists()


def test_a_link_to_a_file_of_the_project_is_not_reported(project: Path) -> None:
    _install(project, "claude")
    (project / "CLAUDE.md").rename(project / "AGENTS.md")
    (project / "CLAUDE.md").symlink_to("AGENTS.md")

    assert "pas entièrement retiré" not in _uninstall(project)


def test_a_no_in_a_governed_project_touches_nothing(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install(project, "claude")
    (project / "_grimoire/standard").mkdir()
    asked: list[str] = []
    monkeypatch.setattr(cmd_task, "_comment_origin", lambda question: asked.append(question) or ORIGIN_UNVERIFIED)
    before = _tree(project)

    assert "Rien n'a été touché" in _uninstall(project)

    assert len(asked) == 1
    assert "note" not in asked[0]
    assert _tree(project) == before


@pytest.mark.parametrize(("answer", "leaves"), [("o\n", True), ("\n", False), ("n\n", False)])
def test_the_question_is_asked_once_in_a_terminal(project: Path, monkeypatch: pytest.MonkeyPatch, answer: str, leaves: bool) -> None:
    _install(project, "claude")
    monkeypatch.setattr(cmd_uninstall, "sys", SimpleNamespace(stdin=SimpleNamespace(isatty=lambda: True)))

    result = runner.invoke(app, ["uninstall", str(project)], input=answer)

    assert result.exit_code == 0, result.output
    assert (project / "_grimoire/kit").exists() is not leaves


def test_files_changed_during_the_question_are_not_touched(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install(project, "claude")
    skill = next((project / ".claude/skills").rglob("SKILL.md"))

    def edit_then_agree(_root: Path, *, yes: bool) -> bool:
        skill.write_text(skill.read_text(encoding="utf-8") + "à moi\n", encoding="utf-8")
        return yes

    monkeypatch.setattr(cmd_uninstall, "_agreed", edit_then_agree)

    result = runner.invoke(app, ["uninstall", str(project), "--yes"])

    assert result.exit_code == 1
    assert "entre-temps" in result.output
    assert skill.read_text(encoding="utf-8").endswith("à moi\n")
    assert (project / "_grimoire/kit").is_dir()


def test_an_archive_behind_a_link_stops_everything(project: Path, tmp_path: Path) -> None:
    _install(project, "claude")
    outside = tmp_path / "ailleurs"
    outside.mkdir()
    (project / "_archive").symlink_to(outside)
    before = _tree(project)

    result = runner.invoke(app, ["uninstall", str(project), "--yes"])

    assert result.exit_code == 1
    assert "_archive/ est un lien" in result.output
    assert _tree(project) == before
    assert not list(outside.iterdir())


def test_without_a_copy_nothing_leaves(project: Path) -> None:
    _install(project, "claude")
    (project / "_archive").write_text("un fichier à moi\n", encoding="utf-8")
    before = _tree(project)

    result = runner.invoke(app, ["uninstall", str(project), "--yes"])

    assert result.exit_code == 1
    assert "Copie de sauvegarde impossible" in result.output
    assert _tree(project) == before


def test_a_failure_halfway_says_where_the_copy_is(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install(project, "claude")

    def refuse(*_args: object) -> None:
        raise PermissionError("lecture seule")

    monkeypatch.setattr(cmd_uninstall, "atomic_write", refuse)

    result = runner.invoke(app, ["uninstall", str(project), "--yes"])

    assert result.exit_code == 1
    assert "Retrait interrompu : lecture seule" in result.output
    [archive] = (project / "_archive").rglob("grimoire-state*.tar.gz")
    assert archive.name in result.output
    assert (project / "_grimoire/kit").is_dir()


def test_the_home_folder_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: tmp_path))

    result = runner.invoke(app, ["uninstall", str(tmp_path), "--yes"])

    assert result.exit_code == 1
    assert "dossier personnel" in result.output


def test_a_second_run_says_what_is_left(project: Path) -> None:
    _install(project, "claude")
    skill = next((project / ".claude/skills").rglob("SKILL.md"))
    skill.write_text(skill.read_text(encoding="utf-8") + "à moi\n", encoding="utf-8")
    _uninstall(project)

    output = _uninstall(project)

    assert "Rien à retirer" in output
    assert "les réglages du projet : project-context.yaml" in output
    assert "--with-data" in output
    assert skill.relative_to(project).as_posix() in output


def test_what_the_kit_cannot_read_stays_and_is_named(project: Path) -> None:
    _install(project, "claude")
    latin = "# réglages\n".encode("latin-1")
    broken = {
        ".mcp.json": b'{"mcpServers": {"grimoire": {"command": "grimoire-mcp"}}, // moi\n}',
        "CLAUDE.md": latin + (project / "CLAUDE.md").read_bytes(),
    }
    for rel, data in broken.items():
        (project / rel).write_bytes(data)
    context = project / "project-context.yaml"
    context.write_text(context.read_text(encoding="utf-8").replace("\nhosts:", "\nhosts:\n  preserve: [.claude/README.md]"), encoding="utf-8")

    output = _uninstall(project)

    assert {rel: (project / rel).read_bytes() for rel in broken} == broken
    assert (project / ".claude/README.md").is_file()
    for line in (".mcp.json : illisible", "CLAUDE.md : illisible", ".claude/README.md : déclaré à toi"):
        assert line in output


def test_a_broken_context_keeps_more_not_less(project: Path) -> None:
    _install(project, "claude")
    (project / "project-context.yaml").write_text("projet: [cassé\n", encoding="utf-8")

    _uninstall(project)

    settings = json.loads((project / ".claude/settings.json").read_text(encoding="utf-8"))
    assert settings["hooks"] == {"Stop": [{"hooks": [{"type": "command", "command": "x.sh"}]}]}
    assert (project / "src/main.py").is_file()


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("a/\n\n{kit}\nb/\n", "a/\n\nb/\n"),
        ("{kit}", None),
        ("a/\n", "a/\n"),
    ],
)
def test_only_the_kit_section_leaves_the_gitignore(before: str, after: str | None) -> None:
    from grimoire.cli.uninstall_plan import _strip_gitignore
    from grimoire.core.standard_generation import GITIGNORE_SECTION

    assert _strip_gitignore(before.replace("{kit}", GITIGNORE_SECTION)) == after


@pytest.mark.parametrize(
    "entry",
    [
        "grimoire-mcp",
        {"command": "grimoire-mcp", "args": ["--mon-option"]},
        {"command": "grimoire-mcp", "env": {"A": "1"}},
        {"command": ["grimoire-mcp", "--mon-option"]},
        {"command": "mon-grimoire-mcp"},
        {"command": "grimoire-mcp", "timeout": 3},
    ],
)
def test_a_server_the_person_changed_is_theirs(entry: object) -> None:
    from grimoire.cli.uninstall_plan import _without_kit

    config = {"mcpServers": {"grimoire": entry}}

    assert _without_kit(config) == config


def test_the_pre_commit_scripts_stay_while_they_are_called(project: Path, tmp_path: Path) -> None:
    _install(project, "claude")
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    assert runner.invoke(app, ["hooks", "install", str(project)]).exit_code == 0
    (project / ".git").rename(tmp_path / "git")  # plus de hooks Git, mais pre-commit appelle toujours les scripts

    output = _uninstall(project)

    assert ".pre-commit-config.yaml : appelle des scripts du kit" in output
    assert (project / "_grimoire/kit/hooks/mnemo-consolidate.sh").is_file()
