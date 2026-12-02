# SPDX-License-Identifier: AGPL-3.0-or-later
"""Every vital sign requires a timezone-aware ``effective`` (FR-HH-6, #53).

A naive datetime has no instant of its own: the mapper would read it as the
host's local time, so the same reading would mean a different moment on
another machine.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from vitals_on_fhir.vitals import (
    BloodPressure,
    BodyTemperature,
    BodyWeight,
    HeartRate,
    OxygenSaturation,
)
from vitals_on_fhir.vitals.base import VitalSign

_MAKERS: dict[str, Callable[[datetime], VitalSign]] = {
    "HeartRate": lambda t: HeartRate(effective=t, device_id="d", value=72.0),
    "OxygenSaturation": lambda t: OxygenSaturation(effective=t, device_id="d", value=97.0),
    "BloodPressure": lambda t: BloodPressure(
        effective=t, device_id="d", systolic=120.0, diastolic=80.0
    ),
    "BodyTemperature": lambda t: BodyTemperature(effective=t, device_id="d", value=36.8),
    "BodyWeight": lambda t: BodyWeight(effective=t, device_id="d", value=70.0),
}


@pytest.mark.parametrize("name", sorted(_MAKERS))
def test_naive_effective_is_rejected(name: str) -> None:
    """A datetime without a zone is refused, naming the vital and not the time."""
    with pytest.raises(ValueError, match=rf"^{name}\.effective must be timezone-aware") as exc:
        _MAKERS[name](datetime(2026, 7, 4, 9, 30))

    assert "2026" not in str(exc.value)


@pytest.mark.parametrize("name", sorted(_MAKERS))
@pytest.mark.parametrize(
    "tz",
    [UTC, ZoneInfo("America/Phoenix"), timezone(timedelta(hours=5, minutes=30))],
    ids=["utc", "zoneinfo", "fixed-offset"],
)
def test_aware_effective_is_accepted(name: str, tz: timezone | ZoneInfo) -> None:
    """Any zone will do, as long as the instant is fixed."""
    reading = _MAKERS[name](datetime(2026, 7, 4, 9, 30, tzinfo=tz))

    assert reading.effective.utcoffset() is not None
