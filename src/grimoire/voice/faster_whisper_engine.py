"""Reconnaissance par faster-whisper. Importé au chargement du moteur seulement (extra ``ecoute``, compris dans ``voice``)."""

from __future__ import annotations

import io
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from grimoire.voice._offline import is_cache_miss
from grimoire.voice.engines import EngineUnavailableError, SpeechToText, Transcript, _one_line

DEFAULT_MODEL = "small"


class FasterWhisperSpeechToText(SpeechToText):
    """Whisper en CTranslate2, sur CPU en int8 par défaut.

    Le modèle est pris sur cet ordinateur (:func:`find_model`) : le charger n'appelle pas internet, quoi que dise le projet.
    :func:`fetch_model` le télécharge, d'un clic de la personne.
    """

    def __init__(
        self,
        *,
        model: str | None = None,
        device: str = "cpu",
        compute_type: str = "int8",
        language: str | None = None,
        **_options: Any,
    ) -> None:
        from faster_whisper import WhisperModel

        name = _name(model)
        folder = find_model(name)
        if folder is None:
            raise EngineUnavailableError(
                f"le modèle d'écoute « {name} » n'est pas téléchargé : la page « Assistant » le propose avec « Activer la voix »"
            )
        self.language = language
        try:
            # Le dossier, pas le nom : la bibliothèque prendrait pour ce modèle un dossier du projet qui porte son nom.
            self._model = WhisperModel(str(folder), device=device, compute_type=compute_type, local_files_only=True)
        except Exception as exc:
            raise EngineUnavailableError(f"Whisper « {name} » n'a pas pu se charger ({_one_line(exc)})") from None

    def transcribe(
        self,
        audio: bytes | Path,
        *,
        language: str | None = None,
        vocabulary: Sequence[str] = (),
    ) -> Transcript:
        source: Any = io.BytesIO(audio) if isinstance(audio, bytes) else str(audio)
        hotwords = " ".join(w for w in vocabulary if w.strip()) or None
        segments, info = self._model.transcribe(
            source,
            language=language or self.language,
            hotwords=hotwords,
            vad_filter=True,
        )
        text = " ".join(seg.text.strip() for seg in segments).strip()
        return Transcript(
            text=text, language=getattr(info, "language", None), duration_s=getattr(info, "duration", None)
        )

    def close(self) -> None:
        self._model = None


_SIZES = (
    "tiny", "tiny.en", "base", "base.en", "small", "small.en", "medium", "medium.en", "large-v1", "large-v2", "large-v3",
)
#: Où se trouve chaque modèle que faster-whisper nomme. Sa propre table, recopiée : la lire chargerait le moteur.
_REPOS = {
    **{size: f"Systran/faster-whisper-{size}" for size in _SIZES},
    "large": "Systran/faster-whisper-large-v3",
    "distil-small.en": "Systran/faster-distil-whisper-small.en",
    "distil-medium.en": "Systran/faster-distil-whisper-medium.en",
    "distil-large-v2": "Systran/faster-distil-whisper-large-v2",
    "distil-large-v3": "Systran/faster-distil-whisper-large-v3",
    "distil-large-v3.5": "distil-whisper/distil-large-v3.5-ct2",
    "large-v3-turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
    "turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
}

#: Un modèle publié par quelqu'un d'autre : ``auteur/modèle``.
_REPO = re.compile(r"[A-Za-z0-9][\w.-]*/[\w.-]+")

#: Ce qu'il faut pour charger n'importe quel modèle. Sans ``tokenizer.json``, la bibliothèque irait le chercher sur internet.
_NEEDED = ("model.bin", "config.json", "tokenizer.json")
#: Ce que les modèles de :data:`_REPOS` ont tous en plus.
_ALSO_SHIPPED = ("vocabulary.*",)


def _name(model: Any) -> str:
    """Le modèle demandé ; celui de Grimoire quand le réglage est vide."""
    return str(model or DEFAULT_MODEL)


def _complete(folder: Path, wanted: Sequence[str]) -> bool:
    return all(any(found.is_file() for found in folder.glob(name)) for name in wanted)


def find_model(name: str) -> Path | None:
    """Le dossier de cet ordinateur où ce modèle est en entier ; ``None`` s'il reste à télécharger. Ne charge rien.

    Un nom simple est toujours un modèle publié, jamais un dossier du projet qui porterait ce nom. Un téléchargement coupé
    laisse un dossier que la bibliothèque tient pour bon : ses fichiers sont vérifiés un à un. Lève
    :class:`EngineUnavailableError` quand le nom ne mène à rien : télécharger n'y changerait rien.
    """
    if "/" in name or "\\" in name:
        folder = Path(name).expanduser()
        if folder.is_dir():
            if _complete(folder, _NEEDED):
                return folder
            raise EngineUnavailableError(f"le dossier « {name} » n'a pas de modèle d'écoute complet ({', '.join(_NEEDED)})")
    repo = _REPOS.get(name) or (name if _REPO.fullmatch(name) else None)
    if repo is None:
        raise EngineUnavailableError(
            f"ce projet demande un modèle d'écoute qui n'existe pas, « {name} ». Corrige-le dans project-context.yaml, "
            f"ou retire la ligne : « {DEFAULT_MODEL} » sera pris"
        )
    from huggingface_hub import snapshot_download

    try:
        folder = Path(snapshot_download(repo, local_files_only=True))
    except Exception as exc:
        if is_cache_miss(exc):
            return None
        raise
    return folder if _complete(folder, (*_NEEDED, *(_ALSO_SHIPPED if name in _REPOS else ()))) else None


def fetch_model(options: dict[str, Any]) -> None:
    """Télécharge le modèle choisi dans le cache local, sans le charger en mémoire."""
    from faster_whisper import download_model

    download_model(_name(options.get("model")))


def model_cached(options: dict[str, Any]) -> bool:
    """Le modèle choisi est-il sur cet ordinateur, en entier ? Lève ce que lève :func:`find_model`."""
    return find_model(_name(options.get("model"))) is not None
