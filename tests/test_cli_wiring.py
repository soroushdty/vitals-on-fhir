# SPDX-License-Identifier: AGPL-3.0-or-later
"""How ``cli.py`` wires settings into the pipeline (#56).

- ``_build_orchestrator`` gives each vital sign the plausibility bounds from its
  own settings, and its chain holds every validator the pipeline relies on.
  The readings go through the chain the CLI built, so deleting or swapping a
  line of the wiring fails a test (the validator tests build their overrides by
  hand and cannot catch that).
- ``_resolve_adapter`` maps each mock short name to its class, paced by
  ``mock_interval``.
- The ``timezone`` setting reaches the parsers of the three adapters that
  decode a device timestamp, through ``_run``.

No server is started and no ``bleak`` is imported.
"""

from __future__ import annotations

import asyncio
import os
import struct
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from vitals_on_fhir import cli
from vitals_on_fhir.adapters import (
    BloodPressureEmissionMode,
    MockBloodPressureAdapter,
    MockOximeterAdapter,
    MockThermometerAdapter,
    MockWeightAdapter,
)
from vitals_on_fhir.adapters.base import ConnectionState
from vitals_on_fhir.api import AnonymousAuthenticator
from vitals_on_fhir.config import Settings
from vitals_on_fhir.validation.base import ValidationResult
from vitals_on_fhir.vitals import (
    BloodPressure,
    BodyTemperature,
    BodyWeight,
    HeartRate,
    OxygenSaturation,
)
from vitals_on_fhir.vitals.base import DeviceIssue, DeviceUserMatch, VitalSign

