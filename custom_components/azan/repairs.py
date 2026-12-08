"""Report actionable configuration problems in Home Assistant Repairs."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from shutil import which
from urllib.parse import urlsplit

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN, Speaker
from .player import _local_source, local_media_file
from .setup_support import probe_echo_url


class AzanRepairs:
    """Maintain the active repairs for one entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self.hass = hass
        self.entry_id = entry_id

    def _issue(self, kind: str, active: bool, **details: str) -> None:
        issue_id = f"{self.entry_id}_{kind}"
        if active:
            ir.async_create_issue(
                self.hass, DOMAIN, issue_id, is_fixable=False,
                severity=ir.IssueSeverity.WARNING, translation_key=kind,
                translation_placeholders=details or None,
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)

    def check_speakers(self, speakers: list[Speaker], removed: str | None = None) -> None:
        """Report a removed selection without flagging registered offline devices."""
        registry = er.async_get(self.hass)
        missing = [
            entity_id for speaker in speakers if (
                (entity_id := speaker["entity_id"]) == removed
                or not registry.async_get(entity_id) and self.hass.states.get(entity_id) is None
            )
        ]
        self._issue("speaker_removed", bool(missing), speakers=", ".join(missing))

    async def check_voices(self, sources: Iterable[str]) -> None:
        """Look for missing local recordings without publishing their paths as issue data."""
        missing = await self.hass.async_add_executor_job(self._missing_voices, tuple(sources))
        self._issue("voice_file_missing", bool(missing), count=str(missing))

    def _missing_voices(self, sources: tuple[str, ...]) -> int:
        www = Path(self.hass.config.path("www"))
        count = 0
        for source in dict.fromkeys(sources):
            try:
                if source.startswith("media-source://media_source/"):
                    local_media_file(self.hass.config.media_dirs, source)
                elif not urlsplit(source).scheme:
                    _local_source(www, source)
            except (OSError, ValueError):
                count += 1
        return count

    async def check_echo(
        self, selected: bool, base_url: str | None, confirmed_url: str | None = None,
    ) -> None:
        """Check Alexa Media Player, FFmpeg and the URL used by Echo speakers."""
        ffmpeg = selected and await self.hass.async_add_executor_job(which, "ffmpeg")
        self._issue("ffmpeg_missing", selected and not ffmpeg)
        self.check_alexa_service(selected)
        unreachable = selected and (
            not base_url or (
                base_url != confirmed_url and bool(getattr(self.hass, "http", None))
                and not await probe_echo_url(self.hass, base_url)
            )
        )
        self._issue("echo_url_unreachable", unreachable)

    def check_alexa_service(self, selected: bool) -> None:
        """Update the repair when Alexa Media Player registers or removes its action."""
        self._issue(
            "alexa_not_loaded", selected and not self.hass.services.has_service("notify", "alexa_media"),
        )
