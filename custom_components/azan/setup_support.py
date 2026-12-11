"""Discover speakers and verify the audio paths used during setup."""

from __future__ import annotations

import asyncio
import ipaddress
import os
import wave
from contextlib import suppress
from dataclasses import dataclass
from io import BytesIO
from math import pi, sin
from pathlib import Path
from struct import pack
from time import monotonic
from urllib.parse import quote, urlsplit
from uuid import uuid4

from aiohttp import ClientConnectorDNSError, ClientError, ClientSSLError, ClientTimeout
from homeassistant.components import media_source
from homeassistant.components.http import StaticPathConfig
from homeassistant.components.media_player.const import MediaClass, MediaPlayerEntityFeature
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import DOMAIN, Speaker
from .player import (
    AlexaPlayer,
    GenericPlayer,
    _atomic_write,
    alexa_base_url,
    generic_url,
    prepare_audio,
    valid_external_url,
)
from .voices import AUDIO_EXTENSIONS

_COUNTRY_METHODS = {
    "EG": "egypt", "SA": "makkah", "AE": "dubai", "KW": "kuwait", "QA": "qatar",
    "SG": "singapore", "MY": "jakim", "ID": "kemenag", "TR": "turkey", "IR": "tehran",
    "PK": "karachi", "IN": "karachi", "BD": "karachi", "AF": "karachi",
    "US": "isna", "CA": "isna",
}
_HANAFI_COUNTRIES = {"TR", "PK", "IN", "BD", "AF", "KZ", "KG", "TJ", "TM", "UZ"}
_PLATFORM_TYPES = {
    "alexa_media": "alexa", "cast": "cast", "sonos": "sonos", "apple_tv": "airplay",
    "airplay": "airplay", "homepod": "airplay", "music_assistant": "music_assistant",
    "esphome": "esphome",
}
SPEAKER_TYPES = {
    "alexa": "Echo (Alexa Media Player)",
    "cast": "Google / Nest (Cast)",
    "sonos": "Sonos",
    "airplay": "AirPlay / HomePod",
    "music_assistant": "Music Assistant",
    "esphome": "ESPHome",
    "generic": "Media player",
}
CHIME_SOURCE = "/local/azan/system/reminder.wav"


def calculation_defaults(country: str | None, latitude: float) -> dict[str, str]:
    """Suggest a prayer-time convention from the country and latitude."""
    code = (country or "").upper()
    return {
        "method": _COUNTRY_METHODS.get(code, "mwl"),
        "school": "hanafi" if code in _HANAFI_COUNTRIES else "shafi",
        "high_lat": "angle based" if abs(latitude) > 48 else "none",
    }


def speaker_type(platform: str | None) -> str:
    """Identify the playback transport from the entity registry platform."""
    return _PLATFORM_TYPES.get(platform, "generic")


@dataclass(frozen=True)
class DetectedSpeaker:
    """One available selection and whether the wizard recommends it."""

    entity_id: str
    name: str
    type: str
    recommended: bool


def detect_speakers(hass: HomeAssistant) -> list[DetectedSpeaker]:
    """List enabled media players, including those currently unavailable."""
    registry = er.async_get(hass)
    devices = dr.async_get(hass)
    ids = {state.entity_id for state in hass.states.async_all("media_player")}
    ids.update(
        entry.entity_id for entry in registry.entities.values()
        if entry.domain == "media_player" and not entry.disabled
    )
    speakers = []
    for entity_id in sorted(ids):
        entry = registry.async_get(entity_id)
        platform = entry.platform if entry else None
        kind = speaker_type(platform)
        state = hass.states.get(entity_id)
        attributes = state.attributes if state else {}
        device = devices.async_get(entry.device_id) if entry and entry.device_id else None
        name = attributes.get("friendly_name") or (entry and (entry.name or entry.original_name))
        model = (device.model or "").casefold() if device else ""
        group_or_tv = (
            platform in {"group", "universal"}
            or attributes.get("device_class") in {"tv", "group"}
            or (entry is not None and (entry.device_class or entry.original_device_class) == "tv")
            or attributes.get("cast_type") == "group"
            or bool(attributes.get("is_group"))
            or "group" in model
            or "chromecast" in model and "audio" not in model
            or "fire tv" in model
        )
        features = attributes.get("supported_features") or 0
        recommended = (
            state is not None and state.state not in {STATE_UNAVAILABLE, STATE_UNKNOWN}
            and not group_or_tv
            and (
                kind == "alexa" or bool(features & MediaPlayerEntityFeature.MEDIA_ANNOUNCE)
                # Any integration's player that declares itself a speaker and can play a URL,
                # e.g. Bluetooth speakers exposed through Music Assistant, MPD or Squeezelite.
                or attributes.get("device_class") == "speaker"
                and bool(features & MediaPlayerEntityFeature.PLAY_MEDIA)
            )
        )
        speakers.append(DetectedSpeaker(entity_id, name or entity_id, kind, recommended))
    return speakers