_T0 = datetime(2026, 10, 8, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No ambient ``VOF_*`` variables, ``.env`` or ``config.yaml``."""
    for key in list(os.environ):
        if key.startswith("VOF_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.chdir(tmp_path)


def _chain_run(settings: Settings) -> Callable[[VitalSign], ValidationResult]:
    """The validator chain ``_build_orchestrator`` assembles for *settings*."""

    async def _relay(state: ConnectionState, reason: str | None = None) -> None:
        return None

    orchestrator = cli._build_orchestrator(
        MockThermometerAdapter(),
        settings,
        patient_ref="Patient/p",
        device_ref="Device/d",
        sinks=[],
        state_relay=_relay,
    )
    return orchestrator._validator_chain.run


class _Clock:
    """Distinct ``effective`` times, so the duplicate check never interferes."""

    def __init__(self) -> None:
        self._n = 0

    def __call__(self) -> datetime:
        self._n += 1
        return _T0 + timedelta(seconds=self._n)


# --- Plausibility bounds: each setting reaches its own vital -------------------

# (vital, min setting, max setting, custom range inside the default,
#  below / inside / above the custom range — below and above are inside the default)
_SCALAR_CASES = [
    (HeartRate, "hr_min", "hr_max", (60.0, 100.0), (59.0, 80.0, 101.0)),
    (OxygenSaturation, "spo2_min", "spo2_max", (90.0, 99.0), (89.0, 95.0, 99.5)),
    (BodyTemperature, "temp_min", "temp_max", (35.0, 39.0), (34.9, 37.0, 39.1)),
    (BodyWeight, "weight_min", "weight_max", (40.0, 120.0), (39.0, 70.0, 121.0)),
]


@pytest.mark.parametrize(
    ("vital_class", "min_key", "max_key", "bounds", "values"),
    _SCALAR_CASES,
    ids=[case[0].__name__ for case in _SCALAR_CASES],
)
def test_scalar_bounds_come_from_their_own_settings(
    vital_class: type,
    min_key: str,
    max_key: str,
    bounds: tuple[float, float],
    values: tuple[float, float, float],
) -> None:
    """``VOF_<VITAL>_MIN/MAX`` set the bounds for that vital sign and no other."""
    run = _chain_run(Settings(**{min_key: bounds[0], max_key: bounds[1]}))
    clock = _Clock()
    below, inside, above = values

    def check(value: float) -> ValidationResult:
        return run(vital_class(effective=clock(), device_id="d", value=value))

    assert check(inside).accepted
    for value in (below, above):
        result = check(value)
        assert not result.accepted, value
        assert result.validator_name == "plausible_range"


def test_custom_bounds_of_one_vital_do_not_move_another() -> None:
    """Narrow heart-rate bounds leave SpO2, temperature and weight on their defaults."""
    run = _chain_run(Settings(hr_min=60.0, hr_max=100.0))
    clock = _Clock()

    # Each value is outside every other vital's custom range above, inside its default.
    assert run(OxygenSaturation(effective=clock(), device_id="d", value=75.0)).accepted
    assert run(BodyTemperature(effective=clock(), device_id="d", value=30.0)).accepted
    assert run(BodyWeight(effective=clock(), device_id="d", value=10.0)).accepted


@pytest.mark.parametrize(
    ("systolic", "diastolic", "accepted"),
    [
        (120.0, 80.0, True),
        (89.0, 80.0, False),  # systolic below VOF_BP_SYSTOLIC_MIN
        (141.0, 80.0, False),  # systolic above VOF_BP_SYSTOLIC_MAX
        (120.0, 59.0, False),  # diastolic below VOF_BP_DIASTOLIC_MIN
        (120.0, 91.0, False),  # diastolic above VOF_BP_DIASTOLIC_MAX
    ],
)
def test_blood_pressure_bounds_come_from_their_own_settings(
    systolic: float, diastolic: float, accepted: bool
) -> None:
    """``VOF_BP_*`` set each blood-pressure component's bounds (defaults would accept all)."""
    run = _chain_run(
        Settings(
            bp_systolic_min=90.0,
            bp_systolic_max=140.0,
            bp_diastolic_min=60.0,
            bp_diastolic_max=90.0,
        )
    )
    result = run(
        BloodPressure(effective=_T0, device_id="d", systolic=systolic, diastolic=diastolic)
    )

    assert result.accepted is accepted
    if not accepted:
        assert result.validator_name == "component_range"


# --- The chain holds every validator --------------------------------------------


@pytest.mark.parametrize(
    ("make_reading", "validator"),
    [
        (
            lambda t: HeartRate(effective=t, device_id="d", value=72.0, sensor_contact=False),
            "sensor_contact",
        ),
        (
            lambda t: BloodPressure(
                effective=t,
                device_id="d",
                systolic=120.0,
                diastolic=80.0,
                device_issues=frozenset({DeviceIssue.CUFF_TOO_LOOSE}),
            ),
            "device_status",
        ),
        (
            lambda t: BloodPressure(
                effective=t,
                device_id="d",
                systolic=120.0,
                diastolic=80.0,
                device_user=DeviceUserMatch.MISMATCH,
            ),
            "device_user",
        ),
    ],
    ids=["sensor-contact", "device-status", "device-user"],
)
def test_cli_chain_rejects_with_each_validator(
    make_reading: Callable[[datetime], VitalSign], validator: str
) -> None:
    """The CLI's chain includes the sensor-contact, device-status and device-user checks."""
    result = _chain_run(Settings())(make_reading(_T0))

    assert not result.accepted
    assert result.validator_name == validator


def test_cli_chain_drops_an_exact_re_send() -> None:
    """The CLI's chain includes the duplicate check: the same reading twice is kept once."""
    run = _chain_run(Settings())

    first = run(BloodPressure(effective=_T0, device_id="d", systolic=125.0, diastolic=82.0))
    again = run(BloodPressure(effective=_T0, device_id="d", systolic=125.0, diastolic=82.0))

    assert first.accepted
    assert not again.accepted
    assert again.validator_name == "duplicate"


# --- Mock short names ------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "adapter_class"),
    [
        ("mock-bp", MockBloodPressureAdapter),
        ("mock-spo2", MockOximeterAdapter),
        ("mock-temp", MockThermometerAdapter),
        ("mock-weight", MockWeightAdapter),
    ],
)
def test_mock_short_names_resolve_to_their_adapters(name: str, adapter_class: type) -> None:
    """Each ``mock-*`` name builds its own mock adapter."""
    adapter = cli._resolve_adapter(name, Settings())

    assert type(adapter) is adapter_class


