"""Le chat de l'orchestrateur du cockpit (ACP2) — une conversation par projet.

Le cockpit n'est pas un harness : il est le **client** (:mod:`grimoire.acp`) de l'agent de
l'hôte — Claude Code directement, les autres par ACP — lancé dans le dossier du projet. Cet
agent *est* l'orchestrateur du projet : son identité vient de ce que le kit projette déjà par
hôte (``CLAUDE.md``, ``AGENTS.md``, persona d'entrée, serveur MCP du kit) ; ce module n'y
ajoute que la façon de parler dans une fenêtre de conversation (:data:`ASSISTANT_BRIEF`).

Gouvernance (ADR-007) : un message tapé dans le chat est un **tour humain** du cockpit.
Le cockpit n'écrit rien lui-même — ni dans le ledger, ni dans le dépôt ; il relaie. C'est
l'agent qui agit, avec ses permissions, et chaque ``session/request_permission`` est
posée à la personne (Autoriser une fois, Toujours, Refuser) ; sans réponse, rien n'est
accordé. Dans un dossier inconnu, la première question est celle de la confiance
(:mod:`grimoire.tools.folder_trust`). La conversation se garde sur le poste, hors du projet
(:mod:`grimoire.tools.chat_journal`).

Transport, côté serveur :

- :func:`chat_stream` — ``GET /api/workspace/chat/stream`` — Server-Sent Events, même
  mécanique que le pouls. Chaque événement porte un ``seq`` ; une page qui se
  reconnecte (``?last=<seq>``) reçoit seulement ce qu'elle n'a pas vu.
- :func:`chat_send`, :func:`chat_permission`, :func:`chat_cancel` — ``POST`` sous les
  gardes d'écriture du cockpit (loopback, jeton de session, Origin).

Cycle de vie : **rien ne tourne sans un message de la personne**. Ouvrir le cockpit montre la
conversation depuis le journal ; l'agent ne démarre qu'au premier message, et reprend alors sa
session s'il sait le faire. Il s'arrête peu après le départ de la dernière page
(``GRIMOIRE_CHAT_GRACE_SECONDS``, 20 s), et au bout de dix minutes sans message même si la page
reste ouverte (:data:`IDLE_SECONDS`) ; le message suivant le réveille là où il en était.
"""

from __future__ import annotations

import atexit
import contextlib
import json
import logging
import os
import shlex
import threading
import time
import uuid
from collections.abc import Callable, Generator, Sequence
from pathlib import Path
from typing import Any

from grimoire.acp import (
    AcpError,
    AgentClient,
    AgentRefusedError,
    ClaudeCliClient,
    PermissionRequest,
    open_client,
    runs_claude,
)
from grimoire.acp.claude_grants import EXPLAIN
from grimoire.acp.client import in_plain_sight
from grimoire.hosts import acp_hosts
from grimoire.tools import folder_trust
from grimoire.tools.chat_journal import ChatJournal

__all__ = [
    "AGENT_COMMAND_ENV",
    "ASSISTANT_BRIEF",
    "GRACE_ENV",
    "HOST_ENV",
    "IDLE_SECONDS",
    "STREAM_HEADERS",
    "chat_cancel",
    "chat_host",
    "chat_hosts",
    "chat_permission",
    "chat_send",
    "chat_state",
    "chat_stop",
    "chat_stream",
    "shutdown_all",
]

_log = logging.getLogger(__name__)

#: Hôte de l'orchestrateur (alias de ``grimoire chat --host``) ; Claude Code par défaut.
HOST_ENV = acp_hosts.HOST_ENV
#: Remplace la commande ACP du profil d'hôte (tests, adaptateur installé hors PATH).
AGENT_COMMAND_ENV = "GRIMOIRE_CHAT_AGENT_COMMAND"
GRACE_ENV = "GRIMOIRE_CHAT_GRACE_SECONDS"
DEFAULT_GRACE_SECONDS = 20.0
#: Page ouverte mais plus un message : l'agent s'arrête, le prochain message le réveille.
IDLE_SECONDS = 600.0
#: Comment parler dans la fenêtre du cockpit (ajouté aux instructions du projet, que Claude Code lit de lui-même).
ASSISTANT_BRIEF = (
    "Tu parles avec la personne dans la fenêtre « Assistant » du cockpit Grimoire, comme dans un appel. "
    "Réponds dans sa langue, en phrases courtes et en mots simples, sans titres ni longs tableaux sauf si elle les "
    "demande. Commence par la réponse, ou par ce que tu vas faire. Pose une seule question à la fois, et seulement "
    "si la réponse change la suite. Pour un résultat long (rapport, plan), propose de l'écrire dans un fichier."
)

STREAM_HEADERS: tuple[tuple[str, str], ...] = (
    ("Content-Type", "text/event-stream; charset=utf-8"),
    ("Cache-Control", "no-store"),
    ("X-Accel-Buffering", "no"),
)

_HEARTBEAT_SECONDS = 1.0
#: Combien de temps un message attend que l'agent finisse de démarrer (le client ACP borne chaque requête à 120 s).
_START_WAIT_SECONDS = 130.0
_LOG_MAX = 4000
_TEXT_MAX = 20_000

#: Décisions de la page → natures d'option ACP, par ordre de préférence.
_DECISIONS: dict[str, tuple[str, ...]] = {
    "allow_once": ("allow_once",),
    "allow_always": ("allow_always",),
    "reject": ("reject_once", "reject_always"),
    EXPLAIN: ("reject_once", "reject_always"),  # un agent qui ne sait pas l'entendre reçoit un refus
}


def _option_for(decision: str, options: Sequence[dict[str, str]]) -> str | None:
    """L'option que vise la décision, d'après sa nature : un agent peut nommer « refuser » un choix qui accorde."""
    meant = [o["option_id"] for kind in _DECISIONS.get(decision, ()) for o in options if o["kind"] == kind]
    return EXPLAIN if decision == EXPLAIN and EXPLAIN in meant else next(iter(meant), None)


