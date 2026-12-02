<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="src/vitals_on_fhir/dashboard/static/logo-dark.webp" />
    <img src="src/vitals_on_fhir/dashboard/static/logo-light.webp" alt="vitals-on-fhir" width="320" />
  </picture>
</h1>

**Consumer wearables and home health devices → HL7® FHIR® R4.**

> **Status:** research prototype with tagged [releases](https://github.com/soroushdty/vitals-on-fhir/releases). Development is spec-driven; changes to commands, endpoints, configuration and public classes are recorded in [`CHANGELOG.md`](CHANGELOG.md).

> **Not a medical device.** A research and educational proof-of-concept for healthcare interoperability. Not for diagnosis, treatment, or any clinical decision-making.

## What is this?

Most wearables lock their data inside proprietary apps and clouds, yet many can speak open Bluetooth standards. `vitals-on-fhir` acquires vital signs from those open channels and exposes them as standards-compliant HL7 FHIR R4 Observations. Any FHIR-capable system (an EHR sandbox, a research pipeline, a caregiver dashboard) can then consume patient-generated vital signs without device-specific integrations. The project focuses on the bridge; downstream apps and analytics are left to whoever consumes the FHIR API.

### What it supports today

Five vital signs, each from a standard Bluetooth health service, each mapped to its US Core vital-signs profile:

| Vital sign | Bluetooth service (GATT) | Adapter: real / simulated | LOINC | Unit (UCUM) | US Core 9 profile |
|---|---|---|---|---|---|
| Heart rate | Heart Rate `0x180D` | `miband10` / `mock` | `8867-4` | `/min` | [Heart Rate](https://hl7.org/fhir/us/core/STU9/StructureDefinition-us-core-heart-rate.html) |
| Blood pressure | Blood Pressure `0x1810` | `bp` / `mock-bp` | `85354-9` panel, with `8480-6` systolic and `8462-4` diastolic components | `mm[Hg]` | [Blood Pressure](https://hl7.org/fhir/us/core/STU9/StructureDefinition-us-core-blood-pressure.html) |
| Oxygen saturation | Pulse Oximeter `0x1822` | `spo2` / `mock-spo2` | `59408-5` and `2708-6` | `%` | [Pulse Oximetry](https://hl7.org/fhir/us/core/STU9/StructureDefinition-us-core-pulse-oximetry.html) |
| Body temperature | Health Thermometer `0x1809` | `temp` / `mock-temp` | `8310-5` | `Cel` | [Body Temperature](https://hl7.org/fhir/us/core/STU9/StructureDefinition-us-core-body-temperature.html) |
| Body weight | Weight Scale `0x181D` | `weight` / `mock-weight` | `29463-7` | `kg` | [Body Weight](https://hl7.org/fhir/us/core/STU9/StructureDefinition-us-core-body-weight.html) |

- **Hardware:** heart rate is tested on a Xiaomi Smart Band 10. The cuff, oximeter, thermometer and scale adapters follow the Bluetooth specifications and are tested without hardware; they have not yet been tried with a specific device. See [device compatibility](docs/device-compatibility.md).
- **Conformance:** on every pull request, CI validates an Observation from each simulated adapter (blood pressure as a panel, and a temperature with `bodySite`), the Patient and each Device with the HL7 FHIR validator 6.10.4 against US Core 9.0.0, and fails on any error. See the [result, pinned versions and example resources](docs/conformance.md).
- **Device-reported details are kept or acted on:** measurement time, the thermometer's body site, readings the device flags as unreliable (rejected), and which user of a shared cuff or scale took the reading (only the configured user's readings are kept). See the [decision records](docs/README.md#architecture-decision-records).
- **Adding a vital sign** means a class that declares its codes, unit and profile, plus an adapter; the existing mappers build its Observations. See [architecture](docs/architecture.md); [#43](https://github.com/soroushdty/vitals-on-fhir/issues/43) measures what each addition took.

The service reads one device at a time and keeps Observations in memory.

## Quick start

**Requirements:** Python 3.12+, [uv](https://docs.astral.sh/uv/), and a Bluetooth LE adapter (only for real devices; the mock adapter needs none, and the Bluetooth library isn't even loaded).

```bash
git clone https://github.com/soroushdty/vitals-on-fhir.git
cd vitals-on-fhir
uv sync
cp .env.example .env          # optional; set VOF_API_TOKEN here to use a real device
```

**Run with simulated data (no device or token needed):**

```bash
uv run vitals-on-fhir
```

With no `VOF_API_TOKEN` set, the service starts in **demo mode**: it runs the mock adapter (`mock`, or another `mock-*` adapter you choose), the API and dashboard need no token, and a startup warning says so. A real device always needs a token: `--adapter miband10` without one stops with an error instead of falling back to simulated data. Turn demo mode off with `--no-demo` (or `VOF_DEMO_MODE=false`, or `demo_mode: false` in `config.yaml`) to make a missing token a startup error.

### Using the dashboard

Once the service is running, open **`http://127.0.0.1:8000/`** in a browser. The start page shows the safety and scope notes and asks for your `VOF_API_TOKEN` (in demo mode there is no token field). Press **I understand — connect**: the token is checked and the live monitor opens.

- **Top bar:** the device in use (marked *Demo · simulated data* in demo mode), **Home**, which disconnects and returns to the start page (for example to use a different token), a **Dark / Light** switch for the colour theme (it follows your system setting until you choose, and remembers the choice in this browser), and **GitHub**, which opens this repository. The token is not stored, so a reload asks for it again.
- **Status line:** whether the device is connected, and how many readings were kept and rejected. Select it to see why readings were rejected (for example *no sensor contact* or *duplicate*). While the service is still looking for the device, the reason shows under it; so does a note when a streaming device sends no valid reading for a few seconds.
- **Latest reading:** which vital sign, its value and unit (blood pressure as systolic/diastolic) and when it was measured, in a colour of its own for each vital sign. Heart rate and SpO2, which stream, also get a live chart with its average and the lowest, average and highest values. A cuff, thermometer or scale sends one reading per measurement, so its reading stays on screen until the next one.
- **Sidebar:** the device the readings come from (name, manufacturer, identifiers, and whether its data is simulated), read from the FHIR Device resource.
- **Settings** (top bar): every setting, where its value comes from (built-in default, `config.yaml`, the environment, or the command line), and the file the service reads. The device, the plausible ranges and the time zones can be changed there: **Save and apply** writes only the changed lines to `config.yaml` and applies them without a restart (a device change reconnects; readings already stored are kept). A value set in the environment or on the command line is locked, since it wins over the file. Storage, network and demo mode are shown but changed only in the file, followed by a restart. The access token is never shown or changed there; the page says only whether one is set. Where `config.yaml` cannot be written (for example, mounted read-only in Docker), the page shows your changes as YAML to copy instead. In demo mode, saving works only on a loopback address ([ADR-0008](docs/adr-0008-change-settings-from-the-dashboard.md)).
- **FHIR resources:** each reading as the FHIR Observation the server produced, with the values that changed since the previous reading highlighted. **Pause** holds the current resource while readings keep arriving, **Recent readings** lists the last 20, and selecting a `Patient/…` or `Device/…` reference opens that resource from the FHIR API.

The page loads nothing from other sites: its font, [Public Sans](https://github.com/uswds/public-sans) (SIL Open Font License 1.1), is served with it.

With `--adapter mock` the sidebar also has a **Simulate a heart rhythm** panel with a dropdown of scenarios, grouped as:

- **Steady rhythms:** normal sinus rhythm, sinus bradycardia, sinus tachycardia, atrial fibrillation.
- **Rhythm episodes:** paroxysmal AF, supraventricular tachycardia (SVT), atrial flutter. Each starts normal, then the event begins and ends abruptly.
- **Activity and device:** exercise and recovery (a repeating ~2 minute ramp), an off-wrist sensor (readings are rejected and the dashboard says no valid reading has arrived), and a disconnect and reconnect (the dashboard shows the dropout and recovers on its own).

Pick a scenario and press **Simulate**: it starts from the beginning and clears everything from the previous run (the chart, the readings, and the Observations the service had stored, so `/fhir/Observation` shows only the new run). Pressing it again restarts the same scenario. These imitate the heart *rate* only (no ECG) and are not a diagnosis. The same start is available over HTTP (with your token, if one is set): `GET /mock/scenarios` lists the options and `PUT /mock/scenario` with `{"scenario": "atrial_fibrillation"}` starts one. These paths only exist for the mock adapter.

`--adapter mock-bp-backlog` imitates a blood-pressure cuff reconnecting with readings it stored while out of range: it first sends three past readings, out of order and one of them twice, then a live reading every `VOF_MOCK_INTERVAL` seconds. The Observations keep the times the readings were taken, a date search returns them in that order, and the re-sent one is stored once ([ADR-0007](docs/adr-0007-store-and-forward-timestamps.md)).

**Run with a Xiaomi Smart Band 10:**

1. Enable heart-rate broadcast on the band (a heart-rate sharing setting; its location varies by firmware).
2. Make sure the band isn't connected to another app that holds its only BLE connection. A band already connected to this computer (for example, paired in the system Bluetooth settings) is fine on Linux: the service uses that connection.
3. Set `VOF_API_TOKEN` in `.env` (real devices require it) and start the service:

```bash
uv run vitals-on-fhir --adapter miband10
```

Until the band is found, the service keeps looking and says why each attempt failed, in the terminal and on the dashboard: for example which devices it saw and whether `VOF_DEVICE_NAME` excluded them. If the band can't be found even though its broadcast is on, switch the broadcast off and on again; see [Troubleshooting](docs/device-compatibility.md#troubleshooting-the-device-is-not-found) for more.

**Run with a third-party adapter** by passing its fully qualified class path:

```bash
uv run vitals-on-fhir --adapter mypackage.adapters.MyStrapAdapter
```

### Install on Linux

Each [release](https://github.com/soroushdty/vitals-on-fhir/releases) has a `.deb` (Debian, Ubuntu), an `.rpm` (Fedora, RHEL, openSUSE), an AppImage and a `.tar.gz`, for x86_64 and aarch64. Each bundles its own Python and needs only glibc 2.28 or later:

```bash
sudo apt install ./vitals-on-fhir_VERSION-1_amd64.deb      # or: sudo dnf install ./vitals-on-fhir-VERSION-1.x86_64.rpm
vitals-on-fhir
```

See [Linux packages](docs/linux-packages.md) for every format, configuration and building them yourself.

### Run with Docker (Linux)

On a Linux host with Docker, no Python or clone is needed. Simulated data:

```bash
docker run --rm --network host ghcr.io/soroushdty/vitals-on-fhir
```

then open `http://127.0.0.1:8000/`. A real device also needs the host's D-Bus socket and AppArmor lifted for the container (`docker compose up` with [`compose.yaml`](compose.yaml) sets both). Windows and macOS are not supported: Docker Desktop cannot reach the computer's Bluetooth. See [Run with Docker](docs/docker.md).

## FHIR API

A local, **read-only** FHIR REST API serves the stored Observations. Every request requires `Authorization: Bearer <token>` (except in demo mode, where no token is set), responses use `application/fhir+json`, and search results are FHIR `Bundle`s (`type: searchset`).

```bash
curl -H "Authorization: Bearer $VOF_API_TOKEN" \
  "http://localhost:8000/fhir/Observation?code=http://loinc.org|8867-4&_sort=-date&_count=10"
```

See [docs/fhir-api.md](docs/fhir-api.md) for the full endpoint reference and an example Observation. `GET /reading-counts` (plain JSON, token required) says how many readings were kept and how many each check rejected.

## Configuration

Configuration comes from environment variables (or `.env`), plus an optional YAML file: copy `config.yaml.example` to `config.yaml` (picked up from the working directory) or pass `--config path/to/file.yaml`. YAML keys are the variable names in lowercase without the `VOF_` prefix, and environment variables win over the file. Unknown `VOF_*` variables and unknown YAML keys are rejected at startup to catch typos. Keep `VOF_API_TOKEN` in the environment or `.env`, not in the YAML file.

| Variable | Default | Description |
|---|---|---|
| `VOF_API_TOKEN` | *(none)* | Token for the API and dashboard. Required for a real device; without it the service runs in demo mode |
| `VOF_DEMO_MODE` | `true` | With no token, run a mock adapter without authentication. `false` (or `--no-demo`) makes a missing token a startup error |
| `VOF_HOST` | `127.0.0.1` | Bind address. Localhost by default |
| `VOF_PORT` | `8000` | HTTP port |
| `VOF_ADAPTER` | `mock` | `mock`, `mock-bp`, `mock-bp-backlog`, `mock-spo2`, `mock-temp`, `mock-weight` (simulated); `miband10`, `bp`, `spo2`, `temp`, `weight`, or a fully qualified class path (`package.module.ClassName`) (real devices) |
| `VOF_DEVICE_NAME` | *(none)* | Optional BLE name filter for device discovery: any part of the advertised name, ignoring case (e.g. `Smart Band 10`) |
| `VOF_DEVICE_USER_ID` | *(none)* | Multi-user BP cuff or scale: the device user (0–254) whose readings are recorded. Other users' readings are rejected, and so is every reading from a multi-user device while this is unset (ADR-0004). Single-user devices ignore it |
| `VOF_MOCK_INTERVAL` | `1.0` | Seconds between readings from any `mock-*` adapter. The simulated heart rhythm is picked on the dashboard |
| `VOF_TIMEZONE` | `local` | Zone of a device timestamp that carries none (cuff, thermometer, scale): `local` (the host's zone) or an IANA name such as `America/Phoenix` |
| `VOF_HR_MIN` / `VOF_HR_MAX` | `20` / `250` | Heart-rate plausibility range (bpm) |
| `VOF_BP_SYSTOLIC_MIN` / `VOF_BP_SYSTOLIC_MAX` | `50` / `250` | Systolic plausibility range (mmHg) |
| `VOF_BP_DIASTOLIC_MIN` / `VOF_BP_DIASTOLIC_MAX` | `30` / `150` | Diastolic plausibility range (mmHg) |
| `VOF_SPO2_MIN` / `VOF_SPO2_MAX` | `70` / `100` | SpO2 plausibility range (%) |
| `VOF_TEMP_MIN` / `VOF_TEMP_MAX` | `10` / `47` | Body-temperature plausibility range (°C) |
| `VOF_WEIGHT_MIN` / `VOF_WEIGHT_MAX` | `2` / `650` | Body-weight plausibility range (kg) |
| `VOF_SEARCH_TIMEZONE` | `UTC` | Zone of a FHIR `date` search value without a UTC offset (`date=2026-10-07` is that day in this zone): `UTC`, `local` (the host's zone), or an IANA name such as `America/Phoenix` |
| `VOF_PATIENT_ID` | `local-patient` | ID of the local Patient resource |
| `VOF_STORE_MAX` | `10000` | Maximum Observations kept in memory |

## Development

```bash
uv run pytest -n auto          # fast suite, in parallel (no hardware required)
uv run pytest -m hardware      # tests that need a real device (serially)
uv run ruff check .            # lint
uv run ruff format .           # format
uv run mypy src                # type check
```

- **CI** (GitHub Actions) runs lint, a formatting check (`ruff format --check`), type checks, and the fast test suite on every pull request, and in a separate job validates the [example resources](docs/conformance.md) against US Core with the HL7 FHIR validator. A third job builds the [container image](docs/docker.md) and checks it serves the dashboard and the FHIR API, and a fourth builds the [Linux packages](docs/linux-packages.md) and installs and runs each in a clean container.
- **Architecture is enforced by tests**, not just documentation (for example, adapters may not import FHIR code).
- **`CHANGELOG.md`** records significant changes: implemented specs, public API changes, config changes, and steering updates.

See [docs/architecture.md](docs/architecture.md) for how the pipeline works, the extension points, and the project structure.

## Documentation

- [docs/architecture.md](docs/architecture.md) — how it works, extension points, and project structure
- [docs/linux-packages.md](docs/linux-packages.md) — install the `.deb`, `.rpm`, AppImage or tarball, and build them yourself
- [docs/docker.md](docs/docker.md) — run the container image on Linux, with simulated data or a real device
- [docs/fhir-api.md](docs/fhir-api.md) — read-only FHIR API reference and example Observation
- [docs/conformance.md](docs/conformance.md) — US Core conformance check in CI, pinned validator versions, and example resources
- [docs/device-compatibility.md](docs/device-compatibility.md) — supported devices and standard-channel limitations
- [docs/roadmap.md](docs/roadmap.md) — planned vital signs, adapters, and integrations
- [docs/standards-and-related-work.md](docs/standards-and-related-work.md) — standards used and related projects
- [docs/](docs/) — decision records (ADRs), briefs, and protocol source citations
- [`.kiro/steering/`](.kiro/steering/) — requirements ([`product.md`](.kiro/steering/product.md)) and the project's conventions

## Security & privacy

- The API and dashboard require a bearer token. The one exception is demo mode (no token set), which serves only simulated data; a real device never runs without a token. The service binds to `127.0.0.1` by default; in demo mode on another address, anyone who can reach it can open the dashboard and change the simulated scenario.
- Observations are kept **in memory only** and are lost on restart.
- The Bluetooth Heart Rate Service is **unauthenticated**: while broadcast is enabled, any nearby device can read the heart-rate stream. Disable broadcast when not in use.
- Blood-pressure cuffs, thermometers, pulse oximeters and scales that follow their Bluetooth profiles encrypt their readings, but the profiles allow **unauthenticated pairing**, so someone nearby while a device pairs could read them, and not every device follows its profile. See [Bluetooth link security](docs/device-compatibility.md#bluetooth-link-security).
- The service is not designed for exposure to untrusted networks and is not HIPAA-compliant. Don't use it with real patient data in production settings.

## Academic context

This project started as a team project for **BMI 540** in the Biomedical Informatics and Data Science program at Arizona State University. A preprint is in preparation ([#46](https://github.com/soroushdty/vitals-on-fhir/issues/46)).

**Team:** `Soroush Dianaty, MD`, `Nusrat Ashrafi, MS`, `Isha Uttham, BS`
**Instructor:** `Shetty Sheetal, PhD`

## Contributing

Contributions are welcome. Please open an issue before starting significant work, and add a `CHANGELOG.md` entry for any change to public APIs, configuration, or architecture. By contributing, you agree that your contributions are licensed under AGPL-3.0. Include attribution and license information for any third-party code.

## Acknowledgments

Some architectural patterns and test utilities are adapted from [EviTrace](https://github.com/soroushdty/EviTrace) (GPL-3.0) by the same author. See [`NOTICE`](NOTICE).

## License

Licensed under the [GNU Affero General Public License v3.0](LICENSE). If you modify `vitals-on-fhir` and make it available to users over a network, you must offer them the corresponding source code.

HL7® and FHIR® are registered trademarks of Health Level Seven International. This project is not affiliated with or endorsed by HL7. Device names are used only to describe compatibility and do not imply endorsement.
