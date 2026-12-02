# SPDX-License-Identifier: AGPL-3.0-or-later
"""The dashboard's Settings page: read and change the service's settings (ADR-0008).

Two endpoints, registered only when the composition root passes a
:class:`SettingsControl` to ``create_app``, both requiring the token like the
FHIR API:

- ``GET /settings`` — every setting the page shows, where each value comes
  from, and whether ``config.yaml`` can be written. Never the token.
- ``PUT /settings`` with ``{"changes": {"<field>": <value>, ...}}`` — save the
  changes to ``config.yaml`` and apply them. ``400`` names each refused field;
  ``409`` (or ``403``) says why nothing can be saved at all.

These are not FHIR endpoints: the FHIR API stays read-only (FR-11).

Allowed imports: stdlib, ``fastapi``/``pydantic``, the rest of ``api/``, and
:mod:`vitals_on_fhir.settings_editor` for its two error types.
"""

from __future__ import annotations

from typing import Any, Protocol

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from vitals_on_fhir.api.routes import require_token
from vitals_on_fhir.settings_editor import SettingsChangeError, SettingsRefusedError


class SettingsControl(Protocol):
    """Structural interface for the running service's settings."""

    def describe(self) -> dict[str, Any]:
        """Return every shown setting and where it comes from, never the token."""
        ...

    async def apply(self, changes: dict[str, Any]) -> dict[str, Any]:
        """Save and apply *changes*, then return :meth:`describe`.

        Raises:
            SettingsChangeError: Naming each refused field.
            SettingsRefusedError: When nothing can be saved at all.
        """
        ...


class SettingsRequest(BaseModel):
    """Body of ``PUT /settings``."""

    changes: dict[str, Any]


def build_router(control: SettingsControl) -> APIRouter:
    """Return the router exposing *control*, with every route requiring the token."""
    router = APIRouter(prefix="/settings", dependencies=[Depends(require_token)])

    @router.get("")
    async def read_settings() -> dict[str, Any]:
        """Return every shown setting and where it comes from."""
        return control.describe()

    @router.put("", response_model=None)
    async def change_settings(body: SettingsRequest) -> dict[str, Any] | JSONResponse:
        """Save and apply the changes, or say why not."""
        try:
            return await control.apply(body.changes)
        except SettingsChangeError as exc:
            return JSONResponse({"errors": exc.errors}, status_code=400)
        except SettingsRefusedError as exc:
            return JSONResponse({"message": str(exc)}, status_code=exc.status)

    return router
