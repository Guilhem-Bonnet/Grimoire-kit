"""Modèle de coût calibré — source de vérité unique du contexte.

Avant cette tranche (SPEC-ingenierie-contexte, C2 « enforcement calibré »), la
table de coût vivait en dur dans ``web/bp2-cost.js`` (« hypothèses ») et la
simulation de pression utilisait une constante plate. Ce module centralise le
modèle côté serveur pour que **le design (vue COÛT), la simulation de pression,
le Gate(budget) et l'assertion d'éval ``cost-under`` lisent le même coût** —
une seule source de vérité, exposée par ``/api/cost-model``.

Les prix et les fenêtres de contexte proviennent de la table datée
:mod:`grimoire.tools.model_catalog` (source unique). Les estimations par pattern
(k-tokens) conservent leurs valeurs historiques de ``bp2-cost.js``. Ce sont des
ordres de grandeur de planification locale, jamais une facture.
"""

from __future__ import annotations

import math
from datetime import date
from typing import Any

from grimoire.tools import model_catalog
from grimoire.tools.model_catalog import MODELS, normalize_model_id
from grimoire.tools.model_windows import MODEL_WINDOWS, resolve_window

COST_MODEL_SCHEMA_VERSION = "grimoire-cost-model/v1"

# Les tarifs viennent de la table datée. Une version non listée n'a pas de tarif
# (``rate_for`` rend None) : jamais de repli sur une famille ni sur un voisin.
RATE_CARD_SOURCE = model_catalog.ANTHROPIC_URL
RATE_CARD_AS_OF = model_catalog.AS_OF
RATE_CARD_MAX_AGE_DAYS = 120

# Coût par pattern du catalogue : k-tokens ``{in, out, runs}`` par run complet.
# Valeurs historiques portées telles quelles depuis web/bp2-cost.js.
PATTERN_COST: dict[str, dict[str, float]] = {
    "ORC-02": {"in": 2.4, "out": 1.2, "runs": 1},
    "ORC-01": {"in": 4.5, "out": 2.4, "runs": 3},
    "ORC-03": {"in": 1.6, "out": 0.8, "runs": 1},
    "ORC-11": {"in": 14.0, "out": 6.5, "runs": 3},
    "COG-01": {"in": 5.0, "out": 2.2, "runs": 1},
    "COG-03": {"in": 12.0, "out": 5.0, "runs": 2},
    "QUA-04": {"in": 6.0, "out": 2.8, "runs": 1},
    "QUA-15": {"in": 9.0, "out": 1.8, "runs": 1},
    "QUA-13": {"in": 7.0, "out": 1.4, "runs": 1},
    "QUA-05": {"in": 3.5, "out": 0.6, "runs": 1},
    "QUA-03": {"in": 1.8, "out": 0.4, "runs": 1},
    "GOV-01": {"in": 2.0, "out": 0.5, "runs": 1},
    "GOV-02": {"in": 2.5, "out": 0.6, "runs": 1},
    "GOV-04": {"in": 8.0, "out": 2.2, "runs": 1},
    "GOV-12": {"in": 7.5, "out": 2.4, "runs": 1},
    "GOV-15": {"in": 1.2, "out": 0.3, "runs": 1},
    "KNO-02": {"in": 2.2, "out": 1.1, "runs": 1},
    "KNO-06": {"in": 5.0, "out": 1.6, "runs": 1},
    "QUA-14": {"in": 3.0, "out": 0.5, "runs": 1},
}

# Défauts pour un node hors table.
EXT_DEFAULT: dict[str, float] = {"in": 18.0, "out": 7.0, "runs": 1}  # crew/graph externe
CAT_DEFAULT: dict[str, float] = {"in": 5.0, "out": 2.0, "runs": 1}  # node catalogue générique

# Coût par rôle d'agent concret.
ROLE_COST: dict[str, dict[str, float]] = {
    "orchestrateur": {"in": 4.0, "out": 1.5, "runs": 1},
    "agent": {"in": 10.0, "out": 4.5, "runs": 2},
    "sub": {"in": 5.5, "out": 2.2, "runs": 1},
}

_RATE_KEYS = ("in", "out", "cache_read", "cache_write_5m", "cache_write_1h")


