# SPDX-License-Identifier: AGPL-3.0-or-later
"""``tools/summarize_validation.py`` fails the CI job on any validator error (#42)."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

_FILE = "http://hl7.org/fhir/StructureDefinition/operationoutcome-file"


@pytest.fixture
def tool(load_tool: Callable[[str], ModuleType]) -> ModuleType:
    """The summary script."""
    return load_tool("summarize_validation")


def _outcome(file: str, *severities: str) -> dict[str, Any]:
    return {
        "resourceType": "OperationOutcome",
        "extension": [{"url": _FILE, "valueString": f"/work/docs/examples/{file}"}],
        "issue": [
            {
                "severity": severity,
                "code": "processing",
                "details": {"text": f"a {severity}"},
                "expression": ["Observation.code"],
            }
            for severity in severities
        ],
    }


def _bundle(*outcomes: dict[str, Any]) -> dict[str, Any]:
    return {
        "resourceType": "Bundle",
        "type": "collection",
        "entry": [{"resource": outcome} for outcome in outcomes],
    }


def _run(tool: ModuleType, tmp_path: Path, document: object) -> int:
    path = tmp_path / "results.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    code: int = tool.main([str(path)])
    return code


def test_passes_with_warnings_only(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Warnings and information are counted but do not fail the job."""
    document = _bundle(
        _outcome("Observation-a.json", "warning", "information"),
        _outcome("Patient-b.json", "information"),
    )
    assert _run(tool, tmp_path, document) == 0
    out = capsys.readouterr().out
    assert "| `Observation-a.json` | 0 | 1 | 1 |" in out
    assert "| `Patient-b.json` | 0 | 0 | 1 |" in out
    assert "2 resources, no errors" in out


@pytest.mark.parametrize("severity", ["error", "fatal"])
def test_fails_on_an_error(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str], severity: str
) -> None:
    """An error or fatal issue in any file fails the job and is listed with its location."""
    document = _bundle(_outcome("ok.json"), _outcome("bad.json", severity, "warning"))
    assert _run(tool, tmp_path, document) == 1
    out = capsys.readouterr().out
    assert "| `bad.json` | 1 | 1 | 0 |" in out
    assert f"- `bad.json` — Observation.code: a {severity}" in out


def test_reads_a_single_outcome(tool: ModuleType, tmp_path: Path) -> None:
    """With one input file the validator writes a bare OperationOutcome."""
    assert _run(tool, tmp_path, _outcome("one.json", "error")) == 1
    assert _run(tool, tmp_path, _outcome("one.json", "warning")) == 0


def test_fails_without_outcomes(tool: ModuleType, tmp_path: Path) -> None:
    """Output that holds no OperationOutcome is a failure, not a pass."""
    assert _run(tool, tmp_path, {"resourceType": "Bundle", "type": "collection"}) == 1


def test_fails_when_the_output_is_missing(tool: ModuleType, tmp_path: Path) -> None:
    """A validator that crashed before writing its output fails the job."""
    assert tool.main([str(tmp_path / "missing.json")]) == 1
