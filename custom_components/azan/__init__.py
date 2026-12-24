"""Set up the Azan custom integration and its Home Assistant actions."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import voluptuous as vol
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er

from .const import CLIP_KINDS, DOMAIN, JUMUAH_CLIP_KINDS
from .coordinator import AzanConfigEntry, AzanCoordinator
from .prayer_times import PRAYERS
from .recitations import Recitation

_PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.SWITCH, Platform.BUTTON]
_TARGET = vol.All(cv.ensure_list, [cv.entity_id], vol.Length(min=1))
_PLAY_SCHEMA = vol.Schema({
    vol.Required("prayer"): vol.In(PRAYERS),
    vol.Required("kind"): vol.In(CLIP_KINDS),
    vol.Optional("target"): _TARGET,
})
_PLAY_RECITATION_SCHEMA = vol.Schema({
    vol.Optional("recitation_id"): vol.All(str, str.strip, vol.Length(min=1)),
    vol.Optional("name"): vol.All(str, str.strip, vol.Length(min=1)),
    vol.Optional("target"): _TARGET,
})
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


@dataclass
class Runtime:
    """Shared service routing and cache coordination across entries."""

    entries: dict[str, AzanCoordinator] = field(default_factory=dict)
    manifest_lock: asyncio.Lock = field(default_factory=asyncio.Lock)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register actions once for this integration domain."""
    runtime = hass.data[DOMAIN] = Runtime()

    async def play(call: ServiceCall) -> None:
        prayer, kind = call.data["prayer"], call.data["kind"]
        if kind == "ramadan_dua" and prayer not in ("fajr", "maghrib"):
            raise ServiceValidationError("Ramadan duas require Fajr or Maghrib")
        if kind == "suhoor" and prayer != "fajr":
            raise ServiceValidationError("The suhoor reminder requires Fajr")
        if kind in JUMUAH_CLIP_KINDS and prayer != "dhuhr":
            raise ServiceValidationError("Jumu'ah recordings require Dhuhr")
        targets = set(call.data["target"]) if "target" in call.data else None
        coordinators = [
            coordinator for coordinator in runtime.entries.values()
            if any(targets is None or speaker["entity_id"] in targets
                   for speaker in coordinator.speakers)
        ]
        if not coordinators:
            raise ServiceValidationError("No configured Azan speakers match the request")
        await asyncio.gather(*(
            coordinator.async_play(prayer, kind, targets)
            for coordinator in coordinators
        ))

    async def stop(call: ServiceCall) -> None:
        await asyncio.gather(*(
            coordinator.async_stop() for coordinator in runtime.entries.values()
        ))

    async def play_recitation(call: ServiceCall) -> None:
        item_id = call.data.get("recitation_id")
        name = call.data.get("name")
        if bool(item_id) == bool(name):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="recitation_identifier_required",
            )
        targets = set(call.data["target"]) if "target" in call.data else None
        matches: list[tuple[AzanCoordinator, Recitation]] = []
        for coordinator in runtime.entries.values():
            if not any(targets is None or speaker["entity_id"] in targets
                       for speaker in coordinator.speakers):
                continue
            if item_id:
                if item := coordinator.recitations.get(item_id):
                    matches.append((coordinator, item))
            elif name:
                matches.extend((coordinator, item) for item in coordinator.recitations.values()
                               if item.name.casefold() == name.casefold())
        if not matches:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="recitation_not_found",
            )
        if name and len(matches) > 1:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="recitation_name_ambiguous",
            )
        await asyncio.gather(*(
            coordinator.async_play_recitation(item, targets) for coordinator, item in matches
        ))

    hass.services.async_register(DOMAIN, "play", play, schema=_PLAY_SCHEMA)
    hass.services.async_register(DOMAIN, "play_recitation", play_recitation,
                                 schema=_PLAY_RECITATION_SCHEMA)
    hass.services.async_register(DOMAIN, "stop", stop, schema=vol.Schema({}))
    return True


async def async_setup_entry(hass: HomeAssistant, entry: AzanConfigEntry) -> bool:
    """Initialize playback and forward the entry to its entity platforms."""
    runtime: Runtime = hass.data[DOMAIN]
    coordinator = entry.runtime_data = AzanCoordinator(hass, entry, runtime.manifest_lock)
    await coordinator.async_initialize()
    registry = er.async_get(hass)
    prefix = f"{entry.entry_id}_recitation_"
    unique_ids = {f"{prefix}{item_id}" for item_id in coordinator.recitations}
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if (
            entity.platform == DOMAIN and entity.domain in {"switch", "button"}
            and entity.unique_id.startswith(prefix) and entity.unique_id not in unique_ids
        ):
            registry.async_remove(entity.entity_id)
    await hass.config_entries.async_forward_entry_setups(entry, _PLATFORMS)
    runtime.entries[entry.entry_id] = coordinator
    entry.async_on_unload(entry.add_update_listener(_reload_entry))
    coordinator.async_start()
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: AzanConfigEntry) -> bool:
    """Keep the version-one data and options verbatim."""
    if entry.version == 1:
        hass.config_entries.async_update_entry(entry, version=2)
    return entry.version == 2


async def _reload_entry(hass: HomeAssistant, entry: AzanConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: AzanConfigEntry) -> bool:
    """Unload entities and release all timers and playback tasks for this entry."""
    if not await hass.config_entries.async_unload_platforms(entry, _PLATFORMS):
        return False
    runtime: Runtime = hass.data[DOMAIN]
    runtime.entries.pop(entry.entry_id, None)
    await entry.runtime_data.async_close()
    return True
