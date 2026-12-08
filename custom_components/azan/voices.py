"""Read the licensed voice catalogue and publish verified downloads."""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientTimeout, hdrs
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .player import _atomic_write, valid_external_url

MAX_VOICE_BYTES = 15 * 1024 * 1024
AUDIO_EXTENSIONS = {".mp3", ".m4a", ".oga", ".ogg", ".wav"}
VOICE_USER_AGENT = "Azan/0.4 (https://github.com/aelsharawi/ha-azan)"
LICENCES = {
    "Public-Domain": "https://creativecommons.org/publicdomain/mark/1.0/",
    "CC0-1.0": "https://creativecommons.org/publicdomain/zero/1.0/",
    **{
        f"CC-{kind.upper()}-{version}": f"https://creativecommons.org/licenses/{kind}/{version}/"
        for kind in ("by", "by-sa") for version in ("2.0", "2.5", "3.0", "4.0")
    },
}


@dataclass(frozen=True)
class Voice:
    """One audio recording whose source grants redistribution rights."""

    id: str
    name: str
    suitability: str
    source_url: str
    download_url: str
    licence: str
    attribution: str
    sha256: str
    duration: float
    reciter: str | None = None
    mosque: str | None = None

    @property
    def filename(self) -> str:
        """Use a content-addressed filename so upgrades preserve earlier selections."""
        return f"{self.id}-{self.sha256[:16]}{Path(urlsplit(self.download_url).path).suffix}"

    @property
    def credit(self) -> str:
        """Return the recording credit and licence, with links and change notice."""
        return (
            f"{self.attribution} [{self.licence}]({LICENCES[self.licence]}) · "
            f"[{urlsplit(self.source_url).hostname}]({self.source_url})"
        )


def validate_catalog(raw: object) -> dict[str, Voice]:
    """Reject malformed, duplicate, and unlicensed records."""
    if not isinstance(raw, list):
        raise TypeError("The voice catalogue must contain a list")
    required = {
        "id", "name", "suitability", "source_url", "download_url", "licence",
        "attribution", "sha256", "duration",
    }
    optional = {"reciter", "mosque"}
    voices = {}
    for record in raw:
        if not isinstance(record, dict) or not required <= record.keys() <= required | optional:
            raise ValueError("Invalid voice catalogue fields")
        if any(not isinstance(record[key], str) or not record[key].strip()
               for key in record.keys() - {"duration"}):
            raise ValueError("Invalid voice catalogue text")
        voice = Voice(**record)
        if (
            not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", voice.id)
            or voice.id in voices
            or voice.suitability not in {"fajr", "regular", "dua"}
            or voice.licence not in LICENCES
            or not re.fullmatch(r"[0-9a-f]{64}", voice.sha256)
            or type(voice.duration) not in (float, int)
            or not 0 < voice.duration < math.inf
            or not all(valid_external_url(url) for url in (voice.source_url, voice.download_url))
            or Path(urlsplit(voice.download_url).path).suffix.lower() not in AUDIO_EXTENSIONS
        ):
            raise ValueError(f"Invalid voice catalogue entry: {voice.id}")
        voices[voice.id] = voice
    return voices


def load_catalog() -> dict[str, Voice]:
    """Read the catalogue shipped with the integration."""
    return validate_catalog(json.loads(Path(__file__).with_name("voice_catalog.json").read_text(
        encoding="utf-8",
    )))


class VoiceDownloadError(Exception):
    """A download failed with a translatable reason and a catalogue display name."""

    def __init__(self, reason: str, voice: Voice) -> None:
        super().__init__(reason)
        self.reason = reason
        self.voice = voice.name


def _valid_existing(path: Path, sha256: str) -> bool:
    try:
        if path.is_symlink() or path.stat().st_size > MAX_VOICE_BYTES:
            return False
        with path.open("rb") as audio:
            return hashlib.file_digest(audio, "sha256").hexdigest() == sha256
    except OSError:
        return False


def _publish(path: Path, audio: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(path, audio)


async def download_voice(hass: HomeAssistant, voice: Voice, folder: Path) -> Path:
    """Stream a bounded HTTPS response and publish it only after checking its hash."""
    path = folder / voice.filename
    if await hass.async_add_executor_job(_valid_existing, path, voice.sha256):
        return path
    session = async_get_clientsession(hass)
    audio = bytearray()
    digest = hashlib.sha256()
    try:
        async with session.get(
            voice.download_url, headers={"User-Agent": VOICE_USER_AGENT},
            timeout=ClientTimeout(total=90, sock_read=20),
        ) as response:
            response.raise_for_status()
            if response.url.scheme != "https":
                raise VoiceDownloadError("voice_download_failed", voice)
            length = response.headers.get(hdrs.CONTENT_LENGTH, "")
            if length.isdecimal() and int(length) > MAX_VOICE_BYTES:
                raise VoiceDownloadError("voice_too_large", voice)
            async for chunk in response.content.iter_chunked(128 * 1024):
                if len(audio) + len(chunk) > MAX_VOICE_BYTES:
                    raise VoiceDownloadError("voice_too_large", voice)
                audio.extend(chunk)
                digest.update(chunk)
    except (ClientError, TimeoutError) as err:
        raise VoiceDownloadError("voice_download_failed", voice) from err
    if digest.hexdigest() != voice.sha256:
        raise VoiceDownloadError("voice_hash_mismatch", voice)
    try:
        await hass.async_add_executor_job(_publish, path, bytes(audio))
    except OSError as err:
        raise VoiceDownloadError("voice_write_failed", voice) from err
    return path


def voice_attributions(options: dict) -> list[dict[str, str]]:
    """Return credits only for catalogue sources still in use."""
    used = {value for key, value in options.items() if key.endswith("_source")}
    return [
        metadata for source, metadata in options.get("voice_attributions", {}).items()
        if source in used
    ]
