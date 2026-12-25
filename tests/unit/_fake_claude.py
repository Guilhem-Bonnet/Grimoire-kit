"""Pose un faux ``claude`` dans un ``PATH`` de test : aucun test n'atteint le vrai programme, donc aucun modèle."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "fixtures" / "acp" / "fake_claude.py"


class FakeClaude:
    """Le faux programme installé, et ce qu'il a reçu."""

    def __init__(self, folder: Path) -> None:
        self.bin = folder / "bin"
        self.log = folder / "claude-log.jsonl"
        self.bin.mkdir(parents=True)
        if os.name == "nt":
            (self.bin / "claude.cmd").write_text(f'@"{sys.executable}" "{SCRIPT}" %*\n', encoding="utf-8")
        else:
            launcher = self.bin / "claude"
            launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{SCRIPT}" "$@"\n', encoding="utf-8")
            launcher.chmod(0o755)

    def received(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()] if self.log.exists() else []

    def launches(self) -> list[list[str]]:
        """Les arguments de chaque lancement, dans l'ordre."""
        return [entry["argv"] for entry in self.received() if "argv" in entry]

    def requests(self, subtype: str) -> list[dict[str, Any]]:
        return [e["request"] for e in self.received() if (e.get("request") or {}).get("subtype") == subtype]

    def prompts(self) -> list[str]:
        return [e["message"]["content"][0]["text"] for e in self.received() if e.get("type") == "user"]

    def answers(self, count: int = 1, timeout: float = 10.0) -> list[dict[str, Any]]:
        """Les réponses aux demandes de permission ; attend qu'il y en ait *count*."""
        deadline = time.monotonic() + timeout
        while True:
            found = [e["response"] for e in self.received() if e.get("type") == "control_response"]
            if len(found) >= count or time.monotonic() > deadline:
                return found
            time.sleep(0.02)


def install(folder: Path, monkeypatch: pytest.MonkeyPatch) -> FakeClaude:
    """Installe le faux ``claude`` et ne laisse que lui (et le système) dans le ``PATH``."""
    fake = FakeClaude(folder)
    system = [f"{os.environ['SYSTEMROOT']}\\System32"] if os.name == "nt" else ["/usr/bin", "/bin"]
    monkeypatch.setenv("PATH", os.pathsep.join([str(fake.bin), *system]))
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(fake.log))
    return fake
