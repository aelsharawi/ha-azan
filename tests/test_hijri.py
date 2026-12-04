"""Verify Umm al-Qura dates, adjustments, and month names."""

from __future__ import annotations

from datetime import date

import pytest


@pytest.mark.parametrize(
    ("day", "expected", "ramadan"),
    [
        (date(2025, 3, 1), "1446-09-01", True),
        (date(2025, 3, 29), "1446-09-29", True),
        (date(2025, 3, 30), "1446-10-01", False),
        (date(2026, 2, 18), "1447-09-01", True),
        (date(2026, 12, 4), "1448-06-24", False),
    ],
)
def test_conversion(hijri, day, expected, ramadan):
    result = hijri.to_hijri(day)
    assert result.isoformat() == expected
    assert result.is_ramadan is ramadan
    assert hijri.is_ramadan(day) is ramadan


def test_local_adjustments(hijri):
    assert hijri.to_hijri(date(2025, 2, 28), 1) == hijri.HijriDate(1446, 9, 1)
    assert hijri.to_hijri(date(2025, 3, 30), -1) == hijri.HijriDate(1446, 9, 29)
    day = date(2025, 3, 29)
    assert not hijri.is_ramadan(day, 1)
    assert hijri.to_hijri(day, 50) == hijri.HijriDate(1446, 10, 2)
    assert hijri.to_hijri(day, -50) == hijri.HijriDate(1446, 9, 27)


def test_month_names(hijri):
    assert [hijri.HijriDate(1446, month, 1).month_name_ar for month in range(1, 13)] == [
        "محرم", "صفر", "ربيع الأول", "ربيع الآخر", "جمادى الأولى", "جمادى الآخرة",
        "رجب", "شعبان", "رمضان", "شوال", "ذو القعدة", "ذو الحجة",
    ]
    assert hijri.HijriDate(1446, 9, 1).month_name_en == "Ramadan"
    assert hijri.HijriDate(1446, 10, 1).month_name_en == "Shawwal"


@pytest.mark.parametrize(("day", "adjustment"), [(date(1800, 1, 1), 0), (date.max, 1)])
def test_outside_supported_range(hijri, day, adjustment):
    with pytest.raises(ValueError, match=f"{day.isoformat()}.*outside the Umm al-Qura range"):
        hijri.to_hijri(day, adjustment)
