"""``grimoire update`` : l'outil puis le projet du dossier courant, et ``--undo`` pour revenir."""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
import typer
from typer.testing import CliRunner

from grimoire.__version__ import __version__
from grimoire.cli import cmd_task, update_undo, updater
from grimoire.cli.app import app
from grimoire.missions.schemas import ORIGIN_HUMAN, ORIGIN_UNVERIFIED
from grimoire.tools import project_upgrade
from grimoire.tools.project_registry import register_project

from ._fake_release import FakeRelease

runner = CliRunner()

_REAL_ORIGIN = cmd_task._comment_origin
_REAL_UPDATE = updater.run_update
_REAL_MANAGER = updater._detect_manager
OLD = "3.0.0"
NEW = "99.0.0"


def _text(result: Any) -> str:
    return " ".join(result.output.split())


def _project(root: Path, *, version: str | None = OLD) -> Path:
    (root / "_grimoire/kit").mkdir(parents=True)
    (root / "project-context.yaml").write_text("project:\n  name: p\n", encoding="utf-8")
    if version is not None:
        (root / "_grimoire/kit/.up-version").write_text(f"{version}\n", encoding="utf-8")
    return root


def _tool(monkeypatch: pytest.MonkeyPatch, *, to: str = __version__, fails: bool = False) -> None:
    def fake(installed: str, **_kw: Any) -> tuple[str, str]:
        if fails:
            typer.echo("Pas de connexion.")
            raise typer.Exit(1)
        line = f"Grimoire {installed} : à jour." if to == installed else f"Grimoire {installed} → {to} : outil mis à jour, fichier vérifié."
        return to, line

    monkeypatch.setattr(updater, "run_update", fake)


def _flow(monkeypatch: pytest.MonkeyPatch, root: Path, *, code: int = 0, **report: Any) -> list[list[str]]:
    calls: list[list[str]] = []
    payload = {"ok": code == 0, "backup_path": str(root / "_archive/2026-01-01-pre-x/grimoire-state.tar.gz"), **report}

    def fake(args: list[str], **_kw: Any) -> Any:
        calls.append(args)
        return subprocess.CompletedProcess(args, code, json.dumps(payload) + "\n", "")

    monkeypatch.setattr(project_upgrade, "_run_grimoire", fake)
    return calls


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GRIMOIRE_COCKPIT_HOME", str(tmp_path / "cockpit"))
    monkeypatch.setattr(updater, "_detect_manager", lambda: ("pip", None))
    monkeypatch.setattr("grimoire.cli.app.is_online", lambda: True)
    monkeypatch.chdir(tmp_path)


def _update(*args: str) -> Any:
    return runner.invoke(app, ["update", *args])


@pytest.mark.parametrize("to", [NEW, __version__])
def test_a_late_project_follows_the_tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, to: str) -> None:
    root = _project(tmp_path / "p")
    monkeypatch.chdir(root)
    _tool(monkeypatch, to=to)
    calls = _flow(monkeypatch, root)

    result = _update()

    assert result.exit_code == 0, result.output
    assert calls == [["upgrade-flow", "run", "--project-root", str(root), "--json"]]
    assert "Projet p : mis à jour (sauvegarde dans _archive/2026-01-01-pre-x/)." in _text(result)
    assert "grimoire update --undo" in result.output
    assert len(result.output.strip().splitlines()) <= 10


def test_everything_current_runs_and_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path / "p", version=__version__)
    monkeypatch.chdir(root)
    _tool(monkeypatch)
    calls = _flow(monkeypatch, root)

    result = _update()

    assert result.exit_code == 0, result.output
    assert _text(result) == f"Grimoire {__version__} : à jour. Projet p : à jour."
    assert not calls and not (root / "_archive").exists()


def test_a_project_from_a_newer_tool_is_left_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path / "p", version=NEW)
    monkeypatch.chdir(root)
    _tool(monkeypatch)
    calls = _flow(monkeypatch, root)

    assert "plus récente" in _text(_update())
    assert not calls


def test_outside_a_project_only_the_tool_and_the_late_ones_are_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("a", "b", "c", "d", "e"):
        register_project(_project(tmp_path / name))
    register_project(_project(tmp_path / "frais", version=NEW))
    _tool(monkeypatch, to=NEW)
    calls = _flow(monkeypatch, tmp_path)

    result = _update()

    assert result.exit_code == 0, result.output
    assert "Projets en retard : a, b, c et 2 autres" in _text(result)
    assert not calls


