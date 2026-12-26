"""Les questions posées dans le terminal, en français : Rich ne connaît que « y/n », et refuse en anglais."""

from __future__ import annotations

from rich import prompt as rich_prompt

__all__ = ["Confirm", "Prompt"]


class Prompt(rich_prompt.Prompt):
    """Une question à réponse libre, ou à choisir dans une liste."""

    illegal_choice_message = "[prompt.invalid.choice]Choisis une des réponses proposées."


class Confirm(rich_prompt.Confirm):
    """« o » ou « n » ; « oui », « non » et « y » sont compris aussi."""

    choices = ["o", "n"]  # noqa: RUF012 — l'attribut de Rich, lu sur la classe
    validate_error_message = "[prompt.invalid]Réponds o ou n."

    def process_response(self, value: str) -> bool:
        first = value.strip().lower()
        return super().process_response({"y": "o", "yes": "o", "oui": "o", "no": "n", "non": "n"}.get(first, first))
