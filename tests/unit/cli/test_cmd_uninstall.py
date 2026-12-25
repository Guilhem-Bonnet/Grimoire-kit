"""``grimoire uninstall`` : après ``init`` puis retrait, le projet redevient celui d'avant."""

from __future__ import annotations

import json
import tarfile
from pathlib import Path

import pytest
from typer.testing import CliRunner

from grimoire.cli import updater
from grimoire.cli.app import app
from grimoire.hosts.sync import sync_host_surfaces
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


@pytest.fixture(autouse=True)
def _no_package_manager(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(updater, "_detect_manager", lambda: ("pip", None))


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(text.encode("utf-8"))


def _install(root: Path, host: str) -> None:
    result = runner.invoke(app, ["init", str(root), "--name", "p", "--backend", "local", "--no-cockpit"])
    assert result.exit_code == 0, result.output
    context = root / "project-context.yaml"
    lines = [ln for ln in context.read_text(encoding="utf-8").splitlines() if not ln.startswith("  enabled:")]
    text = "\n".join(lines).replace("\nhosts:", f'\nhosts:\n  enabled: ["{host}"]')
    context.write_text(text + "\n", encoding="utf-8")
    outcome = sync_host_surfaces(root)
    assert not outcome.error, outcome.error
    assert (root / SIGNATURE[host]).exists(), f"{host} n'a rien reçu"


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
    assert _tree(project) == before
    assert not (project / "_grimoire").exists()
    assert list((project / "_archive").rglob("grimoire-state*.tar.gz"))


@pytest.mark.parametrize("host", HOSTS)
def test_data_stays_without_with_data(project: Path, host: str) -> None:
    before = _tree(project)
    _install(project, host)
    memory = project / "_grimoire/_memory/decisions-log.md"
    kept = memory.read_bytes()

    result = runner.invoke(app, ["uninstall", str(project), "--yes"])

    assert result.exit_code == 0, result.output
    after = _tree(project)
    assert {rel: data for rel, data in after.items() if rel.split("/")[0] not in DATA} == before
    assert memory.read_bytes() == kept
    assert (project / "project-context.yaml").is_file()
    assert not (project / "_grimoire/kit").exists()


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
