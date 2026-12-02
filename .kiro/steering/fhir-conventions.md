---
inclusion: fileMatch
fileMatchPattern: "src/vitals_on_fhir/fhir/**,src/vitals_on_fhir/vitals/**,src/vitals_on_fhir/api/**"
---

# FHIR conventions — vitals-on-fhir

## Version and profiles

- FHIR version: **R4 (4.0.1)**. Use `fhir.resources` R4B-compatible models; target R4 4.0.1 semantics throughout.
- Every Observation must conform to the relevant **US Core vital-signs profile** declared in the vital-sign class's `us_core_profile` class variable.
- Every Observation must include the base **vital-signs category** coding regardless of which profile it conforms to.
- Generated resources must validate before being served. Run `fhir.resources` model validation at construction time; do not serve resources that fail it.

## Canonical Observation shape

The following fields are required on every Observation produced by this project. Field order follows the FHIR spec.

```json
{
  "resourceType": "Observation",
  "id": "<uuid>",
  "meta": {
    "profile": ["<vital_class.us_core_profile>"],
    "security": [{                      // only for a simulated device
      "system": "http://terminology.hl7.org/CodeSystem/v3-ActReason",
      "code": "HTEST",
      "display": "test health data"
    }]
  },
  "status": "final",
  "category": [{
    "coding": [{
      "system": "http://terminology.hl7.org/CodeSystem/observation-category",
      "code": "vital-signs",
      "display": "Vital Signs"
    }]
  }, {
    "coding": [{
      "system": "http://hl7.org/fhir/uv/phd/CodeSystem/PhdObservationCategories",
      "code": "phd",
      "display": "PHD generated Observation"
    }]
  }],
  "code": {
    "coding": [{
      "system": "http://loinc.org",
      "code": "<vital_class.loinc_code>",
      "display": "<human-readable name>"
    }]
  },
  "subject": { "reference": "Patient/<VOF_PATIENT_ID>" },
  "performer": [{ "reference": "Patient/<VOF_PATIENT_ID>" }],
  "device":  { "reference": "Device/<device_id>" },
  "effectiveDateTime": "<vital.effective as ISO 8601 UTC>",
  "issued": "<processing time as ISO 8601 UTC>",
  "valueQuantity": {
    "value": <vital.value>,
    "unit": "<display unit>",
    "system": "http://unitsofmeasure.org",
    "code": "<vital_class.ucum_unit>"
  }
}
```

Rules:
- `code.coding` holds `loinc_code` first, then one LOINC coding per `additional_loinc_codes` (e.g. `2708-6` after `59408-5` for SpO2).
- `status` is always `"final"` for MVP measurements.
- `effectiveDateTime` comes from `vital.effective` (timezone-aware; convert to UTC ISO 8601).
- `issued` is set by the mapper at processing time, not by the adapter. Always set both fields.
- `subject` and `device` are relative references only — no absolute URLs in the MVP.
- Every Observation is marked as patient-generated: the PHD `phd` category after `vital-signs`, and `performer` set to the same Patient as `subject` (ADR-0002).
- Observations from a simulated device (`DeviceInfo.simulated`) carry the `HTEST` security label, and so does the simulated Device. The orchestrator adds it with `mark_simulated`, so it applies whichever mapper built the Observation.
- `bodySite` is set only when the device reports a specific site (`vital.body_site`, a SNOMED CT body-structure concept), and is omitted otherwise (ADR-0006).
- Do not add extra fields, extensions, or narrative (`text`) unless a US Core profile explicitly requires them, or a US Core Must Support element or a published HL7 IG calls for them and an ADR records the choice (as ADR-0002 does for the fields above). A core Observation element that carries measurement context the device itself reports (such as `bodySite`) may also be added when an ADR records the choice and the codes, and the validator accepts the result (ADR-0006). Do not use codes the validator cannot resolve in a published code system (e.g. the draft US Core `patient-supplied` tag).

## How class metadata drives mapping

`ScalarVitalMapper` reads directly from the vital-sign class's `ClassVar` metadata:

| FHIR field | Source |
|-----------|--------|
| `meta.profile` | `vital_class.us_core_profile` |
| `code.coding[0].code` | `vital_class.loinc_code` |
| `code.coding[0].system` | hardcoded `"http://loinc.org"` |
| `code.coding[1..]` | `vital_class.additional_loinc_codes`, same system |
| `valueQuantity.code` | `vital_class.ucum_unit` |
| `valueQuantity.system` | hardcoded `"http://unitsofmeasure.org"` |
| `category` | hardcoded vital-signs coding, then the PHD `phd` coding |
| `performer` | the `patient_ref` passed to the mapper |
| `bodySite` | `vital.body_site` (SNOMED CT), omitted when `None` |

A new `ScalarVital` subclass with correct metadata automatically produces a valid Observation with no mapper code.

## Device and Patient handling