def test_mock_bp_backlog_selects_the_backlog_mode() -> None:
    """``mock-bp-backlog`` is the blood-pressure mock replaying a stored backlog (#75)."""
    adapter = cli._resolve_adapter("mock-bp-backlog", Settings())

    assert type(adapter) is MockBloodPressureAdapter
    assert adapter._emission_mode is BloodPressureEmissionMode.BACKLOG
    assert cli._resolve_adapter("mock-bp", Settings())._emission_mode is (
        BloodPressureEmissionMode.VALID
    )


@pytest.mark.parametrize(
    "name", ["mock", "mock-bp", "mock-bp-backlog", "mock-spo2", "mock-temp", "mock-weight"]
)
def test_every_mock_waits_mock_interval_between_readings(name: str) -> None:
    """``VOF_MOCK_INTERVAL`` paces every mock; none falls back to its fast test default (#75)."""
    adapter = cli._resolve_adapter(name, Settings(mock_interval=2.5))

    assert adapter._interval == 2.5


# --- The timezone setting reaches the parsers ------------------------------------

_WALL_CLOCK = (2026, 7, 4, 9, 30, 15)


def _timestamp() -> bytes:
    year, month, day, hour, minute, second = _WALL_CLOCK
    return year.to_bytes(2, "little") + bytes([month, day, hour, minute, second])


def _bp_payload() -> bytes:
    sfloat = [v.to_bytes(2, "little") for v in (120, 80, 93)]  # exponent 0
    return bytes([0x02]) + b"".join(sfloat) + _timestamp()


def _temp_payload() -> bytes:
    raw = ((-1 & 0xFF) << 24) | 368  # 36.8, a FLOAT with exponent -1
    return bytes([0x02]) + struct.pack("<I", raw) + _timestamp()


def _weight_payload() -> bytes:
    return bytes([0x02]) + (14000).to_bytes(2, "little") + _timestamp()  # 70 kg


_TIMESTAMPED = {"bp": _bp_payload, "temp": _temp_payload, "weight": _weight_payload}


@pytest.mark.parametrize("adapter_spec", sorted(_TIMESTAMPED))
@pytest.mark.parametrize(
    ("zone", "offset_hours"),
    [("America/Phoenix", -7), ("Asia/Kolkata", 5.5), ("America/New_York", -4)],
)
def test_timezone_setting_reaches_the_parser_through_run(
    monkeypatch: pytest.MonkeyPatch, adapter_spec: str, zone: str, offset_hours: float
) -> None:
    """``timezone`` → ``_run`` → adapter → parser: the device's wall clock is read in that zone.

    None of these zones is UTC, so interpreting the wall clock in the host's zone
    instead (``astimezone``), or dropping the setting on the way, gives a
    different instant. New York is on daylight time on 4 July.
    """
    built: dict[str, Any] = {}
    real_resolve = cli._resolve_adapter

    class _Stop(Exception):
        pass

    def capture(*args: Any, **kwargs: Any) -> Any:
        built["adapter"] = real_resolve(*args, **kwargs)
        raise _Stop

    monkeypatch.setattr(cli, "_resolve_adapter", capture)
    with pytest.raises(_Stop):
        asyncio.run(cli._run(Settings(timezone=zone), adapter_spec, AnonymousAuthenticator()))

    reading = built["adapter"]._build_parser().parse(_TIMESTAMPED[adapter_spec]())

    assert reading is not None
    effective = reading.effective
    assert (
        effective.year,
        effective.month,
        effective.day,
        effective.hour,
        effective.minute,
        effective.second,
    ) == _WALL_CLOCK
    assert effective.utcoffset() == timedelta(hours=offset_hours)
