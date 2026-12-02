# SPDX-License-Identifier: AGPL-3.0-or-later
"""The example resources in ``docs/examples/`` are the ones the code produces (#42).

CI validates those files against US Core with the HL7 FHIR validator
(``docs/conformance.md``), so they must be current: regenerate them with
``uv run python tools/make_conformance_examples.py`` when this fails.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from vitals_on_fhir.vitals import (
    BloodPressure,
    BodySite,
    BodyTemperature,
    BodyWeight,
    HeartRate,
    OxygenSaturation,
)

EXAMPLES_DIR = Path(__file__).resolve().parents[2] / "docs" / "examples"
REGENERATE = "run `uv run python tools/make_conformance_examples.py` and commit docs/examples/"


@pytest.fixture
def tool(load_tool: Callable[[str], ModuleType]) -> ModuleType:
    """The example generator."""
    return load_tool("make_conformance_examples")


@pytest.fixture
def generated(tool: ModuleType, tmp_path: Path) -> dict[str, str]:
    """Every file the generator writes, by name."""
    tool.write_examples(tmp_path)
    return {path.name: path.read_text(encoding="utf-8") for path in tmp_path.glob("*.json")}


def _observations(files: dict[str, str]) -> list[dict[str, Any]]:
    resources = [json.loads(text) for text in files.values()]
    return [r for r in resources if r["resourceType"] == "Observation"]


def test_committed_examples_match_the_code(generated: dict[str, str]) -> None:
    """``docs/examples/`` holds exactly what the generator writes, byte for byte."""
    committed = {p.name: p.read_text(encoding="utf-8") for p in EXAMPLES_DIR.glob("*.json")}
    assert sorted(committed) == sorted(generated), REGENERATE
    for name, text in generated.items():
        assert committed[name] == text, f"{name} is out of date; {REGENERATE}"


def test_output_is_repeatable(tool: ModuleType, tmp_path: Path) -> None:
    """Two runs write the same bytes, so the committed files only change with the code."""
    first = {p.name: p.read_bytes() for p in tool.write_examples(tmp_path / "a")}
    second = {p.name: p.read_bytes() for p in tool.write_examples(tmp_path / "b")}
    assert first == second


def test_every_vital_sign_has_an_example(generated: dict[str, str]) -> None:
    """Each built-in vital sign's US Core profile is declared by some example."""
    declared = {p for obs in _observations(generated) for p in obs["meta"]["profile"]}
    vitals = (HeartRate, BloodPressure, OxygenSaturation, BodyTemperature, BodyWeight)
    assert {vital.us_core_profile for vital in vitals} <= declared


def test_blood_pressure_example_is_a_panel(generated: dict[str, str]) -> None:
    """The blood-pressure example has systolic and diastolic components and no value."""
    bp = json.loads(generated["Observation-blood-pressure.json"])
    codes = {c["code"]["coding"][0]["code"] for c in bp["component"]}
    assert codes == {"8480-6", "8462-4"}
    assert "valueQuantity" not in bp


def test_a_temperature_example_has_a_body_site(generated: dict[str, str]) -> None:
    """One temperature example carries ``bodySite`` (ADR-0006) and one carries none."""
    oral = json.loads(generated["Observation-body-temperature-oral.json"])
    assert oral["bodySite"]["coding"] == [
        {
            "system": "http://snomed.info/sct",
            "code": BodySite.MOUTH.snomed_code,
            "display": BodySite.MOUTH.snomed_display,
        }
    ]
    assert "bodySite" not in json.loads(generated["Observation-body-temperature.json"])


def test_references_resolve_within_the_examples(generated: dict[str, str]) -> None:
    """Every Patient and Device an Observation refers to is among the examples."""
    resources = [json.loads(text) for text in generated.values()]
    ids = {f"{r['resourceType']}/{r['id']}" for r in resources}
    for obs in _observations(generated):
        assert obs["subject"]["reference"] in ids
        assert obs["device"]["reference"] in ids


def test_examples_are_marked_simulated(generated: dict[str, str]) -> None:
    """Like everything from a mock adapter, the examples carry ``HTEST`` (ADR-0002)."""
    for name, text in generated.items():
        resource = json.loads(text)
        if resource["resourceType"] == "Patient":
            continue
        codes = {label["code"] for label in resource["meta"]["security"]}
        assert "HTEST" in codes, name
