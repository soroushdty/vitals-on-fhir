<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->

# ADR-0007 — Device timestamps in store-and-forward: unknown clocks, untimestamped re-sends, naive times

- **Status:** Accepted
- **Date:** 2026-12
- **Deciders:** Soroush Dianaty
- **Context tags:** ble, pipeline, fhir
- **Issue:** #53

## Context

ADR-0001 put store-and-forward in phase 2: readings whose measurement time
(`effective`) differs from the time they are processed, such as the readings a
cuff stored and sends when it reconnects. Timestamped readings already work:
each keeps its device time as `effective`, gets its own `issued`, sorts by
measurement time in a date search, and an exact re-send is rejected by
`DuplicateValidator`. The phase-2 completeness audit (2026-10-08) found three
cases the design did not settle:

1. **A reading without a timestamp.** The parser gives it the time it arrived.
   If the device sends it again, the copy arrives later, so it has a different
   `effective` and is stored a second time.
2. **A device whose clock is not set.** It sets the timestamp flag but sends a
   date of all zeros. `decode_timestamp` returned `None`, and the reading was
   dropped with only a DEBUG log, so the user saw nothing and could not tell why.
3. **A naive `effective`.** FR-HH-6 requires a timezone-aware time, but
   `VitalSign` accepted a naive one, and the mapper would have read it as the
   host's local time.

### Sources reviewed (2026-12-02)

- **GATT Specification Supplement**, version date 2026-09-09, §3.80 Date Time,
  Table 3.144 [1]: Year `0` means "the year is
  not known", Month `0` "the month is not known", and Day `0` "the day of month
  is not known". Hours, Minutes and Seconds have no "unknown" value, so `00:00:00`
  is a real time (midnight).

## Decision

1. **Untimestamped re-sends are kept.** A reading without a timestamp has
   nothing that tells a re-send from a new measurement with the same value: two
   readings of 125/82 a minute apart are both real. Dropping repeated values
   within some window would lose real readings, so both are stored, and this is
   a documented limitation. Devices that send stored readings normally
   timestamp them, and those re-sends are still dropped.
2. **A reading with an unknown date is dropped, and says why at INFO.** When the
   year, month or day is `0`, the device does not know when the reading was
   taken. Stamping it with the arrival time would give stored readings the
   wrong time, perhaps days late, and a wrong time is worse than no reading
   (as with the site in ADR-0006, no guessing). The parser logs at INFO:
   "Skipping a blood-pressure reading: the device's clock is not set (it
   reports an unknown date). Set its clock, for example in the device's app."
   The value is not logged (NFR-5). Other invalid dates, such as month 13 or
   30 February, are still dropped at DEBUG, as malformed payloads are.
3. **`VitalSign` rejects a naive `effective`** with a `ValueError` naming the
   class. Every parser and mock already produces an aware time, so this changes
   no valid path; it stops a future adapter from labelling readings with the
   host's zone by accident.

## Consequences

- A user whose cuff, thermometer or scale has never had its clock set sees why
  its readings are missing, and what to do, in the default log.
- A device that re-sends a reading without a timestamp produces a duplicate
  Observation. The two have the same value and different `effective` times a
  short time apart.
- Code that builds readings by hand must pass an aware datetime.
- `tests/pipeline/test_store_and_forward.py` sends a queued burst (out of order,
  an exact re-send, an unknown date, and an untimestamped reading twice) from a
  fake BLE client through the pipeline the CLI builds, into the store, and
  checks each of these outcomes.
- Not settled here: whether a device that advertises only briefly after
  measuring is missed while the adapter waits to reconnect (the back-off is
  capped at 30 s). That needs real hardware; see #75.

## References

1. Bluetooth SIG. GATT Specification Supplement, version date 2026-09-09.
   <https://www.bluetooth.com/specifications/gss/>. The same text is in the
   SIG's YAML source,
   <https://bitbucket.org/bluetooth-SIG/public/src/main/gss/org.bluetooth.characteristic.date_time.yaml>
   (retrieved 2026-12-02).
