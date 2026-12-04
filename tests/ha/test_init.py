"""Exercise entity setup, service dispatch and speaker volume restoration."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.components.media_player.const import MediaPlayerEntityFeature
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.azan.audio import Part

SOURCE = "https://recording.example.test/fajr.mp3"
ECHO = "media_player.echo"
CAST = "media_player.cast"


async def test_entry_entities_and_play(hass):
    entry = MockConfigEntry(domain="azan", data={
        "name": "Azan", "latitude": 30.0444, "longitude": 31.2357, "time_zone": "Africa/Cairo",
        "method": "egypt", "school": "shafi", "high_lat": "none",
    }, options={
        "fajr_azan_source": SOURCE,
        "fajr_volume": 0.35,
        "external_base_url": "https://ha.example.test",
        "speakers": [{"entity_id": ECHO, "type": "alexa"}, {"entity_id": CAST, "type": "generic"}],
    })
    entry.add_to_hass(hass)
    features = MediaPlayerEntityFeature.VOLUME_SET | MediaPlayerEntityFeature.MEDIA_ANNOUNCE
    for entity in (ECHO, CAST):
        hass.states.async_set(entity, "idle", {"volume_level": 0.2, "supported_features": features})

    with patch("custom_components.azan.coordinator.prepare_audio", new_callable=AsyncMock,
               return_value={(SOURCE, 0): [Part("fajr_test_01.mp3", 0)]}):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    for domain, count in {"sensor": 7, "switch": 11, "button": 6}.items():
        assert sum(entity.domain == domain for entity in entities) == count
    next_sensor = next(entity for entity in entities if entity.unique_id.endswith("_next_prayer"))
    assert hass.states.get(next_sensor.entity_id).attributes["next_prayer"] in {
        "fajr", "dhuhr", "asr", "maghrib", "isha",
    }
    assert entry.runtime_data.today["fajr"].tzinfo is not None

    volume_calls, media_calls, notify_calls, events = [], [], [], []

    async def set_volume(call):
        volume_calls.append(call.data)

    async def play_media(call):
        media_calls.append(call.data)
        for state in ("playing", "idle"):
            hass.states.async_set(
                CAST, state, {"volume_level": 0.35, "supported_features": features},
            )
            await asyncio.sleep(0)

    async def notify(call):
        notify_calls.append(call.data)

    hass.services.async_register("media_player", "volume_set", set_volume)
    hass.services.async_register("media_player", "play_media", play_media)
    hass.services.async_register("notify", "alexa_media", notify)
    hass.bus.async_listen("azan_event", lambda event: events.append(event.data))
    entry.runtime_data.muted = True

    await hass.services.async_call("azan", "play", {
        "prayer": "fajr", "kind": "azan", "target": [CAST, ECHO],
    }, blocking=True)
    await hass.async_block_till_done()
    assert media_calls == [{
        "entity_id": CAST, "media_content_id": SOURCE, "media_content_type": "music",
    }]
    assert notify_calls == [{
        "message": '<audio src="https://ha.example.test/local/azan/cache/fajr_test_01.mp3"/>',
        "target": [ECHO], "data": {"type": "tts"},
    }]
    assert [(event["prayer"], event["phase"]) for event in events] == [
        ("fajr", "start"), ("fajr", "end"),
    ]
    assert len(volume_calls) == 4
    assert {(call["entity_id"], call["volume_level"]) for call in volume_calls} == {
        (CAST, 0.35), (CAST, 0.2), (ECHO, 0.35), (ECHO, 0.2),
    }
    assert await hass.config_entries.async_unload(entry.entry_id)
