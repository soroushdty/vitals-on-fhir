# SPDX-License-Identifier: AGPL-3.0-or-later
"""Composition root — the only module that may import from all packages.

``main()`` is the CLI entry point registered as ``vitals-on-fhir`` in
``pyproject.toml``.  It is the single place in the codebase where concrete
classes from every package are named and wired together, and the only place
``asyncio.run()`` is called (``tech.md``, FR-ORCH).

Responsibilities (design §11):

1. Load :class:`~vitals_on_fhir.config.Settings` once.  Configuration is never
   logged — it may carry ``VOF_API_TOKEN`` (NFR-5, ``security-privacy.md``).
2. Parse ``--adapter`` (defaulting to the configured value) and resolve it to a
   concrete :class:`~vitals_on_fhir.adapters.DeviceAdapter`: the short names
   ``mock``, ``mock-bp``, ``mock-bp-backlog``, ``mock-spo2``, ``mock-temp``,
   ``mock-weight``, ``miband10``, ``bp``, ``spo2``, ``temp``, and ``weight`` map
   to the built-in adapters, and any other value is treated as a fully
   qualified ``package.module.ClassName`` imported via :mod:`importlib` (FR-13).
3. Build the startup ``Patient`` and ``Device`` resources and derive their
   ``Patient/<id>`` / ``Device/<id>`` reference strings.
4. Assemble the :class:`~vitals_on_fhir.validation.ValidatorChain` from the
   configured plausibility bounds.
5. Construct the in-memory store and the dashboard broadcaster, wire the
   :class:`~vitals_on_fhir.pipeline.Orchestrator` with both as sinks and the
   broadcaster's ``on_state_change`` as the state relay.
6. Build the FastAPI app via :func:`~vitals_on_fhir.api.create_app`, injecting
   the store, the authenticator, the broadcaster, and the startup resources.
   The authenticator is a :class:`~vitals_on_fhir.api.StaticTokenAuthenticator`
   when ``VOF_API_TOKEN`` is set; without one, demo mode (on by default) runs a
   mock adapter with an :class:`~vitals_on_fhir.api.AnonymousAuthenticator`,
   and a real device refuses to start.
7. Run the uvicorn server and the orchestrator concurrently inside a single
   ``asyncio.run`` (FR-7, FR-ORCH).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import importlib
import logging
from collections.abc import Awaitable, Callable, Mapping
from datetime import tzinfo
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO, cast

import uvicorn

from vitals_on_fhir import dashboard as _dashboard
from vitals_on_fhir.adapters import (
    BloodPressureBleAdapter,
    BloodPressureEmissionMode,
    DeviceAdapter,
    HealthThermometerBleAdapter,
    HeartRateScenario,
    HeartRateScenarioControl,
    MiBand10Adapter,
    MockAdapter,
    MockBloodPressureAdapter,
    MockOximeterAdapter,
    MockThermometerAdapter,
    MockWeightAdapter,
    PulseOximeterBleAdapter,
    StateCallback,
    WeightScaleBleAdapter,
)
from vitals_on_fhir.api import (
    AnonymousAuthenticator,
    Authenticator,
    StaticTokenAuthenticator,
    create_app,
)
from vitals_on_fhir.api.app import BroadcasterLike
from vitals_on_fhir.config import DEFAULT_CONFIG_PATH, Settings, resolve_timezone
from vitals_on_fhir.dashboard import DashboardBroadcaster
from vitals_on_fhir.fhir import build_device, build_patient, default_mapper_registry
from vitals_on_fhir.pipeline import ObservationSink, Orchestrator, ReadingCounts
from vitals_on_fhir.settings_editor import (
    DEVICE_FIELDS,
    MOCK_ADAPTERS,
    SettingsChangeError,
    SettingsRefusedError,
    check_changes,
    field_sources,
    is_loopback,
    is_writable,
    save_changes,
)
from vitals_on_fhir.settings_editor import describe as describe_settings
from vitals_on_fhir.store import InMemoryObservationStore
from vitals_on_fhir.validation import (
    ComponentRangeValidator,
    DeviceStatusValidator,
    DeviceUserValidator,
    DuplicateValidator,
    PlausibleRangeValidator,
    SensorContactValidator,
    ValidatorChain,
)
from vitals_on_fhir.vitals import (
    BloodPressure,
    BodyTemperature,
    BodyWeight,
    HeartRate,
    OxygenSaturation,
)

if TYPE_CHECKING:
    from fhir.resources.R4B.device import Device

logger = logging.getLogger(__name__)

#: Filesystem path to the dashboard static assets, resolved relative to the
#: ``dashboard`` package.  ``cli.py`` is permitted to import from every package,
#: so importing the module here to locate its assets is allowed.
_STATIC_DIR = Path(_dashboard.__file__).parent / "static"

#: Adapter short names that produce simulated data, the only ones demo mode runs.
_MOCK_ADAPTERS = MOCK_ADAPTERS


def _resolve_config_path(argv: list[str] | None = None) -> Path:
    """Resolve the ``config.yaml`` path from ``--config``, validating explicit-missing.

    ``--config`` must be known before :class:`Settings` is built because it
    selects which file the YAML tier reads.  A small ``parse_known_args`` pass
    reads it ahead of the full argument parse (design §4, Architecture).

    Args:
        argv: Argument vector to parse (defaults to ``sys.argv[1:]``).

    Returns:
        The resolved :class:`~pathlib.Path`.  With no ``--config`` this is the
        default ``config.yaml`` at the working directory (repo root); a missing
        *default* file stays a silent no-op (FR-CFG-1).

    Raises:
        FileNotFoundError: If ``--config PATH`` is given explicitly and ``PATH``
            does not exist — fail loud, naming the path, distinct from the
            absent-default no-op (FR-CFG-6, design §4).
    """
    pre_parser = argparse.ArgumentParser(add_help=False)
    pre_parser.add_argument("--config", default=None)
    known, _ = pre_parser.parse_known_args(argv)

    if known.config is None:
        return DEFAULT_CONFIG_PATH

    explicit = Path(known.config)
    if not explicit.exists():
        raise FileNotFoundError(f"Config file not found: {explicit}")
    return explicit


def _resolve_adapter(
    adapter_spec: str,
    settings: Settings,
    tz: tzinfo | None = None,
    on_state_change: StateCallback | None = None,
    on_restart: Callable[[], Awaitable[None]] | None = None,
) -> DeviceAdapter:
    """Resolve *adapter_spec* to an instantiated :class:`DeviceAdapter`.

    The short names ``mock``, ``mock-bp``, ``mock-bp-backlog``, ``mock-spo2``,
    ``mock-temp``, ``mock-weight``, ``miband10``, ``bp``, ``spo2``, ``temp``, and ``weight`` map
    to the shipped built-in adapters.  Any other value is
    treated as a fully qualified ``package.module.ClassName`` and imported
    dynamically, so third-party adapters are selectable without modifying the
    repository (FR-13).

    Args:
        adapter_spec: Either a short name (``mock``/``miband10``) or a fully
            qualified class path.
        settings: The loaded application settings (passed through to adapters
            that accept configuration).
        tz: The resolved timezone in which to interpret a device's zoneless
            timestamp, forwarded to the three timestamp-decoding BLE adapters
            (``bp``, ``temp``, ``weight``).  ``None`` preserves host-local
            behavior (FR-CFG-4, design §4).
        on_state_change: Coroutine the ``mock`` adapter and the built-in BLE
            adapters call on every connection-state change (including a dropout
            and the automatic reconnect), so the dashboard can show it.
        on_restart: Coroutine the ``mock`` adapter calls when a scenario is
            started from the dashboard, to clear what the previous run left behind.

    Returns:
        An instantiated ``DeviceAdapter``.

    Raises:
        ValueError: If a fully qualified spec is malformed.
        RuntimeError: If the target module or class cannot be imported, or the
            resolved class is not a ``DeviceAdapter`` subclass.
    """
    if adapter_spec == "mock":
        return MockAdapter(
            scenario=HeartRateScenario.NORMAL_SINUS_RHYTHM,
            interval=settings.mock_interval,
            on_state_change=on_state_change,
            on_restart=on_restart,
        )
    if adapter_spec == "mock-bp":
        return MockBloodPressureAdapter(interval=settings.mock_interval)
    if adapter_spec == "mock-bp-backlog":
        return MockBloodPressureAdapter(
            BloodPressureEmissionMode.BACKLOG, interval=settings.mock_interval
        )
    if adapter_spec == "miband10":
        return MiBand10Adapter(device_name=settings.device_name, on_state_change=on_state_change)
    if adapter_spec == "bp":
        return BloodPressureBleAdapter(
            device_name=settings.device_name,
            tz=tz,
            on_state_change=on_state_change,
            device_user_id=settings.device_user_id,
        )
    if adapter_spec == "spo2":
        return PulseOximeterBleAdapter(
            device_name=settings.device_name, on_state_change=on_state_change
        )
    if adapter_spec == "mock-spo2":
        return MockOximeterAdapter(interval=settings.mock_interval)
    if adapter_spec == "temp":
        return HealthThermometerBleAdapter(
            device_name=settings.device_name, tz=tz, on_state_change=on_state_change
        )
    if adapter_spec == "mock-temp":
        return MockThermometerAdapter(interval=settings.mock_interval)
    if adapter_spec == "weight":
        return WeightScaleBleAdapter(
            device_name=settings.device_name,
            tz=tz,
            on_state_change=on_state_change,
            device_user_id=settings.device_user_id,
        )
    if adapter_spec == "mock-weight":
        return MockWeightAdapter(interval=settings.mock_interval)

    if "." not in adapter_spec:
        raise ValueError(
            f"Unknown adapter '{adapter_spec}'. Use 'mock', 'mock-bp', 'mock-bp-backlog', "
            "'mock-spo2', 'mock-temp', 'mock-weight', 'miband10', 'bp', 'spo2', 'temp', 'weight', "
            "or a fully qualified 'package.module.ClassName'."
        )

    module_path, _, class_name = adapter_spec.rpartition(".")
    try:
        module = importlib.import_module(module_path)
    except ImportError as exc:
        raise RuntimeError(f"Could not import adapter module '{module_path}'.") from exc

    try:
        adapter_class = getattr(module, class_name)
    except AttributeError as exc:
        raise RuntimeError(f"Adapter module '{module_path}' has no class '{class_name}'.") from exc

    if not (isinstance(adapter_class, type) and issubclass(adapter_class, DeviceAdapter)):
        raise RuntimeError(f"Adapter '{adapter_spec}' is not a DeviceAdapter subclass.")

    return adapter_class()


def _build_authenticator(
    settings: Settings, adapter_spec: str, *, demo_mode: bool
) -> Authenticator:
    """Choose how API and dashboard requests are authenticated.

    A configured ``VOF_API_TOKEN`` is always used.  Without one, demo mode lets
    a mock adapter run with authentication off, since its data is simulated;
    a real device without a token is refused rather than quietly replaced by
    the mock, so nobody mistakes simulated readings for real ones.

    Args:
        settings: The loaded application settings.
        adapter_spec: The adapter short name or fully qualified class path.
        demo_mode: The resolved demo-mode switch (``--demo``/``--no-demo`` or
            ``settings.demo_mode``).

    Returns:
        A :class:`StaticTokenAuthenticator` for the configured token, or an
        :class:`AnonymousAuthenticator` in demo mode.

    Raises:
        ValueError: If there is no token and either demo mode is off or the
            adapter is not a mock.  The message names the fix, never a token.
    """
    if settings.api_token is not None:
        return StaticTokenAuthenticator(settings.api_token)
    if not demo_mode:
        raise ValueError(
            "VOF_API_TOKEN is not set and demo mode is off. Set VOF_API_TOKEN, "
            "or turn demo mode on (--demo) to run the mock adapter without a token."
        )
    if adapter_spec not in _MOCK_ADAPTERS:
        raise ValueError(
            f"Adapter '{adapter_spec}' reads a real device and requires VOF_API_TOKEN. "
            "Set VOF_API_TOKEN, or use a mock adapter to run in demo mode."
        )
    return AnonymousAuthenticator()


def _warn_demo_mode(host: str) -> None:
    """Say at startup that demo mode has authentication switched off.

    Adds a second warning when *host* is not a loopback address, because then
    anyone who can reach it can open the dashboard and change the scenario.
    """
    logger.warning(
        "Demo mode: VOF_API_TOKEN is not set, so the API and dashboard need no "
        "token and only simulated data is served. Set VOF_API_TOKEN to use a real device."
    )
    if not is_loopback(host):
        logger.warning(
            "Demo mode is listening on %s: anyone who can reach this address can "
            "view the dashboard and change the simulated scenario.",
            host,
        )


def _restart_hook(
    store: InMemoryObservationStore,
    broadcaster: DashboardBroadcaster,
    counts: ReadingCounts | None = None,
) -> Callable[[], Awaitable[None]]:
    """Return the coroutine that wipes a finished simulated run.

    Empties the Observation store (so the FHIR API shows only the new run),
    tells every open dashboard to clear its chart and readings, and sets the
    reading counts back to zero.
    """

    async def restart() -> None:
        await store.clear()
        await broadcaster.reset()
        if counts is not None:
            await counts.clear()

    return restart


def _validator_chain(
    settings: Settings, duplicates: DuplicateValidator | None = None
) -> ValidatorChain:
    """Assemble the validator chain from the configured plausible ranges.

    Args:
        settings: The settings whose ranges the chain enforces.
        duplicates: The duplicate check to use. Passing the running chain's
            keeps what it has seen when ranges change (ADR-0008); a new one
            is made otherwise.
    """
    bp_overrides: dict[tuple[type, str], tuple[float, float]] = {
        (BloodPressure, "systolic"): (settings.bp_systolic_min, settings.bp_systolic_max),
        (BloodPressure, "diastolic"): (settings.bp_diastolic_min, settings.bp_diastolic_max),
    }
    scalar_overrides: dict[type, tuple[float, float]] = {
        HeartRate: (settings.hr_min, settings.hr_max),
        OxygenSaturation: (settings.spo2_min, settings.spo2_max),
        BodyTemperature: (settings.temp_min, settings.temp_max),
        BodyWeight: (settings.weight_min, settings.weight_max),
    }
    return ValidatorChain(
        [
            PlausibleRangeValidator(overrides=scalar_overrides),
            SensorContactValidator(),
            DeviceStatusValidator(),
            DeviceUserValidator(),
            ComponentRangeValidator(bp_overrides),
            duplicates if duplicates is not None else DuplicateValidator(),
        ]
    )


def _build_orchestrator(
    adapter: DeviceAdapter,
    settings: Settings,
    *,
    patient_ref: str,
    device_ref: str,
    sinks: list[ObservationSink],
    state_relay: StateCallback,
    counts: ReadingCounts | None = None,
    duplicates: DuplicateValidator | None = None,
) -> Orchestrator:
    """Assemble the validator chain and construct the orchestrator.

    Args:
        adapter: The resolved device adapter.
        settings: The loaded application settings.
        patient_ref: The ``Patient/<id>`` reference for produced Observations.
        device_ref: The ``Device/<id>`` reference for produced Observations.
        sinks: The ordered list of observation sinks (store + broadcaster).
        state_relay: The coroutine invoked on connection-state changes.
        counts: Where the outcome of every reading is counted (#80).
        duplicates: The duplicate check to use (see :func:`_validator_chain`).

    Returns:
        A wired :class:`~vitals_on_fhir.pipeline.Orchestrator`.
    """
    return Orchestrator(
        adapter,
        _validator_chain(settings, duplicates),
        default_mapper_registry(),
        sinks,
        patient_ref=patient_ref,
        device_ref=device_ref,
        state_relay=state_relay,
        counts=counts,
    )


class _Runtime:
    """The running device pipeline, which the Settings page can change (ADR-0008).

    Holds the adapter, the orchestrator and its acquisition task, and the
    settings in effect. :meth:`apply` checks changes, saves them to
    ``config.yaml`` and applies them while the server keeps serving: a device
    change stops the adapter and starts the new one, a range change swaps the
    validator chain, and the search time zone applies to the next search.
    Satisfies ``api.settings_control.SettingsControl`` structurally.
    """

    def __init__(
        self,
        settings: Settings,
        adapter_spec: str,
        authenticator: Authenticator,
        *,
        store: InMemoryObservationStore,
        broadcaster: DashboardBroadcaster,
        counts: ReadingCounts,
        patient_ref: str,
        config_path: Path,
        cli_fields: Mapping[str, str],
    ) -> None:
        # The settings in effect: the command line's adapter replaces the
        # configured one, as it does at startup.
        self.settings = settings.model_copy(update={"adapter": adapter_spec})
        self._authenticator = authenticator
        self._store = store
        self._broadcaster = broadcaster
        self._counts = counts
        self._patient_ref = patient_ref
        self._config_path = config_path
        self._cli_fields = dict(cli_fields)
        self._duplicates = DuplicateValidator()
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._earlier_devices: dict[str, Device] = {}
        self.search_timezone = resolve_timezone(self.settings.search_timezone)
        self.adapter = self._build_adapter(self.settings)
        self._orchestrator = self._new_orchestrator()

    # --- what the API reads ---------------------------------------------------

    def device(self) -> Device:
        """Return the connected device's Device, rebuilt so late details appear."""
        return build_device(self.adapter.device_info)

    def earlier_devices(self) -> Mapping[str, Device]:
        """Return the Devices of adapters replaced while running, by id."""
        return self._earlier_devices

    def scenario_control(self) -> HeartRateScenarioControl | None:
        """Return the scenario switch while the simulated heart rate runs."""
        if isinstance(self.adapter, MockAdapter):
            return HeartRateScenarioControl(self.adapter)
        return None

    def describe(self) -> dict[str, Any]:
        """Return every shown setting and where it comes from, never the token."""
        return describe_settings(
            self.settings,
            field_sources(self._config_path, cli_fields=self._cli_fields),
            config_path=self._config_path,
            writable=is_writable(self._config_path),
            save_blocked=self._save_blocked(),
        )

    # --- changing settings ----------------------------------------------------

    def _save_blocked(self) -> str | None:
        """Say why saving is refused whatever the file, or ``None`` (ADR-0008 decision 9)."""
        if not self._authenticator.requires_credentials and not is_loopback(self.settings.host):
            return (
                f"Demo mode has no access token and is listening on {self.settings.host}, "
                "beyond this computer, so settings cannot be changed from a browser."
            )
        return None

    async def apply(self, changes: dict[str, Any]) -> dict[str, Any]:
        """Check *changes*, save them to ``config.yaml``, apply them, then :meth:`describe`.

        Nothing is saved or applied unless every change is valid and the file
        can be written.

        Raises:
            SettingsChangeError: Naming each refused field.
            SettingsRefusedError: When nothing can be saved at all.
        """
        async with self._lock:
            blocked = self._save_blocked()
            if blocked is not None:
                raise SettingsRefusedError(blocked, status=403)
            if not is_writable(self._config_path):
                raise SettingsRefusedError(
                    f"{self._config_path.resolve()} cannot be written by the service, "
                    "so changes cannot be saved from this page."
                )
            sources = field_sources(self._config_path, cli_fields=self._cli_fields)
            updated = check_changes(self.settings, changes, sources)
            changed = {
                name: getattr(updated, name)
                for name in changes
                if getattr(updated, name) != getattr(self.settings, name)
            }
            if not changed:
                return self.describe()

            # Build the new adapter before saving, so one that cannot be built
            # (a third-party class path) leaves the file as it was.
            adapter = None
            if any(name in DEVICE_FIELDS for name in changed):
                try:
                    adapter = self._build_adapter(updated)
                except (ValueError, RuntimeError) as exc:
                    raise SettingsChangeError({"adapter": str(exc)}) from None
            try:
                save_changes(self._config_path, changed)
            except OSError as exc:
                raise SettingsRefusedError(
                    f"Could not write {self._config_path.resolve()}: {exc.strerror or exc}."
                ) from None

            # Names only: values are never logged (NFR-5).
            logger.info("Settings changed from the dashboard: %s", ", ".join(sorted(changed)))
            self.settings = updated
            self.search_timezone = resolve_timezone(updated.search_timezone)
            if adapter is not None:
                await self._replace_adapter(adapter)
            else:
                self._orchestrator.replace_validator_chain(
                    _validator_chain(updated, self._duplicates)
                )
            return self.describe()

    # --- the acquisition task -------------------------------------------------

    def _build_adapter(self, settings: Settings) -> DeviceAdapter:
        """Resolve the adapter *settings* name, wired to the dashboard."""
        return _resolve_adapter(
            settings.adapter,
            settings,
            resolve_timezone(settings.timezone),
            self._broadcaster.on_state_change,
            _restart_hook(self._store, self._broadcaster, self._counts),
        )

    def _new_orchestrator(self) -> Orchestrator:
        """Wire the current adapter through the validators to the store and dashboard."""
        sinks: list[ObservationSink] = [self._store, self._broadcaster]
        return _build_orchestrator(
            self.adapter,
            self.settings,
            patient_ref=self._patient_ref,
            device_ref=f"Device/{self.device().id}",
            sinks=sinks,
            state_relay=self._broadcaster.on_state_change,
            counts=self._counts,
            duplicates=self._duplicates,
        )

    async def _replace_adapter(self, adapter: DeviceAdapter) -> None:
        """Stop the current adapter and start acquiring from *adapter*.

        The old Device stays readable, so the Observations already stored that
        reference it still resolve.
        """
        old = self.device()
        await self._stop()
        self._earlier_devices[str(old.id)] = old
        self.adapter = adapter
        self._orchestrator = self._new_orchestrator()
        self._start()

    def _start(self) -> None:
        self._task = asyncio.create_task(_acquire(self._orchestrator))

    async def _stop(self) -> None:
        """Cancel the acquisition task and disconnect the adapter."""
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        try:
            await self.adapter.disconnect()
        except Exception as exc:
            logger.warning("Disconnecting the previous adapter failed (%s).", type(exc).__name__)

    async def run(self) -> None:
        """Acquire until cancelled; the adapter may be replaced meanwhile."""
        self._start()
        try:
            await asyncio.Event().wait()
        finally:
            await self._stop()


async def _acquire(orchestrator: Orchestrator) -> None:
    """Run the acquisition pipeline, logging failures at the boundary."""
    try:
        await orchestrator.run()
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("Acquisition pipeline stopped due to an error.")


async def _run(
    settings: Settings,
    adapter_spec: str,
    authenticator: Authenticator,
    *,
    config_path: Path = DEFAULT_CONFIG_PATH,
    cli_fields: Mapping[str, str] | None = None,
) -> None:
    """Wire every component and run serving + acquisition concurrently.

    Builds the store, broadcaster, startup Patient, the :class:`_Runtime`
    (adapter and orchestrator) and the FastAPI app, then runs the uvicorn
    server and acquisition together in the current event loop. Adapter and
    orchestrator errors are caught and logged at the boundary so a failure in
    acquisition does not silently crash serving (``tech.md`` error-handling
    rule); the measurement value and the token never appear in any log message.

    Args:
        settings: The loaded application settings.
        adapter_spec: The adapter short name or fully qualified class path.
        authenticator: The authenticator from :func:`_build_authenticator`.
        config_path: The ``config.yaml`` the settings were read from, which the
            Settings page writes (ADR-0008).
        cli_fields: Settings given on the command line, mapped to the
            argument, which the Settings page shows as locked.
    """
    broadcaster = DashboardBroadcaster()
    store = InMemoryObservationStore(settings.store_max)
    # How many readings were kept, rejected and failed (#80): pushed to the
    # dashboard on every change and served at GET /reading-counts.
    counts = ReadingCounts(on_change=broadcaster.on_counts)
    patient = build_patient(settings.patient_id)
    # Adapters report every connection-state change (a dropout, the automatic
    # reconnect) through ``on_state_change`` so the dashboard can show it; the
    # mock also clears the previous run through ``on_restart``. The timezone
    # setting reaches the three timestamp-decoding BLE adapters (FR-CFG-4).
    runtime = _Runtime(
        settings,
        adapter_spec,
        authenticator,
        store=store,
        broadcaster=broadcaster,
        counts=counts,
        patient_ref=f"Patient/{patient.id}",
        config_path=config_path,
        cli_fields=cli_fields or {},
    )

    app = create_app(
        store=store,
        authenticator=authenticator,
        # ``api`` cannot import ``dashboard`` (dependency-direction rules), so it
        # declares a wider ``BroadcasterLike`` (register/unregister take ``object``).
        # ``DashboardBroadcaster`` narrows those parameters to ``WebSocketLike``;
        # the composition root bridges the two structurally-compatible protocols.
        broadcaster=cast(BroadcasterLike, broadcaster),
        patient=patient,
        # Rebuilt per request: a BLE adapter learns its device's address only
        # once a device is matched, after startup, and the Settings page can
        # replace the adapter.
        device=runtime.device,
        earlier_devices=runtime.earlier_devices,
        static_dir=_STATIC_DIR,
        reading_counts=counts.snapshot,
        # Only the simulated heart-rate device has scenarios to switch between.
        scenario_control=runtime.scenario_control,
        search_timezone=lambda: runtime.search_timezone,
        settings=runtime,
    )

    server = uvicorn.Server(
        uvicorn.Config(app, host=settings.host, port=settings.port, log_level="info")
    )

    logger.info("Starting vitals-on-fhir on %s:%d", settings.host, settings.port)
    if not authenticator.requires_credentials:
        _warn_demo_mode(settings.host)

    await asyncio.gather(server.serve(), runtime.run())


class _ConsoleHandler(logging.StreamHandler[TextIO]):
    """The stderr handler :func:`_configure_logging` installs; its own type, so it is added once."""


def _configure_logging() -> None:
    """Send this package's ``INFO`` and higher log records to stderr.

    Without a handler, Python drops ``INFO`` records, so connection events and
    validation rejections never reach the terminal. Only the package logger is
    configured; third-party libraries keep their defaults. Calling this again
    adds no second handler.
    """
    package_logger = logging.getLogger("vitals_on_fhir")
    package_logger.setLevel(logging.INFO)
    if not any(isinstance(h, _ConsoleHandler) for h in package_logger.handlers):
        handler = _ConsoleHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        package_logger.addHandler(handler)


def main() -> None:
    """Start the vitals-on-fhir service.

    Loads :class:`~vitals_on_fhir.config.Settings` from the environment, parses
    ``--adapter`` and ``--demo`` (defaulting to the configured values), chooses
    the authenticator (exiting with a usage error when a token is required but
    missing), and hands off to
    :func:`_run` inside a single ``asyncio.run`` — the only ``asyncio.run``
    call in the codebase.  Configuration values (including ``VOF_API_TOKEN``)
    are never logged (NFR-5).
    """
    _configure_logging()

    # The arguments are parsed before Settings is built, so ``--help`` works
    # whatever the config file contains. ``--adapter`` and ``--demo`` default to
    # None and take the configured value below when not given (FR-CFG-2).
    parser = argparse.ArgumentParser(prog="vitals-on-fhir")
    parser.add_argument(
        "--config",
        default=None,
        help=(
            "Path to the config.yaml file (default: config.yaml in the working "
            "directory). An explicit path that does not exist fails at startup."
        ),
    )
    parser.add_argument(
        "--adapter",
        default=None,
        help=(
            "Device adapter: 'mock', 'mock-bp', 'mock-bp-backlog', 'mock-spo2', "
            "'mock-temp', 'mock-weight', 'miband10', 'bp', 'spo2', 'temp', 'weight', or a "
            "fully qualified 'package.module.ClassName' (default: the configured "
            "adapter, 'mock' unless set)."
        ),
    )
    parser.add_argument(
        "--demo",
        action=argparse.BooleanOptionalAction,
        default=None,
        help=(
            "With no VOF_API_TOKEN, run a mock adapter without authentication "
            "(default: on). --no-demo makes a missing token a startup error."
        ),
    )
    args = parser.parse_args()

    # ``--config`` selects which file the YAML tier reads. An explicit missing
    # path fails loud here; any Settings() construction error (unknown key,
    # malformed or non-mapping YAML, a directory, invalid timezone) propagates
    # unmodified and aborts startup (design Error Handling).
    config_path = _resolve_config_path()

    # Fields are sourced from CLI init, the environment (VOF_ prefix), and
    # config.yaml; see Settings for the precedence chain.
    settings = Settings(_yaml_path=config_path)
    adapter = args.adapter if args.adapter is not None else settings.adapter
    demo_mode = args.demo if args.demo is not None else settings.demo_mode

    try:
        authenticator = _build_authenticator(settings, adapter, demo_mode=demo_mode)
    except ValueError as exc:
        parser.error(str(exc))

    # Shown as locked on the Settings page: the command line wins over the file.
    settings = settings.model_copy(update={"demo_mode": demo_mode})
    cli_fields = {}
    if args.adapter is not None:
        cli_fields["adapter"] = "--adapter"
    if args.demo is not None:
        cli_fields["demo_mode"] = "--demo" if args.demo else "--no-demo"

    asyncio.run(
        _run(settings, adapter, authenticator, config_path=config_path, cli_fields=cli_fields)
    )
