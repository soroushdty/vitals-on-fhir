# SPDX-License-Identifier: AGPL-3.0-or-later
"""Contract-suite and behavior tests for ``HealthThermometerBleAdapter``.

Two concerns live here, mirroring the pulse-oximeter adapter tests:

- The reusable ``DeviceAdapterContract`` runs against the HTS BLE adapter with
  the module-level ``bleak`` check skipped (it composes a ``BleConnection``, so
  it is a BLE adapter). These are structural checks only — no connection is
  attempted, so no hardware or ``bleak`` is needed.
- Behavior over the composed ``BleConnection`` is driven end to end with an
  in-memory fake ``bleak`` (no real Bluetooth stack, no ``hardware`` marker),
  confirming through the adapter's public surface and its real
  ``TemperatureMeasurementParser``: state transitions, a ``None`` parse result
  is dropped, ``disconnect()`` unblocks a waiting ``vitals()`` consumer, a
  quiet interval while connected is not a disconnection, and the static
  Temperature Type characteristic (``0x2A1D``) gives readings a body site (#26).

``bleak`` is never imported in this file (no ``hardware`` marker).

Requirements: FR-TEMP-4, FR-TEMP-8, NFR-TEMP-6.
"""

from __future__ import annotations

import asyncio
import struct
from collections.abc import Callable

import pytest

from tests.adapters.contract import DeviceAdapterContract
from vitals_on_fhir.adapters import ble as ble_module
from vitals_on_fhir.adapters.base import ConnectionState
from vitals_on_fhir.adapters.builtin.thermometer_ble import (
    HEALTH_THERMOMETER_SERVICE_UUID,
    TEMPERATURE_MEASUREMENT_UUID,
    TEMPERATURE_TYPE_UUID,
    HealthThermometerBleAdapter,
)
from vitals_on_fhir.vitals import BodySite, BodyTemperature


def _encode_float(mantissa: int, exponent: int = 0) -> bytes:
    """Encode a 32-bit IEEE-11073 FLOAT (8-bit exponent, 24-bit mantissa), little-endian."""
    raw = ((exponent & 0xFF) << 24) | (mantissa & 0x00FFFFFF)
    return struct.pack("<I", raw)


def _valid_temp_payload(celsius: float = 37.0) -> bytes:
    """Build a minimal well-formed Temperature Measurement payload (Celsius, no optionals).

    Encodes ``celsius`` as a FLOAT with exponent -1 (one decimal place), so
    37.0 °C is mantissa 370 × 10^-1. Flags byte 0x00: Celsius, no timestamp, no
    temperature type.
    """
    mantissa = round(celsius * 10)
    return bytes([0x00]) + _encode_float(mantissa, exponent=-1)


def _temp_payload_with_type(temperature_type: int, celsius: float = 37.0) -> bytes:
    """Build a Celsius payload whose Temperature Type field (flags bit 2) is *temperature_type*."""
    return (
        bytes([0x04]) + _encode_float(round(celsius * 10), exponent=-1) + bytes([temperature_type])
    )


def _reserved_temp_payload() -> bytes:
    """Build a payload whose temperature FLOAT is a reserved/unusable value (parser -> None)."""
    return bytes([0x00]) + _encode_float(0x007FFFFF, exponent=0)  # NaN reserved mantissa


class _FakeDevice:
    """Stand-in for a ``bleak`` ``BLEDevice`` returned by the fake scanner."""

    name = "Fake Thermometer"
    address = "AA:BB:CC:DD:EE:FF"


class _CharacteristicNotFound(Exception):
    """Stands in for ``bleak``'s error for a characteristic the device does not have."""


class _FakeClient:
    """Minimal async stand-in for ``bleak.BleakClient`` recording the notify callback.

    ``read_gatt_char`` serves the readable characteristics in *characteristics*:
    a value is returned, an exception is raised, and a missing UUID raises
    ``_CharacteristicNotFound``.
    """

    def __init__(
        self,
        device: object,
        disconnected_callback: object = None,
        characteristics: dict[str, bytes | Exception] | None = None,
    ) -> None:
        self._device = device
        self._disconnected_callback = disconnected_callback
        self._characteristics = dict(characteristics or {})
        self.notify_callback: Callable[[object, bytearray], None] | None = None
        self.connected = False

    async def read_gatt_char(self, uuid: str) -> bytearray:
        value = self._characteristics.get(uuid)
        if value is None:
            raise _CharacteristicNotFound(f"Characteristic {uuid} was not found!")
        if isinstance(value, Exception):
            raise value
        return bytearray(value)

    async def connect(self) -> None:
        self.connected = True

    async def start_notify(self, _uuid: str, callback: Callable[[object, bytearray], None]) -> None:
        self.notify_callback = callback

    async def stop_notify(self, _uuid: str) -> None:
        self.notify_callback = None

    async def disconnect(self) -> None:
        self.connected = False


