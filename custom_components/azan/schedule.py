"""Build and filter prayer events independently of Home Assistant."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal, Protocol, TypedDict

from .prayer_times import PRAYERS

DEFAULT_REMINDER_MINUTES = 15


class PrayerSettings(TypedDict, total=False):
    """Settings used when building the automatic schedule."""

    enabled: bool
    reminder_enabled: bool
    reminder_minutes: int
    is_ramadan: bool
    suhoor_reminder_minutes: int


@dataclass(frozen=True)
class Event:
    """A single reminder, suhoor wake-up, or azan occurrence."""

    when: datetime
    prayer: str
    kind: Literal["reminder", "azan", "suhoor"]


class _Occurrence(Protocol):
    @property
    def when(self) -> datetime: ...


def reminder_time(when: datetime, minutes: int) -> datetime:
    """Subtract elapsed minutes across time zone transitions."""
    return (when.astimezone(UTC) - timedelta(minutes=minutes)).astimezone(when.tzinfo)


def build_events(
    times: dict[str, datetime], settings: dict[str, PrayerSettings],
) -> list[Event]:
    """Schedule enabled prayers and reminders in chronological order."""
    events = []
    for prayer in PRAYERS:
        if prayer not in times:
            continue
        options = settings.get(prayer, {})
        if not options.get("enabled", True):
            continue
        when = times[prayer]
        suhoor_minutes = options.get("suhoor_reminder_minutes", 0)
        if prayer == "fajr" and options.get("is_ramadan") and suhoor_minutes > 0:
            events.append(Event(reminder_time(when, suhoor_minutes), prayer, "suhoor"))
        minutes = options.get("reminder_minutes", DEFAULT_REMINDER_MINUTES)
        if minutes > 0 and options.get("reminder_enabled", True):
            events.append(Event(reminder_time(when, minutes), prayer, "reminder"))
        events.append(Event(when, prayer, "azan"))
    return sorted(events, key=lambda event: event.when.timestamp())


def due_events[T: _Occurrence](events: list[T], after: datetime) -> list[T]:
    """Return events at or after the scheduling cutoff."""
    cutoff = after.timestamp()
    return [event for event in events if event.when.timestamp() >= cutoff]
