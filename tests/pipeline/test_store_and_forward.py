# SPDX-License-Identifier: AGPL-3.0-or-later
"""A cuff's queued readings, end to end: adapter → CLI-built pipeline → store (#53).

When a blood-pressure cuff reconnects it sends the readings it stored, oldest
or newest first, sometimes one twice. Here such a burst goes from a fake BLE
client through ``BloodPressureBleAdapter``, the validator chain and mappers that
``cli._build_orchestrator`` assembles, into ``InMemoryObservationStore``, and
the test checks what ADR-0001 and ADR-0007 promise:

- each stored reading keeps its own measurement time (``effective``), which
  differs from when the Observation was produced (``issued``);
- a search sorted by date returns them in measurement order, whatever order
  they arrived in;
- an exact re-send of a timestamped reading is stored once;
- a reading whose date the cuff does not know is dropped;
- a reading without a timestamp gets the time it arrived, so a re-send of it is
  stored twice (the documented limitation, ADR-0007).

``bleak`` is replaced by an in-memory fake; no ``hardware`` marker.
"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from tests.adapters.test_blood_pressure_ble_behavior import _FakeBleak, _sfloat
from vitals_on_fhir import cli
from vitals_on_fhir.adapters import ble as ble_module
from vitals_on_fhir.adapters.base import ConnectionState
from vitals_on_fhir.adapters.builtin.blood_pressure_ble import BloodPressureBleAdapter
from vitals_on_fhir.config import Settings
from vitals_on_fhir.store import InMemoryObservationStore

_ZONE = ZoneInfo("America/New_York")


@pytest.fixture
def fake_bleak(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> type[_FakeBleak]:
    """In-memory ``bleak``, and settings read from an empty directory."""
    for key in list(os.environ):
        if key.startswith("VOF_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(_FakeBleak, "clients", [])
    monkeypatch.setattr(ble_module, "_import_bleak", lambda: _FakeBleak)
    return _FakeBleak


def _reading(systolic: int, diastolic: int, when: tuple[int, int, int, int, int] | None) -> bytes:
    """A Blood Pressure Measurement in mmHg, timestamped when *when* is given."""
    flags = 0x02 if when is not None else 0x00
    data = bytes([flags]) + _sfloat(systolic) + _sfloat(diastolic) + _sfloat(0x07FF)
    if when is not None:
        year, month, day, hour, minute = when
        data += year.to_bytes(2, "little") + bytes([month, day, hour, minute, 0])
    return data


def _unknown_date(systolic: int, diastolic: int) -> bytes:
    """A timestamped reading from a cuff whose clock was never set (all-zero date)."""
    return bytes([0x02]) + _sfloat(systolic) + _sfloat(diastolic) + _sfloat(0x07FF) + bytes(7)


_BURST = [
    _reading(131, 85, (2026, 7, 3, 20, 15)),  # stored, newest first...
    _reading(124, 81, (2026, 7, 2, 8, 0)),
    _reading(128, 83, (2026, 7, 3, 7, 45)),  # ...then out of order
    _reading(124, 81, (2026, 7, 2, 8, 0)),  # exact re-send: stored once
    _unknown_date(140, 90),  # clock not set: dropped
    _reading(119, 77, None),  # no timestamp: the time it arrives
    _reading(119, 77, None),  # its re-send cannot be told apart: kept
    _reading(122, 80, (2026, 7, 4, 9, 0)),  # last, so the test knows the burst is done
]


def test_queued_burst_is_stored_in_measurement_order_once_each(
    fake_bleak: type[_FakeBleak],
) -> None:
    """The burst ends up as six Observations: ordered by measurement time, re-send dropped."""
    store = InMemoryObservationStore(max_size=100)
    adapter = BloodPressureBleAdapter(tz=_ZONE)

    async def _relay(state: ConnectionState, reason: str | None = None) -> None:
        return None

    orchestrator = cli._build_orchestrator(
        adapter,
        Settings(),
        patient_ref="Patient/local-patient",
        device_ref="Device/cuff",
        sinks=[store],
        state_relay=_relay,
    )

    async def scenario() -> tuple[list[tuple[float, float, datetime, datetime]], datetime]:
        started = datetime.now(UTC)
        run = asyncio.create_task(orchestrator.run())
        while not fake_bleak.clients or fake_bleak.clients[-1].notify_callback is None:
            await asyncio.sleep(0)
        notify = fake_bleak.clients[-1].notify_callback
        for payload in _BURST:
            notify(object(), bytearray(payload))

        async def last_one_stored() -> None:
            last = datetime(2026, 7, 4, 9, 0, tzinfo=_ZONE)
            while not await store.search(date_from=last):
                await asyncio.sleep(0.005)

        try:
            await asyncio.wait_for(last_one_stored(), timeout=5.0)
        finally:
            await adapter.disconnect()
            await asyncio.wait_for(run, timeout=5.0)

        rows = []
        for observation in await store.search(code="85354-9"):
            values = {
                c.code.coding[0].code: c.valueQuantity.value for c in observation.component or []
            }
            effective = datetime.fromisoformat(str(observation.effectiveDateTime))
            issued = datetime.fromisoformat(str(observation.issued))
            rows.append((values["8480-6"], values["8462-4"], effective, issued))
        return rows, started

    rows, started = asyncio.run(scenario())

    # Newest first by measurement time; the two untimestamped readings arrived
    # now, so they sort before the stored ones from July.
    assert [(s, d) for s, d, _, _ in rows] == [
        (119, 77),
        (119, 77),
        (122, 80),
        (131, 85),
        (128, 83),
        (124, 81),
    ]
    stored = rows[2:]
    assert [e for _, _, e, _ in stored] == [
        datetime(2026, 7, 4, 9, 0, tzinfo=_ZONE),
        datetime(2026, 7, 3, 20, 15, tzinfo=_ZONE),
        datetime(2026, 7, 3, 7, 45, tzinfo=_ZONE),
        datetime(2026, 7, 2, 8, 0, tzinfo=_ZONE),
    ]
    for _, _, effective, issued in stored:
        assert effective < started <= issued  # measured in July, produced now
    for _, _, effective, _ in rows[:2]:
        assert effective >= started  # no device time: stamped on arrival


def test_mock_bp_backlog_from_the_cli_ends_up_ordered_and_deduplicated(
    fake_bleak: type[_FakeBleak],
) -> None:
    """``mock-bp-backlog`` through the CLI-built pipeline: three stored, then live (#75)."""
    settings = Settings(mock_interval=0.01)
    store = InMemoryObservationStore(max_size=100)
    adapter = cli._resolve_adapter("mock-bp-backlog", settings)

    async def _relay(state: ConnectionState, reason: str | None = None) -> None:
        return None

    orchestrator = cli._build_orchestrator(
        adapter,
        settings,
        patient_ref="Patient/local-patient",
        device_ref="Device/mock",
        sinks=[store],
        state_relay=_relay,
    )

    async def scenario() -> tuple[list[tuple[float, float, datetime, datetime]], datetime]:
        started = datetime.now(UTC)
        run = asyncio.create_task(orchestrator.run())

        async def two_live_readings_stored() -> None:
            while len(await store.search(date_from=started)) < 2:
                await asyncio.sleep(0.005)

        try:
            await asyncio.wait_for(two_live_readings_stored(), timeout=5.0)
        finally:
            await adapter.disconnect()
            await asyncio.wait_for(run, timeout=5.0)

        rows = []
        for observation in await store.search(code="85354-9"):
            values = {
                c.code.coding[0].code: c.valueQuantity.value for c in observation.component or []
            }
            effective = datetime.fromisoformat(str(observation.effectiveDateTime))
            issued = datetime.fromisoformat(str(observation.issued))
            rows.append((values["8480-6"], values["8462-4"], effective, issued))
        return rows, started

    rows, started = asyncio.run(scenario())

    live = [row for row in rows if row[2] >= started]
    stored = [row for row in rows if row[2] < started]
    assert len(live) >= 2
    assert all((s, d) == (118, 76) for s, d, _, _ in live)
    # Newest first; the re-sent 124/81 is stored once.
    assert [(s, d) for s, d, _, _ in stored] == [(131, 85), (128, 83), (124, 81)]
    effective_times = [e for _, _, e, _ in rows]
    assert effective_times == sorted(effective_times, reverse=True)
    for _, _, effective, issued in stored:
        assert effective < started <= issued