class _FakeScanner:
    """Fake ``bleak.BleakScanner`` whose ``discover`` returns one fake device."""

    @staticmethod
    async def discover(*, service_uuids: list[str]) -> list[_FakeDevice]:  # noqa: ARG004
        return [_FakeDevice()]


class _FakeBleak:
    """Fake ``bleak`` module exposing just ``BleakScanner`` and ``BleakClient``."""

    BleakScanner = _FakeScanner
    clients: list[_FakeClient] = []
    #: Readable characteristics of the next client created.
    characteristics: dict[str, bytes | Exception] = {}

    @classmethod
    def BleakClient(  # noqa: N802 - mirrors bleak's class name
        cls, device: object, disconnected_callback: object = None
    ) -> _FakeClient:
        client = _FakeClient(device, disconnected_callback, cls.characteristics)
        cls.clients.append(client)
        return client


@pytest.fixture
def fake_bleak(monkeypatch: pytest.MonkeyPatch) -> type[_FakeBleak]:
    """Replace ``_import_bleak`` with a fresh in-memory fake bleak module."""
    monkeypatch.setattr(_FakeBleak, "clients", [])
    monkeypatch.setattr(_FakeBleak, "characteristics", {})
    monkeypatch.setattr(ble_module, "_import_bleak", lambda: _FakeBleak)
    return _FakeBleak


class TestHealthThermometerBleAdapterContract(DeviceAdapterContract):
    """``HealthThermometerBleAdapter`` satisfies the ``DeviceAdapter`` contract (structural)."""

    adapter_cls = HealthThermometerBleAdapter
    requires_hardware = True  # composes BleConnection; skip the bleak static check

    def make_adapter(self) -> HealthThermometerBleAdapter:
        """Return a fresh, unconnected HTS BLE adapter for the contract checks."""
        return HealthThermometerBleAdapter()


def test_supported_vitals_is_body_temperature() -> None:
    """The adapter declares it produces ``BodyTemperature`` readings."""
    assert HealthThermometerBleAdapter.supported_vitals == (BodyTemperature,)


def test_uuids_are_standard_health_thermometer_service() -> None:
    """The module declares the standard HTS service (0x1809) and measurement (0x2A1C) UUIDs."""
    assert HEALTH_THERMOMETER_SERVICE_UUID.startswith("00001809")
    assert TEMPERATURE_MEASUREMENT_UUID.startswith("00002a1c")


def test_device_info_is_vendor_neutral() -> None:
    """``device_info`` reports a vendor-neutral device, with no identifier before one is found.

    The device's Bluetooth address is its identifier (#78); the name of the
    Bluetooth service is the same for every device of a kind, so it is not one.
    """
    info = HealthThermometerBleAdapter().device_info
    assert info.model == "Thermometer"
    assert info.identifiers == {}


def test_matches_accepts_any_prefiltered_advertisement() -> None:
    """``matches`` returns True (service-UUID scan filter is authoritative)."""
    adapter = HealthThermometerBleAdapter()

    class _Adv:
        name = "Some Thermometer"

    assert adapter.matches(_Adv()) is True
    assert adapter.matches(object()) is True


def test_connect_transitions_to_connected(fake_bleak: type[_FakeBleak]) -> None:
    """``connect()`` moves the adapter DISCONNECTED -> CONNECTING -> CONNECTED."""
    states: list[ConnectionState] = []

    async def _record(state: ConnectionState, reason: str | None = None) -> None:
        states.append(state)

    adapter = HealthThermometerBleAdapter(on_state_change=_record)

    async def scenario() -> None:
        assert adapter.state == ConnectionState.DISCONNECTED
        await adapter.connect()
        assert adapter.state == ConnectionState.CONNECTED
        await adapter.disconnect()

    asyncio.run(scenario())
    assert states == [
        ConnectionState.CONNECTING,
        ConnectionState.CONNECTED,
        ConnectionState.DISCONNECTED,
    ]


