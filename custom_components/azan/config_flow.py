"""Set up prayer calculations and edit recording and speaker options."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import voluptuous as vol
import yaml
from homeassistant import config_entries, data_entry_flow
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TimeSelector,
)
from homeassistant.helpers.translation import async_get_translations

from .const import (
    CONF_CONFIRMED_ECHO_URL,
    DEFAULT_RECITATION_VOLUME,
    DEFAULT_VOLUME,
    DEFAULT_WAIT_SECONDS,
    DOMAIN,
    JUMUAH_SOURCE_KEYS,
    PRAYER_CLIP_KINDS,
    RAMADAN_SOURCE_KEYS,
    recording_source,
    source_key,
)
from .hijri import MAX_ADJUSTMENT
from .player import valid_external_url, valid_source
from .prayer_times import PRAYERS, TIME_KEYS
from .recitations import PRESETS, Recitation, from_options, to_options
from .schedule import DEFAULT_REMINDER_MINUTES
from .setup_support import (
    CHIME_SOURCE,
    SPEAKER_TYPES,
    ensure_chime,
    scan_recordings,
    speaker_type,
)
from .voice_flow import select as _select
from .voices import load_catalog
from .wizard import SetupWizard
from .wizard import number as _number


def _trigger_field(field: str, trigger: str) -> vol.Optional:
    # Older Home Assistant versions show both fields and validate the chosen trigger on submit.
    if (optional := getattr(data_entry_flow, "Optional", None)) is not None:
        return optional(field, visible={"field": "trigger", "value": trigger})
    return vol.Optional(field)


class AzanConfigFlow(SetupWizard, config_entries.ConfigFlow, domain=DOMAIN):
    """Set up an Azan location and playback."""

    VERSION = 2

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> AzanOptionsFlow:
        """Return the configuration entry's options flow."""
        return AzanOptionsFlow()


