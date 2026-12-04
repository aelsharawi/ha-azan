"""Schedule prayer events, coordinate speakers, and recover interrupted playback."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from functools import partial
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_call_later,
    async_track_point_in_time,
    async_track_time_change,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import hijri, recovery
from .audio import Part
from .const import (
    DEFAULT_VOLUME,
    DEFAULT_WAIT_SECONDS,
    DOMAIN,
    EVENT_AZAN,
    EVENT_SPEAKER_UNAVAILABLE,
    PRAYER_CLIP_KINDS,
    RAMADAN_SOURCE_KEYS,
    RECOVERY_DELAY_SECONDS,
    ClipKind,
    Speaker,
    source_key,
)
from .player import AlexaPlayer, GenericPlayer, Player, alexa_base_url, generic_url, prepare_audio
from .prayer_times import PRAYERS, Method, compute_times, next_prayer
from .schedule import DEFAULT_REMINDER_MINUTES, Event, PrayerSettings, build_events, due_events

_LOGGER = logging.getLogger(__name__)
_REMINDER_KINDS = ("reminder", "suhoor")


@dataclass
class Playback:
    """The prepared speakers and formats for one clip."""

    speakers: list[Speaker] = field(default_factory=list)
    generic_url: str | None = None
    alexa_base: str | None = None
    parts: list[Part] = field(default_factory=list)

    def estimated_seconds(self) -> int:
        """Estimate the end of the clip until players report completion."""
        echo_seconds = sum(part.seconds + 1 for part in self.parts) + 1 if self.parts else 0
        has_generic = any(speaker["type"] == "generic" for speaker in self.speakers)
        generic_seconds = 180 if has_generic else 0
        return max(echo_seconds, generic_seconds)


type AzanConfigEntry = ConfigEntry[AzanCoordinator]


class AzanCoordinator:
    """Own the timers, state and playback lock for one prayer location."""

    def __init__(
        self, hass: HomeAssistant, entry: AzanConfigEntry, manifest_lock: asyncio.Lock,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.options = entry.options
        self.speakers: list[Speaker] = self.options.get("speakers", [])
        self.enabled = dict.fromkeys(PRAYERS, True)
        self.reminders = dict.fromkeys(PRAYERS, True)
        self.muted = False
        self.signal = f"{DOMAIN}_{entry.entry_id}_times"
        self.today: dict[str, datetime] = {}
        self.tomorrow: dict[str, datetime] = {}
        self.hijri_date: hijri.HijriDate | None = None
        self.hijri_adjustment = int(self.options.get("hijri_adjustment", 0))
        self.ramadan_enabled = self.options.get("ramadan_enabled", True)
        self.next: tuple[str, datetime] | None = None
        self.tz: ZoneInfo
        self._date: date
        self._yesterday: dict[str, datetime] = {}
        self._manifest_lock = manifest_lock
        self._lock = asyncio.Lock()
        self._store_lock = asyncio.Lock()
        self._stop_lock = asyncio.Lock()
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self._state: dict[str, Any] = {
            "busy": False, "playing": None, "pending_dua": None,
            "saved_volumes": {}, "last_handled": {},
        }
        self._recovery_ready = asyncio.Event()
        self._prep: asyncio.Task[dict[tuple[str, float], list[Part]]] | None = None
        self._active: asyncio.Task[None] | None = None
        self._tasks: set[asyncio.Task[Any]] = set()
        self._listeners: list[Callable[[], None]] = []
        self._alarm: Callable[[], None] | None = None
        self._midnight: Callable[[], None] | None = None
        self._recovery_timer: Callable[[], None] | None = None
        self._generation = 0
        self._running = False
        self._stopping = False

    async def async_initialize(self) -> None:
        """Load the zone and durable state before the entity platforms start."""
        self.tz = await self.hass.async_add_executor_job(ZoneInfo, self.entry.data["time_zone"])
        if saved := await self._store.async_load():
            self._state.update(saved)
        if not (self._state["busy"] or self._state["pending_dua"]):
            self._recovery_ready.set()
        self._compute(dt_util.utcnow())

    @callback
    def async_start(self) -> None:
        """Start the timers after the switches have restored their state."""
        self._running = True
        self._compute(dt_util.utcnow())
        self.async_reschedule()
        if self.tz.key == self.hass.config.time_zone:
            self._listeners.append(async_track_time_change(
                self.hass, self._refresh, hour=0, minute=0, second=5,
            ))
        else:
            self._schedule_location_midnight()

        if any(speaker["type"] == "alexa" for speaker in self.speakers):
            sources = {
                f"{prayer}_{kind}": (source, self._lead_in(kind))
                for prayer in PRAYERS for kind in PRAYER_CLIP_KINDS
                if (source := self.options.get(source_key(prayer, kind)))
            }
            sources.update({
                key: (source, self._lead_in(kind))
                for (_, kind), key in RAMADAN_SOURCE_KEYS.items()
                if (source := self.options.get(key))
            })
            if (pending := self._state["pending_dua"]) and pending.get("dua"):
                sources["pending_dua"] = (pending["dua"], 0)
            self._prep = self._background(
                prepare_audio(self.hass, self.entry.entry_id, sources, self._manifest_lock),
                "prepare Echo clips",
            )
        self._listeners.append(async_at_started(self.hass, self._on_started))

    @callback
    def _background(self, coro: Coroutine[Any, Any, Any], label: str) -> asyncio.Task[Any]:
        task = self.entry.async_create_background_task(self.hass, coro, f"{DOMAIN}: {label}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    @callback
    def _on_started(self, hass: HomeAssistant) -> None:
        self._recovery_timer = async_call_later(hass, RECOVERY_DELAY_SECONDS, self._on_recovery)

    @callback
    def _on_recovery(self, _: datetime) -> None:
        self._recovery_timer = None
        if self._running:
            self._background(self._recover(), "restart recovery")

    def _compute(self, now: datetime) -> None:
        self._date = now.astimezone(self.tz).date()
        try:
            self.hijri_date = hijri.to_hijri(self._date, self.hijri_adjustment)
        except ValueError:
            self.hijri_date = None
        data = self.entry.data
        method = data["method"]
        if method == "custom":
            method = Method("Custom", data["fajr_angle"], data["isha_angle"], None)
        calculate = partial(
            compute_times, lat=data["latitude"], lon=data["longitude"], tz=self.tz,
            method=method, school=data["school"], high_lat=data["high_lat"],
            offsets={prayer: int(self.options.get(f"{prayer}_offset", 0)) for prayer in PRAYERS},
        )
        yesterday = self._date - timedelta(days=1)
        tomorrow = self._date + timedelta(days=1)
        self._yesterday = calculate(yesterday, ramadan=self._is_ramadan(yesterday))
        self.today = calculate(self._date, ramadan=self._is_ramadan(self._date))
        self.tomorrow = calculate(tomorrow, ramadan=self._is_ramadan(tomorrow))
        self._update_next(now)

    def _is_ramadan(self, day: date) -> bool:
        try:
            return hijri.is_ramadan(day, self.hijri_adjustment)
        except ValueError:
            # Keep prayer calculations and playback available beyond the calendar data.
            return False

    def _update_next(self, now: datetime) -> None:
        self.next = min(
            (result for _, times in self._days if (result := next_prayer(times, now))),
            key=lambda result: result[1].timestamp(), default=None,
        )

    @property
    def _days(self) -> tuple[tuple[date, dict[str, datetime]], ...]:
        return (
            (self._date - timedelta(days=1), self._yesterday),
            (self._date, self.today),
            (self._date + timedelta(days=1), self.tomorrow),
        )

    @property
    def _timing(self) -> dict[str, PrayerSettings]:
        timing: dict[str, PrayerSettings] = {
            prayer: {
                "enabled": self.enabled[prayer], "reminder_enabled": self.reminders[prayer],
                "reminder_minutes": int(self.options.get(
                    f"{prayer}_reminder_minutes", DEFAULT_REMINDER_MINUTES,
                )),
            }
            for prayer in PRAYERS
        }
        if self.ramadan_enabled and self.options.get(source_key("fajr", "suhoor")):
            timing["fajr"]["suhoor_reminder_minutes"] = int(self.options.get(
                "ramadan_suhoor_reminder_minutes", 0,
            ))
        return timing

    def _day_events(
        self, day: date, times: dict[str, datetime], timing: dict[str, PrayerSettings],
    ) -> list[Event]:
        return build_events(times, {
            **timing, "fajr": {**timing["fajr"], "is_ramadan": self._is_ramadan(day)},
        })

    @callback
    def _refresh(self, _: datetime) -> None:
        now = dt_util.utcnow()
        self._compute(now)
        self.async_reschedule(now)
        async_dispatcher_send(self.hass, self.signal)

    @callback
    def _schedule_location_midnight(self) -> None:
        tomorrow = dt_util.utcnow().astimezone(self.tz).date() + timedelta(days=1)
        when = datetime.combine(tomorrow, time(second=5), self.tz)
        self._midnight = async_track_point_in_time(self.hass, self._location_midnight, when)

    @callback
    def _location_midnight(self, now: datetime) -> None:
        self._midnight = None
        if self._running:
            self._refresh(now)
            self._schedule_location_midnight()

    @callback
    def async_reschedule(self, now: datetime | None = None) -> None:
        """Rearm the next event and sensor update when an option or switch changes."""
        if not self._running:
            return
        if self._alarm is not None:
            self._alarm()
            self._alarm = None
        now = now or dt_util.utcnow()
        timing = self._timing
        events = due_events(
            [event for day, times in self._days for event in self._day_events(day, times, timing)],
            now,
        )
        self._update_next(now)
        points = [event.when.timestamp() for event in events]
        if self.next:
            points.append(self.next[1].timestamp())
        if points:
            when = min(points)
            at_time = [event for event in events if event.when.timestamp() == when]
            at_time.sort(key=lambda event: ("azan", "suhoor", "reminder").index(event.kind))
            self._alarm = async_track_point_in_time(
                self.hass, partial(self._on_alarm, at_time), datetime.fromtimestamp(when, UTC),
            )

    @callback
    def _on_alarm(self, events: list[Event], when: datetime) -> None:
        self._alarm = None
        if not self._running:
            return
        now = max(dt_util.utcnow(), when.astimezone(UTC) + timedelta(microseconds=1))
        self.async_reschedule(now)
        async_dispatcher_send(self.hass, self.signal)
        for event in events:
            self._background(self._scheduled(event, self._generation), f"scheduled {event.kind}")

    async def _save(self) -> None:
        async with self._store_lock:
            await self._store.async_save({
                **self._state,
                "saved_volumes": dict(self._state["saved_volumes"]),
                "last_handled": dict(self._state["last_handled"]),
            })

    def _handled(self, event: Event) -> bool:
        marker = self._state["last_handled"].get(f"{event.prayer}:{event.kind}")
        return marker == event.when.astimezone(UTC).isoformat()

    def _mark_handled(self, event: Event) -> None:
        self._state["last_handled"][f"{event.prayer}:{event.kind}"] = (
            event.when.astimezone(UTC).isoformat()
        )

    def _enabled(self, prayer: str, kind: ClipKind, *, automatic: bool = True) -> bool:
        if not automatic:
            # Manual tests and actions always play; mute only affects automatic playback.
            return True
        return (
            not self.muted
            and (kind == "dua" or (
                self.enabled[prayer] and (kind != "reminder" or self.reminders[prayer])
            ))
        )

    async def _scheduled(self, event: Event, generation: int) -> None:
        await self._recovery_ready.wait()
        if not self._running or self._stopping or generation != self._generation:
            return
        if event.kind in _REMINDER_KINDS and self._lock.locked():
            self._mark_handled(event)
            await self._save()
            return
        async with self._lock:
            if not self._running or self._stopping or generation != self._generation:
                return
            if self._handled(event):
                return
            self._mark_handled(event)
            await self._save()
            if generation == self._generation and self._enabled(event.prayer, event.kind):
                dua = (self.options.get(source_key(event.prayer, "dua"))
                       if event.kind == "azan" else None)
                ramadan_dua = None
                if (
                    event.kind == "azan" and self.ramadan_enabled
                    and (key := RAMADAN_SOURCE_KEYS.get((event.prayer, "ramadan_dua")))
                    and self._is_ramadan(event.when.astimezone(self.tz).date())
                ):
                    ramadan_dua = self.options.get(key)
                await self._launch(
                    event.prayer, event.kind, self.speakers, generation,
                    dua=dua, ramadan_dua=ramadan_dua, automatic=True,
                )

    async def async_play(
        self, prayer: str, kind: ClipKind, targets: set[str] | None = None,
    ) -> None:
        """Play one manually requested recording."""
        generation = self._generation
        if not self._running or self._stopping or self._lock.locked():
            return
        if not self._recovery_ready.is_set():
            # Restore durable volume snapshots before a manual request can replace them.
            await self._recovery_ready.wait()
        if not self._running or generation != self._generation or self._lock.locked():
            return
        speakers = [speaker for speaker in self.speakers
                    if targets is None or speaker["entity_id"] in targets]
        async with self._lock:
            await self._launch(prayer, kind, speakers, generation)

    async def _launch(
        self, prayer: str, kind: ClipKind, speakers: list[Speaker], generation: int, *,
        source: str | None = None, dua: str | None = None, ramadan_dua: str | None = None,
        automatic: bool = False, replay: bool = False, delay: float = 0,
    ) -> None:
        task = self._background(
            self._sequence(
                prayer, kind, speakers, source, dua, ramadan_dua, automatic, replay, delay,
            ),
            f"play {prayer} {kind}",
        )
        self._active = task
        try:
            await task
        except asyncio.CancelledError:
            if generation == self._generation:
                raise
        finally:
            self._active = None

    @staticmethod
    def _lead_in(kind: ClipKind) -> float:
        return 0.7 if kind in _REMINDER_KINDS else 0

    def _player(self, speaker: Speaker) -> Player:
        cls = AlexaPlayer if speaker["type"] == "alexa" else GenericPlayer
        return cls(self.hass, speaker["entity_id"])

    async def _notify_failure(
        self, speaker: Speaker, prayer: str, kind: ClipKind, reason: str,
    ) -> None:
        entity_id = speaker["entity_id"]
        message = f"Azan not played: {entity_id} {reason}"
        _LOGGER.warning("%s (%s %s)", message, prayer, kind)
        if reason == "offline":
            self.hass.bus.async_fire(EVENT_SPEAKER_UNAVAILABLE, {
                "prayer": prayer, "kind": kind,
                "entry_id": self.entry.entry_id, "speaker": entity_id,
            })
        if service := self.options.get("notify_service"):
            try:
                await self.hass.services.async_call(
                    "notify", service.removeprefix("notify."), {"message": message}, blocking=True,
                )
            except HomeAssistantError as err:
                _LOGGER.warning("Could not send Azan failure notification: %s", err)

    async def _prepare_playback(
        self, speakers: list[Speaker], prayer: str, kind: ClipKind, source: str,
    ) -> Playback:
        playback = Playback()
        if any(speaker["type"] == "generic" for speaker in speakers):
            try:
                playback.generic_url = await generic_url(self.hass, source)
            except (OSError, ValueError, HomeAssistantError) as err:
                _LOGGER.warning("Could not resolve audio for %s %s: %s", prayer, kind, err)
        if any(speaker["type"] == "alexa" for speaker in speakers):
            playback.alexa_base = alexa_base_url(self.hass, self.options.get("external_base_url"))
            if playback.alexa_base and self._prep:
                converted = await asyncio.shield(self._prep)
                playback.parts = converted.get((source, self._lead_in(kind)), [])
        for speaker in speakers:
            if speaker["type"] == "alexa":
                ready = playback.alexa_base and playback.parts
            else:
                ready = playback.generic_url
            if ready:
                playback.speakers.append(speaker)
            else:
                await self._notify_failure(speaker, prayer, kind, "audio unavailable")
        return playback

    async def _play_on_speaker(
        self, speaker: Speaker, playback: Playback, prayer: str, kind: ClipKind,
    ) -> str | None:
        prayer_volume = self.options.get(f"{prayer}_volume", DEFAULT_VOLUME)
        volume = speaker.get("volume_override", prayer_volume)
        player = self._player(speaker)
        try:
            if isinstance(player, AlexaPlayer):
                assert playback.alexa_base
                await player.play(
                    playback.parts, playback.alexa_base, volume, kind in _REMINDER_KINDS,
                )
            else:
                assert isinstance(player, GenericPlayer) and playback.generic_url
                await player.play(playback.generic_url, volume)
        except (HomeAssistantError, OSError, ValueError, TimeoutError) as err:
            _LOGGER.debug("Playback service failed for %s: %s", speaker["entity_id"], err)
            await self._notify_failure(speaker, prayer, kind, "playback failed")
            return None
        return speaker["entity_id"]

    def _event(self, prayer: str, kind: ClipKind, phase: str) -> None:
        self.hass.bus.async_fire(EVENT_AZAN, {
            "entry_id": self.entry.entry_id, "prayer": prayer, "kind": kind, "phase": phase,
        })

    async def _restore_volumes(self) -> None:
        saved = self._state["saved_volumes"]

        async def restore(entity_id: str, volume: float) -> None:
            player = Player(self.hass, entity_id)
            if not await player.wait_available(0):
                return
            try:
                async with asyncio.timeout(10):
                    await player.set_volume(volume)
            except (HomeAssistantError, OSError, ValueError, TimeoutError) as err:
                _LOGGER.warning("Could not restore Azan volume for %s: %s", entity_id, err)
            else:
                saved.pop(entity_id, None)

        await asyncio.gather(*(restore(entity, volume) for entity, volume in saved.items()))

    async def _stop_speakers(self, speakers: list[Speaker]) -> None:
        async def stop(speaker: Speaker) -> None:
            try:
                async with asyncio.timeout(10):
                    await self._player(speaker).stop()
            except (HomeAssistantError, OSError, ValueError, TimeoutError) as err:
                _LOGGER.debug("Could not stop Azan on %s: %s", speaker["entity_id"], err)

        await asyncio.gather(*(stop(speaker) for speaker in speakers))

    async def _sequence(
        self, prayer: str, kind: ClipKind, speakers: list[Speaker], source: str | None,
        dua: str | None, ramadan_dua: str | None, automatic: bool, replay: bool, delay: float,
    ) -> None:
        try:
            if delay:
                await asyncio.sleep(delay)
            if not self._enabled(prayer, kind, automatic=automatic):
                return
            recording = source or self.options.get(source_key(prayer, kind))
            if not recording or not speakers:
                return
            if ramadan_dua:
                await self._clip(prayer, "ramadan_dua", speakers, ramadan_dua, None, automatic, False)
            successful = await self._clip(prayer, kind, speakers, recording, dua, automatic, replay)
            if dua and successful and not self.muted:
                await self._clip(
                    prayer, "dua", [speaker for speaker in speakers
                                    if speaker["entity_id"] in successful], dua,
                    None, automatic, False,
                )
        except asyncio.CancelledError:
            if not self._stopping:
                # Preserve the durable snapshot when Home Assistant is shutting down.
                raise
            self._state["pending_dua"] = None
            await self._save()
            raise
        finally:
            if self._state["pending_dua"] and not self._state["playing"]:
                # An undispatched dua can remain after a shutdown between the two clips.
                task = asyncio.current_task()
                if self._stopping or task is None or not task.cancelling():
                    self._state["pending_dua"] = None
                    await self._save()

    async def _clip(
        self, prayer: str, kind: ClipKind, speakers: list[Speaker], source: str,
        dua: str | None, automatic: bool, replay: bool,
    ) -> set[str]:
        playback = await self._prepare_playback(speakers, prayer, kind, source)
        dispatched: list[Speaker] = []
        started = False
        timeout = float(self.options.get("wait_for_speaker_seconds", DEFAULT_WAIT_SECONDS))

        async def dispatch(speaker: Speaker) -> str | None:
            nonlocal started
            player = self._player(speaker)
            if not await player.wait_available(timeout):
                await self._notify_failure(speaker, prayer, kind, "offline")
                return None
            if not self._enabled(prayer, kind, automatic=automatic):
                return None
            first = self._state["playing"] is None
            if first:
                now = dt_util.utcnow()
                self._state["busy"] = True
                self._state["playing"] = {
                    "prayer": prayer, "kind": kind, "started": now.isoformat(),
                    "automatic": automatic, "replayed": replay,
                }
                self._state["pending_dua"] = {
                    "prayer": prayer, "dua": dua,
                    "due": (now + timedelta(seconds=playback.estimated_seconds())).isoformat(),
                } if dua else None
            if (
                self.options.get("restore_volume", True)
                and player.supports_volume()
                and (volume := player.volume()) is not None
            ):
                self._state["saved_volumes"].setdefault(player.entity_id, volume)
            await self._save()
            if first:
                self._event(prayer, kind, "start")
                started = True
            dispatched.append(speaker)
            return await self._play_on_speaker(speaker, playback, prayer, kind)

        try:
            async with asyncio.TaskGroup() as group:
                tasks = [group.create_task(dispatch(speaker)) for speaker in playback.speakers]
            successful = {result for task in tasks if (result := task.result())}
            if started:
                await self._finish_clip(prayer, kind, bool(dua and successful), emit_end=True)
        except asyncio.CancelledError:
            if self._stopping and (started or self._state["playing"]):
                await self._stop_speakers(dispatched)
                await self._finish_clip(prayer, kind, False, emit_end=started)
            raise
        except Exception:
            if started or self._state["playing"]:
                await self._finish_clip(prayer, kind, False, emit_end=started)
            raise
        return successful

    async def _finish_clip(
        self, prayer: str, kind: ClipKind, keep_dua: bool, *, emit_end: bool,
    ) -> None:
        self._state["playing"] = None
        if keep_dua:
            self._state["pending_dua"]["due"] = dt_util.utcnow().isoformat()
        else:
            self._state["pending_dua"] = None
        # Save completion before any volume restoration service can delay it.
        await self._save()
        await self._restore_volumes()
        self._state["busy"] = bool(self._state["saved_volumes"])
        await self._save()
        if emit_end:
            self._event(prayer, kind, "end")

    async def _recover(self) -> None:
        try:
            async with self._lock:
                if not self._running or self._stopping:
                    return
                await self._recover_locked()
        finally:
            self._recovery_ready.set()

    async def _recover_locked(self) -> None:
        generation = self._generation
        now = dt_util.utcnow()
        times = dict(self.today)
        timing = self._timing
        reminder_events = {}
        enabled = {prayer: options["enabled"] for prayer, options in timing.items()}
        reminders = dict.fromkeys(PRAYERS, False)
        minutes = {prayer: options["reminder_minutes"] for prayer, options in timing.items()}
        for day, day_times in self._days:
            for event in self._day_events(day, day_times, timing):
                age = (now - event.when.astimezone(UTC)).total_seconds()
                if event.kind == "azan" and 0 <= age <= 360:
                    times[event.prayer] = event.when
                elif event.kind == "reminder" and 0 <= age <= 240 and not self._handled(event):
                    reminder_events[event.prayer] = event
                    reminders[event.prayer] = True
                    times[event.prayer] = day_times[event.prayer]
        playing = self._state["playing"] or {}
        state = self._state
        ignored = not playing.get("automatic", True) or playing.get("replayed", False)
        if ignored:
            state = {**state, "playing": None}
        actions = recovery.decide(state, now, times, enabled, reminders, minutes)
        if any(action.kind == "restore_volumes" for action in actions):
            await self._restore_volumes()
        action = next((action for action in actions if action.prayer), None)
        if action and action.kind == "play_reminder" and action.prayer in reminder_events:
            self._mark_handled(reminder_events[action.prayer])
        self._state["playing"] = None
        self._state["busy"] = bool(self._state["saved_volumes"])
        if not action or self.muted or action.kind == "play_reminder":
            self._state["pending_dua"] = None
        await self._save()
        if not action or self.muted or action.prayer is None or generation != self._generation:
            return
        prayer = action.prayer
        if action.kind == "replay_azan":
            event = Event(times[prayer], prayer, "azan")
            self._mark_handled(event)
            dua = action.dua
            if playing.get("kind") == "ramadan_dua":
                dua = self.options.get(source_key(prayer, "dua"))
            await self._launch(prayer, "azan", self.speakers, generation, dua=dua,
                               automatic=True, replay=True)
        elif action.kind == "play_dua":
            await self._launch(prayer, "dua", self.speakers, generation,
                               source=action.dua, automatic=True, delay=action.delay_seconds)
        elif action.kind == "play_reminder":
            await self._launch(prayer, "reminder", self.speakers, generation, automatic=True)

    async def async_stop(self) -> None:
        """Stop this entry's current sequence and invalidate queued playback."""
        async with self._stop_lock:
            self._stopping = True
            self._generation += 1
            try:
                if self._active is not None:
                    self._active.cancel()
                    await asyncio.gather(self._active, return_exceptions=True)
                if self._state["playing"] or self._state["pending_dua"]:
                    self._state["playing"] = None
                    self._state["pending_dua"] = None
                    self._state["busy"] = bool(self._state["saved_volumes"])
                    await self._save()
            finally:
                self._stopping = False

    async def async_close(self) -> None:
        """Remove timers and finish playback cleanup when unloading the entry."""
        self._running = False
        for cancel in [*self._listeners, self._alarm, self._midnight, self._recovery_timer]:
            if cancel is not None:
                cancel()
        await self.async_stop()
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
