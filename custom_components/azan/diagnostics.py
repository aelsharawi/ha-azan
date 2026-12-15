"""Expose aggregate Azan status without location, user names or recording URLs."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant

from .const import source_key
from .coordinator import AzanConfigEntry
from .prayer_times import PRAYERS

# HA can append repair issues separately from the integration's own payload.
ISSUE_KEYS_TO_REDACT = {"speakers"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: AzanConfigEntry,
) -> dict[str, Any]:
    """Report only known flags, counts and prayer keys, even for custom settings."""
    loaded = entry.state is ConfigEntryState.LOADED
    result = {"entry_version": entry.version, "loaded": loaded}
    if not loaded:
        return result

    coordinator = entry.runtime_data
    speakers = coordinator.speakers
    echo_count = sum(speaker["type"] == "alexa" for speaker in speakers)
    unavailable = sum(
        (state := hass.states.get(speaker["entity_id"])) is None
        or state.state in {STATE_UNAVAILABLE, STATE_UNKNOWN}
        for speaker in speakers
    )
    return {
        **result,
        "schedule": {
            "uses_ha_time_zone": coordinator.tz.key == hass.config.time_zone,
            "missing_prayer_times": [key for key in PRAYERS if key not in coordinator.today],
            "has_next_prayer": coordinator.next is not None,
            "enabled_prayers": sum(coordinator.enabled.values()),
            "enabled_recitations": sum(coordinator.recitations_enabled.values()),
        },
        "playback": {
            "muted": coordinator.muted,
            "notifications_only": coordinator.notifications_only,
            "azan_recordings": sum(
                bool(coordinator.options.get(source_key(prayer, "azan"))) for prayer in PRAYERS
            ),
            "speaker_count": len(speakers),
            "unavailable_speakers": unavailable,
            "echo_count": echo_count,
            "alexa_media_registered": (
                hass.services.has_service("notify", "alexa_media") if echo_count else None
            ),
        },
    }
