"""Exercise recitation entities, playback, and interruption in Home Assistant."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
)

from custom_components.azan import coordinator as coordinator_module
from custom_components.azan import player
from custom_components.azan.audio import Part
from custom_components.azan.recitations import RecitationEvent
from custom_components.azan.schedule import Event

CAST = "media_player.cast"
ECHO = "media_player.echo"
AZAN = "https://recording.example.test/azan.mp3"
RECITATION = "https://recording.example.test/kahf.mp3"
REMINDER = "https://recording.example.test/reminder.mp3"
SUHOOR = "https://recording.example.test/suhoor.mp3"
LOCATION = {
    "name": "Azan", "latitude": 30.0444, "longitude": 31.2357, "time_zone": "Africa/Cairo",
    "method": "egypt", "school": "shafi", "high_lat": "none",
}
FRIDAY = datetime(2026, 12, 4, 8, tzinfo=UTC)


async def _setup(hass, **options):
    entry = MockConfigEntry(domain="azan", data=LOCATION, options={
        "recitations": [{"id": "kahf", "name": "Surat Al-Kahf", "source": RECITATION,
                         "trigger": "time", "time": "10:00:00", "weekdays": [4]}],
        "dhuhr_azan_source": AZAN,
        "dhuhr_reminder_source": REMINDER,
        "ramadan_suhoor_reminder_source": SUHOOR,
        "speakers": [{"entity_id": CAST, "type": "generic"}],
        **options,
    })
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _media(hass, hold=None):
    calls = []
    started = asyncio.Event()
    attributes = {"volume_level": 0.2}
    hass.states.async_set(CAST, "idle", attributes)

    async def play(call):
        assert call.data["entity_id"] == CAST
        url = call.data["media_content_id"]
        calls.append(("play", url))
        hass.states.async_set(CAST, "playing", attributes)
        if url == hold:
            started.set()
        else:
            await asyncio.sleep(0)
            hass.states.async_set(CAST, "idle", attributes)

    async def stop(call):
        calls.append(("stop", call.data["entity_id"]))
        hass.states.async_set(CAST, "idle", attributes)

    async def set_volume(call):
        calls.append(("volume", call.data["volume_level"]))

    hass.services.async_register("media_player", "play_media", play)
    hass.services.async_register("media_player", "media_stop", stop)
    hass.services.async_register("media_player", "volume_set", set_volume)
    return calls, started


def _entities(hass, entry):
    return {(entity.domain, entity.unique_id.removeprefix(f"{entry.entry_id}_")): entity.entity_id
            for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)}


async def test_recitation_entities_schedule_and_removal(hass, freezer):
    freezer.move_to(FRIDAY - timedelta(seconds=10))
    calls, _ = _media(hass)
    entry = await _setup(hass)
    ids = _entities(hass, entry)
    switch = ids["switch", "recitation_kahf"]
    button = ids["button", "recitation_kahf"]
    sensor = ids["sensor", "next_recitation"]
    assert hass.states.get(switch).state == "on"
    assert hass.states.get(switch).attributes["icon"] == "mdi:book-open-variant"
    assert hass.states.get(button).attributes["friendly_name"] == f"{entry.title} Play Surat Al-Kahf"
    assert datetime.fromisoformat(hass.states.get(sensor).state) == FRIDAY
    assert hass.states.get(sensor).attributes["name"] == "Surat Al-Kahf"
    assert hass.states.get(sensor).attributes["recitation_id"] == "kahf"

    done = asyncio.Event()
    @callback
    def record_end(event):
        if event.data["phase"] == "end":
            done.set()

    hass.bus.async_listen("azan_event", record_end)
    freezer.move_to(FRIDAY)
    async_fire_time_changed(hass, FRIDAY)
    await asyncio.wait_for(done.wait(), timeout=5)
    await hass.async_block_till_done()
    assert calls == [("volume", 0.4), ("play", RECITATION), ("volume", 0.2)]
    assert datetime.fromisoformat(hass.states.get(sensor).state) == FRIDAY + timedelta(days=7)
    await hass.services.async_call("switch", "turn_off", {"entity_id": switch}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(sensor).state == "unknown"
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    assert calls.count(("play", RECITATION)) == 2

    hass.config_entries.async_update_entry(entry, options={**entry.options, "recitations": []})
    await hass.async_block_till_done()
    assert er.async_get(hass).async_get(switch) is None
    assert er.async_get(hass).async_get(button) is None
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_mute_blocks_scheduled_recitation_but_allows_manual_action(hass, freezer):
    freezer.move_to(FRIDAY - timedelta(minutes=1))
    calls, _ = _media(hass)
    entry = await _setup(hass, recitation_volume=0.28)
    coordinator = entry.runtime_data
    event = coordinator.next_recitation
    assert event is not None
    await hass.services.async_call("switch", "turn_on", {
        "entity_id": _entities(hass, entry)["switch", "mute"],
    }, blocking=True)
    await coordinator._scheduled(event, coordinator._generation)
    assert calls == []
    assert coordinator._handled(event)

    for fields in ({"recitation_id": "kahf", "target": [CAST]}, {"name": "Surat Al-Kahf"}):
        await hass.services.async_call("azan", "play_recitation", fields, blocking=True)
    assert calls == [("volume", 0.28), ("play", RECITATION), ("volume", 0.2)] * 2
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_scheduled_recitation_skips_active_azan(hass, freezer):
    freezer.move_to(FRIDAY - timedelta(minutes=1))
    calls, started = _media(hass, hold=AZAN)
    entry = await _setup(hass)
    coordinator = entry.runtime_data
    task = asyncio.create_task(hass.services.async_call(
        "azan", "play", {"prayer": "dhuhr", "kind": "azan"}, blocking=True,
    ))
    await asyncio.wait_for(started.wait(), timeout=5)
    event = coordinator.next_recitation
    assert event is not None
    await coordinator._scheduled(event, coordinator._generation)
    assert coordinator._handled(event)
    assert calls == [("volume", 0.5), ("play", AZAN)]
    await hass.services.async_call("azan", "stop", {}, blocking=True)
    await task
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(("prayer", "kind", "url"), [
    ("dhuhr", "azan", AZAN), ("dhuhr", "reminder", REMINDER), ("fajr", "suhoor", SUHOOR),
])
async def test_scheduled_prayer_playback_preempts_recitation(hass, freezer, prayer, kind, url):
    freezer.move_to(FRIDAY - timedelta(minutes=1))
    calls, started = _media(hass, hold=RECITATION)
    entry = await _setup(hass)
    events = async_capture_events(hass, "azan_event")
    coordinator = entry.runtime_data
    recitation = coordinator.next_recitation
    assert isinstance(recitation, RecitationEvent)
    task = asyncio.create_task(coordinator._scheduled(recitation, coordinator._generation))
    await asyncio.wait_for(started.wait(), timeout=5)
    active = coordinator._active
    assert active is not None

    event = Event(coordinator.today[prayer], prayer, kind)
    await coordinator._scheduled(event, coordinator._generation)
    await task
    await hass.async_block_till_done()
    assert active.cancelled()
    assert calls == [
        ("volume", 0.4), ("play", RECITATION), ("stop", CAST), ("volume", 0.2),
        ("volume", 0.5), ("play", url), ("volume", 0.2),
    ]
    assert [(event.data["kind"], event.data["phase"]) for event in events] == [
        ("recitation", "start"), ("recitation", "end"), (kind, "start"), (kind, "end"),
    ]
    interrupted = events[1].data
    assert interrupted["interrupted"] is True
    assert interrupted["recitation_id"] == "kahf" and interrupted["name"] == "Surat Al-Kahf"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_stop_action_interrupts_manual_recitation(hass, freezer):
    freezer.move_to(FRIDAY - timedelta(minutes=1))
    calls, started = _media(hass, hold=RECITATION)
    entry = await _setup(hass)
    events = async_capture_events(hass, "azan_event")
    task = asyncio.create_task(hass.services.async_call(
        "azan", "play_recitation", {"recitation_id": "kahf"}, blocking=True,
    ))
    await asyncio.wait_for(started.wait(), timeout=5)
    await hass.services.async_call("azan", "stop", {}, blocking=True)
    await task
    await hass.async_block_till_done()
    assert calls[-2:] == [("stop", CAST), ("volume", 0.2)]
    assert [event.data["phase"] for event in events] == ["start", "end"]
    assert events[-1].data["interrupted"] is True
    assert await hass.config_entries.async_unload(entry.entry_id)


@patch("custom_components.azan.repairs.probe_echo_url", new_callable=AsyncMock, return_value=True)
async def test_echo_prepares_recitations_without_delaying_prayer_playback(_probe, hass, monkeypatch):
    converting = asyncio.Event()
    finish = asyncio.Event()
    notified = []
    hass.states.async_set(ECHO, "idle")

    async def prepare(hass, entry_id, sources, lock, *, on_prepared):
        assert sources["recitation_kahf"] == (RECITATION, 0)
        parts = {(AZAN, 0): [Part("azan.mp3", 0)]}
        on_prepared((AZAN, 0), parts[AZAN, 0])
        converting.set()
        await finish.wait()
        return {**parts, (RECITATION, 0): [Part("kahf.mp3", 0)]}

    async def notify(call):
        notified.append(call.data["message"])

    async def set_volume(call):
        pass

    monkeypatch.setattr(coordinator_module, "prepare_audio", prepare)
    hass.services.async_register("notify", "alexa_media", notify)
    hass.services.async_register("media_player", "volume_set", set_volume)
    entry = await _setup(hass, external_base_url="https://ha.example.test", speakers=[
        {"entity_id": ECHO, "type": "alexa"},
    ])
    await asyncio.wait_for(converting.wait(), timeout=5)
    try:
        await asyncio.wait_for(hass.services.async_call(
            "azan", "play", {"prayer": "dhuhr", "kind": "azan"}, blocking=True,
        ), timeout=5)
    finally:
        finish.set()
    await hass.services.async_call("azan", "play_recitation", {"recitation_id": "kahf"}, blocking=True)
    assert notified == [
        '<audio src="https://ha.example.test/local/azan/cache/azan.mp3"/>',
        '<audio src="https://ha.example.test/local/azan/cache/kahf.mp3"/>',
    ]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_echo_plays_all_recitation_parts_and_can_cancel(hass, monkeypatch):
    echo = player.AlexaPlayer(hass, ECHO)
    parts = [Part(f"kahf_{i:02}.mp3", 225) for i in range(32)]
    monkeypatch.setattr(echo, "set_volume", AsyncMock())
    monkeypatch.setattr(echo, "_notify", AsyncMock())
    with monkeypatch.context() as patch:
        patch.setattr(player, "asyncio", SimpleNamespace(sleep=AsyncMock()))
        await echo.play(parts, "https://ha.example.test", 0.4, False)
    assert [call.args[0] for call in echo._notify.await_args_list] == [
        f'<audio src="https://ha.example.test/local/azan/cache/{part.file}"/>' for part in parts
    ]

    echo._notify.reset_mock()
    dispatched = asyncio.Event()
    echo._notify.side_effect = lambda *args, **kwargs: dispatched.set()
    task = asyncio.create_task(echo.play(parts, "https://ha.example.test", 0.4, False))
    await asyncio.wait_for(dispatched.wait(), timeout=5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=5)
    assert echo._notify.await_count == 1
