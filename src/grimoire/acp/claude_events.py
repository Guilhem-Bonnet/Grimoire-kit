"""Traduit les messages de ``claude`` (flux JSON) en mises à jour ACP, le seul vocabulaire que la page connaît.

Un petit état par conversation, aucun processus, aucune écriture. Les noms de champs sont
ceux du SDK officiel de Claude Code ; un message inconnu ne donne rien, il ne casse jamais le fil.
"""

from __future__ import annotations

import stat
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

__all__ = ["Grant", "Translator", "failure_text", "lasting_grants", "permission_options"]

Update = dict[str, Any]

#: Nature ACP de chaque outil de Claude Code ; un outil absent (serveur MCP…) est ``other``.
_KINDS = {
    "Read": "read", "NotebookRead": "read",
    "Edit": "edit", "MultiEdit": "edit", "Write": "edit", "NotebookEdit": "edit",
    "Glob": "search", "Grep": "search", "ToolSearch": "search",
    "Bash": "execute", "BashOutput": "execute", "KillShell": "execute", "Monitor": "execute",
    "WebFetch": "fetch", "WebSearch": "fetch",
    "Agent": "think", "Task": "think",
}
_PLAN_TOOL = "TodoWrite"
#: Au-delà, un fichier qui va être remplacé n'est pas montré en entier : on dit seulement qu'il existe.
_SHOWN_BYTES = 200_000

#: Ce que la personne lit quand Claude Code échoue, par nature d'erreur (``error`` d'un message de l'agent).
_FAILURES = {
    "authentication_failed": "Claude Code n'est pas connecté. Ouvre un terminal, lance `claude`, puis tape `/login`.",
    "billing_error": "Claude Code refuse pour une question de paiement ou de crédit. Vérifie ton compte Claude.",
    "rate_limit": "La limite d'utilisation de Claude est atteinte. Réessaie plus tard, ou choisis un autre modèle.",
    "server_error": "Le service de Claude a un problème. Réessaie dans un instant.",
}


def failure_text(result: Mapping[str, Any], nature: str = "") -> str:
    """La phrase à montrer pour un ``result`` en erreur ; le texte de Claude Code suit quand il en donne un."""
    said = " ".join(str(part) for part in (result.get("result"), *(result.get("errors") or ())) if part).strip()
    if "/login" in said:
        nature = "authentication_failed"
    known = _FAILURES.get(nature, "")
    if known:
        return f"{known} ({said})" if said else known
    return f"Claude Code s'est arrêté sur une erreur : {said or result.get('subtype') or 'sans détail'}"


#: Un accord durable : ce que Claude Code propose de retenir, et la même chose dite à la personne.
Grant = tuple[dict[str, Any], str]

#: Jusqu'où vaut un accord durable, selon l'endroit où Claude Code le range.
_SCOPES = {
    "session": " (pendant cette conversation)",
    "localSettings": " (dans ce projet)",
    "projectSettings": " (dans ce projet, pour toute l'équipe)",
    "userSettings": " (dans tous tes projets)",
}


def lasting_grants(suggestions: Sequence[Any]) -> list[Grant]:
    """Les accords durables que l'on sait dire en clair ; un accord qu'on ne saurait pas nommer n'est jamais donné."""
    named = [(s, _spelled_out(s)) for s in suggestions if isinstance(s, dict)]
    return [(s, f"{text}{_SCOPES.get(str(s.get('destination')), '')}") for s, text in named if text]


def _spelled_out(suggestion: Mapping[str, Any]) -> str:
    match suggestion.get("type"):
        case "addRules" if suggestion.get("behavior") == "allow":
            rules = suggestion.get("rules") or ()
            if rules and all(isinstance(rule, dict) and rule.get("toolName") for rule in rules):
                return f"autoriser {', '.join(_rule(rule) for rule in rules)}"
        case "addDirectories" if suggestion.get("directories"):
            return f"donner accès à {', '.join(str(folder) for folder in suggestion['directories'])}"
        case "setMode" if suggestion.get("mode") == "acceptEdits":
            return "accepter les modifications de fichiers"
    return ""


def _rule(rule: Mapping[str, Any]) -> str:
    return f"{rule['toolName']}({rule['ruleContent']})" if rule.get("ruleContent") else str(rule["toolName"])


def permission_options(grants: Sequence[Grant]) -> list[dict[str, str]]:
    """Les choix offerts à la personne ; « toujours » nomme exactement ce qu'il accorde, ou n'est pas proposé."""
    options = [{"optionId": "allow_once", "name": "Autoriser une fois", "kind": "allow_once"}]
    if grants:
        name = f"Toujours {' ; '.join(text for _, text in grants)}"
        options.append({"optionId": "allow_always", "name": name, "kind": "allow_always"})
    options.append({"optionId": "reject_once", "name": "Refuser", "kind": "reject_once"})
    return options