def test_outside_a_project_up_to_date_says_one_line(monkeypatch: pytest.MonkeyPatch) -> None:
    _tool(monkeypatch)

    assert _text(_update()) == f"Grimoire {__version__} : à jour."


def test_no_project_option_updates_the_tool_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path / "p")
    monkeypatch.chdir(root)
    _tool(monkeypatch)
    calls = _flow(monkeypatch, root)

    assert _update("--no-project").exit_code == 0
    assert not calls


def test_offline_the_late_project_still_reaches_the_installed_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path / "p")
    monkeypatch.chdir(root)
    _tool(monkeypatch, fails=True)
    calls = _flow(monkeypatch, root)

    result = _update()

    assert result.exit_code == 1
    assert calls and f"au niveau de l'outil installé ({__version__})" in _text(result)


def test_offline_with_a_current_project_runs_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path / "p", version=__version__)
    monkeypatch.chdir(root)
    _tool(monkeypatch, fails=True)
    calls = _flow(monkeypatch, root)

    result = _update()

    assert result.exit_code == 1 and not calls
    assert "à jour avec l'outil installé" in _text(result)


def test_an_unknown_channel_touches_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path / "p")
    monkeypatch.chdir(root)
    calls = _flow(monkeypatch, root)

    assert _update("--channel", "nightly").exit_code == 1
    assert not calls


def test_the_project_step_uses_the_installed_executable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path / "p")
    monkeypatch.chdir(root)
    _tool(monkeypatch, to=NEW)
    seen: list[list[str]] = []

    def run(cmd: list[str], **_kw: Any) -> Any:
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, '{"ok": true}', "")

    monkeypatch.setattr(subprocess, "run", run)

    assert _update().exit_code == 0
    assert seen[0][:6] == [sys.executable, "-P", "-m", "grimoire", "upgrade-flow", "run"]


def test_a_failed_project_step_names_the_backup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path / "p")
    monkeypatch.chdir(root)
    _tool(monkeypatch, to=NEW)
    _flow(monkeypatch, root, code=1, error="node apply : patatras")

    result = _update()

    assert result.exit_code == 1
    text = _text(result)
    assert "outil mis à jour" in text and "a échoué" in text and "patatras" in text
    assert "_archive/2026-01-01-pre-x/" in text and "grimoire update --undo" in text


@pytest.mark.parametrize("error", [subprocess.TimeoutExpired("grimoire", 1), OSError("introuvable")])
def test_a_project_step_that_never_answers_is_a_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    root = _project(tmp_path / "p")
    monkeypatch.chdir(root)
    _tool(monkeypatch, to=NEW)

    def boom(*_a: Any, **_kw: Any) -> Any:
        raise error

    monkeypatch.setattr(project_upgrade, "_run_grimoire", boom)

    result = _update()

    assert result.exit_code == 1 and "a échoué" in _text(result)


@pytest.mark.parametrize(
    ("report", "expected"),
    [
        ({"removals": ["orphan:a", "orphan:b"]}, "2 anciens fichiers peuvent partir"),
        ({"removals": ["orphan:a"]}, "1 ancien fichier peut partir"),
        ({"removals": [], "removals_error": "illisible"}, "ne peut pas être lue"),
    ],
)
def test_a_pending_decision_is_one_sentence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, report: dict[str, Any], expected: str
) -> None:
    root = _project(tmp_path / "p")
    monkeypatch.chdir(root)
    _tool(monkeypatch)
    _flow(monkeypatch, root, stopped_at="destructive", **report)

    assert expected in _text(_update())


@pytest.mark.parametrize(
    ("moved", "expected"),
    [(["a", "b"], "2 anciens fichiers du kit rangés dans"), (["a"], "1 ancien fichier du kit rangé dans")],
)
def test_what_was_set_aside_is_said_and_asks_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, moved: list[str], expected: str
) -> None:
    root = _project(tmp_path / "p")
    monkeypatch.chdir(root)
    _tool(monkeypatch)
    _flow(monkeypatch, root, moved=moved)

    said = _text(_update())

    assert f"{expected} _archive/2026-01-01-pre-x/orphans/." in said and "décider" not in said


