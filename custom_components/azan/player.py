"""Prepare Echo clips and play audio through Home Assistant services."""

from __future__ import annotations

import asyncio
import logging
import wave
from collections.abc import Callable
from contextlib import suppress
from math import ceil
from pathlib import Path
from shutil import rmtree
from tempfile import NamedTemporaryFile, mkdtemp
from urllib.parse import quote, unquote, urlsplit

from aiohttp import ClientError, ClientTimeout
from homeassistant.components import media_source
from homeassistant.components.media_player import async_process_play_media_url
from homeassistant.components.media_player.const import MediaPlayerEntityFeature
from homeassistant.const import STATE_PLAYING, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .audio import (
    Manifest,
    Part,
    ffmpeg_encode_part_cmd,
    ffmpeg_normalize_cmd,
    hashed_name,
    manifest_from_json,
    manifest_to_json,
    split_plan,
    ssml_audio,
    ssml_chime,
)
from .const import CACHE_PATH, CACHE_URL_PATH, DOMAIN, PRAYER_CLIP_KINDS, source_key
from .prayer_times import PRAYERS

_LOGGER = logging.getLogger(__name__)
_OFFLINE = {STATE_UNAVAILABLE, STATE_UNKNOWN}
_MAX_DOWNLOAD_MIB = 300
_MAX_DOWNLOAD_BYTES = _MAX_DOWNLOAD_MIB * 1024 * 1024
_STAGED_ECHO = f"{DOMAIN}_staged_echo"


def prayer_echo_sources(options: dict) -> dict[str, tuple[str, float]]:
    """Collect the recordings and reminder lead-ins used by the prayer schedule."""
    return {
        f"{prayer}_{kind}": (source, 0.7 if kind == "reminder" else 0)
        for prayer in PRAYERS for kind in PRAYER_CLIP_KINDS
        if (source := options.get(source_key(prayer, kind)))
    }


def stage_echo_audio(
    hass: HomeAssistant, location: str, parts: dict[tuple[str, float], list[Part]],
) -> None:
    """Hand off freshly converted wizard files to entry setup for one reload."""
    staged = hass.data.setdefault(_STAGED_ECHO, {})
    if previous := staged.pop(location, None):
        previous[1].cancel()

    @callback
    def expire() -> None:
        staged.pop(location, None)

    staged[location] = (parts, hass.loop.call_later(120, expire))


def take_staged_echo_audio(
    hass: HomeAssistant, location: str | None,
) -> dict[tuple[str, float], list[Part]]:
    """Consume a wizard conversion once."""
    if staged := hass.data.get(_STAGED_ECHO, {}).pop(location, None):
        parts, timer = staged
        timer.cancel()
        return parts
    return {}


def valid_source(source: str) -> bool:
    """Accept HTTP(S), Media Source, and safe local recording paths."""
    try:
        parsed = urlsplit(source)
        if parsed.scheme == "media-source":
            return (
                bool(parsed.netloc and parsed.path.strip("/")) and not parsed.query
                and not parsed.fragment and ".." not in Path(unquote(parsed.path)).parts
                and "\x00" not in source
            )
        if parsed.scheme or parsed.netloc or source.startswith("//"):
            return parsed.scheme in {"http", "https"} and bool(parsed.hostname)
        path = Path(unquote(parsed.path) if source.startswith("/local/") else source)
        return bool(path.parts) and ".." not in path.parts and "\x00" not in source
    except ValueError:
        return False


def valid_external_url(url: str) -> bool:
    """Validate a credential-free HTTPS base URL."""
    try:
        parsed = urlsplit(url)
        return (
            parsed.scheme == "https" and bool(parsed.hostname) and not parsed.username
            and not parsed.password and not parsed.query and not parsed.fragment
        )
    except ValueError:
        return False


def alexa_base_url(hass: HomeAssistant, override: str | None) -> str | None:
    """Find the HTTPS base URL reachable by Alexa."""
    try:
        url = override or get_url(
            hass, prefer_external=True, allow_internal=False, require_ssl=True,
        )
    except NoURLAvailableError:
        return None
    return url.rstrip("/") if valid_external_url(url) else None


