"""Regenerate tests/fixtures/reference_times.json.

Uses prayer_times_calculator_offline (MIT, the library behind Home Assistant's
Islamic Prayer Times integration) as an independent reference for our own
calculation in custom_components/azan/prayer_times.py.

    pip install prayer_times_calculator_offline
    python scripts/make_reference_times.py
"""
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from prayer_times_calculator_offline import PrayerTimesCalculator

# Public city-centre coordinates only.
CITIES = {
    "cairo": (30.0444, 31.2357, "Africa/Cairo"),
    "makkah": (21.4225, 39.8262, "Asia/Riyadh"),
    "london": (51.5074, -0.1278, "Europe/London"),
    "new_york": (40.7128, -74.0060, "America/New_York"),
    "jakarta": (-6.2088, 106.8456, "Asia/Jakarta"),
    "istanbul": (41.0082, 28.9784, "Europe/Istanbul"),
    "dubai": (25.2048, 55.2708, "Asia/Dubai"),
    "karachi": (24.8607, 67.0011, "Asia/Karachi"),
    "oslo": (59.9139, 10.7522, "Europe/Oslo"),
}
CASES = [
    ("cairo", "egypt", "shafi", "none"),
    ("cairo", "egypt", "hanafi", "none"),
    ("makkah", "makkah", "shafi", "none"),
    ("london", "mwl", "shafi", "angle based"),
    ("london", "mwl", "hanafi", "middle of the night"),
    ("new_york", "isna", "shafi", "none"),
    ("jakarta", "kemenag", "shafi", "none"),
    ("istanbul", "turkey", "hanafi", "none"),
    ("dubai", "dubai", "shafi", "none"),
    ("dubai", "gulf", "shafi", "none"),
    ("karachi", "karachi", "hanafi", "none"),
    ("oslo", "mwl", "shafi", "one seventh"),
    ("oslo", "mwl", "shafi", "angle based"),
    ("cairo", "kuwait", "shafi", "none"),
    ("cairo", "qatar", "shafi", "none"),
    ("cairo", "singapore", "shafi", "none"),
    ("cairo", "tehran", "shafi", "none"),
]
DATES = ["2026-01-15", "2026-03-20", "2026-06-21", "2026-09-23", "2026-12-04"]
PRAYERS = ["Fajr", "Sunrise", "Dhuhr", "Asr", "Maghrib", "Isha"]

out = []
for city, method, school, highlat in CASES:
    lat, lon, tz = CITIES[city]
    for date in DATES:
        calc = PrayerTimesCalculator(lat, lon, method, date, school=school, latitudeAdjustmentMethod=highlat)
        res = calc.fetch_prayer_times()
        times = {
            p.lower(): datetime.fromisoformat(res[p]).astimezone(ZoneInfo(tz)).strftime("%H:%M")
            for p in PRAYERS
        }
        out.append({"city": city, "lat": lat, "lon": lon, "tz": tz, "method": method,
                    "school": school, "high_lat": highlat, "date": date, "times": times})
Path(__file__).resolve().parent.parent.joinpath("tests/fixtures/reference_times.json").write_text(
    json.dumps(out, indent=1) + "\n")
print(len(out), "cases")