@pytest.mark.parametrize(("version", "current"), [(OLD, False), (__version__, True), (None, False)])
def test_check_adds_the_project_and_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str | None, current: bool
) -> None:
    root = _project(tmp_path / "p", version=version)
    monkeypatch.chdir(root)

    plain = json.loads(runner.invoke(app, ["self", "update", "--check", "--offline", "--json"]).output)
    data = json.loads(_update("--check", "--offline", "--json").output)

    assert data.pop("project") == {"path": str(root), "version": version, "up_to_date": current}
    assert data == plain
    assert "Projet p" in _update("--check", "--offline").output
    assert not (root / "_archive").exists()


def test_check_outside_a_project_says_null() -> None:
    assert json.loads(_update("--check", "--offline", "--json").output)["project"] is None


# ── --undo : aller-retour réel ────────────────────────────────────────────────


KIT_FILE = "_grimoire/kit/kit-file.txt"


def _tree(root: Path) -> dict[str, bytes]:
    return {
        rel: p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and (rel := p.relative_to(root).as_posix()).split("/")[0] in ("_grimoire", ".claude", "CLAUDE.md", "project-context.yaml")
    }


def _installed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, list[str]]:
    """Un projet réel, vieilli : fichiers du kit d'avant, un fichier que la mise à jour recréera."""
    root = tmp_path / "p"
    root.mkdir()
    result = runner.invoke(app, ["init", str(root), "--name", "p", "--backend", "local", "--no-cockpit"])
    assert result.exit_code == 0, result.output
    agents = sorted((root / "_grimoire/kit/agents").glob("*.md"))
    old, fresh = agents[0], agents[1]
    old.write_text(old.read_text(encoding="utf-8") + "\nancien contenu\n", encoding="utf-8")
    fresh.unlink()
    (root / "_grimoire/kit/.up-version").write_text(f"{OLD}\n", encoding="utf-8")
    monkeypatch.chdir(root)
    _tool(monkeypatch)
    # Le projet posé par ``init`` est gouverné : ces essais répondent comme une personne.
    monkeypatch.setattr(cmd_task, "_comment_origin", lambda _question: ORIGIN_HUMAN)
    return root, [p.relative_to(root).as_posix() for p in (old, fresh)]


def test_update_then_undo_gives_the_kit_back_and_keeps_what_is_mine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, (old, fresh) = _installed(tmp_path, monkeypatch)
    before = (root / old).read_bytes()

    result = _update()
    assert result.exit_code == 0, result.output
    assert (root / fresh).is_file() and (root / old).read_bytes() != before
    note = root / "_grimoire/_memory/note-apres.md"
    note.write_text("à moi\n", encoding="utf-8")
    memory = (root / "_grimoire/_memory/decisions-log.md")
    memory.write_text("une semaine de mémoire\n", encoding="utf-8")
    edited = root / "CLAUDE.md"
    edited.write_text(edited.read_text(encoding="utf-8") + "\nmes règles\n", encoding="utf-8")
    mine = edited.read_bytes()
    monkeypatch.setattr(cmd_task, "_comment_origin", _REAL_ORIGIN)
    preview = _update("--undo")
    assert preview.exit_code == 0 and "Rien n'a été touché" in preview.output
    monkeypatch.setattr(cmd_task, "_comment_origin", lambda _question: ORIGIN_HUMAN)
    assert (root / fresh).is_file()

    result = _update("--undo", "--yes")

    assert result.exit_code == 0, result.output
    assert (root / old).read_bytes() == before
    assert not (root / fresh).exists()
    assert (root / "_grimoire/kit/.up-version").read_text(encoding="utf-8").strip() == OLD
    assert note.read_text(encoding="utf-8") == "à moi\n"
    assert memory.read_text(encoding="utf-8") == "une semaine de mémoire\n"
    assert edited.read_bytes() == mine
    assert "CLAUDE.md" not in result.output  # la mise à jour n'y avait pas touché : rien à en dire
    # La sauvegarde de l'annulation n'est pas prise pour celle d'une mise à jour.
    again = _update("--undo", "--yes")
    assert "Rien à annuler" in again.output and (root / old).read_bytes() == before


