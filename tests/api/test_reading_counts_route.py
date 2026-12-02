# SPDX-License-Identifier: AGPL-3.0-or-later
"""``GET /reading-counts``: the pipeline's reading counts, behind the token (#80)."""

from __future__ import annotations

import asyncio

import httpx

from vitals_on_fhir.api.app import create_app
from vitals_on_fhir.api.auth import AnonymousAuthenticator, Authenticator, StaticTokenAuthenticator
from vitals_on_fhir.fhir import build_device, build_patient
from vitals_on_fhir.store import InMemoryObservationStore
from vitals_on_fhir.vitals.base import DeviceInfo

_TOKEN = "test-token-do-not-use"
_COUNTS = {
    "kept": 5,
    "rejected": {"plausible_range": 2},
    "failed": 0,
    "since": "2026-07-02T08:00:00+00:00",
}


class _FakeBroadcaster:
    async def register(self, websocket: object) -> None:
        """Unused."""

    async def unregister(self, websocket: object) -> None:
        """Unused."""


def _get(
    headers: dict[str, str] | None = None,
    *,
    with_counts: bool = True,
    authenticator: Authenticator | None = None,
) -> httpx.Response:
    app = create_app(
        store=InMemoryObservationStore(10),
        authenticator=authenticator or StaticTokenAuthenticator(_TOKEN),
        broadcaster=_FakeBroadcaster(),
        patient=build_patient("local-patient"),
        device=build_device(DeviceInfo(manufacturer="m", model="x", identifiers={})),
        reading_counts=(lambda: _COUNTS) if with_counts else None,
    )

    async def go() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.get("/reading-counts", headers=headers or {})

    return asyncio.run(go())


def test_returns_the_counts_with_the_token() -> None:
    response = _get({"Authorization": f"Bearer {_TOKEN}"})
    assert response.status_code == 200
    assert response.json() == _COUNTS


def test_needs_the_token() -> None:
    """Not public like ``/status``: the counts are about the person measured."""
    assert _get().status_code == 401
    assert _get({"Authorization": "Bearer wrong"}).status_code == 401


def test_open_in_demo_mode() -> None:
    """In demo mode, like every other route, no token is needed."""
    assert _get(authenticator=AnonymousAuthenticator()).status_code == 200


def test_absent_when_not_wired() -> None:
    response = _get({"Authorization": f"Bearer {_TOKEN}"}, with_counts=False)
    assert response.status_code == 404
