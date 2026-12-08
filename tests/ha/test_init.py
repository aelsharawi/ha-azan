"""Exercise entity setup, service dispatch and speaker volume restoration."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.components.media_player.const import MediaPlayerEntityFeature
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.azan.audio import Part
from custom_components.azan.schedule import Event

SOURCE = "https://recording.example.test/fajr.mp3"
SUHOOR_DUA = "https://recording.example.test/suhoor-dua.mp3"
IFTAR = "https://recording.example.test/iftar.mp3"
SUHOOR_REMINDER = "https://recording.example.test/suhoor-reminder.mp3"
MAGHRIB = "https://recording.example.test/maghrib.mp3"
DUA = "https://recording.example.test/dua.mp3"
ECHO = "media_player.echo"
CAST = "media_player.cast"

LOCATION = {
    "name": "Azan", "latitude": 30.0444, "longitude": 31.2357, "time_zone": "Africa/Cairo",
    "method": "egypt", "school": "shafi", "high_lat": "none",
}


@patch("custom_components.azan.repairs.probe_echo_url", new_callable=AsyncMock, return_value=True)
async def test_entry_entities_and_play(_probe, hass):
    entry = MockConfigEntry(domain="azan", data=LOCATION, options={
        "fajr_azan_source": SOURCE,
        "fajr_volume": 0.35,
        "external_base_url": "https://ha.example.test",
        "speakers": [{"entity_id": ECHO, "type": "alexa"}, {"entity_id": CAST, "type": "generic"}],
        "ramadan_suhoor_source": SUHOOR_DUA,
        "ramadan_iftar_source": IFTAR,
        "ramadan_suhoor_reminder_source": SUHOOR_REMINDER,
    })
    entry.add_to_hass(hass)
    features = MediaPlayerEntityFeature.VOLUME_SET | MediaPlayerEntityFeature.MEDIA_ANNOUNCE
    for entity in (ECHO, CAST):
        hass.states.async_set(entity, "idle", {"volume_level": 0.2, "supported_features": features})

    with patch("custom_components.azan.coordinator.prepare_audio", new_callable=AsyncMock,
               return_value={(SOURCE, 0): [Part("fajr_test_01.mp3", 0)]}) as prepare:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert prepare.await_args.args[2] == {
        "fajr_azan": (SOURCE, 0),
        "ramadan_suhoor_source": (SUHOOR_DUA, 0),
        "ramadan_iftar_source": (IFTAR, 0),
        "ramadan_suhoor_reminder_source": (SUHOOR_REMINDER, 0.7),
    }

    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    for domain, count in {"sensor": 9, "binary_sensor": 1, "switch": 11, "button": 6}.items():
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
    hass.bus.async_listen("azan_event", callback(lambda event: events.append(event.data)))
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


def _record_media(hass, fail=None):
    calls = []
    attributes = {"supported_features": MediaPlayerEntityFeature.PLAY_MEDIA}
    hass.states.async_set(CAST, "idle", attributes)

    async def play_media(call):
        assert call.data["entity_id"] == CAST
        source = call.data["media_content_id"]
        calls.append(source)
        if source == fail:
            raise HomeAssistantError("Test playback failure")
        for state in ("playing", "idle"):
            hass.states.async_set(CAST, state, attributes)
            await asyncio.sleep(0)

    hass.services.async_register("media_player", "play_media", play_media)
    return calls


async def test_ramadan_entities_and_manual_play(hass, freezer):
    freezer.move_to(datetime(2026, 2, 17, 12, tzinfo=UTC))
    entry = MockConfigEntry(domain="azan", data={**LOCATION, "method": "makkah"}, options={
        "hijri_adjustment": 1,
        "ramadan_iftar_source": IFTAR,
        "ramadan_suhoor_reminder_source": SUHOOR_REMINDER,
        "speakers": [{"entity_id": CAST, "type": "generic"}],
    })
    entry.add_to_hass(hass)
    media_calls = _record_media(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    entity_ids = {entity.unique_id: entity.entity_id for entity in entities}
    date_state = hass.states.get(entity_ids[f"{entry.entry_id}_hijri_date"])
    assert date_state.state == "1447-09-01"
    expected = {
        "year": 1447, "month": 9, "day": 1, "month_name_en": "Ramadan",
        "month_name_ar": "رمضان", "adjustment": 1,
    }
    assert {key: date_state.attributes[key] for key in expected} == expected
    assert hass.states.get(entity_ids[f"{entry.entry_id}_ramadan"]).state == "on"
    times = entry.runtime_data.today
    assert times["isha"] - times["maghrib"] == timedelta(minutes=120)

    for kind, prayer in [("ramadan_dua", "maghrib"), ("suhoor", "fajr")]:
        await hass.services.async_call(
            "azan", "play", {"prayer": prayer, "kind": kind}, blocking=True,
        )
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                "azan", "play", {"prayer": "dhuhr", "kind": kind}, blocking=True,
            )
    assert media_calls == [IFTAR, SUHOOR_REMINDER]

    await hass.services.async_call("switch", "turn_on", {
        "entity_id": entity_ids[f"{entry.entry_id}_mute"],
    }, blocking=True)
    await hass.services.async_call(
        "azan", "play", {"prayer": "maghrib", "kind": "ramadan_dua"}, blocking=True,
    )
    # Mute only affects automatic playback; manual tests still play.
    assert media_calls == [IFTAR, SUHOOR_REMINDER, IFTAR]
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("fail", [None, IFTAR])
async def test_scheduled_iftar_sequence(hass, freezer, fail):
    freezer.move_to(datetime(2026, 2, 18, 12, tzinfo=UTC))
    entry = MockConfigEntry(domain="azan", data=LOCATION, options={
        "ramadan_iftar_source": IFTAR,
        "maghrib_azan_source": MAGHRIB,
        "maghrib_dua_source": DUA,
        "speakers": [{"entity_id": CAST, "type": "generic"}],
    })
    entry.add_to_hass(hass)
    media_calls = _record_media(hass, fail)
    events = []
    hass.bus.async_listen("azan_event", callback(lambda event: events.append(event.data)))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    coordinator = entry.runtime_data
    await coordinator._scheduled(Event(coordinator.today["maghrib"], "maghrib", "azan"), 0)
    await hass.async_block_till_done()
    assert media_calls == [IFTAR, MAGHRIB, DUA]
    assert [(event["kind"], event["phase"]) for event in events] == [
        (kind, phase) for kind in ("ramadan_dua", "azan", "dua") for phase in ("start", "end")
    ]
    assert await hass.config_entries.async_unload(entry.entry_id)
