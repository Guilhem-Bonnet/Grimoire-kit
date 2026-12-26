"""Le contrôle vocal de `grimoire doctor` (#1343 V1)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from rich.console import Console
from typer.testing import CliRunner

from grimoire.cli.cmd_doctor import render
from grimoire.cli.doctor_voice import apply_voice_check
from grimoire.voice.settings import set_personal_choice


def _run(data: dict) -> dict[str, dict]:
    results: list[dict] = []
    apply_voice_check(data, results)
    assert all(r["passed"] for r in results)  # jamais FAIL : le texte reste intact
    out: dict[str, dict] = {}
    for r in results:  # plusieurs problèmes de réglages : on garde leurs textes ensemble
        if r["name"] in out:
            r = {**r, "detail": out[r["name"]]["detail"] + " | " + r["detail"]}
        out[r["name"]] = r
    return out


@pytest.mark.parametrize("engines", [True, False])
def test_without_the_voice_one_line_says_where_to_turn_it_on(monkeypatch: pytest.MonkeyPatch, engines: bool) -> None:
    monkeypatch.setattr("grimoire.voice.engines._module_installed", lambda _m: engines)
    out = _run({})
    assert set(out) == {"voice"}
    assert out["voice"]["level"] == "info"
    assert "page « Assistant »" in out["voice"]["detail"]


@pytest.mark.parametrize(("project", "person", "checked"), [("text", True, True), ("voice", False, False)])
def test_the_choice_of_the_person_comes_before_the_project(
    project: str, person: bool, checked: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GRIMOIRE_COCKPIT_HOME", str(tmp_path))
    set_personal_choice(person)
    assert ("voice_stt" in _run({"interaction": {"mode": project}})) is checked


def test_voice_mode_flags_a_model_missing_from_the_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("grimoire.voice.engines._module_installed", lambda _m: True)
    monkeypatch.setattr("grimoire.voice.faster_whisper_engine.model_cached", lambda _o: False)
    monkeypatch.setattr("grimoire.voice.pocket_tts_engine.model_cached", lambda _o: True)
    out = _run({"interaction": {"mode": "voice"}, "voice": {"tts": "pocket-tts"}})
    assert out["voice_stt"]["level"] == "warn" and out["voice_stt"]["available"] is False
    assert "n'est pas téléchargé" in out["voice_stt"]["detail"]
    assert "Parler" in out["voice_stt"]["remedy"]
    assert out["voice_tts"]["level"] == "ok" and "remedy" not in out["voice_tts"]


def test_the_project_allows_the_download_of_a_reading_voice_never_of_the_listening_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("grimoire.voice.engines._module_installed", lambda _m: True)
    monkeypatch.setattr("grimoire.voice.faster_whisper_engine.model_cached", lambda _o: False)
    monkeypatch.setattr("grimoire.voice.pocket_tts_engine.model_cached", lambda _o: False)
    out = _run({"interaction": {"mode": "voice"}, "voice": {"tts": "pocket-tts", "allow_download": True}})
    assert out["voice_tts"]["level"] == "ok"
    assert out["voice_stt"]["level"] == "warn" and "Parler" in out["voice_stt"]["remedy"]


def test_voice_mode_without_the_engine_says_what_to_install(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("grimoire.voice.engines._module_installed", lambda _m: False)
    out = _run({"interaction": {"mode": "voice"}})
    assert out["voice_stt"]["level"] == "warn"
    assert "Tu ne peux pas parler à Grimoire" in out["voice_stt"]["detail"]
    assert "grimoire-kit[ecoute]" in out["voice_stt"]["remedy"]
    assert out["voice_tts"]["level"] == "ok", "la voix du navigateur répond"


def test_voice_mode_with_engines_installed_is_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("grimoire.voice.engines._module_installed", lambda _m: True)
    monkeypatch.setattr("grimoire.voice.engines.model_cache", lambda *_a: None)
    out = _run({"interaction": {"mode": "voice"}})
    assert {out[k]["level"] for k in ("voice_stt", "voice_tts")} == {"ok"}


def test_the_browser_can_read_aloud_but_the_page_does_not_listen_with_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("grimoire.voice.engines._module_installed", lambda _m: False)
    out = _run({"interaction": {"mode": "voice"}, "voice": {"stt": "browser", "tts": "browser"}})
    assert out["voice_tts"]["level"] == "ok"
    assert out["voice_stt"]["level"] == "warn" and "n'écoute pas avec" in out["voice_stt"]["detail"]
    assert "stt:" in out["voice_stt"]["remedy"]


def test_unknown_engine_and_bad_settings_are_reported() -> None:
    out = _run({"interaction": {"mode": "voice"}, "voice": {"tts": "qwen9", "idle_unload_seconds": "soon"}})
    assert "inconnu" in out["voice_tts"]["detail"] and out["voice_tts"]["level"] == "warn"
    assert "idle_unload_seconds" in out["voice_settings"]["detail"]


def test_a_setting_that_leads_nowhere_is_not_called_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("grimoire.voice.engines._module_installed", lambda _m: True)
    voice = {"stt": {"engine": "faster-whisper", "model": "smal"}, "tts": "pocket-tts", "language": "../voix", "allow_download": True}
    out = _run({"interaction": {"mode": "voice"}, "voice": voice})
    assert out["voice_stt"]["level"] == "warn" and "n'existe pas, « smal »" in out["voice_stt"]["detail"]
    assert out["voice_tts"]["level"] == "warn" and "n'est pas une langue" in out["voice_tts"]["detail"]


def test_text_output_prints_each_line() -> None:
    console = Console(record=True, width=200)
    results: list[dict] = []
    apply_voice_check({}, results)
    for result in results:
        render(result, console)
    text = console.export_text()
    assert "Voix : éteinte" in text and "voice.stt" not in text


def test_grimoire_doctor_reports_voice_entries(tmp_path: Path) -> None:
    from grimoire.cli.app import app

    runner = CliRunner()
    runner.invoke(app, ["init", str(tmp_path)])
    ctx = tmp_path / "project-context.yaml"
    ctx.write_text(
        ctx.read_text(encoding="utf-8") + "\ninteraction:\n  mode: voice\nvoice:\n  tts: browser\n", encoding="utf-8"
    )
    result = runner.invoke(app, ["doctor", str(tmp_path), "--output", "json"])
    payload = json.loads(result.output[result.output.index("{") :])
    checks = payload.get("checks") or payload.get("results") or []
    names = {c["name"]: c for c in checks}
    assert {"voice_stt", "voice_tts"} <= set(names)
    assert names["voice_tts"]["engine"] == "browser" and names["voice_tts"]["level"] == "ok"


def test_voice_mode_reports_qwen_engine_memory_and_missing_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("grimoire.voice.engines._module_installed", lambda _m: True)
    monkeypatch.setattr("grimoire.voice.faster_whisper_engine.model_cached", lambda _o: True)
    monkeypatch.setattr("grimoire.voice.qwen_tts_engine.model_cached", lambda _o=None: False)
    out = _run({"interaction": {"mode": "voice"}})  # qwen_tts « installé » : moteur retenu par défaut
    tts = out["voice_tts"]
    assert tts["engine"] == "qwen3-tts-clone"
    assert tts["level"] == "warn" and "n'est pas téléchargé" in tts["detail"]
    assert "6 Go" in tts["detail"]


def test_voice_mode_qwen_missing_package_points_at_its_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("grimoire.voice.engines._module_installed", lambda m: m != "qwen_tts")
    out = _run({"interaction": {"mode": "voice"}, "voice": {"tts": "qwen3-tts-clone"}})
    assert out["voice_tts"]["level"] == "warn"
    assert "voice-qwen" in out["voice_tts"]["remedy"]
