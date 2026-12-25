"""Tailles de contexte : la table datée, ou « inconnu » — jamais la fenêtre d'un voisin.

Les anciens context_router et context_guard portaient chacun une copie privée
de la table (issue #39). Ensuite, l'appariement par préfixe a donné 200 000
jetons à des modèles qui en ont un million, et 32 000 à tout « mistral-… ».
"""

from __future__ import annotations

import pytest

from grimoire.tools.model_windows import resolve_window


@pytest.mark.parametrize(
    ("model", "window"),
    [
        ("claude-opus-5-6", 1_000_000),
        ("claude-sonnet-4.6", 1_000_000),
        ("claude-haiku-4.5-20251001", 200_000),
        ("claude-opus-4-5", 200_000),
        (" Sonnet ", 1_000_000),  # alias de la CLI
        ("gpt-6.2-sol", 1_050_000),
        ("grok-4.7", 500_000),
        ("deepseek-flash", 1_000_000),
        ("claude-opus-4-5[1m]", 1_000_000),
        ("claude-sonnet-4-5-1m", 1_000_000),
    ],
)
def test_listed_models_have_their_published_window(model: str, window: int) -> None:
    assert resolve_window(model) == window


@pytest.mark.parametrize("model", ["totally-unknown-model", "claude-opus-9", "mistral-5-nano", "gpt-6-9", "claude"])
def test_unknown_model_has_no_window(model: str) -> None:
    assert resolve_window(model) is None


def test_no_model_keeps_a_planning_default() -> None:
    assert resolve_window(None) == 200_000
    assert resolve_window("") == 200_000
