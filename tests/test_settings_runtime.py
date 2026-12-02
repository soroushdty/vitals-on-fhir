# SPDX-License-Identifier: AGPL-3.0-or-later
"""Saving settings from the dashboard applies them to the running service (ADR-0008).

Drives ``cli._Runtime`` directly with the simulated adapters: no server is
started and no Bluetooth is used.
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from vitals_on_fhir import cli
from vitals_on_fhir.adapters import MockAdapter, MockBloodPressureAdapter
from vitals_on_fhir.api import AnonymousAuthenticator, StaticTokenAuthenticator
from vitals_on_fhir.config import Settings
from vitals_on_fhir.dashboard import DashboardBroadcaster
from vitals_on_fhir.pipeline import ReadingCounts
from vitals_on_fhir.settings_editor import SettingsChangeError, SettingsRefusedError
from vitals_on_fhir.store import InMemoryObservationStore
from vitals_on_fhir.vitals import HeartRate

_TOKEN = "test-token-do-not-use"


@pytest.fixture(autouse=True)
def _isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run in an empty folder with no ``VOF_`` variables, so a local ``.env`` cannot leak in."""
    monkeypatch.chdir(tmp_path)
    for name in list(os.environ):
        if name.upper().startswith("VOF_"):
            monkeypatch.delenv(name)


def _runtime(
    tmp_path: Path,
    *,
    token: str | None = None,
    host: str = "127.0.0.1",
    config: str | None = "hr_min: 30  # athletes\n",
    cli_fields: dict[str, str] | None = None,
) -> cli._Runtime:
    path = tmp_path / "config.yaml"
    if config is not None:
        path.write_text(config)
    settings = Settings(_yaml_path=path, api_token=token, host=host)
    broadcaster = DashboardBroadcaster()
    return cli._Runtime(
        settings,
        settings.adapter,
        StaticTokenAuthenticator(token) if token else AnonymousAuthenticator(),
        store=InMemoryObservationStore(10),
        broadcaster=broadcaster,
        counts=ReadingCounts(on_change=broadcaster.on_counts),
        patient_ref="Patient/local-patient",
        config_path=path,
        cli_fields=cli_fields or {},
    )


def _run(body: Callable[[], Awaitable[Any]]) -> Any:
    return asyncio.run(body())


def _hr(value: float) -> HeartRate:
    return HeartRate(
        effective=datetime(2026, 12, 2, 12, 0, tzinfo=UTC),
        device_id="dev",
        value=value,
        sensor_contact=True,
    )


def test_a_range_change_applies_to_the_next_reading_without_reconnecting(tmp_path: Path) -> None:
    """The adapter stays; the new chain rejects a reading the old one kept."""
    runtime = _runtime(tmp_path)
    adapter = runtime.adapter
    assert runtime._orchestrator._validator_chain.run(_hr(210)).accepted

    answer = _run(lambda: runtime.apply({"hr_max": 200}))

    assert runtime.adapter is adapter
    assert not runtime._orchestrator._validator_chain.run(_hr(210)).accepted
    assert answer["fields"]["hr_max"] == {
        "value": 200.0,
        "source": "config",
        "set_by": None,
        "editable": True,
    }
    assert (tmp_path / "config.yaml").read_text() == (
        "hr_min: 30  # athletes\n\n# Saved from the dashboard's Settings page\nhr_max: 200\n"
    )


def test_a_device_change_replaces_the_adapter_and_keeps_the_old_device(tmp_path: Path) -> None:
    """The new adapter acquires; the old Device still resolves; scenarios go with the mock."""
    runtime = _runtime(tmp_path)
    old_id = str(runtime.device().id)
    assert runtime.scenario_control() is not None

    async def body() -> None:
        await runtime.apply({"adapter": "mock-bp"})
        assert runtime._task is not None and not runtime._task.done()
        await runtime._stop()

    _run(body)

    assert isinstance(runtime.adapter, MockBloodPressureAdapter)
    assert old_id in runtime.earlier_devices()
    assert str(runtime.device().id) != old_id
    assert runtime.scenario_control() is None
    assert "adapter: mock-bp\n" in (tmp_path / "config.yaml").read_text()


def test_the_search_zone_applies_to_the_next_search(tmp_path: Path) -> None:
    """The API reads the zone from the runtime on every search."""
    runtime = _runtime(tmp_path)

    _run(lambda: runtime.apply({"search_timezone": "America/Phoenix"}))

    assert runtime.search_timezone == ZoneInfo("America/Phoenix")


