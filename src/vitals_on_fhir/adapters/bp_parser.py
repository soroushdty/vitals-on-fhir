# SPDX-License-Identifier: AGPL-3.0-or-later
"""Parser for the Bluetooth Blood Pressure Measurement characteristic (GATT 0x2A35).

Decodes a Blood Pressure Measurement notification into a
:class:`~vitals_on_fhir.vitals.BloodPressure` domain object. The byte-level
decoding — the flags byte, IEEE-11073 16-bit SFLOAT values, the optional
date-time field, and unit normalization — lives in pure functions that
:class:`BloodPressureMeasurementParser` delegates to, mirroring the heart-rate
parser. The shared IEEE-11073 SFLOAT decoding is imported from
:mod:`vitals_on_fhir.adapters.sfloat` (used by both this and the pulse-oximeter
parser), and the shared org.bluetooth date-time decoding is imported from
:mod:`vitals_on_fhir.adapters.datetime_field` (used by both this and the
temperature parser); both are re-exported here for backward compatibility.

Protocol source: Bluetooth SIG Blood Pressure Service / Blood Pressure
Measurement characteristic (see ``docs/protocol-blood-pressure-measurement.md``).
Systolic, diastolic, and mean-arterial-pressure are three consecutive SFLOATs;
only systolic and diastolic are used (MAP is device-derived and not modelled).

Measurement Status: the bits saying the reading cannot be trusted (body
movement, cuff too loose, improper measurement position) become
``device_issues`` on the reading. Irregular pulse and the pulse-rate range bits
are not reasons to distrust the pressure values, so they are not kept (ADR-0005).

User ID: a multi-user cuff tags each reading with a one-byte user ID. It is
decoded only to compare with the configured ``VOF_DEVICE_USER_ID``; the reading
keeps the outcome (``device_user``), never the ID, and the ID is never logged
(ADR-0004).

Timezone note: the characteristic's date-time field carries no timezone. Per the
project's local-home-monitoring assumption, a decoded device timestamp is
interpreted as the host's local time and returned timezone-aware.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, tzinfo
from typing import NamedTuple

from vitals_on_fhir.adapters.ble import GattCharacteristicParser
from vitals_on_fhir.adapters.datetime_field import (
    TIMESTAMP_SIZE,
    UNKNOWN_CLOCK_MESSAGE,
    decode_timestamp,
    timestamp_is_unknown,
)
from vitals_on_fhir.adapters.sfloat import SFLOAT_SIZE, decode_sfloat
from vitals_on_fhir.vitals.base import DeviceIssue, DeviceUserMatch, VitalSign
from vitals_on_fhir.vitals.builtin.blood_pressure import BloodPressure

_logger = logging.getLogger(__name__)

__all__ = [
    "BloodPressureMeasurementParser",
    "BpFlags",
    "decode_sfloat",
    "decode_timestamp",
    "kpa_to_mmhg",
    "parse_bp_flags",
    "required_length",
]

# Blood Pressure Measurement flags byte (offset 0) bit positions.
_FLAG_UNIT_KPA = 0x01  # bit 0: 0 -> mmHg, 1 -> kPa
_FLAG_TIMESTAMP_PRESENT = 0x02  # bit 1: date-time field present (7 bytes)
_FLAG_PULSE_RATE_PRESENT = 0x04  # bit 2: pulse-rate SFLOAT present (2 bytes)
_FLAG_USER_ID_PRESENT = 0x08  # bit 3: user-id field present (1 byte)
_FLAG_MEASUREMENT_STATUS_PRESENT = 0x10  # bit 4: measurement-status field present (2 bytes)

_TIMESTAMP_SIZE = TIMESTAMP_SIZE  # bytes (shared org.bluetooth date-time size)
_PULSE_RATE_SIZE = 2  # bytes
_USER_ID_SIZE = 1  # bytes (decoded only to compare, never kept)
_MEASUREMENT_STATUS_SIZE = 2  # bytes

# Measurement Status bits that make a reading untrustworthy (GSS Table 3.55).
# Bit 2 (irregular pulse) and bits 3-4 (pulse-rate range) are deliberately absent.
_STATUS_ISSUES: tuple[tuple[int, DeviceIssue], ...] = (
    (1 << 0, DeviceIssue.BODY_MOVEMENT),
    (1 << 1, DeviceIssue.CUFF_TOO_LOOSE),
    (1 << 5, DeviceIssue.IMPROPER_POSITION),
)

# Three SFLOATs (systolic, diastolic, MAP) follow the flags byte.
_SYSTOLIC_OFFSET = 1
_DIASTOLIC_OFFSET = 3
_MAP_OFFSET = 5

# 1 kPa expressed in mmHg (for unit normalization).
_MMHG_PER_KPA = 7.50062


class BpFlags(NamedTuple):
    """Decoded view of the Blood Pressure Measurement flags byte.

    Internal to this module; not exported from the ``adapters`` package.
    """

    unit_is_kpa: bool
    timestamp_present: bool
    pulse_rate_present: bool
    user_id_present: bool
    measurement_status_present: bool


def parse_bp_flags(byte: int) -> BpFlags:
    """Decode the five relevant bits of the flags byte into a ``BpFlags`` record."""
    return BpFlags(
        unit_is_kpa=bool(byte & _FLAG_UNIT_KPA),
        timestamp_present=bool(byte & _FLAG_TIMESTAMP_PRESENT),
        pulse_rate_present=bool(byte & _FLAG_PULSE_RATE_PRESENT),
        user_id_present=bool(byte & _FLAG_USER_ID_PRESENT),
        measurement_status_present=bool(byte & _FLAG_MEASUREMENT_STATUS_PRESENT),
    )


def required_length(flags: BpFlags) -> int:
    """Return the minimum payload length the flags byte declares.

    Accounts for the flags byte, the three mandatory SFLOATs (systolic,
    diastolic, MAP), and each optional field the flags declare present.
    """
    length = 1 + 3 * SFLOAT_SIZE
    if flags.timestamp_present:
        length += _TIMESTAMP_SIZE
    if flags.pulse_rate_present:
        length += _PULSE_RATE_SIZE
    if flags.user_id_present:
        length += _USER_ID_SIZE
    if flags.measurement_status_present:
        length += _MEASUREMENT_STATUS_SIZE
    return length


def _user_id_offset(flags: BpFlags) -> int:
    """Return the offset of the user-ID byte, which follows timestamp and pulse rate."""
    offset = 1 + 3 * SFLOAT_SIZE
    if flags.timestamp_present:
        offset += _TIMESTAMP_SIZE
    if flags.pulse_rate_present:
        offset += _PULSE_RATE_SIZE
    return offset


def _measurement_status_offset(flags: BpFlags) -> int:
    """Return the offset of the Measurement Status field, which follows the user ID."""
    offset = _user_id_offset(flags)
    if flags.user_id_present:
        offset += _USER_ID_SIZE
    return offset


def kpa_to_mmhg(value: float) -> float:
    """Convert a pressure in kPa to mmHg."""
    return value * _MMHG_PER_KPA


class BloodPressureMeasurementParser(GattCharacteristicParser):
    """Parses raw GATT 0x2A35 (Blood Pressure Measurement) notification payloads.

    Decodes the flags byte, the systolic and diastolic SFLOAT values (in mmHg,
    normalizing from kPa when the flags indicate), and the optional measurement
    timestamp, returning a ``BloodPressure`` domain object. Returns ``None`` for
    malformed payloads (too short, or a reserved/unusable SFLOAT for either
    used value) so the adapter can drop them silently.
    """

    def __init__(
        self,
        device_id: str,
        now: Callable[[], datetime] | None = None,
        tz: tzinfo | None = None,
        device_user_id: int | None = None,
    ) -> None:
        """Create a parser bound to a device identity and clock.

        Args:
            device_id: Identifier linking parsed readings to a Device resource.
            now: Callable returning a timezone-aware timestamp for the reading's
                ``effective`` time when the payload carries no timestamp.
                Defaults to a local-aware ``datetime.now().astimezone()``.
                Injectable so tests can pin the clock.
            tz: Timezone in which to interpret a device-supplied zoneless
                timestamp. ``None`` (the default) preserves the host-local
                behavior; a non-``None`` value interprets the device wall-clock
                as being in that zone. The ``now`` fallback (no-timestamp path)
                is unaffected.
            device_user_id: The configured device user ID
                (``VOF_DEVICE_USER_ID``), or ``None`` when unset. A reading's
                user ID is decoded only to compare with this value; the outcome is
                kept as ``device_user`` and the ID itself is discarded.
        """
        self._device_id = device_id
        self._tz = tz
        self._device_user_id = device_user_id
        self._now: Callable[[], datetime] = (
            now if now is not None else (lambda: datetime.now().astimezone())
        )

    @property
    def device_id(self) -> str:
        """Device identifier assigned to readings produced by this parser."""
        return self._device_id

    def parse(self, data: bytes) -> VitalSign | None:
        """Parse a raw Blood Pressure Measurement payload.

        Returns a ``BloodPressure`` instance on success, or ``None`` if the
        payload is empty, too short for the fields its flags byte declares, or
        carries a reserved/unusable SFLOAT for the systolic or diastolic value.
        """
        if len(data) < 1:
            return None
        flags = parse_bp_flags(data[0])
        if len(data) < required_length(flags):
            return None

        systolic = decode_sfloat(data, _SYSTOLIC_OFFSET)
        diastolic = decode_sfloat(data, _DIASTOLIC_OFFSET)
        if systolic is None or diastolic is None:
            return None

        if flags.unit_is_kpa:
            systolic = kpa_to_mmhg(systolic)
            diastolic = kpa_to_mmhg(diastolic)

        if flags.timestamp_present:
            # Timestamp follows the three mandatory SFLOATs (offset 7).
            offset = 1 + 3 * SFLOAT_SIZE
            effective = decode_timestamp(data, offset, self._tz)
            if effective is None:
                if timestamp_is_unknown(data, offset):
                    _logger.info(UNKNOWN_CLOCK_MESSAGE, "blood-pressure")
                else:
                    _logger.debug(
                        "Dropping blood-pressure payload with invalid timestamp (%d bytes)",
                        len(data),
                    )
                return None
        else:
            effective = self._now()

        device_user = None
        if flags.user_id_present:
            device_user = DeviceUserMatch.compare(
                data[_user_id_offset(flags)], self._device_user_id
            )

        device_issues: frozenset[DeviceIssue] = frozenset()
        if flags.measurement_status_present:
            offset = _measurement_status_offset(flags)
            status = int.from_bytes(data[offset : offset + _MEASUREMENT_STATUS_SIZE], "little")
            device_issues = frozenset(issue for bit, issue in _STATUS_ISSUES if status & bit)

        return BloodPressure(
            effective=effective,
            device_id=self._device_id,
            systolic=systolic,
            diastolic=diastolic,
            device_user=device_user,
            device_issues=device_issues,
        )
