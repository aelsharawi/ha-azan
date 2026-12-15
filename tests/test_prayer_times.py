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
def test_reference_times(prayer_times, hijri, case):
    tz = ZoneInfo(case["tz"])
    day = date.fromisoformat(case["date"])
    result = prayer_times.compute_times(
        day, case["lat"], case["lon"], tz,
        case["method"], case["school"], case["high_lat"],
        ramadan=case["method"] == "makkah" and hijri.is_ramadan(day),
    )
    for key, expected in case["times"].items():
        hours, minutes = map(int, expected.split(":"))
        actual = result[key]
        delta = (actual.hour * 60 + actual.minute - hours * 60 - minutes + 720) % 1440 - 720
        assert abs(delta) <= 1, f"{key}: {actual:%H:%M} != {expected} ({delta:+d}m)"
        assert actual.tzinfo is tz and not actual.second and not actual.microsecond


@pytest.mark.parametrize(
    ("method", "ramadan", "minutes"),
    [("makkah", True, 120), ("makkah", False, 90), ("qatar", True, 90)],
)
def test_isha_interval(prayer_times, method, ramadan, minutes):
    times = prayer_times.compute_times(
        date(2026, 2, 18), 21.4225, 39.8262, ZoneInfo("Asia/Riyadh"),
        method=method, ramadan=ramadan,
    )
    assert times["isha"] - times["maghrib"] == timedelta(minutes=minutes)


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
    assert "asr" in times


@pytest.mark.parametrize("school", ["shafi", "hanafi"])
@pytest.mark.parametrize(("day", "lat"), [(date(2026, 12, 21), 70), (date(2026, 6, 21), -70)])
def test_no_asr_when_sun_never_rises_above_horizon(prayer_times, school, day, lat):
    times = prayer_times.compute_times(day, lat, 0, ZoneInfo("UTC"), school=school)
    assert "dhuhr" in times
    assert "asr" not in times


@pytest.mark.parametrize(("zone", "lat", "lon", "shift"), [
    ("Pacific/Kiritimati", 1.87, -157.43, -1),
    ("Pacific/Apia", -13.83, -171.75, -1),
    ("America/Adak", 52.84, 173.18, 1),
])
def test_local_solar_day_across_date_line(prayer_times, zone, lat, lon, shift):
    day = date(2026, 1, 1)
    local = prayer_times.compute_times(day, lat, lon, ZoneInfo(zone))
    # The same location observed in UTC uses the adjacent solar calculation date.
    reference = prayer_times.compute_times(day + timedelta(days=shift), lat, lon, ZoneInfo("UTC"))
    assert set(local) == set(prayer_times.TIME_KEYS)
    assert all(when.date() == day for when in local.values())
    assert local == reference


def test_high_latitude_isha_keeps_next_calendar_date(prayer_times):
    day = date(2026, 6, 21)
    times = prayer_times.compute_times(
        day, 64.14, -21.94, ZoneInfo("Atlantic/Reykjavik"), high_lat="angle based",
    )
    assert times["dhuhr"].date() == day
    assert times["isha"].date() == day + timedelta(days=1)
    assert times["isha"] > times["maghrib"]
