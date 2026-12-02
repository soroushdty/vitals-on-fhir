# SPDX-License-Identifier: AGPL-3.0-or-later
"""ReadingCounts — how many readings the pipeline kept, rejected and failed to build (#80).

The validators' decisions were only logged, so there was no way to see how noisy
a device or a session is. The orchestrator records the outcome of every reading
here; the composition root shows the counts on the dashboard and serves them at
``GET /reading-counts``.

Only counts are kept, keyed by validator name, never a measurement value or the
reason text of a rejection (NFR-5): a count says *that* a reading was rejected
as implausible, not what it was.

Allowed imports: stdlib only.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

logger = logging.getLogger(__name__)

#: Receives each new snapshot (see :meth:`ReadingCounts.snapshot`).
CountsListener = Callable[[dict[str, object]], Awaitable[None]]


class ReadingCounts:
    """Counts of readings kept, rejected per validator, and failed to build.

    ``kept`` counts readings that passed every validator and became an
    Observation; ``rejected`` counts readings each validator turned away, by the
    validator's ``name``; ``failed`` counts readings that passed but could not be
    built into an Observation. Every reading the adapter yields is in exactly one
    of them. ``since`` is when counting started, or was last cleared.

    The counts change only on the event loop and with no ``await`` between
    reading and writing them, so no lock is needed. After every change the
    optional *on_change* listener receives the new snapshot. A listener that
    raises is logged and otherwise ignored, so counting never stops the pipeline.
    """

    def __init__(
        self,
        on_change: CountsListener | None = None,
        *,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        """Create counters at zero.

        Args:
            on_change: Optional coroutine given the new snapshot after every change.
            now: Optional clock for ``since``; defaults to the current UTC time.
        """
        self._on_change = on_change
        self._now = now if now is not None else lambda: datetime.now(UTC)
        self._kept = 0
        self._failed = 0
        self._rejected: dict[str, int] = {}
        self._since = self._now()

    async def count_kept(self) -> None:
        """Record a reading that became an Observation."""
        self._kept += 1
        await self._changed()

    async def count_rejected(self, validator_name: str) -> None:
        """Record a reading the validator named *validator_name* rejected."""
        self._rejected[validator_name] = self._rejected.get(validator_name, 0) + 1
        await self._changed()

    async def count_failed(self) -> None:
        """Record a reading that passed validation but could not be built."""
        self._failed += 1
        await self._changed()

    async def clear(self) -> None:
        """Set every count to zero and restart ``since`` (a new simulated session)."""
        self._kept = 0
        self._failed = 0
        self._rejected = {}
        self._since = self._now()
        await self._changed()

    def snapshot(self) -> dict[str, object]:
        """Return the counts as a new JSON-ready dict.

        Shape: ``{"kept": int, "rejected": {validator_name: int}, "failed": int,
        "since": ISO 8601 UTC}``. Validators that have rejected nothing are absent
        from ``rejected``.
        """
        return {
            "kept": self._kept,
            "rejected": dict(sorted(self._rejected.items())),
            "failed": self._failed,
            "since": self._since.astimezone(UTC).isoformat(),
        }

    async def _changed(self) -> None:
        """Give the new snapshot to the listener; log, never raise, if it fails."""
        if self._on_change is None:
            return
        try:
            await self._on_change(self.snapshot())
        except Exception:
            logger.warning("Reading-count listener failed; counting continues", exc_info=True)