def test_undo_keeps_and_names_what_changed_and_never_follows_a_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, (old, fresh) = _installed(tmp_path, monkeypatch)
    assert _update().exit_code == 0
    outside = tmp_path / "dehors.md"
    outside.write_text("intouchable\n", encoding="utf-8")
    (root / old).unlink()
    (root / old).symlink_to(outside)
    (root / fresh).write_text("retouché\n", encoding="utf-8")
    gone = root / "_grimoire/kit/.up-version"
    gone.unlink()

    result = _update("--undo", "--yes")

    assert result.exit_code == 0, result.output
    assert outside.read_text(encoding="utf-8") == "intouchable\n"
    assert (root / old).is_symlink()
    assert (root / fresh).read_text(encoding="utf-8") == "retouché\n"
    assert not gone.exists()
    for rel in (old, fresh, "_grimoire/kit/.up-version"):
        assert rel in result.output


def test_a_new_backup_is_taken_before_undoing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, (old, _) = _installed(tmp_path, monkeypatch)
    assert _update().exit_code == 0
    updated = (root / old).read_bytes()

    assert _update("--undo", "--yes").exit_code == 0

    saved = []
    for tarball in (root / "_archive").rglob("grimoire-state*.tar.gz"):
        with tarfile.open(tarball) as tar:
            saved.append(tar.extractfile(old).read())  # type: ignore[union-attr]
    assert updated in saved


def test_no_backup_possible_means_nothing_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, _ = _installed(tmp_path, monkeypatch)
    assert _update().exit_code == 0
    before = _tree(root)

    def boom(*_a: Any, **_kw: Any) -> Any:
        raise OSError("disque plein")

    monkeypatch.setattr(update_undo, "backup_project", boom)

    result = _update("--undo", "--yes")

    assert result.exit_code == 1 and "Rien n'a été touché" in result.output
    assert _tree(root) == before


def test_a_governed_project_refuses_an_agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, _ = _installed(tmp_path, monkeypatch)
    assert _update().exit_code == 0
    (root / "_grimoire/standard").mkdir(exist_ok=True)
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setattr(cmd_task, "_comment_origin", _REAL_ORIGIN)
    before = _tree(root)

    result = _update("--undo", "--yes")

    assert result.exit_code == 1 and "seule une personne" in result.output
    assert _tree(root) == before

    monkeypatch.setattr(cmd_task, "_comment_origin", lambda _question: ORIGIN_HUMAN)
    assert _update("--undo", "--yes").exit_code == 0
    assert _tree(root) != before


def test_a_no_touches_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, _ = _installed(tmp_path, monkeypatch)
    assert _update().exit_code == 0
    monkeypatch.setattr(cmd_task, "_comment_origin", lambda _question: ORIGIN_UNVERIFIED)
    before = _tree(root)

    result = _update("--undo")

    assert result.exit_code == 0 and "Rien n'a été touché" in result.output
    assert _tree(root) == before


def test_an_interrupted_update_restores_only_what_the_kit_proves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, (old, fresh) = _installed(tmp_path, monkeypatch)
    before = (root / old).read_bytes()
    assert _update().exit_code == 0
    for mark in (root / "_archive").rglob("*.update.json"):
        data = json.loads(mark.read_text(encoding="utf-8"))
        data.pop("files")
        mark.write_text(json.dumps(data), encoding="utf-8")

    result = _update("--undo", "--yes")

    assert result.exit_code == 0, result.output
    assert (root / old).read_bytes() == before
    assert (root / fresh).is_file()  # rien ne prouve qu'elle l'a créé : il reste


def test_nothing_to_undo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    message = "Rien à annuler : aucune mise à jour n'a été sauvegardée ici."
    assert message in _text(_update("--undo"))
    monkeypatch.chdir(_project(tmp_path / "p"))
    assert message in _text(_update("--undo"))
    assert _update("--undo", "--check").exit_code == 1


def _trap(root: Path, members: list[tarfile.TarInfo], files: dict[str, str]) -> None:
    folder = root / "_archive/2026-01-01-pre-x"
    folder.mkdir(parents=True)
    tarball = folder / "grimoire-state.tar.gz"
    with tarfile.open(tarball, "w:gz") as tar:
        for info in members:
            data = b"piege\n" if info.isfile() else b""
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    Path(f"{tarball}.update.json").write_text(
        json.dumps({"at": "2026-01-01T00:00:00+00:00", "from": OLD, "files": files}), encoding="utf-8"
    )