class Translator:
    """Une conversation ``claude`` vue par ACP : quel message est en train d'arriver, quels outils sont un plan."""

    def __init__(self, cwd: Path) -> None:
        self._cwd = cwd
        self._streaming = ""  # message diffusé morceau par morceau : son texte complet ne se répète pas
        self._hidden: set[str] = set()  # outils montrés autrement qu'en appel (la liste de tâches)
        self._spent = 0.0
        self._overage = False  # l'abonnement est épuisé et la suite se paie : Claude Code le dit avec ses limites
        self.failure = ""  # nature de la dernière erreur annoncée par l'agent

    def updates(self, message: Mapping[str, Any]) -> Iterator[Update]:
        if message.get("parent_tool_use_id"):
            return  # un sous-agent travaille : son texte n'est pas celui de l'interlocuteur
        match message.get("type"):
            case "stream_event":
                yield from self._stream(message.get("event") or {})
            case "assistant":
                self.failure = str(message.get("error") or "")
                yield from self._assistant(message.get("message") or {})
            case "user":
                yield from self._tool_results(message.get("message") or {})
            case "system" if message.get("subtype") == "init":
                yield {"sessionUpdate": "current_model_update", "model": str(message.get("model") or "")}
            case "rate_limit_event":
                info = message.get("rate_limit_info") or {}
                self._overage = info.get("isUsingOverage") is True
                yield _limits(info)
            case "result":
                yield self._usage(message)

    # ── texte ────────────────────────────────────────────────────────────

    def _stream(self, event: Mapping[str, Any]) -> Iterator[Update]:
        match event.get("type"):
            case "message_start":
                self._streaming = str((event.get("message") or {}).get("id") or "")
            case "content_block_start":
                block = event.get("content_block") or {}
                if block.get("type") == "tool_use" and block.get("name") != _PLAN_TOOL:
                    # L'outil est annoncé avant ses paramètres : une longue écriture ne laisse pas un écran muet.
                    yield {"sessionUpdate": "tool_call", "status": "pending", **self._tool(block)}
            case "content_block_delta":
                delta = event.get("delta") or {}
                if text := delta.get("text"):
                    yield _chunk("agent_message_chunk", text)
                elif thought := delta.get("thinking"):
                    yield _chunk("agent_thought_chunk", thought)

    def _assistant(self, message: Mapping[str, Any]) -> Iterator[Update]:
        streamed = bool(self._streaming) and message.get("id") == self._streaming
        for block in _blocks(message):
            match block.get("type"):
                case "text" if not streamed and block.get("text"):
                    yield _chunk("agent_message_chunk", block["text"])
                case "thinking" if not streamed and block.get("thinking"):
                    yield _chunk("agent_thought_chunk", block["thinking"])
                case "tool_use" if block.get("name") == _PLAN_TOOL:
                    self._hidden.add(str(block.get("id")))
                    yield _plan(block.get("input") or {})
                case "tool_use":
                    kind = "tool_call_update" if streamed else "tool_call"
                    yield {"sessionUpdate": kind, "status": "in_progress", **self._tool(block)}

    # ── outils ───────────────────────────────────────────────────────────

    def tool_call(self, name: str, tool_input: Mapping[str, Any], tool_use_id: str) -> Update:
        """L'appel tel que la demande de permission le montre : si un fichier va être remplacé, ce qu'il perd s'y lit aussi."""
        call = self._tool({"name": name, "input": tool_input, "id": tool_use_id})
        target = self._cwd / str(tool_input.get("file_path") or "")
        if name == "Write" and "content" in call and _may_exist(target):
            call["replaces"] = True
            call["content"][0]["oldText"] = self._current_text(target)
        return call

    def _current_text(self, path: Path) -> str | None:
        """Le texte d'un fichier du projet, ou ``None`` s'il ne se montre pas : ailleurs, trop gros, ou pas du texte."""
        try:
            if path.resolve().is_relative_to(self._cwd) and path.stat().st_size <= _SHOWN_BYTES:
                return path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            pass
        return None

    def _tool(self, block: Mapping[str, Any]) -> Update:
        name, given = str(block.get("name") or "outil"), block.get("input") or {}
        path = str(given.get("file_path") or given.get("notebook_path") or given.get("path") or "")
        call: Update = {
            "toolCallId": str(block.get("id") or ""),
            "title": self._title(name, given, self._relative(path)),
            "kind": _KINDS.get(name, "other"),
            "toolName": name,
        }
        if given:
            call["rawInput"] = dict(given)
        if path:
            call["locations"] = [{"path": self._relative(path)}]
        if name == "Edit" and "new_string" in given:
            call["content"] = [_diff(self._relative(path), given.get("old_string"), given["new_string"])]
        elif name == "Write" and "content" in given:
            call["content"] = [_diff(self._relative(path), None, given["content"])]
        return call

    def _relative(self, path: str) -> str:
        try:
            return Path(path).relative_to(self._cwd).as_posix() if path else ""
        except ValueError:
            return path

    @staticmethod
    def _title(name: str, given: Mapping[str, Any], path: str) -> str:
        match name:
            case "Read" | "NotebookRead":
                return f"Lire {path}".strip()
            case "Edit" | "MultiEdit" | "NotebookEdit":
                return f"Modifier {path}".strip()
            case "Write":
                return f"Écrire {path}".strip()
            case "Bash":
                return str(given.get("description") or given.get("command") or "Lancer une commande")
            case "Glob" | "Grep":
                return f"Chercher {given.get('pattern') or ''}".strip()
            case "WebFetch":
                return f"Lire {given.get('url') or 'une page web'}"
            case "WebSearch":
                return f"Chercher sur le web {given.get('query') or ''}".strip()
            case "Agent" | "Task":
                return f"Confier à un assistant : {given.get('description') or 'une partie du travail'}"
        if name.startswith("mcp__"):
            server, _, tool = name.removeprefix("mcp__").partition("__")
            return f"{server} : {tool.replace('_', ' ')}"
        return name

    def _tool_results(self, message: Mapping[str, Any]) -> Iterator[Update]:
        for block in _blocks(message):
            call_id = str(block.get("tool_use_id") or "")
            if block.get("type") != "tool_result" or call_id in self._hidden:
                continue
            text = _result_text(block.get("content"))
            update: Update = {
                "sessionUpdate": "tool_call_update",
                "toolCallId": call_id,
                "status": "failed" if block.get("is_error") else "completed",
            }
            if text:
                update["rawOutput"] = text
            yield update

    # ── consommation ─────────────────────────────────────────────────────

    def _usage(self, result: Mapping[str, Any]) -> Update:
        """Les jetons du tour et son coût ; ``total_cost_usd`` cumule la session, on n'en montre que la hausse."""
        total = result.get("total_cost_usd")
        cost = None
        if isinstance(total, int | float):
            cost = float(total) - self._spent if total >= self._spent else float(total)
            self._spent = float(total)
        usage = result.get("usage") or {}
        update: Update = {
            "sessionUpdate": "usage_update",
            "tokens": {
                "input": _count(usage, "input_tokens"),
                "cache_write": _count(usage, "cache_creation_input_tokens"),
                "cache_read": _count(usage, "cache_read_input_tokens"),
                "output": _count(usage, "output_tokens"),
            },
        }
        if cost is not None:
            update["cost"] = {"amount": round(cost, 6), "currency": "USD"}
        if self._overage:
            update["overage"] = True
        return update