def _grace() -> float:
    raw = os.environ.get(GRACE_ENV, "").strip()
    try:
        return max(0.0, float(raw)) if raw else DEFAULT_GRACE_SECONDS
    except ValueError:
        return DEFAULT_GRACE_SECONDS


def chat_mode(root: Path | None = None, *, launch: bool = True) -> tuple[str, tuple[str, ...], str]:
    """``(mode, commande, raison)`` du chat : ``acp`` avec la commande de l'hôte choisi, sinon ``kanban``.

    ``launch=False`` : d'après ce qui est installé et déjà su, sans lancer aucun programme.

    Le repli kanban vaut pour l'hôte choisi sans mode ACP lançable (Copilot dans VS Code, hôte non
    installé) ; la raison dit pourquoi, pour que le fil ne bascule pas en silence.
    """
    override = os.environ.get(AGENT_COMMAND_ENV, "").strip()
    if override:
        # Windows : le découpage POSIX mange les « \ » des chemins.
        return "acp", tuple(shlex.split(override, posix=os.name != "nt")), ""
    from grimoire.hosts.acp_hosts import KANBAN, acp_availability, chat_command, chosen_alias
    from grimoire.hosts.capabilities import profile_for, resolve_host

    alias = chosen_alias(root, launch=launch) if root is not None else (os.environ.get(HOST_ENV, "").strip() or "claude")
    if alias == KANBAN:
        return "kanban", (), "repli choisi : le chat écrit dans le kanban"
    if not alias:  # aucun choix explicite et aucun hôte utilisable : repli Kanban, DIT (bandeau), jamais un hôte mort
        from grimoire.hosts.acp_hosts import no_host_reason

        return "kanban", (), no_host_reason(root, launch=launch)  # type: ignore[arg-type]
    host_id = resolve_host(alias)
    if host_id is None:
        raise AcpError(f"hôte inconnu pour l'orchestrateur : {alias!r}")
    profile = profile_for(host_id)
    available, reason = acp_availability(profile)
    if not available:
        return "kanban", (), f"{reason} : le chat écrit dans le kanban"
    return "acp", chat_command(profile), ""


def agent_command(root: Path | None = None) -> tuple[str, ...]:
    """La commande de l'agent du chat : variable d'environnement, sinon profil de l'hôte choisi."""
    mode, command, reason = chat_mode(root)
    if mode != "acp":
        raise AcpError(reason)
    return command


def _cause(exc: AcpError) -> str:
    """La première ligne d'une erreur, bornée : une cause qui se lit dans le fil, pas une trace."""
    return next(iter(str(exc).splitlines()), "")[:200]


def _clip(value: Any) -> Any:
    """Borne les textes d'un message d'agent : le navigateur n'a pas à avaler un fichier entier."""
    if isinstance(value, str):
        return value if len(value) <= _TEXT_MAX else value[:_TEXT_MAX] + "\n… (tronqué)"
    if isinstance(value, list):
        return [_clip(v) for v in value]
    if isinstance(value, dict):
        return {k: _clip(v) for k, v in value.items()}
    return value


class _StoppedError(Exception):
    """La personne a arrêté le tour avant que son message ne parte."""


