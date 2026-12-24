"""Exercise location setup, duplicate handling, and speaker options."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

LOCATION = {
    "name": "Cairo", "latitude": 30.0444, "longitude": 31.2357, "time_zone": "Africa/Cairo",
    "method": "egypt", "school": "shafi", "high_lat": "none",
}


async def _start(hass):
    await hass.config.async_update(
        latitude=LOCATION["latitude"], longitude=LOCATION["longitude"],
        time_zone=LOCATION["time_zone"], country="EG",
    )
    return await hass.config_entries.flow.async_init(
        "azan", context={"source": config_entries.SOURCE_USER},
    )


async def test_user_setup_and_duplicate(hass):
    flow = await _start(hass)
    assert flow["step_id"] == "user"
    assert flow["description_placeholders"]["fajr"] != "—"
    with patch(
        "custom_components.azan.async_setup_entry", new_callable=AsyncMock, return_value=True,
    ):
        for step in ("wizard_no_speakers", "voices", "wizard_extras", "wizard_test"):
            result = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
            assert result["step_id"] == step
        result = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert result["result"].unique_id == "30.044_31.236"
        assert result["result"].options["notifications_only"]

    second = await _start(hass)
    result = await hass.config_entries.flow.async_configure(second["flow_id"], {})
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "location_advanced"
    assert result["errors"] == {"base": "location_in_use"}


async def test_custom_angles_and_invalid_zone(hass):
    flow = await _start(hass)
    flow_id = flow["flow_id"]
    result = await hass.config_entries.flow.async_configure(flow_id, {"advanced": True})
    assert result["step_id"] == "location_advanced"
    result = await hass.config_entries.flow.async_configure(
        flow_id, {**LOCATION, "time_zone": "Etc/NoSuchZone"},
    )
    assert result["errors"] == {"time_zone": "invalid_time_zone"}
    result = await hass.config_entries.flow.async_configure(flow_id, {**LOCATION, "method": "custom"})
    assert result["step_id"] == "custom"
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"fajr_angle": 19.2, "isha_angle": 17.5},
    )
    assert result["step_id"] == "wizard_location"
    assert result["description_placeholders"]["fajr"] != "—"
    with patch(
        "custom_components.azan.async_setup_entry", new_callable=AsyncMock, return_value=True,
    ):
        for _ in range(5):
            result = await hass.config_entries.flow.async_configure(flow_id, {})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"]["fajr_angle"] == 19.2


async def test_options_detect_alexa(hass):
    entry = MockConfigEntry(domain="azan", title="Cairo", data=LOCATION)
    entry.add_to_hass(hass)
    echo = er.async_get(hass).async_get_or_create(
        "media_player", "alexa_media", "echo-1", suggested_object_id="echo",
    )
    options = hass.config_entries.options
    form = await options.async_init(entry.entry_id)
    assert form["type"] == FlowResultType.MENU
    assert form["menu_options"] == [
        "speaker_test", "dashboard", "settings", "jumuah", "recitations",
        "rerun_wizard", "more_voices",
    ]
    form = await options.async_configure(form["flow_id"], {"next_step_id": "settings"})
    assert form["step_id"] == "audio"
    form = await options.async_configure(form["flow_id"], {"fajr_azan_source": "/local/fajr.mp3"})
    assert form["step_id"] == "speakers"
    form = await options.async_configure(form["flow_id"], {"speaker_entities": [echo.entity_id]})
    assert form["step_id"] == "speaker"
    form = await options.async_configure(form["flow_id"], {"volume_override": 0.4})
    assert form["step_id"] == "timing"
    form = await options.async_configure(form["flow_id"], {"fajr_reminder_minutes": 0})
    assert form["step_id"] == "ramadan"
    form = await options.async_configure(form["flow_id"], {"ramadan_iftar_source": "../iftar.mp3"})
    assert form["errors"] == {"ramadan_iftar_source": "invalid_source"}
    ramadan = {
        "ramadan_enabled": False,
        "hijri_adjustment": -1,
        "ramadan_suhoor_source": "/local/suhoor-dua.mp3",
        "ramadan_iftar_source": "https://recording.example.test/iftar.mp3",
        "ramadan_suhoor_reminder_minutes": 30,
        "ramadan_suhoor_reminder_source": "suhoor-reminder.mp3",
    }
    result = await options.async_configure(form["flow_id"], ramadan)
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"]["speakers"] == [
        {"entity_id": echo.entity_id, "type": "alexa", "volume_override": 0.4},
    ]
    assert result["data"]["fajr_azan_source"] == "/local/fajr.mp3"
    assert result["data"]["fajr_reminder_minutes"] == 0
    assert result["data"]["recitation_volume"] == 0.4
    assert {key: entry.options[key] for key in ramadan} == ramadan


async def test_recitation_options(hass):
    entry = MockConfigEntry(domain="azan", title="Cairo", data=LOCATION)
    entry.add_to_hass(hass)
    options = hass.config_entries.options
    flow = await options.async_init(entry.entry_id)
    flow_id = flow["flow_id"]
    menu = await options.async_configure(flow_id, {"next_step_id": "recitations"})
    assert menu["type"] == FlowResultType.MENU
    assert menu["step_id"] == "recitations"
    await options.async_configure(flow_id, {"next_step_id": "add_preset"})
    form = await options.async_configure(flow_id, {"preset": "kahf"})
    assert form["step_id"] == "recitation_form"
    suggested = {str(key): key.description["suggested_value"]
                 for key in form["data_schema"].schema if key.description}
    assert suggested["name"] == "Surat Al-Kahf"
    assert suggested["time"] == "10:00:00"
    assert suggested["weekdays"] == ["4"]
    preset = {"name": "Surat Al-Kahf", "trigger": "time", "time": "10:00:00", "weekdays": ["4"]}
    form = await options.async_configure(flow_id, preset)
    assert form["errors"] == {"source": "invalid_source"}
    await options.async_configure(flow_id, {
        **preset, "source": "https://recording.example.test/kahf.mp3",
    })

    await options.async_configure(flow_id, {"next_step_id": "add_custom"})
    custom = {"name": "Morning Quran", "source": "/local/quran.mp3", "trigger": "prayer"}
    form = await options.async_configure(flow_id, custom)
    assert form["errors"] == {"prayer": "prayer_required"}
    await options.async_configure(flow_id, {
        **custom, "prayer": "sunrise", "offset_minutes": -15, "ramadan_only": True, "volume": 0.3,
    })
    result = await options.async_configure(flow_id, {"next_step_id": "done"})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    kahf, morning = entry.options["recitations"]
    assert kahf["time"] == "10:00:00" and kahf["weekdays"] == [4]
    assert morning["prayer"] == "sunrise" and morning["offset_minutes"] == -15
    assert morning["ramadan_only"] and morning["volume"] == 0.3

    flow = await options.async_init(entry.entry_id)
    flow_id = flow["flow_id"]
    await options.async_configure(flow_id, {"next_step_id": "recitations"})
    await options.async_configure(flow_id, {"next_step_id": "edit"})
    await options.async_configure(flow_id, {"recitation_id": morning["id"]})
    timed = {**custom, "name": "Morning adhkar", "trigger": "time"}
    form = await options.async_configure(flow_id, timed)
    assert form["errors"] == {"time": "time_required"}
    await options.async_configure(flow_id, {**timed, "time": "06:30:00"})
    await options.async_configure(flow_id, {"next_step_id": "remove"})
    await options.async_configure(flow_id, {"recitation_ids": [kahf["id"]]})
    result = await options.async_configure(flow_id, {"next_step_id": "done"})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    [remaining] = entry.options["recitations"]
    assert remaining["id"] == morning["id"]
    assert remaining["name"] == "Morning adhkar" and remaining["time"] == "06:30:00"
    assert "prayer" not in remaining