class AzanOptionsFlow(SetupWizard, config_entries.OptionsFlow):
    """Configure prayer playback and recitation schedules."""

    def __init__(self) -> None:
        super().__init__()
        self._speaker_ids: list[str] = []
        self._speakers: list[dict[str, Any]] = []
        self._recitations: dict[str, Recitation] = {}
        self._draft: dict[str, Any] = {}

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Choose playback settings or the recitation schedule."""
        self._options = dict(self.config_entry.options)
        self._recitations = {item.id: item for item in from_options(
            self._options.get("recitations", []),
        )}
        return self.async_show_menu(
            step_id="init", menu_options=[
                "speaker_test", "dashboard", "settings", "jumuah", "recitations",
                "rerun_wizard", "more_voices",
            ],
        )

    async def async_step_speaker_test(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Run the same short test against the saved speakers."""
        self._post_install_test = True
        self._location = dict(self.config_entry.data)
        self._options = {**self.config_entry.options, "speakers": self.config_entry.options.get("speakers", [])}
        return await self.async_step_wizard_test()

    async def async_step_dashboard(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Show the service device and a paste-ready card with the actual entity IDs."""
        if user_input is not None:
            return await self.async_step_init()
        entry = self.config_entry
        device = dr.async_get(self.hass).async_get_device(identifiers={(DOMAIN, entry.entry_id)})
        registry = er.async_get(self.hass)
        cards = []
        for domain, key in [
            ("sensor", "next_prayer"), *(("sensor", key) for key in TIME_KEYS),
            ("switch", "mute"), *(("switch", f"{prayer}_azan") for prayer in PRAYERS),
            ("button", "speaker_test"),
        ]:
            entity_id = registry.async_get_entity_id(domain, DOMAIN, f"{entry.entry_id}_{key}")
            if not entity_id or registry.async_get(entity_id).disabled:
                continue
            card = {"type": "tile", "entity": entity_id}
            if domain == "button":
                card["tap_action"] = {
                    "action": "perform-action", "perform_action": "button.press",
                    "target": {"entity_id": entity_id},
                }
            cards.append(card)
        if not device or not cards:
            return self.async_abort(reason="dashboard_not_ready")
        return self.async_show_form(
            step_id="dashboard",
            data_schema=vol.Schema({}),
            description_placeholders={
                "device_url": f"/config/devices/device/{device.id}",
                "card_yaml": yaml.safe_dump({"type": "vertical-stack", "cards": cards}, sort_keys=False),
            },
        )

    async def async_step_rerun_wizard(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Rerun the setup wizard using the saved entry as the starting point."""
        self._existing_entry = self.config_entry
        self._location = dict(self.config_entry.data)
        return await self.async_step_wizard_location()

    async def async_step_more_voices(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Open the licensed selection and download flow for an existing entry."""
        self._voice_library = True
        self._catalog = await self.hass.async_add_executor_job(load_catalog)
        if self._catalog:
            return await self.async_step_voice_choices()
        return await self.async_step_voices()

    async def async_step_settings(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Start the existing settings flow with the prayer recordings."""
        return await self.async_step_audio()

    async def async_step_jumuah(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Choose the Friday azan and an earlier reminder for Jumu'ah."""
        keys = JUMUAH_SOURCE_KEYS.values()
        errors: dict[str, str] = {}
        if user_input is not None:
            provided = {key: str(user_input.get(key) or "").strip() for key in keys}
            errors = {key: "invalid_source" for key, value in provided.items()
                      if value and not valid_source(value)}
            options = {
                **self._options, **provided,
                "jumuah_reminder_minutes": int(user_input["jumuah_reminder_minutes"]),
            }
            if (
                not errors and options["jumuah_reminder_minutes"] and options.get("speakers")
                and not recording_source(options, "dhuhr", "jumuah_reminder")
            ):
                try:
                    await ensure_chime(self.hass)
                    options["jumuah_reminder_source"] = CHIME_SOURCE
                except OSError:
                    errors["base"] = "chime_write_failed"
            if not errors:
                return self.async_create_entry(title="", data=options)
        recordings = SelectSelector(SelectSelectorConfig(
            options=[{"value": source, "label": label}
                     for source, label in (await scan_recordings(self.hass)).items()],
            custom_value=True, mode="dropdown",
        ))
        schema = vol.Schema({
            vol.Optional("jumuah_azan_source"): recordings,
            vol.Required("jumuah_reminder_minutes", default=0): _number(0, 180),
            vol.Optional("jumuah_reminder_source"): recordings,
        })
        return self.async_show_form(
            step_id="jumuah",
            data_schema=self.add_suggested_values_to_schema(
                schema, self._options if user_input is None else user_input,
            ),
            errors=errors,
        )

    async def async_step_recitations(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Choose how to change the recitation schedule."""
        menu = ["add_preset", "add_custom"]
        if self._recitations:
            menu.extend(("edit", "remove"))
        return self.async_show_menu(step_id="recitations", menu_options=[*menu, "done"])

    async def async_step_add_preset(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Fill a new schedule from one of the built-in presets."""
        if user_input is not None:
            key = user_input["preset"]
            labels = await async_get_translations(self.hass, self.hass.config.language,
                                                  "selector", {DOMAIN})
            self._draft = {"id": uuid4().hex, **PRESETS[key]}
            self._draft["name"] = labels.get(
                f"component.{DOMAIN}.selector.recitation_preset.options.{key}", self._draft["name"],
            )
            self._draft["weekdays"] = [str(day) for day in self._draft.get("weekdays", ())]
            return await self.async_step_recitation_form()
        return self.async_show_form(step_id="add_preset", data_schema=vol.Schema({
            vol.Required("preset"): _select(list(PRESETS), translation_key="recitation_preset"),
        }), last_step=False)

    async def async_step_add_custom(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Start a blank recitation schedule."""
        self._draft = {"id": uuid4().hex}
        return await self.async_step_recitation_form()

    def _recitation_choices(self) -> list[dict[str, str]]:
        return [{"value": item.id, "label": item.name} for item in self._recitations.values()]

    async def async_step_edit(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Select a schedule to edit without changing its identifier."""
        if user_input is not None:
            item = self._recitations[user_input["recitation_id"]]
            self._draft = to_options([item])[0]
            self._draft["weekdays"] = [str(day) for day in item.weekdays]
            return await self.async_step_recitation_form()
        return self.async_show_form(step_id="edit", data_schema=vol.Schema({
            vol.Required("recitation_id"): _select(self._recitation_choices()),
        }), last_step=False)

    async def async_step_remove(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Remove the selected schedules from the draft."""
        if user_input is not None:
            for item_id in user_input["recitation_ids"]:
                self._recitations.pop(item_id, None)
            return await self.async_step_recitations()
        return self.async_show_form(step_id="remove", data_schema=vol.Schema({
            vol.Required("recitation_ids"): _select(self._recitation_choices(), multiple=True),
        }), last_step=False)

    async def async_step_done(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Save the whole schedule and reload the entry."""
        self._options["recitations"] = to_options(self._recitations.values())
        return self.async_create_entry(title="", data=self._options)

    async def async_step_recitation_form(
        self, user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Validate a recording and its trigger, then update the draft schedule."""
        errors: dict[str, str] = {}
        if user_input is not None:
            name = user_input.get("name", "").strip()
            source = user_input.get("source", "").strip()
            trigger = user_input.get("trigger", self._draft.get("trigger", "time"))
            when = user_input.get("time") if trigger == "time" else None
            prayer = user_input.get("prayer") if trigger == "prayer" else None
            if not name:
                errors["name"] = "name_required"
            if not source or not valid_source(source):
                errors["source"] = "invalid_source"
            if trigger == "time" and not when:
                errors["time"] = "time_required"
            if trigger == "prayer" and prayer not in TIME_KEYS:
                errors["prayer"] = "prayer_required"
            if not errors:
                item = Recitation(
                    id=self._draft["id"], name=name, source=source, trigger=trigger,
                    time=cv.time(when) if when else None, prayer=prayer,
                    offset_minutes=int(user_input.get("offset_minutes", 0)) if prayer else 0,
                    weekdays=tuple(sorted({int(day) for day in user_input.get("weekdays", [])})),
                    ramadan_only=user_input.get("ramadan_only", False), volume=user_input.get("volume"),
                )
                self._recitations[item.id] = item
                return await self.async_step_recitations()
        suggested = self._draft if user_input is None else user_input
        schema = vol.Schema({
            vol.Optional("name"): TextSelector(),
            vol.Optional("source"): TextSelector(),
            vol.Required("trigger", default=suggested.get("trigger", "time")):
                _select(["time", "prayer"], translation_key="recitation_trigger"),
            _trigger_field("time", "time"): TimeSelector(),
            _trigger_field("prayer", "prayer"):
                _select(list(TIME_KEYS), translation_key="recitation_prayer"),
            _trigger_field("offset_minutes", "prayer"): _number(-180, 180),
            vol.Optional("weekdays"):
                _select([str(day) for day in range(7)], multiple=True, translation_key="weekdays"),
            vol.Optional("ramadan_only", default=False): BooleanSelector(),
            vol.Optional("volume"): _number(0.05, 1, 0.01),
        })
        return self.async_show_form(
            step_id="recitation_form", data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors, last_step=False,
        )

    async def async_step_audio(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Collect optional recordings for each prayer and clip kind."""
        keys = [source_key(prayer, kind) for prayer in PRAYERS for kind in PRAYER_CLIP_KINDS]
        errors: dict[str, str] = {}
        if user_input is not None:
            provided = {key: str(user_input.get(key, "")).strip() for key in keys}
            errors = {key: "invalid_source" for key, value in provided.items()
                      if value and not valid_source(value)}
            if not errors:
                self._options.update(provided)
                return await self.async_step_speakers()
        schema = vol.Schema({vol.Optional(key): TextSelector() for key in keys})
        return self.async_show_form(
            step_id="audio",
            data_schema=self.add_suggested_values_to_schema(schema, user_input or self._options),
            errors=errors,
        )

    async def async_step_speakers(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Select media players and collect shared playback settings."""
        errors: dict[str, str] = {}
        if user_input is not None:
            external = user_input.get("external_base_url", "").strip()
            notify = user_input.get("notify_service", "").strip()
            if external and not valid_external_url(external):
                errors["external_base_url"] = "invalid_external_url"
            domain, _, service = notify.partition(".")
            valid_service = service and service.isascii() and service.replace("_", "a").isalnum()
            if notify and (domain != "notify" or not valid_service or service != service.lower()):
                errors["notify_service"] = "invalid_notify_service"
            if not errors:
                if self._options.get(CONF_CONFIRMED_ECHO_URL) != external.rstrip("/"):
                    self._options.pop(CONF_CONFIRMED_ECHO_URL, None)
                self._options.update(
                    external_base_url=external, notify_service=notify,
                    wait_for_speaker_seconds=int(user_input["wait_for_speaker_seconds"]),
                    restore_volume=user_input["restore_volume"],
                )
                self._speaker_ids = list(dict.fromkeys(user_input.get("speaker_entities", [])))
                self._speakers = []
                return await self.async_step_speaker()
        schema = vol.Schema({
            vol.Optional("speaker_entities"): EntitySelector(
                EntitySelectorConfig(filter={"domain": "media_player"}, multiple=True),
            ),
            vol.Required("wait_for_speaker_seconds", default=DEFAULT_WAIT_SECONDS):
                _number(0, 3600),
            vol.Required("restore_volume", default=True): BooleanSelector(),
            vol.Optional("notify_service"): TextSelector(),
            vol.Optional("external_base_url"): TextSelector(),
        })
        suggested = user_input if user_input is not None else {
            **self._options,
            "speaker_entities": [
                speaker["entity_id"] for speaker in self._options.get("speakers", [])
            ],
        }
        return self.async_show_form(
            step_id="speakers", data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
        )

    async def async_step_speaker(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Choose playback transport and optional volume for each selected speaker."""
        if user_input is not None:
            entity_id = self._speaker_ids[len(self._speakers)]
            self._speakers.append({"entity_id": entity_id, **user_input})
        if len(self._speakers) == len(self._speaker_ids):
            self._options["speakers"] = self._speakers
            if "notifications_only" in self._options:
                self._options["notifications_only"] = not self._speakers
            return await self.async_step_timing()

        entity_id = self._speaker_ids[len(self._speakers)]
        existing = next(
            (speaker for speaker in self._options.get("speakers", [])
             if speaker["entity_id"] == entity_id), {},
        )
        entity = er.async_get(self.hass).async_get(entity_id)
        default_type = existing.get("type", speaker_type(entity.platform if entity else None))
        schema = vol.Schema({
            vol.Required("type", default=default_type):
                _select(list(SPEAKER_TYPES), translation_key="speaker_type"),
            vol.Optional("volume_override"): _number(0.05, 1, 0.01),
        })
        return self.async_show_form(
            step_id="speaker",
            data_schema=self.add_suggested_values_to_schema(schema, existing),
            description_placeholders={"entity": entity_id},
        )

    async def async_step_timing(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Collect offsets, reminder lead times, and default volumes."""
        if user_input is not None:
            self._options.update({
                key: float(value) if key.endswith("_volume") else int(value)
                for key, value in user_input.items()
            })
            return await self.async_step_ramadan()
        fields = {
            vol.Required("recitation_volume", default=DEFAULT_RECITATION_VOLUME):
                _number(0.05, 1, 0.01),
        }
        for prayer in PRAYERS:
            fields.update({
                vol.Required(f"{prayer}_offset", default=0): _number(-30, 30),
                vol.Required(f"{prayer}_reminder_minutes", default=DEFAULT_REMINDER_MINUTES):
                    _number(0, 180),
                vol.Required(f"{prayer}_volume", default=DEFAULT_VOLUME): _number(0.05, 1, 0.01),
            })
        return self.async_show_form(
            step_id="timing", data_schema=self.add_suggested_values_to_schema(
                vol.Schema(fields), self._options,
            ),
        )

    async def async_step_ramadan(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Collect the Hijri adjustment and optional Ramadan recordings."""
        keys = RAMADAN_SOURCE_KEYS.values()
        errors: dict[str, str] = {}
        if user_input is not None:
            provided = {key: str(user_input.get(key, "")).strip() for key in keys}
            errors = {key: "invalid_source" for key, value in provided.items()
                      if value and not valid_source(value)}
            if not errors:
                self._options.update(
                    provided,
                    ramadan_enabled=user_input.get("ramadan_enabled", True),
                    hijri_adjustment=int(user_input.get("hijri_adjustment", 0)),
                    ramadan_suhoor_reminder_minutes=int(user_input.get(
                        "ramadan_suhoor_reminder_minutes", 0,
                    )),
                )
                return self.async_create_entry(title="", data=self._options)
        schema = vol.Schema({
            vol.Optional("ramadan_enabled", default=True): BooleanSelector(),
            vol.Optional("hijri_adjustment", default=0): _number(-MAX_ADJUSTMENT, MAX_ADJUSTMENT),
            **{vol.Optional(key): TextSelector() for key in keys},
            vol.Optional("ramadan_suhoor_reminder_minutes", default=0): _number(0, 120),
        })
        return self.async_show_form(
            step_id="ramadan",
            data_schema=self.add_suggested_values_to_schema(schema, user_input or self._options),
            errors=errors,
        )