class Conversation:
    """La conversation d'un projet : un agent, un journal d'événements, des permissions en attente.

    « Nouvelle conversation » est un nouvel objet : l'ancien se retire (:meth:`retire`) avec tout son état, et ce que
    son tour interrompu dirait encore ne peut pas atterrir dans le fil suivant.
    """

    def __init__(self, root: Path, *, after: Conversation | None = None) -> None:
        self.root = root
        self._cond = threading.Condition()
        self._journal = ChatJournal(root)
        kept = self._journal.read()
        self._log = [{**event, "seq": seq} for seq, event in enumerate(kept[-_LOG_MAX:], start=1)]
        self._seq = len(self._log)
        self._cut = len(kept) > _LOG_MAX  # le début du fil n'est plus là : la page le dit
        #: Change quand le fil repart de zéro (serveur relancé, nouvelle conversation) : la page sait qu'elle doit le relire.
        self.thread = uuid.uuid4().hex
        self.retired = False
        self._muted = False  # l'agent rejoue un historique que le journal montre déjà
        self._subscribers = 0
        self._client: AgentClient | None = None
        self._busy = False
        self._starting = False
        self._stop_asked = False  # le tour en cours est à arrêter, même si son message n'est pas encore parti
        self._distrusted = False  # la personne a refusé les réglages de ce dossier, pour cette conversation
        self._closing_timer: threading.Timer | None = None
        self._decisions: dict[str, str] = {}
        self._decision_ready: dict[str, threading.Event] = {}
        self.session_id: str | None = None
        self.resumed = False
        self._kanban_seen: set[str] = set(after._kanban_seen) if after else set()
        self._kanban_polled = float("-inf")
        self._pilot_open: dict[tuple[str, str], dict[str, Any]] = {}
        self._pilot_polled = float("-inf")
        self._turn_text: list[str] = []
        self._spoken_token: str | None = None  # jeton du message parlé du tour en cours, un par tour
        self._interview: str | None = None  # chantier dont l'entretien de cadrage est en cours pour ce tour (lot V4)
        self._atelier: dict[str, str] | None = None  # contexte Atelier du tour en cours (chantier, phase, geste)
        self._questions: dict[str, dict[str, str]] = {}  # chantier -> dernière question de l'assistant (en mémoire)

    # ── journal ──────────────────────────────────────────────────────────

    def _emit(self, event: dict[str, Any], *, keep: bool = True) -> None:
        """Publie *event* dans le fil ; ``keep=False`` : un autre registre le garde déjà (le ledger, en mode kanban)."""
        with self._cond:
            if self.retired:
                return
            self._seq += 1
            self._log.append({**event, "seq": self._seq})
            self._cut = self._cut or len(self._log) > _LOG_MAX
            del self._log[:-_LOG_MAX]
            if keep:
                self._journal.record(event)
            self._cond.notify_all()

    @property
    def running(self) -> bool:
        return self._client is not None

    def state(self) -> dict[str, Any]:
        with self._cond:
            return {
                "running": self.running,
                "busy": self._busy,
                "session_id": self.session_id,
                "resumed": self.resumed,
                "subscribers": self._subscribers,
                "stored_session": self._journal.session,
                "seq": self._seq,
                "cut": self._cut,
                "thread": self.thread,
            }

    # ── abonnés ──────────────────────────────────────────────────────────

    def subscribe(self) -> None:
        with self._cond:
            self._subscribers += 1
        self._maybe_schedule_close()

    def unsubscribe(self) -> None:
        with self._cond:
            self._subscribers = max(0, self._subscribers - 1)
        self._maybe_schedule_close()

    def _maybe_schedule_close(self) -> None:
        """Règle l'arrêt de l'agent : vite quand plus personne ne regarde, plus tard si la page reste ouverte."""
        with self._cond:
            if self._closing_timer is not None:
                self._closing_timer.cancel()
                self._closing_timer = None
            if self._busy or self._client is None or self._starting:
                return
            if self._subscribers and not self._client.supports_load_session:
                return  # cet agent ne saurait pas reprendre : l'arrêter sous les yeux de la personne perdrait le fil
            timer = threading.Timer(IDLE_SECONDS if self._subscribers else _grace(), self._close_if_idle)
            timer.args = (timer,)
            timer.daemon = True
            self._closing_timer = timer
        timer.start()

    def _close_if_idle(self, timer: threading.Timer | None = None) -> None:
        with self._cond:
            if self._busy or self._starting or timer is not self._closing_timer:
                return  # un message ou une page est arrivé entre-temps : une autre échéance fait foi
            self._closing_timer = None
            # Constat « personne, aucun tour » et détachement de l'agent dans la MÊME section : sinon un abonné
            # (ou un message) arrivé entre les deux trouvait l'agent en marche, puis le voyait disparaître.
            client = self._detach_locked()
            if client is not None:
                self._emit({"type": "status", "state": "asleep"})
        self._release(client)

    def close(self) -> None:
        """Arrête l'agent ; la conversation reste, le prochain message la reprend."""
        with self._cond:
            client = self._detach_locked()
        self._release(client)

    def change_host(self, alias: str) -> None:
        """Un autre agent répondra : celui en marche s'arrête, et la page oublie ce qui ne valait que pour lui."""
        self.close()
        self._emit({"type": "host", "host": alias})

    def retire(self) -> None:
        """La personne en commence une autre : celle-ci se tait et s'efface du poste (:meth:`close` arrête son agent)."""
        with self._cond:
            self.retired = self._stop_asked = True
            self._journal.forget()
            self._cond.notify_all()

    def _detach_locked(self) -> AgentClient | None:
        """Sous `_cond` : retire l'agent et rend le client à arrêter ; le fil, lui, reste."""
        client, self._client = self._client, None
        self.session_id = None
        self.resumed = False
        self._cond.notify_all()
        return client

    def _release(self, client: AgentClient | None) -> None:
        for ready in list(self._decision_ready.values()):
            ready.set()
        if client is not None:
            client.close()

    # ── démarrage ────────────────────────────────────────────────────────

    def _observe(self, msg: Any) -> None:
        """Publie chaque mise à jour entière de l'agent : la machine n'en conserve que le texte et l'état."""
        if self._muted or not isinstance(msg, dict) or msg.get("method") != "session/update":
            return
        params = msg.get("params")
        update = params.get("update") if isinstance(params, dict) else None
        if not isinstance(update, dict):
            return
        content = update.get("content")
        if update.get("sessionUpdate") == "agent_message_chunk" and isinstance(content, dict):
            self._turn_text.append(str(content.get("text") or ""))
        self._emit({"type": "update", "update": _clip(update)})

    def _refresh_agent(self) -> None:
        """L'agent en marche sert-il encore au prochain message ? Mort depuis, il est relancé ; le modèle a pu changer."""
        client = self._client
        if client is None:
            return
        if client.state == "closed":
            self.close()
        elif isinstance(client, ClaudeCliClient):
            self._use_chosen_model(client)

    def _use_chosen_model(self, client: ClaudeCliClient) -> None:
        """Le modèle choisi depuis le dernier message s'applique au suivant, sans perdre la conversation."""
        model, effort = acp_hosts.chosen_model(self.root)
        if client.choice == (model, effort):
            return
        if client.choice[1] != effort:
            self.close()  # l'effort se fixe au lancement : la session reprend aussitôt avec le nouveau
            return
        try:
            client.set_model(model)
        except AgentRefusedError as exc:
            acp_hosts.keep_model(self.root, *client.choice)
            self._emit({"type": "notice", "text": f"Ce modèle n'est pas accepté, je garde le précédent. ({_cause(exc)})"})
        except AcpError:
            self.close()  # muet ou mort : il est relancé avec le modèle choisi

    def ensure_started(self) -> None:
        """Lance l'agent s'il ne tourne pas ; reprend la session mémorisée si possible."""
        self._refresh_agent()
        with self._cond:
            if self._client is not None:
                return
            if self._starting:
                while self._starting:
                    self._cond.wait(timeout=1)
                if self._client is None:
                    raise AcpError("l'agent n'a pas démarré")
                return
            self._starting = True
        try:
            client, resumed, notice = self._open_agent()
            with self._cond:
                if not self.retired:
                    self._client, self.session_id, self.resumed = client, client.session_id, resumed
            if self.retired:
                client.close()
                raise _StoppedError
        except AcpError as exc:
            # La cause ET le geste de réparation, dits dans le fil : un hôte qui ne démarre pas n'est jamais muet.
            from grimoire.hosts.acp_hosts import start_failure_remedy

            failure = AcpError(f"{exc}{start_failure_remedy(self.root)}")
            failure.published = True  # type: ignore[attr-defined]  # déjà dans le fil : `_run_turn` ne le répète pas
            self._emit({"type": "error", "message": str(failure)})
            raise failure from exc
        finally:
            with self._cond:
                self._starting = False
                self._cond.notify_all()
        host = acp_hosts.chosen_alias(self.root, launch=False)
        self._emit({"type": "ready", "session_id": self.session_id, "resumed": self.resumed, "host": host})
        if notice:
            self._emit({"type": "notice", "text": notice})

    def _open_agent(self) -> tuple[AgentClient, bool, str]:
        """L'agent, session ouverte ; s'il reprend la conversation d'avant ; sinon, la phrase qui dit qu'il l'a oubliée."""
        command = agent_command(self.root)
        trusted = self._folder_is_trusted(command)
        stored = self._journal.session
        self._emit({"type": "status", "state": "resuming" if stored else "starting"})
        model, effort = acp_hosts.chosen_model(self.root)
        client = open_client(
            command, self.root, observer=self._observe, request_timeout=120,
            model=model, effort=effort, brief=ASSISTANT_BRIEF, trusted=trusted,
        )
        try:
            client.start()
            notice = self._resume(client, stored) if stored else ""
            resumed = bool(stored) and not notice
            if not resumed:
                client.new_session()
        except BaseException:
            client.close()
            raise
        self._journal.session = client.session_id or ""
        return client, resumed, notice

    def _resume(self, client: AgentClient, session_id: str) -> str:
        """Reprend *session_id* ; vide si c'est fait, sinon ce que la personne doit savoir de la mémoire de l'agent."""
        lost = "Je n'ai pas pu rouvrir notre conversation d'avant : je ne me souviens pas de ce qui est écrit plus haut."
        if not client.supports_load_session:
            return lost
        # Un agent ACP rejoue l'historique en `session/update` : muet si le fil le montre déjà.
        self._muted = any(event["type"] == "update" for event in self._log)
        try:
            client.load_session(session_id)
        except AcpError as exc:
            return f"{lost} ({_cause(exc)})"
        finally:
            self._muted = False
        return ""

    def _folder_is_trusted(self, command: Sequence[str]) -> bool:
        """La question que Claude Code ne pose plus quand un programme le lance ; les autres agents ont la leur."""
        if not runs_claude(command) or folder_trust.is_trusted(self.root):
            return True
        if self._distrusted:
            return False
        answer = self._put_to_person("folder-trust", in_plain_sight(folder_trust.question(self.root)), folder_trust.OPTIONS)
        if answer is None:
            raise _StoppedError
        if answer == "trust":
            with contextlib.suppress(OSError):  # impossible à retenir : la question reviendra, la réponse vaut quand même
                folder_trust.trust(self.root)
            return True
        self._distrusted = True
        return False

    # ── tour ─────────────────────────────────────────────────────────────

    def send(
        self,
        text: str,
        task_id: str | None = None,
        answer_to: tuple[str, str] | None = None,
        *,
        dictation: bool = False,
        context: dict[str, str] | None = None,
        fallback: bool = True,
        shown: str = "",
    ) -> dict[str, Any]:
        """Un message de la personne. ``dictation`` : le texte vient d'une dictée vocale (lot V5).

        ``fallback=False`` : un message écrit à un assistant ne devient jamais une consigne sur une tâche parce que cet
        assistant manque ; la personne choisit elle-même « Plus tard ».

        ``context`` : le chantier ouvert dans l'Atelier (déjà validé côté serveur, voir
        :func:`grimoire.tools.workspace_atelier_assistant.resolve_context`) ; le tour en porte le contexte de forme fixe.

        ``shown`` : les mots du bouton qui a envoyé *text*. Le fil montre ces mots-là, avec la consigne à part (``sent``).

        Une dictée ne résout jamais une permission : tant qu'une demande attend, elle est refusée (seul le
        clic à l'écran, ``decide``, la tranche). Répondant à une question, le texte part tel quel — la mention
        de dictée fausserait la comparaison aux options ; ailleurs, la mention suit le texte.
        """
        if dictation and self._decision_ready:
            from grimoire.voice.safety import VOICE_CANNOT_APPROVE

            raise ValueError(VOICE_CANNOT_APPROVE)
        if answer_to is not None:
            return self._answer_question(text, *answer_to, dictation=dictation)
        if dictation:
            text = f"{text.rstrip()}\n\n{DICTATION_NOTICE}"
        mode, _command, reason = chat_mode(self.root)
        if mode == "kanban":
            if not fallback and acp_hosts.chosen_alias(self.root) != acp_hosts.KANBAN:
                raise ValueError("aucun assistant n'est prêt à répondre ici : choisis qui répond, puis renvoie-le")
            return self._send_kanban(text, task_id, reason, context)
        said: dict[str, Any] = {"type": "user", "text": shown or text, "turn": True}  # une réponse va suivre
        if shown:
            said["sent"] = text
        if context:
            said["chantier"] = {"slug": context["slug"], "titre": context["titre"], "phase": context.get("phase", "")}
        with self._cond:
            # Le cockpit rouvert relance l'agent (reprise de session) pendant que la personne tape déjà :
            # le message attend la fin de ce démarrage au lieu d'être refusé comme « un tour en cours ».
            deadline = time.monotonic() + _START_WAIT_SECONDS
            while self._starting and not self._busy and time.monotonic() < deadline:
                self._cond.wait(timeout=0.5)
            if self._busy or self._starting:
                raise ValueError("une réponse est déjà en cours : attends sa fin ou arrête-la")
            self._busy, self._stop_asked = True, self.retired
            self._atelier = dict(context) if context else None
            if context:
                self._questions.pop(context["slug"], None)  # la personne a répondu : l'ancienne question est caduque
        try:
            self._emit(said)
        except Exception:
            self._busy = False
            raise
        seq = self._seq  # le numéro du message : la page sait si son flux le lui a déjà raconté
        threading.Thread(target=self._run_turn, args=(text,), name="chat-turn", daemon=True).start()
        return {"ok": True, "accepted": True, "seq": seq}

    def atelier_facts(self, slug: str) -> tuple[dict[str, Any], dict[str, str] | None]:
        """Faits lisibles du chat pour l'Atelier : le tour en cours (et son geste) et la dernière question du chantier."""
        with self._cond:
            mine = bool(self._atelier and self._atelier.get("slug") == slug)
            turn = {
                "busy": self._busy,
                "mine": self._busy and mine,
                "geste": (self._atelier or {}).get("geste", "") if self._busy and mine else "",
                "permission": bool(self._decision_ready),
            }
            return turn, self._questions.get(slug)

    def _answer_question(self, text: str, task_id: str, question_id: str, *, dictation: bool = False) -> dict[str, Any]:
        """La réponse tapée à une question du pilote : un tour humain qui tranche, sans passer par l'agent (ACP4).

        Une question de nature ``permission`` ou ``merge``, ou d'une catégorie réservée à l'humain, ne se tranche
        pas par une dictée (lot V5) ; une question que le pilote a seulement reportée, si.
        """
        from grimoire.tools import workspace_chat_pilot

        result = workspace_chat_pilot.answer(self.root, task_id, question_id, text, dictation=dictation)
        self._emit({"type": "user", "text": text, **({"dictation": True} if dictation else {})})
        self.pull_questions(interval=0.0)
        return result

    def pull_questions(self, *, interval: float = 2.0, clock: Callable[[], float] = time.monotonic) -> None:
        """Pilote activé, publie dans le fil les questions qu'il laisse à l'humain, et celles qui viennent d'être tranchées."""
        now = clock()
        if now - self._pilot_polled < interval:
            return
        self._pilot_polled = now
        try:
            from grimoire.tools import workspace_chat_pilot

            rows = workspace_chat_pilot.pending_questions(self.root)
        except Exception:  # un ledger illisible ne coupe pas le flux : la ligne suivante réessaie
            return
        current = {(r["task_id"], r["question_id"]): r for r in rows}
        for key, row in current.items():
            if key not in self._pilot_open:
                self._emit({"type": "question", **row})
                self._voice_question(row)
        for key in self._pilot_open.keys() - current.keys():
            self._emit({"type": "question_resolved", "task_id": key[0], "question_id": key[1]})
            self._voice_resolved(key)
        self._pilot_open = current

    def _voice_question(self, row: dict[str, Any]) -> None:
        """En mode vocal, la question à options devient un message vocal bref marqué question (lot V4)."""
        from grimoire.voice import outbox_service

        try:
            message = outbox_service.record_pilot_question(self.root, row)
        except Exception:  # le vocal est un confort : il ne casse jamais le fil
            return
        if message is not None:
            self._emit_voice([message])

    def _voice_resolved(self, key: tuple[str, str]) -> None:
        from grimoire.voice import outbox_service

        try:
            self._emit_voice(outbox_service.resolve_pilot_question(self.root, *key))
        except Exception:
            return

    def pilot_opening(self) -> list[dict[str, Any]]:
        """Ce qu'une page qui s'ouvre doit voir de la part du pilote : le résumé, puis les questions encore posées."""
        from grimoire.tools import workspace_chat_pilot

        events: list[dict[str, Any]] = []
        try:
            digest = workspace_chat_pilot.summary(self.root)
            if digest is not None:
                events.append({"seq": 0, "type": "pilot_summary", **digest})
            pending = workspace_chat_pilot.pending_questions(self.root)
            events += [{"seq": 0, "type": "question", **r} for r in pending]
            if digest is not None or pending:  # pilote activé seulement : un chat sans pilote n'écrit rien de plus
                workspace_chat_pilot.mark_visit(self.root)
        except Exception:  # le résumé est un confort : le chat s'ouvre sans lui
            return []
        return events

    def _send_kanban(self, text: str, task_id: str | None, reason: str, context: dict[str, str] | None) -> dict[str, Any]:
        """Sans agent à qui parler : la consigne part au kanban, la réponse viendra par les notes de la session."""
        from grimoire.tools import workspace_chat_kanban

        shown: dict[str, Any] = {"type": "user", "text": text}
        if context:  # la page dit « On parle de : … » : la session qui lira la consigne doit le savoir aussi
            # Le slug seul, comme le contexte de tour : le titre a pu être écrit par un agent, et la consigne est signée humain.
            text = f"{text}\n(Chantier ouvert dans l’Atelier : {context['slug']}.)"
            shown["chantier"] = {"slug": context["slug"], "titre": context["titre"], "phase": context.get("phase", "")}
        posted = workspace_chat_kanban.post(self.root, text, task_id)
        self._kanban_seen.add(posted["directive_id"])
        self._emit(shown, keep=False)
        self._emit({"type": "kanban_sent", "task_id": posted["task_id"], "reason": reason}, keep=False)
        return {"ok": True, "accepted": True, "mode": "kanban", **posted}

    def pull_replies(self, *, interval: float = 2.0, clock: Callable[[], float] = time.monotonic) -> None:
        """En repli kanban, publie dans le fil ce que les sessions ont déposé depuis la dernière lecture."""
        now = clock()
        if now - self._kanban_polled < interval:
            return
        self._kanban_polled = now
        try:
            if chat_mode(self.root, launch=False)[0] != "kanban":  # une page ouverte ne lance aucun programme
                return
            from grimoire.tools import workspace_chat_kanban

            entries = workspace_chat_kanban.thread(self.root)
        except Exception:  # un ledger illisible ne coupe pas le flux : la ligne suivante réessaie
            return
        for entry in entries:
            if entry["id"] in self._kanban_seen:
                continue
            self._kanban_seen.add(entry["id"])
            if entry["role"] == "user":
                self._emit({"type": "user", "text": entry["text"]}, keep=False)
            else:
                reply = {"task_id": entry["task_id"], "actor": entry["actor"], "text": _clip(entry["text"]), "at": entry["at"]}
                self._emit({"type": "reply", **reply}, keep=False)

    def _run_turn(self, text: str) -> None:
        stop_reason = "error"
        try:
            self.ensure_started()
            client = self._client
            if client is None:  # l'agent s'est arrêté entre son démarrage et le tour : le dire, jamais un tour muet
                raise AcpError("l'agent s'est arrêté avant le tour : renvoie le message")
            prompt = self._with_spoken_brief(text)  # avant turn_started : un arrêt annoncé trouve le tour envoyé
            if self._atelier:  # contexte Atelier : forme fixe, jamais le texte du document
                from grimoire.tools.workspace_atelier_assistant import brief

                prompt = f"{prompt}\n\n{brief(self._atelier['slug'], self._atelier.get('phase', ''))}"
            started: dict[str, Any] = {"type": "turn_started", "paid_by": client.offer.paid_by if isinstance(client, ClaudeCliClient) else ""}
            if self._spoken_token:  # le navigateur masque cette balise-là, et elle seule
                started["spoken_token"] = self._spoken_token
            if self._stop_asked:
                raise _StoppedError
            self._emit(started)
            self._turn_text = []
            for event in client.prompt(prompt, on_permission=self._ask):
                if self._stop_asked:
                    client.cancel()  # demandé pendant que le message partait : l'agent n'avait pas encore de tour à arrêter
                if event["type"] == "turn_ended":
                    stop_reason = event["stop_reason"]
                elif event["type"] == "error":
                    self._emit({"type": "error", "message": event.get("message", "")})
            if self._stop_asked:
                stop_reason = "cancelled"  # l'agent finissait quand on l'a arrêté : pour la personne, c'est un arrêt
            self._propose_gestures()
        except _StoppedError:
            stop_reason = "cancelled"
        except AcpError as exc:
            if not getattr(exc, "published", False):
                self._emit({"type": "error", "message": str(exc)})
            if self._client is not None and self._client.state == "closed":
                self.close()
        except Exception as exc:  # imprévue : la réponse ne meurt pas en silence, et l'agent resté au milieu ne sert plus
            _log.exception("réponse interrompue par une erreur imprévue")
            self._emit({"type": "error", "message": f"erreur imprévue ({type(exc).__name__}). Renvoie ton message : je repars."})
            self.close()
        finally:
            with self._cond:  # la fin du tour et le droit d'en ouvrir un autre ne font qu'un pour la page
                self._busy = False
                self._emit({"type": "turn_ended", "stop_reason": stop_reason})
            self._maybe_schedule_close()

    def _with_spoken_brief(self, text: str) -> str:
        """En mode vocal, la consigne du message parlé suit le message de la personne (le fil, lui, ne l'affiche pas)."""
        from grimoire.voice.outbox import new_spoken_token, spoken_instruction
        from grimoire.voice.settings import load_voice_settings

        settings = load_voice_settings(self.root)
        self._spoken_token = new_spoken_token() if settings.enabled else None
        self._interview = None
        if self._spoken_token is None:
            return text
        from grimoire.voice import outbox_service
        from grimoire.voice.interview import open_interview

        self._interview = open_interview(self.root)  # entretien de cadrage en cours : une question par message
        if self._interview is not None:  # la personne vient de répondre aux questions de l'entretien
            self._emit_voice(outbox_service.settle_interview_questions(self.root))
        return f"{text}\n\n{spoken_instruction(settings.spoken_max_s, self._spoken_token, self._interview)}"

    def _emit_voice(self, messages: list[dict[str, Any]]) -> None:
        for message in messages:
            self._emit({"type": "voice_message", "message": message})

    def _record_spoken(self, reply: str) -> None:
        """Dépose le message parlé de la réponse dans la boîte d'envoi vocale ; le fil reçoit l'événement."""
        from grimoire.voice import outbox_service

        token, self._spoken_token = self._spoken_token, None  # jamais réutilisé
        interview, self._interview = self._interview, None
        try:
            if interview is not None:
                message = outbox_service.record_reply(self.root, reply, token, interview=True)
            else:
                message = outbox_service.record_reply(self.root, reply, token)
        except Exception:  # le vocal est un confort : il ne casse jamais un tour
            return
        if message is not None:
            self._emit({"type": "voice_message", "message": message})

    def _propose_gestures(self) -> None:
        """L'agent propose « active le pilote » / « coupe le pilote » : le fil en fait un bouton, rien n'est écrit ici."""
        from grimoire.tools import workspace_chat_pilot

        text, self._turn_text = "".join(self._turn_text), []
        self._note_question(text)
        self._record_spoken(text)
        for on in dict.fromkeys(workspace_chat_pilot.proposals(text)):
            self._emit({"type": "pilot_gesture", "on": on})

    def _note_question(self, reply: str) -> None:
        """Tour d'Atelier fini : la question posée par l'agent, avec l'angle ouvert d'après l'état de l'entretien."""
        atelier, self._atelier = self._atelier, None
        if not atelier:
            return
        try:
            from grimoire.tools import workspace_atelier_assistant as assistant

            question, marked = assistant.split_reply(reply)
            if not question:
                return
            if str(atelier.get("geste", "")).startswith("challenger-"):
                return  # un challenge répond par suggestion ou commentaire, pas par une question d'entretien
            view = assistant.entretien_view(self.root, atelier["slug"])
            # L'angle est celui que l'agent a NOMMÉ (dernière ligne `angle: <id>`), accepté s'il est encore ouvert ;
            # sinon la question s'affiche sans angle et les gestes qui en dépendent restent fermés.
            opened = {a["id"]: a for a in view["angles"] if a["state"] == "ouvert"}
            named = opened.get(marked, {})
            self._questions[atelier["slug"]] = {
                "text": question, "angle": str(named.get("id", "")), "title": str(named.get("title", "")),
                "phase": str(named.get("phase", "")),
            }
        except Exception:  # la barre est un confort : un état illisible ne casse jamais le tour
            return

    def _ask(self, request: PermissionRequest) -> str | None:
        """La demande de l'agent, avec l'action entière : ce qu'on ne montre pas, on ne peut pas l'autoriser."""
        call = {"toolCallId": request.tool_call_id, **request.tool_call}
        return self._put_to_person(str(request.request_id), call, request.options)

    def _put_to_person(self, key: str, call: dict[str, Any], options: Sequence[dict[str, str]]) -> str | None:
        """Pose une question à la page et attend : l'option choisie, ou ``None`` (arrêt) — alors rien n'est accordé."""
        ready = threading.Event()
        with self._cond:
            self._decisions.pop(key, None)  # une réponse d'avant, arrivée trop tard, ne vaut pas pour cette question
            self._decision_ready[key] = ready
            if self._stop_asked:
                ready.set()
        if not ready.is_set():
            self._emit({"type": "permission", "request_id": key, "tool_call": call, "options": [dict(o) for o in options]})
            self._announce_permission(call)
        ready.wait()
        with self._cond:
            self._decision_ready.pop(key, None)
            decision = self._decisions.pop(key, "")
        option = _option_for(decision, options)
        self._emit(
            {
                "type": "permission_resolved",
                "request_id": key,
                "outcome": "selected" if option else "cancelled",
                "option_id": option,
            }
        )
        return option

    def _announce_permission(self, call: dict[str, Any]) -> None:
        """En mode vocal, le message parlé de la demande : gabarit fixe, la confirmation reste à l'écran (V5)."""
        from grimoire.voice.safety import announce_permission

        try:
            message = announce_permission(self.root, call)
        except Exception:  # le vocal est un confort : il ne bloque jamais une demande
            return
        if message is not None:
            self._emit({"type": "voice_message", "message": message})

    def decide(self, request_id: str, decision: str) -> dict[str, Any]:
        if decision not in _DECISIONS:
            raise ValueError(f"décision inconnue : {decision!r} (allow_once, allow_always, reject ou explain)")
        with self._cond:
            ready = self._decision_ready.get(str(request_id))
            if ready is None or ready.is_set():
                raise ValueError("aucune demande de permission en attente pour cet identifiant")
            self._decisions[str(request_id)] = decision
            ready.set()
        return {"ok": True}

    def cancel(self) -> dict[str, Any]:
        """Arrête le tour ; si l'agent démarre encore, le message ne partira pas."""
        with self._cond:
            if not self._busy:
                return {"ok": True, "cancelled": False}
            self._stop_asked = True
            client = self._client
            for ready in self._decision_ready.values():
                ready.set()  # sans réponse : rien n'est accordé
        if client is not None:
            with contextlib.suppress(AcpError):  # déjà mort : le tour s'achève de lui-même
                client.cancel()  # `session/cancel` + permissions en attente annulées côté agent
        return {"ok": True, "cancelled": True}

    # ── lecture du flux ──────────────────────────────────────────────────

    def events_after(self, last: int, timeout: float) -> list[dict[str, Any]]:
        self.pull_replies()
        self.pull_questions()
        with self._cond:
            if not any(e["seq"] > last for e in self._log[-1:]):
                self._cond.wait(timeout=timeout)
            return [e for e in self._log if e["seq"] > last]


