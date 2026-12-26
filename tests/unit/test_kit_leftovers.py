"""Ce qu'une ancienne version du kit a laissé dans un projet : rangé par la mise à jour, jamais dit « en retard » pour toujours.

La 3.136.0 a cessé de livrer onze documents et les anciens scripts de mémoire, sans ranger ceux déjà posés. Le cockpit
comptait « 9 fichiers en retard » qu'aucune mise à jour ne pouvait rattraper.
"""

from __future__ import annotations

import stat
import subprocess
import sys
from pathlib import Path

import pytest

from grimoire.cli.cmd_up import kit_refresh_plan, refresh_kit_tier
from grimoire.core import citations, kit_hashes, layout
from grimoire.data import framework_path
from grimoire.tools import project_health
from grimoire.tools.project_upgrade import archive_orphans, archive_root, find_orphans, projected_removals

RETIRED_DOC = "_grimoire/kit/framework/orchestrator-gateway.md"
RETIRED_SCRIPT = "_grimoire/kit/memory/session-save.py"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Un projet tel que le pose le kit installé, puis un document et un script d'une ancienne version."""
    root = tmp_path / "projet"
    root.mkdir()
    (root / "project-context.yaml").write_text('project:\n  name: "p"\nagents:\n  archetype: "minimal"\n', encoding="utf-8")
    refresh_kit_tier(root)
    for rel, source in ((RETIRED_DOC, "orchestrator-gateway.md"), (RETIRED_SCRIPT, "memory/session-save.py")):
        (root / rel).write_bytes((framework_path() / source).read_bytes())
    return root


def _catalogue(monkeypatch: pytest.MonkeyPatch, **extra: dict[str, str]) -> None:
    """Le catalogue du kit, plus *extra* : une empreinte de plus par fichier que l'essai a posé ou changé."""
    known = {**kit_hashes.load_catalog(), **extra}
    monkeypatch.setattr(kit_hashes, "load_catalog", lambda: known)
    monkeypatch.setattr(project_health, "load_catalog", lambda: known)
    project_health._newest_version_by_path.cache_clear()


@pytest.fixture(autouse=True)
def _fresh_versions() -> object:
    yield
    project_health._newest_version_by_path.cache_clear()


def test_the_update_puts_away_what_the_kit_no_longer_ships(project: Path) -> None:
    report = find_orphans(project)

    assert report.names == [RETIRED_DOC, RETIRED_SCRIPT]
    assert projected_removals(project) == [f"orphan:{RETIRED_DOC}", f"orphan:{RETIRED_SCRIPT}"]
    assert archive_orphans(project, report) == [RETIRED_DOC, RETIRED_SCRIPT]
    assert (archive_root(project) / "orphans" / RETIRED_DOC).is_file(), "rangé, jamais supprimé"
    assert find_orphans(project).names == []


def test_what_the_kit_still_ships_stays(project: Path) -> None:
    kit = layout.kit_dir(project)
    before = {p for p in kit.rglob("*") if p.is_file()}

    archive_orphans(project, find_orphans(project))

    assert before - {p for p in kit.rglob("*") if p.is_file()} == {project / RETIRED_DOC, project / RETIRED_SCRIPT}


def test_a_document_i_changed_stays(project: Path) -> None:
    doc = project / RETIRED_DOC
    doc.write_text(doc.read_text(encoding="utf-8") + "\nMa note.\n", encoding="utf-8")

    assert find_orphans(project).names == [RETIRED_SCRIPT]


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize("mine", [
    "_grimoire/overrides/agents/le-mien.md", "_grimoire/_memory/decisions-log.md", ".github/hooks/le-mien.sh", ".claude/settings.json",
    "CLAUDE.md", "README.md", "Makefile", "scripts/save.sh", ".vscode/tasks.json", ".cursor/rules/le-mien.mdc",
    ".husky/pre-commit", ".git/hooks/post-commit",
])
def test_a_file_of_mine_that_names_it_keeps_it_there(project: Path, mine: str) -> None:
    """Le ranger ferait un lien mort, ou casserait un script de la personne."""
    _write(project / mine, f"voir {RETIRED_DOC} et `{RETIRED_SCRIPT}`\n")

    assert find_orphans(project).names == []


