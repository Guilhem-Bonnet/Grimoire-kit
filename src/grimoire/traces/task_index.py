"""Les traces par tâche, telles que les lisent le board et la vue « attention ».

La lecture et le cache sont ceux de :mod:`grimoire.traces.journal_cache` : le journal
n'est lu et gardé qu'une fois pour les deux vues. Seules les traces qui portent un
``task_id`` sont regroupées.
"""

from __future__ import annotations

from grimoire.traces.journal_cache import load_traces_by_task as traces_by_task

__all__ = ["traces_by_task"]