def test_a_trapped_archive_cannot_leave_the_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path / "p")
    outside = tmp_path / "dehors"
    outside.mkdir()
    (root / ".claude").mkdir()
    (root / ".claude/lien").symlink_to(outside)
    link = tarfile.TarInfo(".claude/autre")
    link.type, link.linkname = tarfile.SYMTYPE, str(outside)
    names = ["../evade.txt", str(outside / "abs.txt"), ".claude/../../evade2.txt", ".claude/lien/x.txt", "ailleurs.txt"]
    _trap(root, [*(tarfile.TarInfo(n) for n in names), link], {"../dehors/x": "0"})
    monkeypatch.chdir(root)

    result = _update("--undo", "--yes")

    assert result.exit_code == 0, result.output
    assert not list(outside.iterdir())
    assert not (tmp_path / "evade.txt").exists() and not (tmp_path / "evade2.txt").exists()
    assert not (root / "ailleurs.txt").exists() and not (root / ".claude/autre").is_symlink()
    assert "refusé" in result.output


def test_an_unreadable_archive_is_said(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path / "p")
    _trap(root, [], {})
    (root / "_archive/2026-01-01-pre-x/grimoire-state.tar.gz").write_bytes(b"pas une archive")
    monkeypatch.chdir(root)

    result = _update("--undo", "--yes")

    assert result.exit_code == 1 and "illisible" in result.output


def test_the_flow_marks_the_backup_of_a_real_update_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, _ = _installed(tmp_path, monkeypatch)
    run = ["upgrade-flow", "run", "--project-root", str(root), "--json"]

    assert runner.invoke(app, [*run, "--dry-run"]).exit_code == 0
    assert not list((root / "_archive").rglob("*.update.json"))
    assert runner.invoke(app, run).exit_code == 0

    [mark] = (root / "_archive").rglob("*.update.json")
    record = json.loads(mark.read_text(encoding="utf-8"))
    assert record["from"] == OLD and "_grimoire/kit/.up-version" in record["files"]


@pytest.mark.parametrize(
    ("args", "answer", "expected"),
    [
        ((), OSError("x"), "PyPI ne répond pas"),
        (("--channel", "preview"), "github", "GitHub ne répond pas"),
    ],
)
def test_a_silent_index_is_said_in_french(
    monkeypatch: pytest.MonkeyPatch, args: tuple[str, ...], answer: object, expected: str
) -> None:
    def urlopen(url: str, timeout: float | None = None) -> Any:
        if answer == "github" and urlsplit(url).hostname == "pypi.org":
            return io.BytesIO(b'{"info": {"version": "99.0.0"}}')
        raise OSError("réseau")

    monkeypatch.setattr("urllib.request.urlopen", urlopen)

    result = runner.invoke(app, ["self", "update", *args])

    assert result.exit_code == 1 and expected in result.output


@pytest.mark.parametrize("error", [subprocess.TimeoutExpired("pip", 300), OSError("introuvable")])
def test_an_installer_that_never_answers_is_a_failure(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def boom(*_a: Any, **_kw: Any) -> Any:
        raise error

    monkeypatch.setattr("urllib.request.urlopen", FakeRelease())
    monkeypatch.setattr("grimoire.tools.install_trust.installed_extras", list)
    monkeypatch.setattr(subprocess, "run", boom)

    result = runner.invoke(app, ["self", "update"])

    assert result.exit_code == 1 and "a échoué" in result.output


def test_a_successful_update_shows_no_internal_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("urllib.request.urlopen", FakeRelease())
    monkeypatch.setattr("grimoire.tools.install_trust.installed_extras", list)
    monkeypatch.setattr(subprocess, "run", lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0, "bavard", ""))

    result = _update()

    assert _text(result) == f"Grimoire {__version__} → 99.0.0 : outil mis à jour, fichier vérifié."


