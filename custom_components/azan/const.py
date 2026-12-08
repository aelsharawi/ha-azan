"""Integration constants and configuration types."""

from __future__ import annotations

from typing import Literal, NotRequired, TypedDict

DOMAIN = "azan"
EVENT_AZAN = "azan_event"
EVENT_SPEAKER_UNAVAILABLE = "azan_speaker_unavailable"
DEFAULT_NAME = "Azan"
DEFAULT_VOLUME = 0.5
DEFAULT_RECITATION_VOLUME = 0.4
DEFAULT_WAIT_SECONDS = 300
CONF_CONFIRMED_ECHO_URL = "confirmed_echo_url"
RECOVERY_DELAY_SECONDS = 45
CACHE_PATH = ("www", "azan", "cache")
CACHE_URL_PATH = "/local/azan/cache"

type ClipKind = Literal["azan", "reminder", "dua", "ramadan_dua", "suhoor", "recitation"]
PRAYER_CLIP_KINDS = ("azan", "reminder", "dua")
CLIP_KINDS = (*PRAYER_CLIP_KINDS, "ramadan_dua", "suhoor")
RAMADAN_SOURCE_KEYS: dict[tuple[str, ClipKind], str] = {
    ("fajr", "ramadan_dua"): "ramadan_suhoor_source",
    ("maghrib", "ramadan_dua"): "ramadan_iftar_source",
    ("fajr", "suhoor"): "ramadan_suhoor_reminder_source",
}


class Speaker(TypedDict):
    """A configured media player and its playback settings."""

    entity_id: str
    type: Literal["alexa", "cast", "sonos", "airplay", "music_assistant", "esphome", "generic"]
    volume_override: NotRequired[float]


def source_key(prayer: str, kind: ClipKind) -> str:
    """Return the settings key for a prayer recording."""
    return RAMADAN_SOURCE_KEYS.get((prayer, kind), f"{prayer}_{kind}_source")
