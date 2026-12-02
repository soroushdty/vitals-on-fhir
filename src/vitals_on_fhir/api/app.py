# SPDX-License-Identifier: AGPL-3.0-or-later
"""FastAPI application factory.

``create_app`` is the single entry point for constructing the FastAPI
application instance.  It wires the read-only FHIR routes, the
``OperationOutcome`` exception handler, the dependency providers, the dashboard
static files, and the dashboard WebSocket endpoint together.  The composition
root (``cli.py``) calls this function, passing in the concrete instances it
built (store, authenticator, broadcaster, and the startup-built ``Patient`` /
``Device`` resources), and hands the resulting app to uvicorn.

There are no module-level singletons: every collaborator is injected as a
parameter and exposed to route handlers through ``app.dependency_overrides``.

Dependency-direction note (``structure.md``): ``api`` must NOT import
``dashboard``.  The broadcaster is therefore accepted *structurally* (see
:class:`BroadcasterLike`), and the dashboard static assets are located via a
path passed in by ``cli.py`` — this module never imports
``vitals_on_fhir.dashboard``.

Allowed imports: stdlib, ``fastapi``/``starlette``, ``store/``, ``fhir/``,
``vitals/``.  Must NOT import from ``adapters``, ``validation``, ``pipeline``,
``dashboard``, or ``cli``.
"""

from __future__ import annotations

import logging
import os
from datetime import UTC, tzinfo
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast, runtime_checkable

from fastapi import Depends, FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from starlette.responses import Response
from starlette.types import Scope

from vitals_on_fhir.api import mock_control, routes, settings_control
from vitals_on_fhir.api.auth import Authenticator
from vitals_on_fhir.store import ObservationStore

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from fhir.resources.R4B.device import Device
    from fhir.resources.R4B.patient import Patient
    from starlette.types import ExceptionHandler

logger = logging.getLogger(__name__)

#: WebSocket close code for a policy violation (RFC 6455 §7.4.1); used when the
#: dashboard handshake presents a missing or invalid token.
_WS_POLICY_VIOLATION = 1008


@runtime_checkable
class BroadcasterLike(Protocol):
    """Structural interface for the dashboard broadcaster.

    ``api`` must not import ``dashboard`` (dependency-direction rules), so the
    broadcaster is accepted structurally.  Any object exposing async
    ``register`` and ``unregister`` methods that take a WebSocket-like object
    satisfies this protocol — in production this is the
    ``DashboardBroadcaster`` instance built in ``cli.py``.
    """

    async def register(self, websocket: object) -> None:
        """Register an already-authenticated WebSocket connection."""
        ...

    async def unregister(self, websocket: object) -> None:
        """Drop a WebSocket connection from the active set."""
        ...


