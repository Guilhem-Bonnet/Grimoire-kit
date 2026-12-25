"""Les modules sans DOM du chat, vérifiés par ``node --test`` : aucun job de CI ne lance ``tests/js`` tout seul."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
JS_TESTS = Path(__file__).resolve().parents[1] / "js"


@pytest.mark.skipif(NODE is None, reason="node absent")
@pytest.mark.parametrize(
    "name",
    [
        "tool_call", "assistant_thread", "assistant_phrases", "assistant_session", "assistant_mascot",
        "conversation", "conversation_call", "voice_player",
    ],
)
def test_les_modules_du_chat(name: str) -> None:
    script = JS_TESTS / f"{name}.test.mjs"
    done = subprocess.run([str(NODE), "--test", str(script)], capture_output=True, encoding="utf-8", timeout=60, check=False)
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-1000:]
