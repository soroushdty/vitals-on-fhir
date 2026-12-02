# SPDX-License-Identifier: AGPL-3.0-or-later
"""Search by LOINC code for every vital sign, and the profiles in the CapabilityStatement (#55).

The temperature and weight slices have their own route tests; this file covers
blood pressure (``85354-9``) and SpO2 (``59408-5``, and ``2708-6``, the second
code the US Core pulse-oximetry profile requires), and checks that
``GET /fhir/metadata`` lists the US Core profile of every vital sign the server
emits. Observations come from the real mappers; no live server is started.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import httpx
import pytest

from vitals_on_fhir.api.app import create_app
from vitals_on_fhir.api.auth import StaticTokenAuthenticator
from vitals_on_fhir.fhir import build_device, build_patient, default_mapper_registry
from vitals_on_fhir.store import InMemoryObservationStore
from vitals_on_fhir.vitals import (
    BloodPressure,
    BodyTemperature,
    BodyWeight,
    HeartRate,
    OxygenSaturation,
)
from vitals_on_fhir.vitals.base import DeviceInfo, VitalSign

if TYPE_CHECKING:
    from fhir.resources.R4B.observation import Observation

# Synthetic token — never a real credential (security-privacy.md).
_TOKEN = "test-token-do-not-use"
_AUTH = {"Authorization": f"Bearer {_TOKEN}"}
_WHEN = datetime(2026, 10, 5, 12, 0, tzinfo=UTC)

# Restated from the US Core profiles rather than read from the vital classes, so
# a wrong profile on a class fails here.
_US_CORE = "http://hl7.org/fhir/us/core/StructureDefinition/"
_EXPECTED_PROFILES = {
    _US_CORE + "us-core-heart-rate",
    _US_CORE + "us-core-pulse-oximetry",
    _US_CORE + "us-core-blood-pressure",
    _US_CORE + "us-core-body-temperature",
    _US_CORE + "us-core-body-weight",
}


class _FakeBroadcaster:
    """No-op broadcaster: the WebSocket endpoint is not used by these HTTP tests."""

    async def register(self, websocket: object) -> None:
        """No-op registration."""

    async def unregister(self, websocket: object) -> None:
        """No-op unregistration."""


def _observation(vital: VitalSign) -> Observation:
    """Map *vital* with the mapper the server would use for it."""
    mapper = default_mapper_registry().resolve(type(vital))
    return mapper.to_observation(vital, "Patient/local-patient", "Device/dev", issued=_WHEN)


def _one_of_each() -> dict[str, Observation]:
    """One Observation per vital sign, keyed by its class name."""
    vitals: list[VitalSign] = [
        HeartRate(effective=_WHEN, device_id="d", value=72.0),
        OxygenSaturation(effective=_WHEN, device_id="d", value=97.0),
        BloodPressure(effective=_WHEN, device_id="d", systolic=121.0, diastolic=79.0),
        BodyTemperature(effective=_WHEN, device_id="d", value=36.8),
        BodyWeight(effective=_WHEN, device_id="d", value=70.5),
    ]
    return {type(vital).__name__: _observation(vital) for vital in vitals}


def _get(path: str, observations: list[Observation]) -> httpx.Response:
    """Store *observations*, then GET *path* from the app over an in-process transport."""

    async def scenario() -> httpx.Response:
        store = InMemoryObservationStore(max_size=100)
        for observation in observations:
            await store.add(observation)
        app = create_app(
            store=store,
            authenticator=StaticTokenAuthenticator(_TOKEN),
            broadcaster=_FakeBroadcaster(),
            patient=build_patient("local-patient"),
            device=build_device(DeviceInfo(manufacturer="Generic", model="Device", identifiers={})),
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.get(path, headers=_AUTH)

    return asyncio.run(scenario())


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("85354-9", "BloodPressure"),
        ("http://loinc.org|85354-9", "BloodPressure"),
        ("59408-5", "OxygenSaturation"),
        ("2708-6", "OxygenSaturation"),
        ("http://loinc.org|2708-6", "OxygenSaturation"),
    ],
)
def test_search_by_code_returns_only_that_vital(code: str, expected: str) -> None:
    """With one Observation of each vital stored, a code search returns only the matching one."""
    observations = _one_of_each()

    response = _get(f"/fhir/Observation?code={code}", list(observations.values()))

    assert response.status_code == 200
    body = json.loads(response.content)
    assert body["type"] == "searchset"
    assert [entry["resource"]["id"] for entry in body.get("entry", [])] == [
        observations[expected].id
    ]


def test_blood_pressure_search_result_carries_both_components() -> None:
    """The blood-pressure Observation found by search has systolic and diastolic components."""
    observation = _one_of_each()["BloodPressure"]

    response = _get("/fhir/Observation?code=85354-9", [observation])

    (entry,) = json.loads(response.content)["entry"]
    components = {
        c["code"]["coding"][0]["code"]: c["valueQuantity"]["value"]
        for c in entry["resource"]["component"]
    }
    assert components == {"8480-6": 121.0, "8462-4": 79.0}


def test_metadata_lists_the_us_core_profile_of_every_vital_sign() -> None:
    """``Observation.supportedProfile`` names the five US Core profiles the server emits."""
    response = _get("/fhir/metadata", [])

    assert response.status_code == 200
    statement = json.loads(response.content)
    (observation,) = [r for r in statement["rest"][0]["resource"] if r["type"] == "Observation"]
    assert set(observation["supportedProfile"]) == _EXPECTED_PROFILES
    assert len(observation["supportedProfile"]) == len(_EXPECTED_PROFILES)


def test_emitted_observations_claim_a_profile_the_metadata_lists() -> None:
    """Every Observation's ``meta.profile`` is one the CapabilityStatement declares."""
    statement = json.loads(_get("/fhir/metadata", []).content)
    (observation,) = [r for r in statement["rest"][0]["resource"] if r["type"] == "Observation"]

    for name, emitted in _one_of_each().items():
        assert emitted.meta is not None and emitted.meta.profile, name
        assert set(emitted.meta.profile) <= set(observation["supportedProfile"]), name


def test_code_search_documentation_names_every_code() -> None:
    """The ``code`` search parameter's documentation lists each LOINC code, not only heart rate."""
    statement = json.loads(_get("/fhir/metadata", []).content)
    (observation,) = [r for r in statement["rest"][0]["resource"] if r["type"] == "Observation"]
    (code_param,) = [p for p in observation["searchParam"] if p["name"] == "code"]

    for code in ("8867-4", "59408-5", "2708-6", "85354-9", "8310-5", "29463-7"):
        assert code in code_param["documentation"], code
