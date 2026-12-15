"""Share the consent, voice selection and download steps between configuration flows."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import voluptuous as vol
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.selector import (
    BooleanSelector,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
)
from homeassistant.helpers.translation import async_get_translations

from .const import DOMAIN, source_key
from .player import valid_source
from .prayer_times import PRAYERS
from .setup_support import ensure_azan_hosting, media_root, scan_recordings
from .voices import LICENCES, Voice, VoiceDownloadError, download_voice, load_catalog

VOICE_SLOTS = (*PRAYERS, "dua")
_RECOMMENDED = {"fajr": "malmo-fajr", **dict.fromkeys(PRAYERS[1:], "beautiful-adhan")}


def select(
    options: list[str] | list[dict[str, str]], *, multiple: bool = False,
    translation_key: str | None = None, mode: str = "dropdown",
) -> SelectSelector:
    """Build a dropdown, multiple selector or radio selector."""
    config = SelectSelectorConfig(options=options, mode=mode, multiple=multiple)
    if translation_key is not None:
        config["translation_key"] = translation_key
    return SelectSelector(config)


class VoiceFlow:
    """Select licensed downloads, local files or URLs, then continue the parent flow."""

    def __init__(self) -> None:
        super().__init__()
        self._options: dict[str, Any] = {}
        self._catalog: dict[str, Voice] | None = None
        self._selected: dict[str, str] = {}
        self._source_modes: dict[str, str] = {}
        self._manual_sources: dict[str, str] = {}
        self._files: dict[str, str] | None = None
        self._storage = "www"
        self._download_task: asyncio.Task[dict[str, str]] | None = None
        self._voice_library = False
        self._voice_error: VoiceDownloadError | None = None
        self._downloaded_names: list[str] = []

    def _recommended(self) -> dict[str, str]:
        assert self._catalog is not None
        recommendations = {}
        for slot in VOICE_SLOTS:
            suitability = slot if slot in {"fajr", "dua"} else "regular"
            first = next((voice.id for voice in self._catalog.values()
                          if voice.suitability == suitability), "")
            expected = _RECOMMENDED.get(slot)
            recommendations[slot] = expected if expected in self._catalog else first
        return recommendations

    def _credits(self, choices: dict[str, str]) -> str:
        assert self._catalog is not None
        return "\n\n".join(
            f"- {self._catalog[key].credit} · [{urlsplit(self._catalog[key].download_url).hostname}]"
            f"({self._catalog[key].download_url})"
            for key in dict.fromkeys(choices.values()) if key in self._catalog
        ) or "—"

    async def _selector_options(self, selector: str, keys: tuple[str, ...]) -> dict[str, dict[str, str]]:
        labels = await async_get_translations(self.hass, self.hass.config.language, "selector", {DOMAIN})
        return {key: {"value": key, "label": labels.get(
            f"component.{DOMAIN}.selector.{selector}.options.{key}", key,
        )} for key in keys}

    async def async_step_voices(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Offer the recommended pack, the local browser and manual URLs."""
        if self._catalog is None:
            self._catalog = await self.hass.async_add_executor_job(load_catalog)
        recommended = self._recommended()
        downloadable = bool(recommended["fajr"] and recommended["dhuhr"])
        can_keep = any(self._options.get(source_key(p, "azan")) for p in PRAYERS)
        no_speakers = not self._options.get("speakers") and not self._voice_library
        if user_input is not None:
            mode = user_input["voice_mode"]
            self._selected = {}
            self._source_modes = {}
            self._manual_sources = {}
            self._storage = "www"
            self._voice_error = None
            if mode in {"keep", "skip"}:
                return await self._voice_done()
            if mode == "download":
                self._selected = recommended
                return await self.async_step_voice_download()
            if mode == "customize":
                return await self.async_step_voice_choices()
            self._source_modes = dict.fromkeys(VOICE_SLOTS, mode)
            return await self.async_step_voice_sources()
        modes = ["download"] if downloadable and not self._voice_library else []
        if self._catalog:
            modes.append("customize")
        modes.extend(("files", "urls"))
        if can_keep:
            modes.insert(0, "keep")
        if no_speakers:
            modes.insert(0, "skip")
        return self.async_show_form(
            step_id="voices",
            data_schema=vol.Schema({
                vol.Required("voice_mode", default=modes[0]):
                    select(modes, translation_key="voice_mode", mode="list"),
            }),
            description_placeholders={"credits": self._credits(recommended)},
        )

    async def async_step_voice_choices(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Select a different pack or custom recording for each prayer."""
        assert self._catalog is not None
        if user_input is not None:
            self._storage = user_input.get("voice_storage", "www")
            self._selected = {slot: "" if user_input[slot] == "off" else user_input[slot]
                              for slot in VOICE_SLOTS
                              if user_input[slot] == "off" or user_input[slot] in self._catalog}
            self._source_modes = {slot: user_input[slot] for slot in VOICE_SLOTS
                                  if user_input[slot] in {"files", "urls"}}
            if self._source_modes:
                return await self.async_step_voice_sources()
            return await self._confirm_or_save()
        recommended = self._recommended()
        labels = await self._selector_options("voice_mode", ("files", "urls", "off", "keep"))
        schema = {}
        for slot in VOICE_SLOTS:
            suitability = slot if slot in {"fajr", "dua"} else "regular"
            choices = [
                {"value": voice.id, "label": voice.name}
                for voice in self._catalog.values() if voice.suitability == suitability
            ]
            existing = self._existing_source(slot)
            choices.extend(labels[key] for key in ("files", "urls", "off"))
            default = recommended[slot] or "off"
            if existing:
                choices.insert(0, labels["keep"])
                default = "keep"
            schema[vol.Required(slot, default=default)] = select(choices)
        if media_root(self.hass):
            schema[vol.Required("voice_storage", default="www")] = select(
                ["www", "media"], translation_key="voice_storage",
            )
        return self.async_show_form(step_id="voice_choices", data_schema=vol.Schema(schema))

    def _existing_source(self, slot: str) -> str:
        key = source_key("fajr", "dua") if slot == "dua" else source_key(slot, "azan")
        return self._options.get(key, "")

    async def async_step_voice_sources(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Browse files or enter URLs for the selected prayers."""
        if "files" in self._source_modes.values() and self._files is None:
            self._files = await scan_recordings(self.hass)
        files = self._files or {}
        if not files and "urls" not in self._source_modes.values():
            return await self.async_step_voice_files_empty()
        errors = {}
        if user_input is not None:
            if user_input.get("back"):
                self._files = None
                return await self.async_step_voices()
            for slot, mode in self._source_modes.items():
                source = user_input.get(slot, "").strip()
                if source and mode == "urls" and (
                    not valid_source(source) or urlsplit(source).scheme not in {"http", "https"}
                ):
                    errors[slot] = "invalid_source"
                elif source and mode == "files" and source not in files:
                    errors[slot] = "voice_missing"
            if not errors:
                sources = {slot: user_input.get(slot, "").strip() for slot in self._source_modes}
                if self._selected or any(sources.values()):
                    self._manual_sources = sources
                    return await self._confirm_or_save()
                errors["base"] = "voice_required"
        labels = await self._selector_options("voice_mode", ("off",))
        fields = {vol.Optional("back", default=False): BooleanSelector()}
        for slot, mode in self._source_modes.items():
            existing = self._existing_source(slot)
            if mode == "files" and files:
                default = existing if existing in files else next(
                    (path for path, label in files.items() if slot in label.casefold()), "",
                )
                if not default and slot != "dua":
                    default = next((path for path, label in files.items()
                                    if "fajr" not in label.casefold() and "dua" not in label.casefold()),
                                   next(iter(files)))
                fields[vol.Optional(slot, default=default)] = select([
                    labels["off"] | {"value": ""},
                    *({"value": path, "label": label} for path, label in files.items()),
                ])
            elif mode == "urls":
                fields[vol.Optional(slot, default=existing if existing.startswith(
                    ("http://", "https://"),
                ) else "")] = TextSelector()
        return self.async_show_form(
            step_id="voice_sources",
            data_schema=self.add_suggested_values_to_schema(vol.Schema(fields), user_input),
            errors=errors,
        )

    async def async_step_voice_files_empty(
        self, user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Return to the source menu or look for newly added recordings."""
        if user_input is not None:
            self._files = None
            if user_input.get("back", True):
                return await self.async_step_voices()
            return await self.async_step_voice_sources()
        return self.async_show_form(
            step_id="voice_files_empty",
            data_schema=vol.Schema({vol.Optional("back", default=True): BooleanSelector()}),
        )

    async def _confirm_or_save(self) -> FlowResult:
        if any(self._selected.values()):
            return await self.async_step_voice_consent()
        self._save_voices({})
        return await self._voice_done()

    def _voice_location(self) -> tuple[Path, str]:
        if self._storage == "media" and (media := media_root(self.hass)):
            key, folder = media
            return folder / "azan", f"media-source://media_source/{key}/azan/"
        return Path(self.hass.config.path("www", "azan", "packs")), "/local/azan/packs/"

    async def async_step_voice_consent(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Request consent for the exact sources, licences and destination selected."""
        if user_input is not None:
            self._voice_error = None
            if user_input["voice_consent"] == "download":
                return await self.async_step_voice_download()
            return await self.async_step_voices()
        errors = {"base": self._voice_error.reason} if self._voice_error else {}
        folder, prefix = self._voice_location()
        return self.async_show_form(
            step_id="voice_consent",
            data_schema=vol.Schema({
                vol.Required("voice_consent", default="download"):
                    select(["download", "change"], translation_key="voice_mode", mode="list"),
            }),
            description_placeholders={
                "destination": "/config/www/azan/packs" if prefix.startswith("/local") else str(folder),
                "credits": self._credits(self._selected),
                "failed_voice": self._voice_error.voice if self._voice_error else "—",
                "downloaded_voices": ", ".join(self._downloaded_names) or "—",
            },
            errors=errors,
        )

    async def async_step_voice_download(
        self, user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Download in a task and allow retry without restarting setup."""
        starting = self._download_task is None
        if self._download_task is None:
            self._download_task = self.hass.async_create_task(self._download_voices())
        if starting or not self._download_task.done():
            return self.async_show_progress(
                step_id="voice_download", progress_action="download_voices", progress_task=self._download_task,
            )
        try:
            self._save_voices(self._download_task.result())
        except VoiceDownloadError as err:
            self._voice_error = err
        finally:
            self._download_task = None
        return self.async_show_progress_done(
            next_step_id="voice_consent" if self._voice_error else "voice_downloaded",
        )

    async def _download_voices(self) -> dict[str, str]:
        assert self._catalog is not None
        folder, prefix = self._voice_location()
        if prefix.startswith("/local"):
            try:
                await ensure_azan_hosting(self.hass)
            except OSError as err:
                raise VoiceDownloadError(
                    "voice_write_failed", self._catalog[next(key for key in self._selected.values() if key)],
                ) from err
        downloaded = {}
        self._downloaded_names = []
        voices = [self._catalog[key] for key in dict.fromkeys(self._selected.values()) if key in self._catalog]
        for index, voice in enumerate(voices, start=1):
            path = await download_voice(self.hass, voice, folder)
            downloaded[voice.id] = prefix + quote(path.name)
            self._downloaded_names.append(voice.name)
            # Older HA releases show the progress task without a percentage.
            if update_progress := getattr(self, "async_update_progress", None):
                update_progress(index / len(voices))
        return downloaded

    def _save_voices(self, downloaded: dict[str, str]) -> None:
        assert self._catalog is not None
        sources = dict(self._manual_sources)
        credits = dict(self._options.get("voice_attributions", {}))
        for slot, item in self._selected.items():
            if item in downloaded:
                source, voice = downloaded[item], self._catalog[item]
                sources[slot] = source
                credits[source] = {
                    "name": voice.name, "credit": voice.attribution,
                    "licence": voice.licence, "licence_url": LICENCES[voice.licence],
                    "source_url": voice.source_url, "download_url": voice.download_url,
                }
            elif not item:
                sources[slot] = ""
        for slot, source in sources.items():
            if slot == "dua":
                self._options.update({source_key(p, "dua"): source for p in PRAYERS})
            else:
                self._options[source_key(slot, "azan")] = source
        self._options["voice_attributions"] = credits

    async def async_step_voice_downloaded(
        self, user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Continue the parent flow once verified audio has been saved."""
        return await self._voice_done()