@pytest.mark.parametrize("written", [
    "./{}", "$PWD/{}", '"$CLAUDE_PROJECT_DIR/{}"', "../{}", "voir {}.", "{0}\\n",
    lambda path: "..\\" + path.replace("/", "\\"),
    lambda path: '"C:\\\\projet\\\\' + path.replace("/", "\\\\") + '"',
    lambda path: path.replace("_grimoire/", "../"),
    lambda path: path.replace("_grimoire/kit", "_Grimoire/Kit"),
])
def test_it_is_recognised_however_i_write_it(project: Path, written: object) -> None:
    text = written(RETIRED_DOC) if callable(written) else str(written).format(RETIRED_DOC)
    _write(project / "_grimoire/overrides/le-mien.md", text)

    assert find_orphans(project).names == [RETIRED_SCRIPT]


@pytest.mark.parametrize("elsewhere", [
    "_archive/2026-09-14-pre-3.64.0/orphans/_grimoire/kit/agents/ancien.md", "_grimoire-output/rapport.md", "node_modules/x/index.js",
])
def test_an_archive_or_a_report_that_names_it_does_not_keep_it(project: Path, elsewhere: str) -> None:
    _write(project / elsewhere, f"voir {RETIRED_DOC}\n")

    assert RETIRED_DOC in find_orphans(project).names


def test_git_says_which_files_are_the_projects(project: Path) -> None:
    """Un dossier ignoré peut contenir des données par centaines de milliers ; les réglages d'un assistant, eux, lancent des outils."""
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    _write(project / ".gitignore", "donnees/\n.claude/\n")
    _write(project / "donnees/export.md", f"voir {RETIRED_DOC} et {RETIRED_SCRIPT}\n")
    assert find_orphans(project).names == [RETIRED_DOC, RETIRED_SCRIPT]

    _write(project / ".claude/settings.local.json", f'{{"command": "python {RETIRED_SCRIPT}"}}')
    assert find_orphans(project).names == [RETIRED_DOC]

    _write(project / "docs/neuf.md", f"voir {RETIRED_DOC}\n")
    assert find_orphans(project).names == [], "un fichier pas encore ajouté à git compte aussi"


