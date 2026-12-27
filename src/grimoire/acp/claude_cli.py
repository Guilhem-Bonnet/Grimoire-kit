"""Client direct de Claude Code : ``claude`` parle au chat sans adaptateur à installer.

Claude Code échange en JSON sur stdin et stdout (``--input-format stream-json``, le protocole de son SDK
officiel). Ce client offre la même surface que :class:`grimoire.acp.client.AcpClient` et rend les mêmes
événements : :mod:`grimoire.acp.claude_events` traduit ce que dit ``claude`` en mises à jour ACP.

Rien ne part vers un modèle avant le premier message de la personne : ouvrir une session (``initialize``)
ne coûte aucun jeton. Les réglages de permission restent ceux de la personne dans Claude Code ; ceux du dossier
ne s'y ajoutent que si elle lui fait confiance (``trusted``). Ce qu'elle n'a pas déjà autorisé lui est demandé
(``can_use_tool``), et sans réponse rien n'est accordé.
"""

from __future__ import annotations

import itertools
import os
import threading
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Self

from grimoire.acp.claude_events import Translator, failure_text
from grimoire.acp.claude_grants import EXPLAIN, lasting_grants, permission_options
from grimoire.acp.client import PermissionHandler, PermissionRequest
from grimoire.acp.machine import Event
from grimoire.acp.process import AcpError, AgentRefusedError, JsonLineProcess

__all__ = ["AgentOffer", "ClaudeCliClient", "ModelChoice"]

_STREAM_FLAGS = (
    "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
    "--include-partial-messages", "--permission-prompt-tool", "stdio",
    # Ses questions à choix multiples demandent une carte que la page n'a pas encore : il les pose en texte.
    "--disallowedTools", "AskUserQuestion",
)
#: Rien de ce que le dossier contient ne s'applique : ni hook, ni permission, ni serveur MCP, ni ``apiKeyHelper``.
_UNTRUSTED_FLAGS = ("--setting-sources", "user", "--strict-mcp-config")
#: Une session d'essai : ni trace, ni hook de la personne.
_PROBE_FLAGS = ("--no-session-persistence", "--settings", '{"disableAllHooks": true}')
_KEY_ENV = "ANTHROPIC_API_KEY"
#: Ce que l'agent apprend quand rien ne lui est accordé.
_REFUSED = "La personne refuse cette action. Demande-lui ce qu'elle préfère."
_NOT_YET = (
    "La personne n'a ni accepté ni refusé : elle veut d'abord comprendre. En deux ou trois phrases, sans jargon, dis-lui ce que "
    "fait cette action, ce qu'elle change sur son ordinateur et pourquoi tu en as besoin. Puis redemande-la, si elle sert encore. "
    "Si l'outil prend une description, écris-y l'essentiel de ton explication : la personne ne lit pas le texte d'un sous-agent."
)
#: Marques d'une session Claude Code parente (cockpit lancé depuis un terminal de l'agent) : l'agent du chat est neuf.
_PARENT_SESSION_ENV = frozenset({
    "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_CHILD_NOTES_DIR", "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_SSE_PORT", "CLAUDE_CODE_EXECPATH",
    "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_AGENT_SDK_VERSION", "CLAUDE_EFFORT",
    "CLAUDE_PID",
})


@dataclass(frozen=True, slots=True)
class ModelChoice:
    """Un modèle que Claude Code propose à ce compte ; ``efforts`` est vide s'il ne se règle pas."""

    id: str
    name: str
    description: str = ""
    model: str = ""
    efforts: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "efforts": list(self.efforts)}


@dataclass(frozen=True, slots=True)
class AgentOffer:
    """Ce qu'un agent dit de lui avant tout message.

    ``paid_by`` : ``quota`` (compté sur l'abonnement), ``api`` (payé à l'usage), vide si l'agent ne le dit pas.
    """

    models: tuple[ModelChoice, ...] = ()
    paid_by: str = ""


def _models(answer: Mapping[str, Any]) -> tuple[ModelChoice, ...]:
    return tuple(
        ModelChoice(
            id=str(row["value"]),
            name=str(row.get("displayName") or row["value"]),
            description=str(row.get("description") or ""),
            model=str(row.get("resolvedModel") or ""),
            efforts=tuple(str(level) for level in row.get("supportedEffortLevels") or ()),
        )
        for row in answer.get("models") or ()
        if isinstance(row, dict) and row.get("value")
    )