def validate_rate_table(table: dict[str, dict[str, float]]) -> dict[str, dict[str, float]]:
    """Rend la table si chaque tarif est un réel fini, positif ou nul.

    Entrée, sortie et lecture de cache sont obligatoires. Les deux tarifs
    d'écriture en cache vont ensemble : seules les lignes dont l'éditeur les
    publie à 5 min et 1 h les portent.
    """
    for key, row in table.items():
        writes = "cache_write_5m" in row or "cache_write_1h" in row
        for field in _RATE_KEYS if writes else _RATE_KEYS[:3]:
            value = row.get(field)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value < 0
            ):
                raise ValueError(f"tarif invalide pour {key!r} : {field}={value!r}")
    return table


def _rate_rows() -> dict[str, dict[str, float]]:
    """Les lignes chiffrées de la table ; le palier long devient la ligne ``<id>-long``."""
    rows: dict[str, dict[str, float]] = {}
    for key, m in MODELS.items():
        if m.price_in is None or m.price_out is None or m.cache_read is None:
            continue
        tiers = [(key, m.price_in, m.price_out, m.cache_read)]
        if m.long:
            tiers.append((f"{key}-long", *m.long[1:]))
        for name, price_in, price_out, cache_read in tiers:
            row = {"in": price_in, "out": price_out, "cache_read": cache_read}
            if m.url == model_catalog.ANTHROPIC_URL:
                # Règle publiée : écriture 5 min = 1,25 × entrée, 1 h = 2 × entrée.
                row |= {"cache_write_5m": price_in * 1.25, "cache_write_1h": price_in * 2}
            rows[name] = row
    return rows


# Clés = identifiants de version normalisés (voir normalize_model_id).
MODEL_RATES: dict[str, dict[str, float]] = validate_rate_table(_rate_rows())


def rate_for(model: str | None) -> dict[str, float] | None:
    """Ligne de tarifs ($/MTok) de la version exacte, ou None si non listée.

    Rend le palier de base : le palier long dépend de la longueur du prompt, que
    seul un appel connaît (voir :func:`rate_for_call`).
    """
    if not model:
        return None
    return MODEL_RATES.get(normalize_model_id(model))


def rate_for_call(model: str | None, prompt_tokens: int) -> dict[str, float] | None:
    """Ligne de tarifs d'un appel : certains modèles coûtent plus cher sur un long prompt.

    *prompt_tokens* compte toutes les entrées de l'appel (``input + cache_read +
    cache_creation``).
    """
    if not model:
        return None
    key = normalize_model_id(model)
    row = MODELS.get(key)
    if row and row.long and prompt_tokens > row.long[0]:
        key = f"{key}-long"
    return MODEL_RATES.get(key)


def rates_cost_usd(
    rates: dict[str, float],
    *,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_creation_tokens: int = 0,
    cache_write_5m_tokens: int | None = None,
    cache_write_1h_tokens: int | None = None,
) -> float | None:
    """Coût $ d'un appel à une ligne de :data:`MODEL_RATES`, ``None`` si une écriture en cache est non chiffrable.

    Sans répartition 5 min / 1 h, ou sans tarif d'écriture publié, elle reste
    inconnue : la durée ne se suppose jamais.
    """
    if cache_creation_tokens > 0 and (
        cache_write_5m_tokens is None or cache_write_1h_tokens is None or "cache_write_5m" not in rates
    ):
        return None
    total = (
        input_tokens * rates["in"]
        + output_tokens * rates["out"]
        + cache_read_tokens * rates["cache_read"]
        + (cache_write_5m_tokens or 0) * rates.get("cache_write_5m", 0.0)
        + (cache_write_1h_tokens or 0) * rates.get("cache_write_1h", 0.0)
    )
    return round(total / 1_000_000, 6)


def rate_card_age_warning(today: date) -> str | None:
    """Avertissement si la table date de plus de RATE_CARD_MAX_AGE_DAYS jours."""
    age = (today - RATE_CARD_AS_OF).days
    if age <= RATE_CARD_MAX_AGE_DAYS:
        return None
    return (
        f"prix et tailles des modèles datés du {RATE_CARD_AS_OF.isoformat()} ({age} jours) : "
        "mets grimoire-kit à jour ou vérifie chez l'éditeur"
    )


