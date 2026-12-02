# SPDX-License-Identifier: AGPL-3.0-or-later
"""A reading from a device whose clock is not set is dropped, and says why (#53, ADR-0007).

A Blood Pressure, Temperature or Weight Measurement with an unknown date (year,
month or day 0) has no usable measurement time. Each parser drops it, as
before, but now logs the reason at ``INFO`` so the user can set the clock. A
date that is merely invalid (month 13) is still dropped at ``DEBUG``. Neither
message carries the measurement value.
"""

from __future__ import annotations

import logging
import struct
from collections.abc import Callable

import pytest

from vitals_on_fhir.adapters.ble import GattCharacteristicParser
from vitals_on_fhir.adapters.bp_parser import BloodPressureMeasurementParser
from vitals_on_fhir.adapters.temp_parser import TemperatureMeasurementParser
from vitals_on_fhir.adapters.weight_parser import WeightMeasurementParser


def _timestamp(year: int, month: int, day: int) -> bytes:
    return year.to_bytes(2, "little") + bytes([month, day, 9, 30, 0])


def _bp(ts: bytes) -> bytes:
    # 137/89 mmHg, MAP 105: SFLOATs with exponent 0.
    return bytes([0x02]) + b"".join(v.to_bytes(2, "little") for v in (137, 89, 105)) + ts


def _temp(ts: bytes) -> bytes:
    return bytes([0x02]) + struct.pack("<I", ((-1 & 0xFF) << 24) | 383) + ts  # 38.3 Cel


def _weight(ts: bytes) -> bytes:
    return bytes([0x02]) + (15123).to_bytes(2, "little") + ts  # 75.615 kg


_CASES: dict[str, tuple[Callable[[], GattCharacteristicParser], Callable[[bytes], bytes], str]] = {
    "blood-pressure": (lambda: BloodPressureMeasurementParser("cuff"), _bp, "137"),
    "body-temperature": (lambda: TemperatureMeasurementParser("thermometer"), _temp, "38.3"),
    "body-weight": (lambda: WeightMeasurementParser("scale"), _weight, "75.6"),
}


@pytest.mark.parametrize("kind", sorted(_CASES))
@pytest.mark.parametrize("date", [(0, 0, 0), (0, 7, 4), (2026, 0, 4), (2026, 7, 0)])
def test_unknown_date_is_dropped_with_a_reason_at_info(
    caplog: pytest.LogCaptureFixture, kind: str, date: tuple[int, int, int]
) -> None:
    """The reading is dropped, and one INFO record says the clock is not set."""
    make_parser, payload, value = _CASES[kind]

    with caplog.at_level(logging.DEBUG):
        assert make_parser().parse(payload(_timestamp(*date))) is None

    info = [r.getMessage() for r in caplog.records if r.levelno >= logging.INFO]
    assert info == [
        f"Skipping a {kind} reading: the device's clock is not set (it reports an "
        "unknown date). Set its clock, for example in the device's app."
    ]
    assert all(value not in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("kind", sorted(_CASES))
def test_invalid_date_is_still_dropped_quietly(caplog: pytest.LogCaptureFixture, kind: str) -> None:
    """A reserved month is a malformed payload, not an unset clock: DEBUG only."""
    make_parser, payload, _value = _CASES[kind]

    with caplog.at_level(logging.DEBUG):
        assert make_parser().parse(payload(_timestamp(2026, 13, 4))) is None

    assert [r for r in caplog.records if r.levelno >= logging.INFO] == []
    assert any("invalid timestamp" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("kind", sorted(_CASES))
def test_known_date_is_kept(kind: str) -> None:
    """A set clock gives a reading, as before."""
    make_parser, payload, _value = _CASES[kind]

    assert make_parser().parse(payload(_timestamp(2026, 7, 4))) is not None
