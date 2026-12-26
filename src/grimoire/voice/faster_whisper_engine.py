"""Reconnaissance par faster-whisper. Importé au chargement du moteur seulement (extra ``ecoute``, compris dans ``voice``)."""

from __future__ import annotations

import io
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from grimoire.voice._offline import is_cache_miss
from grimoire.voice.engines import EngineUnavailableError, SpeechToText, Transcript, _one_line

DEFAULT_MODEL = "small"


class FasterWhisperSpeechToText(SpeechToText):
    """Whisper en CTranslate2, sur CPU en int8 par défaut.

    Le modèle est pris dans le cache local : le charger ne télécharge rien, quoi que dise le projet. :func:`fetch_model` le
    télécharge, d'un clic de la personne.
    """

    def __init__(
        self,
        *,
        model: str = DEFAULT_MODEL,
        device: str = "cpu",
        compute_type: str = "int8",
        language: str | None = None,
        **_options: Any,
    ) -> None:
        from faster_whisper import WhisperModel

        self.language = language
        try:
            self._model = WhisperModel(model, device=device, compute_type=compute_type, local_files_only=True)
        except Exception as exc:
            if is_cache_miss(exc):
                raise EngineUnavailableError(
                    f"le modèle d'écoute « {model} » n'est pas téléchargé : la page « Assistant » le propose avec « Activer la voix »"
                ) from None
            raise EngineUnavailableError(f"Whisper « {model} » n'a pas pu se charger ({_one_line(exc)})") from None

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

#: Ce qu'il faut pour charger n'importe quel modèle, et ce que les modèles livrés ont tous en plus.
_NEEDED = ("model.bin", "config.json")
_ALSO_SHIPPED = ("tokenizer.json", "vocabulary.*")


def fetch_model(options: dict[str, Any]) -> None:
    """Télécharge le modèle choisi dans le cache local, sans le charger en mémoire."""
    from faster_whisper import download_model

    download_model(str(options.get("model", DEFAULT_MODEL)))


def model_cached(options: dict[str, Any]) -> bool | None:
    """Le modèle choisi est-il en entier dans le cache local ? Ne charge ni faster-whisper ni le modèle.

    Un téléchargement coupé laisse un dossier que la bibliothèque tient pour bon : ses fichiers sont vérifiés un à un.
    ``None`` : on ne sait pas (un nom que faster-whisper ne connaît pas, huggingface_hub absent).
    """
    model = str(options.get("model", DEFAULT_MODEL))
    if Path(model).is_dir():
        return True
    repo = model if "/" in model else _REPOS.get(model)
    if repo is None:
        return None
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        return None
    try:
        folder = Path(snapshot_download(repo, local_files_only=True))
    except Exception as exc:
        return False if is_cache_miss(exc) else None
    wanted = _NEEDED if "/" in model else (*_NEEDED, *_ALSO_SHIPPED)
    return all(any(found.is_file() for found in folder.glob(name)) for name in wanted)
