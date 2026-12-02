# SPDX-License-Identifier: AGPL-3.0-or-later
"""Concrete BLE adapter for the standard Bluetooth Health Thermometer Service (GATT 0x1809).

``HealthThermometerBleAdapter`` acquires body-temperature readings from any
device implementing the standard Health Thermometer Service (HTS) and its
Temperature Measurement characteristic (``0x2A1C``). It reuses the shared
:class:`~vitals_on_fhir.adapters.BleConnection` lifecycle *by composition* —
scanning, connecting, subscribing (``bleak`` handles the characteristic's
indications transparently), and reconnecting are implemented once there — and
delegates payload decoding to ``TemperatureMeasurementParser``.

On each connection, before subscribing, the adapter reads the static
Temperature Type characteristic (``0x2A1D``) if the thermometer has one, and
gives the site it names to the parser for measurements without a Temperature
Type field (HTS 1.0 §3.2; #26).

``bleak`` is imported lazily inside :class:`BleConnection`; it is never imported
at the module level here.

Device and brand names are not referenced: this adapter targets the vendor-
neutral standard profile, so any conforming thermometer is supported.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import TYPE_CHECKING, ClassVar

from vitals_on_fhir.adapters.base import ConnectionState, DeviceAdapter, StateCallback
from vitals_on_fhir.adapters.ble import (
    BleConnection,
    GattCharacteristicParser,
    address_identifiers,
)
from vitals_on_fhir.vitals.base import BodySite, DeviceInfo, VitalSign
from vitals_on_fhir.vitals.builtin.body_temperature import BodyTemperature

if TYPE_CHECKING:
    from datetime import datetime, tzinfo

    from vitals_on_fhir.adapters.temp_parser import TemperatureMeasurementParser

#: GATT UUID of the Health Thermometer Service (0x1809), used to filter advertisements.
HEALTH_THERMOMETER_SERVICE_UUID = "00001809-0000-1000-8000-00805f9b34fb"

#: GATT UUID of the Temperature Measurement characteristic (0x2A1C).
TEMPERATURE_MEASUREMENT_UUID = "00002a1c-0000-1000-8000-00805f9b34fb"

#: GATT UUID of the static Temperature Type characteristic (0x2A1D).
TEMPERATURE_TYPE_UUID = "00002a1d-0000-1000-8000-00805f9b34fb"


class HealthThermometerBleAdapter(DeviceAdapter):
    """BLE adapter for the standard Bluetooth Health Thermometer Service.

    Composes a :class:`~vitals_on_fhir.adapters.BleConnection` configured for the
    Health Thermometer Service and delegates the connection lifecycle to it.
    Yields ``BodyTemperature`` readings decoded by
    ``TemperatureMeasurementParser`` from the Temperature Measurement
    characteristic, with the site from the Temperature Type characteristic when
    a measurement does not carry one.
    """

    supported_vitals: ClassVar[tuple[type[VitalSign], ...]] = (BodyTemperature,)

    def __init__(
        self,
        *,
        device_name: str | None = None,
        on_state_change: StateCallback | None = None,
        now: Callable[[], datetime] | None = None,
        tz: tzinfo | None = None,
    ) -> None:
        """Initialize the adapter, composing a Health Thermometer Service lifecycle.

        Args:
            device_name: Optional BLE advertised-name filter (``VOF_DEVICE_NAME``).
                When set, only devices whose advertised name contains it (ignoring
                case) are considered, in addition to the ``matches`` check.
            on_state_change: Optional async callback invoked on every connection
                state transition, wired by ``cli.py`` to relay state to the
                dashboard.
            now: Optional clock returning a timezone-aware timestamp, forwarded
                to the parser for readings that carry no embedded timestamp.
            tz: Optional timezone in which to interpret a device-supplied zoneless
                timestamp, forwarded to the parser. ``None`` preserves host-local
                behavior.
        """
        self._now = now
        self._tz = tz
        self._static_body_site: BodySite | None = None
        self._parser: TemperatureMeasurementParser | None = None
        self._connection = BleConnection(
            service_uuid=HEALTH_THERMOMETER_SERVICE_UUID,
            characteristic_uuid=TEMPERATURE_MEASUREMENT_UUID,
            matches=self.matches,
            parser_factory=self._build_parser,
            device_name=device_name,
            on_state_change=on_state_change,
            read_on_connect={TEMPERATURE_TYPE_UUID: self._on_temperature_type},
        )

    def matches(self, advertisement: object) -> bool:
        """Return ``True`` for any standard health-thermometer advertisement.

        Advertisements reaching this predicate are already pre-filtered by the
        Health Thermometer Service UUID during the scan, which is authoritative
        for selecting a conforming device — so every candidate matches. The
        optional ``device_name`` filter (applied by the composed
        ``BleConnection``) remains available to disambiguate when several
        thermometers are in range.
        """
        return True

    @property
    def device_info(self) -> DeviceInfo:
        """Return vendor-neutral device metadata for a standard thermometer.

        Its identifier is the selected device's Bluetooth address, once
        :meth:`connect` has found one; before that there is none.
        """
        return DeviceInfo(
            manufacturer="Generic",
            model="Thermometer",
            identifiers=address_identifiers(self._connection.address),
        )

    @property
    def state(self) -> ConnectionState:
        """Current connection state (managed by the composed lifecycle)."""
        return self._connection.state

    async def connect(self) -> None:
        """Scan for, connect to, and subscribe to a health-thermometer device."""
        await self._connection.connect()

    async def disconnect(self) -> None:
        """Stop notifications, disconnect, and unblock ``vitals()``."""
        await self._connection.disconnect()

    def vitals(self) -> AsyncIterator[VitalSign]:
        """Yield ``BodyTemperature`` readings parsed from BLE notifications."""
        return self._connection.vitals()

    def _on_temperature_type(self, value: bytes | None) -> None:
        """Keep the site from a Temperature Type characteristic read on connecting.

        ``None`` (no such characteristic, or the read failed) clears the site,
        so a value read on an earlier connection is not carried over.
        """
        from vitals_on_fhir.adapters.temp_parser import decode_temperature_type

        self._static_body_site = None if value is None else decode_temperature_type(value)
        if self._parser is not None:
            self._parser.static_body_site = self._static_body_site

    def _build_parser(self) -> GattCharacteristicParser:
        """Construct the Temperature Measurement parser for the composed lifecycle.

        Imported lazily to respect the package dependency direction
        (``adapters.temp_parser`` imports ``adapters.ble``, so importing it at
        module load here would risk an import cycle).
        """
        from vitals_on_fhir.adapters.temp_parser import TemperatureMeasurementParser

        self._parser = TemperatureMeasurementParser(
            device_id=self._connection.address or self.device_info.model,
            now=self._now,
            tz=self._tz,
            static_body_site=self._static_body_site,
        )
        return self._parser