def test_reserved_payload_is_dropped_not_yielded(fake_bleak: type[_FakeBleak]) -> None:
    """A reserved-FLOAT payload (parser -> None) is dropped; the next good one is yielded."""
    adapter = HealthThermometerBleAdapter()

    async def scenario() -> BodyTemperature:
        await adapter.connect()
        client = fake_bleak.clients[-1]
        assert client.notify_callback is not None
        client.notify_callback(object(), bytearray(_reserved_temp_payload()))
        client.notify_callback(object(), bytearray(_valid_temp_payload(36.5)))
        try:
            async for vital in adapter.vitals():
                assert isinstance(vital, BodyTemperature)
                return vital
            raise AssertionError("vitals() ended before yielding")
        finally:
            await adapter.disconnect()

    reading = asyncio.run(scenario())
    assert reading.value == pytest.approx(36.5)


def test_disconnect_unblocks_waiting_vitals(fake_bleak: type[_FakeBleak]) -> None:
    """A ``vitals()`` consumer waiting on an empty queue ends when ``disconnect()`` fires."""
    adapter = HealthThermometerBleAdapter()

    async def scenario() -> int:
        await adapter.connect()
        yielded = 0

        async def consume() -> None:
            nonlocal yielded
            async for _vital in adapter.vitals():
                yielded += 1

        task = asyncio.create_task(consume())
        await asyncio.sleep(0.02)
        assert not task.done()
        await adapter.disconnect()
        await asyncio.wait_for(task, timeout=1.0)
        return yielded

    yielded = asyncio.run(scenario())
    assert yielded == 0
    assert adapter.state == ConnectionState.DISCONNECTED


def test_silence_between_readings_is_not_a_disconnection(
    fake_bleak: type[_FakeBleak],
) -> None:
    """While connected, an interval with no reading keeps the state CONNECTED."""
    states: list[ConnectionState] = []

    async def _record(state: ConnectionState, reason: str | None = None) -> None:
        states.append(state)

    adapter = HealthThermometerBleAdapter(on_state_change=_record)

    async def scenario() -> None:
        await adapter.connect()
        assert adapter.state == ConnectionState.CONNECTED
        await asyncio.sleep(0.05)
        assert adapter.state == ConnectionState.CONNECTED
        await adapter.disconnect()

    asyncio.run(scenario())
    assert ConnectionState.RECONNECTING not in states


# --- Static Temperature Type characteristic (0x2A1D, #26) ----------------------


def test_temperature_type_uuid_is_standard() -> None:
    """The static Temperature Type characteristic is ``0x2A1D``."""
    assert TEMPERATURE_TYPE_UUID == "00002a1d-0000-1000-8000-00805f9b34fb"


async def _first_readings(
    adapter: HealthThermometerBleAdapter, count: int
) -> list[BodyTemperature]:
    """Collect the next *count* readings from ``adapter.vitals()``."""
    readings: list[BodyTemperature] = []
    async for vital in adapter.vitals():
        assert isinstance(vital, BodyTemperature)
        readings.append(vital)
        if len(readings) == count:
            break
    return readings


def _read_after_connecting(
    fake_bleak: type[_FakeBleak], static_value: bytes | Exception | None, *payloads: bytes
) -> list[BodyTemperature]:
    """Connect to a thermometer with *static_value* at 0x2A1D, push *payloads*, read them back."""
    if static_value is not None:
        fake_bleak.characteristics = {TEMPERATURE_TYPE_UUID: static_value}
    adapter = HealthThermometerBleAdapter()

    async def scenario() -> list[BodyTemperature]:
        await adapter.connect()
        client = fake_bleak.clients[-1]
        assert client.notify_callback is not None
        for payload in payloads:
            client.notify_callback(object(), bytearray(payload))
        try:
            return await _first_readings(adapter, len(payloads))
        finally:
            await adapter.disconnect()

    return asyncio.run(scenario())


@pytest.mark.parametrize(
    ("value", "site"),
    [(b"\x01", BodySite.ARMPIT), (b"\x06", BodySite.MOUTH), (b"\x09", BodySite.TYMPANUM)],
)
def test_static_temperature_type_gives_readings_a_body_site(
    fake_bleak: type[_FakeBleak], value: bytes, site: BodySite
) -> None:
    """Readings without a Temperature Type field take the site read from 0x2A1D."""
    (reading,) = _read_after_connecting(fake_bleak, value, _valid_temp_payload(36.6))
    assert reading.body_site is site
    assert reading.value == pytest.approx(36.6)


