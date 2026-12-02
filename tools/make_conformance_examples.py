# SPDX-License-Identifier: AGPL-3.0-or-later
"""Write the example FHIR resources that CI validates against US Core (#42).

Each simulated adapter sends one reading through the service's own pipeline
(``Orchestrator`` → mapper → ``mark_simulated``), so an example is what
``GET /fhir/Observation`` would return. The Patient and every simulated Device
are written too, built by the same functions the service uses.

The values that change from run to run (the Observation ``id``,
``effectiveDateTime`` and ``issued``) are replaced by fixed ones, so the files
can be kept in ``docs/examples/`` and compared: ``tests/test_conformance_examples.py``
fails when they no longer match what the code produces.

Run it from the repository root::

    uv run python tools/make_conformance_examples.py            # writes docs/examples/
    uv run python tools/make_conformance_examples.py --out DIR  # writes DIR/

How the files are validated is in ``docs/conformance.md``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from vitals_on_fhir.adapters import (
    DeviceAdapter,
    MockAdapter,
    MockBloodPressureAdapter,
    MockOximeterAdapter,
    MockThermometerAdapter,
    MockWeightAdapter,
)
from vitals_on_fhir.fhir import build_device, build_patient, default_mapper_registry
from vitals_on_fhir.pipeline import ObservationSink, Orchestrator
from vitals_on_fhir.validation import ValidatorChain
from vitals_on_fhir.vitals import BodySite

if TYPE_CHECKING:
    from fhir.resources.R4B.observation import Observation

DEFAULT_OUT = Path(__file__).resolve().parent.parent / "docs" / "examples"

PATIENT_ID = "local-patient"  # the VOF_PATIENT_ID default
EFFECTIVE = "2026-10-07T14:30:00+00:00"
ISSUED = "2026-10-07T14:30:02+00:00"


@dataclass(frozen=True)
class Example:
    """One example Observation: its file name and the adapter that produces it."""

    name: str
    make_adapter: Callable[[], DeviceAdapter]


EXAMPLES = (
    Example("heart-rate", lambda: MockAdapter(count=1, interval=0)),
    Example("blood-pressure", lambda: MockBloodPressureAdapter(count=1, interval=0)),
    Example("oxygen-saturation", lambda: MockOximeterAdapter(count=1, interval=0)),
    Example("body-temperature", lambda: MockThermometerAdapter(count=1, interval=0)),
    Example(
        "body-temperature-oral",
        lambda: MockThermometerAdapter(count=1, interval=0, body_site=BodySite.MOUTH),
    ),
    Example("body-weight", lambda: MockWeightAdapter(count=1, interval=0)),
)


class _Collector(ObservationSink):
    """Keeps every Observation the orchestrator publishes."""

    def __init__(self) -> None:
        self.observations: list[Observation] = []

    async def publish(self, observation: Observation) -> None:
        self.observations.append(observation)


async def _observation(example: Example) -> dict[str, object]:
    """Run one reading from *example*'s adapter through the pipeline; return it as JSON."""
    from fhir.resources.R4B.observation import Observation

    adapter = example.make_adapter()
    device = build_device(adapter.device_info)
    sink = _Collector()
    await Orchestrator(
        adapter,
        ValidatorChain([]),
        default_mapper_registry(),
        [sink],
        patient_ref=f"Patient/{PATIENT_ID}",
        device_ref=f"Device/{device.id}",
    ).run()
    if len(sink.observations) != 1:
        count = len(sink.observations)
        raise RuntimeError(f"{example.name}: expected one Observation, got {count}")
    data = sink.observations[0].model_dump(mode="json", exclude_none=True)
    data.update(id=f"example-{example.name}", effectiveDateTime=EFFECTIVE, issued=ISSUED)
    return Observation.model_validate(data).model_dump(mode="json", exclude_none=True)


def build_examples() -> dict[str, dict[str, object]]:
    """Return every example resource as JSON, keyed by its file name."""
    files: dict[str, dict[str, object]] = {}
    for example in EXAMPLES:
        files[f"Observation-{example.name}.json"] = asyncio.run(_observation(example))
    for example in EXAMPLES:
        device = build_device(example.make_adapter().device_info)
        files[f"Device-{device.id}.json"] = device.model_dump(mode="json", exclude_none=True)
    patient = build_patient(PATIENT_ID)
    files[f"Patient-{patient.id}.json"] = patient.model_dump(mode="json", exclude_none=True)
    return files


def render(resource: dict[str, object]) -> str:
    """Return *resource* as the text written to its file."""
    return json.dumps(resource, indent=2, ensure_ascii=False) + "\n"


def write_examples(out: Path) -> list[Path]:
    """Write every example into *out*, replacing older ``*.json`` files there."""
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.json"):
        old.unlink()
    written = []
    for name, resource in build_examples().items():
        path = out / name
        path.write_text(render(resource), encoding="utf-8")
        written.append(path)
    return written


def main() -> None:
    """Parse the command line and write the examples."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output directory")
    args = parser.parse_args()
    for path in write_examples(args.out):
        print(path)


if __name__ == "__main__":
    main()
