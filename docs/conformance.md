<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->

# US Core conformance

Every Observation is built with the `fhir.resources` models, which proves it is a
well-formed FHIR R4 resource. It does not prove that the Observation conforms to the
US Core profile in its `meta.profile`. That is checked separately: on every pull
request, CI runs the official HL7 FHIR validator over example resources produced by
the code, and **fails on any error** (#42).

## What is validated

The files in [`examples/`](examples/). Each simulated adapter sends one reading
through the service's own pipeline (orchestrator, mapper, simulated-data label), so an
example is what `GET /fhir/Observation` returns. Only the Observation `id`,
`effectiveDateTime` and `issued` are replaced by fixed values, so the files only change
when the code does.

| File | Resource | Validated against |
|---|---|---|
| [`Observation-heart-rate.json`](examples/Observation-heart-rate.json) | Heart rate, `8867-4` | [US Core Heart Rate](https://hl7.org/fhir/us/core/STU9/StructureDefinition-us-core-heart-rate.html) |
| [`Observation-blood-pressure.json`](examples/Observation-blood-pressure.json) | Blood-pressure panel, `85354-9`, with systolic and diastolic components | [US Core Blood Pressure](https://hl7.org/fhir/us/core/STU9/StructureDefinition-us-core-blood-pressure.html) |
| [`Observation-oxygen-saturation.json`](examples/Observation-oxygen-saturation.json) | SpO2, `59408-5` and `2708-6` | [US Core Pulse Oximetry](https://hl7.org/fhir/us/core/STU9/StructureDefinition-us-core-pulse-oximetry.html) |
| [`Observation-body-temperature.json`](examples/Observation-body-temperature.json) | Body temperature, `8310-5`, no site | [US Core Body Temperature](https://hl7.org/fhir/us/core/STU9/StructureDefinition-us-core-body-temperature.html) |
| [`Observation-body-temperature-oral.json`](examples/Observation-body-temperature-oral.json) | Body temperature with `bodySite` (SNOMED CT, [ADR-0006](adr-0006-temperature-measurement-site.md)) | US Core Body Temperature |
| [`Observation-body-weight.json`](examples/Observation-body-weight.json) | Body weight, `29463-7` | [US Core Body Weight](https://hl7.org/fhir/us/core/STU9/StructureDefinition-us-core-body-weight.html) |
| `Device-mock-*.json` (5) | The simulated Device each Observation refers to | Base FHIR R4 Device (the service declares no profile) |
| [`Patient-local-patient.json`](examples/Patient-local-patient.json) | The local Patient | Base FHIR R4 Patient (the service declares no profile) |

The validator checks each resource against the profiles it declares in `meta.profile`,
so the Patient and Devices are checked against base R4 only. The minimal Patient is not
meant to meet US Core Patient, which requires an identifier, a name and a gender; the
service is a gateway for one local person, not a patient registry.

All examples come from mock adapters, so they carry the `HTEST` security label
([ADR-0002](adr-0002-mark-patient-generated-and-simulated-observations.md)).

## Pinned versions

| What | Version |
|---|---|
| HL7 FHIR validator ([`validator_cli.jar`](https://github.com/hapifhir/org.hl7.fhir.core/releases/tag/6.10.4)) | 6.10.4, SHA-256 `1106b9d58f9e363e47bea7c4fc065841e5fc91fe9d062775c3bfdd212bd653cc` |
| FHIR | 4.0.1 (`-version 4.0.1`) |
| US Core | 9.0.0 (`-ig hl7.fhir.us.core#9.0.0`) |
| Personal Health Device IG | 2.0.0 (`-ig hl7.fhir.uv.phd#2.0.0`), which defines the `phd` category code every Observation carries (ADR-0002) |
| Java | Temurin 17 |
| Terminology | the validator's default server, `tx.fhir.org`, so LOINC, UCUM and SNOMED CT codes and displays are checked too |

The versions are set once, in the `conformance` job of
[`.github/workflows/ci.yml`](../.github/workflows/ci.yml). The validator jar and the
downloaded FHIR packages are cached under a key made of these versions, so changing
one downloads again. The jar's checksum is verified on every run.

## Result

First run, 2026-12-02, with the versions below: **no errors** in any of the 12 example
resources. Every resource has the `dom-6` narrative warning, and the blood-pressure panel
one more (explained below). The same run, over two Devices built like the real adapters'
(one with a Bluetooth MAC address, one with the cuff's `profile` key), also gave no
errors. An earlier run found that every Device failed base R4 because its identifier
systems were bare names such as `mock`; that was fixed first (#10, `fhir-conventions.md`).

## Where the result is

- **Each pull request:** the `conformance` job's summary lists, for every file, the
  number of errors, warnings and information messages, and every error. The validator's
  full output (a Bundle of OperationOutcomes) is attached to the run as the
  `us-core-validation` artifact.
- **Fails on:** any `error` or `fatal` issue, a validator that writes no output, or
  examples in `docs/examples/` that no longer match what the code produces (also checked
  by `tests/tools/test_make_conformance_examples.py` in the fast suite).
- **The validator's own exit code is not the gate:** 6.10.4 exits with 0 even when it
  reports errors, so `tools/summarize_validation.py` reads its output and fails the job.
- **Warnings** do not fail the job. Expected ones, from the first run (2026-12-02):
  - `dom-6` on every resource ("A resource should have narrative"), a best-practice
    warning: the service writes no narrative (`fhir-conventions.md`).
  - On the blood-pressure panel, `85354-9` is not in the *Vital Sign Result Type* value
    set. That value set lists individual results; US Core Blood Pressure itself requires
    the panel code `85354-9`.
- **Information** messages say each Observation was also checked against the base FHIR
  vital-signs profile for its LOINC code, and that the second category (`phd`) matches
  no slice of the profile, which the profiles allow.

## Running it locally

```bash
# 1. Regenerate the examples (commit the result when it changes)
uv run python tools/make_conformance_examples.py

# 2. Validate them (Java 17+; the jar is about 200 MB)
curl -fsSLO https://github.com/hapifhir/org.hl7.fhir.core/releases/download/6.10.4/validator_cli.jar
java -jar validator_cli.jar docs/examples/*.json \
  -version 4.0.1 -ig hl7.fhir.us.core#9.0.0 -ig hl7.fhir.uv.phd#2.0.0 \
  -output validation-results.json

# 3. Summarize (exits with 1 on any error)
uv run python tools/summarize_validation.py validation-results.json
```

## History

Before this job, conformance was checked by hand with the same validator and versions:
[#17](https://github.com/soroushdty/vitals-on-fhir/issues/17) (which found that US Core
Pulse Oximetry also requires `2708-6`), ADR-0002 (the patient-generated and simulated
markers) and ADR-0006 (each body-site code).
