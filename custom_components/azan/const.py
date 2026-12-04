"""Integration constants and configuration types."""

from __future__ import annotations

from typing import Literal, NotRequired, TypedDict

DOMAIN = "azan"
EVENT_AZAN = "azan_event"
EVENT_SPEAKER_UNAVAILABLE = "azan_speaker_unavailable"
DEFAULT_NAME = "Azan"
DEFAULT_VOLUME = 0.5
DEFAULT_WAIT_SECONDS = 300
RECOVERY_DELAY_SECONDS = 45
CACHE_PATH = ("www", "azan", "cache")
CACHE_URL_PATH = "/local/azan/cache"

type ClipKind = Literal["azan", "reminder", "dua"]
CLIP_KINDS = ("azan", "reminder", "dua")


class Speaker(TypedDict):
    """A configured media player and its playback settings."""

    entity_id: str
    type: Literal["alexa", "generic"]
    volume_override: NotRequired[float]


def source_key(prayer: str, kind: ClipKind) -> str:
    """Return the settings key for a prayer recording."""
    return f"{prayer}_{kind}_source"