class ClaudeCliClient:
    """Une conversation avec ``claude`` ; même contrat que :class:`~grimoire.acp.client.AcpClient`."""

    supports_load_session = True

    def __init__(
        self,
        command: Sequence[str],
        cwd: Path,
        *,
        env: Mapping[str, str] | None = None,
        request_timeout: float = 60.0,
        observer: Callable[[Any], None] | None = None,
        model: str = "",
        effort: str = "",
        brief: str = "",
        trusted: bool = False,
    ) -> None:
        self.command = tuple(command)
        self.cwd = Path(cwd).resolve()
        self.session_id: str | None = None
        self.offer = AgentOffer()
        self._env = {k: v for k, v in (os.environ if env is None else env).items() if k not in _PARENT_SESSION_ENV}
        self._timeout = request_timeout
        self._observer = observer
        self._model, self._effort, self._brief = model, effort, brief
        self._trusted = trusted
        self._requests = itertools.count(1)
        self._translator = Translator(self.cwd)
        self._lock = threading.Lock()
        self._process: JsonLineProcess | None = None
        self._turn = ""  # identifiant du message en cours ; vide hors d'un tour
        self._cancelled = False

    # ── cycle de vie ─────────────────────────────────────────────────────

    def __enter__(self) -> Self:
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @property
    def state(self) -> str:
        if self._process is None or not self._process.alive:
            return "closed"
        if not self._turn:
            return "ready"
        return "cancelling" if self._cancelled else "prompting"

    def start(self) -> None:
        """Rien à lancer ici : la session (neuve ou reprise) se choisit au lancement du programme."""

    def new_session(self) -> str:
        session = str(uuid.uuid4())
        return self._open(session, "--session-id", session)

    def load_session(self, session_id: str) -> str:
        """Reprend *session_id* avec tout son contexte ; Claude Code ne rejoue pas l'historique à l'écran."""
        try:
            session = str(uuid.UUID(session_id))
        except ValueError:  # `--resume` accepte aussi un titre ou un fichier : seul un identifiant est à nous
            raise AcpError(f"identifiant de session inattendu : {session_id!r}") from None
        return self._open(session, "--resume", session)

    def handshake(self) -> None:
        """``claude`` répond-il ? Session d'essai, sans trace ni jeton ; remplit :attr:`offer`."""
        self._open(None, *_PROBE_FLAGS)

    def _open(self, session_id: str | None, *flags: str) -> str:
        self.close()
        options = {"--model": self._model, "--effort": self._effort, "--append-system-prompt": self._brief}
        chosen = [part for option, value in options.items() if value for part in (option, value)]
        limits = () if self._trusted else _UNTRUSTED_FLAGS
        self._process = JsonLineProcess((*self.command, *_STREAM_FLAGS, *limits, *chosen, *flags), self.cwd, env=self._env)
        try:
            answer = self._control("initialize", hooks=None)
        except BaseException:
            self.close()
            raise
        account = answer.get("account") or {}
        if _KEY_ENV in self._env and account.get("apiKeySource") == _KEY_ENV and account.get("tokenSource") == "claude.ai":
            # `claude -p` préfère toujours la clé d'API de l'environnement, sans demander : une clé posée là pour un
            # autre outil ferait payer à l'usage quelqu'un qui a un abonnement. L'abonnement passe d'abord.
            del self._env[_KEY_ENV]
            return self._open(session_id, *flags)
        self.offer = AgentOffer(_models(answer), "api" if account.get("apiKeySource") else "quota" if account else "")
        self.session_id = session_id
        return session_id or ""

    def close(self) -> None:
        process, self._process = self._process, None
        self._turn, self._cancelled = "", False
        if process is not None:
            process.close()

    # ── échanges ─────────────────────────────────────────────────────────

    def _running(self) -> JsonLineProcess:
        if self._process is None:
            raise AcpError("Claude Code n'est pas démarré")
        return self._process

    def _read(self, timeout: float | None) -> dict[str, Any]:
        while True:
            message = self._running().read(timeout)
            if isinstance(message, dict):  # une ligne hors JSON (avis d'un outil sur stdout) ne dit rien au fil
                return message

    def _control(self, subtype: str, **fields: Any) -> dict[str, Any]:
        """Une requête de contrôle et sa réponse ; hors d'un tour seulement (pendant un tour, c'est lui qui lit)."""
        request_id = self._send_control(subtype, **fields)
        while True:
            message = self._read(self._timeout)
            if message.get("type") == "result" and message.get("is_error"):
                raise AcpError(failure_text(message))
            response = message.get("response")
            if message.get("type") != "control_response" or not isinstance(response, dict):
                continue
            if response.get("request_id") != request_id:
                continue
            if response.get("subtype") == "error":
                raise AgentRefusedError(f"Claude Code refuse « {subtype} » : {response.get('error')}")
            return dict(response.get("response") or {})

    def _send_control(self, subtype: str, **fields: Any) -> str:
        request_id = f"grimoire-{next(self._requests)}"
        self._running().write(
            {"type": "control_request", "request_id": request_id, "request": {"subtype": subtype, **fields}}
        )
        return request_id

    def _observe(self, method: str, params: dict[str, Any], request_id: str = "") -> None:
        if self._observer is not None:
            self._observer({"method": method, "params": params, **({"id": request_id} if request_id else {})})

    # ── tour ─────────────────────────────────────────────────────────────

    def prompt(
        self, text: str, on_permission: PermissionHandler | None = None, *, idle_timeout: float | None = None
    ) -> Iterator[Event]:
        """Envoie *text* et rend les événements du tour, comme :meth:`AcpClient.prompt`.

        L'observateur reçoit chaque mise à jour entière (outils, diffs, consommation) ; l'événement ``update``
        n'en rend que la nature et le texte. Le dernier événement est ``turn_ended``.
        """
        with self._lock:
            if self.session_id is None:
                raise AcpError("aucune session ouverte : appeler new_session() ou load_session()")
            if self._turn:
                raise AcpError("un tour est déjà en cours")
            turn = str(uuid.uuid4())
            self._running().write({
                "type": "user",
                "uuid": turn,
                "session_id": self.session_id,
                "parent_tool_use_id": None,
                "message": {"role": "user", "content": [{"type": "text", "text": text}]},
            })
            self._turn, self._cancelled = turn, False
        try:
            while True:
                message = self._read(idle_timeout)
                if message.get("type") == "control_request":
                    yield {"type": "permission_resolved", "outcome": self._answer(message, on_permission)}
                    continue
                for update in self._translator.updates(message):
                    self._observe("session/update", {"sessionId": self.session_id, "update": update})
                    said = update["content"]["text"] if isinstance(update.get("content"), dict) else None
                    yield {"type": "update", "kind": update["sessionUpdate"], "text": said}
                if message.get("type") == "result" and _ends(message, turn):
                    yield from self._end(message)
                    return
        finally:
            with self._lock:
                self._turn, self._cancelled = "", False

    def drain(self, idle_timeout: float | None = 10.0) -> list[Event]:
        """Sans effet : le générateur de :meth:`prompt` lit lui-même la fin du tour annulé."""
        return []

    def _end(self, result: Mapping[str, Any]) -> Iterator[Event]:
        if self._cancelled or str(result.get("terminal_reason") or "").startswith("aborted"):
            yield {"type": "turn_ended", "stop_reason": "cancelled"}
            return
        if result.get("is_error"):
            yield {"type": "error", "code": "agent_error", "message": failure_text(result, self._translator.failure)}
            yield {"type": "turn_ended", "stop_reason": "error"}
            return
        yield {"type": "turn_ended", "stop_reason": str(result.get("stop_reason") or "end_turn")}

    def _answer(self, message: Mapping[str, Any], handler: PermissionHandler | None) -> str:
        """Répond à une demande de ``claude`` et rend l'issue ; hors permission d'outil, tout est refusé."""
        request_id, request = str(message.get("request_id") or ""), message.get("request") or {}
        if request.get("subtype") != "can_use_tool":
            self._reply(request_id, error=f"{request.get('subtype')} : non pris en charge par ce client")
            return "denied"
        given, grants = dict(request.get("input") or {}), lasting_grants(request.get("permission_suggestions") or ())
        call_id, options = str(request.get("tool_use_id") or request_id), permission_options(grants)
        call = self._translator.tool_call(str(request.get("tool_name") or ""), given, call_id)
        if why := request.get("decision_reason"):
            call["reason"] = str(why)
        self._observe(
            "session/request_permission",
            {"sessionId": self.session_id, "toolCall": call, "options": options},
            request_id,
        )
        asked = PermissionRequest(
            request_id=request_id,
            session_id=self.session_id or "",
            tool_call_id=call_id,
            options=tuple({"option_id": o["optionId"], "name": o["name"], "kind": o["kind"]} for o in options),
            tool_call=call,
        )
        choice = handler(asked) if handler is not None and not self._cancelled else None
        kind = next((o["kind"] for o in options if o["optionId"] == choice), "")
        if kind in {"allow_once", "allow_always"}:
            allowed: dict[str, Any] = {"behavior": "allow", "updatedInput": given}
            if kind == "allow_always":
                allowed["updatedPermissions"] = [suggestion for suggestion, _ in grants]
            self._reply(request_id, allowed)
            return "granted"
        if kind == "reject_once":
            self._reply(request_id, {"behavior": "deny", "message": _NOT_YET if choice == EXPLAIN else _REFUSED})
            return "denied"
        self._reply(
            request_id, {"behavior": "deny", "message": "Demande annulée : rien n'a été accordé.", "interrupt": True}
        )
        return "cancelled"

    def _reply(self, request_id: str, answer: Mapping[str, Any] | None = None, *, error: str = "") -> None:
        body = {"subtype": "error", "error": error} if error else {"subtype": "success", "response": answer}
        self._running().write({"type": "control_response", "response": {"request_id": request_id, **body}})

    def cancel(self) -> None:
        """Interrompt le tour en cours (utilisable depuis un autre thread)."""
        with self._lock:
            if not self._turn or self._cancelled:
                return
            self._cancelled = True
            self._send_control("interrupt")

    @property
    def choice(self) -> tuple[str, str]:
        """``(modèle, effort)`` en vigueur ; vide : le défaut de Claude Code."""
        return self._model, self._effort

    def set_model(self, model: str) -> None:
        """Change de modèle entre deux messages, conversation gardée (l'effort, lui, se fixe au lancement)."""
        self._control("set_model", model=model or None)
        self._model = model


def _ends(result: Mapping[str, Any], turn: str) -> bool:
    """Ce ``result`` clôt-il *notre* message ? Une tâche de fond de ``claude`` peut finir un tour à elle entre deux."""
    answered = result.get("user_message_uuids") or [result.get("user_message_uuid")]
    if any(answered):
        return turn in answered
    return (result.get("origin") or {}).get("kind") in (None, "human")
