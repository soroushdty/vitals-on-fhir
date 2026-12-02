# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reading counts: kept, rejected by each validator, failed to build (#80).

``ReadingCounts`` on its own, then through the validator chain that
``cli._build_orchestrator`` assembles: one reading per shipped validator, each
made to be rejected by that validator only, must add one to that validator's
count. Counts never carry a measurement value.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

import pytest

from vitals_on_fhir import cli
from vitals_on_fhir.adapters.base import ConnectionState, DeviceAdapter
from vitals_on_fhir.config import Settings
from vitals_on_fhir.fhir import VitalMapper, default_mapper_registry
from vitals_on_fhir.pipeline import ObservationSink, Orchestrator, ReadingCounts
from vitals_on_fhir.validation import ValidatorChain
from vitals_on_fhir.vitals import BloodPressure, HeartRate
from vitals_on_fhir.vitals.base import DeviceInfo, DeviceIssue, DeviceUserMatch, VitalSign

if TYPE_CHECKING:
    from fhir.resources.R4B.observation import Observation

_T0 = datetime(2026, 7, 2, 8, 0, tzinfo=UTC)


def _hr(value: float = 72.0, *, contact: bool = True, minute: int = 0) -> HeartRate:
    return HeartRate(
        effective=_T0 + timedelta(minutes=minute),
        device_id="dev",
        value=value,
        sensor_contact=contact,
    )


def _bp(systolic: float = 120.0, *, minute: int = 0, **extra: object) -> BloodPressure:
    return BloodPressure(
        effective=_T0 + timedelta(minutes=minute),
        device_id="dev",
        systolic=systolic,
        diastolic=80.0,
        **extra,  # type: ignore[arg-type]
    )


class _ListAdapter(DeviceAdapter):
    """Yields the given readings once, then ends."""

    supported_vitals: ClassVar[tuple[type[VitalSign], ...]] = (HeartRate, BloodPressure)

    def __init__(self, readings: list[VitalSign]) -> None:
        self._readings = readings
        self._state = ConnectionState.DISCONNECTED

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(manufacturer="m", model="x", identifiers={})

    @property
    def state(self) -> ConnectionState:
        return self._state

    async def connect(self) -> None:
        self._state = ConnectionState.CONNECTED

    async def disconnect(self) -> None:
        self._state = ConnectionState.DISCONNECTED

    async def vitals(self) -> AsyncIterator[VitalSign]:
        for reading in self._readings:
            yield reading


