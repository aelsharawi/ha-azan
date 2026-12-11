"""Expose whether the local civil day is in Ramadan."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import AzanConfigEntry, AzanCoordinator


async def async_setup_entry(
    hass: HomeAssistant, entry: AzanConfigEntry, async_add_entities: AddEntitiesCallback,
) -> None:
    """Create the Ramadan binary sensor."""
    async_add_entities([RamadanSensor(entry.runtime_data)])


class RamadanSensor(BinarySensorEntity):
    """Track Ramadan using the adjusted Hijri date."""

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_translation_key = "ramadan"

    def __init__(self, coordinator: AzanCoordinator) -> None:
        self.coordinator = coordinator
        self._attr_device_info = coordinator.device_info
        self._attr_unique_id = f"{coordinator.entry.entry_id}_ramadan"

    @property
    def is_on(self) -> bool | None:
        """Return whether the location is observing a Ramadan day."""
        day = self.coordinator.hijri_date
        return day.is_ramadan if day else None

    async def async_added_to_hass(self) -> None:
        """Subscribe to calendar updates."""
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(
            self.hass, self.coordinator.signal, self.async_write_ha_state,
        ))
