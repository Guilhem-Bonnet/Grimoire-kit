"""Un script livré ne perd pas une réponse parce que son lecteur a fermé le tube trop tôt.

Sous ``pipefail``, ``commande | grep -q motif`` peut échouer alors que le motif est là : grep sort à la première
ligne, la commande meurt en écrivant la suite (SIGPIPE), et c'est cette mort qui compte.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32" or shutil.which("bash") is None, reason="bash POSIX requis")

KIT = Path(__file__).resolve().parents[2]
_FIND_THAT_KEEPS_WRITING = "#!/bin/sh\necho premier\nsleep 0.2\necho second\n"
_ONLY_DETECTION = "/^found() /p;/^detect_stack() {/,/^}/p"
_ONLY_THE_TESTS_CHECK = "/# 6. Tests/,/# 7. Lint/p"


def _extract(script: str, lines: str) -> str:
    return subprocess.run(
        ["sed", "-n", lines, str(KIT / script)], capture_output=True, text=True, check=True, timeout=30
    ).stdout


def test_stack_detection_survives_a_command_that_keeps_writing(tmp_path: Path) -> None:
    fake = tmp_path / "bin" / "find"
    fake.parent.mkdir()
    fake.write_text(_FIND_THAT_KEEPS_WRITING, encoding="utf-8")
    fake.chmod(0o755)
    project = tmp_path / "projet"
    project.mkdir()
    functions = _extract("grimoire-init.sh", _ONLY_DETECTION)

    done = subprocess.run(
        ["bash", "-c", f'set -euo pipefail\n{functions}\ndetect_stack "$1"', "bash", str(project)],
        env={**os.environ, "PATH": os.pathsep.join((str(fake.parent), os.environ.get("PATH", "")))},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )

    assert done.stdout.split() == ["terraform", "frontend", "ansible", "k8s", "python", "docker"], done.stderr


@pytest.mark.parametrize(("red", "verdict"), [("assert False", "Certains tests échouent"), ("pass", "Tests passent")])
def test_doctor_never_calls_a_red_suite_green(tmp_path: Path, red: str, verdict: str) -> None:
    """« 1 failed, 1 passed » contient « passed » : c'est le code de sortie de pytest qui tranche."""
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text(f"def test_a(): pass\ndef test_b(): {red}\n", encoding="utf-8")
    check = _extract("grimoire.sh", _ONLY_THE_TESTS_CHECK)
    done = subprocess.run(
        ["bash", "-c", f"set -uo pipefail\nBOLD= NC= GREEN= YELLOW= warnings=1\ncheck() {{\n{check}\n}}\ncheck"],
        env={**os.environ, "PROJECT_ROOT": str(tmp_path), "PYTEST_ADDOPTS": "-p no:cacheprovider",
             "PATH": os.pathsep.join((str(Path(sys.executable).parent), os.environ.get("PATH", "")))},
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert verdict in done.stdout, done.stdout + done.stderr
