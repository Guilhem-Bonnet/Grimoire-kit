"""Client ACP : lance l'agent de l'hôte en sous-processus et parle JSON-RPC sur stdio.

Chaque hôte reste son propre harness (boucle d'outils, modèle, permissions,
authentification) ; le kit n'en est que le client. Le processus (lignes lues et
écrites, threads, arrêt propre) est celui de :mod:`grimoire.acp.process`, toute la
validation celle de :mod:`grimoire.acp.machine`.

Les capacités ``fs/*`` et ``terminal/*`` ne sont pas annoncées : l'agent agit
lui-même dans le dossier du projet. Si un agent les demande quand même, il
reçoit une erreur JSON-RPC ``-32601``.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Self

from grimoire.acp.machine import Event, Machine, new_machine
from grimoire.acp.process import AcpError, JsonLineProcess

__all__ = ["AcpClient", "AcpError", "PermissionHandler", "PermissionRequest", "in_plain_sight"]

PROTOCOL_VERSION = 1
_METHOD_NOT_FOUND = -32601
#: Ce qui efface, cache ou réordonne un texte à l'écran : codes de contrôle, blancs invisibles, sens d'écriture forcé.
_HIDDEN_RANGES = (
    (0x00, 0x08), (0x0B, 0x0C), (0x0E, 0x1F), (0x7F, 0x9F), (0xAD, 0xAD), (0x061C, 0x061C), (0x115F, 0x1160), (0x180E, 0x180E),
    (0x200B, 0x200B), (0x200E, 0x200F), (0x2028, 0x202E), (0x2060, 0x206F), (0x3164, 0x3164), (0xFEFF, 0xFEFF), (0xFFA0, 0xFFA0),
    (0xE0000, 0xE007F),
)
_AS_CODE = {code: f"\\u{code:04x}" for first, last in _HIDDEN_RANGES for code in range(first, last + 1)}
#: Seul, il ramène au début de la ligne : la suite recouvre ce qui précède.
_LONE_RETURN = re.compile(r"\r(?!\n)")


def in_plain_sight(value: Any) -> Any:
    """*value* où chaque caractère qui tromperait l'œil est remplacé par son code : on n'autorise que ce qu'on lit."""
    if isinstance(value, str):
        return _LONE_RETURN.sub(r"\\u000d", value).translate(_AS_CODE)
    if isinstance(value, Mapping):
        return {in_plain_sight(key): in_plain_sight(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [in_plain_sight(item) for item in value]
    return value


@dataclass(frozen=True, slots=True)
class PermissionRequest:
    """Une demande ``session/request_permission`` rendue à l'appelant ; ``tool_call`` est l'action qu'elle autoriserait.

    L'action et les noms des choix sont prêts à montrer : passés ici, une fois pour tous, par :func:`in_plain_sight`.
    """

    request_id: str | int
    session_id: str
    tool_call_id: str
    options: tuple[dict[str, str], ...]
    tool_call: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        named = tuple({**option, "name": in_plain_sight(option["name"])} for option in self.options)
        object.__setattr__(self, "options", named)
        object.__setattr__(self, "tool_call", in_plain_sight(self.tool_call))

    def option_of_kind(self, *kinds: str) -> str | None:
        """Premier ``optionId`` dont le ``kind`` figure dans *kinds* (``allow_once``, ``reject_once``…)."""
        return next((o["option_id"] for o in self.options if o["kind"] in kinds), None)


#: Rend l'``optionId`` choisi, ou ``None`` pour annuler la demande.
PermissionHandler = Callable[[PermissionRequest], str | None]


def _client_version() -> str:
    from grimoire.__version__ import __version__

    return __version__


class AcpClient:
    """Une session ACP sur un sous-processus.

    >>> with AcpClient(("gemini", "--acp"), Path(".")) as acp:   # doctest: +SKIP
    ...     acp.new_session()
    ...     for event in acp.prompt("bonjour", on_permission=ask):
    ...         ...
    """

    def __init__(
        self,
        command: Sequence[str],
        cwd: Path,
        *,
        backend: str | None = None,
        env: Mapping[str, str] | None = None,
        request_timeout: float = 60.0,
        observer: Callable[[Any], None] | None = None,
    ) -> None:
        if not command:
            raise AcpError("aucune commande ACP pour cet hôte")
        self.command = tuple(command)
        self.cwd = Path(cwd).resolve()
        self._env = dict(env) if env is not None else None
        self._timeout = request_timeout
        # Reçoit chaque message brut de l'agent avant la machine : la machine normalise (texte, état),
        # l'observateur garde le détail (appels d'outils, plans, diffs) pour qui l'affiche.
        self._observer = observer
        self._machine: Machine = new_machine(backend)
        self._lock = threading.Lock()
        self._next_id = 0
        self._process: JsonLineProcess | None = None
        self._asked: Mapping[str, Any] = {}  # l'action de la dernière demande : la machine n'en garde que l'identifiant
        self._calls: dict[str, dict[str, Any]] = {}  # les actions annoncées pendant ce tour, par identifiant
        self.session_id: str | None = None
        self.agent_events: list[Event] = []

    # ── cycle de vie ─────────────────────────────────────────────────────

    def __enter__(self) -> Self:
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @property
    def state(self) -> str:
        return self._machine.state

    @property
    def supports_load_session(self) -> bool:
        return bool(self._machine.snapshot()["load_session"])

    def start(self) -> None:
        """Lance l'agent dans le dossier du projet et négocie ``initialize``."""
        if self._process is not None:
            raise AcpError("le client est déjà démarré")
        self._process = JsonLineProcess(self.command, self.cwd, env=self._env)
        try:
            self._call(
                "initialize",
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False},
                    "clientInfo": {"name": "grimoire", "title": "Grimoire Kit", "version": _client_version()},
                },
            )
        except BaseException:
            # `with` n'appelle pas __exit__ si __enter__ échoue : sans cela, stdin serait vidé
            # au ramasse-miettes après la sortie de l'agent (BrokenPipeError ignorée, #1313).
            self.close()
            raise

    def close(self) -> None:
        """Arrêt propre du processus ; sans effet s'il ne tourne pas."""
        process, self._process = self._process, None
        with self._lock:
            self._machine.close()
        if process is not None:
            process.close()

    # ── envoi ────────────────────────────────────────────────────────────

    def _running(self) -> JsonLineProcess:
        if self._process is None:
            raise AcpError("l'agent n'est pas démarré")
        return self._process

    def _write(self, msg: dict[str, Any]) -> None:
        self._running().write(msg)

    def _call(self, method: str, params: dict[str, Any]) -> list[Event]:
        """Requête + attente de sa réponse ; les notifications reçues entre-temps sont gardées."""
        with self._lock:
            self._next_id += 1
            msg: dict[str, Any] = {"jsonrpc": "2.0", "id": self._next_id, "method": method, "params": params}
            events = self._machine.on_outgoing(msg)
            refused = [e for e in events if e["type"] == "error"]
            if refused:
                raise AcpError(f"{refused[0]['code']} : {refused[0]['message']}")
            self._write(msg)
        collected: list[Event] = []
        resting = {"opening", "initializing"}
        while self._machine.state in resting:
            for event in self._pump_one(self._timeout):
                collected.append(event)
                if event["type"] == "error":
                    raise AcpError(self._describe(event))
        return collected

    @staticmethod
    def _describe(event: Event) -> str:
        if event["code"] == "agent_error":
            return f"l'agent a refusé {event.get('method')} : {event['message']} (code {event.get('rpc_code')})"
        return f"{event['code']} : {event['message']}"

    def _pump_one(self, timeout: float | None) -> list[Event]:
        """Lit un message de l'agent, le passe à la machine, répond aux requêtes non supportées."""
        msg = self._running().read(timeout)  # une ligne hors JSON arrive en texte : la machine la refuse
        if self._observer is not None:
            self._observer(msg)
        self._remember_action(msg)
        with self._lock:
            events = self._machine.on_incoming(msg)
        self.agent_events.extend(events)
        for event in events:
            if event["type"] == "unsupported_request":
                self._reply_not_found(event["request_id"], event["method"])
        return events

    def _remember_action(self, msg: Any) -> None:
        """Retient chaque action annoncée : une demande de permission peut n'en rappeler que l'identifiant (l'ACP le permet)."""
        params = msg.get("params") if isinstance(msg, dict) else None
        if not isinstance(params, dict):
            return
        asking = msg.get("method") == "session/request_permission"
        call = params.get("toolCall") if asking else params.get("update")
        if not isinstance(call, dict) or not (asking or call.get("sessionUpdate") in ("tool_call", "tool_call_update")):
            return
        known = self._calls.setdefault(str(call.get("toolCallId")), {})
        known.update({key: value for key, value in call.items() if value is not None and key != "sessionUpdate"})
        if asking:
            self._asked = dict(known)

    def _reply_not_found(self, request_id: Any, method: str) -> None:
        reply = {
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {"code": _METHOD_NOT_FOUND, "message": f"{method} : non supporté par ce client"},
        }
        with self._lock:
            self._machine.on_outgoing(reply)
            self._write(reply)

    # ── sessions ─────────────────────────────────────────────────────────

    def _open(self, method: str, **params: Any) -> str:
        events = self._call(method, {**params, "cwd": str(self.cwd), "mcpServers": []})
        self.session_id = session_id = str(next(e["session_id"] for e in events if e["type"] == "session_opened"))
        return session_id

    def new_session(self) -> str:
        return self._open("session/new")

    def load_session(self, session_id: str) -> str:
        """Reprend une session (``session/load``) ; refuse proprement si l'agent n'annonce pas ``loadSession``."""
        if not self.supports_load_session:
            raise AcpError("cet agent n'annonce pas loadSession : la reprise de session est indisponible")
        return self._open("session/load", sessionId=session_id)

    # ── tour ─────────────────────────────────────────────────────────────

    def prompt(
        self,
        text: str,
        on_permission: PermissionHandler | None = None,
        *,
        idle_timeout: float | None = None,
    ) -> Iterator[Event]:
        """Envoie un prompt et rend les événements du flux jusqu'à la fin du tour.

        Chaque demande de permission est rendue à *on_permission* ; sans gestionnaire,
        ou si le gestionnaire rend ``None``, elle est annulée (jamais accordée par défaut).
        Le dernier événement est ``turn_ended`` ; une erreur de l'agent lève :class:`AcpError`.
        """
        if self.session_id is None:
            raise AcpError("aucune session ouverte : appeler new_session() ou load_session()")
        self._calls.clear()
        with self._lock:
            self._next_id += 1
            msg = {
                "jsonrpc": "2.0",
                "id": self._next_id,
                "method": "session/prompt",
                "params": {"sessionId": self.session_id, "prompt": [{"type": "text", "text": text}]},
            }
            refused = [e for e in self._machine.on_outgoing(msg) if e["type"] == "error"]
            if refused:
                raise AcpError(f"{refused[0]['code']} : {refused[0]['message']}")
            self._write(msg)
        yield from self._stream_turn(on_permission, idle_timeout)

    def drain(self, idle_timeout: float | None = 10.0) -> list[Event]:
        """Attend la fin du tour en cours (après :meth:`cancel`), permissions annulées d'office."""
        return list(self._stream_turn(None, idle_timeout))

    def _stream_turn(self, on_permission: PermissionHandler | None, idle_timeout: float | None) -> Iterator[Event]:
        while self._machine.state in ("prompting", "cancelling"):
            for event in self._pump_one(idle_timeout):
                if event["type"] == "permission_requested":
                    yield event
                    yield from self._answer_permission(event, on_permission)
                    continue
                if event["type"] == "error":
                    if event["code"] == "agent_error":
                        raise AcpError(self._describe(event))
                    yield event
                    continue
                yield event

    def _answer_permission(self, event: Event, handler: PermissionHandler | None) -> list[Event]:
        request = PermissionRequest(
            request_id=event["request_id"],
            session_id=event["session_id"],
            tool_call_id=event["tool_call_id"],
            options=tuple(event["options"]),
            tool_call=self._asked,
        )
        choice = None
        if handler is not None and self._machine.state == "prompting":
            choice = handler(request)
            if choice is not None and choice not in {o["option_id"] for o in request.options}:
                choice = None
        return self._respond_permission(request.request_id, choice)

    def _respond_permission(self, request_id: Any, option_id: str | None) -> list[Event]:
        outcome = {"outcome": "cancelled"} if option_id is None else {"outcome": "selected", "optionId": option_id}
        reply = {"jsonrpc": "2.0", "id": request_id, "result": {"outcome": outcome}}
        with self._lock:
            events = self._machine.on_outgoing(reply)
            # Déjà réglée (ex. annulée par `cancel()` pendant que l'utilisateur choisissait) : rien à écrire.
            if any(e["type"] == "error" for e in events):
                return []
            self._write(reply)
            return events

    def cancel(self) -> None:
        """Interrompt le tour en cours (utilisable depuis un autre thread) et annule les permissions en attente."""
        with self._lock:
            if self.session_id is None or self._machine.state != "prompting":
                return
            note = {"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": self.session_id}}
            self._machine.on_outgoing(note)
            self._write(note)
            for request_id in list(self._machine.snapshot()["pending_permissions"]):
                reply = {"jsonrpc": "2.0", "id": request_id, "result": {"outcome": {"outcome": "cancelled"}}}
                self._machine.on_outgoing(reply)
                self._write(reply)