_conversations: dict[str, Conversation] = {}
_registry_lock = threading.Lock()


def _conversation(root: Path) -> Conversation:
    key = str(Path(root).resolve())
    with _registry_lock:
        conv = _conversations.get(key)
        if conv is None:
            conv = _conversations[key] = Conversation(Path(key))
        return conv


def _restart(root: Path) -> None:
    """Nouvelle conversation : l'ancienne s'efface et son agent s'arrête ; les pages ouvertes passent à la suivante."""
    key = str(Path(root).resolve())
    with _registry_lock:  # lire l'ancienne et poser la nouvelle d'un seul geste : deux demandes n'en laissent pas une orpheline
        old = _conversations.get(key) or Conversation(Path(key))
        old.retire()
        _conversations[key] = Conversation(old.root, after=old)
    old.close()


def shutdown_all() -> None:
    """Arrête les agents de tous les projets (arrêt du serveur, fin des tests)."""
    with _registry_lock:
        convs = list(_conversations.values())
        _conversations.clear()
    for conv in convs:
        conv.close()


def _sse(event: dict[str, Any]) -> bytes:
    return f"id: {event['seq']}\nevent: chat\ndata: {json.dumps(event, ensure_ascii=False)}\n\n".encode()


def chat_stream(
    root: Path,
    query: dict[str, list[str]],
    *,
    clock: Callable[[], float] = time.monotonic,
) -> Generator[bytes, None, None]:
    """Le flux de la conversation de *root* — ne se termine pas ; l'hôte cesse d'itérer au départ de la page."""
    conv = _conversation(root)
    try:
        last = int((query.get("last") or ["0"])[0])
    except ValueError:
        last = 0
    conv.subscribe()
    try:
        yield b"retry: 3000\n\n"
        beat = clock()
        yield _sse({"seq": 0, "type": "hello", "state": conv.state()})
        if last == 0:  # page neuve : le résumé du pilote et ses questions encore posées (le fil, lui, se rejoue)
            for opening in conv.pilot_opening():
                yield _sse(opening)
        while True:
            if conv.retired:
                conv.unsubscribe()
                conv, last = _conversation(root), 0
                conv.subscribe()
                yield _sse({"seq": 0, "type": "hello", "state": conv.state()})
            events = conv.events_after(last, 0.5)
            for event in events:
                last = event["seq"]
                yield _sse(event)
            if events:
                beat = clock()
            elif clock() - beat >= _HEARTBEAT_SECONDS:
                beat = clock()
                yield b": keep-alive\n\n"  # c'est cette écriture qui révèle une page partie
    finally:
        conv.unsubscribe()