def test_temperature_type_in_the_measurement_wins(fake_bleak: type[_FakeBleak]) -> None:
    """A Temperature Type field in a measurement overrides the static characteristic."""
    with_field, without_field = _read_after_connecting(
        fake_bleak,
        b"\x06",  # Mouth
        _temp_payload_with_type(7),  # Rectum
        _valid_temp_payload(),
    )
    assert with_field.body_site is BodySite.RECTUM
    assert without_field.body_site is BodySite.MOUTH


@pytest.mark.parametrize(
    "value",
    [
        None,  # the thermometer has no 0x2A1D
        OSError("read failed"),
        b"\x02",  # Body (general)
        b"\x00",  # reserved
        b"\x0a",  # reserved
        b"",
        b"\x06\x00",
    ],
    ids=["missing", "read-fails", "general", "reserved-0", "reserved-10", "empty", "too-long"],
)
def test_no_usable_static_temperature_type_gives_no_body_site(
    fake_bleak: type[_FakeBleak], value: bytes | Exception | None
) -> None:
    """A missing characteristic, a failed read, or a value naming no site changes nothing."""
    (reading,) = _read_after_connecting(fake_bleak, value, _valid_temp_payload())
    assert reading.body_site is None
    assert len(fake_bleak.clients) == 1  # connected on the first attempt


def test_static_temperature_type_reaches_a_parser_built_before_connecting(
    fake_bleak: type[_FakeBleak],
) -> None:
    """A consumer that starts ``vitals()`` before ``connect()`` still gets the site."""
    fake_bleak.characteristics = {TEMPERATURE_TYPE_UUID: b"\x01"}
    adapter = HealthThermometerBleAdapter()

    async def scenario() -> BodyTemperature:
        consumer = asyncio.create_task(_first_readings(adapter, 1))
        await asyncio.sleep(0)  # the parser is built and the consumer waits
        await adapter.connect()
        fake_bleak.clients[-1].notify_callback(object(), bytearray(_valid_temp_payload()))
        try:
            (reading,) = await asyncio.wait_for(consumer, timeout=1.0)
        finally:
            await adapter.disconnect()
        return reading

    assert asyncio.run(scenario()).body_site is BodySite.ARMPIT


def test_reconnect_rereads_the_static_temperature_type(fake_bleak: type[_FakeBleak]) -> None:
    """A site from an earlier connection is not kept when the new one has none."""
    fake_bleak.characteristics = {TEMPERATURE_TYPE_UUID: b"\x01"}
    adapter = HealthThermometerBleAdapter()

    async def scenario() -> list[BodyTemperature]:
        await adapter.connect()
        first = fake_bleak.clients[-1]
        first.notify_callback(object(), bytearray(_valid_temp_payload()))
        (before,) = await _first_readings(adapter, 1)

        fake_bleak.characteristics = {}  # the device now answers without 0x2A1D
        adapter._connection._on_disconnected(first)
        while len(fake_bleak.clients) < 2 or adapter.state != ConnectionState.CONNECTED:
            await asyncio.sleep(0)
        fake_bleak.clients[-1].notify_callback(object(), bytearray(_valid_temp_payload()))
        try:
            (after,) = await asyncio.wait_for(_first_readings(adapter, 1), timeout=1.0)
        finally:
            await adapter.disconnect()
        return [before, after]

    before, after = asyncio.run(scenario())
    assert before.body_site is BodySite.ARMPIT
    assert after.body_site is None


def test_the_selected_thermometer_is_identified_by_its_address(
    fake_bleak: type[_FakeBleak],
) -> None:
    """Once connected, the thermometer's address identifies it and its readings' ``device_id``."""
    adapter = HealthThermometerBleAdapter()

    async def scenario() -> BodyTemperature:
        await adapter.connect()
        fake_bleak.clients[-1].notify_callback(object(), bytearray(_valid_temp_payload()))
        try:
            (reading,) = await _first_readings(adapter, 1)
        finally:
            await adapter.disconnect()
        return reading

    reading = asyncio.run(scenario())
    assert adapter.device_info.identifiers == {"bluetooth_address": _FakeDevice.address}
    assert reading.device_id == _FakeDevice.address
