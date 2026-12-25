"""La table datée des modèles : contexte et prix, lue par le coût et les fenêtres.

Chaque valeur vient de la page de l'éditeur citée sur sa ligne, lue à la date
:data:`AS_OF`. ``None`` veut dire « non retrouvé sur la page » ou « pas un seul
chiffre » (tarif selon l'heure ou qui change à date fixe) : jamais une estimation.
Les clés sont des identifiants normalisés, voir :func:`normalize_model_id`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

AS_OF = date(2026, 12, 24)

ANTHROPIC_URL = "https://platform.claude.com/docs/en/about-claude/pricing"
ANTHROPIC_CONTEXT_URL = "https://platform.claude.com/docs/en/models/overview"
OPENAI_URL = "https://developers.openai.com/api/docs/pricing.md"
GOOGLE_URL = "https://aistudio.google.com/docs/pricing"
XAI_URL = "https://docs.grok.com/developers/models.md"
DEEPSEEK_URL = "https://api-docs.deepseek.com/quick_start/pricing"

_DATE_SUFFIX = re.compile(r"-\d{8}$")


@dataclass(frozen=True, slots=True)
class Model:
    """Un modèle : contexte en jetons, prix en $ par million de jetons."""

    url: str
    context: int | None = None
    price_in: float | None = None
    price_out: float | None = None
    cache_read: float | None = None
    #: ``(seuil, entrée, sortie, lecture)`` : tarif d'un prompt de plus de *seuil* jetons.
    long: tuple[int, float, float, float] | None = None


def _claude(context: int, price_in: float, price_out: float, cache_read: float,
            long: tuple[int, float, float, float] | None = None) -> Model:
    return Model(ANTHROPIC_URL, context, price_in, price_out, cache_read, long)


def _gpt(price_in: float, price_out: float, cache_read: float, *,
         context: int | None = None, long: tuple[int, float, float, float] | None = None) -> Model:
    return Model(OPENAI_URL, context, price_in, price_out, cache_read, long)


def _gemini(price_in: float | None = None, price_out: float | None = None, cache_read: float | None = None, *,
            context: int | None = None, long: tuple[int, float, float, float] | None = None) -> Model:
    return Model(GOOGLE_URL, context, price_in, price_out, cache_read, long)


def _grok(context: int, price_in: float, price_out: float, cache_read: float) -> Model:
    # xAI double le tarif dès que le prompt atteint 200 000 jetons.
    return Model(XAI_URL, context, price_in, price_out, cache_read,
                 (199_999, price_in * 2, price_out * 2, cache_read * 2))


_M = 1_000_000
_GPT_LONG = 272_000

# Ordre : plus récent d'abord dans chaque famille Claude (les alias en dépendent).
MODELS: dict[str, Model] = {
    # Anthropic — contextes lus sur ANTHROPIC_CONTEXT_URL.
    "opus-5-6": _claude(_M, 4.0, 20.0, 0.20),
    "opus-5-5": _claude(_M, 4.0, 20.0, 0.20),
    "opus-5": _claude(_M, 5.0, 25.0, 0.50),
    "opus-4-8": _claude(_M, 5.0, 25.0, 0.50),
    "opus-4-7": _claude(_M, 5.0, 25.0, 0.50),
    "opus-4-6": _claude(_M, 5.0, 25.0, 0.50),
    "opus-4-5": _claude(200_000, 5.0, 25.0, 0.50),
    "opus-4-1": _claude(200_000, 15.0, 75.0, 1.50),
    "opus-4": _claude(200_000, 15.0, 75.0, 1.50),
    "sonnet-5-6": _claude(_M, 2.0, 10.0, 0.10),
    "sonnet-5-5": _claude(_M, 2.0, 10.0, 0.10),
    "sonnet-5": _claude(_M, 2.0, 10.0, 0.20),
    "sonnet-4-6": _claude(_M, 3.0, 15.0, 0.30),
    "sonnet-4-5": _claude(200_000, 3.0, 15.0, 0.30),
    "sonnet-4": _claude(200_000, 3.0, 15.0, 0.30),
    "haiku-5-5": _claude(_M, 0.10, 0.50, 0.01, (100_000, 0.50, 2.50, 0.05)),
    "haiku-4-5": _claude(200_000, 1.0, 5.0, 0.10),
    "fable-5-2": _claude(_M, 8.0, 40.0, 0.20),
    "fable-5-1": _claude(_M, 10.0, 50.0, 0.25),
    "fable-5": _claude(_M, 10.0, 50.0, 1.0),
    # OpenAI — contexte publié pour les quatre modèles phares seulement.
    "gpt-6-3-astra": _gpt(8.0, 40.0, 0.40, context=1_050_000, long=(_GPT_LONG, 16.0, 60.0, 0.80)),
    "gpt-6-2-sol": _gpt(2.0, 10.0, 0.10, context=1_050_000, long=(_GPT_LONG, 4.0, 15.0, 0.20)),
    "gpt-6-1-terra": _gpt(1.0, 5.0, 0.05, context=1_050_000, long=(_GPT_LONG, 2.0, 7.50, 0.10)),
    "gpt-6-luna": _gpt(0.10, 0.50, 0.01, context=1_050_000, long=(_GPT_LONG, 0.20, 0.75, 0.02)),
    "gpt-6-2-astra": _gpt(8.0, 40.0, 0.40, long=(_GPT_LONG, 16.0, 60.0, 0.80)),
    "gpt-6-astra": _gpt(10.0, 50.0, 1.0, long=(_GPT_LONG, 20.0, 75.0, 2.0)),
    "gpt-6-1-sol": _gpt(2.0, 10.0, 0.10, long=(_GPT_LONG, 4.0, 15.0, 0.20)),
    "gpt-6-sol": _gpt(2.0, 10.0, 0.20, long=(_GPT_LONG, 4.0, 15.0, 0.40)),
    "gpt-5-6-sol": _gpt(5.0, 30.0, 0.50, long=(_GPT_LONG, 10.0, 45.0, 1.0)),
    "gpt-5-6-terra": _gpt(2.0, 12.0, 0.20, long=(_GPT_LONG, 4.0, 18.0, 0.40)),
    "gpt-5-6-luna": _gpt(0.20, 1.20, 0.02, long=(_GPT_LONG, 0.40, 1.80, 0.04)),
    "gpt-5-5": _gpt(5.0, 30.0, 0.50, long=(_GPT_LONG - 1, 10.0, 45.0, 1.0)),
    "gpt-5-4": _gpt(2.50, 15.0, 0.25, long=(_GPT_LONG - 1, 5.0, 22.50, 0.50)),
    "gpt-5-4-mini": _gpt(0.75, 4.50, 0.075),
    "gpt-5-4-nano": _gpt(0.20, 1.25, 0.02),
    "gpt-5-2": _gpt(1.75, 14.0, 0.175),
    "gpt-5-1": _gpt(1.25, 10.0, 0.125),
    "gpt-4-1": _gpt(2.0, 8.0, 0.50),
    "gpt-4-1-mini": _gpt(0.40, 1.60, 0.10),
    "gpt-4o": _gpt(2.50, 10.0, 1.25),
    "gpt-4o-mini": _gpt(0.15, 0.60, 0.075),
    # Google — 3.8 Flash double au 1er janvier 2027 : pas de prix unique à écrire.
    "gemini-4-carbon": _gemini(4.0, 20.0, 0.20),
    "gemini-4-neon": _gemini(3.0, 15.0, 0.15, context=_M),
    "gemini-4-hydrogen": _gemini(1.50, 7.50, 0.075, context=_M),
    "gemini-helium": _gemini(1.50, 7.50, 0.075, context=_M),
    "gemini-3-8-flash": _gemini(),
    "gemini-3-5-flash-lite": _gemini(0.30, 2.50, 0.03),
    "gemini-3-1-pro-preview": _gemini(2.0, 12.0, 0.20, long=(200_000, 4.0, 18.0, 0.40)),
    "gemini-3-1-flash-lite": _gemini(0.25, 1.50, 0.025),
    "gemini-3-flash-preview": _gemini(0.50, 3.0, 0.05),
    "gemini-2-5-flash-lite": _gemini(0.10, 0.40, 0.01),
    # xAI
    "grok-4-7": _grok(500_000, 2.0, 6.0, 0.50),
    "grok-4-6": _grok(500_000, 2.0, 6.0, 0.50),
    "grok-4-5": _grok(500_000, 2.0, 6.0, 0.30),
    "grok-4-3": _grok(_M, 1.25, 2.50, 0.20),
    # DeepSeek — deux tarifs selon l'heure (pointe en semaine) : prix non chiffré.
    "deepseek-flash": Model(DEEPSEEK_URL, _M),
    "deepseek-v4-pro": Model(DEEPSEEK_URL, _M),
}


def normalize_model_id(model: str) -> str:
    """``claude-haiku-4.5-20251001[1m]`` → ``haiku-4-5`` : version exacte, sans famille."""
    key = model.strip().lower().split("[", 1)[0].replace(".", "-")
    key = key.removeprefix("claude-")
    return _DATE_SUFFIX.sub("", key)


def family_aliases() -> dict[str, str]:
    """Alias (``opus``) → version la plus récente de la table : le nom que la CLI Claude comprend."""
    return {f: next(key for key in MODELS if key.startswith(f"{f}-")) for f in ("opus", "sonnet", "haiku")}
