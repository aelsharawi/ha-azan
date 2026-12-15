"""Exercise HA's diagnostics download with synthetic private configuration."""

from __future__ import annotations

import json

from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.azan.diagnostics import async_get_config_entry_diagnostics


async def test_diagnostics_without_runtime(hass):
    entry = MockConfigEntry(domain="azan", version=2)
    assert await async_get_config_entry_diagnostics(hass, entry) == {
        "entry_version": 2, "loaded": False,
    }


async def test_diagnostics_download_omits_private_settings(hass, hass_client):
    await hass.config.async_set_time_zone("UTC")
    assert await async_setup_component(hass, "diagnostics", {})
    entry = MockConfigEntry(
        domain="azan", version=2, title="private_marker", unique_id="private_marker_id",
        data={
            "name": "private_marker", "latitude": 30.0444, "longitude": 31.2357,
            "time_zone": "Africa/Cairo", "method": "egypt", "school": "shafi", "high_lat": "none",
        },
        options={
            "speakers": [{"entity_id": "media_player.private_marker", "type": "generic"}],
            "fajr_azan_source": "https://example.test/audio?token=private_marker",
            "external_base_url": "https://private-marker.example.test",
            "notify_service": "notify.private_marker",
            "recitations": [{
                "id": "private_marker", "name": "private_marker", "trigger": "time",
                "time": "09:00:00", "source": "/local/private_marker.mp3",
            }],
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    client = await hass_client()
    response = await client.get(f"/api/diagnostics/config_entry/{entry.entry_id}")
    assert response.status == 200
    payload = await response.json()
    assert payload["data"] == {
        "entry_version": 2,
        "loaded": True,
        "schedule": {
            "uses_ha_time_zone": False, "missing_prayer_times": [], "has_next_prayer": True,
            "enabled_prayers": 5, "enabled_recitations": 1,
        },
        "playback": {
            "muted": False, "notifications_only": False, "azan_recordings": 1,
            "speaker_count": 1, "unavailable_speakers": 1, "echo_count": 0,
            "alexa_media_registered": None,
        },
    }
    exported = json.dumps(payload)
    for private in ("private_marker", "private-marker", "30.0444", "31.2357", "Africa/Cairo"):
        assert private not in exported
    assert await hass.config_entries.async_unload(entry.entry_id)
