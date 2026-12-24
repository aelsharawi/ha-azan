"""Provide a test button for each prayer and a stop button."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DEFAULT_VOLUME, DOMAIN
from .coordinator import AzanConfigEntry, AzanCoordinator
from .prayer_times import PRAYERS
from .recitations import Recitation
from .setup_support import test_speakers


async def async_setup_entry(
    hass: HomeAssistant, entry: AzanConfigEntry, async_add_entities: AddEntitiesCallback,
) -> None:
    """Create the playback buttons for one config entry."""
    coordinator = entry.runtime_data
    async_add_entities([
        *(PrayerButton(coordinator, prayer) for prayer in PRAYERS),
        FridayTestButton(coordinator),
        PrayerButton(coordinator),
        SpeakerTestButton(coordinator),
        *(RecitationButton(coordinator, item) for item in coordinator.recitations.values()),
    ])


class PrayerButton(ButtonEntity):
    """Manually test a prayer recording or stop the current sequence."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: AzanCoordinator, prayer: str | None = None) -> None:
        self.coordinator = coordinator
        self._attr_device_info = coordinator.device_info
        self.prayer = prayer
        self._attr_translation_key = f"test_{prayer}" if prayer else "stop"
        self._attr_unique_id = f"{coordinator.entry.entry_id}_{self._attr_translation_key}"

    async def async_press(self) -> None:
        """Play the configured azan or stop the current and queued clips."""
        if self.prayer:
            await self.coordinator.async_play(self.prayer, "azan")
        else:
            await self.coordinator.async_stop()


class FridayTestButton(ButtonEntity):
    """Play the azan that Friday Dhuhr will use, on any day."""

    _attr_has_entity_name = True
    _attr_translation_key = "test_jumuah"

    def __init__(self, coordinator: AzanCoordinator) -> None:
        self.coordinator = coordinator
        self._attr_device_info = coordinator.device_info
        self._attr_unique_id = f"{coordinator.entry.entry_id}_{self._attr_translation_key}"

    async def async_press(self) -> None:
        """Play the Friday recording, or the Dhuhr one if none is chosen."""
        await self.coordinator.async_play("dhuhr", "jumuah_azan")


class RecitationButton(ButtonEntity):
    """Play a configured recitation on demand."""

    _attr_has_entity_name = True
    _attr_translation_key = "play_recitation"

    def __init__(self, coordinator: AzanCoordinator, item: Recitation) -> None:
        self.coordinator = coordinator
        self._attr_device_info = coordinator.device_info
        self.item = item
        self._attr_translation_placeholders = {"name": item.name}
        self._attr_unique_id = f"{coordinator.entry.entry_id}_recitation_{item.id}"

    async def async_press(self) -> None:
        """Play the selected recording."""
        await self.coordinator.async_play_recitation(self.item)


class SpeakerTestButton(ButtonEntity):
    """Repeat the short setup test without playing a full prayer recording."""

    _attr_has_entity_name = True
    _attr_translation_key = "speaker_test"

    def __init__(self, coordinator: AzanCoordinator) -> None:
        self.coordinator = coordinator
        self._attr_device_info = coordinator.device_info
        self._attr_unique_id = f"{coordinator.entry.entry_id}_{self._attr_translation_key}"

    async def async_press(self) -> None:
        """Send the test using the current speaker settings."""
        options = self.coordinator.options
        try:
            results = await test_speakers(
                self.hass, self.coordinator.speakers, options.get("external_base_url", ""),
                options.get("dhuhr_volume", DEFAULT_VOLUME),
            ) if self.coordinator.speakers else {}
        except (OSError, RuntimeError) as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="speaker_test_failed",
            ) from err
        problems = [entity_id for entity_id, status in results.items()
                    if status not in {"played", "sent"}]
        if not results or problems:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="speaker_test_failed",
            )