def _local_source(www: Path, source: str) -> tuple[Path, str]:
    root = www.resolve()
    if source.startswith("/local/"):
        path = root / unquote(urlsplit(source).path.removeprefix("/local/"))
    elif source.startswith("/config/www/"):
        path = root / source.removeprefix("/config/www/")
    else:
        path = root / source
    resolved = path.resolve()
    relative = resolved.relative_to(root)
    if not resolved.is_file():
        raise FileNotFoundError("Recording does not exist under the Home Assistant www folder")
    return resolved, f"/local/{quote(relative.as_posix())}"


def local_media_file(media_dirs: dict[str, str], source: str) -> Path:
    """Resolve a local Media Source recording within its configured media directory."""
    key, _, relative = source.removeprefix("media-source://media_source/").partition("/")
    if key not in media_dirs:
        raise FileNotFoundError("The recording's media directory is unavailable")
    root = Path(media_dirs[key]).resolve()
    path = (root / relative).resolve()
    path.relative_to(root)
    if not path.is_file():
        raise FileNotFoundError("Recording does not exist in the configured media directory")
    return path


async def generic_url(hass: HomeAssistant, source: str, target: str | None = None) -> str:
    """Resolve a configured recording to a URL a generic player can fetch."""
    if urlsplit(source).scheme in {"http", "https"}:
        return source
    if source.startswith("media-source://"):
        if source.startswith("media-source://media_source/"):
            await hass.async_add_executor_job(local_media_file, hass.config.media_dirs, source)
        media = await media_source.async_resolve_media(hass, source, target)
        return async_process_play_media_url(hass, media.url)
    _, local_url = await hass.async_add_executor_job(
        _local_source, Path(hass.config.path("www")), source,
    )
    return f"{get_url(hass, prefer_external=False).rstrip('/')}{local_url}"


async def _run_ffmpeg(args: list[str], *, timeout: int = 180) -> None:
    process = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except (TimeoutError, asyncio.CancelledError):
        with suppress(ProcessLookupError):
            process.kill()
        await process.communicate()
        raise
    if process.returncode:
        raise ValueError(stderr.decode(errors="replace").strip()[-400:])


async def _download(hass: HomeAssistant, url: str, path: Path) -> None:
    session = async_get_clientsession(hass)
    async with session.get(url, timeout=ClientTimeout(total=600, sock_read=30)) as response:
        response.raise_for_status()
        if (response.content_length or 0) > _MAX_DOWNLOAD_BYTES:
            raise ValueError(f"Recording exceeds the {_MAX_DOWNLOAD_MIB} MiB download limit")
        target = await hass.async_add_executor_job(path.open, "wb")
        try:
            received = 0
            async for chunk in response.content.iter_chunked(256 * 1024):
                received += len(chunk)
                if received > _MAX_DOWNLOAD_BYTES:
                    raise ValueError(f"Recording exceeds the {_MAX_DOWNLOAD_MIB} MiB download limit")
                await hass.async_add_executor_job(target.write, chunk)
        finally:
            await hass.async_add_executor_job(target.close)


def _wav_duration(path: Path) -> float:
    with wave.open(str(path)) as audio:
        return audio.getnframes() / audio.getframerate()


def _atomic_write(path: Path, data: bytes) -> None:
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp_path = Path(temp.name)
        try:
            temp.write(data)
            temp.close()
            temp_path.replace(path)
        finally:
            temp_path.unlink(missing_ok=True)


def _publish_part(cache: Path, stem: str, part: Path, index: int, duration: float) -> Part:
    data = part.read_bytes()
    name = f"{Path(hashed_name(stem, data)).stem}_{index:02}.mp3"
    if not (cache / name).is_file():
        _atomic_write(cache / name, data)
    return Part(name, ceil(duration))


