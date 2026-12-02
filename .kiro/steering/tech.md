---
inclusion: always
---

# Tech — vitals-on-fhir

## Stack

| Layer | Choice | Rationale |
|-------|--------|-----------|
| Language | Python 3.12+ | Async-first, strong typing, rich BLE and FHIR ecosystem |
| Package manager | `uv` | Fast, reproducible, lock-file based |
| Project layout | `src/` layout | Prevents accidental imports of the source tree without install |
| Package name | `vitals_on_fhir` | |
| BLE | `bleak` | Cross-platform async BLE; imported **lazily** inside BLE adapter modules only |
| FHIR models | `fhir.resources` | R4B-compatible, targeting R4 4.0.1 semantics; use its models directly, never subclass or wrap them |
| Web framework | FastAPI | Async, dependency injection, automatic OpenAPI |
| Config | `pydantic-settings` | Type-safe env/`.env` loading with the `VOF_` prefix |
| Linter/formatter | `ruff` | Lint and format in one tool |
| Type checker | `mypy` (strict on `src/`) | Enforced on CI |
| Test framework | `pytest` + `Hypothesis` | Unit, integration, property-based |
| CI | GitHub Actions | Runs on every push and PR |

## Key library constraints

- **`bleak`**: import it only inside BLE adapter modules (i.e. `adapters/builtin/ble_heart_rate.py` and subclasses). Never at module level in `adapters/base.py`, `validation/`, `fhir/`, `pipeline/`, or tests that don't carry the `hardware` marker. This ensures mock mode, tests, and CI work without a Bluetooth stack.
- **`fhir.resources`**: use the library's own model classes for all FHIR resource construction. Do not subclass, wrap, or monkey-patch them. Do not serialize resources manually; use the library's `.model_dump_json()` / `.model_validate()`.
- **FastAPI**: routes are plain `async def` functions. Use FastAPI's `Depends()` for the store and authenticator — never reach for module-level singletons inside route handlers.

## Commands

```bash
# Sync dependencies
uv sync

# Run (mock adapter, no hardware needed)
uv run vitals-on-fhir --adapter mock

# Run (Xiaomi Smart Band 10)
uv run vitals-on-fhir --adapter miband10

# Run (third-party adapter by class path)
uv run vitals-on-fhir --adapter mypackage.adapters.MyStrapAdapter

# Fast test suite (no hardware, default), in parallel with pytest-xdist
uv run pytest -n auto

# One test on its own, serially (for debugging)
uv run pytest -n 0 tests/path/to/test_file.py

# Tests requiring a real device (serially: there is one device)
uv run pytest -m hardware

# Lint
uv run ruff check .

# Format
uv run ruff format .

# Type check
uv run mypy src
```

## Configuration

Config is loaded once in `cli.py` (the composition root) via `pydantic-settings` and passed explicitly to every component that needs it. No module-level global config object. No mutation of config after startup.

| Variable | Default | Description |
|----------|---------|-------------|
| `VOF_API_TOKEN` | *(none)* | Bearer token for all API requests and dashboard WebSocket. Required for a real device; without it the service runs in demo mode |
| `VOF_DEMO_MODE` | `true` | With no token, run a mock adapter without authentication (CLI `--demo` / `--no-demo`). `false` makes a missing token a startup error |
| `VOF_HOST` | `127.0.0.1` | Bind address |
| `VOF_PORT` | `8000` | HTTP port |
| `VOF_ADAPTER` | `mock` | `mock`, `mock-bp`, `mock-bp-backlog`, `mock-spo2`, `mock-temp`, `mock-weight`, `miband10`, `bp`, `spo2`, `temp`, `weight`, or `package.module.ClassName` |
| `VOF_DEVICE_NAME` | *(none)* | Optional BLE name filter: any part of the advertised name, ignoring case |
| `VOF_HR_MIN` | `20` | Heart-rate plausibility lower bound (bpm) |
| `VOF_HR_MAX` | `250` | Heart-rate plausibility upper bound (bpm) |
| `VOF_PATIENT_ID` | `local-patient` | ID of the local Patient resource |
| `VOF_STORE_MAX` | `10000` | Maximum Observations kept in memory |

Rules:
- Unknown `VOF_*` variables are rejected at startup (pydantic-settings `extra = "forbid"`).
- Provide a `.env.example` listing every variable with a comment; never commit a populated `.env`. An unedited copy of `.env.example` must give the built-in defaults (demo mode); `tests/test_config.py` checks both.
- `VOF_API_TOKEN` must never appear in logs at any level.

## Async conventions

- The entire acquisition-to-sink path is `async` (asyncio).
- Shared mutable state (the observation store) is protected with asyncio primitives (`asyncio.Lock` or similar).
- Store reads return snapshots (copies), never live references.
- Do not use `asyncio.run()` inside library code; only in `cli.py`.
- Do not mix sync and async I/O on the same event loop. BLE callbacks from `bleak` must be converted to coroutines via `loop.call_soon_threadsafe` or equivalent if they arrive on a different thread.

