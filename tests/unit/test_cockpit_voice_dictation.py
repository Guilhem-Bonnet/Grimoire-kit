"""La mention « dictée vocale » du chat (#1343 V5) : consommée après un envoi réussi, perdue à la réécriture.

Les tests JavaScript (`tests/js/voice_dictation.test.mjs`, `tests/js/voice_wav.test.mjs`) ne sont lancés par
aucun job de CI : ce garde-fou les fait passer par pytest, avec `node --test`.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("node") is None, reason="node absent : saisie vocale non vérifiable ici")
@pytest.mark.parametrize("name", ["voice_dictation.test.mjs", "voice_wav.test.mjs"])
def test_voice_input_js(name: str) -> None:
    result = subprocess.run(
        [shutil.which("node") or "node", "--test", str(ROOT / "tests" / "js" / name)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-1000:]


def test_chat_commits_the_dictation_only_after_a_successful_send() -> None:
    source = (ROOT / "web" / "workspace" / "assistant" / "composer.js").read_text(encoding="utf-8")
    assert "consumeDictation" not in source
    post = source[source.index("async function post(sent)") : source.index("async function stopAnswer()")]
    sent, committed = post.index("await done;"), post.index("voice.commitDictation()")
    assert sent < committed and "catch" not in post[sent:committed]
    assert source.count("voice.commitDictation()") == 1  # un seul engagement : message et réponse passent par `post`
