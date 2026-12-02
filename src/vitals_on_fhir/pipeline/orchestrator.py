# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pipeline orchestrator — wires adapter → validators → mapper → sinks.

The :class:`Orchestrator` is the composition root of the data pipeline.  It
holds references to all injected collaborators (adapter, validator chain,
mapper registry, sinks) but contains no concrete business logic itself.  All
concrete implementations are chosen in ``cli.py`` and injected here.

Allowed imports: ``vitals/``, ``adapters/``, ``validation/``, ``fhir/``,
``pipeline/base``, and the Python standard library.  Must NOT import from
``store``, ``api``, ``dashboard``, or ``cli``.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from vitals_on_fhir.adapters.base import DeviceAdapter
from vitals_on_fhir.fhir import mark_simulated
from vitals_on_fhir.fhir.base import MapperRegistry
from vitals_on_fhir.pipeline.base import ObservationSink
from vitals_on_fhir.pipeline.counts import ReadingCounts
from vitals_on_fhir.validation.base import ValidatorChain

if TYPE_CHECKING:
    from vitals_on_fhir.adapters.base import StateCallback

logger = logging.getLogger(__name__)


class Orchestrator:
    """Wires a device adapter through validation and FHIR mapping to one or more sinks.

    All collaborators are injected at construction time; the orchestrator
    depends only on ABCs, never on concrete classes.

    Args:
        adapter: The :class:`~vitals_on_fhir.adapters.DeviceAdapter` that
            yields raw :class:`~vitals_on_fhir.vitals.VitalSign` objects.
        validator_chain: A :class:`~vitals_on_fhir.validation.ValidatorChain`
            that accepts or rejects each reading.
        mappers: The :class:`~vitals_on_fhir.fhir.MapperRegistry` that picks
            the :class:`~vitals_on_fhir.fhir.VitalMapper` for each accepted
            reading by its vital-sign type, so one stream can carry several
            vital-sign types.
        sinks: Ordered list of :class:`ObservationSink` instances that receive
            each generated Observation.
        patient_ref: FHIR reference string for the subject Patient
            (e.g. ``"Patient/local-patient"``), supplied by ``cli.py``.
        device_ref: FHIR reference string for the source Device
            (e.g. ``"Device/miband10"``), supplied by ``cli.py``.
        state_relay: Optional coroutine invoked with each
            :class:`~vitals_on_fhir.adapters.ConnectionState` change so the
            change can surface to the dashboard. Passed in by ``cli.py`` as a
            plain callable (never a ``dashboard`` reference) to honour the
            dependency-direction rules.
        counts: Optional :class:`ReadingCounts` told the outcome of every
            reading: kept, rejected by a named validator, or failed to build.
    """

    def __init__(
        self,
        adapter: DeviceAdapter,
        validator_chain: ValidatorChain,
        mappers: MapperRegistry,
        sinks: list[ObservationSink],
        *,
        patient_ref: str,
        device_ref: str,
        state_relay: StateCallback | None = None,
        counts: ReadingCounts | None = None,
    ) -> None:
        self._adapter = adapter
        self._validator_chain = validator_chain
        self._mappers = mappers
        self._sinks = list(sinks)
        self._patient_ref = patient_ref
        self._device_ref = device_ref
        self._state_relay = state_relay
        self._counts = counts

    def replace_validator_chain(self, validator_chain: ValidatorChain) -> None:
        """Check every reading from now on with *validator_chain*.

        Used when plausible ranges change on the Settings page (ADR-0008): the
        device stays connected, and the next reading meets the new chain.
        """
        self._validator_chain = validator_chain

    async def run(self) -> None:
        """Start the pipeline and run until the adapter is exhausted or disconnected.

        Connects the adapter, then iterates the vital-sign stream. Each reading
        is validated; rejected readings are logged at ``INFO`` (validator name
        and reason, **never the measurement value**) and skipped. Accepted
        readings are mapped to a FHIR Observation by the mapper the injected
        registry resolves for the reading's type, labelled as test data when the
        adapter's device is simulated, and fanned out to every registered sink. A
        failing sink is caught and logged so the remaining sinks still receive
        the Observation. With *counts*, every reading's outcome is counted
        (rejections by validator name; never a value).

        Any exception raised while constructing the Observation (e.g. a pydantic
        ``ValidationError``) is caught and the reading is skipped. These failures
        are logged at ``ERROR`` with the vital type, or the sink, and the
        exception's type only. The exception's text and traceback go to
        ``DEBUG``, because they can carry the measurement value (a pydantic error
        prints ``input_value=...``), which must not be logged above ``DEBUG``
        (NFR-5).
        """
        await self._adapter.connect()
        if self._state_relay is not None:
            await self._state_relay(self._adapter.state)

        async for vital in self._adapter.vitals():
            result = self._validator_chain.run(vital)
            if not result.accepted:
                logger.info(
                    "Reading rejected by %s: %s",
                    result.validator_name,
                    result.reason,
                )
                if self._counts is not None:
                    await self._counts.count_rejected(result.validator_name)
                continue

            try:
                mapper = self._mappers.resolve(type(vital))
                observation = mapper.to_observation(
                    vital,
                    self._patient_ref,
                    self._device_ref,
                    issued=datetime.now(tz=UTC),
                )
                if self._adapter.device_info.simulated:
                    observation = mark_simulated(observation)
            except Exception as exc:
                _log_failure(
                    "Failed to build Observation for a reading from %s (%s); skipping.",
                    type(vital).__name__,
                    exc,
                )
                if self._counts is not None:
                    await self._counts.count_failed()
                continue

            if self._counts is not None:
                await self._counts.count_kept()

            for sink in self._sinks:
                try:
                    await sink.publish(observation)
                except Exception as exc:
                    _log_failure(
                        "Sink %s failed to publish an Observation (%s); continuing.",
                        type(sink).__name__,
                        exc,
                    )


def _log_failure(message: str, culprit: str, exc: Exception) -> None:
    """Log *exc* at ``ERROR`` by its type only, and its text and traceback at ``DEBUG``.

    *message* takes two ``%s`` arguments: *culprit* (a class name) and the
    exception's type name. Neither can carry a measurement value; the
    exception's own text can, so it is kept out of the ``ERROR`` record.
    """
    logger.error(message, culprit, type(exc).__name__)
    logger.debug("Details of the %s from %s:", type(exc).__name__, culprit, exc_info=exc)
