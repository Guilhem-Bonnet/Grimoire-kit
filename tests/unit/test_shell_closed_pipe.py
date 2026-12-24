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

INIT = Path(__file__).resolve().parents[2] / "grimoire-init.sh"
_FIND_THAT_KEEPS_WRITING = "#!/bin/sh\necho premier\nsleep 0.2\necho second\n"
_ONLY_DETECTION = "/^found() /p;/^detect_stack() {/,/^}/p"


def test_stack_detection_survives_a_command_that_keeps_writing(tmp_path: Path) -> None:
    fake = tmp_path / "bin" / "find"
    fake.parent.mkdir()
    fake.write_text(_FIND_THAT_KEEPS_WRITING, encoding="utf-8")
    fake.chmod(0o755)
    project = tmp_path / "projet"
    project.mkdir()
    functions = subprocess.run(
        ["sed", "-n", _ONLY_DETECTION, str(INIT)], capture_output=True, text=True, check=True, timeout=30
    ).stdout

    done = subprocess.run(
        ["bash", "-c", f'set -euo pipefail\n{functions}\ndetect_stack "$1"', "bash", str(project)],
        env={**os.environ, "PATH": os.pathsep.join((str(fake.parent), os.environ.get("PATH", "")))},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )

    assert done.stdout.split() == ["terraform", "frontend", "ansible", "k8s", "python", "docker"], done.stderr