- The **Patient** resource is a minimal synthetic resource built from `VOF_PATIENT_ID`. It has `resourceType`, `id`, and no clinical data. `build_patient(patient_id)` in `fhir/builders.py` constructs it.
- The **Device** resource is built from `DeviceInfo` (manufacturer, model, identifiers). `build_device(device_info)` in `fhir/builders.py` constructs it. The Device `id` is derived deterministically from `device_info` (e.g. slugified model name); it must be stable across restarts within a session.
- Every `Device.identifier.system` is an absolute URI (#10); the validator reports a bare name as an error. `build_device` derives it from the `DeviceInfo.identifiers` key:
  - `bluetooth_address` holding a MAC address → `http://hl7.org/fhir/sid/eui-48/bluetooth`, the system the HL7 Personal Health Device IG 2.0.0 defines for a Bluetooth MAC (PhdDevice `btmacAddressIdentifier`), with the value as six dash-separated upper-case hex pairs (`D9-AF-51-34-DC-33`). An address that is not a MAC (macOS reports a per-host UUID) is not labelled EUI-48.
  - a key that is already an absolute URI → used as is, so an adapter can name a standard system itself.
  - any other key (`mock`, or a non-MAC `bluetooth_address`) → `https://github.com/soroushdty/vitals-on-fhir/identifier/<key>`, this project's namespace.
- An identifier must tell one device from another (#78). A BLE adapter identifies the device it selected by its Bluetooth address (`BleConnection.address`), and has no identifier before one is selected; a value shared by every device of a kind, such as the name of the Bluetooth service, is not an identifier.
- Both resources are constructed at startup in `cli.py` and passed to the mapper as reference strings (`"Patient/<id>"`, `"Device/<id>"`). They are not regenerated per observation.

## ID strategy

- Observation IDs are **UUIDs (v4)**, generated at mapper time, unique per Observation.
- Patient and Device IDs are short, stable, human-readable strings derived from config (`VOF_PATIENT_ID`) or device info. Do not use UUIDs for Patient/Device.
- IDs are strings; do not use numeric or sequential IDs.

## Bundle and search behavior

- Search results are returned as a `Bundle` with `type: "searchset"`.
- The Bundle `total` field reflects the number of matching entries, not the page size.
- Each entry has `fullUrl` set to `"<base_url>/fhir/Observation/<id>"` and `resource` containing the full Observation.
- Supported search parameters for `GET /fhir/Observation`:

| Parameter | Behavior |
|-----------|---------|
| `code` | FHIR token: `code` (any system), `system\|code` (both must match one coding), `\|code` (a coding without a system), or `system\|` (any code in the system), e.g. `http://loinc.org\|8867-4` |
| `date` | Filter by `effectiveDateTime`. A value covers the range its precision implies (`2026` a year, `2026-10-07` a day, `…T12:00:00Z` a second); `eq` (default), `ge`, `gt`, `le`, `lt` compare that range with the instant. Repeated `date` parameters must all match. A value without a UTC offset is in the zone set by `search_timezone` (`VOF_SEARCH_TIMEZONE`; default `UTC`, or `local`, or an IANA name), by the wall clock. An invalid value, or the prefixes `ne`, `sa`, `eb`, `ap`, return 400 |
| `_sort` | `-date` (descending effectiveDateTime) is the only supported value in the MVP |
| `_count` | Limit result set size; default is all results up to `VOF_STORE_MAX` |

- Unsupported search parameters are ignored silently (do not return an error). An invalid value of a supported parameter is a 400, never an unfiltered search.
- `GET /fhir/metadata` returns a `CapabilityStatement` documenting the supported endpoints and search parameters.

## OperationOutcome for errors

Return a `OperationOutcome` resource (via `build_operation_outcome()`) for all error responses, including:
- 401 Unauthorized (missing or invalid token)
- 404 Not Found (resource does not exist)
- 400 Bad Request (malformed request parameters)

Structure:

```json
{
  "resourceType": "OperationOutcome",
  "issue": [{
    "severity": "<fatal|error|warning|information>",
    "code": "<issue-type code>",
    "diagnostics": "<human-readable message>"
  }]
}
```

Use issue-type codes from the FHIR value set (e.g. `"security"` for auth failures, `"not-found"` for 404, `"invalid"` for 400). Never include secret values, stack traces, or internal system details in `diagnostics`.

## Validation before serving

Construct resources using `fhir.resources` model classes. Pydantic validation runs at construction time. Do not disable validation or catch `ValidationError` silently. If a resource fails to construct, log the error at `ERROR` level and return a 500 OperationOutcome — do not serve an invalid resource.

## Choosing codes for a new vital sign

Follow this decision process when adding a new vital-sign class:

1. **LOINC code**: use the LOINC term for the specific measurement panel (e.g. `59408-5` for SpO2). Check [loinc.org](https://loinc.org) for the current preferred term. Cite the LOINC release version in `docs/`. A profile may require more than one code: US Core Pulse Oximetry, and the base FHIR `oxygensat` profile, also require `2708-6`. Read the profile's `code.coding` slices and put any further required codes in `additional_loinc_codes`, then confirm with the HL7 FHIR validator (#17).
2. **UCUM unit**: use the UCUM code, not the display string (e.g. `/min`, `%`, `Cel`, `kg`). Verify at [ucum.org](https://ucum.org). The `valueQuantity.unit` display string may be human-friendly, but `valueQuantity.code` must be the UCUM code.
3. **US Core profile URL**: find the profile in the [US Core Implementation Guide](https://www.hl7.org/fhir/us/core/). Use the canonical URL exactly as published. If no US Core profile exists for the measurement, use the base FHIR vital-signs profile (`http://hl7.org/fhir/StructureDefinition/vitalsigns`) as a fallback and document the decision in `docs/`.
4. Record sources in `docs/` before adding the code to the class.

## Content-type

All API responses use `Content-Type: application/fhir+json`. This applies to both successful responses and error OperationOutcomes. Do not use `application/json`.
