# SPDX-License-Identifier: AGPL-3.0-or-later
"""``decode_timestamp`` with zones other than UTC (#56).

A device's date-time field has no zone. With ``tz`` set (the ``timezone``
setting), the wall clock it shows is read as a time in that zone. In UTC,
``replace(tzinfo=tz)`` and ``astimezone(tz)`` happen to agree, so these tests use
zones with other offsets, a half-hour offset, and both sides of a daylight-saving
change.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from vitals_on_fhir.adapters.datetime_field import (
    TIMESTAMP_SIZE,
    decode_timestamp,
    timestamp_is_unknown,
)


def _field(year: int, month: int, day: int, hour: int, minute: int, second: int) -> bytes:
    """Encode an org.bluetooth date-time field (uint16 year, then six uint8)."""
    return year.to_bytes(2, "little") + bytes([month, day, hour, minute, second])


@pytest.mark.parametrize(
    ("zone", "wall_clock", "offset_hours"),
    [
        ("America/Phoenix", (2026, 1, 15, 8, 0, 0), -7),
        ("America/Phoenix", (2026, 7, 15, 8, 0, 0), -7),  # no daylight saving
        ("America/New_York", (2026, 1, 15, 8, 0, 0), -5),
        ("America/New_York", (2026, 7, 15, 8, 0, 0), -4),  # daylight saving
        ("Asia/Kolkata", (2026, 7, 15, 8, 0, 0), 5.5),
        ("Australia/Sydney", (2026, 1, 15, 8, 0, 0), 11),  # southern summer
    ],
)
def test_wall_clock_is_read_in_the_configured_zone(
    zone: str, wall_clock: tuple[int, int, int, int, int, int], offset_hours: float
) -> None:
    """The fields stay as the device showed them; the offset is the zone's on that date."""
    result = decode_timestamp(_field(*wall_clock), 0, ZoneInfo(zone))

    assert result is not None
    fields = (result.year, result.month, result.day, result.hour, result.minute, result.second)
    assert fields == wall_clock
    assert result.utcoffset() == timedelta(hours=offset_hours)


def test_same_wall_clock_in_two_zones_is_two_instants() -> None:
    """08:00 in Phoenix and 08:00 in Kolkata are 12.5 hours apart."""
    data = _field(2026, 7, 15, 8, 0, 0)

    phoenix = decode_timestamp(data, 0, ZoneInfo("America/Phoenix"))
    kolkata = decode_timestamp(data, 0, ZoneInfo("Asia/Kolkata"))

    assert phoenix is not None and kolkata is not None
    assert phoenix - kolkata == timedelta(hours=12, minutes=30)


def test_offset_into_a_payload() -> None:
    """The field is read at *offset*, as the parsers call it after other fields."""
    data = b"\x00\x11\x22" + _field(2026, 3, 1, 23, 59, 59) + b"\x33"
    result = decode_timestamp(data, 3, ZoneInfo("America/Phoenix"))

    assert result == datetime(2026, 3, 1, 23, 59, 59, tzinfo=ZoneInfo("America/Phoenix"))
    assert TIMESTAMP_SIZE == 7


# --- A clock that was never set (#53, ADR-0007) ---------------------------------


@pytest.mark.parametrize(
    ("fields", "unknown"),
    [
        ((0, 0, 0, 0, 0, 0), True),  # all zero: a clock never set
        ((0, 7, 4, 9, 30, 0), True),  # year not known
        ((2026, 0, 4, 9, 30, 0), True),  # month not known
        ((2026, 7, 0, 9, 30, 0), True),  # day not known
        ((2026, 7, 4, 0, 0, 0), False),  # midnight is a real time
        ((2026, 13, 4, 9, 30, 0), False),  # reserved month: invalid, but not "unknown"
        ((2026, 2, 30, 9, 30, 0), False),  # no such date: invalid, but not "unknown"
    ],
)
def test_unknown_date_is_recognised(fields: tuple[int, ...], unknown: bool) -> None:
    """Year, month or day 0 means "not known" (GSS Date Time); other bad dates are just invalid."""
    data = _field(*fields)

    assert timestamp_is_unknown(data, 0) is unknown
    if unknown:
        assert decode_timestamp(data, 0) is None


@pytest.mark.parametrize(
    ("year", "valid"),
    [(1, False), (1000, False), (1581, False), (1582, True), (9999, True), (10000, False)],
)
def test_reserved_years_are_invalid(year: int, valid: bool) -> None:
    """Only years 1582 to 9999 are valid (GSS 2026-09-09, §3.80); others are reserved."""
    data = _field(year, 7, 4, 9, 30, 0)
    result = decode_timestamp(data, 0, ZoneInfo("UTC"))

    assert (result is not None) is valid
    if valid:
        assert result is not None and result.year == year
    assert not timestamp_is_unknown(data, 0)  # reserved, not "unknown": dropped at DEBUG
