# SPDX-License-Identifier: AGPL-3.0-or-later
"""A blood-pressure payload through ``BloodPressureBleAdapter``, end to end (#56).

The adapter's other tests are structural, and the shared lifecycle is tested
with a heart-rate stub. Here a Blood Pressure Measurement goes from a fake BLE
client's indication through the adapter's own ``BleConnection`` and parser to
a ``BloodPressure`` reading, with the adapter's settings (``tz``,
``device_user_id``) applied. ``bleak`` is replaced by an in-memory fake, so
there is no ``hardware`` marker.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest

from vitals_on_fhir.adapters import ble as ble_module
from vitals_on_fhir.adapters.base import ConnectionState
from vitals_on_fhir.adapters.builtin.blood_pressure_ble import (
    BLOOD_PRESSURE_MEASUREMENT_UUID,
    BloodPressureBleAdapter,
)
from vitals_on_fhir.vitals import BloodPressure
from vitals_on_fhir.vitals.base import DeviceIssue, DeviceUserMatch

# Flags of the Blood Pressure Measurement characteristic (GSS), restated here.
_KPA = 0x01
_TIMESTAMP = 0x02
_PULSE_RATE = 0x04
_USER_ID = 0x08
_STATUS = 0x10


def _sfloat(mantissa: int, exponent: int = 0) -> bytes:
    """Encode a 16-bit IEEE-11073 SFLOAT, little-endian."""
    return (((exponent & 0x0F) << 12) | (mantissa & 0x0FFF)).to_bytes(2, "little")


def _payload(
    systolic: int,
    diastolic: int,
    *,
    flags: int = 0,
    exponent: int = 0,
    user_id: int = 0,
    status: int = 0,
) -> bytes:
    """Build a Blood Pressure Measurement; optional fields follow in GSS order."""
    data = bytes([flags]) + _sfloat(systolic, exponent) + _sfloat(diastolic, exponent)
    data += _sfloat(0x07FF)  # mean arterial pressure: NaN, not used
    if flags & _TIMESTAMP:
        data += (2026).to_bytes(2, "little") + bytes([7, 15, 8, 30, 0])
    if flags & _PULSE_RATE:
        data += _sfloat(64)
    if flags & _USER_ID:
        data += bytes([user_id])
    if flags & _STATUS:
        data += status.to_bytes(2, "little")
    return data


class _FakeClient:
    """Async stand-in for ``bleak.BleakClient`` that records what it was asked to do."""

    def __init__(self, device: object, disconnected_callback: object = None) -> None:
        self.notify_callback: Callable[[object, bytearray], None] | None = None
        self.subscribed_to: str | None = None
        self.connected = False

    async def connect(self) -> None:
        self.connected = True

    async def start_notify(self, uuid: str, callback: Callable[[object, bytearray], None]) -> None:
        self.subscribed_to = uuid
        self.notify_callback = callback

    async def stop_notify(self, _uuid: str) -> None:
        self.notify_callback = None

    async def disconnect(self) -> None:
        self.connected = False


class _FakeDevice:
    name = "Fake Cuff"
    address = "AA:BB:CC:DD:EE:FF"


class _FakeScanner:
    @staticmethod
    async def discover(*, service_uuids: list[str]) -> list[_FakeDevice]:  # noqa: ARG004
        return [_FakeDevice()]


class _FakeBleak:
    """Fake ``bleak`` module: one scanner, and the clients it hands out."""

    BleakScanner = _FakeScanner
    clients: list[_FakeClient] = []

    @classmethod
    def BleakClient(  # noqa: N802 - mirrors bleak's class name
        cls, device: object, disconnected_callback: object = None
    ) -> _FakeClient:
        client = _FakeClient(device, disconnected_callback)
        cls.clients.append(client)
        return client


@pytest.fixture
def fake_bleak(monkeypatch: pytest.MonkeyPatch) -> type[_FakeBleak]:
    """Replace ``_import_bleak`` with the in-memory fake, with no clients yet."""
    monkeypatch.setattr(_FakeBleak, "clients", [])
    monkeypatch.setattr(ble_module, "_import_bleak", lambda: _FakeBleak)
    return _FakeBleak


def _readings(
    fake_bleak: type[_FakeBleak],
    adapter: BloodPressureBleAdapter,
    *payloads: bytes,
    expected: int = 1,
) -> list[BloodPressure]:
    """Connect *adapter*, indicate *payloads*, and collect the *expected* readings it yields."""

    async def scenario() -> list[BloodPressure]:
        await adapter.connect()
        assert adapter.state == ConnectionState.CONNECTED
        client = fake_bleak.clients[-1]
        assert client.subscribed_to == BLOOD_PRESSURE_MEASUREMENT_UUID
        assert client.notify_callback is not None
        for payload in payloads:
            client.notify_callback(object(), bytearray(payload))
        readings: list[BloodPressure] = []

        async def collect() -> None:
            async for vital in adapter.vitals():
                assert isinstance(vital, BloodPressure)
                readings.append(vital)
                if len(readings) == expected:
                    return

        try:
            # A payload the parser drops yields nothing, so wait a bounded time.
            await asyncio.wait_for(collect(), timeout=2.0)
        finally:
            await adapter.disconnect()
        return readings

    return asyncio.run(scenario())


def test_measurement_becomes_a_blood_pressure_reading(fake_bleak: type[_FakeBleak]) -> None:
    """Systolic and diastolic come through; the device time is read in the adapter's zone."""
    adapter = BloodPressureBleAdapter(tz=ZoneInfo("America/New_York"))

    (reading,) = _readings(fake_bleak, adapter, _payload(118, 76, flags=_TIMESTAMP | _PULSE_RATE))

    assert (reading.systolic, reading.diastolic) == (118.0, 76.0)
    assert (reading.effective.hour, reading.effective.minute) == (8, 30)
    assert reading.effective.utcoffset() == timedelta(hours=-4)
    assert reading.device_user is None
    assert reading.device_issues == frozenset()


