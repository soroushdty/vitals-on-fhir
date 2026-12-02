# FHIR API and output

## FHIR output

Each accepted heart-rate measurement becomes an Observation conforming to the [US Core Heart Rate profile](http://hl7.org/fhir/us/core/StructureDefinition/us-core-heart-rate):

```json
{
  "resourceType": "Observation",
  "id": "example-hr-1",
  "meta": {
    "profile": ["http://hl7.org/fhir/us/core/StructureDefinition/us-core-heart-rate"]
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
    "coding": [{ "system": "http://loinc.org", "code": "8867-4", "display": "Heart rate" }]
  },
  "subject": { "reference": "Patient/local-patient" },
  "performer": [{ "reference": "Patient/local-patient" }],
  "device": { "reference": "Device/smart-band-10" },
  "effectiveDateTime": "2026-09-21T18:04:12.345Z",
  "issued": "2026-09-21T18:04:12.402Z",
  "valueQuantity": {
    "value": 72,
    "unit": "/min",
    "system": "http://unitsofmeasure.org",
    "code": "/min"
  }
}
```

`effectiveDateTime` is when the measurement was taken. `issued` is when `vitals-on-fhir` produced the Observation.

An example of every resource the service produces, one Observation per vital sign included, is in [`examples/`](examples/). CI validates them against US Core; see [conformance.md](conformance.md).

Every Observation is marked as patient-generated health data: the second `category` (`phd`, from the HL7 Personal Health Device IG) says it came from a personal health device through a gateway, and `performer` names the patient who took the reading. Readings from the mock adapters, and their Device, also carry the security label `HTEST` (`http://terminology.hl7.org/CodeSystem/v3-ActReason`, "test health data") in `meta.security`, so simulated data can't be mistaken for real measurements. See [ADR-0002](adr-0002-mark-patient-generated-and-simulated-observations.md).

## FHIR API (read-only)

All requests require `Authorization: Bearer <token>`, except in demo mode (no `VOF_API_TOKEN` set, mock adapter only), where no token is needed. Responses use `application/fhir+json`, and search results are FHIR `Bundle`s (`type: searchset`).

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/fhir/metadata` | `CapabilityStatement`. Its Observation entry lists the five US Core profiles the server emits as `supportedProfile`, and the `code` parameter names their LOINC codes |
| `GET` | `/fhir/Observation` | Search by `code`, `date`, `_sort=-date`, `_count` (see [Search parameters](#search-parameters)) |
| `GET` | `/fhir/Observation/{id}` | Read one Observation |
| `GET` | `/fhir/Patient/{id}` | Read the configured local Patient |
| `GET` | `/fhir/Device/{id}` | Read the connected Device. Built from the adapter on each request, so a Bluetooth device's address appears once the device has been found |

```bash
curl -H "Authorization: Bearer $VOF_API_TOKEN" \
  "http://localhost:8000/fhir/Observation?code=http://loinc.org|8867-4&_sort=-date&_count=10"
```

### Search parameters

| Parameter | Behaviour |
|---|---|
| `code` | A FHIR token. `8867-4` matches that code in any system; `http://loinc.org\|8867-4` needs the system too; `\|8867-4` matches a coding without a system; `http://loinc.org\|` matches any LOINC-coded Observation. Every coding is searched, so SpO2 is found by `59408-5` or `2708-6` |
| `date` | Filters `effectiveDateTime`. A value covers the range its precision implies: `2026-10` is the month, `2026-10-07` the day, `2026-10-07T12:00:00Z` one second. The prefixes `eq` (the default), `ge`, `gt`, `le` and `lt` compare that range with the reading's time, so `gt2026-10-07` means from 8 October on. Repeat the parameter for a range: `date=ge2026-10-01&date=lt2026-11-01`. A value without a UTC offset is in the zone set by `VOF_SEARCH_TIMEZONE` (default `UTC`) |
| `_sort` | `-date` only (newest first) |
| `_count` | Page size. `Bundle.total` still counts every match |

An invalid `date` returns 400 with an `OperationOutcome` (`invalid`), and so do the prefixes `ne`, `sa`, `eb` and `ap` (`not-supported`). Other search parameters are ignored. In a URL, write the `+` of a UTC offset as `%2B` (an unencoded `+` is also accepted).

## Settings

`GET /settings` and `PUT /settings` (plain JSON, not FHIR) serve the dashboard's Settings page ([ADR-0008](adr-0008-change-settings-from-the-dashboard.md)). Both need the token, like the FHIR API (in demo mode, no token). The FHIR API itself stays read-only.

- `GET /settings` lists every setting the page shows, each as `{"value", "source", "set_by", "editable"}`: `source` is `default`, `config`, `env` or `cli`, and `set_by` names the variable or argument for the last two. It also gives the path of `config.yaml`, whether the service can write it, and `token: {"set", "set_by"}`. The token itself is never returned.
- `PUT /settings` with `{"changes": {"hr_max": 220, "timezone": "America/Phoenix"}}` checks the changes, writes only those lines into `config.yaml` (keeping the rest of the file, comments included) and applies them without a restart. It answers with the new `GET /settings`. A device change (`adapter`, `device_name`, `device_user_id`, `mock_interval`, `timezone`) stops the current adapter and connects the new one; Observations already stored are kept, and their Device can still be read. Range changes apply to the next reading, and `search_timezone` to the next search.
- Refusals: `400` with `{"errors": {"<field>": "<why>"}}` names each refused field: an invalid value, a range whose lowest is not below its highest, a setting the environment or command line sets, the token, storage, network or demo mode, or a real device without a token. `409` with `{"message"}` means `config.yaml` cannot be written; `403` means demo mode is listening beyond loopback, where nothing protects the page. Nothing is saved or applied unless every change is accepted.

## Reading counts

`GET /reading-counts` (plain JSON, not FHIR) says how many readings the service kept, and how many it rejected and why, since startup or since a simulated scenario was last started (#80). It needs the token, like the FHIR API (in demo mode, no token):

```json
{
  "kept": 112,
  "rejected": {"duplicate": 1, "plausible_range": 2, "sensor_contact": 9},
  "failed": 0,
  "since": "2026-10-07T14:30:00+00:00"
}
```

- `kept`: readings that became an Observation.
- `rejected`: readings each validator turned away, by its name. A validator that has rejected nothing is not listed. The shipped ones are `plausible_range` and `component_range` (a value no living person could have), `sensor_contact` (the sensor was not on the skin), `device_status` (the device flagged the measurement, [ADR-0005](adr-0005-honour-device-reported-measurement-status.md)), `device_user` (another user of a shared cuff or scale, [ADR-0004](adr-0004-attribute-multi-user-device-readings.md)) and `duplicate` (a reading already received).
- `failed`: readings that passed every check but could not be built into an Observation (an error, logged).
- `since`: when counting started, in UTC.

Every reading the adapter passed on is in exactly one of these; a payload too malformed to read as a reading is dropped by the adapter before it is counted. Only counts are kept, never a value or the text of a rejection. The dashboard shows the same counts on its status line, and the reasons when it is opened.
