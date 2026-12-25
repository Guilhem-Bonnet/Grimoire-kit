"""Un agent en sous-processus qui parle JSON, une valeur par ligne, sur stdin et stdout.

Partagé par les deux clients du chat : :class:`grimoire.acp.client.AcpClient` (protocole ACP) et
:class:`grimoire.acp.claude_cli.ClaudeCliClient` (flux JSON de ``claude``). Ce module ne connaît aucun
des deux protocoles : il lance, lit, écrit et arrête proprement.
"""

from __future__ import annotations

import contextlib
import json
import os
import queue
import shutil
import subprocess
import threading
from collections import deque
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

__all__ = ["STDERR_SHOWN", "AcpError", "JsonLineProcess"]

_EOF = object()
#: Ce qu'une erreur montre de la fin de stderr, en caractères : la cause y est, le reste n'est que du bruit gardé pour rien.
STDERR_SHOWN = 1200
#: Attente de la fin du processus à chaque étape de l'arrêt (stdin fermé, puis ``terminate``, puis ``kill``).
_STOP_WAIT_SECONDS = 3.0


class AcpError(RuntimeError):
    """L'échange avec l'agent a échoué (agent absent, mort, muet, erreur du protocole, message refusé)."""


class AgentRefusedError(AcpError):
    """L'agent a répondu non à une demande : il est vivant, la conversation continue."""


def _find(program: str) -> str | None:
    """Le programme *program* du ``PATH``, jamais du dossier courant : Windows y regarde d'abord, un dépôt y pose le sien."""
    if Path(program).name != program:
        return shutil.which(program)
    folders = (Path(entry) for entry in os.environ.get("PATH", "").split(os.pathsep) if entry)
    return next((exe for folder in folders if folder.is_absolute() and (exe := shutil.which(str(folder / program)))), None)


class JsonLineProcess:
    """Un sous-processus et deux fils de lecture ; :meth:`read` rend les messages dans l'ordre d'arrivée."""

    def __init__(self, command: Sequence[str], cwd: Path, *, env: Mapping[str, str] | None = None) -> None:
        exe = _find(command[0])
        if exe is None:
            raise AcpError(f"commande introuvable : {command[0]!r} (est-elle installée et dans le PATH ?)")
        try:
            self._proc = subprocess.Popen(
                [exe, *command[1:]],
                cwd=cwd,
                env=dict(env) if env is not None else None,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",  # un octet abîmé dans une sortie d'outil n'arrête pas la conversation
                bufsize=1,
            )
        except OSError as exc:
            raise AcpError(f"impossible de lancer {command[0]!r} : {exc}") from exc
        self._inbox: queue.Queue[Any] = queue.Queue()
        self._stderr_tail: deque[str] = deque(maxlen=40)
        self._write_lock = threading.Lock()
        self._ended = False
        self._stdout_reader = threading.Thread(target=self._read_stdout, name="agent-stdout", daemon=True)
        self._stderr_reader = threading.Thread(target=self._read_stderr, name="agent-stderr", daemon=True)
        self._stdout_reader.start()
        self._stderr_reader.start()

    @property
    def alive(self) -> bool:
        return not self._ended and self._proc.poll() is None

    @property
    def stderr_tail(self) -> str:
        return "".join(self._stderr_tail)

    def explain(self, why: str) -> str:
        """*why*, suivi de la fin de stderr quand l'agent y a écrit quelque chose."""
        tail = self.stderr_tail.strip()[-STDERR_SHOWN:]
        return f"{why}\n--- stderr de l'agent ---\n{tail}" if tail else why

    def _read_stdout(self) -> None:
        stream = self._proc.stdout
        assert stream is not None
        with contextlib.suppress(OSError, ValueError):
            for line in stream:
                if text := line.strip():
                    try:
                        self._inbox.put(json.loads(text))
                    except json.JSONDecodeError:
                        self._inbox.put(text)  # à l'appelant de juger une ligne qui n'est pas du JSON
        self._inbox.put(_EOF)

    def _read_stderr(self) -> None:
        stream = self._proc.stderr
        assert stream is not None
        with contextlib.suppress(OSError, ValueError):
            for line in stream:
                self._stderr_tail.append(line)

    def write(self, message: Mapping[str, Any]) -> None:
        stdin = self._proc.stdin
        assert stdin is not None
        try:
            with self._write_lock:
                stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
                stdin.flush()
        except (OSError, ValueError) as exc:
            raise AcpError(self.explain(f"écriture impossible : {exc}")) from exc

    def read(self, timeout: float | None) -> Any:
        """Le message suivant ; lève si l'agent s'arrête, ou se tait pendant *timeout* secondes."""
        if self._ended:
            raise AcpError(self.explain("l'agent s'est arrêté avant la fin de l'échange"))
        try:
            message = self._inbox.get(timeout=timeout)
        except queue.Empty:
            raise AcpError(f"l'agent ne répond plus depuis {timeout:g} s") from None
        if message is _EOF:
            self._ended = True
            self._stderr_reader.join(timeout=1)  # sa dernière phrase, écrite en mourant, dit souvent la cause
            raise AcpError(self.explain("l'agent s'est arrêté avant la fin de l'échange"))
        return message

    def close(self) -> None:
        """Arrêt propre : ferme stdin, laisse l'agent finir, puis termine, puis tue."""
        proc = self._proc
        with contextlib.suppress(OSError, ValueError):  # agent déjà sorti : le tube est cassé, rien à dire (#1313)
            if proc.stdin is not None:
                proc.stdin.close()
        for stop in (proc.terminate, proc.kill):
            try:
                proc.wait(timeout=_STOP_WAIT_SECONDS)
                break
            except subprocess.TimeoutExpired:
                stop()
        else:
            proc.wait()
        for reader in (self._stdout_reader, self._stderr_reader):
            reader.join(timeout=2)
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                stream.close()
        self._ended = True
