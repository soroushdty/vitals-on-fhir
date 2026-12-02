# Protocol source citation — Bluetooth Blood Pressure Measurement (0x2A35)

This document records the Bluetooth SIG specifications used to implement
`BloodPressureMeasurementParser` (`src/vitals_on_fhir/adapters/bp_parser.py`) and
the blood-pressure BLE acquisition path (`src/vitals_on_fhir/adapters/ble.py`,
via the reusable `BleConnection` lifecycle).

Satisfies requirement **FR-HH-5** and the protocol-sourcing rules in
`.kiro/steering/security-privacy.md`: BLE characteristic formats and GATT
service UUIDs come only from published Bluetooth SIG specifications, cited here
with specification name, version, and URL or publication date.

All protocol knowledge in the parser (flags byte, IEEE-11073 16-bit SFLOAT
value encoding, systolic/diastolic/mean-arterial-pressure fields, unit
selection, the optional date-time field, and field offsets) derives from these
published specifications. No code was copied, translated, or closely paraphrased
from other projects or vendor SDKs.

## Cited specifications

| Specification | What it defines | Version | Reference |
|---------------|-----------------|---------|-----------|
| Blood Pressure Service (BLS) | The Blood Pressure Service (`0x1810`) and its Blood Pressure Measurement characteristic (`0x2A35`) | 1.1.1 (adopted 2020-06-16) | <https://www.bluetooth.com/specifications/specs/blood-pressure-service-1-1-1/> |
| Blood Pressure Profile (BLP) | The profile that uses the Blood Pressure Service, including the Collector/Sensor roles | 1.1.1 (adopted 2020-06-16) | <https://www.bluetooth.com/specifications/specs/blood-pressure-profile-1-1-1/> |
| GATT Specification Supplement (GSS) | Field structure of the Blood Pressure Measurement characteristic: flags byte, the three SFLOAT compound values (systolic, diastolic, MAP), unit flag, timestamp, pulse rate, user id, and measurement status | Current published revision | <https://www.bluetooth.com/specifications/specs/gatt-specification-supplement/> |
| Assigned Numbers | UUID assignments for the Blood Pressure Service (`0x1810`) and Blood Pressure Measurement characteristic (`0x2A35`) | Current published revision | <https://www.bluetooth.com/specifications/assigned-numbers/> |
| ISO/IEEE 11073-20601 | The 16-bit SFLOAT (short float) medical-device value encoding: 4-bit signed exponent and 12-bit signed mantissa, and the reserved special values (NaN, NRes, ±INFINITY) | Personal Health Data Exchange Protocol | <https://standards.ieee.org/ieee/11073-20601/5619/> |

## How the specifications map to the parser

The Blood Pressure Measurement characteristic (`0x2A35`) payload begins with a
flags byte, followed by three mandatory SFLOAT compound values (systolic,
diastolic, mean arterial pressure), then optional fields. The parser decodes
each field per the GATT Specification Supplement and the IEEE-11073 SFLOAT
definition:

- **Bit 0 — Blood Pressure Units**: `0` = values are in mmHg; `1` = values are in
  kPa. When kPa is indicated, the parser normalizes systolic and diastolic to
  `mm[Hg]` before constructing the reading.
- **Bit 1 — Timestamp present**: when set, a 7-byte org.bluetooth date-time field
  follows the three SFLOATs. The parser uses it as the reading's measurement
  (`effective`) time, enabling store-and-forward.
- **Bit 2 — Pulse Rate present**: accounted for when computing the minimum payload
  length and the offsets of the fields after it, but not used by this parser.
- **Bit 4 — Measurement Status present**: a 2-byte bitfield after the user ID.
  The bits saying the reading cannot be trusted become `device_issues`, and
  `DeviceStatusValidator` rejects the reading (ADR-0005). See the table below.
- **Bit 3 — User ID present**: a multi-user cuff sends a 1-byte user ID after the
  timestamp and pulse rate (`0xFF` means "unknown user"). The parser decodes it
  **only to compare** with `VOF_DEVICE_USER_ID` and keeps the outcome
  (`device_user`), never the ID. `DeviceUserValidator` rejects readings from other
  users, and every reading from a multi-user cuff when the setting is unset. The ID
  is never logged, stored, or put into FHIR (ADR-0004).
- **SFLOAT values**: each of systolic, diastolic, and MAP is a 16-bit SFLOAT (a
  4-bit signed exponent and a 12-bit signed mantissa). Reserved mantissa values
  (NaN, NRes, ±INFINITY, and the reserved value) do not represent a usable number.
  Only systolic and diastolic are used; MAP is device-derived and is intentionally
  not modelled.

Payloads too short for the fields their flags byte declares, carrying a reserved
or unusable SFLOAT for the systolic or diastolic value, or carrying an invalid
calendar date-time when the timestamp flag is set, are rejected (`parse` returns
`None`) so the adapter drops them without yielding a reading.

A timestamp whose year, month or day is `0` means the device's clock is not
set (GSS Date Time: "not known"). That reading is dropped too, but logged at
INFO with the reason and no value, so the user can set the clock; it is not
given the arrival time, which would be wrong for a stored reading (ADR-0007).

## Measurement Status bits

Source: GATT Specification Supplement, version date 2026-09-09, §3.34.3,
Table 3.55 "Measurement Status field".

| Bit | GSS definition (value 1) | Handling |
|-----|--------------------------|----------|
| 0 | Body movement detected during measurement | Rejected (`body movement`) |
| 1 | Cuff too loose | Rejected (`cuff too loose`) |
| 2 | Irregular pulse detected | **Accepted.** A clinical finding (possible arrhythmia), not a fault in the reading; rejecting it would drop every reading from a person with AF |
| 3–4 | Pulse rate exceeds upper limit (`0b01`) / less than lower limit (`0b10`) | Accepted; concerns pulse rate, which this parser does not record |
| 5 | Improper measurement position | Rejected (`improper measurement position`) |
| 6–15 | Reserved for Future Use | Ignored |

An absent Measurement Status field means no issues, as before.

## Timezone assumption

The org.bluetooth date-time field carries no timezone. A decoded device
timestamp is read as a wall-clock time in the zone named by the `timezone`
setting (an IANA name such as `America/Phoenix`), or in the **host's local
zone** with the default `local`, and is returned timezone-aware. A reading taken
in a zone other than the configured one is mislabelled. `VitalSign` rejects a
naive `effective` (ADR-0007).

## Trademark notice

Bluetooth® is a registered trademark of Bluetooth SIG, Inc. This project is not
affiliated with or endorsed by Bluetooth SIG. Bluetooth terminology is used here
only to describe compatibility with published specifications.
