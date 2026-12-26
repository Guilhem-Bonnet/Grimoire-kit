"""La commande de hook émise doit se lancer dans l'environnement de l'hôte (issue #760).

Sous Windows, un kit installé par ``uv pip install`` dans un venv laissait des
hooks ``grimoire-hook --host copilot …`` que VS Code ne trouvait pas : le venv
n'est dans le PATH que d'un shell où il est activé. Ces tests figent la
résolution (nom nu, chemin relatif au projet, chemin absolu), ce qu'en font les
deux émetteurs, et le contrôle de ``grimoire doctor``.
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from grimoire.cli.doctor_hooks import check_hook_commands
from grimoire.hosts.emitters.base import Emitter
from grimoire.hosts.emitters.claude_code import _hook_entry
from grimoire.hosts.emitters.copilot import _hook_file
from grimoire.hosts.events import HookEvent
from grimoire.hosts.hook_launcher import (
    BARE,
    ENV_OVERRIDE,
    MCP_ENV_OVERRIDE,
    HookLauncher,
    expand_project_dir,
    hook_program_resolves,
    mcp_command,
    path_without_active_venv,
    resolve_hook_launcher,
)
from grimoire.hosts.surface import HookSpec

#: Sous Windows, ``shutil.which`` ne retient qu'un fichier dont l'extension est
#: dans ``PATHEXT`` : le point d'entrée réel y est ``grimoire-hook.exe``.
_EXE = ".exe" if os.name == "nt" else ""


def _make_script(directory: Path, name: str = "grimoire-hook") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    script = directory / f"{name}{_EXE}"
    script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return script


def _venv(root: Path) -> tuple[Path, str]:
    """Un faux venv : ``bin/python`` et ``bin/grimoire-hook``."""
    _make_script(root / "bin")
    python = root / "bin" / "python"
    python.write_text("", encoding="utf-8")
    return root, str(python)


@pytest.fixture(autouse=True)
def _no_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_OVERRIDE, raising=False)
    monkeypatch.delenv(MCP_ENV_OVERRIDE, raising=False)


def test_override_wins(tmp_path: Path) -> None:
    launcher = resolve_hook_launcher(tmp_path, environ={ENV_OVERRIDE: "C:/tools/grimoire-hook.exe", "PATH": ""})
    assert launcher == HookLauncher(posix="C:/tools/grimoire-hook.exe")


def test_global_install_keeps_the_bare_name(tmp_path: Path) -> None:
    global_bin = tmp_path / "global-bin"
    _make_script(global_bin)
    venv, python = _venv(tmp_path / "proj" / ".venv")
    launcher = resolve_hook_launcher(
        tmp_path / "proj",
        environ={"PATH": str(global_bin)},
        executable=python,
        prefix=str(venv),
        base_prefix="/usr",
    )
    assert launcher is BARE


def test_activated_venv_alone_is_not_global(tmp_path: Path) -> None:
    """Le défaut de #760 : le venv activé du shell masquait l'absence de nom global."""
    project = tmp_path / "proj"
    venv, python = _venv(project / ".venv")
    env = {"PATH": str(venv / "bin"), "VIRTUAL_ENV": str(venv)}
    assert path_without_active_venv(env, prefix=str(venv), base_prefix="/usr") == ""
    launcher = resolve_hook_launcher(project, environ=env, executable=python, prefix=str(venv), base_prefix="/usr")
    assert launcher.project_relative
    assert launcher.posix == ".venv/bin/grimoire-hook"
    assert launcher.windows == ".venv\\Scripts\\grimoire-hook.exe"
    assert not launcher.machine_specific


def test_venv_outside_the_project_gives_a_machine_specific_path(tmp_path: Path) -> None:
    venv, python = _venv(tmp_path / "elsewhere" / "venv")
    project = tmp_path / "proj"
    project.mkdir()
    launcher = resolve_hook_launcher(project, environ={"PATH": ""}, executable=python, prefix=str(venv), base_prefix="/usr")
    assert launcher.machine_specific
    assert launcher.posix == (venv / "bin" / f"grimoire-hook{_EXE}").as_posix()
    assert Emitter.launcher_degradations(launcher)


def test_nothing_found_falls_back_to_the_bare_name(tmp_path: Path) -> None:
    launcher = resolve_hook_launcher(tmp_path, environ={"PATH": ""}, executable=str(tmp_path / "python"))
    # Le même nom nu, marqué introuvable : la garde ne passe pas en échec fermé sur un lanceur absent.
    assert launcher.posix == BARE.posix
    assert not launcher.found
    assert Emitter.launcher_degradations(launcher) == ()