def _write_manifest(cache: Path, entry_id: str, tracks: Manifest) -> None:
    path = cache / "manifest.json"
    prefix = f"{entry_id}/"
    try:
        manifest = manifest_from_json(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, TypeError, AttributeError):
        manifest = {}
    manifest = {key: parts for key, parts in manifest.items() if not key.startswith(prefix)}
    manifest.update({f"{prefix}{key}": parts for key, parts in tracks.items()})
    _atomic_write(path, manifest_to_json(manifest).encode())


async def _prepare_track(
    hass: HomeAssistant, cache: Path, stem: str, source: str, lead_in: float,
) -> list[Part]:
    work = Path(await hass.async_add_executor_job(mkdtemp))
    try:
        if urlsplit(source).scheme in {"http", "https"}:
            src = work / "source"
            await _download(hass, source, src)
        elif source.startswith("media-source://media_source/"):
            src = await hass.async_add_executor_job(local_media_file, hass.config.media_dirs, source)
        elif source.startswith("media-source://"):
            src = work / "source"
            await _download(hass, await generic_url(hass, source), src)
        else:
            src, _ = await hass.async_add_executor_job(
                _local_source, Path(hass.config.path("www")), source,
            )
        wav = work / "normalized.wav"
        await _run_ffmpeg(ffmpeg_normalize_cmd(str(src), str(wav), lead_in=lead_in), timeout=1800)
        duration = await hass.async_add_executor_job(_wav_duration, wav)
        parts = []
        for index, (start, length) in enumerate(split_plan(duration), start=1):
            mp3 = work / "part.mp3"
            await _run_ffmpeg(ffmpeg_encode_part_cmd(str(wav), str(mp3), start, length))
            parts.append(await hass.async_add_executor_job(
                _publish_part, cache, stem, mp3, index, length,
            ))
        return parts
    finally:
        await hass.async_add_executor_job(rmtree, work, True)


async def prepare_audio(
    hass: HomeAssistant, entry_id: str | None, sources: dict[str, tuple[str, float]],
    manifest_lock: asyncio.Lock, *,
    on_prepared: Callable[[tuple[str, float], list[Part]], None] | None = None,
    prepared: dict[tuple[str, float], list[Part]] | None = None,
) -> dict[tuple[str, float], list[Part]]:
    """Convert each distinct source and lead-in, then publish the entry's manifest."""
    tracks: Manifest = {}
    converted: dict[tuple[str, float], list[Part]] = {}
    if not sources:
        return converted
    cache = Path(hass.config.path(*CACHE_PATH))
    try:
        await hass.async_add_executor_job(cache.mkdir, 0o755, True, True)
        await _run_ffmpeg(["ffmpeg", "-version"])
    except FileNotFoundError:
        _LOGGER.error("Echo speakers are unavailable for Azan: ffmpeg was not found")
        return converted
    except (OSError, ValueError, TimeoutError) as err:
        _LOGGER.error("Could not initialize the Azan Echo cache: %s", err)
        return converted
    for key, source in sources.items():
        if source not in converted:
            if prepared and prepared.get(source):
                converted[source] = prepared[source]
            else:
                try:
                    converted[source] = await _prepare_track(hass, cache, key, *source)
                except (OSError, ValueError, ClientError, TimeoutError, wave.Error, EOFError,
                        media_source.Unresolvable, HomeAssistantError) as err:
                    _LOGGER.error("Could not prepare Echo audio for %s: %s", key, type(err).__name__)
                    converted[source] = []
            if on_prepared:
                on_prepared(source, converted[source])
        if converted[source]:
            tracks[key] = converted[source]
    if entry_id is None:
        return converted
    try:
        async with manifest_lock:
            await hass.async_add_executor_job(_write_manifest, cache, entry_id, tracks)
    except OSError as err:
        _LOGGER.warning("Could not write the Azan Echo manifest: %s", err)
    return converted


