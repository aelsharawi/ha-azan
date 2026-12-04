"""Build Quran and adhkar schedules independently of Home Assistant."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, tzinfo
from datetime import time as LocalTime
from typing import ClassVar, Literal

from .schedule import reminder_time

PRESETS: dict[str, dict] = {
    "kahf": {"name": "Surat Al-Kahf", "source": "", "trigger": "time",
             "time": "10:00:00", "weekdays": (4,)},
    "mulk": {"name": "Surat Al-Mulk", "source": "", "trigger": "prayer",
             "prayer": "isha", "offset_minutes": 30},
    "adhkar_morning": {"name": "Morning adhkar", "source": "", "trigger": "time",
                       "time": "06:30:00"},
    "adhkar_evening": {"name": "Evening adhkar", "source": "", "trigger": "prayer",
                       "prayer": "asr", "offset_minutes": 20},
    "baqarah": {"name": "Surat Al-Baqarah", "source": "", "trigger": "time",
                "time": "21:00:00", "weekdays": (5,)},
}


@dataclass(frozen=True)
class Recitation:
    """One recording and its local schedule."""

    id: str
    name: str
    source: str
    trigger: Literal["time", "prayer"]
    time: LocalTime | None = None
    prayer: str | None = None
    offset_minutes: int = 0
    weekdays: tuple[int, ...] = ()
    ramadan_only: bool = False
    volume: float | None = None

    def matches_day(self, day: date, is_ramadan: Callable[[date], bool]) -> bool:
        """Check the filters against the local occurrence date."""
        return (not self.weekdays or day.weekday() in self.weekdays) and (
            not self.ramadan_only or is_ramadan(day)
        )


@dataclass(frozen=True)
class RecitationEvent:
    """A single scheduled occurrence of a recitation."""

    when: datetime
    item: Recitation
    kind: ClassVar[Literal["recitation"]] = "recitation"


def _occurrence(
    item: Recitation, day: date, times: dict[str, datetime], tz: tzinfo,
) -> datetime | None:
    if item.trigger == "time" and item.time is not None:
        # Normalize wall times inside a spring-forward gap to the actual local time.
        return datetime.combine(day, item.time, tz).astimezone(UTC).astimezone(tz)
    if item.trigger == "prayer" and item.prayer in times:
        when = reminder_time(times[item.prayer], -item.offset_minutes).astimezone(tz)
        if when.date() < day:
            return datetime.combine(day, LocalTime(), tz).astimezone(UTC).astimezone(tz)
        if when.date() > day:
            return datetime.combine(day, LocalTime(23, 59, 59), tz)
        return when
    return None


def next_occurrence(
    item: Recitation, after: datetime, days: dict[date, dict[str, datetime]], tz: tzinfo,
    is_ramadan: Callable[[date], bool],
) -> datetime | None:
    """Return the first occurrence strictly after the supplied instant."""
    return next((
        event.when for event in build_recitation_events([item], days, tz, is_ramadan, {})
        if event.when.timestamp() > after.timestamp()
    ), None)


def build_recitation_events(
    items: Iterable[Recitation], days: dict[date, dict[str, datetime]], tz: tzinfo,
    is_ramadan: Callable[[date], bool], enabled: dict[str, bool],
) -> list[RecitationEvent]:
    """Return enabled occurrences for the supplied local dates."""
    events = []
    for item in items:
        if not enabled.get(item.id, True):
            continue
        for day, times in days.items():
            when = _occurrence(item, day, times, tz)
            if when is not None and when.date() == day and item.matches_day(day, is_ramadan):
                events.append(RecitationEvent(when, item))
    return sorted(events, key=lambda event: event.when.timestamp())


def from_options(raw: list[dict]) -> list[Recitation]:
    """Read schedules from the config entry's JSON options."""
    return [Recitation(**{
        **item,
        "time": LocalTime.fromisoformat(item["time"]) if item.get("time") else None,
        "weekdays": tuple(item.get("weekdays", ())),
    }) for item in raw]


def to_options(items: Iterable[Recitation]) -> list[dict]:
    """Serialize schedules, omitting unused optional fields."""
    options = []
    for item in items:
        data = {key: value for key, value in asdict(item).items() if value is not None}
        data["weekdays"] = list(item.weekdays)
        if item.time is not None:
            data["time"] = item.time.isoformat(timespec="seconds")
        options.append(data)
    return options