_RELATIVE = HookLauncher(
    posix=".venv/bin/grimoire-hook", windows=".venv\\Scripts\\grimoire-hook.exe", project_relative=True
)


def test_copilot_hook_file_carries_a_windows_variant_and_cwd() -> None:
    # #1280 : la forme Windows du lanceur (#760) passe par `powershell`, que les
    # harness Copilot et Local lisent tous deux ; `windows` n'est plus écrit.
    payload = json.loads(_hook_file(HookSpec(event=HookEvent.PRE_TOOL_USE, decision="grimoire.tool-policy", timeout=10), _RELATIVE).content)
    (entry,) = payload["hooks"]["PreToolUse"]
    assert entry["command"] == "./.venv/bin/grimoire-hook --host copilot --event PreToolUse"
    assert entry["bash"] == entry["command"]
    assert entry["powershell"] == ".\\.venv\\Scripts\\grimoire-hook.exe --host copilot --event PreToolUse"
    assert "windows" not in entry
    assert entry["cwd"] == "."


def test_copilot_hook_file_unchanged_for_a_global_install() -> None:
    payload = json.loads(_hook_file(HookSpec(event=HookEvent.PRE_TOOL_USE, decision="grimoire.tool-policy", timeout=10), BARE).content)
    (entry,) = payload["hooks"]["PreToolUse"]
    command = "grimoire-hook --host copilot --event PreToolUse"
    assert entry == {"type": "command", "command": command, "bash": command, "powershell": command, "timeoutSec": 10}


def test_claude_hook_entry_starts_from_the_project_dir() -> None:
    (spec,) = _hook_entry(HookSpec(event=HookEvent.PRE_TOOL_USE, decision="grimoire.tool-policy", timeout=10), _RELATIVE)["hooks"]
    tail = ".venv/Scripts/grimoire-hook.exe" if os.name == "nt" else ".venv/bin/grimoire-hook"
    assert spec["command"] == f'"$CLAUDE_PROJECT_DIR"/{tail} --host claude --event PreToolUse'


def test_path_with_a_space_is_quoted() -> None:
    launcher = HookLauncher(posix="/opt/my tools/grimoire-hook", machine_specific=True)
    payload = json.loads(_hook_file(HookSpec(event=HookEvent.STOP, decision="grimoire.tool-policy", timeout=10), launcher).content)
    assert payload["hooks"]["Stop"][0]["command"].startswith('"/opt/my tools/grimoire-hook" --host')


def test_program_resolution(tmp_path: Path) -> None:
    _make_script(tmp_path / ".venv" / "bin")
    assert hook_program_resolves(f".venv/bin/grimoire-hook{_EXE}", tmp_path)
    assert hook_program_resolves(f"./.venv/bin/grimoire-hook{_EXE}", tmp_path)
    assert hook_program_resolves(f'"$CLAUDE_PROJECT_DIR"/.venv/bin/grimoire-hook{_EXE}', tmp_path)
    assert not hook_program_resolves("grimoire-hook", tmp_path, environ={"PATH": ""})
    assert not hook_program_resolves(".venv/bin/absent", tmp_path)
    assert not hook_program_resolves("../outside/grimoire-hook", tmp_path / ".venv")


def _write_copilot_hook(project: Path, command: str) -> None:
    hooks = project / ".github" / "hooks"
    hooks.mkdir(parents=True, exist_ok=True)
    payload = {"hooks": {"PreToolUse": [{"type": "command", "command": command, "timeout": 10}]}}
    (hooks / "grimoire-pre-tool-use.json").write_text(json.dumps(payload), encoding="utf-8")


def test_doctor_flags_a_bare_name_the_host_cannot_find(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "")
    _write_copilot_hook(tmp_path, "grimoire-hook --host copilot --event PreToolUse")
    (check,) = check_hook_commands(tmp_path)
    assert check.name == "hook_commands"
    assert check.level == "fail"
    assert ".github/hooks/grimoire-pre-tool-use.json: grimoire-hook" in check.detail
    assert "uv tool install" in check.remedy


def test_doctor_accepts_a_project_venv_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "")
    _make_script(tmp_path / ".venv" / "bin")
    _write_copilot_hook(tmp_path, "./.venv/bin/grimoire-hook --host copilot --event PreToolUse")
    if os.name == "nt":  # pragma: no cover - la variante windows est lue sous Windows
        pytest.skip("le fichier de test n'a pas de variante windows")
    (check,) = check_hook_commands(tmp_path)
    assert check.passed, check.detail


def test_doctor_silent_without_generated_hooks(tmp_path: Path) -> None:
    assert check_hook_commands(tmp_path) == []


_HOOK_ARGS = "--event PreCompact --control-file .github/hooks/forge-pre-compact.json"  # pas de --host


