"""Le message vocal entrant côté serveur : état du vocal, puis transcription locale d'un enregistrement.

Trois entrées pour les routes du cockpit (``voice/config`` en lecture, ``voice/choice`` et ``voice/transcribe`` en écriture) :

- :func:`voice_config` dit si on peut parler ici. Voix éteinte, moteur ou modèle absent, ou moteur client
  (navigateur) : la réponse est ``available: false``, sa raison, et ce qu'il faut pour y arriver (``setup``).
- :func:`choose_voice` allume ou éteint la voix pour la personne, sans toucher au projet (:mod:`grimoire.voice.activation`).
- :func:`transcribe` décode l'audio (WAV en base64, JSON comme toute écriture du cockpit), contrôle son
  en-tête et sa durée (:func:`grimoire.voice.safety.check_wav`), le confie au moteur choisi (lot V1) avec une
  amorce tirée du projet, puis supprime le fichier (0600, sous le dossier d'exécution du projet,
  :mod:`grimoire.voice.incoming`) — y compris en cas d'échec ; les orphelins d'un arrêt brutal sont purgés passé
  ``voice.incoming_ttl_seconds``. Le texte rendu est celui du moteur, tel quel : aucun LLM ne le réécrit. Seules
  des métadonnées (texte, langue, durée, jeton de dictée) en sortent. Tant que le modèle manque, elle refuse :
  elle ne le télécharge jamais.

Les moteurs sont ceux du pool du processus (:mod:`grimoire.voice.engine_pool`) : un seul modèle de
reconnaissance chargé pour tous les projets enrôlés.

Aucune bibliothèque audio n'est importée ici : le moteur ne se charge qu'au premier appel.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import importlib
import subprocess
from pathlib import Path
from typing import Any

from grimoire.voice import activation, dictation
from grimoire.voice.engine_pool import PooledEngines, pool
from grimoire.voice.engines import VoiceError, get_spec
from grimoire.voice.incoming import purge, recording
from grimoire.voice.safety import ALLOWED_SAMPLE_RATES, check_wav
from grimoire.voice.settings import MAX_RECORD_CEILING_S, VoiceSettings, load_voice_settings, set_personal_choice

__all__ = [
    "MAX_BODY_BYTES",
    "SAMPLE_RATE",
    "VoiceUnavailableError",
    "ceiling_body_bytes",
    "choose_voice",
    "discard_body",
    "project_vocabulary",
    "reset_engines",
    "transcribe",
    "voice_config",
]

SAMPLE_RATE = ALLOWED_SAMPLE_RATES[0]
_WAV_BYTES_PER_SECOND = SAMPLE_RATE * 2  # mono, 16 bits
_WAV_SLACK = 4096  # l'en-tête WAV et ses blocs annexes
#: Plafond absolu du corps d'une requête de transcription (base64 compris), quel que soit le réglage.
#: Il doit laisser passer la durée maximale réglable (voir :func:`ceiling_body_bytes`), sinon une durée
#: autorisée serait refusée par le serveur HTTP avant d'être lue.
MAX_BODY_BYTES = 16 * 1024 * 1024
_VOCAB_MAX = 24


class VoiceUnavailableError(FileNotFoundError):
    """Le vocal n'est pas disponible ici : la raison tient en une phrase, la route répond 404."""


def discard_body(rfile: Any, declared: int, *, limit: int = 64 * 1024 * 1024) -> None:
    """Lit sans le garder le corps refusé, pour que le client reçoive le refus plutôt qu'un RST (#857)."""
    left = min(declared, limit)
    with contextlib.suppress(OSError, ValueError):
        while left > 0 and (chunk := rfile.read(min(left, 1 << 20))):
            left -= len(chunk)


def reset_engines() -> None:
    """Décharge et oublie les moteurs du processus (tests, arrêt)."""
    pool.reset()
    activation.command_for.cache_clear()


def _unavailable_reason(settings: VoiceSettings, lacking: activation.Missing, trouble: str) -> str | None:
    """Pourquoi on ne peut pas parler ici, d'après ce que rend :func:`activation.check` ; ``None`` si on le peut."""
    if not settings.enabled:
        return "la voix est éteinte. Pour l'allumer : page « Assistant », le nom de l'assistant en haut, puis « Activer la voix »"
    if trouble:
        return trouble
    spec = get_spec("stt", settings.stt.engine)
    if not spec.modules:  # moteur client : le navigateur transcrit, le serveur ne reçoit rien à transcrire
        return f"le moteur « {spec.name} » transcrit dans le navigateur : pas de transcription locale"
    if lacking == "engine":
        return f"{spec.label} n'est pas installé : {activation.command_for(spec.extra)}"
    if lacking == "model" or activation.downloads.running(settings):
        return "il reste à télécharger de quoi t'entendre"
    return None


def voice_config(root: Path, _query: Any = None) -> dict[str, Any]:
    """Ce que la page doit savoir pour laisser parler la personne, ou lui dire ce qui manque."""
    settings = load_voice_settings(root)
    lacking, trouble = activation.check(settings)
    reason = _unavailable_reason(settings, lacking, trouble)
    dictation.expire()  # les transcriptions échues ne restent pas en mémoire
    purge(root, settings.incoming_ttl_s)  # démarrage du service vocal : les orphelins d'un arrêt brutal partent
    return {
        "available": reason is None,
        "reason": reason or "",
        "mode": settings.mode,
        "max_seconds": settings.max_record_s,
        "sample_rate": SAMPLE_RATE,
        "problems": list(settings.problems),
        "setup": activation.state(settings, lacking),
    }