# Budget mission (k-tokens) par profil projet.
MISSION_CAPS_K: dict[str, int] = {
    "starter": 80,
    "controlled": 200,
    "orchestrated": 500,
    "governed": 1200,
    "production": 2500,
}

# Tiers de budget de contexte (ORC-08) → plafond d'entrée en fraction de la
# fenêtre du modèle cible. ``deep`` exige une justification (lint R-C3).
TIER_WINDOW_FRACTION: dict[str, float] = {
    "tiny": 0.02,
    "small": 0.10,
    "medium": 0.35,
    "deep": 0.80,
}
DEFAULT_TIER = "medium"


def tier_ceiling(tier: str, model: str | None = None) -> int | None:
    """Plafond d'entrée calibré (tokens) pour un tier ; ``None`` si la fenêtre du modèle est inconnue."""
    fraction = TIER_WINDOW_FRACTION.get(tier, TIER_WINDOW_FRACTION[DEFAULT_TIER])
    window = resolve_window(model)
    return None if window is None else int(window * fraction)


def pattern_cost(ref: str | None, *, is_ext: bool = False) -> dict[str, float]:
    """Coût ``{in, out, runs}`` d'un node par sa référence de pattern."""
    if ref and ref in PATTERN_COST:
        return PATTERN_COST[ref]
    return EXT_DEFAULT if is_ext else CAT_DEFAULT


def node_entry_tokens(ref: str | None, *, is_ext: bool = False) -> int:
    """Coût d'entrée calibré d'un node (tokens) : ``in`` × ``runs`` × 1000.

    Remplace la constante plate ``NODE_BASE_TOKENS`` de la simulation de
    pression : chaque node porte le coût d'entrée de son pattern.
    """
    cost = pattern_cost(ref, is_ext=is_ext)
    return int(cost["in"] * cost.get("runs", 1) * 1000)


def estimate_usd(tokens_in: int, tokens_out: int, model: str = "sonnet") -> float | None:
    """Coût $ estimé d'un run, ``None`` si le modèle n'a pas de tarif connu.

    Même source de vérité que la vue COÛT et le Gate(budget). Un alias
    (``sonnet``) désigne la version la plus récente de la table.
    """
    rate = rate_for(model_catalog.family_aliases().get(model, model))
    if rate is None:
        return None
    return (tokens_in * rate["in"] + tokens_out * rate["out"]) / 1_000_000


def cost_under(
    tokens_in: int, tokens_out: int, cap_usd: float, model: str = "sonnet"
) -> bool:
    """Assertion d'éval ``cost-under`` : le coût estimé tient sous le plafond.

    Un coût inconnu ne tient pas : on ne valide pas ce qu'on ne sait pas chiffrer.
    """
    usd = estimate_usd(tokens_in, tokens_out, model)
    return usd is not None and usd <= cap_usd


def cost_model(model: str | None = None) -> dict[str, Any]:
    """Charge utile de ``/api/cost-model`` — le modèle calibré complet.

    Consommé par la vue COÛT (remplace la table statique JS), la simulation de
    pression, le Gate(budget) et l'assertion ``cost-under``.
    """
    return {
        "schemaVersion": COST_MODEL_SCHEMA_VERSION,
        "calibrated": True,
        "window": resolve_window(model),
        "patterns": PATTERN_COST,
        "extDefault": EXT_DEFAULT,
        "catDefault": CAT_DEFAULT,
        "roleCost": ROLE_COST,
        # Par version exacte (ids normalisés, voir ``normalize_model_id``) : le
        # cockpit apparie l'id normalisé d'un modèle, jamais une sous-chaîne de famille.
        "modelRates": {key: dict(row) for key, row in MODEL_RATES.items()},
        "modelAliases": model_catalog.family_aliases(),
        "modelRateCard": {
            "asOf": RATE_CARD_AS_OF.isoformat(),
            "source": RATE_CARD_SOURCE,
            "rates": MODEL_RATES,
        },
        "missionCapsK": MISSION_CAPS_K,
        "tierWindowFraction": TIER_WINDOW_FRACTION,
        "modelWindows": MODEL_WINDOWS,
    }
