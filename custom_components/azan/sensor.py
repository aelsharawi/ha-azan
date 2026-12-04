"""Expose today's prayer times and the next astronomical prayer."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import AzanConfigEntry, AzanCoordinator
from .prayer_times import TIME_KEYS


async def async_setup_entry(
    hass: HomeAssistant, entry: AzanConfigEntry, async_add_entities: AddEntitiesCallback,
) -> None:
    """Create six timestamp sensors and the next-prayer sensor."""
    async_add_entities([
        *(PrayerSensor(entry.runtime_data, key) for key in TIME_KEYS),
        PrayerSensor(entry.runtime_data, "next_prayer"),
    ])


class PrayerSensor(SensorEntity):
    """A timestamp published by the coordinator's timetable."""

    _attr_should_poll = False
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: AzanCoordinator, key: str) -> None:
        self.coordinator = coordinator
        self.key = key
        self._attr_translation_key = key
        self._attr_has_entity_name = True
        self._attr_unique_id = f"{coordinator.entry.entry_id}_{key}"

    @property
    def native_value(self) -> datetime | None:
        """Return today's time or the next future prayer time."""
        if self.key == "next_prayer":
            return self.coordinator.next[1] if self.coordinator.next else None
        return self.coordinator.today.get(self.key)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Describe the upcoming prayer without locale-dependent state values."""
        if self.key == "next_prayer" and self.coordinator.next is not None:
            prayer, when = self.coordinator.next
            return {"next_prayer": prayer, "next_time": when.isoformat()}
        return None

    async def async_added_to_hass(self) -> None:
        """Subscribe to timetable updates."""
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(
            self.hass, self.coordinator.signal, self.async_write_ha_state,
        ))