## Coding conventions

- **Type hints everywhere** — all function signatures, including internal helpers. `mypy --strict` must pass on `src/`.
- **Docstrings on public APIs** — every public class, method, and function exported from a package's `__init__.py` needs a docstring. Internal helpers need docstrings only when the intent isn't obvious from the name.
- **SPDX header on every source file**: `# SPDX-License-Identifier: AGPL-3.0-or-later`
- **Lazy optional imports**: `bleak` and any other hardware-only dependency must be imported lazily at the call site inside the relevant adapter method, guarded if necessary with a try/except `ImportError` that raises a clear `RuntimeError`.
- **Error handling**: raise specific exception types; never silence exceptions with a bare `except: pass`. Catch-and-log is acceptable at the pipeline orchestrator boundary.
- **Logging rules**:
  - Use `logging.getLogger(__name__)` in every module; never the root logger directly.
  - Measurement values (heart rate numbers) must not appear in log messages at `INFO` level or above.
  - Secrets (`VOF_API_TOKEN`) must never appear in any log message at any level.
  - Connection events, validation rejections (without values), and startup/shutdown are appropriate at `INFO`.
  - Parsed payloads and raw bytes are appropriate at `DEBUG`.
- **Immutability**: domain objects (`VitalSign` subclasses, `ValidationResult`, `DeviceInfo`) are frozen dataclasses. Do not add mutable fields.
- **No global mutable state** outside `cli.py`. Module-level constants are fine; module-level instances are not.

## CI expectations

Every push and pull request must pass:
1. `ruff check .` — zero lint errors
2. `ruff format --check .` — the code is formatted
3. `mypy src` — zero type errors (strict mode)
4. `pytest -n auto` (fast suite, no `hardware` marker, in parallel) — all tests pass
5. `conformance` (a separate job) — the HL7 FHIR validator reports no error for the
   resources in `docs/examples/`, which must match what
   `tools/make_conformance_examples.py` writes (`docs/conformance.md`)
6. `docker` (a separate job) — the container image builds, and
   `tools/docker_smoke_test.sh` finds it serving the dashboard and the FHIR API
   in demo mode, every dashboard file byte for byte as in the checkout,
   running as `nobody`, and stopping promptly (`docs/docker.md`)
7. `linux-packages` (a separate job) — `packaging/linux/build.sh` builds the
   `.deb`, `.rpm`, AppImage and tarball, and `packaging/linux/test.sh` installs
   and runs each in a clean container, again comparing every dashboard file
   with the checkout (`docs/linux-packages.md`)

Tests marked `hardware` are excluded from CI by default (they require physical devices). The `hardware` marker must be registered in `pytest.ini` or `pyproject.toml`.

Tests do not run the server; do not write tests that depend on a running process. The `docker` job's smoke test is the one place CI starts the service, and it is a script, not a test.

## Container image

`Dockerfile` builds a Linux image from `uv.lock` (`uv sync --locked --no-dev`); `.dockerignore` lets in only what the build needs, so `.env` and `config.yaml` never reach it. Keep these properties (`docs/docker.md` explains each):

- Run with `--network host`; the image never sets `VOF_HOST`, so the service binds loopback as it does outside a container.
- Run as `nobody` (65534): the host's D-Bus daemon refuses a UID with no account on the host.
- `tini` is PID 1, so `docker stop` ends the service at once.
- A real device needs only `/run/dbus` mounted and `apparmor=unconfined`; never `--privileged`.

## Linux packages

`packaging/linux/build.sh` bundles a relocatable CPython (python-build-standalone, via uv), the dependencies from `uv.lock` (hash-checked, wheels only, for `manylinux_2_28`) and the project, and packs it as `.deb` and `.rpm` (nfpm), AppImage and `.tar.gz`. Keep these properties (`docs/linux-packages.md` explains each):

- Every downloaded tool is pinned with its SHA-256 in `packaging/linux/tools.env`.
- The launcher calls `vitals_on_fhir.cli.main()` with `python -P -s`: no console script (they record an absolute interpreter path), no module from the working directory, no user site-packages.
- Nothing in `src/` knows it is packaged; the bundle needs no change to the code.

## Releases

`.github/workflows/release.yml` runs when a tag `vX.Y.Z` or `X.Y.Z` matching `pyproject.toml`'s version is pushed: it publishes the image to `ghcr.io` for `linux/amd64` and `linux/arm64`, builds and tests the Linux packages on x86_64 and aarch64 runners, and creates a GitHub Release with the packages and their `SHA256SUMS` (or adds them to one already made for the tag). Run by hand, it builds and tests everything and publishes nothing.
