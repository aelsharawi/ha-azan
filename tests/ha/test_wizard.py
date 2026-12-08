"""Check the download, detection, test playback and upgrade paths."""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import UUID

import pytest
from aiohttp import ClientConnectionError
from homeassistant.components.media_player.const import MediaPlayerEntityFeature
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.azan.audio import Part
from custom_components.azan.prayer_times import PRAYERS
from custom_components.azan.schedule import Event
from custom_components.azan.setup_support import (
    CHIME_SOURCE,
    calculation_defaults,
    detect_speakers,
    probe_echo_url,
    speaker_type,
)
from custom_components.azan.voices import (
    MAX_VOICE_BYTES,
    VoiceDownloadError,
    download_voice,
    load_catalog,
    validate_catalog,
)

LOCATION = {
    "name": "Cairo", "latitude": 30.0444, "longitude": 31.2357, "time_zone": "Africa/Cairo",
    "method": "egypt", "school": "shafi", "high_lat": "none",
}
AUDIO = b"synthetic test bytes"


@pytest.mark.parametrize(("country", "method", "school"), [
    ("EG", "egypt", "shafi"), ("SA", "makkah", "shafi"), ("AE", "dubai", "shafi"),
    ("KW", "kuwait", "shafi"), ("QA", "qatar", "shafi"), ("SG", "singapore", "shafi"),
    ("MY", "jakim", "shafi"), ("ID", "kemenag", "shafi"), ("TR", "turkey", "hanafi"),
    ("IR", "tehran", "shafi"), ("PK", "karachi", "hanafi"), ("IN", "karachi", "hanafi"),
    ("BD", "karachi", "hanafi"), ("AF", "karachi", "hanafi"), ("US", "isna", "shafi"),
    ("CA", "isna", "shafi"), ("GB", "mwl", "shafi"), ("DE", "mwl", "shafi"),
    ("UZ", "mwl", "hanafi"), (None, "mwl", "shafi"),
])
def test_calculation_defaults(country, method, school):
    assert calculation_defaults(country, 48) == {
        "method": method, "school": school, "high_lat": "none",
    }
    assert calculation_defaults(country, -48.01)["high_lat"] == "angle based"


@pytest.mark.parametrize(("platform", "kind"), [
    ("alexa_media", "alexa"), ("cast", "cast"), ("sonos", "sonos"), ("apple_tv", "airplay"),
    ("airplay", "airplay"), ("homepod", "airplay"), ("music_assistant", "music_assistant"),
    ("esphome", "esphome"), ("squeezebox", "generic"), ("mpd", "generic"),
    ("vlc_telnet", "generic"), ("dlna_dmr", "generic"), (None, "generic"),
])
def test_classification(platform, kind):
    assert speaker_type(platform) == kind


def _speaker(hass, platform, name, state="idle", **attributes):
    entity = er.async_get(hass).async_get_or_create(
        "media_player", platform, name, suggested_object_id=name, original_name=name,
    )
    hass.states.async_set(entity.entity_id, state, {"friendly_name": name, **attributes})
    return entity.entity_id


async def test_default_speakers(hass):
    features = MediaPlayerEntityFeature.MEDIA_ANNOUNCE | MediaPlayerEntityFeature.PLAY_MEDIA
    echo = _speaker(hass, "alexa_media", "Echo")
    cast = _speaker(hass, "cast", "Nest", supported_features=features)
    _speaker(hass, "cast", "Television", device_class="tv", supported_features=features)
    _speaker(hass, "cast", "Group", cast_type="group", supported_features=features)
    _speaker(hass, "alexa_media", "Offline", state="unavailable")
    players = detect_speakers(hass)
    assert len(players) == 5
    assert {speaker.entity_id for speaker in players if speaker.recommended} == {echo, cast}


@pytest.fixture
def voice():
    return replace(
        load_catalog()["beautiful-adhan"], sha256=hashlib.sha256(AUDIO).hexdigest(),
    )