async def ensure_azan_hosting(hass: HomeAssistant) -> None:
    """Serve Azan files even when www did not exist before Home Assistant started."""
    if not getattr(hass, "http", None):
        return
    lock = hass.data.setdefault(f"{DOMAIN}_hosting_lock", asyncio.Lock())
    async with lock:
        if hass.data.get(f"{DOMAIN}_hosting_ready"):
            return
        folder = Path(hass.config.path("www", "azan"))
        await hass.async_add_executor_job(folder.mkdir, 0o755, True, True)
        await hass.http.async_register_static_paths([StaticPathConfig("/local/azan", str(folder), False)])
        hass.data[f"{DOMAIN}_hosting_ready"] = True


def echo_url_candidates(hass: HomeAssistant, override: str = "") -> list[str]:
    """Prefer an explicit override, then Home Assistant Cloud, then external URL."""
    cloud = ""
    if "cloud" in hass.config.components:
        from homeassistant.components.cloud import CloudNotAvailable, async_remote_ui_url

        with suppress(CloudNotAvailable):
            cloud = async_remote_ui_url(hass)
    urls = (override, cloud, hass.config.external_url or "")
    return list(dict.fromkeys(url.rstrip("/") for url in urls if is_public_https(url)))


def is_public_https(url: str) -> bool:
    """Check that the address has the form of a public HTTPS URL."""
    if not valid_external_url(url):
        return False
    host = (urlsplit(url).hostname or "").rstrip(".")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".lan")):
        return False
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return "." in host