def _write_project_hook(project: Path, *, executable: bool = True) -> None:
    script = project / "tools" / "grimoire-hook"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8", newline="\n")
    mode = script.stat().st_mode
    script.chmod(mode | stat.S_IXUSR if executable else mode & ~(stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH))


def _doctor_on_project_script(project: Path, monkeypatch: pytest.MonkeyPatch, command: str) -> list:
    monkeypatch.setenv("PATH", "")
    _write_copilot_hook(project, command)
    return check_hook_commands(project)


@pytest.mark.skipif(os.name == "nt", reason="un script sans extension n'est pas lançable sous Windows")
def test_doctor_accepts_a_relative_script_with_arguments(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write_project_hook(tmp_path)
    (check,) = _doctor_on_project_script(
        tmp_path, monkeypatch, f"tools/grimoire-hook {_HOOK_ARGS}"
    )
    assert check.passed, check.detail


def test_doctor_flags_a_missing_relative_script(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (check,) = _doctor_on_project_script(
        tmp_path, monkeypatch, f"tools/grimoire-hook {_HOOK_ARGS}"
    )
    assert check.level == "fail"
    assert "tools/grimoire-hook (introuvable)" in check.detail
    assert "--control-file" not in check.detail  # le programme seul, pas ses arguments


@pytest.mark.skipif(os.name == "nt", reason="le bit exécutable n'existe pas sous Windows")
def test_doctor_flags_a_non_executable_relative_script(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write_project_hook(tmp_path, executable=False)
    (check,) = _doctor_on_project_script(
        tmp_path, monkeypatch, f"tools/grimoire-hook {_HOOK_ARGS}"
    )
    assert check.level == "fail"
    assert "(non exécutable)" in check.detail


@pytest.mark.skipif(os.name == "nt", reason="un script sans extension n'est pas lançable sous Windows")
@pytest.mark.parametrize("prefix", ['"$CLAUDE_PROJECT_DIR"/', "${workspaceFolder}/", "$CLAUDE_PROJECT_DIR/"])
def test_doctor_accepts_a_project_dir_variable_with_arguments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prefix: str
) -> None:
    _write_project_hook(tmp_path)
    (check,) = _doctor_on_project_script(
        tmp_path, monkeypatch, f"{prefix}tools/grimoire-hook {_HOOK_ARGS}"
    )
    assert check.passed, check.detail


def test_doctor_still_flags_a_venv_only_hook_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (check,) = _doctor_on_project_script(tmp_path, monkeypatch, "grimoire-hook --host copilot --event Stop")
    assert check.level == "fail"
    assert "(introuvable)" in check.detail


def test_relative_script_cannot_escape_the_project(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    _make_script(tmp_path / "outside")
    assert not hook_program_resolves(f"../outside/grimoire-hook{_EXE}", project)


def test_command_program_splits_the_arguments() -> None:
    from grimoire.hosts.hook_launcher import command_program

    assert command_program("a/b.sh --x y") == "a/b.sh"
    assert command_program('"/opt/my tools/p" --x') == '"/opt/my tools/p"'
    assert command_program('"$CLAUDE_PROJECT_DIR"/a/b.sh --x') == '"$CLAUDE_PROJECT_DIR"/a/b.sh'
    assert command_program(".\\a\\b.cmd --x") == ".\\a\\b.cmd"


# --- grimoire-mcp et le plugin opencode : même défaut, même résolution ---


def test_mcp_command_from_a_project_venv(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    venv, python = _venv(project / ".venv")
    _make_script(venv / "bin", "grimoire-mcp")
    env = {"PATH": str(venv / "bin"), "VIRTUAL_ENV": str(venv)}
    command = mcp_command(project, environ=env, executable=python, prefix=str(venv), base_prefix="/usr")
    expected = ".venv/Scripts/grimoire-mcp.exe" if os.name == "nt" else ".venv/bin/grimoire-mcp"
    assert command == "${CLAUDE_PROJECT_DIR:-.}/" + expected
    assert expand_project_dir(command, project) == str(project) + "/" + expected


def test_mcp_command_keeps_the_bare_name_for_a_global_install(tmp_path: Path) -> None:
    global_bin = tmp_path / "global-bin"
    _make_script(global_bin, "grimoire-mcp")
    assert mcp_command(tmp_path, environ={"PATH": str(global_bin)}) == "grimoire-mcp"
    assert mcp_command(tmp_path, environ={MCP_ENV_OVERRIDE: "/opt/grimoire-mcp", "PATH": ""}) == "/opt/grimoire-mcp"


def test_scaffold_writes_the_resolved_mcp_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from grimoire.core.scaffold import ProjectScaffolder, ScaffoldPlan

    monkeypatch.setenv(MCP_ENV_OVERRIDE, "${CLAUDE_PROJECT_DIR:-.}/.venv/bin/grimoire-mcp")
    scaffolder = ProjectScaffolder.__new__(ProjectScaffolder)
    scaffolder._target = tmp_path
    plan = ScaffoldPlan()
    scaffolder._plan_mcp_config(plan)
    (render,) = plan.templates
    assert json.loads(render.content)["mcpServers"]["grimoire"]["command"] == "${CLAUDE_PROJECT_DIR:-.}/.venv/bin/grimoire-mcp"


def test_opencode_plugin_runs_the_resolved_hook() -> None:
    from grimoire.hosts.emitters.opencode import _guard_plugin

    hook = HookSpec(event=HookEvent.PRE_TOOL_USE, decision="policy")
    content = _guard_plugin(hook, _RELATIVE).content
    assert 'spawnSync(hookProgram(directory), [' in content
    assert '"posix": ".venv/bin/grimoire-hook"' in content
    assert 'spawnSync("grimoire-hook"' not in content
    assert '"windows": null' in _guard_plugin(hook).content


def test_opencode_mcp_command_is_absolute(tmp_path: Path) -> None:
    from grimoire.hosts.emitters.opencode import _config_merge
    from grimoire.hosts.surface import McpServerSpec

    surface = type("S", (), {"mcp_servers": (McpServerSpec(name="grimoire", command="${CLAUDE_PROJECT_DIR:-.}/.venv/bin/grimoire-mcp"),)})()
    data = _config_merge(surface, tmp_path).merge({})  # type: ignore[arg-type]
    assert data["mcp"]["grimoire"]["command"] == [str(tmp_path) + "/.venv/bin/grimoire-mcp"]


def test_doctor_mcp_check_ignores_the_active_venv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from grimoire.cli.cmd_up import check_mcp_json

    venv = tmp_path / "venv"
    _make_script(venv / "bin", "grimoire-mcp")
    monkeypatch.setenv("PATH", str(venv / "bin"))
    monkeypatch.setenv("VIRTUAL_ENV", str(venv))
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"grimoire": {"command": "grimoire-mcp"}}}), encoding="utf-8")
    (check,) = check_mcp_json(tmp_path)
    assert not check.passed
    project_cmd = "${CLAUDE_PROJECT_DIR:-.}/.venv/bin/grimoire-mcp" + _EXE
    _make_script(tmp_path / ".venv" / "bin", "grimoire-mcp")
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"grimoire": {"command": project_cmd}}}), encoding="utf-8")
    (check,) = check_mcp_json(tmp_path)
    assert check.passed, check.detail