class _Sink(ObservationSink):
    def __init__(self) -> None:
        self.received: list[Observation] = []

    async def publish(self, observation: Observation) -> None:
        self.received.append(observation)


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Settings:
    """Default settings, read from an empty directory with no ``VOF_*`` variables."""
    for key in list(os.environ):
        if key.startswith("VOF_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.chdir(tmp_path)
    return Settings()


async def _noop_relay(state: ConnectionState, reason: str | None = None) -> None:
    return None


def _run_cli_pipeline(settings: Settings, readings: list[VitalSign]) -> dict[str, object]:
    """Send *readings* through the CLI-built chain; return the final counts."""
    counts = ReadingCounts()
    orchestrator = cli._build_orchestrator(
        _ListAdapter(readings),
        settings,
        patient_ref="Patient/p",
        device_ref="Device/d",
        sinks=[_Sink()],
        state_relay=_noop_relay,
        counts=counts,
    )
    asyncio.run(orchestrator.run())
    return counts.snapshot()


# --- Through the shipped validator chain -----------------------------------------

#: One reading per shipped validator that only that validator rejects.
_REJECTED_BY: dict[str, Callable[[], VitalSign]] = {
    "plausible_range": lambda: _hr(300.0, minute=1),
    "sensor_contact": lambda: _hr(contact=False, minute=2),
    "device_status": lambda: _bp(minute=3, device_issues=frozenset({DeviceIssue.BODY_MOVEMENT})),
    "device_user": lambda: _bp(minute=4, device_user=DeviceUserMatch.MISMATCH),
    "component_range": lambda: _bp(300.0, minute=5),
}


@pytest.mark.parametrize("validator", sorted(_REJECTED_BY))
def test_each_validator_counts_its_own_rejections(settings: Settings, validator: str) -> None:
    """A reading only *validator* rejects adds one to its count and nothing else."""
    counts = _run_cli_pipeline(settings, [_REJECTED_BY[validator]()])
    assert counts["rejected"] == {validator: 1}
    assert (counts["kept"], counts["failed"]) == (0, 0)


def test_duplicate_is_counted_and_the_first_reading_kept(settings: Settings) -> None:
    """A re-sent reading is a ``duplicate``; the original is kept."""
    counts = _run_cli_pipeline(settings, [_hr(), _hr()])
    assert counts["rejected"] == {"duplicate": 1}
    assert counts["kept"] == 1


def test_every_shipped_validator_is_covered(settings: Settings) -> None:
    """The tests above name every validator the CLI chain runs."""
    orchestrator = cli._build_orchestrator(
        _ListAdapter([]),
        settings,
        patient_ref="Patient/p",
        device_ref="Device/d",
        sinks=[],
        state_relay=_noop_relay,
    )
    chain_names = {validator.name for validator in orchestrator._validator_chain._validators}
    assert chain_names == {*_REJECTED_BY, "duplicate"}


def test_a_mixed_session_adds_up(settings: Settings) -> None:
    """Kept and rejected readings add up to every reading the adapter yielded."""
    readings = [
        _hr(minute=10),
        _hr(minute=11),
        _hr(minute=11),  # duplicate
        _hr(300.0, minute=12),  # implausible
        _bp(minute=13),
    ]
    counts = _run_cli_pipeline(settings, readings)
    assert counts["kept"] == 3
    assert counts["rejected"] == {"duplicate": 1, "plausible_range": 1}
    assert counts["failed"] == 0


def test_counts_carry_no_measurement_value(settings: Settings) -> None:
    """The snapshot holds counts, validator names and a time, never a reading's value."""
    counts = _run_cli_pipeline(settings, [_hr(187.0, minute=20), _bp(263.0, minute=21)])
    text = json.dumps(counts)
    assert "187" not in text
    assert "263" not in text
    assert set(counts) == {"kept", "rejected", "failed", "since"}


# --- A reading that cannot be built --------------------------------------------


class _BrokenMapper(VitalMapper):
    def to_observation(
        self, vital: VitalSign, patient_ref: str, device_ref: str, issued: datetime
    ) -> Observation:
        raise ValueError("cannot build")


def test_a_reading_that_fails_to_build_is_counted() -> None:
    """A mapper failure counts as ``failed``, not kept, and the run goes on."""
    registry = default_mapper_registry()
    registry.register(HeartRate, _BrokenMapper())  # blood pressure still builds
    counts = ReadingCounts()
    sink = _Sink()
    orchestrator = Orchestrator(
        _ListAdapter([_hr(), _bp(minute=1)]),
        ValidatorChain([]),
        registry,
        [sink],
        patient_ref="Patient/p",
        device_ref="Device/d",
        counts=counts,
    )
    asyncio.run(orchestrator.run())
    snapshot = counts.snapshot()
    assert (snapshot["kept"], snapshot["failed"], snapshot["rejected"]) == (1, 1, {})
    assert len(sink.received) == 1


# --- ReadingCounts on its own --------------------------------------------------


def test_counts_start_at_zero_and_since_is_utc() -> None:
    clock = datetime(2026, 7, 2, 10, 0, tzinfo=UTC)
    counts = ReadingCounts(now=lambda: clock)
    assert counts.snapshot() == {
        "kept": 0,
        "rejected": {},
        "failed": 0,
        "since": "2026-07-02T10:00:00+00:00",
    }


def test_clear_zeroes_the_counts_and_restarts_since() -> None:
    times = iter([_T0, _T0 + timedelta(hours=1)])
    counts = ReadingCounts(now=lambda: next(times))

    async def scenario() -> None:
        await counts.count_kept()
        await counts.count_rejected("duplicate")
        await counts.count_failed()
        await counts.clear()

    asyncio.run(scenario())
    assert counts.snapshot() == {
        "kept": 0,
        "rejected": {},
        "failed": 0,
        "since": (_T0 + timedelta(hours=1)).isoformat(),
    }


def test_snapshot_is_a_copy() -> None:
    counts = ReadingCounts()
    asyncio.run(counts.count_rejected("duplicate"))
    snapshot = counts.snapshot()
    rejected = snapshot["rejected"]
    assert isinstance(rejected, dict)
    rejected["duplicate"] = 99
    assert counts.snapshot()["rejected"] == {"duplicate": 1}


def test_listener_gets_every_change() -> None:
    seen: list[dict[str, object]] = []

    async def listener(snapshot: dict[str, object]) -> None:
        seen.append(snapshot)

    counts = ReadingCounts(listener)

    async def scenario() -> None:
        await counts.count_kept()
        await counts.count_rejected("plausible_range")
        await counts.clear()

    asyncio.run(scenario())
    assert [(s["kept"], s["rejected"]) for s in seen] == [
        (1, {}),
        (1, {"plausible_range": 1}),
        (0, {}),
    ]


def test_a_failing_listener_does_not_stop_counting(caplog: pytest.LogCaptureFixture) -> None:
    async def listener(snapshot: dict[str, object]) -> None:
        raise RuntimeError("dashboard gone")

    counts = ReadingCounts(listener)
    with caplog.at_level(logging.WARNING, logger="vitals_on_fhir.pipeline.counts"):
        asyncio.run(counts.count_kept())
    assert counts.snapshot()["kept"] == 1
    assert "listener failed" in caplog.text
