"""Allumer la voix d'un clic, depuis la page « Assistant ».

La personne n'ouvre aucun fichier. Il peut manquer son accord (:func:`~grimoire.voice.settings.set_personal_choice`), le
moteur d'écoute (une commande à copier : le cockpit n'installe rien) ou le modèle de ce moteur, qui se télécharge une fois,
hors de la requête, quand elle allume la voix. :func:`state` dit lequel.

Son clic ne permet que ce téléchargement-là, dont la page a dit le poids. Un autre modèle, ou celui d'une voix qui lit,
redemande un accord.
"""

from __future__ import annotations

import threading
from dataclasses import replace
from typing import Any, Literal

from grimoire.voice.engine_pool import pool
from grimoire.voice.engines import VoiceError, get_spec, install_hint, installed, model_cache
from grimoire.voice.settings import VoiceSettings, personal_choice

__all__ = ["Missing", "download", "missing", "state"]

Missing = Literal["", "engine", "model"]

#: Ce que pèse un modèle d'écoute, en Mo : annoncé avant de le télécharger. Un autre modèle se télécharge sans chiffre.
_MODEL_MB = {"small": 500}


class _Download:
    """Le téléchargement du modèle d'écoute : un seul à la fois, dans son propre fil."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        #: Pourquoi le dernier a échoué, en une phrase ; vide sinon.
        self.failure = ""

    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, settings: VoiceSettings) -> None:
        with self._lock:
            if self.running():
                return
            self.failure = ""
            self._thread = threading.Thread(target=self._fetch, args=(settings,), name="voice-model", daemon=True)
            self._thread.start()

    def _fetch(self, settings: VoiceSettings) -> None:
        try:
            allowed = replace(settings, allow_download=True)
            pool.run("stt", settings.stt, allowed, lambda _engine: None)  # charger le moteur télécharge son modèle
        except VoiceError as exc:
            self.failure = exc.reason


download = _Download()


def missing(settings: VoiceSettings) -> Missing:
    """Ce qui manque sur cet ordinateur pour écouter : le moteur, son modèle, ou rien."""
    try:
        spec = get_spec("stt", settings.stt.engine)
    except VoiceError:
        return ""  # un moteur inconnu se corrige dans les réglages : la raison le dit
    if not installed(spec):
        return "engine"
    cache = model_cache(spec, settings.stt.options)
    return "model" if cache is not None and not cache.ok else ""


def state(settings: VoiceSettings) -> dict[str, Any]:
    """Où en est la voix : le choix de la personne, ce qui manque, la commande à copier, le téléchargement."""
    lacking = missing(settings)
    return {
        "chosen": personal_choice(),
        "missing": lacking,
        "command": install_hint(get_spec("stt", settings.stt.engine).extra) if lacking == "engine" else "",
        "download_mb": _MODEL_MB.get(str(settings.stt.options.get("model", "small")), 0) if lacking == "model" else 0,
        "preparing": download.running(),
        "failure": download.failure,
    }