def create_app(
    *,
    store: ObservationStore,
    authenticator: Authenticator,
    broadcaster: BroadcasterLike,
    patient: Patient,
    device: Device | Callable[[], Device],
    static_dir: str | Path | None = None,
    scenario_control: (
        mock_control.ScenarioControl | Callable[[], mock_control.ScenarioControl | None] | None
    ) = None,
    search_timezone: tzinfo | None | Callable[[], tzinfo | None] = UTC,
    reading_counts: Callable[[], Mapping[str, object]] | None = None,
    settings: settings_control.SettingsControl | None = None,
    earlier_devices: Callable[[], Mapping[str, Device]] | None = None,
) -> FastAPI:
    """Construct and return the configured FastAPI application.

    All collaborators are injected by the composition root (``cli.py``); this
    factory holds no module-level singletons.  The concrete instances are
    exposed to the plain ``async def`` route handlers through
    ``app.dependency_overrides`` so the handlers depend only on the provider
    callables declared in :mod:`vitals_on_fhir.api.routes`.

    The returned app:

    - registers the read-only FHIR routes (``routes.router``);
    - installs the :class:`~vitals_on_fhir.api.routes.FhirHttpError` handler so
      auth (401) and not-found (404) errors render as ``OperationOutcome``
      served as ``application/fhir+json`` (FR-11, FR-12);
    - overrides the store / authenticator / patient / device providers with the
      injected instances (FR-11);
    - mounts the dashboard static assets at ``/`` when *static_dir* exists
      (FR-5); mounting is defensive — a missing directory is created so an
      empty dashboard does not crash startup (task 11.2 populates it);
    - registers the public ``/status`` endpoint, which tells the dashboard
      whether it needs a token (``false`` in demo mode);
    - registers the ``/ws`` dashboard WebSocket endpoint, validating the token
      from the ``?token=`` query parameter with the shared ``Authenticator``
      **before** ``accept()`` and closing unauthenticated sockets with code
      ``1008`` — the token is never logged (FR-12.2, NFR-5).  An authenticator
      that does not require credentials (demo mode) accepts every socket.

    Args:
        store: The observation store serving FHIR reads and receiving pushes.
        authenticator: The authenticator used for both HTTP bearer tokens and
            the WebSocket handshake token.
        broadcaster: The dashboard broadcaster; authenticated WebSocket
            connections are registered with it after ``accept()``.
        patient: The startup-built local ``Patient`` resource.
        device: The ``Device`` resource for the connected device, or a
            zero-argument callable returning it. A callable is called on every
            ``GET /fhir/Device/{id}``, so details the adapter learns after
            startup (such as the Bluetooth address of the matched device)
            appear without a restart.
        static_dir: Filesystem path to the dashboard static assets.  When
            ``None``, no static mount is added (useful for API-only tests).
        scenario_control: Mock-adapter scenario switch, or a callable returning
            the current one (``None`` while the adapter has none).  When given,
            the token-protected ``/mock/*`` endpoints are registered; otherwise
            they do not exist.
        search_timezone: The zone of a FHIR ``date`` search value without a
            UTC offset; ``None`` for the host's local zone.  A callable is
            called on every search, so the zone can change while running.
        reading_counts: Zero-argument callable returning the pipeline's reading
            counts (``ReadingCounts.snapshot``, passed as a plain callable so
            ``api`` never imports ``pipeline``). When given, the token-protected
            ``GET /reading-counts`` is registered.
        settings: The running service's settings (ADR-0008).  When given, the
            token-protected ``GET``/``PUT /settings`` are registered.
        earlier_devices: Callable returning the Devices of adapters replaced
            from the Settings page, by id, so the Observations already stored
            that reference them still resolve.

    Returns:
        A fully configured :class:`fastapi.FastAPI` instance ready for uvicorn.
    """
    app = FastAPI(title="vitals-on-fhir", docs_url=None, redoc_url=None)

    # Read-only FHIR routes and the OperationOutcome error handler.  Starlette
    # types handlers against the base ``Exception``, so the concrete-subtype
    # handler is cast to match the expected signature (runtime is unchanged).
    app.include_router(routes.router)
    app.add_exception_handler(
        routes.FhirHttpError,
        cast("ExceptionHandler", routes.fhir_error_handler),
    )

    # Inject the concrete collaborators.  Route handlers depend only on the
    # provider callables; the placeholders raise until overridden here, so a
    # missing wiring fails loudly rather than serving nothing.
    app.dependency_overrides[routes.get_store] = lambda: store
    app.dependency_overrides[routes.get_authenticator] = lambda: authenticator
    app.dependency_overrides[routes.get_patient_resource] = lambda: patient
    # A ZoneInfo is not callable, so ``callable`` tells a provider from a zone.
    app.dependency_overrides[routes.get_search_timezone] = (
        search_timezone if callable(search_timezone) else lambda: search_timezone
    )
    app.dependency_overrides[routes.get_device_resource] = (
        device if callable(device) else lambda: device
    )
    if earlier_devices is not None:
        app.dependency_overrides[routes.get_earlier_devices] = earlier_devices

    if scenario_control is not None:
        app.include_router(mock_control.build_router(scenario_control))
    if settings is not None:
        app.include_router(settings_control.build_router(settings))

    if reading_counts is not None:
        _register_reading_counts(app, reading_counts)
    _register_status(app, authenticator=authenticator)
    _register_websocket(app, authenticator=authenticator, broadcaster=broadcaster)

    if static_dir is not None:
        _mount_static(app, static_dir)

    return app


def _register_status(app: FastAPI, *, authenticator: Authenticator) -> None:
    """Register the public ``GET /status`` endpoint on *app*.

    Tells the dashboard, before it has a token, whether it needs one:
    ``{"auth_required": false}`` means demo mode, so the page connects straight
    away instead of asking for a token.  It reveals nothing else.

    Args:
        app: The FastAPI app to register the endpoint on.
        authenticator: The authenticator whose ``requires_credentials`` is reported.
    """

    @app.get("/status")
    async def status() -> dict[str, bool]:
        """Report whether API and dashboard requests need a token."""
        return {"auth_required": authenticator.requires_credentials}


