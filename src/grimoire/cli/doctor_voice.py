"""Le contrôle vocal de `grimoire doctor` (#1343 V1) : réglages lisibles, moteurs et modèles présents.

Rien n'est importé des moteurs : leur présence est lue par ``find_spec``, aucun modèle n'est chargé.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from grimoire.voice.settings import EngineChoice, VoiceSettings

_CANNOT = {
    "stt": "Tu ne peux pas parler à Grimoire à voix haute",
    "tts": "Grimoire ne peut pas te répondre à voix haute",
}


def apply_voice_check(project_data: Any, results: list[dict[str, Any]]) -> None:
    """Jamais FAIL : sans la voix, on s'écrit. WARN seulement quand la voix est allumée et ne marche pas."""
    from grimoire.voice.settings import settings_from_mapping, with_personal_choice

    settings = with_personal_choice(settings_from_mapping(project_data))
    results.extend(
        {"name": "voice_settings", "passed": True, "detail": f"Un réglage vocal est ignoré : {problem}", "level": "warn"}
        for problem in settings.problems
    )
    if not settings.enabled:
        detail = "Voix : éteinte. Pour l'allumer : page « Assistant », le nom de l'assistant en haut, puis « Activer la voix »"
        results.append({"name": "voice", "passed": True, "level": "info", "detail": detail})
        return
    results.extend((_engine_check("stt", settings.stt, settings), _engine_check("tts", settings.tts, settings)))


def _engine_check(kind: Literal["stt", "tts"], choice: EngineChoice, settings: VoiceSettings) -> dict[str, Any]:
    trouble, remedy = _trouble(kind, choice, settings)
    label = "reconnaissance" if kind == "stt" else "synthèse"
    check = {
        "name": f"voice_{kind}",
        "passed": True,
        "level": "warn" if trouble else "ok",
        "engine": choice.engine,
        "available": not trouble,
        "detail": f"{_CANNOT[kind]} : {trouble}" if trouble else f"Voix, {label} : prête avec « {choice.engine} »",
    }
    return {**check, "remedy": remedy} if remedy else check


def _trouble(kind: Literal["stt", "tts"], choice: EngineChoice, settings: VoiceSettings) -> tuple[str, str]:
    """Pourquoi ce moteur ne servira pas, et quoi faire ; deux textes vides s'il est prêt."""
    from grimoire.voice.engines import VoiceError, get_spec, install_hint, installed, model_cache

    try:
        spec = get_spec(kind, choice.engine)
        if kind == "stt" and not spec.modules:
            return f"la page n'écoute pas avec « {choice.engine} »", "retire `stt:` sous `voice:` dans project-context.yaml"
        if not installed(spec):
            return f"le module « {choice.engine} » n'est pas installé{_weight(choice.engine)}", install_hint(spec.extra)
        cache = model_cache(spec, {"language": settings.language, **choice.options})
    except VoiceError as exc:  # un réglage qui ne mène à rien
        return exc.reason, ""
    if kind == "tts" and settings.allow_download:  # le modèle d'écoute, lui, attend un clic, quoi que dise le projet
        return "", ""
    if cache is None or cache.ok:
        return "", ""
    return f"le modèle de « {choice.engine} » n'est pas téléchargé{_weight(choice.engine)}", _DOWNLOAD[kind]


#: Un modèle se télécharge avec l'accord de la personne : d'un clic pour l'écoute, par un réglage pour une voix qui lit.
_DOWNLOAD = {
    "stt": "ouvre la page « Assistant » du cockpit et clique sur « Parler »",
    "tts": "écris `allow_download: true` sous `voice:` dans project-context.yaml",
}


def _weight(engine: str) -> str:
    if engine != "qwen3-tts-clone":
        return ""
    from grimoire.voice.qwen_tts_engine import EXPECTED_MEMORY_GB

    return f" (il lui faut environ {EXPECTED_MEMORY_GB} Go de mémoire)"
