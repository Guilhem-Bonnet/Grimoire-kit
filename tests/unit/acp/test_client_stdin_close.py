"""Arrêt de l'agent : stdin se ferme sans trace quand l'agent est déjà sorti (#1313)."""

from __future__ import annotations

import gc
import sys
import time
from pathlib import Path

import pytest

from grimoire.acp import AcpClient
from grimoire.acp.process import JsonLineProcess


@pytest.mark.filterwarnings("error::pytest.PytestUnraisableExceptionWarning")
def test_close_after_agent_exit_leaves_no_trace(tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> None:
    process = JsonLineProcess((sys.executable, "-c", "pass"), tmp_path)
    process._proc.wait()
    stdin = process._proc.stdin
    assert stdin is not None
    stdin.write("{}")  # reste dans le tampon : le flush de close() cassera le tube
    process.close()
    assert stdin.closed and not process.alive
    del process, stdin
    gc.collect()
    assert capfd.readouterr().err == ""


@pytest.mark.filterwarnings("error::pytest.PytestUnraisableExceptionWarning")
def test_failed_start_closes_stdin_without_trace(tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> None:
    client = AcpClient((sys.executable, "-c", "pass"), tmp_path, request_timeout=5)
    with pytest.raises(Exception), client:  # noqa: B017 - l'agent sort avant `initialize`
        pass
    assert client._process is None
    del client
    gc.collect()
    assert capfd.readouterr().err == ""


def test_an_agent_that_ignores_the_end_is_terminated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("grimoire.acp.process._STOP_WAIT_SECONDS", 0.2)
    deaf = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print('1', flush=True); time.sleep(60)"
    process = JsonLineProcess((sys.executable, "-c", deaf), tmp_path)
    assert process.read(10) == 1
    started = time.monotonic()
    process.close()
    assert process._proc.poll() is not None and time.monotonic() - started < 10
