"""Expose prayer times and the local Hijri date."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import AzanConfigEntry, AzanCoordinator
from .prayer_times import TIME_KEYS
from .voices import voice_attributions


async def async_setup_entry(
    hass: HomeAssistant, entry: AzanConfigEntry, async_add_entities: AddEntitiesCallback,
) -> None:
    """Create timestamp sensors and the Hijri date sensor."""
    async_add_entities([
        *(PrayerSensor(entry.runtime_data, key) for key in TIME_KEYS),
        PrayerSensor(entry.runtime_data, "next_prayer"),
        PrayerSensor(entry.runtime_data, "next_recitation"),
        HijriDateSensor(entry.runtime_data),
    ])


class PrayerSensor(SensorEntity):
    """A timestamp published by the coordinator's timetable."""

    _attr_should_poll = False
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: AzanCoordinator, key: str) -> None:
        self.coordinator = coordinator
        self._attr_device_info = coordinator.device_info
        self.key = key
        self._attr_translation_key = key
        self._attr_has_entity_name = True
        self._attr_unique_id = f"{coordinator.entry.entry_id}_{key}"

    @property
    def native_value(self) -> datetime | None:
        """Return today's time, the next prayer, or the next recitation."""
        if self.key == "next_recitation":
            event = self.coordinator.next_recitation
            return event.when if event else None
        if self.key == "next_prayer":
            return self.coordinator.next[1] if self.coordinator.next else None
        return self.coordinator.today.get(self.key)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Describe the upcoming prayer without locale-dependent state values."""
        if self.key == "next_recitation" and (event := self.coordinator.next_recitation):
            return {"name": event.item.name, "recitation_id": event.item.id}
        if self.key == "next_prayer" and self.coordinator.next is not None:
            prayer, when = self.coordinator.next
            attributes = {"next_prayer": prayer, "next_time": when.isoformat()}
            if credits := voice_attributions(self.coordinator.options):
                attributes["voice_attributions"] = credits
            return attributes
        return None

    async def async_added_to_hass(self) -> None:
        """Subscribe to timetable updates."""
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(
            self.hass, self.coordinator.signal, self.async_write_ha_state,
        ))


class HijriDateSensor(SensorEntity):
    """The Hijri date of the location's current civil day."""

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_translation_key = "hijri_date"

    def __init__(self, coordinator: AzanCoordinator) -> None:
        self.coordinator = coordinator
        self._attr_device_info = coordinator.device_info
        self._attr_unique_id = f"{coordinator.entry.entry_id}_hijri_date"

    @property
    def native_value(self) -> str | None:
        """Return the Hijri date as YYYY-MM-DD."""
        day = self.coordinator.hijri_date
        return day.isoformat() if day else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Expose the calendar fields and applied adjustment."""
        day = self.coordinator.hijri_date
        if day is None:
            return None
        return {
            "year": day.year, "month": day.month, "day": day.day,
            "month_name_en": day.month_name_en, "month_name_ar": day.month_name_ar,
            "adjustment": self.coordinator.hijri_adjustment,
        }

    async def async_added_to_hass(self) -> None:
        """Subscribe to calendar updates."""
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(
            self.hass, self.coordinator.signal, self.async_write_ha_state,
        ))
