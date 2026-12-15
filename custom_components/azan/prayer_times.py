"""Calculate local prayer times using the published PrayTimes solar formulas."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from math import acos, asin, atan, atan2, cos, degrees, floor, pi, radians, sin, sqrt, tan

PRAYERS = ("fajr", "dhuhr", "asr", "maghrib", "isha")
TIME_KEYS = ("fajr", "sunrise", "dhuhr", "asr", "maghrib", "isha")
HIGH_LAT_RULES = ("none", "middle of the night", "one seventh", "angle based")


@dataclass(frozen=True)
class Method:
    """A calculation convention with optional per-prayer minute adjustments."""

    name: str
    fajr_angle: float
    isha_angle: float | None
    isha_minutes: int | None
    maghrib_angle: float | None = None
    maghrib_minutes: int = 0
    tune: dict[str, int] = field(default_factory=dict)
    ramadan_isha_minutes: int | None = None


METHODS: dict[str, Method] = {
    "mwl": Method("Muslim World League", 18, 17, None),
    "isna": Method("Islamic Society of North America", 15, 15, None),
    "egypt": Method("Egyptian General Authority of Survey", 19.5, 17.5, None),
    "makkah": Method("Umm al-Qura University, Makkah", 18.5, None, 90, ramadan_isha_minutes=120),
    "karachi": Method("University of Islamic Sciences, Karachi", 18, 18, None),
    "tehran": Method("Institute of Geophysics, University of Tehran", 17.7, 14, None, 4.5),
    "jafari": Method("Shia Ithna-Ashari, Jafari", 16, 14, None, 4),
    "gulf": Method("Gulf Region", 19.5, None, 90),
    "kuwait": Method("Kuwait", 18, 17.5, None),
    "qatar": Method("Qatar", 18, None, 90),
    "singapore": Method("Majlis Ugama Islam Singapura", 20, 18, None),
    "france": Method("Union des organisations islamiques de France", 12, 12, None),
    "turkey": Method(
        "Diyanet, Türkiye", 18, 17, None,
        tune={"sunrise": -7, "dhuhr": 5, "asr": 4, "maghrib": 7},
    ),
    "russia": Method("Spiritual Administration of Muslims of Russia", 16, 15, None),
    "dubai": Method("Dubai", 18.2, 18.2, None, tune={"dhuhr": 3, "maghrib": 3}),
    "jakim": Method("JAKIM, Malaysia", 20, 18, None),
    "tunisia": Method("Tunisia", 18, 18, None),
    "algeria": Method("Algeria", 18, 17, None),
    "kemenag": Method("Ministry of Religious Affairs, Indonesia", 20, 18, None),
    "morocco": Method("Morocco", 19, 17, None, tune={"dhuhr": 5, "maghrib": 5}),
    "portugal": Method("Portugal", 18, None, 77, maghrib_minutes=3),
    "jordan": Method("Jordan", 18, 18, None, maghrib_minutes=5),
    "custom": Method("Custom angles", 18, 17, None),
}


def _sun_position(julian_day: float) -> tuple[float, float]:
    """Return solar declination in radians and the equation of time in hours."""
    days = julian_day - 2451545.0
    anomaly = radians((357.529 + 0.98560028 * days) % 360)
    mean_lon = (280.459 + 0.98564736 * days) % 360
    lon = radians((mean_lon + 1.915 * sin(anomaly) + 0.020 * sin(2 * anomaly)) % 360)
    obliquity = radians(23.439 - 0.00000036 * days)
    right_ascension = (degrees(atan2(cos(obliquity) * sin(lon), cos(lon))) / 15) % 24
    return asin(sin(obliquity) * sin(lon)), mean_lon / 15 - right_ascension


def _solar_noon(julian_day: float) -> float:
    return (12 - _sun_position(julian_day)[1]) % 24


def _at_angle(
    julian_day: float, latitude: float, angle: float, morning: bool = False,
) -> float | None:
    declination, equation = _sun_position(julian_day)
    denominator = cos(declination) * cos(latitude)
    if abs(denominator) < 1e-12:
        return None
    hour_angle = (-sin(radians(angle)) - sin(declination) * sin(latitude)) / denominator
    if not -1 <= hour_angle <= 1:
        return None
    hours = degrees(acos(hour_angle)) / 15
    return (12 - equation) % 24 + (-hours if morning else hours)


def _limit_twilight(
    value: float | None, endpoint: float | None, other_endpoint: float | None,
    angle: float, rule: str, morning: bool = False,
) -> float | None:
    if rule == "none" or endpoint is None or other_endpoint is None:
        return value
    fraction = {"middle of the night": 0.5, "one seventh": 1 / 7, "angle based": angle / 60}[rule]
    sign = -1 if morning else 1
    portion = ((other_endpoint - endpoint) * sign) % 24 * fraction
    if value is None or ((value - endpoint) * sign) % 24 > portion:
        return endpoint + sign * portion
    return value


def compute_times(
    date: date, lat: float, lon: float, tz: tzinfo, method: str | Method = "mwl",
    school: str = "shafi", high_lat: str = "none", offsets: dict[str, int] | None = None,
    elevation: float = 0, ramadan: bool = False,
) -> dict[str, datetime]:
    """Return rounded prayer times; omit solar events with no solution for the date."""
    convention = METHODS[method] if isinstance(method, str) else method
    latitude = radians(lat)
    # Choose the solar day whose noon is closest to local noon. Across the date
    # line the longitude and civil UTC offset can differ by a whole day.
    noon_offset = datetime.combine(date, time(12), tz).utcoffset() or timedelta()
    correction = noon_offset.total_seconds() / 3600 - lon / 15
    solar_date = date - timedelta(days=round(correction / 24))
    julian = solar_date.toordinal() + 1721424.5 - lon / 360
    horizon = 0.833 + 0.0347 * sqrt(max(0, elevation))
    sunrise = _at_angle(julian + 6 / 24, latitude, horizon, morning=True)
    sunset = _at_angle(julian + 18 / 24, latitude, horizon)
    yesterday_sunset = _at_angle(julian - 1 + 18 / 24, latitude, horizon)
    tomorrow_sunrise = _at_angle(julian + 1 + 6 / 24, latitude, horizon, morning=True)
    asr_day = julian + 13 / 24
    declination, _ = _sun_position(asr_day)
    shadow = {"shafi": 1, "hanafi": 2}[school]
    zenith = abs(latitude - declination)
    # The shadow formula requires the sun to be above the horizon at noon.
    asr = None
    if zenith < pi / 2:
        asr_angle = -degrees(atan(1 / (shadow + tan(zenith))))
        asr = _at_angle(asr_day, latitude, asr_angle)

    fajr = _at_angle(julian + 5 / 24, latitude, convention.fajr_angle, morning=True)
    fajr = _limit_twilight(
        fajr, sunrise, yesterday_sunset, convention.fajr_angle, high_lat, morning=True,
    )
    maghrib = None
    if convention.maghrib_angle is not None:
        angle = convention.maghrib_angle
        maghrib = _at_angle(julian + 18 / 24, latitude, angle)
        maghrib = _limit_twilight(maghrib, sunset, tomorrow_sunrise, angle, high_lat)
    elif sunset is not None:
        maghrib = sunset + convention.maghrib_minutes / 60

    isha = None
    isha_minutes = convention.isha_minutes
    if ramadan and convention.ramadan_isha_minutes is not None:
        isha_minutes = convention.ramadan_isha_minutes
    if isha_minutes is not None and maghrib is not None:
        isha = maghrib + isha_minutes / 60
    elif convention.isha_angle is not None:
        angle = convention.isha_angle
        isha = _at_angle(julian + 18 / 24, latitude, angle)
        isha = _limit_twilight(isha, sunset, tomorrow_sunrise, angle, high_lat)

    hours = dict(zip(TIME_KEYS, (
        fajr, sunrise, _solar_noon(julian + 12 / 24),
        asr, maghrib, isha,
    ), strict=True))
    utc_midnight = datetime.combine(solar_date, time(), UTC)
    adjustments = offsets or {}
    return {
        key: (
            utc_midnight
            + timedelta(minutes=floor((value + correction) * 60 + 0.5)
                        + convention.tune.get(key, 0) + adjustments.get(key, 0))
            - noon_offset
        ).astimezone(tz)
        for key, value in hours.items()
        if value is not None
    }


def next_prayer(
    times: dict[str, datetime], now: datetime,
) -> tuple[str, datetime] | None:
    """Return the earliest prayer strictly after now, excluding sunrise."""
    current = now.timestamp()
    return min(
        ((prayer, times[prayer]) for prayer in PRAYERS
         if prayer in times and times[prayer].timestamp() > current),
        key=lambda item: item[1].timestamp(), default=None,
    )