def test_a_project_too_big_to_search_keeps_everything(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(citations, "_MAX_FILES", 1)

    assert find_orphans(project).names == []


BACKEND = "_grimoire/kit/memory/backends/backend_local.py"


@pytest.fixture
def two_scripts(project: Path) -> Path:
    _write(project / BACKEND, (framework_path() / "memory/backends/backend_local.py").read_text(encoding="utf-8"))
    return project


def test_a_script_i_use_keeps_the_ones_it_imports(two_scripts: Path) -> None:
    _write(two_scripts / "scripts/save.sh", f"python {RETIRED_SCRIPT}\n")

    assert find_orphans(two_scripts).names == [RETIRED_DOC]


def test_a_script_i_changed_keeps_the_ones_it_imports(two_scripts: Path) -> None:
    script = two_scripts / RETIRED_SCRIPT
    script.write_text(script.read_text(encoding="utf-8") + "\n# ma ligne\n", encoding="utf-8")

    assert find_orphans(two_scripts).names == [RETIRED_DOC]


def test_what_running_a_script_left_does_not_keep_it(two_scripts: Path) -> None:
    (cache := two_scripts / "_grimoire/kit/memory/__pycache__").mkdir()
    (cache / "session-save.cpython-312.pyc").write_bytes(b"\0")

    assert find_orphans(two_scripts).names == [RETIRED_DOC, BACKEND, RETIRED_SCRIPT]


@pytest.mark.skipif(sys.platform == "win32", reason="lien symbolique")
def test_a_folder_shared_with_other_projects_is_left_alone(project: Path, tmp_path: Path) -> None:
    """Ranger ce qu'il contient l'enlèverait aux autres projets."""
    shared = tmp_path / "partage"
    (project / "_grimoire/kit/framework").rename(shared)
    (project / "_grimoire/kit/framework").symlink_to(shared, target_is_directory=True)

    assert find_orphans(project).names == [RETIRED_SCRIPT]


def test_a_kit_file_that_names_it_does_not_keep_it(project: Path) -> None:
    """Un document du kit en citait un autre : tous deux sont réécrits ou rangés par la même mise à jour."""
    old = project / "_grimoire/kit/framework/agent-base.md"
    old.write_text(old.read_text(encoding="utf-8") + f"\nvoir {RETIRED_DOC}\n", encoding="utf-8")

    assert RETIRED_DOC in find_orphans(project).names


def test_a_document_the_kit_no_longer_ships_is_never_late(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    doc = project / RETIRED_DOC
    doc.write_text("la version d'avant\n", encoding="utf-8")
    entry = {"version": "3.64.0", "path": "framework/orchestrator-gateway.md"}
    _catalogue(monkeypatch, **{kit_hashes.digest_of(doc): entry, "neuf": {**entry, "version": "99.0.0"}})

    kit = project_health.kit_alignment(project)

    assert (kit["behind"], kit["upToDate"]) == (0, True)


def test_a_file_the_update_would_rewrite_is_late(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    doc = project / "_grimoire/kit/framework/agent-base.md"
    doc.write_text("la version d'avant\n", encoding="utf-8")
    entry = {"version": "3.64.0", "path": "framework/agent-base.md"}
    _catalogue(monkeypatch, **{kit_hashes.digest_of(doc): entry, "neuf": {**entry, "version": "99.0.0"}})

    kit = project_health.kit_alignment(project)

    assert kit["behindFiles"] == [str(Path("_grimoire/kit/framework/agent-base.md"))]


def test_unreadable_settings_never_hide_a_late_file(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from grimoire.core.exceptions import GrimoireConfigError

    def refuse(_root: Path) -> object:
        raise GrimoireConfigError("réglages illisibles")

    monkeypatch.setattr("grimoire.cli.cmd_up.kit_refresh_plan", refuse)
    late = [project / RETIRED_DOC]

    assert project_health._refreshed_by_up(project, late) == late


def test_the_plan_knows_a_file_inside_a_folder_it_copies_whole(project: Path) -> None:
    template = next((project / "_grimoire/kit/prompt-templates").iterdir())

    assert kit_refresh_plan(project).written_among([template, project / RETIRED_DOC], root=project) == [template]


def test_a_project_reached_as_dot_keeps_what_is_still_shipped(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Le plan résout son dossier : comparé tel quel, tout le kit passait pour abandonné."""
    monkeypatch.chdir(project)

    assert find_orphans(Path()).names == [RETIRED_DOC, RETIRED_SCRIPT]


@pytest.mark.skipif(sys.platform == "win32", reason="lien symbolique")
def test_a_project_reached_through_a_link_keeps_what_is_still_shipped(project: Path, tmp_path: Path) -> None:
    link = tmp_path / "raccourci"
    link.symlink_to(project, target_is_directory=True)

    assert find_orphans(link).names == [RETIRED_DOC, RETIRED_SCRIPT]
    assert project_health.kit_alignment(link)["behind"] == 0


# ── Les scripts des hooks git ────────────────────────────────────────────────


def test_an_update_refreshes_the_git_hook_scripts_already_there(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``grimoire hooks install`` les pose ; restés à l'ancienne version, ils passaient pour « en retard » sans remède."""
    hooks = project / "_grimoire/kit/hooks"
    script = _write(hooks / "commit-msg.sh", "#!/usr/bin/env bash\n# la version d'avant\n")
    script.chmod(0o755)
    _catalogue(monkeypatch, **{kit_hashes.digest_of(script): {"version": "3.64.0", "path": "framework/hooks/commit-msg.sh"}})

    refresh_kit_tier(project)

    assert script.read_bytes() == (framework_path() / "hooks/commit-msg.sh").read_bytes()
    assert [p.name for p in hooks.iterdir()] == ["commit-msg.sh"], "aucun script en plus"
    if sys.platform != "win32":
        assert stat.S_IMODE(script.stat().st_mode) == 0o755, "un script exécutable le reste"


def test_an_update_keeps_a_hook_script_i_changed(project: Path) -> None:
    script = _write(project / "_grimoire/kit/hooks/pre-push.sh", "#!/usr/bin/env bash\nmes-controles\n")

    refresh_kit_tier(project)

    assert "mes-controles" in script.read_text(encoding="utf-8")


@pytest.mark.skipif(sys.platform == "win32", reason="lien symbolique")
@pytest.mark.parametrize("linked", ["_grimoire/kit/hooks/pre-push.sh", "_grimoire/kit/framework/agent-base.md"])
def test_an_update_never_writes_through_a_link(project: Path, tmp_path: Path, linked: str) -> None:
    """La sauvegarde ne garde que le lien : ce qu'il désigne, hors du projet, serait perdu."""
    mine = _write(tmp_path / "a-moi", "mon texte\n")
    link = project / linked
    link.parent.mkdir(exist_ok=True)
    link.unlink(missing_ok=True)
    link.symlink_to(mine)

    refresh_kit_tier(project)

    assert link.is_symlink() and mine.read_text(encoding="utf-8") == "mon texte\n"
    assert kit_refresh_plan(project).written_among([link], root=project) == []


def test_an_update_adds_no_hook_folder(project: Path) -> None:
    assert not (project / "_grimoire/kit/hooks").exists()