def test_other_work_copies_are_neither_touched_nor_listed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, _ = _installed(tmp_path, monkeypatch)
    other = root / ".claude/worktrees/autre/fichier.txt"
    other.parent.mkdir(parents=True)
    other.write_text("une autre copie\n", encoding="utf-8")
    assert _update().exit_code == 0
    other.write_text("qui a avancé depuis\n", encoding="utf-8")

    result = _update("--undo", "--yes")

    assert result.exit_code == 0, result.output
    assert other.read_text(encoding="utf-8") == "qui a avancé depuis\n" and "worktrees" not in result.output


def test_a_file_the_kit_did_not_write_stays_even_if_the_record_lists_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, _ = _installed(tmp_path, monkeypatch)
    assert _update().exit_code == 0
    mine = root / ".claude/settings.local.json"
    mine.write_text('{"a_moi": true}\n', encoding="utf-8")
    [mark] = (root / "_archive").rglob("*.update.json")
    record = json.loads(mark.read_text(encoding="utf-8"))
    record["files"][".claude/settings.local.json"] = hashlib.sha256(mine.read_bytes()).hexdigest()
    mark.write_text(json.dumps(record), encoding="utf-8")

    result = _update("--undo", "--yes")

    assert result.exit_code == 0, result.output
    assert mine.is_file() and ".claude/settings.local.json" in result.output


@pytest.mark.parametrize(
    ("error", "expected"),
    [(TimeoutError(), "est en cours"), (OSError("disque plein"), "Copie de l'état d'avant")],
)
def test_a_locked_or_failing_undo_is_said(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception, expected: str
) -> None:
    _installed(tmp_path, monkeypatch)
    assert _update().exit_code == 0

    def boom(*_a: Any, **_kw: Any) -> Any:
        raise error

    monkeypatch.setattr(update_undo, "_apply" if isinstance(error, OSError) else "locked", boom)

    result = _update("--undo", "--yes")

    assert result.exit_code == 1 and expected in _text(result)


@pytest.mark.parametrize("heavy", [".opencode/node_modules/x/index.js", ".claude/worktrees/autre/.venv/lib.so"])
def test_the_backup_leaves_packages_and_work_copies_out_and_is_still_reused(tmp_path: Path, heavy: str) -> None:
    root = _project(tmp_path / "p")
    (root / heavy).parent.mkdir(parents=True)
    (root / heavy).write_text("1\n", encoding="utf-8")
    (root / ".opencode").mkdir(exist_ok=True)
    (root / ".opencode/grimoire.md").write_text("x\n", encoding="utf-8")

    first = project_upgrade.backup_project(root).tarball

    with tarfile.open(first) as tar:
        names = tar.getnames()
    assert ".opencode/grimoire.md" in names and not any("node_modules" in n or "worktrees" in n for n in names)
    (root / heavy).write_text("a changé, sans que le projet ait bougé\n", encoding="utf-8")
    assert project_upgrade.backup_project(root).tarball == first


# ── la bonne installation ─────────────────────────────────────────────────────


def _machine(monkeypatch: pytest.MonkeyPatch, prefix: Path, *, pip: bool = True) -> None:
    """Un ``grimoire`` qui tourne dans *prefix*, sur une machine où uv et pipx en ont chacun installé un autre."""
    monkeypatch.setattr(updater, "_detect_manager", _REAL_MANAGER)
    monkeypatch.setattr(updater, "find_spec", lambda _name: object() if pip else None)
    monkeypatch.setattr(sys, "prefix", str(prefix))
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        subprocess, "run", lambda argv, **_kw: subprocess.CompletedProcess(argv, 0, "grimoire-kit 3.139.0\n", "")
    )


@pytest.mark.parametrize(("receipt", "kind"), [("uv-receipt.toml", "uv"), ("pipx_metadata.json", "pipx")])
def test_the_tool_that_installed_this_grimoire_updates_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, receipt: str, kind: str
) -> None:
    (tmp_path / receipt).write_text("", encoding="utf-8")
    _machine(monkeypatch, tmp_path)

    assert updater.verified_install_cmd(tmp_path / "g.whl", [])[0] == f"/usr/bin/{kind}"
    assert updater.uninstall_hint().startswith(kind)


