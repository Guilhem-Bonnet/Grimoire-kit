"""Ce que le Mission Ledger d'un projet dit des sessions : rôle, tâche, PR.

Sorti de ``workspace_fleet_live`` (qui l'importe) : la vue « Flotte en direct » et la page « Dépenses » lisent les
mêmes lancements.
"""

from __future__ import annotations

import contextlib
import hashlib
import re
from pathlib import Path
from typing import Any

#: Une PR liée dans la description ou une consigne.
_PR_URL_RE = re.compile(r"github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/(\d+)", re.IGNORECASE)


def _text(value: Any) -> str:
    """Une chaîne du journal, encodable en UTF-8 strict (même règle que ``workspace_fleet_live``)."""
    return value.encode("utf-8", "replace").decode("utf-8") if isinstance(value, str) else ""


class _Ledger:
    """Ce que le Mission Ledger d'un projet dit des sessions, lu une fois par vue."""

    def __init__(self, root: Path) -> None:
        self.tasks: dict[str, Any] = {}
        self.launched: dict[str, tuple[str, dict[str, Any]]] = {}
        self.digests: dict[str, tuple[str, str]] = {}
        self.claims: dict[str, str] = {}
        self.prs: dict[str, int] = {}
        #: Empreintes des arbitres : hors de ``digests``, pour que la réponse de « Flotte en direct » ne change pas.
        self.arbiters: set[str] = set()
        #: Vrai si le journal des lancements existe et n'a pas pu être lu.
        self.failed = False
        self.extra_prs: dict[str, tuple[int | None, str | None]] = {}
        self._repo: str | None = None
        self._repo_read = False
        self._root = root
        self._load()

    def _load(self) -> None:
        from grimoire.missions.service import TaskService

        self.failed = True
        with contextlib.suppress(Exception):
            service = TaskService(self._root)
            if not service.has_ledger:
                self.failed = False
                return
            self.tasks = {task.id: task for task in service.list_tasks()}
            for event in service.ledger.list_events():
                payload = event.payload if isinstance(event.payload, dict) else {}
                if event.event_type == "task.session_launched":
                    session_id = _text(payload.get("session_id"))
                    if session_id:
                        self.launched[session_id] = (event.entity_id, payload)
                elif event.event_type in ("task.review_launched", "orchestrator.session_launched"):
                    digest = _text(payload.get("session_sha256"))
                    if digest:
                        role = "reviewer" if event.event_type == "task.review_launched" else "orchestrator"
                        self.digests[digest] = (role, event.entity_id)
                elif event.event_type == "task.arbitration_launched":
                    self.arbiters.add(_text(payload.get("session_sha256")))
                elif event.event_type in ("task.merged", "task.merged_externally", "task.merge_requested"):
                    number = payload.get("pr")
                    if isinstance(number, int) and not isinstance(number, bool) and number > 0:
                        self.prs[event.entity_id] = number
            self.failed = False
        for task_id, task in self.tasks.items():
            claim = getattr(task, "claim", None)
            session_id = _text(getattr(claim, "session_id", "")) if claim is not None else ""
            if session_id:
                self.claims[session_id] = task_id
            extra = getattr(task, "extra", None)
            if isinstance(extra, dict):
                number, url = _extra_pr(extra)
                if number or url:
                    self.extra_prs[task_id] = (number, url)

    def launched_by_kit(self, session_id: str) -> bool:
        """Grimoire a lancé cette session (un claim n'est pas un lancement : une personne aussi en prend)."""
        if session_id in self.launched:
            return True
        digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()
        return digest in self.digests or digest in self.arbiters

    def role_and_task(self, session_id: str) -> tuple[str | None, Any]:
        launched = self.launched.get(session_id)
        if launched is not None:
            return "worker", self.tasks.get(launched[0])
        digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()
        known = self.digests.get(digest)
        if known is not None:
            return known[0], self.tasks.get(known[1])
        claimed = self.claims.get(session_id)
        return None, self.tasks.get(claimed) if claimed else None

    def launch_payload(self, task_id: str | None) -> dict[str, Any]:
        if not task_id:
            return {}
        for tid, payload in self.launched.values():
            if tid == task_id:
                return payload
        return {}

    def _repository(self) -> str:
        if self._repo_read:
            return self._repo or ""
        self._repo_read = True
        with contextlib.suppress(Exception):
            from grimoire.missions.ci_slots import ci_repository

            self._repo = ci_repository(self._root, self._root)
        return self._repo or ""

    def pr_of(self, task: Any) -> dict[str, Any] | None:
        if task is None:
            return None
        task_id = task.id
        number, url = self.extra_prs.get(task_id, (None, None))
        if number is None and url is None:
            number = self.prs.get(task_id)
        if number is None and url is None:
            number, url = _description_pr(task)
        if number is None and url is None:
            return None
        if url is None and number is not None:
            repository = self._repository()
            if repository:
                url = f"https://github.com/{repository}/pull/{number}"
        return {"number": number, "url": url}


def _extra_pr(extra: dict[str, Any]) -> tuple[int | None, str | None]:
    """``(numéro, url)`` lus dans ``task.extra``, sans deviner ce qui n'y est pas."""
    number: int | None = None
    url: str | None = None
    for key in ("pr", "pull_request", "pr_url"):
        value = extra.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            number = value
        elif isinstance(value, str) and value.strip():
            if value.strip().isdigit():
                number = int(value.strip())
            elif value.startswith(("http://", "https://")):
                url = value.strip()
    return number, url


def _description_pr(task: Any) -> tuple[int | None, str | None]:
    texts = [str(getattr(task, "description", "") or "")]
    for directive in getattr(task, "directives", ()) or ():
        texts.append(str(getattr(directive, "text", "") or ""))
    for text in texts:
        matches = list(_PR_URL_RE.finditer(text))
        if matches:
            last = matches[-1]
            return int(last.group(2)), last.group(0) if last.group(0).startswith("http") else f"https://{last.group(0)}"
    return None, None
