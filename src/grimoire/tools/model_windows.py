"""Tailles de contexte, tirées de la table :mod:`grimoire.tools.model_catalog`.

Un identifiant que la table ne connaît pas n'a pas de fenêtre (``None``) : en
emprunter une à un voisin faussait les budgets d'un facteur cinq et plus.
Ces valeurs servent à la planification locale, jamais à un appel fournisseur.
"""

from __future__ import annotations

from grimoire.tools.model_catalog import MODELS, family_aliases, normalize_model_id

MODEL_WINDOWS: dict[str, int] = {key: m.context for key, m in MODELS.items() if m.context is not None}

#: Hypothèse de planification quand aucun modèle n'est demandé.
DEFAULT_WINDOW = 200_000

#: Marqueurs explicites d'une variante à contexte long (``claude-opus-4-5[1m]``).
_LONG_CONTEXT_MARKERS = ("[1m]", "-1m", ":1m")
_LONG_CONTEXT_WINDOW = 1_000_000


def resolve_window(model: str | None) -> int | None:
    """Fenêtre de *model* ; :data:`DEFAULT_WINDOW` sans modèle, ``None`` s'il est inconnu."""
    if not model:
        return DEFAULT_WINDOW
    name = model.strip().lower()
    if any(marker in name for marker in _LONG_CONTEXT_MARKERS):
        return _LONG_CONTEXT_WINDOW
    return MODEL_WINDOWS.get(family_aliases().get(name) or normalize_model_id(name))