#: Posée à la suite d'un message dicté : l'orchestrateur sait que le texte vient d'une reconnaissance vocale.
DICTATION_NOTICE = "(dictée vocale, erreurs de reconnaissance possibles)"


def chat_send(root: Path, body: dict[str, Any]) -> dict[str, Any]:
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text requis : le message ne peut pas être vide")
    from grimoire.voice import dictation as transcriptions

    # Marqueur, jeton de transcription ou texte transcrit à l'instant (#1378) ; le texte part tel quel, mention en plus.
    recognized = transcriptions.recognize(root, body)
    dictation = recognized.dictated
    task_id = body.get("task_id")
    target = body.get("answer_to")
    answer_to = None
    if target is not None:
        if not (isinstance(target, dict) and isinstance(target.get("task_id"), str)
                and isinstance(target.get("question_id"), str)):
            raise ValueError("answer_to : {task_id, question_id} attendus")
        answer_to = (target["task_id"], target["question_id"])
    from grimoire.tools.workspace_atelier_assistant import resolve_context

    # Message tapé depuis l'Atelier : le chantier ouvert (validé ici, drapeau compris) ; hors Atelier, rien ne change.
    context = resolve_context(root, body.get("chantier")) if body.get("chantier") is not None else None
    if context is not None:
        context["geste"] = "libre"
    result = _conversation(root).send(
        text, task_id if isinstance(task_id, str) and task_id else None, answer_to, dictation=dictation,
        context=context, fallback=body.get("fallback") is not False,
    )
    transcriptions.consume(recognized.keys)  # consommées par un envoi accepté seulement : un refus les laisse vivantes
    return result


