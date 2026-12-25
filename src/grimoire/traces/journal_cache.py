"""Le seul lecteur du journal des traces : relire seulement ce qui s'y est ajouté.

Le journal ne fait que s'ajouter des lignes (``TraceLedger._write_line``) ; le relire en entier coûte des secondes
de CPU et, gardé deux fois, des centaines de Mo (116 000 traces sur un poste réel). Par journal, le processus garde
la liste des traces et leur regroupement par tâche, sur les mêmes objets, avec l'endroit où la lecture s'est
arrêtée. La réponse est la même qu'une relecture complète : le cache est abandonné, et le journal relu en entier,
dès que le fichier a changé d'inode, rétréci, ou que les octets juste avant le point de reprise ne sont plus ceux
qu'on a lus. Seules les lignes terminées par un saut de ligne sont retenues ; une ligne finale sans saut de ligne
est rendue dans la liste (pas dans le regroupement) et relue ensuite. Une ligne abîmée est sautée.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

from grimoire.traces.schemas import TraceRecord

__all__ = ["load_trace_journal", "load_traces_by_task"]


@dataclass(slots=True)
class _Journal:
    """Ce qui a été retenu d'un journal, et jusqu'où il a été lu."""

    lock: threading.Lock = field(default_factory=threading.Lock)
    file_id: tuple[int, int] = (0, 0)
    #: Octets déjà consommés : toujours en fin de ligne complète.
    offset: int = 0
    #: Les derniers octets consommés, pour reconnaître le même fichier au prochain appel.
    guard: bytes = b""
    records: list[TraceRecord] = field(default_factory=list)
    by_task: dict[str, list[TraceRecord]] = field(default_factory=dict)


#: Ne protège que le registre ; chaque journal a son verrou, tenu pendant sa lecture.
_LOCK = threading.Lock()
_CACHE: dict[str, _Journal] = {}
#: Un cockpit suit plusieurs projets : 8 journaux gardés, le moins récemment lu sort.
_CACHE_MAX = 8
_GUARD_BYTES = 64
#: Champs qui répètent quelques milliers de valeurs sur des dizaines de milliers de traces.
_REPEATED = (
    "run_id",
    "workflow_instance_id",
    "mission_id",
    "task_id",
    "recipe_id",
    "schema_version",
    "agent_id",
    "host_id",
    "model",
)


def clear() -> None:
    """Oublie les journaux gardés (tests)."""
    with _LOCK:
        _CACHE.clear()


def _share(record: TraceRecord, seen: dict[object, object]) -> None:
    """Fait pointer les valeurs répétées de *record* sur un exemplaire commun (``intern`` ne retient rien)."""
    for name in _REPEATED:
        value = getattr(record, name)
        if type(value) is str:
            object.__setattr__(record, name, sys.intern(value))
    object.__setattr__(record, "tags", tuple(sys.intern(t) if type(t) is str else t for t in record.tags))
    for name in ("tags", "evidence_refs", "token_usage"):
        value = getattr(record, name)
        try:  # pas de ``suppress`` : appelé trois fois par ligne
            object.__setattr__(record, name, seen.setdefault(value, value))
        except TypeError:
            continue  # un élément non hachable : la valeur reste la sienne


def _parse(raw: bytes, seen: dict[object, object]) -> TraceRecord | None:
    """La trace d'une ligne, ou ``None`` : vide, octets invalides, pas un objet, champ du mauvais type."""
    try:
        line = raw.decode("utf-8").strip()
        if not line:
            return None
        record = TraceRecord.from_dict(json.loads(line))
        hash(record.task_id)  # une clé de regroupement impossible rend la ligne abîmée
    except (ValueError, KeyError, AttributeError, TypeError, OverflowError):
        return None
    _share(record, seen)
    return record


def _prefix_unchanged(fh: BinaryIO, journal: _Journal, info: os.stat_result) -> bool:
    """Vrai si le fichier ouvert est celui déjà lu et n'a fait que s'allonger depuis ``journal.offset``."""
    if (info.st_dev, info.st_ino) != journal.file_id or info.st_size < journal.offset:
        return False
    fh.seek(journal.offset - len(journal.guard))
    return fh.read(len(journal.guard)) == journal.guard


def _refresh(journal: _Journal, fh: BinaryIO) -> list[TraceRecord]:
    """Met *journal* à jour, ligne à ligne ; rend la trace de la ligne finale en cours d'écriture, s'il y en a une."""
    info = os.fstat(fh.fileno())
    if not _prefix_unchanged(fh, journal, info):
        journal.file_id = (info.st_dev, info.st_ino)
        journal.offset, journal.guard, journal.records, journal.by_task = 0, b"", [], {}
    fh.seek(journal.offset)
    seen: dict[object, object] = {}  # le temps de cette lecture seulement
    for raw in fh:
        record = _parse(raw, seen)
        if not raw.endswith(b"\n"):
            return [] if record is None else [record]
        if record is not None:
            journal.records.append(record)
            if record.task_id:
                journal.by_task.setdefault(record.task_id, []).append(record)
        journal.offset += len(raw)
        journal.guard = (journal.guard + raw[-_GUARD_BYTES:])[-_GUARD_BYTES:]
    return []


def _read[T](path: Path, view: Callable[[_Journal, list[TraceRecord]], T]) -> T:
    """*view* du journal *path* mis à jour, sous son verrou ; un journal absent est vide, et oublié."""
    key = str(path.resolve())
    with _LOCK:
        journal = _CACHE.pop(key, None) or _Journal()
        if path.exists():
            _CACHE[key] = journal  # en tête des plus récemment lus
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.pop(next(iter(_CACHE)))
    with journal.lock:
        try:
            with open(path, "rb") as fh:
                return view(journal, _refresh(journal, fh))
        except FileNotFoundError:
            return view(_Journal(), [])


def load_trace_journal(path: Path) -> list[TraceRecord]:
    """Toutes les traces du journal *path*, relues seulement là où il a grandi (liste neuve à chaque appel)."""
    return _read(path, lambda journal, tail: [*journal.records, *tail])


def load_traces_by_task(path: Path) -> dict[str, list[TraceRecord]]:
    """``task_id`` → traces complètes du journal *path* (dictionnaire et listes neufs, traces partagées)."""
    return _read(path, lambda journal, _tail: {task: list(traces) for task, traces in journal.by_task.items()})