def test_kpa_measurement_is_converted_to_mmhg(fake_bleak: type[_FakeBleak]) -> None:
    """A cuff reporting kPa gives mmHg readings (16.0 kPa is about 120 mmHg)."""
    adapter = BloodPressureBleAdapter()

    (reading,) = _readings(fake_bleak, adapter, _payload(160, 107, flags=_KPA, exponent=-1))

    assert reading.systolic == pytest.approx(120.0, abs=0.1)
    assert reading.diastolic == pytest.approx(80.3, abs=0.1)


@pytest.mark.parametrize(
    ("reported", "configured", "match"),
    [(3, 3, DeviceUserMatch.MATCH), (4, 3, DeviceUserMatch.MISMATCH)],
)
def test_user_id_is_compared_with_the_configured_user(
    fake_bleak: type[_FakeBleak], reported: int, configured: int, match: DeviceUserMatch
) -> None:
    """A multi-user cuff's user ID is checked against ``device_user_id``; only the outcome stays."""
    adapter = BloodPressureBleAdapter(device_user_id=configured)

    (reading,) = _readings(fake_bleak, adapter, _payload(121, 79, flags=_USER_ID, user_id=reported))

    assert reading.device_user is match


def test_measurement_status_flags_become_device_issues(fake_bleak: type[_FakeBleak]) -> None:
    """Body movement and a loose cuff, reported by the cuff, reach the reading (ADR-0005)."""
    adapter = BloodPressureBleAdapter()

    (reading,) = _readings(fake_bleak, adapter, _payload(130, 85, flags=_STATUS, status=0b11))

    assert reading.device_issues == {DeviceIssue.BODY_MOVEMENT, DeviceIssue.CUFF_TOO_LOOSE}


def test_malformed_payload_is_dropped_and_the_next_reading_kept(
    fake_bleak: type[_FakeBleak],
) -> None:
    """A truncated indication yields nothing; the reading after it still arrives."""
    adapter = BloodPressureBleAdapter()

    (reading,) = _readings(fake_bleak, adapter, b"\x00\x76", _payload(110, 70))

    assert (reading.systolic, reading.diastolic) == (110.0, 70.0)


def test_the_selected_cuff_is_identified_by_its_address(fake_bleak: type[_FakeBleak]) -> None:
    """Once connected, the cuff's address identifies it and its readings' ``device_id`` (#78)."""
    adapter = BloodPressureBleAdapter()

    (reading,) = _readings(fake_bleak, adapter, _payload(118, 76))

    assert adapter.device_info.identifiers == {"bluetooth_address": _FakeDevice.address}
    assert reading.device_id == _FakeDevice.address