def _register_reading_counts(app: FastAPI, counts: Callable[[], Mapping[str, object]]) -> None:
    """Register ``GET /reading-counts``, which requires the token like the FHIR API.

    Returns how many readings were kept, rejected (by validator name) and failed
    to build since startup or the last simulated restart (#80). Counts only,
    never a measurement value; still not public, because how often a person's
    readings were rejected is about that person.

    Args:
        app: The FastAPI app to register the endpoint on.
        counts: Returns the current counts snapshot.
    """

    @app.get("/reading-counts", dependencies=[Depends(routes.require_token)])
    async def reading_counts() -> dict[str, object]:
        """Return the reading counts."""
        return dict(counts())


def _register_websocket(
    app: FastAPI,
    *,
    authenticator: Authenticator,
    broadcaster: BroadcasterLike,
) -> None:
    """Register the ``/ws`` dashboard WebSocket endpoint on *app*.

    The endpoint reads the bearer token from the ``?token=`` query parameter
    (browsers cannot set custom WebSocket handshake headers) and validates it
    with the shared :class:`Authenticator` **before** ``accept()``.  On
    failure the socket is closed with code ``1008`` and never registered with
    the broadcaster.  On success the socket is accepted, registered, and held
    open — all data is server-pushed by the broadcaster — until the client
    disconnects, at which point it is unregistered.  The token is never logged
    (FR-12.2, NFR-5).

    Args:
        app: The FastAPI app to register the endpoint on.
        authenticator: The authenticator used for the handshake token check.
        broadcaster: The broadcaster to register authenticated sockets with.
    """

    @app.websocket("/ws")
    async def dashboard_ws(websocket: WebSocket) -> None:
        """Authenticate and hold open a dashboard WebSocket connection."""
        token = websocket.query_params.get("token", "")
        if authenticator.requires_credentials and (
            not token or not authenticator.authenticate(token)
        ):
            # Reject before accepting the handshake; never log the token.
            logger.info("Rejecting unauthenticated dashboard WebSocket connection")
            await websocket.close(code=_WS_POLICY_VIOLATION)
            return

        await websocket.accept()
        await broadcaster.register(websocket)
        logger.info("Dashboard WebSocket connection accepted")
        try:
            # All data is server-pushed; we only wait for the client to close.
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            logger.info("Dashboard WebSocket connection closed by client")
        finally:
            await broadcaster.unregister(websocket)


# Media types of the dashboard's own files that Python names only from the
# host's MIME database (/etc/mime.types). Minimal systems, such as the container
# image, have none, and the font and logos would then be served as
# application/octet-stream.
_DASHBOARD_MEDIA_TYPES = {".webp": "image/webp", ".woff2": "font/woff2"}


class _RevalidatingStaticFiles(StaticFiles):
    """``StaticFiles`` that makes browsers revalidate on every load.

    Without a ``Cache-Control`` header browsers apply heuristic caching and can
    keep showing a stale dashboard after an upgrade without contacting the
    server.  ``no-cache`` still allows a cheap ``304`` via the ETag.

    It also gives the dashboard's font and logos their media types on any
    host, not only one with a MIME database (``_DASHBOARD_MEDIA_TYPES``).
    """

    def file_response(
        self,
        full_path: str | PathLike[str],
        stat_result: os.stat_result,
        scope: Scope,
        status_code: int = 200,
    ) -> Response:
        """Return the file response with ``Cache-Control: no-cache`` added."""
        response = super().file_response(full_path, stat_result, scope, status_code)
        response.headers["Cache-Control"] = "no-cache"
        media_type = _DASHBOARD_MEDIA_TYPES.get(Path(full_path).suffix.lower())
        if media_type is not None and response.status_code != 304:
            response.headers["Content-Type"] = media_type
        return response


def _mount_static(app: FastAPI, static_dir: str | Path) -> None:
    """Mount the dashboard static assets at ``/`` (defensively).

    The directory may not exist yet (task 11.2 creates the dashboard assets);
    to keep startup robust it is created if missing so mounting an empty
    directory does not raise.  ``html=True`` serves ``index.html`` at ``/``.

    Args:
        app: The FastAPI app to mount the static files on.
        static_dir: Filesystem path to the dashboard static assets.
    """
    path = Path(static_dir)
    path.mkdir(parents=True, exist_ok=True)
    app.mount("/", _RevalidatingStaticFiles(directory=str(path), html=True), name="dashboard")
