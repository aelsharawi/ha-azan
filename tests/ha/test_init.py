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
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.azan.audio import Part
from custom_components.azan.player import GenericPlayer
from custom_components.azan.prayer_times import PRAYERS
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
    for domain, count in {"sensor": 9, "binary_sensor": 1, "switch": 11, "button": 8}.items():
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


@pytest.mark.parametrize("home_zone", ["Africa/Cairo", "UTC"])
@pytest.mark.parametrize("transition", [
    datetime(2026, 4, 23, 22, tzinfo=UTC),  # Skipped midnight, directly to 01:00.
    datetime(2026, 10, 29, 22, tzinfo=UTC),  # Midnight after two occurrences of 23:00.
    datetime(2026, 12, 15, 22, tzinfo=UTC),  # Ordinary midnight.
])
async def test_location_date_refreshes_at_midnight(hass, freezer, home_zone, transition):
    before = transition - timedelta(seconds=15)
    if transition.month == 10:
        before -= timedelta(hours=1)
    freezer.move_to(before)
    await hass.config.async_set_time_zone(home_zone)
    entry = MockConfigEntry(domain="azan", data=LOCATION)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    coordinator = entry.runtime_data
    tomorrow = coordinator.tomorrow
    previous_hijri = coordinator.hijri_date
    if transition.month == 10:
        repeated_hour = transition - timedelta(minutes=59)
        freezer.move_to(repeated_hour)
        async_fire_time_changed(hass, repeated_hour)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert coordinator.hijri_date == previous_hijri
        assert coordinator.tomorrow == tomorrow
    after = transition + timedelta(seconds=6)
    freezer.move_to(after)
    async_fire_time_changed(hass, after)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert coordinator.today == tomorrow
    assert coordinator.hijri_date != previous_hijri
    assert coordinator.next == ("fajr", tomorrow["fajr"])
    registry = er.async_get(hass)
    for prayer in PRAYERS:
        sensor = registry.async_get_entity_id("sensor", "azan", f"{entry.entry_id}_{prayer}")
        assert datetime.fromisoformat(hass.states.get(sensor).state) == tomorrow[prayer]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_recovered_notification_counts_down_only_once(hass, freezer):
    freezer.move_to(datetime(2026, 12, 4, 8, tzinfo=UTC))
    entry = MockConfigEntry(domain="azan", data=LOCATION, options={
        "notifications_only": True, "dhuhr_reminder_minutes": 15,
    })
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    coordinator = entry.runtime_data
    prayer = coordinator.today["dhuhr"].astimezone(UTC)
    event = Event(prayer - timedelta(minutes=15), "dhuhr", "reminder")
    freezer.move_to(prayer - timedelta(minutes=11, seconds=30))
    with patch("custom_components.azan.coordinator.persistent_notification.async_create") as notify:
        await coordinator._recover()
        # A queued alarm and a second restart must both respect the durable marker.
        await coordinator._scheduled(event, 0)
        assert await hass.config_entries.async_reload(entry.entry_id)
        await entry.runtime_data._recover()
    assert [call.args[1] for call in notify.call_args_list] == ["Dhuhr is in 12 minutes."]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_unconfirmed_speaker_excluded_from_following_dua(hass, freezer):
    freezer.move_to(datetime(2026, 12, 4, 8, tzinfo=UTC))
    other = "media_player.second"
    speakers = [{"entity_id": entity, "type": "generic"} for entity in (CAST, other)]
    for entity in (CAST, other):
        hass.states.async_set(entity, "idle", {"supported_features": 0})
    entry = MockConfigEntry(domain="azan", data=LOCATION, options={
        "speakers": speakers, "maghrib_azan_source": MAGHRIB, "maghrib_dua_source": DUA,
    })
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    coordinator = entry.runtime_data
    calls = []

    async def play(player, url, volume):
        calls.append((player.entity_id, url))
        return player.entity_id == CAST

    event = Event(coordinator.today["maghrib"], "maghrib", "azan")
    with (
        patch("custom_components.azan.coordinator.GenericPlayer.play", play),
        patch.object(coordinator, "_notify_failure") as failure,
    ):
        await coordinator._scheduled(event, 0)
        await coordinator._scheduled(event, 0)
    assert sorted(calls) == sorted([(CAST, MAGHRIB), (other, MAGHRIB), (CAST, DUA)])
    failure.assert_awaited_once()
    assert failure.await_args.args[:3] == (speakers[1], "maghrib", "azan")
    assert not coordinator._state["busy"] and not coordinator._state["pending_dua"]
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("recover", [False, True])
@pytest.mark.parametrize("delay", ["speaker", "storage"])
async def test_reminder_speaker_wait_ends_at_prayer(hass, freezer, recover, delay):
    freezer.move_to(datetime(2026, 12, 4, 8, tzinfo=UTC))
    hass.states.async_set(CAST, "idle", {"volume_level": 0.3})
    entry = MockConfigEntry(domain="azan", data=LOCATION, options={
        "speakers": [{"entity_id": CAST, "type": "generic"}],
        "dhuhr_reminder_source": SOURCE, "dhuhr_reminder_minutes": 2,
        "wait_for_speaker_seconds": 300,
    })
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    coordinator = entry.runtime_data
    prayer = coordinator.today["dhuhr"].astimezone(UTC)
    event = Event(prayer - timedelta(minutes=2), "dhuhr", "reminder")
    freezer.move_to(event.when + timedelta(seconds=30 if recover else 0))

    save = coordinator._save

    async def delayed_save():
        await save()
        if delay == "storage" and coordinator._state["playing"]:
            freezer.move_to(prayer)

    async def available(seconds):
        if delay == "speaker":
            freezer.move_to(prayer)
        return True

    with (
        patch("custom_components.azan.player.Player.wait_available", side_effect=available) as wait,
        patch.object(coordinator, "_save", delayed_save),
        patch.object(coordinator, "_event") as emit,
        patch.object(coordinator, "_play_on_speaker") as play,
    ):
        if recover:
            await coordinator._recover()
        else:
            await coordinator._scheduled(event, 0)
        play.assert_not_awaited()
        emit.assert_not_called()
        wait.assert_awaited_once_with(90 if recover else 120)
    assert coordinator._handled(event)
    assert coordinator._state["playing"] is None
    assert not coordinator._state["busy"] and not coordinator._state["saved_volumes"]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_unfinished_generic_playback_is_not_success(hass):
    hass.states.async_set(CAST, "idle")

    async def never_finish(call):
        hass.states.async_set(CAST, "playing")

    hass.services.async_register("media_player", "play_media", never_finish)
    player = GenericPlayer(hass, CAST)
    assert not await player.play(SOURCE, None, timeout=0.1)
