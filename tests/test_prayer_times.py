"""Check computed times against the existing independent reference fixtures."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

CASES = json.loads((Path(__file__).parent / "fixtures" / "reference_times.json").read_text())


@pytest.mark.parametrize(
    "case", CASES,
    ids=[f"{c['city']}-{c['method']}-{c['school']}-{c['high_lat']}-{c['date']}" for c in CASES],
)
def test_reference_times(prayer_times, case):
    tz = ZoneInfo(case["tz"])
    result = prayer_times.compute_times(
        date.fromisoformat(case["date"]), case["lat"], case["lon"], tz,
        case["method"], case["school"], case["high_lat"],
    )
    for key, expected in case["times"].items():
        hours, minutes = map(int, expected.split(":"))
        actual = result[key]
        delta = (actual.hour * 60 + actual.minute - hours * 60 - minutes + 720) % 1440 - 720
        assert abs(delta) <= 1, f"{key}: {actual:%H:%M} != {expected} ({delta:+d}m)"
        assert actual.tzinfo is tz and not actual.second and not actual.microsecond


def test_offsets_elevation_and_next_prayer(prayer_times):
    tz = ZoneInfo("Africa/Cairo")
    args = date(2026, 6, 21), 30.0444, 31.2357, tz
    default = prayer_times.compute_times(*args)
    adjusted = prayer_times.compute_times(*args, offsets={"asr": 7}, elevation=500)
    assert adjusted["sunrise"] < default["sunrise"]
    assert adjusted["maghrib"] > default["maghrib"]
    assert adjusted["asr"] - default["asr"] == timedelta(minutes=7)
    assert prayer_times.next_prayer(default, default["fajr"]) == ("dhuhr", default["dhuhr"])
    assert prayer_times.next_prayer(default, default["isha"]) is None


def test_polar_day_omits_missing_events(prayer_times):
    times = prayer_times.compute_times(
        date(2026, 6, 21), 69.6492, 18.9553, ZoneInfo("Europe/Oslo"), high_lat="angle based",
    )
    assert "dhuhr" in times
    assert "sunrise" not in times