def test_a_refused_change_saves_and_applies_nothing(tmp_path: Path) -> None:
    """Without a token a real device is refused; the file and the adapter stay as they were."""
    runtime = _runtime(tmp_path)
    before = (tmp_path / "config.yaml").read_text()

    with pytest.raises(SettingsChangeError) as caught:
        _run(lambda: runtime.apply({"adapter": "bp", "hr_max": 200}))

    assert "adapter" in caught.value.errors
    assert isinstance(runtime.adapter, MockAdapter)
    assert runtime.settings.hr_max == 250.0
    assert (tmp_path / "config.yaml").read_text() == before


def test_an_adapter_that_cannot_be_built_leaves_the_file_alone(tmp_path: Path) -> None:
    """A third-party class path that does not import is refused before anything is written."""
    runtime = _runtime(tmp_path, token=_TOKEN)
    before = (tmp_path / "config.yaml").read_text()

    with pytest.raises(SettingsChangeError) as caught:
        _run(lambda: runtime.apply({"adapter": "no_such_package.module.Adapter"}))

    assert "Could not import" in caught.value.errors["adapter"]
    assert (tmp_path / "config.yaml").read_text() == before


def test_a_command_line_adapter_is_locked(tmp_path: Path) -> None:
    """--adapter wins over the file, so the page cannot change it."""
    runtime = _runtime(tmp_path, cli_fields={"adapter": "--adapter"})

    with pytest.raises(SettingsChangeError) as caught:
        _run(lambda: runtime.apply({"adapter": "mock-bp"}))

    assert "--adapter" in caught.value.errors["adapter"]
    assert runtime.describe()["fields"]["adapter"]["editable"] is False


def test_demo_mode_beyond_this_computer_cannot_save(tmp_path: Path) -> None:
    """With no token on a network address, saving is refused (403) and the page says why."""
    runtime = _runtime(tmp_path, host="0.0.0.0")

    with pytest.raises(SettingsRefusedError) as caught:
        _run(lambda: runtime.apply({"hr_max": 200}))

    assert caught.value.status == 403
    assert "0.0.0.0" in (runtime.describe()["save_blocked"] or "")
    assert runtime.settings.hr_max == 250.0


def test_a_token_allows_saving_on_any_address(tmp_path: Path) -> None:
    """The token protects the endpoint, so the address does not matter."""
    runtime = _runtime(tmp_path, token=_TOKEN, host="0.0.0.0")

    _run(lambda: runtime.apply({"hr_max": 200}))

    assert runtime.settings.hr_max == 200.0
    assert runtime.describe()["save_blocked"] is None


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write a read-only file")
def test_a_read_only_file_saves_and_applies_nothing(tmp_path: Path) -> None:
    """A config.yaml mounted read-only: 409, and the setting stays as it was."""
    runtime = _runtime(tmp_path)
    (tmp_path / "config.yaml").chmod(0o444)
    try:
        assert runtime.describe()["writable"] is False
        with pytest.raises(SettingsRefusedError) as caught:
            _run(lambda: runtime.apply({"hr_max": 200}))
    finally:
        (tmp_path / "config.yaml").chmod(0o644)

    assert caught.value.status == 409
    assert runtime.settings.hr_max == 250.0


def test_saving_nothing_new_writes_nothing(tmp_path: Path) -> None:
    """A value equal to the current one is not written, and no file is created."""
    runtime = _runtime(tmp_path, config=None)

    _run(lambda: runtime.apply({"hr_max": 250}))

    assert not (tmp_path / "config.yaml").exists()


def test_the_description_never_contains_the_token(tmp_path: Path) -> None:
    """GET /settings says only that a token is set."""
    runtime = _runtime(tmp_path, token=_TOKEN)

    answer = runtime.describe()

    assert _TOKEN not in json.dumps(answer)
    assert answer["token"]["set"] is True


def test_run_acquires_until_cancelled_then_disconnects(tmp_path: Path) -> None:
    """Shutting down cancels acquisition and disconnects the adapter."""
    runtime = _runtime(tmp_path)

    async def body() -> None:
        task = asyncio.create_task(runtime.run())
        await asyncio.sleep(0.05)
        assert runtime._task is not None
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    _run(body)

    assert runtime._task is None
