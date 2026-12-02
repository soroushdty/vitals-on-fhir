# SPDX-License-Identifier: AGPL-3.0-or-later
"""``GET``/``PUT /settings``, earlier Devices, and a scenario control that comes and goes."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import httpx

from vitals_on_fhir.adapters import HeartRateScenarioControl, MockAdapter
from vitals_on_fhir.api.app import create_app
from vitals_on_fhir.api.auth import StaticTokenAuthenticator
from vitals_on_fhir.fhir import build_device, build_patient
from vitals_on_fhir.settings_editor import SettingsChangeError, SettingsRefusedError
from vitals_on_fhir.store import InMemoryObservationStore
from vitals_on_fhir.vitals.base import DeviceInfo

_TOKEN = "test-token-do-not-use"
_AUTH = {"Authorization": f"Bearer {_TOKEN}"}


class _FakeBroadcaster:
    """Minimal ``BroadcasterLike``; the WebSocket route is not exercised here."""

    async def register(self, websocket: object) -> None:
        """Accept a socket (unused)."""

    async def unregister(self, websocket: object) -> None:
        """Drop a socket (unused)."""


class _FakeSettings:
    """A ``SettingsControl`` that records what it is asked to apply."""

    def __init__(self, error: Exception | None = None) -> None:
        self.applied: list[dict[str, Any]] = []
        self.error = error

    def describe(self) -> dict[str, Any]:
        return {"fields": {"hr_max": {"value": 250.0}}, "token": {"set": True}}

    async def apply(self, changes: dict[str, Any]) -> dict[str, Any]:
        if self.error is not None:
            raise self.error
        self.applied.append(changes)
        return {"fields": {"hr_max": {"value": changes["hr_max"]}}}


def _device(model: str) -> Any:
    return build_device(DeviceInfo(manufacturer="m", model=model, identifiers={"mock": model}))


def _request(method: str, path: str, **kwargs: Any) -> httpx.Response:
    app_kwargs = {k: kwargs.pop(k) for k in list(kwargs) if k.startswith("app_")}
    app = create_app(
        store=InMemoryObservationStore(10),
        authenticator=StaticTokenAuthenticator(_TOKEN),
        broadcaster=_FakeBroadcaster(),
        patient=build_patient("local-patient"),
        device=app_kwargs.get("app_device", _device("now")),
        static_dir=None,
        settings=app_kwargs.get("app_settings"),
        scenario_control=app_kwargs.get("app_scenarios"),
        earlier_devices=app_kwargs.get("app_earlier"),
    )

    async def go() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.request(method, path, **kwargs)

    return asyncio.run(go())


def test_settings_need_the_token() -> None:
    """Reading and saving settings are protected like the FHIR API."""
    control = _FakeSettings()

    read = _request("GET", "/settings", app_settings=control)
    save = _request("PUT", "/settings", json={"changes": {"hr_max": 200}}, app_settings=control)

    assert read.status_code == 401
    assert save.status_code == 401
    assert control.applied == []


def test_get_returns_the_description() -> None:
    """GET answers what the control describes."""
    response = _request("GET", "/settings", headers=_AUTH, app_settings=_FakeSettings())

    assert response.status_code == 200
    assert response.json()["fields"]["hr_max"]["value"] == 250.0


def test_put_applies_the_changes() -> None:
    """PUT hands the changes over and returns the new description."""
    control = _FakeSettings()

    response = _request(
        "PUT", "/settings", headers=_AUTH, json={"changes": {"hr_max": 200}}, app_settings=control
    )

    assert response.status_code == 200
    assert control.applied == [{"hr_max": 200}]
    assert response.json()["fields"]["hr_max"]["value"] == 200


def test_put_names_each_refused_field() -> None:
    """A refused change answers 400 with the reason for each field."""
    control = _FakeSettings(SettingsChangeError({"hr_min": "The lowest value must be below."}))

    response = _request(
        "PUT", "/settings", headers=_AUTH, json={"changes": {"hr_min": 300}}, app_settings=control
    )

    assert response.status_code == 400
    assert response.json() == {"errors": {"hr_min": "The lowest value must be below."}}


def test_put_says_why_nothing_can_be_saved() -> None:
    """A read-only file or a public demo answers with its status and the reason."""
    for status in (403, 409):
        control = _FakeSettings(SettingsRefusedError("cannot be written", status=status))

        response = _request(
            "PUT", "/settings", headers=_AUTH, json={"changes": {"hr_max": 1}}, app_settings=control
        )

        assert response.status_code == status
        assert response.json() == {"message": "cannot be written"}


def test_without_a_settings_control_there_is_no_settings_endpoint() -> None:
    """An app built without one (API-only tests, third-party wiring) has no /settings."""
    assert _request("GET", "/settings", headers=_AUTH).status_code == 404


def test_an_earlier_device_still_resolves() -> None:
    """After the adapter is replaced, Observations that reference the old Device still resolve."""
    old = _device("old")

    found = _request(
        "GET", f"/fhir/Device/{old.id}", headers=_AUTH, app_earlier=lambda: {str(old.id): old}
    )
    missing = _request("GET", "/fhir/Device/never-seen", headers=_AUTH, app_earlier=lambda: {})

    assert found.status_code == 200
    assert found.json()["id"] == str(old.id)
    assert missing.status_code == 404


def test_scenarios_follow_the_current_adapter() -> None:
    """With a callable control, /mock/* answer 404 while the adapter has no scenarios."""
    current: dict[str, HeartRateScenarioControl | None] = {"control": None}
    provider: Callable[[], HeartRateScenarioControl | None] = lambda: current["control"]  # noqa: E731

    before = _request("GET", "/mock/scenarios", headers=_AUTH, app_scenarios=provider)
    current["control"] = HeartRateScenarioControl(MockAdapter())
    after = _request("GET", "/mock/scenarios", headers=_AUTH, app_scenarios=provider)

    assert before.status_code == 404
    assert after.status_code == 200
    assert after.json()["current"] == "normal_sinus_rhythm"