def test_catalogue_schema_and_licences():
    real = load_catalog()
    assert {item.suitability for item in real.values()} >= {"fajr", "regular"}
    assert validate_catalog([]) == {}
    record = {key: value for key, value in asdict(real["malmo-fajr"]).items() if value is not None}
    for field, value in [
        ("sha256", "abc"), ("licence", "CC-BY-NC-4.0"), ("id", "../recording"),
        ("download_url", "http://example.test/file.mp3"), ("duration", True),
        ("duration", float("nan")), ("suitability", "sunrise"),
    ]:
        with pytest.raises(ValueError, match="Invalid voice catalogue entry"):
            validate_catalog([{**record, field: value}])
    with pytest.raises(ValueError, match="Invalid voice catalogue fields"):
        validate_catalog([{"id": "incomplete"}])
    with pytest.raises(ValueError, match="Invalid voice catalogue entry"):
        validate_catalog([record, record])


async def test_download_success_and_cache(hass, aioclient_mock, tmp_path, voice):
    aioclient_mock.get(voice.download_url, content=AUDIO)
    path = await download_voice(hass, voice, tmp_path / "packs")
    assert path.read_bytes() == AUDIO
    assert await download_voice(hass, voice, tmp_path / "packs") == path
    assert len(aioclient_mock.mock_calls) == 1


