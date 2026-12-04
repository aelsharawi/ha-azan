"""Verify local recitation schedules and JSON options."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

FRIDAY = date(2026, 12, 4)
SATURDAY = FRIDAY + timedelta(days=1)
SOURCE = "https://recording.example.test/recitation.mp3"


def test_friday_only_uses_local_date(recitations):
    tz = ZoneInfo("Africa/Cairo")
    item = recitations.Recitation("kahf", "Surat Al-Kahf", SOURCE, "time", time(0, 30),
                                  weekdays=(4,))
    days = {FRIDAY - timedelta(days=1): {}, FRIDAY: {}, SATURDAY: {}}
    when = datetime(2026, 12, 4, 0, 30, tzinfo=tz)
    after = datetime(2026, 12, 3, 22, tzinfo=UTC)
    is_ramadan = frozenset().__contains__
    assert recitations.next_occurrence(item, after, days, tz, is_ramadan) == when
    assert recitations.next_occurrence(item, when, days, tz, is_ramadan) is None


@pytest.mark.parametrize("offset", [-20, 30])
def test_relative_to_prayer(recitations, offset):
    when = datetime(2026, 12, 4, 19, tzinfo=UTC)
    days = {FRIDAY: {"isha": when}, SATURDAY: {}}
    item = recitations.Recitation("mulk", "Surat Al-Mulk", SOURCE, "prayer", prayer="isha",
                                  offset_minutes=offset)
    events = recitations.build_recitation_events([item], days, UTC, frozenset().__contains__, {})
    assert events == [recitations.RecitationEvent(when + timedelta(minutes=offset), item)]
    assert events[0].kind == "recitation"


def test_ramadan_only_and_disabled(recitations):
    days = {SATURDAY: {}, FRIDAY: {}}
    is_ramadan = {SATURDAY}.__contains__
    daily = recitations.Recitation("daily", "Daily", SOURCE, "time", time(10))
    ramadan = recitations.Recitation("ramadan", "Ramadan", SOURCE, "time", time(9),
                                     ramadan_only=True)
    events = recitations.build_recitation_events([daily, ramadan], days, UTC, is_ramadan, {})
    assert [(event.when.date(), event.item.id) for event in events] == [
        (FRIDAY, "daily"), (SATURDAY, "ramadan"), (SATURDAY, "daily"),
    ]
    assert recitations.build_recitation_events(
        [daily, ramadan], days, UTC, is_ramadan, {"daily": False},
    ) == [events[1]]


def test_options_round_trip(recitations):
    items = [
        recitations.Recitation("kahf", "Surat Al-Kahf", SOURCE, "time", time(10, 8, 37),
                               weekdays=(4,), volume=0.3),
        recitations.Recitation("evening", "Evening adhkar", SOURCE, "prayer", prayer="asr",
                               offset_minutes=20, ramadan_only=True),
    ]
    raw = json.loads(json.dumps(recitations.to_options(items)))
    assert raw[0]["time"] == "10:08:37"
    assert raw[0]["weekdays"] == [4]
    assert recitations.from_options(raw) == items


def test_presets(recitations):
    presets = recitations.PRESETS
    assert set(presets) == {"kahf", "mulk", "adhkar_morning", "adhkar_evening", "baqarah"}
    decoded = {item.id: item for item in recitations.from_options([
        {"id": key, **preset} for key, preset in presets.items()
    ])}
    assert all(item.source == "" for item in decoded.values())
    assert (decoded["kahf"].time, decoded["kahf"].weekdays) == (time(10), (4,))
    assert (decoded["mulk"].prayer, decoded["mulk"].offset_minutes) == ("isha", 30)
    assert decoded["adhkar_morning"].time == time(6, 30)
    assert (decoded["adhkar_evening"].prayer, decoded["adhkar_evening"].offset_minutes) == ("asr", 20)
    assert (decoded["baqarah"].time, decoded["baqarah"].weekdays) == (time(21), (5,))
