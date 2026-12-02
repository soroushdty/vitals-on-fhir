# SPDX-License-Identifier: AGPL-3.0-or-later
"""Summarize the HL7 FHIR validator's ``-output`` file; fail on any error (#42).

The validator writes one OperationOutcome per validated file, inside a Bundle
when it validated more than one. This prints a Markdown table of the error,
warning and information counts per file, then every error, and exits with 1
when there is an error or fatal issue, or when the output is missing or holds
no OperationOutcome. CI appends the table to the job summary::

    python tools/summarize_validation.py validation-results.json >> "$GITHUB_STEP_SUMMARY"

See ``docs/conformance.md``.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

# The validator names the file an OperationOutcome is about in this extension.
_FILE_EXTENSION = "http://hl7.org/fhir/StructureDefinition/operationoutcome-file"
_FAILING = ("fatal", "error")


def outcomes(document: dict[str, Any]) -> list[tuple[str, list[dict[str, Any]]]]:
    """Return ``(file name, issues)`` for each OperationOutcome in *document*."""
    if document.get("resourceType") == "OperationOutcome":
        resources = [document]
    elif document.get("resourceType") == "Bundle":
        resources = [
            entry["resource"]
            for entry in document.get("entry", [])
            if entry.get("resource", {}).get("resourceType") == "OperationOutcome"
        ]
    else:
        resources = []
    found = []
    for number, resource in enumerate(resources, start=1):
        name = next(
            (
                Path(ext["valueString"]).name
                for ext in resource.get("extension", [])
                if ext.get("url") == _FILE_EXTENSION and "valueString" in ext
            ),
            f"resource {number}",
        )
        found.append((name, list(resource.get("issue", []))))
    return found


def _message(issue: dict[str, Any]) -> str:
    """Return the text of *issue*, with where it is when the validator says."""
    text = str(issue.get("details", {}).get("text") or issue.get("diagnostics") or "(no text)")
    where = (issue.get("expression") or issue.get("location") or [None])[0]
    return f"{where}: {text}" if where else text


def summarize(document: dict[str, Any]) -> tuple[str, bool]:
    """Return the Markdown summary of *document* and whether it passed."""
    found = outcomes(document)
    if not found:
        return "No OperationOutcome found in the validator output.\n", False
    lines = ["| File | Errors | Warnings | Information |", "|---|---:|---:|---:|"]
    errors: list[str] = []
    for name, issues in found:
        counts = Counter(issue.get("severity") for issue in issues)
        failing = sum(counts[severity] for severity in _FAILING)
        lines.append(f"| `{name}` | {failing} | {counts['warning']} | {counts['information']} |")
        errors += [
            f"- `{name}` — {_message(issue)}"
            for issue in issues
            if issue.get("severity") in _FAILING
        ]
    passed = not errors
    lines.append("")
    lines.append(
        f"**{len(found)} resources, no errors.**"
        if passed
        else f"**{len(errors)} errors:**\n\n" + "\n".join(errors)
    )
    return "\n".join(lines) + "\n", passed


def main(argv: list[str]) -> int:
    """Print the summary of the output file named in *argv*; return the exit code."""
    if len(argv) != 1:
        print("usage: summarize_validation.py VALIDATOR_OUTPUT.json", file=sys.stderr)
        return 2
    path = Path(argv[0])
    if not path.is_file():
        print(f"The validator wrote no output ({path} is missing).")
        return 1
    text, passed = summarize(json.loads(path.read_text(encoding="utf-8")))
    print(text, end="")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