def _chunk(kind: str, text: str) -> Update:
    return {"sessionUpdate": kind, "content": {"type": "text", "text": text}}


def _blocks(message: Mapping[str, Any]) -> list[dict[str, Any]]:
    content = message.get("content")
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _diff(path: str, old: Any, new: Any) -> dict[str, Any]:
    return {"type": "diff", "path": path, "oldText": None if old is None else str(old), "newText": str(new)}


def _plan(given: Mapping[str, Any]) -> Update:
    entries = [
        {"content": str(todo.get("content") or ""), "priority": "medium", "status": str(todo.get("status") or "pending")}
        for todo in given.get("todos") or ()
        if isinstance(todo, dict)
    ]
    return {"sessionUpdate": "plan", "entries": entries}


def _may_exist(path: Path) -> bool:
    """Un fichier est-il déjà là ? Oui aussi quand le système refuse de le dire (dossier fermé) : on annonce alors le pire."""
    try:
        return stat.S_ISREG(path.stat().st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except (OSError, ValueError):
        return True


def _result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(str(part["text"]) for part in content if isinstance(part, dict) and part.get("text"))


def _limits(info: Mapping[str, Any]) -> Update:
    return {
        "sessionUpdate": "limits_update",
        "status": info.get("status"),
        "window": info.get("rateLimitType"),
        "resets_at": info.get("resetsAt"),
        "utilization": info.get("utilization"),
        "overage": info.get("isUsingOverage") is True,
    }


def _count(usage: Mapping[str, Any], key: str) -> int:
    value = usage.get(key)
    return value if isinstance(value, int) else 0
