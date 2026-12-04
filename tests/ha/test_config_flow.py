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


async def test_user_setup_and_duplicate(hass):
    flow = await hass.config_entries.flow.async_init(
        "azan", context={"source": config_entries.SOURCE_USER},
    )
    assert flow["step_id"] == "user"
    with patch(
        "custom_components.azan.async_setup_entry", new_callable=AsyncMock, return_value=True,
    ):
        result = await hass.config_entries.flow.async_configure(flow["flow_id"], LOCATION)
        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert result["result"].unique_id == "30.044_31.236"

    second = await hass.config_entries.flow.async_init(
        "azan", context={"source": config_entries.SOURCE_USER},
    )
    result = await hass.config_entries.flow.async_configure(second["flow_id"], LOCATION)
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_custom_angles_and_invalid_zone(hass):
    flow = await hass.config_entries.flow.async_init(
        "azan", context={"source": config_entries.SOURCE_USER},
    )
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {**LOCATION, "time_zone": "Etc/NoSuchZone"},
    )
    assert result["errors"] == {"time_zone": "invalid_time_zone"}
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {**LOCATION, "method": "custom"},
    )
    assert result["step_id"] == "custom"
    with patch(
        "custom_components.azan.async_setup_entry", new_callable=AsyncMock, return_value=True,
    ):
        result = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"fajr_angle": 19.2, "isha_angle": 17.5},
        )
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
    assert {key: entry.options[key] for key in ramadan} == ramadan
