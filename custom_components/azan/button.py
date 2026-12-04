"""Provide a test button for each prayer and a stop button."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import AzanConfigEntry, AzanCoordinator
from .prayer_times import PRAYERS
from .recitations import Recitation


async def async_setup_entry(
    hass: HomeAssistant, entry: AzanConfigEntry, async_add_entities: AddEntitiesCallback,
) -> None:
    """Create the playback buttons for one config entry."""
    coordinator = entry.runtime_data
    async_add_entities([
        *(PrayerButton(coordinator, prayer) for prayer in PRAYERS),
        PrayerButton(coordinator),
        *(RecitationButton(coordinator, item) for item in coordinator.recitations.values()),
    ])


class PrayerButton(ButtonEntity):
    """Manually test a prayer recording or stop the current sequence."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: AzanCoordinator, prayer: str | None = None) -> None:
        self.coordinator = coordinator
        self.prayer = prayer
        self._attr_translation_key = f"test_{prayer}" if prayer else "stop"
        self._attr_unique_id = f"{coordinator.entry.entry_id}_{self._attr_translation_key}"

    async def async_press(self) -> None:
        """Play the configured azan or stop the current and queued clips."""
        if self.prayer:
            await self.coordinator.async_play(self.prayer, "azan")
        else:
            await self.coordinator.async_stop()


class RecitationButton(ButtonEntity):
    """Play a configured recitation on demand."""

    _attr_has_entity_name = True
    _attr_translation_key = "play_recitation"

    def __init__(self, coordinator: AzanCoordinator, item: Recitation) -> None:
        self.coordinator = coordinator
        self.item = item
        self._attr_translation_placeholders = {"name": item.name}
        self._attr_unique_id = f"{coordinator.entry.entry_id}_recitation_{item.id}"

    async def async_press(self) -> None:
        """Play the selected recording."""
        await self.coordinator.async_play_recitation(self.item)