def _write_probe(path: Path, token: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(path, token)


@dataclass(frozen=True)
class EchoProbe:
    """Separate the local file check from the server's public HTTPS request."""

    url: str = ""
    error: str = ""
    local_status: str = "not_checked"


async def _probe_file(hass: HomeAssistant, url: str, body: bytes) -> str:
    session = async_get_clientsession(hass)
    try:
        # GET the nonce itself. A proxy login page can return 200 to both HEAD and GET.
        async with session.get(url, allow_redirects=False, timeout=ClientTimeout(total=8)) as response:
            if response.status in (401, 403) or 300 <= response.status < 400:
                return "echo_auth"
            if response.status == 404:
                return "echo_not_found"
            if response.status != 200:
                return "echo_http"
            received = bytearray()
            async for chunk in response.content.iter_chunked(len(body) + 1):
                received.extend(chunk)
                if len(received) > len(body):
                    return "echo_wrong_content"
            return "" if received == body else "echo_wrong_content"
    except ClientSSLError:
        return "echo_tls"
    except ClientConnectorDNSError:
        return "echo_dns"
    except TimeoutError:
        return "echo_timeout"
    except (ClientError, OSError):
        return "echo_unreachable"


async def diagnose_echo_url(hass: HomeAssistant, base_url: str) -> EchoProbe:
    """Check staging and, when configured, local serving before trying public HTTPS."""
    if not is_public_https(base_url):
        return EchoProbe(error="invalid_echo_url")
    token = uuid4().hex
    body = token.encode()
    relative = f"echo-check-{token}.txt"
    route = f"/local/azan/{relative}"
    url = base_url.rstrip("/") + route
    path = Path(hass.config.path("www", "azan", relative))
    try:
        try:
            await ensure_azan_hosting(hass)
            await hass.async_add_executor_job(_write_probe, path, body)
        except OSError:
            return EchoProbe(url, "echo_file_failed", "file_failed")
        local_status = "file_ready"
        if internal := hass.config.internal_url:
            local_error = await _probe_file(hass, internal.rstrip("/") + route, body)
            local_status = "route_failed" if local_error else "route_ready"
        return EchoProbe(url, await _probe_file(hass, url, body), local_status)
    finally:
        with suppress(OSError):
            await hass.async_add_executor_job(path.unlink, True)


async def probe_echo_url(hass: HomeAssistant, base_url: str) -> bool:
    """Return whether an unauthenticated HTTPS request got the exact probe file."""
    return not (await diagnose_echo_url(hass, base_url)).error


def media_root(hass: HomeAssistant) -> tuple[str, Path] | None:
    """Find the configured local media directory for private voice storage."""
    directories = hass.config.media_dirs
    if not directories:
        return None
    key = "local" if "local" in directories else next(iter(directories))
    return key, Path(directories[key])


def _scan_directories(www: Path, directories: dict[str, str]) -> dict[str, str]:
    files: dict[str, str] = {}
    deadline = monotonic() + 4
    roots = [("/local/azan/", www, "www/azan")]
    roots.extend((f"media-source://media_source/{key}/", Path(path), f"Media · {key}")
                 for key, path in directories.items())
    for prefix, root, label in roots:
        for directory, subdirs, names in os.walk(root):
            if monotonic() >= deadline:
                return files
            subdirs[:] = sorted(item for item in subdirs if not item.startswith("."))
            if Path(directory) == www:
                subdirs[:] = [item for item in subdirs if item not in {"cache", "system"}]
            for name in sorted(names):
                path = Path(directory, name)
                if path.suffix.lower() in AUDIO_EXTENSIONS and not path.is_symlink() and path.is_file():
                    relative = path.relative_to(root).as_posix()
                    files[f"{prefix}{relative}"] = f"{label} / {relative}"
                    if len(files) >= 500:
                        return files
    return files


async def scan_recordings(hass: HomeAssistant) -> dict[str, str]:
    """List supported files in www, configured media directories and Media Source."""
    files = await hass.async_add_executor_job(
        _scan_directories, Path(hass.config.path("www", "azan")), dict(hass.config.media_dirs),
    )
    files = {quote(key, safe=":/") if key.startswith("/local/") else key: label
             for key, label in files.items()}
    queues = [(None, 0)]
    seen = {None}
    deadline = asyncio.get_running_loop().time() + 4
    while queues and len(seen) < 80 and len(files) < 500:
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            break
        identifier, depth = queues.pop(0)
        try:
            async with asyncio.timeout(min(remaining, 2)):
                folder = await media_source.async_browse_media(hass, identifier)
        except (HomeAssistantError, TimeoutError, ValueError, OSError):
            continue
        for child in folder.children or ():
            source = child.media_content_id
            if not source.startswith("media-source://"):
                continue
            provider, _, path = source.removeprefix("media-source://").partition("/")
            if provider in {"media_source", "radio_browser"} or child.media_class == MediaClass.CHANNEL:
                continue
            if child.can_play and not child.can_expand and Path(path).suffix.lower() in AUDIO_EXTENSIONS:
                files.setdefault(source, child.title)
                if len(files) >= 500:
                    break
            if child.can_expand and depth < 2 and source not in seen:
                queues.append((source, depth + 1))
                seen.add(source)
    return files


def _make_chime(path: Path) -> None:
    if path.is_file():
        return
    rate = 16000
    frames = bytearray()
    for index in range(6 * rate):
        second = index / rate
        note, elapsed = divmod(second, 1.5)
        envelope = min(elapsed / 0.02, 1) * max(0, 1 - elapsed / 1.2) ** 2
        frequency = (523.25, 659.25, 783.99, 659.25)[int(note)]
        frames.extend(pack("<h", int(4600 * envelope * sin(2 * pi * frequency * elapsed))))
    buffer = BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        audio.writeframes(frames)
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(path, buffer.getvalue())


async def ensure_chime(hass: HomeAssistant) -> None:
    """Generate a six-second chime for reminders and the playback test."""
    await ensure_azan_hosting(hass)
    await hass.async_add_executor_job(
        _make_chime, Path(hass.config.path("www", "azan", "system", "reminder.wav")),
    )


async def test_speakers(
    hass: HomeAssistant, speakers: list[Speaker], base_url: str, volume: float, *, override_volume: bool = False,
) -> dict[str, str]:
    """Send the short chime and distinguish dispatch from audible confirmation."""
    await ensure_chime(hass)
    echo_parts = []
    has_echo = any(item["type"] == "alexa" for item in speakers)
    if has_echo:
        base_url = alexa_base_url(hass, base_url) or ""
    if base_url and has_echo:
        converted = await prepare_audio(
            hass, None, {"wizard_test": (CHIME_SOURCE, 0)}, asyncio.Lock(),
        )
        echo_parts = converted.get((CHIME_SOURCE, 0), [])

    async def play(speaker: Speaker) -> str:
        entity_id = speaker["entity_id"]
        echo = speaker["type"] == "alexa"
        player = (AlexaPlayer if echo else GenericPlayer)(hass, entity_id)
        if not await player.wait_available(0):
            return "speaker_unreachable"
        if echo and not echo_parts:
            return "audio_unreachable"
        saved_volume = player.volume() if player.supports_volume() else None
        selected_volume = volume if override_volume else speaker.get("volume_override", volume)
        test_volume = selected_volume if saved_volume is not None else None
        try:
            async with asyncio.timeout(20):
                if echo:
                    await player.play(echo_parts, base_url, test_volume, False)
                    return "sent"
                try:
                    url = await generic_url(hass, CHIME_SOURCE, entity_id)
                except (HomeAssistantError, ValueError, OSError):
                    return "audio_unreachable"
                return "played" if await player.play(url, test_volume, timeout=18) else "speaker_unreachable"
        except (HomeAssistantError, ValueError, OSError, TimeoutError):
            return "speaker_unreachable"
        finally:
            if saved_volume is not None:
                with suppress(HomeAssistantError, OSError, TimeoutError):
                    async with asyncio.timeout(5):
                        await player.set_volume(saved_volume)

    return dict(zip(
        (speaker["entity_id"] for speaker in speakers),
        await asyncio.gather(*(play(speaker) for speaker in speakers)), strict=True,
    ))
