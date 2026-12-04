"""Build compatible Echo audio commands and serialize the cache manifest."""

from __future__ import annotations

import json
from dataclasses import dataclass
from hashlib import md5
from html import escape
from math import ceil, isfinite
from typing import Any


@dataclass(frozen=True)
class Part:
    """A cached clip and its duration, rounded up to whole seconds."""

    file: str
    seconds: int


type Manifest = dict[str, list[Part]]


def ffmpeg_normalize_cmd(
    src: str, dst_wav: str, loudness: float = -16.0, lead_in: float = 0.0,
) -> list[str]:
    """Downmix, normalize, and insert optional silence after normalization."""
    filters = f"aformat=channel_layouts=mono,loudnorm=I={loudness:g}:TP=-1.5"
    if lead_in > 0:
        filters += f",adelay={round(1000 * lead_in)}:all=1"
    return [
        "ffmpeg", "-y", "-v", "error", "-protocol_whitelist", "file,pipe",
        "-i", src, "-map", "0:a:0", "-af", filters, "-ar", "24000", "-ac", "1", dst_wav,
    ]


def split_plan(
    total_seconds: float, max_part: float = 230.0, single_limit: float = 239.5,
) -> list[tuple[float, float]]:
    """Split long audio into equal clips with headroom for MP3 padding."""
    if not all(isfinite(value) and value > 0 for value in (total_seconds, max_part, single_limit)):
        raise ValueError("Audio durations and limits must be positive and finite")
    count = 1 if total_seconds <= single_limit else ceil(total_seconds / max_part)
    duration = total_seconds / count
    return [(index * duration, duration) for index in range(count)]


def ffmpeg_encode_part_cmd(
    src_wav: str, dst_mp3: str, start: float, duration: float,
) -> list[str]:
    """Encode one MPEG-2 layer III clip for Alexa."""
    return [
        "ffmpeg", "-y", "-v", "error", "-ss", f"{start:.6f}", "-i", src_wav,
        "-t", f"{duration:.6f}", "-c:a", "libmp3lame", "-b:a", "48k", "-ar", "24000",
        "-ac", "1", "-write_xing", "0", dst_mp3,
    ]


def hashed_name(stem: str, data: bytes) -> str:
    """Include a content fingerprint to bust Alexa's URL cache."""
    return f"{stem}_{md5(data, usedforsecurity=False).hexdigest()[:8]}.mp3"


def ssml_audio(url: str) -> str:
    """Build the SSML tag accepted by the Alexa Media Player notify service."""
    return f'<audio src="{escape(url, quote=True)}"/>'


def ssml_chime() -> str:
    """Return the silent announcement payload used to request the chime."""
    return '<break time="10ms"/>'


def is_echo_compatible(probe: dict[str, Any]) -> bool:
    """Check a flat probe, or audio stream and format from ffprobe JSON."""
    streams = probe.get("streams")
    stream = probe if streams is None else next(
        (item for item in streams if item.get("codec_name") == "mp3"), {},
    )
    info = probe.get("format", {})
    try:
        return (
            stream.get("codec_name") == "mp3"
            and int(stream["sample_rate"]) in {16000, 22050, 24000}
            and int(stream["channels"]) in {1, 2}
            and 0 < int(stream.get("bit_rate") or info["bit_rate"]) <= 48000
            and 0 < float(stream.get("duration") or info["duration"]) <= 240
        )
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def manifest_to_json(manifest: Manifest) -> str:
    """Serialize a manifest as JSON text."""
    return json.dumps(
        {key: [{"file": part.file, "seconds": part.seconds} for part in parts]
         for key, parts in manifest.items()},
        indent=2, sort_keys=True,
    ) + "\n"


def manifest_from_json(data: str) -> Manifest:
    """Read cached track parts from JSON text."""
    return {key: [Part(**part) for part in parts] for key, parts in json.loads(data).items()}
