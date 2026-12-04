"""Convert local civil dates using the Umm al-Qura calendar."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from hijridate import Gregorian
from hijridate.locales import EnglishLocale

MAX_ADJUSTMENT = 2
_MONTH_NAMES_AR = (
    "محرم", "صفر", "ربيع الأول", "ربيع الآخر", "جمادى الأولى", "جمادى الآخرة",
    "رجب", "شعبان", "رمضان", "شوال", "ذو القعدة", "ذو الحجة",
)


@dataclass(frozen=True)
class HijriDate:
    """An adjusted Hijri calendar date."""

    year: int
    month: int
    day: int

    @property
    def month_name_en(self) -> str:
        """Return the English name of the Hijri month."""
        return EnglishLocale.month_names[self.month - 1]

    @property
    def month_name_ar(self) -> str:
        """Return the Arabic name of the Hijri month."""
        return _MONTH_NAMES_AR[self.month - 1]

    @property
    def is_ramadan(self) -> bool:
        """Return whether the month is Ramadan."""
        return self.month == 9

    def isoformat(self) -> str:
        """Format the Hijri year, month, and day as YYYY-MM-DD."""
        return f"{self.year:04d}-{self.month:02d}-{self.day:02d}"


def to_hijri(day: date, adjustment: int = 0) -> HijriDate:
    """Convert a civil day, so its Fajr and Maghrib share one fasting date.

    A positive adjustment advances the local date relative to Umm al-Qura.
    """
    adjustment = max(-MAX_ADJUSTMENT, min(MAX_ADJUSTMENT, adjustment))
    try:
        adjusted = day + timedelta(days=adjustment)
        converted = Gregorian.fromdate(adjusted).to_hijri()
    except (OverflowError, ValueError) as err:
        raise ValueError(
            f"{day.isoformat()} with adjustment {adjustment:+d} is outside the Umm al-Qura range"
        ) from err
    return HijriDate(converted.year, converted.month, converted.day)


def is_ramadan(day: date, adjustment: int = 0) -> bool:
    """Return whether the adjusted civil date falls in Ramadan."""
    return to_hijri(day, adjustment).is_ramadan