def chat_permission(root: Path, body: dict[str, Any]) -> dict[str, Any]:
    request_id, decision = body.get("request_id"), body.get("decision")
    if not isinstance(request_id, (str, int)) or not isinstance(decision, str):
        raise ValueError("request_id et decision requis")
    from grimoire.voice.dictation import sent_as_dictation
    from grimoire.voice.safety import VOICE_CANNOT_APPROVE

    if sent_as_dictation(root, body):  # lot V5 : seul le clic à l'écran tranche
        raise ValueError(VOICE_CANNOT_APPROVE)
    return _conversation(root).decide(str(request_id), decision)


def chat_cancel(root: Path, _body: dict[str, Any]) -> dict[str, Any]:
    return _conversation(root).cancel()


def chat_stop(root: Path, _body: dict[str, Any]) -> dict[str, Any]:
    """Termine la conversation (processus de l'agent compris) ; la prochaine démarre à neuf."""
    _restart(root)
    return {"ok": True}


def chat_state(root: Path, _query: dict[str, list[str]]) -> dict[str, Any]:
    return _conversation(root).state()


def chat_hosts(root: Path, query: dict[str, list[str]]) -> dict[str, Any]:
    """Les hôtes que le chat sait parler : disponibles, ou grisés avec leur raison, et celui en vigueur.

    ``quick`` : ce qui est installé et déjà su, sans lancer aucun programme. ``fresh`` : oublie ce qu'on savait (« Réessayer »).
    """
    from grimoire.hosts.acp_hosts import (
        chosen_alias,
        chosen_model,
        clear_probe_cache,
        host_choices,
        offer_of,
        other_usable_hosts,
    )
    from grimoire.hosts.detection import alias_for_host

    if query.get("fresh"):
        clear_probe_cache()
    launch = not query.get("quick")
    mode, _command, reason = chat_mode(root, launch=launch)
    chosen = chosen_alias(root, launch=launch)
    model, effort = chosen_model(root)
    fallback = mode == "kanban" and not chosen and not os.environ.get(AGENT_COMMAND_ENV, "").strip()
    hosts = [c.to_dict() for c in host_choices(root, launch=launch)]  # sonde les agents : leur offre se lit ensuite
    offer = offer_of(chosen)
    return {
        "chosen": chosen,
        "mode": mode,
        "reason": reason,
        # Aucun choix et aucun hôte DU PROJET utilisable : le chat s'est replié sur le Kanban, le cockpit doit le dire.
        "fallback": fallback,
        # Les autres hôtes de la machine qui répondent : proposés comme un choix explicite, jamais pris d'office.
        "offers": (
            [{"alias": alias_for_host(p.host_id), "display_name": p.display_name}
             for p in other_usable_hosts(root, launch=launch)]
            if fallback
            else []
        ),
        "hosts": hosts,
        # Ce que l'agent annonce (vide s'il ne le dit pas), et le modèle qui servira au prochain message.
        "models": [m.to_dict() for m in offer.models],
        "paid_by": offer.paid_by,
        "model": model,
        "effort": effort,
    }


def chat_host(root: Path, body: dict[str, Any]) -> dict[str, Any]:
    """Règle l'agent du chat de ce projet, ou le modèle qu'il emploie.

    ``host`` (``""`` : revenir à l'hôte détecté) arrête l'agent en cours, le suivant ne connaît pas sa session.
    ``model`` et ``effort`` (``""`` : le défaut de l'agent) valent dès le prochain message, conversation gardée.
    """
    from grimoire.hosts.acp_hosts import chosen_alias, set_chosen_alias, set_chosen_model

    alias, model, effort = body.get("host"), body.get("model"), body.get("effort", "")
    if isinstance(alias, str):
        set_chosen_alias(root, alias)
        _conversation(root).change_host(chosen_alias(root, launch=False))
    if isinstance(model, str) and isinstance(effort, str):
        set_chosen_model(root, model, effort)
    elif not isinstance(alias, str):
        raise ValueError("host ou model requis (chaîne vide : le choix par défaut)")
    return chat_hosts(root, {})


atexit.register(shutdown_all)  # les agents ne survivent pas au serveur
