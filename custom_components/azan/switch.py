"""Provide persistent schedule switches for each prayer and a travel mute."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .coordinator import AzanConfigEntry, AzanCoordinator
from .prayer_times import PRAYERS
from .recitations import Recitation


async def async_setup_entry(
    hass: HomeAssistant, entry: AzanConfigEntry, async_add_entities: AddEntitiesCallback,
) -> None:
    """Create prayer and recitation switches and one entry-wide mute switch."""
    coordinator = entry.runtime_data
    async_add_entities([
        *(PrayerSwitch(coordinator, kind, prayer)
          for prayer in PRAYERS for kind in ("azan", "reminder")),
        PrayerSwitch(coordinator, "mute"),
        *(RecitationSwitch(coordinator, item) for item in coordinator.recitations.values()),
    ])


class PrayerSwitch(SwitchEntity, RestoreEntity):
    """Restore the last setting and update the coordinator's schedule."""

    _attr_should_poll = False
    _attr_has_entity_name = True

    def __init__(self, coordinator: AzanCoordinator, kind: str, prayer: str | None = None) -> None:
        self.coordinator = coordinator
        self._attr_device_info = coordinator.device_info
        self.kind = kind
        self.prayer = prayer
        self._attr_translation_key = f"{prayer}_{kind}" if prayer else kind
        self._attr_unique_id = f"{coordinator.entry.entry_id}_{self._attr_translation_key}"
        self._attr_is_on = kind != "mute"

    def _set(self, enabled: bool) -> None:
        self._attr_is_on = enabled
        if self.prayer is None:
            self.coordinator.muted = enabled
        elif self.kind == "azan":
            self.coordinator.enabled[self.prayer] = enabled
        else:
            self.coordinator.reminders[self.prayer] = enabled
        self.coordinator.async_reschedule()

    async def async_added_to_hass(self) -> None:
        """Read the last state before arming automatic playback."""
        await super().async_added_to_hass()
        if (state := await self.async_get_last_state()) is not None:
            self._set(state.state == STATE_ON)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn this schedule switch on."""
        self._set(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn this schedule switch off."""
        self._set(False)
        self.async_write_ha_state()


class RecitationSwitch(PrayerSwitch):
    """Restore whether a recitation is scheduled."""

    _attr_icon = "mdi:book-open-variant"

    def __init__(self, coordinator: AzanCoordinator, item: Recitation) -> None:
        super().__init__(coordinator, "recitation")
        self.item = item
        self._attr_translation_placeholders = {"name": item.name}
        self._attr_unique_id = f"{coordinator.entry.entry_id}_recitation_{item.id}"

    @callback
    def _set(self, enabled: bool) -> None:
        self._attr_is_on = enabled
        self.coordinator.recitations_enabled[self.item.id] = enabled
        self.coordinator.async_reschedule()
