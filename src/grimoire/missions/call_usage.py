"""Les jetons d'un appel de modèle que Grimoire lance lui-même (#1532) : comptés, sinon estimés, jamais « inconnus ».

Deux formes de compte sont lues dans la réponse JSON (sa dernière ligne, si elle arrive en flux) : le ``usage`` de
Claude et un ``usage.total_tokens``. Sans compte, l'estimation est d'un jeton pour trois caractères de consigne et de
réponse, arrondie au-dessus.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from grimoire.providers.quota import QuotaSignal
from grimoire.providers.state import record_failure, record_suspension

#: Les champs du ``usage`` de Claude.
_CLAUDE_FIELDS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
#: Les échecs où le fournisseur n'a rien généré.
_NOTHING_GENERATED = ("rate_limit", "quota", "overloaded")


@dataclass(frozen=True, slots=True)
class CallTokens:
    """Les jetons d'un appel : ``estimated`` dit qu'aucune réponse ne les portait."""

    input: int
    output: int
    estimated: bool = False

    @property
    def total(self) -> int:
        return self.input + self.output

    def payload(self) -> dict[str, Any]:
        """Ce que porte l'événement ``task.dispatched``."""
        return {"tokens": self.total, **({"tokens_estimated": True} if self.estimated else {})}

    def render(self) -> str:
        return f"{'environ ' if self.estimated else ''}{self.total} jetons"


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _answer(stdout: str) -> Any:
    """La réponse JSON : toute la sortie, sinon la dernière ligne d'un flux (un événement par ligne, le bilan à la fin).

    Un texte qui se termine par une ligne JSON n'est pas un flux : sa première ligne n'est pas un événement.
    """
    try:
        return json.loads(stdout)
    except ValueError:
        lines = stdout.strip().split("\n")
        return json.loads(lines[-1]) if isinstance(json.loads(lines[0]), dict) else None


def declared_tokens(stdout: str) -> CallTokens | None:
    """Le compte que la réponse JSON déclare sous ``usage`` ; ``None`` : aucun compte lisible."""
    try:
        usage: Any = _answer(stdout)["usage"]
        if (total := _count(usage.get("total_tokens"))) is not None:
            return CallTokens(total, 0)
        counts = {name: _count(usage[name]) for name in _CLAUDE_FIELDS if name in usage}
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None
    if not {"input_tokens", "output_tokens"} & set(counts) or None in counts.values():
        return None
    output = counts.get("output_tokens") or 0
    return CallTokens(sum(value or 0 for value in counts.values()) - output, output)


def _estimate(text: str) -> int:
    return (len(text) + 2) // 3


def partial_output(raw: bytes | str | None) -> str:
    """La sortie reçue avant un délai dépassé : ``TimeoutExpired`` la rend en octets, même en mode texte."""
    return raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw or ""


def record_call_failure(root: Path, provider_id: str, model: str, failure_kind: str, signal: QuotaSignal | None) -> None:
    """Pose l'état runtime d'un appel raté : suspension datée, ou refroidissement.

    Un forfait épuisé (``quota``), ou une limite de débit dont la sortie donne
    une date, suspend jusqu'à cette date (``unknown`` si elle est illisible).
    Un 529, un timeout, un 429 sans date ou une panne refroidissent.
    """
    if signal is not None and (signal.kind == "quota" or signal.until is not None) and failure_kind != "overloaded":
        scoped = signal.model_hint is not None and signal.model_hint in model.lower()
        record_suspension(root, provider_id, until=signal.until, source=signal.source, model=model if scoped else None)
        return
    record_failure(root, provider_id, kind=failure_kind)


def call_tokens(provider_type: str, failure_kind: str | None, prompt: str, stdout: str) -> CallTokens:
    """Ce qu'un appel a coûté en jetons. Un fournisseur local ne compte pas."""
    if provider_type == "local":
        return CallTokens(0, 0)
    declared = declared_tokens(stdout)  # avant le motif d'échec : un appel raté peut avoir coûté
    if declared is not None and (declared.total or "\n" not in stdout.strip()):  # un flux coupé peut porter un bilan nul
        return declared
    if failure_kind in _NOTHING_GENERATED:
        return CallTokens(0, 0)
    if failure_kind == "error" and not stdout.strip():  # binaire absent, panne avant toute réponse
        return CallTokens(0, 0)
    # Réponse sans compte, ou délai dépassé : la consigne est partie, elle est estimée avec ce qui est revenu.
    return CallTokens(_estimate(prompt), _estimate(stdout), estimated=True)


def record_host_call(
    root: Path, origin: str, model: str, prompt: str, stdout: str, *, failure_kind: str | None = None, provider_type: str = ""
) -> None:
    """Un appel hors cascade (résumé, sonde d'hôte) : ses jetons entrent au ledger sous une clé ``kit:``."""
    from grimoire.missions.admission import load_capacity  # tardifs : ce module reste léger pour ``dispatch``
    from grimoire.missions.pause import home_root
    from grimoire.missions.quota_usage import record_kit_call

    count = call_tokens(provider_type, failure_kind, prompt, stdout)
    if count.total:
        home = home_root(root)
        record_kit_call(
            home, origin=origin, call_id=uuid4().hex, priced_as=model,
            model=re.sub(r"[^A-Za-z0-9._:-]|\.(?=\.)", "-", model)[:64] or "inconnu",
            input_tokens=count.input, output_tokens=count.output, estimated=count.estimated,
            create=not load_capacity(home).unlimited,  # sous une limite, le premier appel compte même sans aucune tâche
        )