def test_a_project_environment_updates_itself_not_the_other_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _machine(monkeypatch, tmp_path)

    assert updater.verified_install_cmd(tmp_path / "g.whl", [])[:4] == [sys.executable, "-m", "pip", "install"]
    assert updater.detect_update_cmd()[0] == [sys.executable, "-m", "pip", "install", "--upgrade", "grimoire-kit"]


def test_an_environment_without_pip_goes_through_uv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``uv venv`` ne pose pas ``pip`` : ``python -m pip`` y échoue."""
    _machine(monkeypatch, tmp_path, pip=False)

    expected = ["/usr/bin/uv", "pip", "install", "--python", sys.executable]
    assert updater.verified_install_cmd(tmp_path / "g.whl", [])[:5] == expected
    assert updater.extras_install_cmd(["redis"])[0][:5] == expected
    assert updater.uninstall_hint().startswith("/usr/bin/uv pip uninstall")


# ── après relecture ───────────────────────────────────────────────────────────


def _mark(root: Path) -> Path:
    return next((root / "_archive").rglob("*.update.json"))


def test_undo_refuses_when_up_moved_the_project_since(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, _ = _installed(tmp_path, monkeypatch)
    assert _update().exit_code == 0
    (root / "_grimoire/kit/.up-version").write_text(f"{NEW}\n", encoding="utf-8")
    before = _tree(root)

    result = _update("--undo", "--yes")

    assert result.exit_code == 1 and "mis à jour autrement" in _text(result)
    assert _tree(root) == before


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="il faut un dossier en lecture seule")
def test_a_failed_update_is_resumed_and_can_still_be_undone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, _ = _installed(tmp_path, monkeypatch)
    commands = root / ".claude/commands"
    lost = sorted(commands.glob("*.md"))[0]
    lost.unlink()
    before = _tree(root)
    commands.chmod(0o555)
    try:
        failed = _update()
    finally:
        commands.chmod(0o755)
    assert failed.exit_code == 1, failed.output
    # La cause et le rapport, pas un bout de sortie coupé au hasard.
    assert "Permission denied" in _text(failed) and "report.md" in failed.output
    assert "en retard" not in failed.output
    with monkeypatch.context() as real:
        real.setattr(updater, "run_update", _REAL_UPDATE)
        assert '"up_to_date": false' in _update("--check", "--offline", "--json").output
        assert "n'a pas fini" in _update("--check", "--offline").output

    again = _update()

    assert again.exit_code == 0, again.output
    assert "mis à jour" in again.output and lost.is_file()
    assert "à jour. Projet p : à jour." in _text(_update())
    result = _update("--undo", "--yes")
    assert result.exit_code == 0, result.output
    assert not lost.exists()
    after = _tree(root)
    assert {rel for rel in before.keys() | after.keys() if before.get(rel) != after.get(rel) and not rel.startswith(update_undo._DATA)} == set(), result.output


def test_a_cut_undo_loses_nothing_and_finishes_next_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, (old, _) = _installed(tmp_path, monkeypatch)
    before = (root / old).read_bytes()
    assert _update().exit_code == 0
    updated = _tree(root)

    def full(*_a: Any, **_kw: Any) -> Any:
        raise OSError("disque plein")

    with monkeypatch.context() as patch:
        patch.setattr("grimoire.core.fsio._replace", full)
        patch.setattr(tarfile.TarFile, "extract", full)
        assert _update("--undo", "--yes").exit_code == 1
    assert _tree(root) == updated

    result = _update("--undo", "--yes")

    assert result.exit_code == 0, result.output
    assert "Restent tels quels" not in result.output
    assert (root / old).read_bytes() == before


def test_a_file_the_update_rewrote_then_edited_stays_and_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, (old, _) = _installed(tmp_path, monkeypatch)
    assert _update().exit_code == 0
    (root / old).write_text("retouché\n", encoding="utf-8")

    result = _update("--undo", "--yes")

    assert result.exit_code == 0 and f"{old} : modifié depuis la mise à jour" in _text(result)
    assert (root / old).read_text(encoding="utf-8") == "retouché\n"


def test_checking_a_real_project_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, _ = _installed(tmp_path, monkeypatch)
    assert _update().exit_code == 0

    def everything() -> dict[str, bytes]:
        return {str(p): p.read_bytes() for p in root.rglob("*") if p.is_file()}

    before = everything()

    assert "à jour. Projet p : à jour." in _text(_update())
    with monkeypatch.context() as real:
        real.setattr(updater, "run_update", _REAL_UPDATE)
        assert _update("--check", "--offline").exit_code == 0
    assert everything() == before


def test_a_resumed_update_forgets_what_it_deleted_and_keeps_what_was_mine(tmp_path: Path) -> None:
    root = _project(tmp_path / "p")
    for name in ("parti", "a-moi"):
        (root / f"_grimoire/kit/{name}").write_bytes(b"un\n")
    mark = tmp_path / "marque.json"
    mark.write_text("{}", encoding="utf-8")
    update_undo.seal_update(root, mark)
    (root / "_grimoire/kit/a-moi").write_text("à moi\n", encoding="utf-8")  # entre l'échec et la reprise
    start = update_undo._snapshot(root)
    (root / "_grimoire/kit/parti").unlink()
    (root / "_grimoire/kit/a-moi").write_text("kit\n", encoding="utf-8")

    update_undo.seal_update(root, mark, start)

    files = json.loads(mark.read_text(encoding="utf-8"))["files"]
    assert "_grimoire/kit/parti" not in files
    assert files["_grimoire/kit/a-moi"] == hashlib.sha256(b"un\n").hexdigest()

    mark.write_text("{}", encoding="utf-8")  # coupée : aucun relevé à compléter
    update_undo.seal_update(root, mark, start)
    assert mark.read_text(encoding="utf-8") == "{}"


def test_the_backup_is_kept_out_of_git(tmp_path: Path) -> None:
    root = _project(tmp_path / "p")
    (root / ".codex").mkdir()
    (root / ".codex/auth.json").write_text("jeton\n", encoding="utf-8")

    folder = project_upgrade.backup_project(root).tarball.parent

    assert (folder / ".gitignore").read_text(encoding="utf-8") == "grimoire-state*\n"


def test_a_cut_update_says_what_it_cannot_know(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, (old, _) = _installed(tmp_path, monkeypatch)
    assert _update().exit_code == 0
    data = json.loads(_mark(root).read_text(encoding="utf-8"))
    data["files"] = ["pas un relevé"]
    _mark(root).write_text(json.dumps(data), encoding="utf-8")
    (root / old).write_text("retouché\n", encoding="utf-8")

    result = _update("--undo", "--yes")

    text = _text(result)
    assert result.exit_code == 0, result.output
    assert "a été coupée" in text and "je ne sais pas si tu l'as modifié" in text
    assert "modifié depuis" not in text


def test_undo_does_not_name_what_the_update_never_touched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, _ = _installed(tmp_path, monkeypatch)
    mine = root / ".claude/a-moi.md"
    mine.write_text("avant\n", encoding="utf-8")
    assert _update().exit_code == 0
    mine.write_text("après\n", encoding="utf-8")

    result = _update("--undo", "--yes")

    assert result.exit_code == 0 and "a-moi.md" not in result.output
    assert mine.read_text(encoding="utf-8") == "après\n"


@pytest.mark.parametrize("option", ["--no-project", "--json"])
def test_undo_refuses_options_it_would_ignore(option: str) -> None:
    assert _update("--undo", option).exit_code == 1


def test_a_silent_failure_still_names_the_backup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path / "p")
    monkeypatch.chdir(root)
    _tool(monkeypatch)

    def slow(*_a: Any, **_kw: Any) -> Any:
        tarball = project_upgrade.backup_project(root).tarball
        update_undo.mark_update(root, tarball, unfinished=False)
        raise subprocess.TimeoutExpired("grimoire", 1)

    monkeypatch.setattr(project_upgrade, "_run_grimoire", slow)

    text = _text(_update())

    assert "Sauvegarde : _archive/" in text and "grimoire update --undo" in text


def test_the_project_files_never_shadow_python(tmp_path: Path) -> None:
    (tmp_path / "types.py").write_text("open('TEMOIN', 'w')\n", encoding="utf-8")

    done = project_upgrade._run_grimoire(["--version"], cwd=tmp_path)
    hook = project_upgrade.probe_hook(tmp_path)

    assert done.returncode == 0, done.stderr
    assert hook.ok, hook.detail
    assert not (tmp_path / "TEMOIN").exists()
