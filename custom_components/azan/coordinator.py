"""Schedule prayer events, coordinate speakers, and recover interrupted playback."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from functools import partial
from math import ceil
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_SERVICE_REGISTERED, EVENT_SERVICE_REMOVED
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_point_in_time
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.helpers.translation import async_get_translations
from homeassistant.util import dt as dt_util

from . import hijri, recovery
from .audio import Part
from .const import (
    CONF_CONFIRMED_ECHO_URL,
    DEFAULT_RECITATION_VOLUME,
    DEFAULT_VOLUME,
    DEFAULT_WAIT_SECONDS,
    DOMAIN,
    EVENT_AZAN,
    EVENT_SPEAKER_UNAVAILABLE,
    JUMUAH_SOURCE_KEYS,
    RAMADAN_SOURCE_KEYS,
    RECOVERY_DELAY_SECONDS,
    ClipKind,
    Speaker,
    recording_source,
    source_key,
)
from .player import (
    AlexaPlayer,
    GenericPlayer,
    Player,
    alexa_base_url,
    generic_url,
    prayer_echo_sources,
    prepare_audio,
    take_staged_echo_audio,
)
from .prayer_times import PRAYERS, Method, compute_times, next_prayer
from .recitations import Recitation, RecitationEvent, build_recitation_events, from_options
from .repairs import AzanRepairs
from .schedule import (
    DEFAULT_REMINDER_MINUTES,
    Event,
    PrayerSettings,
    build_events,
    due_events,
    is_jumuah,
)

_LOGGER = logging.getLogger(__name__)
_PRAYER_REMINDER_KINDS = ("reminder", "jumuah_reminder")
_REMINDER_KINDS = (*_PRAYER_REMINDER_KINDS, "suhoor")
_EVENT_PRIORITY = ("azan", "suhoor", "jumuah_reminder", "reminder", "recitation")
_RECITATION_TIMEOUT = 4 * 60 * 60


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
        has_generic = any(speaker["type"] != "alexa" for speaker in self.speakers)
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
        self.device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name=entry.title, entry_type=DeviceEntryType.SERVICE,
        )
        self.options = entry.options
        self.speakers: list[Speaker] = self.options.get("speakers", [])
        self.notifications_only = bool(self.options.get("notifications_only") and not self.speakers)
        self.enabled = dict.fromkeys(PRAYERS, True)
        self.reminders = dict.fromkeys(PRAYERS, True)
        self.recitations = {item.id: item for item in from_options(
            self.options.get("recitations", []),
        )}
        self.recitations_enabled = dict.fromkeys(self.recitations, True)
        self.muted = False
        self.signal = f"{DOMAIN}_{entry.entry_id}_times"
        self.today: dict[str, datetime] = {}
        self.tomorrow: dict[str, datetime] = {}
        self.hijri_date: hijri.HijriDate | None = None
        self.hijri_adjustment = int(self.options.get("hijri_adjustment", 0))
        self.ramadan_enabled = self.options.get("ramadan_enabled", True)
        self.next: tuple[str, datetime] | None = None
        self.next_recitation: RecitationEvent | None = None
        self.tz: ZoneInfo
        self._date: date
        self._yesterday: dict[str, datetime] = {}
        self._manifest_lock = manifest_lock
        self._repairs = AzanRepairs(hass, entry.entry_id)
        self._lock = asyncio.Lock()
        self._prayer_waiters = 0
        self._store_lock = asyncio.Lock()
        self._stop_lock = asyncio.Lock()
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self._state: dict[str, Any] = {
            "busy": False, "playing": None, "pending_dua": None,
            "saved_volumes": {}, "last_handled": {},
        }
        self._recovery_ready = asyncio.Event()
        self._echo_parts: dict[tuple[str, float], asyncio.Future[list[Part]]] = {}
        self._active: asyncio.Task[None] | None = None
        self._active_kind: ClipKind | None = None
        self._recitation_interrupted = False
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
        self._schedule_location_midnight()

        if any(speaker["type"] == "alexa" for speaker in self.speakers):
            sources = prayer_echo_sources(self.options)
            sources.update({
                key: (source, self._lead_in(kind))
                for (_, kind), key in {**RAMADAN_SOURCE_KEYS, **JUMUAH_SOURCE_KEYS}.items()
                if (source := self.options.get(key))
            })
            if (pending := self._state["pending_dua"]) and pending.get("dua"):
                sources["pending_dua"] = (pending["dua"], 0)
            sources.update({f"recitation_{item.id}": (item.source, 0)
                            for item in self.recitations.values()})
            loop = asyncio.get_running_loop()
            self._echo_parts = {source: loop.create_future() for source in sources.values()}
            self._background(self._prepare_echo(sources), "prepare Echo clips")
            self._listeners.extend(
                self.hass.bus.async_listen(event, self._alexa_service_updated)
                for event in (EVENT_SERVICE_REGISTERED, EVENT_SERVICE_REMOVED)
            )
        self._listeners.append(async_at_started(self.hass, self._on_started))
        self._listeners.append(self.hass.bus.async_listen(
            er.EVENT_ENTITY_REGISTRY_UPDATED, self._registry_updated,
        ))

    async def _prepare_echo(self, sources: dict[str, tuple[str, float]]) -> None:
        def ready(source: tuple[str, float], parts: list[Part]) -> None:
            future = self._echo_parts[source]
            if not future.done():
                future.set_result(parts)

        converted = {}
        try:
            staged = take_staged_echo_audio(self.hass, self.entry.unique_id)
            converted = await prepare_audio(
                self.hass, self.entry.entry_id, sources, self._manifest_lock, on_prepared=ready,
                **({"prepared": staged} if staged else {}),
            )
        finally:
            for source in self._echo_parts:
                ready(source, converted.get(source, []))

    @callback
    def _background(self, coro: Coroutine[Any, Any, Any], label: str) -> asyncio.Task[Any]:
        task = self.entry.async_create_background_task(self.hass, coro, f"{DOMAIN}: {label}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    @callback
    def _on_started(self, hass: HomeAssistant) -> None:
        self._recovery_timer = async_call_later(hass, RECOVERY_DELAY_SECONDS, self._on_recovery)
        self._background(self._check_repairs(), "check playback repairs")

    @callback
    def _registry_updated(self, event: Any) -> None:
        entity_id = event.data["entity_id"]
        previous_id = event.data.get("old_entity_id", entity_id)
        if any(speaker["entity_id"] in {entity_id, previous_id} for speaker in self.speakers):
            removed = previous_id if event.data["action"] == "remove" or previous_id != entity_id else None
            self._repairs.check_speakers(self.speakers, removed=removed)

    @callback
    def _alexa_service_updated(self, event: Any) -> None:
        if event.data["domain"] == "notify" and event.data["service"] == "alexa_media":
            self._repairs.check_alexa_service(True)

    async def _check_voices(self) -> None:
        await self._repairs.check_voices((
            *(value for key, value in self.options.items() if key.endswith("_source") and value),
            *(item.source for item in self.recitations.values()),
        ))

    async def _check_repairs(self) -> None:
        self._repairs.check_speakers(self.speakers)
        await self._check_voices()
        selected = any(speaker["type"] == "alexa" for speaker in self.speakers)
        await self._repairs.check_echo(
            selected,
            alexa_base_url(self.hass, self.options.get("external_base_url")) if selected else None,
            self.options.get(CONF_CONFIRMED_ECHO_URL),
        )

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
        yesterday = self._date - timedelta(days=1)
        tomorrow = self._date + timedelta(days=1)
        self._yesterday = self._calculate(yesterday)
        self.today = self._calculate(self._date)
        self.tomorrow = self._calculate(tomorrow)
        self._update_next(now)

    def _calculate(self, day: date) -> dict[str, datetime]:
        data = self.entry.data
        method = data["method"]
        if method == "custom":
            method = Method("Custom", data["fajr_angle"], data["isha_angle"], None)
        return compute_times(
            day, lat=data["latitude"], lon=data["longitude"], tz=self.tz,
            method=method, school=data["school"], high_lat=data["high_lat"],
            offsets={prayer: int(self.options.get(f"{prayer}_offset", 0)) for prayer in PRAYERS},
            ramadan=self._is_ramadan(day),
        )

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
        timing["dhuhr"]["jumuah_reminder_minutes"] = int(
            self.options.get("jumuah_reminder_minutes", 0),
        )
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

    def _later_recitation(self, items: list[Recitation], after: datetime) -> RecitationEvent | None:
        if not items:
            return None
        # The sensor can show weekly and Ramadan schedules beyond the alarm's window.
        first_day = max(self._date + timedelta(days=2), after.astimezone(self.tz).date())
        for offset in range(365):
            day = first_day + timedelta(days=offset)
            matching = [item for item in items if item.matches_day(day, self._is_ramadan)]
            times = self._calculate(day) if any(item.trigger == "prayer" for item in matching) else {}
            events = due_events(build_recitation_events(
                matching, {day: times}, self.tz, self._is_ramadan, {},
            ), after)
            if events:
                return events[0]
        return None

    @callback
    def _schedule_location_midnight(self) -> None:
        tomorrow = self._date + timedelta(days=1)
        # A recurring 00:00 pattern skips the entire date when DST starts at
        # midnight. Convert the boundary to an instant even inside that gap.
        when = datetime.combine(tomorrow, time(second=5), self.tz).astimezone(UTC)
        self._midnight = async_track_point_in_time(self.hass, self._location_midnight, when)

    @callback
    def _location_midnight(self, _: datetime) -> None:
        self._midnight = None
        if self._running:
            now = dt_util.utcnow()
            self._compute(now)
            self.async_reschedule(now)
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
        items = [item for item in self.recitations.values() if self._enabled(item, "recitation")]
        recitations = due_events(
            build_recitation_events(items, dict(self._days), self.tz, self._is_ramadan, {}), now,
        )
        self.next_recitation = recitations[0] if recitations else self._later_recitation(items, now)
        events: list[Event | RecitationEvent] = due_events([
            *[event for day, times in self._days for event in self._day_events(day, times, timing)],
            *recitations,
        ], now)
        self._update_next(now)
        async_dispatcher_send(self.hass, self.signal)
        points = [event.when.timestamp() for event in events]
        if self.next:
            points.append(self.next[1].timestamp())
        if points:
            when = min(points)
            at_time = [event for event in events if event.when.timestamp() == when]
            at_time.sort(key=lambda event: _EVENT_PRIORITY.index(event.kind))
            self._alarm = async_track_point_in_time(
                self.hass, partial(self._on_alarm, at_time), datetime.fromtimestamp(when, UTC),
            )

    @callback
    def _on_alarm(self, events: list[Event | RecitationEvent], when: datetime) -> None:
        self._alarm = None
        if not self._running:
            return
        now = max(dt_util.utcnow(), when.astimezone(UTC) + timedelta(microseconds=1))
        self.async_reschedule(now)
        for event in events:
            self._background(self._scheduled(event, self._generation), f"scheduled {event.kind}")

    async def _save(self) -> None:
        async with self._store_lock:
            await self._store.async_save({
                **self._state,
                "saved_volumes": dict(self._state["saved_volumes"]),
                "last_handled": dict(self._state["last_handled"]),
            })

    @staticmethod
    def _event_key(event: Event | RecitationEvent) -> str:
        if isinstance(event, RecitationEvent):
            return f"recitation:{event.item.id}"
        return f"{event.prayer}:{event.kind}"

    def _handled(self, event: Event | RecitationEvent) -> bool:
        marker = self._state["last_handled"].get(self._event_key(event))
        return marker == event.when.astimezone(UTC).isoformat()

    def _mark_handled(self, event: Event | RecitationEvent) -> None:
        self._state["last_handled"][self._event_key(event)] = (
            event.when.astimezone(UTC).isoformat()
        )

    def _enabled(self, subject: str | Recitation, kind: ClipKind, *, automatic: bool = True) -> bool:
        if not automatic:
            # Manual tests and actions always play; mute only affects automatic playback.
            return True
        if self.muted:
            return False
        if isinstance(subject, Recitation):
            return self.recitations_enabled[subject.id]
        return kind == "dua" or (
            self.enabled[subject] and (kind not in _PRAYER_REMINDER_KINDS or self.reminders[subject])
        )

    def _event_source(self, event: Event) -> str | None:
        kind: ClipKind = event.kind
        if kind == "azan" and is_jumuah(event.prayer, event.when.astimezone(self.tz)):
            kind = "jumuah_azan"
        return recording_source(self.options, event.prayer, kind)

    @callback
    def _interrupt_recitation(self) -> bool:
        if (
            self._active_kind != "recitation" or self._recitation_interrupted
            or self._active is None or not self._active.cancel()
        ):
            return False
        self._recitation_interrupted = True
        return True

    @property
    def _playback_busy(self) -> bool:
        # A released lock may already have been handed to a waiting prayer task.
        return self._lock.locked() or self._prayer_waiters > 0

    @asynccontextmanager
    async def _prayer_slot(self) -> AsyncIterator[None]:
        self._prayer_waiters += 1
        try:
            await self._lock.acquire()
        finally:
            self._prayer_waiters -= 1
        try:
            yield
        finally:
            self._lock.release()

    async def _scheduled(self, event: Event | RecitationEvent, generation: int) -> None:
        await self._recovery_ready.wait()
        if (
            not self._running or self._stopping or generation != self._generation
            or self._handled(event)
        ):
            return
        if isinstance(event, RecitationEvent):
            if self._playback_busy or not self._enabled(event.item, event.kind):
                if self._playback_busy:
                    _LOGGER.debug("Skipping recitation %s while playback is busy", event.item.id)
                self._mark_handled(event)
                await self._save()
                return
            async with self._lock:
                if not self._running or self._stopping or generation != self._generation:
                    return
                self._mark_handled(event)
                await self._launch(event.item, event.kind, self.speakers, generation, automatic=True)
            return

        deadline = None
        if event.kind in _PRAYER_REMINDER_KINDS:
            lead = self._timing[event.prayer][f"{event.kind}_minutes"]
            deadline = event.when.astimezone(UTC) + timedelta(minutes=lead)
        source = self._event_source(event)
        notification = self.notifications_only and event.kind in {"azan", *_PRAYER_REMINDER_KINDS}
        enabled = (
            bool(source or notification) and self._enabled(event.prayer, event.kind)
            and (deadline is None or dt_util.utcnow() < deadline)
        )
        interrupted = enabled and self._interrupt_recitation()
        if not enabled or (event.kind in _REMINDER_KINDS and self._playback_busy and not interrupted):
            self._mark_handled(event)
            await self._save()
            return
        async with self._prayer_slot():
            if not self._running or self._stopping or generation != self._generation:
                return
            if self._handled(event):
                return
            self._mark_handled(event)
            await self._save()
            if generation == self._generation and self._enabled(event.prayer, event.kind):
                if notification:
                    await self._prayer_notification(event, deadline)
                    return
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
                    source=source, dua=dua, ramadan_dua=ramadan_dua, automatic=True,
                    deadline=deadline,
                )

    async def _prayer_notification(self, event: Event, deadline: datetime | None) -> None:
        translations = await async_get_translations(
            self.hass, self.hass.config.language, "common", {DOMAIN},
        )
        prefix = f"component.{DOMAIN}.common."
        reminder = event.kind in _PRAYER_REMINDER_KINDS
        if event.kind == "jumuah_reminder":
            prayer = translations.get(f"{prefix}jumuah", "Jumu'ah")
        else:
            prayer = translations.get(f"{prefix}{event.prayer}", event.prayer.title())
        minutes = 0
        if deadline is not None:
            minutes = ceil((deadline - dt_util.utcnow()).total_seconds() / 60)
            if minutes <= 0:
                return
        fallback = "{prayer} is in {minutes} minutes." if reminder else "It is time for {prayer}."
        self._event(event.prayer, event.kind, "start")
        persistent_notification.async_create(
            self.hass,
            translations.get(f"{prefix}notification_{'reminder' if reminder else event.kind}", fallback).format(
                prayer=prayer, minutes=minutes,
            ),
            title=self.entry.title,
            notification_id=f"{DOMAIN}_{self.entry.entry_id}",
        )
        self._event(event.prayer, event.kind, "end")

    async def async_play(
        self, prayer: str, kind: ClipKind, targets: set[str] | None = None,
    ) -> None:
        """Play one manually requested recording."""
        await self._play_manual(prayer, kind, targets)

    async def async_play_recitation(
        self, item: Recitation, targets: set[str] | None = None,
    ) -> None:
        """Play a recitation regardless of its switch, schedule, or mute state."""
        await self._play_manual(item, "recitation", targets)

    async def _play_manual(
        self, subject: str | Recitation, kind: ClipKind, targets: set[str] | None,
    ) -> None:
        generation = self._generation
        if not self._running or self._stopping:
            return
        if not self._recovery_ready.is_set():
            # Restore durable volume snapshots before a manual request can replace them.
            await self._recovery_ready.wait()
        if not self._running or self._stopping or generation != self._generation:
            return
        speakers = [speaker for speaker in self.speakers
                    if targets is None or speaker["entity_id"] in targets]
        if not speakers:
            return
        if self._playback_busy:
            if isinstance(subject, Recitation):
                _LOGGER.debug("Skipping recitation %s while playback is busy", subject.id)
                return
            if not recording_source(self.options, subject, kind) or not self._interrupt_recitation():
                return
        async with (self._lock if isinstance(subject, Recitation) else self._prayer_slot()):
            if self._running and not self._stopping and generation == self._generation:
                await self._launch(subject, kind, speakers, generation)

    async def _launch(
        self, subject: str | Recitation, kind: ClipKind, speakers: list[Speaker], generation: int, *,
        source: str | None = None, dua: str | None = None, ramadan_dua: str | None = None,
        automatic: bool = False, replay: bool = False, delay: float = 0,
        deadline: datetime | None = None,
    ) -> None:
        task = self._background(
            self._sequence(
                subject, kind, speakers, source, dua, ramadan_dua, automatic, replay, delay, deadline,
            ),
            f"play {subject.id if isinstance(subject, Recitation) else subject} {kind}",
        )
        self._active = task
        self._active_kind = kind
        try:
            await task
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if (current is not None and current.cancelling()) or (
                generation == self._generation and not self._recitation_interrupted
            ):
                raise
        finally:
            self._active = None
            self._active_kind = None
            self._recitation_interrupted = False

    @staticmethod
    def _lead_in(kind: ClipKind) -> float:
        return 0.7 if kind in _REMINDER_KINDS else 0

    def _player(self, speaker: Speaker) -> Player:
        cls = AlexaPlayer if speaker["type"] == "alexa" else GenericPlayer
        return cls(self.hass, speaker["entity_id"])

    async def _notify_failure(
        self, speaker: Speaker, subject: str | Recitation, kind: ClipKind, reason: str,
    ) -> None:
        entity_id = speaker["entity_id"]
        message = f"Azan not played: {entity_id} {reason}"
        _LOGGER.warning("%s (%s %s)", message,
                        subject.id if isinstance(subject, Recitation) else subject, kind)
        if reason == "offline":
            self.hass.bus.async_fire(EVENT_SPEAKER_UNAVAILABLE, {
                **self._event_data(subject, kind), "entry_id": self.entry.entry_id,
                "speaker": entity_id,
            })
        if service := self.options.get("notify_service"):
            try:
                await self.hass.services.async_call(
                    "notify", service.removeprefix("notify."), {"message": message}, blocking=True,
                )
            except HomeAssistantError as err:
                _LOGGER.warning("Could not send Azan failure notification: %s", err)

    async def _prepare_playback(
        self, speakers: list[Speaker], subject: str | Recitation, kind: ClipKind, source: str,
    ) -> Playback:
        playback = Playback()
        if any(speaker["type"] != "alexa" for speaker in speakers):
            try:
                playback.generic_url = await generic_url(self.hass, source)
            except FileNotFoundError:
                await self._check_voices()
            except (OSError, ValueError, HomeAssistantError) as err:
                _LOGGER.warning("Could not resolve %s audio: %s", kind, type(err).__name__)
        if any(speaker["type"] == "alexa" for speaker in speakers):
            playback.alexa_base = alexa_base_url(self.hass, self.options.get("external_base_url"))
            if playback.alexa_base and (parts := self._echo_parts.get((source, self._lead_in(kind)))):
                playback.parts = await asyncio.shield(parts)
        for speaker in speakers:
            if speaker["type"] == "alexa":
                ready = playback.alexa_base and playback.parts
            else:
                ready = playback.generic_url
            if ready:
                playback.speakers.append(speaker)
            else:
                await self._notify_failure(speaker, subject, kind, "audio unavailable")
        return playback

    async def _play_on_speaker(
        self, speaker: Speaker, playback: Playback, subject: str | Recitation, kind: ClipKind,
    ) -> str | None:
        if isinstance(subject, Recitation):
            level = subject.volume if subject.volume is not None else self.options.get(
                "recitation_volume", DEFAULT_RECITATION_VOLUME,
            )
        else:
            level = self.options.get(f"{subject}_volume", DEFAULT_VOLUME)
        volume = speaker.get("volume_override", level)
        player = self._player(speaker)
        try:
            if isinstance(player, AlexaPlayer):
                assert playback.alexa_base
                await player.play(
                    playback.parts, playback.alexa_base, volume, kind in _REMINDER_KINDS,
                )
            else:
                assert isinstance(player, GenericPlayer) and playback.generic_url
                if kind == "recitation":
                    played = await player.play(
                        playback.generic_url, volume, timeout=_RECITATION_TIMEOUT,
                    )
                else:
                    played = await player.play(playback.generic_url, volume)
                if not played:
                    await self._notify_failure(speaker, subject, kind, "playback unconfirmed")
                    return None
        except (HomeAssistantError, OSError, ValueError, TimeoutError) as err:
            _LOGGER.debug("Playback service failed for %s: %s", speaker["entity_id"], type(err).__name__)
            await self._notify_failure(speaker, subject, kind, "playback failed")
            return None
        return speaker["entity_id"]

    @staticmethod
    def _event_data(subject: str | Recitation, kind: ClipKind) -> dict[str, str]:
        if isinstance(subject, Recitation):
            return {"kind": kind, "recitation_id": subject.id, "name": subject.name}
        return {"kind": kind, "prayer": subject}

    def _event(
        self, subject: str | Recitation, kind: ClipKind, phase: str, *, interrupted: bool = False,
    ) -> None:
        data: dict[str, str | bool] = {
            **self._event_data(subject, kind), "entry_id": self.entry.entry_id, "phase": phase,
        }
        if kind == "recitation" and phase == "end":
            data["interrupted"] = interrupted
        self.hass.bus.async_fire(EVENT_AZAN, data)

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
        self, subject: str | Recitation, kind: ClipKind, speakers: list[Speaker], source: str | None,
        dua: str | None, ramadan_dua: str | None, automatic: bool, replay: bool, delay: float,
        deadline: datetime | None,
    ) -> None:
        try:
            if delay:
                await asyncio.sleep(delay)
            if isinstance(subject, Recitation) and automatic:
                await self._save()  # Persist the occurrence marker even if no speaker is ready.
            if not self._enabled(subject, kind, automatic=automatic):
                return
            recording = subject.source if isinstance(subject, Recitation) else (
                source or recording_source(self.options, subject, kind)
            )
            if not recording or not speakers:
                return
            if ramadan_dua:
                await self._clip(subject, "ramadan_dua", speakers, ramadan_dua, None, automatic, False)
            successful = await self._clip(
                subject, kind, speakers, recording, dua, automatic, replay, deadline=deadline,
            )
            if dua and successful and not self.muted:
                await self._clip(
                    subject, "dua", [speaker for speaker in speakers
                                     if speaker["entity_id"] in successful], dua,
                    None, automatic, False,
                )
        except asyncio.CancelledError:
            if not self._stopping and not self._recitation_interrupted:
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
        self, subject: str | Recitation, kind: ClipKind, speakers: list[Speaker], source: str,
        dua: str | None, automatic: bool, replay: bool, *, deadline: datetime | None = None,
    ) -> set[str]:
        playback = await self._prepare_playback(speakers, subject, kind, source)
        dispatched: list[Speaker] = []
        started = False
        timeout = float(self.options.get("wait_for_speaker_seconds", DEFAULT_WAIT_SECONDS))

        async def dispatch(speaker: Speaker) -> str | None:
            nonlocal started
            player = self._player(speaker)
            # A late speaker must not hold the prayer slot past the azan.
            wait = timeout
            if deadline is not None:
                remaining = (deadline - dt_util.utcnow()).total_seconds()
                if remaining <= 0:
                    return None
                wait = min(wait, remaining)
            if not await player.wait_available(wait):
                await self._notify_failure(speaker, subject, kind, "offline")
                return None
            if deadline is not None and dt_util.utcnow() >= deadline:
                return None
            if not self._enabled(subject, kind, automatic=automatic):
                return None
            first = self._state["playing"] is None
            if first:
                now = dt_util.utcnow()
                self._state["busy"] = True
                self._state["playing"] = {
                    **self._event_data(subject, kind), "started": now.isoformat(),
                    "automatic": automatic, "replayed": replay,
                }
                self._state["pending_dua"] = {
                    "prayer": subject, "dua": dua,
                    "due": (now + timedelta(seconds=playback.estimated_seconds())).isoformat(),
                } if dua else None
            saved = self._state["saved_volumes"]
            already_saved = player.entity_id in saved
            if (
                not already_saved and self.options.get("restore_volume", True)
                and player.supports_volume()
                and (volume := player.volume()) is not None
            ):
                saved[player.entity_id] = volume
            await self._save()
            # Storage can stall after the speaker becomes available. Discard only
            # this attempt's snapshot when no command was sent to the speaker.
            if deadline is not None and dt_util.utcnow() >= deadline:
                if not already_saved:
                    saved.pop(player.entity_id, None)
                return None
            if not started:
                self._event(subject, kind, "start")
                started = True
            dispatched.append(speaker)
            return await self._play_on_speaker(speaker, playback, subject, kind)

        try:
            async with asyncio.TaskGroup() as group:
                tasks = [group.create_task(dispatch(speaker)) for speaker in playback.speakers]
            successful = {result for task in tasks if (result := task.result())}
            if self._state["playing"]:
                await self._finish_clip(subject, kind, bool(dua and successful), emit_end=started)
        except asyncio.CancelledError:
            if (self._stopping or self._recitation_interrupted) and (
                started or self._state["playing"]
            ):
                await self._stop_speakers(dispatched)
                await self._finish_clip(subject, kind, False, emit_end=started, interrupted=True)
            raise
        except Exception:
            if started or self._state["playing"]:
                await self._finish_clip(subject, kind, False, emit_end=started)
            raise
        return successful

    async def _finish_clip(
        self, subject: str | Recitation, kind: ClipKind, keep_dua: bool, *,
        emit_end: bool, interrupted: bool = False,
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
            self._event(subject, kind, "end", interrupted=interrupted)

    async def _recover(self) -> None:
        try:
            # Durable recovery has priority over any playback still in progress.
            if not self._recovery_ready.is_set():
                self._interrupt_recitation()
            async with self._prayer_slot():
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
                elif (
                    event.kind in _PRAYER_REMINDER_KINDS and 0 <= age <= 240
                    and not self._handled(event)
                ):
                    reminder_events[event.prayer] = event
                    reminders[event.prayer] = True
                    minutes[event.prayer] = timing[event.prayer][f"{event.kind}_minutes"]
                    times[event.prayer] = day_times[event.prayer]
        playing = self._state["playing"] or {}
        state = self._state
        ignored = not playing.get("automatic", True) or playing.get("replayed", False)
        if ignored and playing.get("kind") != "recitation":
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
            await self._launch(prayer, "azan", self.speakers, generation,
                               source=self._event_source(event), dua=dua, automatic=True, replay=True)
        elif action.kind == "play_dua":
            await self._launch(prayer, "dua", self.speakers, generation,
                               source=action.dua, automatic=True, delay=action.delay_seconds)
        elif action.kind == "play_reminder":
            deadline = times[prayer].astimezone(UTC)
            missed = reminder_events[prayer]
            if not self._enabled(prayer, missed.kind) or dt_util.utcnow() >= deadline:
                return
            if self.notifications_only:
                await self._prayer_notification(missed, deadline)
            else:
                await self._launch(
                    prayer, missed.kind, self.speakers, generation,
                    source=self._event_source(missed), automatic=True, deadline=deadline,
                )

    async def async_stop(self) -> None:
        """Stop this entry's current sequence and invalidate queued playback."""
        async with self._stop_lock:
            self._stopping = True
            self._generation += 1
            try:
                if self._active is not None:
                    if not self._recitation_interrupted:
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