class Player:
    """Actions shared by both media player transports."""

    def __init__(self, hass: HomeAssistant, entity_id: str) -> None:
        self.hass = hass
        self.entity_id = entity_id

    def state(self) -> State | None:
        """Read the current media player state."""
        return self.hass.states.get(self.entity_id)

    def supports_volume(self) -> bool:
        """Check volume support, allowing players that expose no feature attribute."""
        state = self.state()
        features = state.attributes.get("supported_features") if state else None
        return features is None or bool(features & MediaPlayerEntityFeature.VOLUME_SET)

    def volume(self) -> float | None:
        """Read the current volume if the media player exposes it."""
        state = self.state()
        level = state.attributes.get("volume_level") if state else None
        return float(level) if isinstance(level, (float, int)) and 0 <= level <= 1 else None

    async def wait_available(self, seconds: float) -> bool:
        """Wait for an entity to exist and to leave unavailable or unknown."""
        def available(state: State | None) -> bool:
            return state is not None and state.state not in _OFFLINE

        if available(self.state()):
            return True
        if seconds <= 0:
            return False
        ready = asyncio.get_running_loop().create_future()

        @callback
        def changed(event: Event) -> None:
            if not ready.done() and available(event.data["new_state"]):
                ready.set_result(True)

        cancel = async_track_state_change_event(self.hass, [self.entity_id], changed)
        try:
            return await asyncio.wait_for(ready, timeout=seconds)
        except TimeoutError:
            return available(self.state())
        finally:
            cancel()

    async def _media_service(self, service: str, **data: object) -> None:
        await self.hass.services.async_call(
            "media_player", service, {"entity_id": self.entity_id, **data}, blocking=True,
        )

    async def set_volume(self, volume: float) -> None:
        """Set an already validated Home Assistant volume level."""
        await self._media_service("volume_set", volume_level=volume)

    async def stop(self) -> None:
        """Ask the player to stop its current clip."""
        await self._media_service("media_stop")


class AlexaPlayer(Player):
    """Play Echo audio as SSML through Alexa Media Player."""

    async def _notify(self, message: str, **data: str) -> None:
        await self.hass.services.async_call(
            "notify", "alexa_media",
            {"message": message, "target": [self.entity_id], "data": data}, blocking=True,
        )

    async def play(self, parts: list[Part], base_url: str, volume: float | None, chime: bool) -> None:
        """Set volume and send each part only after the preceding part ends."""
        if volume is not None:
            await self.set_volume(volume)
        if chime:
            await self._notify(ssml_chime(), type="announce", method="speak")
            # Echo needs the chime to finish or it clips the start of the next clip.
            await asyncio.sleep(2.5)
        for part in parts:
            url = f"{base_url}{CACHE_URL_PATH}/{part.file}"
            await self._notify(ssml_audio(url), type="tts")
            await asyncio.sleep(part.seconds + 1)


class GenericPlayer(Player):
    """Play an original audio recording through the media player domain."""

    async def play(self, url: str, volume: float | None, *, timeout: float = 600) -> bool:
        """Report success only after observing playback start and finish."""
        if volume is not None and self.supports_volume():
            await self.set_volume(volume)
        # No announce mode: several players (e.g. Sonos) never report "playing" for
        # announcements, so the dua could start before the azan has finished.
        loop = asyncio.get_running_loop()
        started = loop.create_future()
        finished = loop.create_future()

        @callback
        def observe(current: State | None) -> None:
            playing = current is not None and current.state == STATE_PLAYING
            if playing and not started.done():
                started.set_result(None)
            elif not playing and started.done() and not finished.done():
                finished.set_result(None)

        @callback
        def changed(event: Event) -> None:
            observe(event.data["new_state"])

        cancel: Callable[[], None] = async_track_state_change_event(
            self.hass, [self.entity_id], changed,
        )
        try:
            async with asyncio.timeout(timeout):
                await self._media_service(
                    "play_media", media_content_id=url, media_content_type="music",
                )
                observe(self.state())
                try:
                    await asyncio.wait_for(asyncio.shield(started), timeout=10)
                except TimeoutError:
                    _LOGGER.debug("%s did not report playing after Azan was sent", self.entity_id)
                    return False
                await finished
        except TimeoutError:
            _LOGGER.warning("Timed out waiting for %s to finish Azan audio", self.entity_id)
            return False
        finally:
            cancel()
        return True