@pytest.mark.parametrize(("response", "reason"), [
    ({"status": 503}, "voice_download_failed"),
    ({"exc": ClientConnectionError}, "voice_download_failed"),
    ({"content": b"different"}, "voice_hash_mismatch"),
    ({"headers": {"Content-Length": str(MAX_VOICE_BYTES + 1)}}, "voice_too_large"),
    ({"content": b"too much audio", "headers": {"Content-Length": "1"}}, "voice_too_large"),
])
async def test_failed_download_keeps_target_atomic(hass, aioclient_mock, tmp_path, voice, response, reason):
    aioclient_mock.get(voice.download_url, **response)
    if response.get("content") == b"too much audio":
        with (patch("custom_components.azan.voices.MAX_VOICE_BYTES", 4),
              pytest.raises(VoiceDownloadError, match=reason)):
            await download_voice(hass, voice, tmp_path)
    else:
        with pytest.raises(VoiceDownloadError, match=reason):
            await download_voice(hass, voice, tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(("status", "length", "expected"), [(200, 32, True), (200, 99, False), (401, 32, False)])
async def test_echo_head_probe(hass, aioclient_mock, status, length, expected):
    token = UUID(int=21)
    url = "https://ha.example.test"
    filename = f"echo-check-{token.hex}.txt"
    aioclient_mock.head(f"{url}/local/azan/{filename}", status=status, headers={
        "Content-Length": str(length),
    })
    with patch("custom_components.azan.setup_support.uuid4", return_value=token):
        assert await probe_echo_url(hass, url) is expected
    assert not Path(hass.config.path("www", "azan", filename)).exists()
    assert not await probe_echo_url(hass, "https://127.0.0.1")
    assert len(aioclient_mock.mock_calls) == 1


async def _start(hass):
    await hass.config.async_update(
        latitude=LOCATION["latitude"], longitude=LOCATION["longitude"],
        time_zone=LOCATION["time_zone"], country="EG",
    )
    flow = hass.config_entries.flow
    result = await flow.async_init("azan", context={"source": SOURCE_USER})
    return flow, result["flow_id"]


async def _advance(hass, manager, flow_id, data):
    result = await manager.async_configure(flow_id, data)
    while result["type"] == FlowResultType.SHOW_PROGRESS:
        await hass.async_block_till_done(wait_background_tasks=True)
        result = await manager.async_configure(flow_id)
    return result


async def test_full_wizard_with_echo_and_real_media_service(hass, aioclient_mock, tmp_path):
    hass.config.config_dir = str(tmp_path)
    cast = _speaker(hass, "cast", "Nest", supported_features=MediaPlayerEntityFeature.MEDIA_ANNOUNCE)
    echo = _speaker(hass, "alexa_media", "Echo")
    hass.config.internal_url = "http://homeassistant.example.test:8123"
    hass.config.external_url = "https://ha.example.test"
    actual_calls = []

    async def play_media(call):
        actual_calls.append(call.data)
        for state in ("playing", "idle"):
            hass.states.async_set(cast, state, {"supported_features": MediaPlayerEntityFeature.PLAY_MEDIA})
            await asyncio.sleep(0)

    async def accept_action(call):
        actual_calls.append(call.data)

    hass.services.async_register("media_player", "play_media", play_media)
    hass.services.async_register("media_player", "volume_set", accept_action)
    hass.services.async_register("notify", "alexa_media", accept_action)
    catalog = {key: replace(item, sha256=hashlib.sha256(AUDIO).hexdigest())
               for key, item in load_catalog().items()}
    for item in catalog.values():
        aioclient_mock.get(item.download_url, content=AUDIO)

    async def convert(_hass, _entry, sources, _lock, **kwargs):
        return {source: [Part("echo-test.mp3", 0)] for source in sources.values()}

    with (
        patch("custom_components.azan.voice_flow.load_catalog", return_value=catalog),
        patch("custom_components.azan.wizard.which", return_value="/usr/bin/ffmpeg"),
        patch("custom_components.azan.wizard.probe_echo_url", AsyncMock(return_value=True)),
        patch("custom_components.azan.repairs.probe_echo_url", AsyncMock(return_value=True)),
        patch("custom_components.azan.wizard.prepare_audio", side_effect=convert),
        patch("custom_components.azan.setup_support.prepare_audio", side_effect=convert),
        patch("custom_components.azan.coordinator.prepare_audio", side_effect=convert) as runtime_convert,
    ):
        manager, flow_id = await _start(hass)
        speakers = await _advance(hass, manager, flow_id, {})
        assert speakers["step_id"] == "wizard_speakers"
        assert {item for key in speakers["data_schema"].schema
                if str(key) == "speaker_entities" for item in key.default()} == {cast, echo}
        assert (await _advance(hass, manager, flow_id, {}))["step_id"] == "voices"
        assert (await _advance(hass, manager, flow_id, {}))["step_id"] == "echo_ready"
        assert len(aioclient_mock.mock_calls) == 2
        assert (await _advance(hass, manager, flow_id, {}))["step_id"] == "wizard_extras"
        assert (await _advance(hass, manager, flow_id, {}))["step_id"] == "wizard_test"
        test = await _advance(hass, manager, flow_id, {"test_action": "play"})
        assert test["step_id"] == "wizard_test_results"
        assert "Nest" in test["description_placeholders"]["successful"]
        assert "Echo" in test["description_placeholders"]["successful"]
        assert any(call.get("media_content_id", "").endswith(CHIME_SOURCE) for call in actual_calls)
        assert any("echo-test.mp3" in call.get("message", "") for call in actual_calls)
        result = await manager.async_configure(flow_id, {})
        await hass.async_block_till_done(wait_background_tasks=True)
        assert runtime_convert.await_args.kwargs["prepared"]

    assert result["type"] == FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.data["method"] == "egypt"
    assert {item["entity_id"]: item["type"] for item in entry.options["speakers"]} == {
        cast: "cast", echo: "alexa",
    }
    assert "malmo-fajr" in entry.options["fajr_azan_source"]
    assert all("beautiful-adhan" in entry.options[f"{prayer}_azan_source"] for prayer in PRAYERS[1:])
    assert entry.options["fajr_reminder_minutes"] == 0
    assert entry.options["isha_reminder_source"] == CHIME_SOURCE
    assert entry.options["isha_volume"] == 0.7
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_migrate_unchanged_entry(hass):
    options = {"speakers": [], "fajr_volume": 0.35, "fajr_azan_source": "/local/azan/old.mp3"}
    entry = MockConfigEntry(domain="azan", version=1, title="Cairo", data=LOCATION, options=options)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.version == 2
    assert entry.data == LOCATION
    assert entry.options == options
    issue = ir.async_get(hass).async_get_issue("azan", f"{entry.entry_id}_voice_file_missing")
    assert issue is not None
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_notifications_without_speakers(hass):
    entry = MockConfigEntry(domain="azan", version=2, title="Cairo", data=LOCATION, options={
        "notifications_only": True, "fajr_reminder_minutes": 0, "dhuhr_reminder_minutes": 15,
    })
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    coordinator = entry.runtime_data
    with patch("custom_components.azan.coordinator.persistent_notification.async_create") as notify:
        when = coordinator.today["dhuhr"]
        await coordinator._scheduled(Event(when, "dhuhr", "reminder"), 0)
        await coordinator._scheduled(Event(when, "dhuhr", "azan"), 0)
    assert [call.args[1] for call in notify.call_args_list] == [
        "Dhuhr is in 15 minutes.", "It is time for Dhuhr.",
    ]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_local_recording_picker_and_rerun(hass, tmp_path):
    hass.config.config_dir = str(tmp_path)
    hass.config.media_dirs = {"local": str(tmp_path / "media")}
    local = tmp_path / "www" / "azan" / "fajr sample.mp3"
    media = tmp_path / "media" / "regular sample.wav"
    for path in (local, media):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(AUDIO)
    player = _speaker(hass, "sonos", "Sonos", supported_features=MediaPlayerEntityFeature.MEDIA_ANNOUNCE)
    manager, flow_id = await _start(hass)
    for step in ("wizard_speakers", "voices"):
        assert (await _advance(hass, manager, flow_id, {}))["step_id"] == step
    result = await _advance(hass, manager, flow_id, {"voice_mode": "files"})
    assert result["step_id"] == "voice_sources"
    assert (await _advance(hass, manager, flow_id, {}))["step_id"] == "wizard_extras"
    assert (await _advance(hass, manager, flow_id, {}))["step_id"] == "wizard_test"
    result = await manager.async_configure(flow_id, {})
    entry = result["result"]
    assert entry.options["fajr_azan_source"] == "/local/azan/fajr%20sample.mp3"
    assert entry.options["isha_azan_source"] == "media-source://media_source/local/regular sample.wav"
    assert entry.options["speakers"] == [{"entity_id": player, "type": "sonos"}]
    options = hass.config_entries.options
    result = await options.async_init(entry.entry_id)
    options_id = result["flow_id"]
    result = await options.async_configure(options_id, {"next_step_id": "rerun_wizard"})
    assert result["step_id"] == "wizard_location"
    for step in ("wizard_speakers", "voices", "wizard_extras", "wizard_test"):
        assert (await _advance(hass, options, options_id, {}))["step_id"] == step
    assert (await _advance(hass, options, options_id, {}))["type"] == FlowResultType.CREATE_ENTRY
    assert len(hass.config_entries.async_entries("azan")) == 1
    await hass.async_block_till_done(wait_background_tasks=True)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_retry_failed_download_to_private_media(hass, aioclient_mock, tmp_path):
    hass.config.config_dir = str(tmp_path)
    hass.config.media_dirs = {"local": str(tmp_path / "media")}
    entry = MockConfigEntry(domain="azan", version=2, title="Cairo", data=LOCATION)
    entry.add_to_hass(hass)
    catalog = {key: replace(item, sha256=hashlib.sha256(AUDIO).hexdigest())
               for key, item in load_catalog().items()}
    regular = catalog["madinah"]
    with patch("custom_components.azan.config_flow.load_catalog", return_value=catalog):
        manager = hass.config_entries.options
        result = await manager.async_init(entry.entry_id)
        flow_id = result["flow_id"]
        assert (await _advance(hass, manager, flow_id, {
            "next_step_id": "more_voices",
        }))["step_id"] == "voice_choices"
        consent = await _advance(hass, manager, flow_id, {
            "voice_storage": "media", "fajr": "off", **dict.fromkeys(PRAYERS[1:], "madinah"),
        })
        assert consent["step_id"] == "voice_consent"
        assert consent["description_placeholders"]["destination"] == str(tmp_path / "media" / "azan")
        aioclient_mock.get(regular.download_url, content=b"hash mismatch")
        retry = await _advance(hass, manager, flow_id, {})
        assert retry["step_id"] == "voice_consent"
        assert retry["errors"] == {"base": "voice_hash_mismatch"}
        assert not (tmp_path / "media" / "azan").exists()
        aioclient_mock.clear_requests()
        aioclient_mock.get(regular.download_url, content=AUDIO)
        result = await _advance(hass, manager, flow_id, {})
        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert entry.options["asr_azan_source"] == f"media-source://media_source/local/azan/{regular.filename}"
        assert (tmp_path / "media" / "azan" / regular.filename).read_bytes() == AUDIO
        assert not (tmp_path / "www" / "azan" / "packs").exists()
