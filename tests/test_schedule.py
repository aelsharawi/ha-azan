"""Verify schedule filtering, ordering and reminder timing."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest


def test_sorted_events_and_cutoff(schedule):
    fajr = datetime(2026, 1, 15, 4, 0, tzinfo=UTC)
    dhuhr = fajr + timedelta(hours=7)
    times = {
        "dhuhr": dhuhr, "sunrise": fajr + timedelta(hours=1), "fajr": fajr,
        "asr": dhuhr + timedelta(hours=2),
    }
    events = schedule.build_events(times, {
        "fajr": {"reminder_minutes": 0}, "asr": {"enabled": False},
    })
    assert events == [
        schedule.Event(fajr, "fajr", "azan"),
        schedule.Event(dhuhr - timedelta(minutes=15), "dhuhr", "reminder"),
        schedule.Event(dhuhr, "dhuhr", "azan"),
    ]
    assert schedule.due_events(events, events[1].when) == events[1:]
    assert schedule.due_events(events, dhuhr + timedelta(seconds=1)) == []


def test_disabled_and_cross_day_reminder(schedule):
    maghrib = datetime(2026, 6, 21, 18, tzinfo=UTC)
    isha = maghrib + timedelta(hours=6, minutes=10)
    events = schedule.build_events(
        {"maghrib": maghrib, "isha": isha}, {"maghrib": {"reminder_enabled": False}},
    )
    assert len(events) == 3
    assert events[1] == schedule.Event(isha - timedelta(minutes=15), "isha", "reminder")
    assert events[1].when.date() == maghrib.date()


def test_reminder_uses_elapsed_time_at_dst_change(schedule):
    when = datetime(2026, 3, 29, 2, 10, tzinfo=ZoneInfo("Europe/London"))
    reminder, _ = schedule.build_events({"fajr": when}, {})
    assert reminder.when.timestamp() == when.timestamp() - 900
    assert (reminder.when.hour, reminder.when.minute) == (0, 55)


@pytest.mark.parametrize(
    ("ramadan", "minutes", "enabled", "expected"),
    [(True, 90, True, True), (False, 90, True, False),
     (True, 0, True, False), (True, 90, False, False)],
)
def test_suhoor_schedule(schedule, ramadan, minutes, enabled, expected):
    fajr = datetime(2025, 3, 1, 1, 0, tzinfo=UTC)
    events = schedule.build_events({"fajr": fajr}, {"fajr": {
        "enabled": enabled, "reminder_enabled": False,
        "is_ramadan": ramadan, "suhoor_reminder_minutes": minutes,
    }})
    expected_events = []
    if expected:
        expected_events.append(schedule.Event(fajr - timedelta(minutes=90), "fajr", "suhoor"))
    if enabled:
        expected_events.append(schedule.Event(fajr, "fajr", "azan"))
    assert events == expected_events


def test_fall_back_cutoff_uses_instant_not_wall_clock(schedule):
    tz = ZoneInfo("Europe/London")
    prayer = datetime(2026, 10, 25, 1, 10, tzinfo=tz, fold=1)
    events = schedule.build_events({"fajr": prayer}, {})
    reminder, azan = events
    assert (reminder.when.hour, reminder.when.minute, reminder.when.fold) == (1, 55, 0)
    assert azan.when.timestamp() - reminder.when.timestamp() == 900
    assert schedule.due_events(events, prayer) == [azan]


@pytest.mark.parametrize(
    ("day", "jumuah", "regular", "enabled", "expected"),
    [
        (4, 30, 15, True, [(30, "jumuah_reminder"), (15, "reminder")]),
        (4, 15, 15, True, [(15, "jumuah_reminder")]),
        (4, 30, 0, True, [(30, "jumuah_reminder")]),
        (4, 0, 15, True, [(15, "reminder")]),
        (4, 30, 15, False, []),
        (5, 30, 15, True, [(15, "reminder")]),
        (5, 15, 15, True, [(15, "reminder")]),
    ],
)
def test_friday_reminder(schedule, day, jumuah, regular, enabled, expected):
    """Add the earlier reminder to Friday Dhuhr only."""
    dhuhr = datetime(2026, 12, day, 11, 45, tzinfo=ZoneInfo("Africa/Cairo"))
    settings = {
        "reminder_minutes": regular, "jumuah_reminder_minutes": jumuah, "reminder_enabled": enabled,
    }
    asr = dhuhr + timedelta(hours=3)
    events = schedule.build_events({"dhuhr": dhuhr, "asr": asr}, {
        "dhuhr": settings, "asr": {**settings, "reminder_minutes": 0},
    })
    assert events == [
        *(schedule.Event(dhuhr - timedelta(minutes=lead), "dhuhr", kind) for lead, kind in expected),
        schedule.Event(dhuhr, "dhuhr", "azan"), schedule.Event(asr, "asr", "azan"),
    ]
