"""Guide first-time setup and let an existing entry rerun the same steps."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from shutil import which
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    TextSelector,
)
from homeassistant.util import dt as dt_util

from . import hijri
from .audio import Part
from .const import CONF_CONFIRMED_ECHO_URL, DEFAULT_NAME, DEFAULT_VOLUME, DOMAIN, source_key
from .player import prayer_echo_sources, prepare_audio, stage_echo_audio
from .prayer_times import HIGH_LAT_RULES, METHODS, PRAYERS, Method, compute_times
from .schedule import DEFAULT_REMINDER_MINUTES
from .setup_support import (
    CHIME_SOURCE,
    SPEAKER_TYPES,
    calculation_defaults,
    detect_speakers,
    echo_url_candidates,
    ensure_chime,
    is_public_https,
    probe_echo_url,
    test_speakers,
)
from .voice_flow import VoiceFlow, select

_LOGGER = logging.getLogger(__name__)


def number(low: float, high: float, step: float | str = 1) -> NumberSelector:
    """Build a number field with the given bounds."""
    return NumberSelector(NumberSelectorConfig(min=low, max=high, step=step, mode="box"))


def location_id(location: dict[str, Any]) -> str:
    """Preserve the location identity used by version-one entries."""
    return f"{location['latitude']:.3f}_{location['longitude']:.3f}"


SETUP_VIDEO_URL = "https://github.com/aelsharawi/ha-azan#setup-video"


class SetupWizard(VoiceFlow):
    """Collect a complete timetable, speakers and audio setup."""

    def __init__(self) -> None:
        super().__init__()
        self._location: dict[str, Any] = {}
        self._existing_entry: ConfigEntry | None = None
        self._speakers_undetected = False
        self._echo_task: asyncio.Task[tuple[str, str]] | None = None
        self._echo_url = ""
        self._echo_error = "echo_unreachable"
        self._echo_override = ""
        self._echo_suggested_url = ""
        self._conversion_task: asyncio.Task[dict[tuple[str, float], list[Part]]] | None = None
        self._echo_parts: dict[tuple[str, float], list[Part]] = {}
        self._test_task: asyncio.Task[dict[str, bool]] | None = None
        self._test_result: dict[str, bool] = {}
        self._test_prayer = "dhuhr"

    def _home_location(self) -> dict[str, Any]:
        home = self.hass.config
        return {
            "name": DEFAULT_NAME,
            "latitude": home.latitude, "longitude": home.longitude, "time_zone": home.time_zone,
            **calculation_defaults(home.country, home.latitude),
        }

    async def _timetable(self, location: dict[str, Any]) -> dict[str, str]:
        tz = await self.hass.async_add_executor_job(ZoneInfo, location["time_zone"])
        day = dt_util.utcnow().astimezone(tz).date()
        ramadan = False
        with suppress(ValueError):
            ramadan = hijri.is_ramadan(day, self._options.get("hijri_adjustment", 0))
        method = location["method"]
        if method == "custom":
            convention = Method("Custom", location.get("fajr_angle", 18),
                                location.get("isha_angle", 17), None)
        else:
            convention = METHODS[method]
        times = compute_times(
            day, location["latitude"], location["longitude"], tz, convention,
            school=location["school"], high_lat=location["high_lat"], ramadan=ramadan,
            offsets={prayer: int(self._options.get(f"{prayer}_offset", 0)) for prayer in PRAYERS},
        )
        school = (await self._selector_options("school", (location["school"],)))[location["school"]]
        return {
            **{prayer: times[prayer].strftime("%H:%M") if prayer in times else "—"
               for prayer in PRAYERS},
            "latitude": f"{location['latitude']:.3f}", "longitude": f"{location['longitude']:.3f}",
            "time_zone": location["time_zone"], "method": convention.name, "school": school["label"],
            "country": self.hass.config.country or "—", "date": day.isoformat(),
            "video_url": SETUP_VIDEO_URL,
        }

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Start the installation with Home Assistant's location and today's prayer times."""
        if not self._location:
            self._location = self._home_location()
        return await self._location_summary("user", user_input)

    async def async_step_wizard_location(
        self, user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Review the saved or edited settings before continuing."""
        return await self._location_summary("wizard_location", user_input)

    async def _location_summary(self, step: str, user_input: dict[str, Any] | None) -> FlowResult:
        if user_input is not None:
            if user_input["advanced"]:
                return await self.async_step_location_advanced()
            return await self._location_confirmed()
        return self.async_show_form(
            step_id=step, data_schema=vol.Schema({
                vol.Required("advanced", default=False): BooleanSelector(),
            }),
            description_placeholders=await self._timetable(self._location),
        )

    async def async_step_location_advanced(
        self, user_input: dict[str, Any] | None = None, *, location_error: str | None = None,
    ) -> FlowResult:
        """Edit home location details and optionally provide custom angles."""
        current = self._location
        errors = {"base": location_error} if location_error else {}
        if user_input is not None:
            changed = {**current, **user_input}
            # Selector values are translation keys, which may not contain spaces; storage keeps the rule names.
            changed["high_lat"] = changed["high_lat"].replace("_", " ")
            changed["time_zone"] = changed["time_zone"].strip()
            changed["name"] = changed["name"].strip() or DEFAULT_NAME
            try:
                await self.hass.async_add_executor_job(ZoneInfo, changed["time_zone"])
            except (ValueError, ZoneInfoNotFoundError):
                errors["time_zone"] = "invalid_time_zone"
            if not errors:
                self._location = changed
                if changed["method"] == "custom":
                    return await self.async_step_custom()
                return await self.async_step_wizard_location()
        return self.async_show_form(
            step_id="location_advanced",
            data_schema=self.add_suggested_values_to_schema(vol.Schema({
                vol.Required("name", default=current["name"]): TextSelector(),
                vol.Required("latitude", default=current["latitude"]): number(-90, 90, "any"),
                vol.Required("longitude", default=current["longitude"]): number(-180, 180, "any"),
                vol.Required("time_zone", default=current["time_zone"]): TextSelector(),
                vol.Required("method", default=current["method"]): select(
                    [{"value": key, "label": method.name} for key, method in METHODS.items()],
                ),
                vol.Required("school", default=current["school"]): select(
                    ["shafi", "hanafi"], translation_key="school",
                ),
                vol.Required("high_lat", default=current["high_lat"].replace(" ", "_")): select(
                    [rule.replace(" ", "_") for rule in HIGH_LAT_RULES], translation_key="high_lat",
                ),
            }), user_input),
            errors=errors,
        )

    async def async_step_custom(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Collect Fajr and Isha angles for a custom method."""
        if user_input is not None:
            self._location.update(user_input)
            return await self.async_step_wizard_location()
        return self.async_show_form(step_id="custom", data_schema=vol.Schema({
            vol.Required("fajr_angle", default=self._location.get("fajr_angle", 18.0)):
                number(0.1, 30, 0.1),
            vol.Required("isha_angle", default=self._location.get("isha_angle", 17.0)):
                number(0.1, 30, 0.1),
        }))

    async def _location_confirmed(self) -> FlowResult:
        unique_id = location_id(self._location)
        entry = self.hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, unique_id)
        if entry is not None and entry is not self._existing_entry:
            return await self.async_step_location_advanced(location_error="location_in_use")
        if self._existing_entry is None:
            await self.async_set_unique_id(unique_id)
        return await self.async_step_wizard_speakers()

    async def async_step_wizard_speakers(
        self, user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Approve detected speakers or continue with prayer notifications."""
        detected = detect_speakers(self.hass)
        existing = {speaker["entity_id"]: speaker for speaker in self._options.get("speakers", [])}
        if not detected and self._existing_entry is not None and existing:
            self._speakers_undetected = True
            return await self.async_step_voices()
        if user_input is not None:
            chosen = set(user_input.get("speaker_entities", []))
            self._options["speakers"] = [
                existing.get(speaker.entity_id, {"entity_id": speaker.entity_id, "type": speaker.type})
                for speaker in detected if speaker.entity_id in chosen
            ]
            self._options["notifications_only"] = not self._options["speakers"]
            return await self.async_step_voices()
        if not detected:
            return self.async_show_form(step_id="wizard_no_speakers", data_schema=vol.Schema({}))
        labels = await self._selector_options("speaker_type", tuple(SPEAKER_TYPES))
        choices = [{
            "value": speaker.entity_id,
            "label": f"{speaker.name} · {labels[speaker.type]['label']}",
        } for speaker in detected]
        defaults = [
            speaker.entity_id for speaker in detected
            if (speaker.entity_id in existing if self._existing_entry else speaker.recommended)
        ]
        return self.async_show_form(
            step_id="wizard_speakers",
            data_schema=vol.Schema({
                vol.Optional("speaker_entities", default=defaults): select(choices, multiple=True),
            }),
        )

    async def async_step_wizard_no_speakers(
        self, user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Continue after explaining how to make speakers available."""
        if user_input is None:
            return await self.async_step_wizard_speakers()
        self._options.update(speakers=[], notifications_only=True)
        return await self.async_step_voices()

    async def _voice_done(self) -> FlowResult:
        if self._voice_library:
            return self.async_create_entry(title="", data=self._options)
        if not self._speakers_undetected and any(
            speaker["type"] == "alexa" for speaker in self._options.get("speakers", [])
        ):
            return await self.async_step_echo_check()
        return await self.async_step_wizard_extras()

    async def async_step_echo_check(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Check HA Cloud first, then the configured external HTTPS URL."""
        starting = self._echo_task is None
        if self._echo_task is None:
            self._echo_task = self.hass.async_create_task(self._check_echo())
        if starting or not self._echo_task.done():
            return self.async_show_progress(
                step_id="echo_check", progress_action="checking_echo", progress_task=self._echo_task,
            )
        try:
            self._echo_url, self._echo_error = self._echo_task.result()
        except Exception:
            _LOGGER.exception("Unexpected error checking Echo URL reachability")
            self._echo_url, self._echo_error = "", "echo_unreachable"
        finally:
            self._echo_task = None
        return self.async_show_progress_done(
            next_step_id="echo_ready" if self._echo_url else "echo_reachability",
        )

    async def _check_echo(self) -> tuple[str, str]:
        candidates = echo_url_candidates(
            self.hass, self._echo_override or self._options.get("external_base_url", ""),
        )
        self._echo_suggested_url = candidates[0] if candidates else ""
        if not self.hass.services.has_service("notify", "alexa_media"):
            return "", "alexa_not_loaded"
        if not await self.hass.async_add_executor_job(which, "ffmpeg"):
            return "", "ffmpeg_missing"
        if self._echo_override:
            candidates = [url for url in candidates if url == self._echo_override.rstrip("/")]
        elif self._echo_suggested_url and self._echo_suggested_url == self._options.get(
            CONF_CONFIRMED_ECHO_URL,
        ):
            return self._echo_suggested_url, ""
        for url in candidates:
            if await probe_echo_url(self.hass, url):
                return url, ""
        return "", "echo_unreachable"

    def _skip_echo(self) -> None:
        self._options["speakers"] = [speaker for speaker in self._options["speakers"]
                                     if speaker["type"] != "alexa"]
        self._options["notifications_only"] = not self._options["speakers"]

    async def async_step_echo_ready(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Confirm a usable Echo base URL or skip Echo."""
        if user_input is not None:
            if user_input["echo_action"] == "skip":
                self._skip_echo()
            else:
                self._options["external_base_url"] = self._echo_url
                if self._options.get(CONF_CONFIRMED_ECHO_URL) != self._echo_url:
                    self._options.pop(CONF_CONFIRMED_ECHO_URL, None)
            return await self.async_step_wizard_extras()
        return self.async_show_form(
            step_id="echo_ready", data_schema=vol.Schema({
                vol.Required("echo_action", default="continue"): select(
                    ["continue", "skip"], translation_key="echo_action", mode="list",
                ),
            }),
        )

    async def async_step_echo_reachability(
        self, user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Offer to retry, use the address without a probe, or skip Echo."""
        errors = {"base": self._echo_error}
        if user_input is not None:
            action = user_input["echo_action"]
            if action == "skip":
                self._skip_echo()
                return await self.async_step_wizard_extras()
            self._echo_override = user_input.get("echo_url", "").strip()
            if action == "retry":
                return await self.async_step_echo_check()
            if is_public_https(self._echo_override):
                url = self._echo_override.rstrip("/")
                self._options["external_base_url"] = url
                self._options[CONF_CONFIRMED_ECHO_URL] = url
                return await self.async_step_wizard_extras()
            errors["echo_url"] = "invalid_echo_url"
        return self.async_show_form(
            step_id="echo_reachability",
            errors=errors,
            data_schema=vol.Schema({
                vol.Required("echo_action", default="skip"): select(
                    ["retry", "use_anyway", "skip"], translation_key="echo_action", mode="list",
                ),
                vol.Optional("echo_url", default=self._echo_override or self._echo_suggested_url):
                    TextSelector(),
            }),
        )

    async def async_step_wizard_extras(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Apply reminder, dua, volume, and restoration preferences."""
        rerun = self._existing_entry is not None
        restore_volume = self._options.get("restore_volume", True)
        schema = {
            vol.Required("dua", default=True): BooleanSelector(),
            vol.Required("restore_volume", default=restore_volume): BooleanSelector(),
        }
        timing_defaults = {}
        if rerun:
            for prayer in PRAYERS:
                reminder = f"{prayer}_reminder_minutes"
                volume = f"{prayer}_volume"
                timing_defaults[reminder] = self._options.get(reminder, DEFAULT_REMINDER_MINUTES)
                timing_defaults[volume] = self._options.get(volume, DEFAULT_VOLUME)
                schema[vol.Required(reminder, default=timing_defaults[reminder])] = number(0, 180)
                schema[vol.Required(volume, default=timing_defaults[volume])] = number(0.05, 1, 0.01)
        else:
            schema = {
                vol.Required("reminder", default=True): BooleanSelector(),
                **schema,
                vol.Required("fajr_volume", default=DEFAULT_VOLUME): number(0.05, 1, 0.01),
                vol.Required("other_volume", default=0.7): number(0.05, 1, 0.01),
            }
        errors = {}
        if user_input is not None:
            timing = {}
            if rerun:
                for key, default in timing_defaults.items():
                    value = int(user_input[key]) if key.endswith("_minutes") else user_input[key]
                    if value != default:
                        timing[key] = value
            else:
                reminder = DEFAULT_REMINDER_MINUTES if user_input["reminder"] else 0
                for prayer in PRAYERS:
                    timing[f"{prayer}_reminder_minutes"] = 0 if prayer == "fajr" else reminder
                    timing[f"{prayer}_volume"] = user_input[
                        "fajr_volume" if prayer == "fajr" else "other_volume"
                    ]
            chimes = {
                key: CHIME_SOURCE for prayer in PRAYERS
                if self._options["speakers"] and timing.get(f"{prayer}_reminder_minutes", 0) > 0
                and not self._options.get(key := source_key(prayer, "reminder"))
            }
            if chimes:
                try:
                    await ensure_chime(self.hass)
                except OSError:
                    errors["base" if rerun else "reminder"] = "chime_write_failed"
            if not errors:
                self._options.update(timing)
                self._options.update(chimes)
                if not user_input["dua"]:
                    for prayer in PRAYERS:
                        self._options.pop(source_key(prayer, "dua"), None)
                if not rerun or user_input["restore_volume"] != restore_volume:
                    self._options["restore_volume"] = user_input["restore_volume"]
                if self._speakers_undetected:
                    return self._finish_wizard()
                if any(speaker["type"] == "alexa" for speaker in self._options["speakers"]):
                    return await self.async_step_wizard_prepare_echo()
                if self._options["speakers"]:
                    return await self.async_step_wizard_test()
                return self._finish_wizard()
        return self.async_show_form(
            step_id="wizard_extras",
            data_schema=self.add_suggested_values_to_schema(vol.Schema(schema), user_input),
            errors=errors,
        )

    async def async_step_wizard_prepare_echo(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Convert selected recordings using the same FFmpeg settings as playback."""
        sources = prayer_echo_sources(self._options)
        starting = self._conversion_task is None
        if self._conversion_task is None:
            self._conversion_task = self.hass.async_create_task(
                prepare_audio(self.hass, None, sources, asyncio.Lock()),
            )
        if starting or not self._conversion_task.done():
            return self.async_show_progress(
                step_id="wizard_prepare_echo", progress_action="preparing_echo",
                progress_task=self._conversion_task,
            )
        try:
            self._echo_parts = self._conversion_task.result()
        finally:
            self._conversion_task = None
        success = bool(sources) and all(self._echo_parts.get(source) for source in sources.values())
        return self.async_show_progress_done(
            next_step_id="wizard_test" if success else "wizard_echo_conversion_failed",
        )

    async def async_step_wizard_echo_conversion_failed(
        self, user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Let a user retry conversion or complete setup without Echo."""
        if user_input is not None:
            if user_input["echo_action"] == "retry":
                return await self.async_step_wizard_prepare_echo()
            self._skip_echo()
            if self._options["speakers"]:
                return await self.async_step_wizard_test()
            return self._finish_wizard()
        return self.async_show_form(
            step_id="wizard_echo_conversion_failed", data_schema=vol.Schema({
                vol.Required("echo_action", default="skip"): select(
                    ["retry", "skip"], translation_key="echo_action", mode="list",
                ),
            }),
        )

    async def async_step_wizard_test(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Offer playback of a six-second chime on the selected speakers."""
        if user_input is not None:
            if user_input["test_action"] == "play":
                self._test_prayer = user_input["test_prayer"]
                return await self.async_step_wizard_testing()
            return self._finish_wizard()
        return self.async_show_form(
            step_id="wizard_test", data_schema=vol.Schema({
                vol.Required("test_action", default="skip"): select(
                    ["play", "skip"], translation_key="test_action", mode="list",
                ),
                vol.Required("test_prayer", default=self._test_prayer): select(
                    list(PRAYERS), translation_key="recitation_prayer",
                ),
            }),
        )

    async def async_step_wizard_testing(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Run the preview and let the user review the per-speaker outcome."""
        starting = self._test_task is None
        if self._test_task is None:
            self._test_task = self.hass.async_create_task(test_speakers(
                self.hass, self._options["speakers"], self._options.get("external_base_url", ""),
                self._options.get(f"{self._test_prayer}_volume", DEFAULT_VOLUME),
            ))
        if starting or not self._test_task.done():
            return self.async_show_progress(
                step_id="wizard_testing", progress_action="testing_speakers", progress_task=self._test_task,
            )
        try:
            self._test_result = self._test_task.result()
        except OSError:
            self._test_result = dict.fromkeys((s["entity_id"] for s in self._options["speakers"]), False)
        finally:
            self._test_task = None
        return self.async_show_progress_done(next_step_id="wizard_test_results")

    async def async_step_wizard_test_results(
        self, user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Report the test outcome and finish or play the test again."""
        if user_input is not None:
            if user_input["test_action"] == "play":
                self._test_prayer = user_input["test_prayer"]
                return await self.async_step_wizard_testing()
            return self._finish_wizard()
        names = {speaker.entity_id: speaker.name for speaker in detect_speakers(self.hass)}
        return self.async_show_form(
            step_id="wizard_test_results", data_schema=vol.Schema({
                vol.Required("test_action", default="finish"): select(
                    ["finish", "play"], translation_key="test_action", mode="list",
                ),
                vol.Required("test_prayer", default=self._test_prayer): select(
                    list(PRAYERS), translation_key="recitation_prayer",
                ),
            }), description_placeholders={
                "successful": ", ".join(names.get(key, key) for key, ok in self._test_result.items() if ok) or "—",
                "failed": ", ".join(names.get(key, key) for key, ok in self._test_result.items() if not ok) or "—",
            },
        )

    def _finish_wizard(self) -> FlowResult:
        unique_id = location_id(self._location)
        entry = self._existing_entry
        changed = entry is None or entry.data != self._location or entry.options != self._options
        if changed and self._echo_parts and any(
            item["type"] == "alexa" for item in self._options["speakers"]
        ):
            stage_echo_audio(self.hass, unique_id, self._echo_parts)
        if entry is not None:
            self.hass.config_entries.async_update_entry(
                entry, title=self._location["name"], data=self._location, options=self._options,
                unique_id=unique_id,
            )
            return self.async_create_entry(title="", data=self._options)
        return self.async_create_entry(
            title=self._location["name"], data=self._location, options=self._options,
        )
