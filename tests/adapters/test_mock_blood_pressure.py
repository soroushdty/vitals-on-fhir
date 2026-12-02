# SPDX-License-Identifier: AGPL-3.0-or-later
"""Contract suite and emission-mode tests for ``MockBloodPressureAdapter``.

Runs the reusable ``DeviceAdapterContract`` against the mock blood-pressure
adapter and verifies each emission mode produces the intended reading so the
component validator chain and the store-and-forward path can be exercised
without hardware. ``bleak`` is never imported here.

Requirements: FR-HH-9, FR-HH-6, NFR-HH-6.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from tests.adapters.contract import DeviceAdapterContract
from vitals_on_fhir.adapters.builtin.mock import (
    BloodPressureEmissionMode,
    MockBloodPressureAdapter,
)
from vitals_on_fhir.vitals import BloodPressure


class TestMockBloodPressureAdapterContract(DeviceAdapterContract):
    """``MockBloodPressureAdapter`` must pass the full ``DeviceAdapter`` contract suite."""

    adapter_cls = MockBloodPressureAdapter

    def make_adapter(self) -> MockBloodPressureAdapter:
        """Return a default mock BP adapter instance for the contract checks."""
        return MockBloodPressureAdapter()


async def _first_reading(adapter: MockBloodPressureAdapter) -> BloodPressure:
    """Connect, take one reading, and disconnect."""
    await adapter.connect()
    try:
        async for vital in adapter.vitals():
            assert isinstance(vital, BloodPressure)
            return vital
        raise AssertionError("vitals() ended before yielding a reading")
    finally:
        await adapter.disconnect()


def test_valid_mode_emits_in_range_reading() -> None:
    """The VALID mode emits a systolic/diastolic reading inside the default range."""
    adapter = MockBloodPressureAdapter(BloodPressureEmissionMode.VALID, count=1)
    reading = asyncio.run(_first_reading(adapter))
    assert reading.systolic == 118.0
    assert reading.diastolic == 76.0
    assert reading.effective.tzinfo is not None


def test_implausible_systolic_mode() -> None:
    """The IMPLAUSIBLE_SYSTOLIC mode emits an out-of-range systolic."""
    adapter = MockBloodPressureAdapter(BloodPressureEmissionMode.IMPLAUSIBLE_SYSTOLIC, count=1)
    reading = asyncio.run(_first_reading(adapter))
    assert reading.systolic == 300.0


def test_implausible_diastolic_mode() -> None:
    """The IMPLAUSIBLE_DIASTOLIC mode emits an out-of-range diastolic."""
    adapter = MockBloodPressureAdapter(BloodPressureEmissionMode.IMPLAUSIBLE_DIASTOLIC, count=1)
    reading = asyncio.run(_first_reading(adapter))
    assert reading.diastolic == 200.0


def test_store_and_forward_mode_has_past_effective_time() -> None:
    """The STORE_AND_FORWARD mode emits a reading whose ``effective`` is in the past."""
    adapter = MockBloodPressureAdapter(BloodPressureEmissionMode.STORE_AND_FORWARD, count=1)
    reading = asyncio.run(_first_reading(adapter))
    assert reading.effective < datetime.now(UTC)
    # Comfortably in the past (the mode subtracts several minutes).
    assert (datetime.now(UTC) - reading.effective).total_seconds() > 60


async def _all_readings(adapter: MockBloodPressureAdapter) -> list[BloodPressure]:
    """Connect, take every reading up to the adapter's ``count``, and disconnect."""
    await adapter.connect()
    try:
        return [vital async for vital in adapter.vitals() if isinstance(vital, BloodPressure)]
    finally:
        await adapter.disconnect()


def test_backlog_mode_sends_the_stored_readings_first_then_live_ones() -> None:
    """BACKLOG: a cuff's stored readings, out of order and one twice, then live ones (#75)."""
    adapter = MockBloodPressureAdapter(BloodPressureEmissionMode.BACKLOG, count=6, interval=0)
    before = datetime.now(UTC)
    readings = asyncio.run(_all_readings(adapter))
    after = datetime.now(UTC)

    stored, live = readings[:4], readings[4:]
    connected = before.replace(second=0, microsecond=0)
    ages = [connected - r.effective for r in stored]
    # Allow for the minute turning over between ``before`` and the adapter's clock.
    assert ages in (
        [timedelta(hours=2), timedelta(hours=25), timedelta(hours=14), timedelta(hours=25)],
        [
            timedelta(hours=2, minutes=-1),
            timedelta(hours=25, minutes=-1),
            timedelta(hours=14, minutes=-1),
            timedelta(hours=25, minutes=-1),
        ],
    )
    assert [(r.systolic, r.diastolic) for r in stored] == [
        (131.0, 85.0),
        (124.0, 81.0),
        (128.0, 83.0),
        (124.0, 81.0),
    ]
    assert stored[1] == stored[3]  # the re-send is identical, so the duplicate check drops it
    assert all(r.effective.second == 0 and r.effective.microsecond == 0 for r in stored)
    assert len(live) == 2
    assert all(before <= r.effective <= after for r in live)
    assert [(r.systolic, r.diastolic) for r in live] == [(118.0, 76.0)] * 2