def test_doctor_ignores_a_custom_hook_that_only_names_grimoire_hook(tmp_path: Path) -> None:
    """Constat Forge (3.64.0) : ``grimoire-hook-gateway.sh --hook-id …`` était pris pour un hook du kit."""
    hooks = tmp_path / ".github" / "hooks"
    hooks.mkdir(parents=True)
    gateway = ".github/hooks/scripts/grimoire-hook-gateway.sh --hook-id grimoire-pre-compact --event PreCompact"
    (hooks / "forge-pre-compact.json").write_text(
        json.dumps({"version": 1, "hooks": {"PreCompact": [{"type": "command", "command": gateway}]}}),
        encoding="utf-8",
    )
    assert check_hook_commands(tmp_path) == []


def test_powershell_call_operator_is_not_the_program(tmp_path: Path) -> None:
    """#1280 : la variante ``powershell`` lance un chemin à espace par ``& "…"`` ; le programme est le chemin."""
    script = _make_script(tmp_path / "Jean Dupont" / "kit")
    assert hook_program_resolves(f'& "{script}"', tmp_path)


@pytest.mark.skipif(os.name != "nt", reason="la variante powershell n'est lue que sous Windows")
def test_doctor_accepts_an_emitted_powershell_hook_under_a_spaced_profile(  # pragma: no cover - Windows
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", "")
    script = _make_script(tmp_path / "Jean Dupont" / "kit")
    launcher = HookLauncher(posix=str(script), machine_specific=True)
    hook_file = _hook_file(HookSpec(event=HookEvent.PRE_TOOL_USE, decision="grimoire.tool-policy"), launcher)
    assert json.loads(hook_file.content)["hooks"]["PreToolUse"][0]["powershell"].startswith('& "')
    target = tmp_path / "project" / hook_file.relpath
    target.parent.mkdir(parents=True)
    target.write_text(hook_file.content, encoding="utf-8")
    (check,) = check_hook_commands(tmp_path / "project")
    assert check.passed, check.detail
