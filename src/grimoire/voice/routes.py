"""Les routes vocales du cockpit, fusionnées dans les tables de :mod:`grimoire.tools.workspace_routes`."""

from __future__ import annotations

from grimoire.voice import interview, outbox_service, stt_service

_VOICE = "/api/workspace/voice/"

GET_ROUTES = {
    f"{_VOICE}config": stt_service.voice_config,
    f"{_VOICE}outbox": outbox_service.outbox_state,
    f"{_VOICE}interview": interview.interview_view,
}
POST_ROUTES = {
    f"{_VOICE}choice": stt_service.choose_voice,
    f"{_VOICE}transcribe": stt_service.transcribe,
    f"{_VOICE}outbox/play": outbox_service.outbox_play,
}
