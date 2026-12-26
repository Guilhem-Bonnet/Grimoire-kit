"""Allumer la voix d'un clic, depuis la page « Assistant ».

La personne n'ouvre aucun fichier. Il peut manquer son accord (:func:`~grimoire.voice.settings.set_personal_choice`), le
moteur d'écoute (une commande à copier : le cockpit n'installe rien) ou le modèle de ce moteur, qui se télécharge une fois,
hors de la requête, quand elle allume la voix. :func:`state` dit lequel.

Son clic ne permet que ce téléchargement-là : la page a dit le nom et le poids du modèle, et renvoie ce nom. Un autre modèle,
ou celui d'une voix qui lit, redemande un accord.
"""

from __future__ import annotations

import errno
import logging
import threading
from functools import lru_cache
from typing import Any, Literal

from grimoire.voice.engines import EngineSpec, VoiceError, fetch_model, get_spec, install_hint, installed, model_cache
from grimoire.voice.settings import EngineChoice, VoiceSettings, personal_choice

__all__ = ["Missing", "check", "command_for", "disk_trouble", "downloads", "model_name", "state"]

logger = logging.getLogger(__name__)

Missing = Literal["", "engine", "model"]

DEFAULT_MODEL = "small"
#: Ce que pèse un modèle d'écoute, en Mo : annoncé avant de le télécharger. Un autre modèle se télécharge sans chiffre.
_MODEL_MB = {DEFAULT_MODEL: 500}


def model_name(settings: VoiceSettings) -> str:
    """Le modèle d'écoute de ce projet : celui qu'il nomme, sinon celui de Grimoire."""
    return str(settings.stt.options.get("model") or DEFAULT_MODEL)


def disk_trouble(exc: Exception) -> str:
    """Ce que le disque a refusé, en une phrase sans chemin ni nom d'erreur ; vide si ce n'est pas lui."""
    code = exc.errno if isinstance(exc, OSError) else None
    if code in (errno.EACCES, errno.EPERM, errno.EROFS):
        return "Grimoire n'a pas le droit d'écrire dans son dossier"
    return "il n'y a plus de place sur le disque" if code in (errno.ENOSPC, errno.EDQUOT) else ""


def _in_words(exc: Exception) -> str:
    """Pourquoi un téléchargement a échoué, pour la page. Le détail est au journal du cockpit."""
    if isinstance(exc, VoiceError):
        return exc.reason
    return disk_trouble(exc) or "la connexion s'est coupée, ou ce modèle n'existe plus à cet endroit"


class _Downloads:
    """Les modèles d'écoute en cours de téléchargement : chacun une seule fois, dans son fil, pour tous les projets."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._threads: dict[tuple[str, str], threading.Thread] = {}
        self._failures: dict[tuple[str, str], str] = {}

    @staticmethod
    def _key(settings: VoiceSettings) -> tuple[str, str]:
        return settings.stt.engine, model_name(settings)

    def running(self, settings: VoiceSettings) -> bool:
        thread = self._threads.get(self._key(settings))
        return thread is not None and thread.is_alive()

    def failure(self, settings: VoiceSettings) -> str:
        """Pourquoi le dernier essai de ce modèle a échoué ; vide sinon."""
        return self._failures.get(self._key(settings), "")

    def start(self, settings: VoiceSettings) -> None:
        key = self._key(settings)
        spec = get_spec("stt", settings.stt.engine)
        with self._lock:
            if self.running(settings):
                return
            self._failures.pop(key, None)
            thread = threading.Thread(target=self._fetch, args=(key, spec, settings.stt), name="voice-model", daemon=True)
            self._threads[key] = thread
            thread.start()

    def _fetch(self, key: tuple[str, str], spec: EngineSpec, choice: EngineChoice) -> None:
        try:
            fetch_model(spec, choice.options)
            cache = model_cache(spec, choice.options)
        except Exception as exc:  # la page doit pouvoir le dire, quoi qu'il arrive
            logger.warning("téléchargement du modèle d'écoute %s : %r", key[1], exc)
            self._failures[key] = _in_words(exc)
            return
        if cache is not None and not cache.ok:  # la bibliothèque rend la main sur un téléchargement coupé
            self._failures[key] = "le téléchargement s'est arrêté avant la fin"


downloads = _Downloads()


@lru_cache(maxsize=8)
def command_for(extra: str) -> str:
    """La commande qui installe *extra*. Gardée : la trouver lance un programme, et la page la redemande sans cesse."""
    return install_hint(extra)


def check(settings: VoiceSettings) -> tuple[Missing, str]:
    """Ce qui manque sur cet ordinateur pour écouter, et ce qu'aucun clic ne réglera : un réglage du projet à corriger."""
    try:
        spec = get_spec("stt", settings.stt.engine)
        if not installed(spec):
            return "engine", ""
        cache = model_cache(spec, settings.stt.options)
    except VoiceError as exc:
        return "", exc.reason
    return ("model" if cache is not None and not cache.ok else ""), ""


def state(settings: VoiceSettings, lacking: Missing) -> dict[str, Any]:
    """Où en est la voix : le choix de la personne, ce qui manque (:func:`check`), la commande, le modèle à télécharger."""
    model = model_name(settings) if lacking == "model" else ""
    return {
        "chosen": personal_choice(),
        "missing": lacking,
        "command": command_for(get_spec("stt", settings.stt.engine).extra) if lacking == "engine" else "",
        "model": model,
        "from_project": bool(model) and model != DEFAULT_MODEL,
        "download_mb": _MODEL_MB.get(model, 0),
        "preparing": downloads.running(settings),
        "failure": downloads.failure(settings),
    }
