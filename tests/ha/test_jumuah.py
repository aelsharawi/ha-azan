"""Verify the Friday azan, its reminder, recovery and configuration."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from test_init import CAST, LOCATION, _record_media

from custom_components.azan.schedule import Event
from custom_components.azan.setup_support import CHIME_SOURCE

URL = "https://recording.example.test/"
DHUHR, REMINDER, DUA, FRIDAY, FRIDAY_REMINDER = (
    f"{URL}{name}.mp3" for name in ("dhuhr", "reminder", "dua", "friday", "friday-reminder")
)
OPTIONS = {
    "speakers": [{"entity_id": CAST, "type": "generic"}],
    "dhuhr_azan_source": DHUHR, "dhuhr_reminder_source": REMINDER, "dhuhr_dua_source": DUA,
    "jumuah_azan_source": FRIDAY, "jumuah_reminder_source": FRIDAY_REMINDER,
    "jumuah_reminder_minutes": 30,
}


async def _setup(hass, options):
    entry = MockConfigEntry(domain="azan", data=LOCATION, options=options)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    return entry


@pytest.mark.parametrize(("day", "blank", "expected"), [
    (4, False, [FRIDAY_REMINDER, REMINDER, FRIDAY, DUA]),
    (4, True, [REMINDER, REMINDER, DHUHR, DUA]),
    (5, False, [REMINDER, DHUHR, DUA]),
])
async def test_friday_sequence(hass, freezer, day, blank, expected):
    freezer.move_to(datetime(2026, 12, day, 8, tzinfo=UTC))
    calls = _record_media(hass)
    options = OPTIONS | ({"jumuah_azan_source": "", "jumuah_reminder_source": ""} if blank else {})
    entry = await _setup(hass, options)
    coordinator = entry.runtime_data
    events = [event for event in coordinator._day_events(
        coordinator._date, coordinator.today, coordinator._timing,
    ) if event.prayer == "dhuhr"]
    for event in events:
        # Run the coordinator's own alarms, so each reminder has to arm the next one.
        freezer.move_to(event.when + timedelta(seconds=1))
        async_fire_time_changed(hass, event.when + timedelta(seconds=1))
        await hass.async_block_till_done(wait_background_tasks=True)
    assert calls == expected
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_dhuhr_reminder_switch_covers_friday_reminder(hass, freezer):
    freezer.move_to(datetime(2026, 12, 4, 8, tzinfo=UTC))
    calls = _record_media(hass)
    entry = await _setup(hass, OPTIONS)
    coordinator = entry.runtime_data
    event = Event(coordinator.today["dhuhr"] - timedelta(minutes=30), "dhuhr", "jumuah_reminder")
    freezer.move_to(event.when)
    coordinator.reminders["dhuhr"] = False
    await coordinator._scheduled(event, 0)
    assert calls == []
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("notifications", [False, True])
async def test_recover_missed_friday_reminder(hass, freezer, notifications):
    freezer.move_to(datetime(2026, 12, 4, 8, tzinfo=UTC))
    calls = _record_media(hass)
    entry = await _setup(hass, {
        "notifications_only": True, "jumuah_reminder_minutes": 30,
    } if notifications else OPTIONS)
    coordinator = entry.runtime_data
    freezer.move_to(coordinator.today["dhuhr"] - timedelta(minutes=28))
    with patch("custom_components.azan.coordinator.persistent_notification.async_create") as notify:
        await coordinator._recover()
        await coordinator._recover()
    if notifications:
        assert [call.args[1] for call in notify.call_args_list] == ["Jumu'ah is in 28 minutes."]
    else:
        assert calls == [FRIDAY_REMINDER]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_interrupted_friday_azan_replays_friday_recording(hass, freezer):
    freezer.move_to(datetime(2026, 12, 4, 8, tzinfo=UTC))
    calls = _record_media(hass)
    entry = await _setup(hass, OPTIONS)
    coordinator = entry.runtime_data
    prayer = coordinator.today["dhuhr"]
    coordinator._state["playing"] = {
        "kind": "azan", "prayer": "dhuhr", "started": prayer.isoformat(), "automatic": True,
    }
    freezer.move_to(prayer + timedelta(minutes=1))
    await coordinator._recover()
    assert calls == [FRIDAY]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_play_action(hass, freezer):
    freezer.move_to(datetime(2026, 12, 5, 8, tzinfo=UTC))
    calls = _record_media(hass)
    entry = await _setup(hass, OPTIONS)
    for kind in ("jumuah_azan", "jumuah_reminder"):
        await hass.services.async_call(
            "azan", "play", {"prayer": "dhuhr", "kind": kind}, blocking=True,
        )
    assert calls == [FRIDAY, FRIDAY_REMINDER]
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            "azan", "play", {"prayer": "asr", "kind": "jumuah_azan"}, blocking=True,
        )
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(("friday", "expected"), [(FRIDAY, FRIDAY), ("", DHUHR)])
async def test_friday_button(hass, freezer, friday, expected):
    freezer.move_to(datetime(2026, 12, 5, 8, tzinfo=UTC))
    calls = _record_media(hass)
    entry = await _setup(hass, OPTIONS | {"jumuah_azan_source": friday})
    button = er.async_get(hass).async_get_entity_id("button", "azan", f"{entry.entry_id}_test_jumuah")
    assert hass.states.get(button).attributes["friendly_name"].endswith("Test Friday azan")
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    assert calls == [expected]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_options(hass):
    entry = MockConfigEntry(domain="azan", data=LOCATION, options={
        "speakers": OPTIONS["speakers"], "dhuhr_azan_source": DHUHR,
    })
    entry.add_to_hass(hass)
    options = hass.config_entries.options
    with (
        patch("custom_components.azan.config_flow.scan_recordings", new_callable=AsyncMock,
              return_value={"/local/azan/friday.mp3": "friday.mp3"}),
        patch("custom_components.azan.config_flow.ensure_chime", new_callable=AsyncMock) as chime,
    ):
        form = await options.async_init(entry.entry_id)
        form = await options.async_configure(form["flow_id"], {"next_step_id": "jumuah"})
        assert form["step_id"] == "jumuah"
        form = await options.async_configure(form["flow_id"], {
            "jumuah_azan_source": "../friday.mp3", "jumuah_reminder_minutes": 30,
        })
        assert form["errors"] == {"jumuah_azan_source": "invalid_source"}
        chime.assert_not_awaited()
        result = await options.async_configure(form["flow_id"], {
            "jumuah_azan_source": "/local/azan/friday.mp3", "jumuah_reminder_minutes": 30,
        })
    assert result["type"] == FlowResultType.CREATE_ENTRY
    chime.assert_awaited_once()
    assert entry.options == {
        "speakers": OPTIONS["speakers"], "dhuhr_azan_source": DHUHR,
        "jumuah_azan_source": "/local/azan/friday.mp3", "jumuah_reminder_minutes": 30,
        "jumuah_reminder_source": CHIME_SOURCE,
    }