def choose_voice(root: Path, body: dict[str, Any]) -> dict[str, Any]:
    """Allume ou éteint la voix pour cette personne, dans tous ses projets.

    L'allumer télécharge le modèle qui manque si ``model`` le nomme : la page vient de l'annoncer. Sans nom, rien ne se
    télécharge. Un autre nom est refusé : le projet a pu en changer entre l'affichage et le clic.
    """
    on = body.get("on")
    if not isinstance(on, bool):
        raise ValueError("`on` (booléen) requis : true allume la voix, false l'éteint")
    importlib.invalidate_caches()  # la personne vient peut-être d'installer le moteur
    settings = load_voice_settings(root)
    announced = body.get("model")
    to_fetch = on and bool(announced) and activation.check(settings)[0] == "model"
    if to_fetch and announced != activation.model_name(settings):
        raise ValueError("ce qu'il faut télécharger a changé. Relis ce qui s'affiche, puis recommence")
    try:
        set_personal_choice(on)
    except OSError as exc:
        trouble = activation.disk_trouble(exc) or "réessaie dans un instant"
        raise ValueError(f"ton choix n'a pas pu être enregistré. {trouble[0].upper()}{trouble[1:]}") from None
    if to_fetch:
        activation.downloads.start(settings)
    return voice_config(root)


def max_audio_bytes(settings: VoiceSettings) -> int:
    return int(settings.max_record_s * _WAV_BYTES_PER_SECOND) + _WAV_SLACK


def ceiling_body_bytes(max_record_s: float = MAX_RECORD_CEILING_S) -> int:
    """Taille du corps JSON d'un enregistrement de ``max_record_s`` secondes, base64 compris (marge de 1 Kio)."""
    raw = int(max_record_s * _WAV_BYTES_PER_SECOND) + _WAV_SLACK
    return -(-raw // 3) * 4 + 1024


def project_vocabulary(root: Path) -> list[str]:
    """L'amorce du moteur : nom du projet, branche, fichiers récemment touchés. Au mieux, jamais bloquant."""
    words: list[str] = [root.name]
    for args in (["symbolic-ref", "--short", "-q", "HEAD"], ["log", "-n", "15", "--name-only", "--pretty=format:"]):
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            out = subprocess.run(
                ["git", "-C", str(root), *args],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            ).stdout
            words.extend(line.strip() for line in out.splitlines() if line.strip())
    seen: dict[str, None] = {}
    for word in words:
        for form in (word, Path(word).name):
            if form and form not in seen:
                seen[form] = None
    return list(seen)[:_VOCAB_MAX]


def _engines_for(_root: Path, settings: VoiceSettings) -> PooledEngines:
    """Les moteurs d'un projet : ceux du pool du processus, partagés par clé (moteur, options)."""
    return PooledEngines(settings)


def _decode(body: dict[str, Any], limit: int) -> bytes:
    raw = body.get("audio")
    if not isinstance(raw, str) or not raw:
        raise ValueError("audio requis : WAV 16 kHz mono encodé en base64")
    if len(raw) > limit * 4 // 3 + 8:
        raise ValueError(f"audio trop long : plafond {limit // _WAV_BYTES_PER_SECOND} s")
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("audio illisible : base64 invalide") from None
    if len(data) > limit:
        raise ValueError(f"audio trop long : plafond {limit // _WAV_BYTES_PER_SECOND} s")
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("audio illisible : un WAV est attendu")
    return data


def transcribe(root: Path, body: dict[str, Any]) -> dict[str, Any]:
    """Transcrit un enregistrement. ``VoiceUnavailableError`` (404) sans vocal, ``ValueError`` (400) si l'audio est refusé."""
    settings = load_voice_settings(root)
    reason = _unavailable_reason(settings, *activation.check(settings))
    if reason is not None:
        raise VoiceUnavailableError(f"vocal indisponible : {reason}")
    data = _decode(body, max_audio_bytes(settings))
    check_wav(data, settings.max_record_s)
    engines = _engines_for(root, settings)
    purge(root, settings.incoming_ttl_s)
    with recording(root, data) as recorded:  # sous le dossier d'exécution du projet, 0600, supprimé quoi qu'il arrive
        del data
        try:
            # Les octets relus du descripteur d'écriture, jamais un chemin rejouable : un dossier parent remplacé
            # par un lien après l'écriture ne change pas ce que le moteur transcrit.
            transcript = engines.transcribe(recorded.audio, vocabulary=project_vocabulary(root))
        except VoiceError as exc:
            raise ValueError(f"transcription impossible : {exc.reason}") from None
    return {
        "ok": True,
        "text": transcript.text,
        "language": transcript.language,
        "duration_s": transcript.duration_s,
        # Jeton opaque à renvoyer avec le texte dicté (``dictation_tokens``) : voir :mod:`grimoire.voice.dictation`.
        "dictation_token": dictation.issue(root, transcript.text),
    }
