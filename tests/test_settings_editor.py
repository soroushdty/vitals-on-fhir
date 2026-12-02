# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the Settings page shows, what it accepts, and how it writes ``config.yaml`` (ADR-0008)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import yaml

from vitals_on_fhir.config import Settings
from vitals_on_fhir.settings_editor import (
    EDITABLE_FIELDS,
    READ_ONLY_FIELDS,
    SettingsChangeError,
    Source,
    check_changes,
    describe,
    field_sources,
    is_loopback,
    is_writable,
    save_changes,
    updated_text,
)

_TOKEN = "test-token-do-not-use"


@pytest.fixture(autouse=True)
def _isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run in an empty folder with no ``VOF_`` variables, so a local ``.env`` cannot leak in."""
    monkeypatch.chdir(tmp_path)
    for name in list(os.environ):
        if name.upper().startswith("VOF_"):
            monkeypatch.delenv(name)


def _settings(tmp_path: Path, **kwargs: object) -> Settings:
    return Settings(_yaml_path=tmp_path / "config.yaml", **kwargs)


def _no_sources() -> dict[str, Source]:
    return {name: Source("default") for name in (*EDITABLE_FIELDS, *READ_ONLY_FIELDS)}


# --- where each value comes from ------------------------------------------------


def test_sources_follow_the_settings_precedence(tmp_path: Path) -> None:
    """Command line, then the environment, then .env, then config.yaml, then the default."""
    config = tmp_path / "config.yaml"
    config.write_text("hr_min: 30\nhr_max: 200\nspo2_min: 80\nadapter: mock-bp\n")
    env_file = tmp_path / ".env"
    env_file.write_text("VOF_HR_MAX=210\nVOF_API_TOKEN=x\n")

    sources = field_sources(
        config,
        cli_fields={"adapter": "--adapter"},
        environ={"vof_spo2_min": "85"},
        env_file=env_file,
    )

    assert sources["adapter"] == Source("cli", "--adapter")
    assert sources["spo2_min"] == Source("env", "vof_spo2_min")  # any case, like pydantic-settings
    assert sources["hr_max"] == Source("env", "VOF_HR_MAX")
    assert sources["hr_min"] == Source("config")
    assert sources["temp_max"] == Source("default")
    assert sources["api_token"] == Source("env", "VOF_API_TOKEN")
    assert sources["hr_max"].locked and not sources["hr_min"].locked


def test_a_missing_config_file_contributes_nothing(tmp_path: Path) -> None:
    """With no config.yaml, every value not set elsewhere is the default."""
    sources = field_sources(tmp_path / "config.yaml", environ={}, env_file=tmp_path / ".env")

    assert {source.kind for source in sources.values()} == {"default"}


# --- what GET /settings answers ---------------------------------------------------


def test_describe_never_contains_the_token(tmp_path: Path) -> None:
    """Only whether a token is set, and by which variable: never the value (ADR-0008 decision 4)."""
    settings = _settings(tmp_path, api_token=_TOKEN)
    sources = {**_no_sources(), "api_token": Source("env", "VOF_API_TOKEN")}

    answer = describe(settings, sources, config_path=tmp_path / "config.yaml", writable=True)

    assert _TOKEN not in json.dumps(answer)
    assert "api_token" not in answer["fields"]
    assert answer["token"] == {"set": True, "set_by": "VOF_API_TOKEN"}


def test_describe_marks_read_only_and_locked_fields(tmp_path: Path) -> None:
    """Storage, network and demo mode are shown but never editable; a locked field is not either."""
    sources = {**_no_sources(), "hr_max": Source("env", "VOF_HR_MAX")}

    fields = describe(
        _settings(tmp_path), sources, config_path=tmp_path / "config.yaml", writable=True
    )["fields"]

    for name in READ_ONLY_FIELDS:
        assert fields[name]["editable"] is False
    assert fields["hr_max"] == {
        "value": 250.0,
        "source": "env",
        "set_by": "VOF_HR_MAX",
        "editable": False,
    }
    assert fields["hr_min"]["editable"] is True


# --- which changes are accepted -----------------------------------------------------


def test_valid_changes_are_converted_like_at_startup(tmp_path: Path) -> None:
    """Text from the page becomes typed values; an empty name or user means unset."""
    updated = check_changes(
        _settings(tmp_path, device_name="Band"),
        {"hr_max": "220", "timezone": "America/Phoenix", "device_name": "", "mock_interval": 0.5},
        _no_sources(),
    )

    assert updated.hr_max == 220.0
    assert updated.timezone == "America/Phoenix"
    assert updated.device_name is None
    assert updated.mock_interval == 0.5


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"hr_min": 300}, "hr_min"),  # above the highest
        ({"bp_systolic_max": 50}, "bp_systolic_min"),  # equal to the lowest
        ({"timezone": "Mars/Base"}, "timezone"),
        ({"search_timezone": "nowhere"}, "search_timezone"),
        ({"device_user_id": 255}, "device_user_id"),
        ({"mock_interval": 0}, "mock_interval"),
        ({"hr_max": "lots"}, "hr_max"),
        ({"adapter": "no-such-adapter"}, "adapter"),
        ({"adapter": "bp"}, "adapter"),  # a real device needs a token
        ({"adapter": "some.package.Adapter"}, "adapter"),  # so does a third-party one
    ],
)
def test_invalid_changes_are_refused_by_field(
    tmp_path: Path, changes: dict[str, object], field: str
) -> None:
    """Each refusal names the field and says why."""
    with pytest.raises(SettingsChangeError) as caught:
        check_changes(_settings(tmp_path), changes, _no_sources())

    assert field in caught.value.errors
    assert caught.value.errors[field]


def test_a_real_device_is_accepted_with_a_token(tmp_path: Path) -> None:
    """With a token set, the real adapters can be chosen."""
    updated = check_changes(_settings(tmp_path, api_token=_TOKEN), {"adapter": "bp"}, _no_sources())

    assert updated.adapter == "bp"


@pytest.mark.parametrize("field", ["api_token", "host", "port", "demo_mode", "patient_id", "nope"])
def test_fields_the_page_may_not_change_are_refused(tmp_path: Path, field: str) -> None:
    """The token, storage, network and demo mode, and unknown names, cannot be changed here."""
    with pytest.raises(SettingsChangeError) as caught:
        check_changes(_settings(tmp_path), {field: "x"}, _no_sources())

    assert list(caught.value.errors) == [field]


def test_a_field_set_by_the_environment_is_refused_by_name(tmp_path: Path) -> None:
    """Saving it to config.yaml would change nothing, so the page refuses and says why."""
    sources = {**_no_sources(), "hr_max": Source("env", "VOF_HR_MAX")}

    with pytest.raises(SettingsChangeError) as caught:
        check_changes(_settings(tmp_path), {"hr_max": 200}, sources)

    assert "VOF_HR_MAX" in caught.value.errors["hr_max"]


def test_every_problem_is_reported_at_once(tmp_path: Path) -> None:
    """A locked field does not hide an invalid one."""
    sources = {**_no_sources(), "mock_interval": Source("env", "VOF_MOCK_INTERVAL")}

    with pytest.raises(SettingsChangeError) as caught:
        check_changes(
            _settings(tmp_path),
            {"mock_interval": 2, "api_token": "x", "timezone": "Mars/Base"},
            sources,
        )

    assert set(caught.value.errors) == {"mock_interval", "api_token", "timezone"}


# --- writing config.yaml ----------------------------------------------------------


def test_a_key_on_its_own_line_is_changed_in_place_keeping_comments() -> None:
    """Only the value changes; the comment after it, and every other line, stay."""
    text = "# My settings\n\nhr_max: 250   # athletes\n# timezone: local\ntimezone: local\n"

    result = updated_text(text, {"hr_max": 220.0, "timezone": "America/Phoenix"})

    assert result == (
        "# My settings\n\nhr_max: 220   # athletes\n# timezone: local\ntimezone: America/Phoenix\n"
    )


def test_new_keys_go_at_the_end_under_one_heading() -> None:
    """Keys not in the file are added after a heading, which a later save reuses."""
    first = updated_text("hr_min: 30\n", {"hr_max": 220.0, "device_name": None})
    second = updated_text(first, {"spo2_min": 80.0})

    assert first == (
        "hr_min: 30\n\n# Saved from the dashboard's Settings page\nhr_max: 220\ndevice_name: null\n"
    )
    assert second.count("# Saved from the dashboard's Settings page") == 1
    assert second.endswith("device_name: null\nspo2_min: 80\n")
    assert yaml.safe_load(second) == {
        "hr_min": 30,
        "hr_max": 220,
        "device_name": None,
        "spo2_min": 80,
    }


def test_strings_that_yaml_would_misread_are_quoted() -> None:
    """A name such as "on" or "123" stays a string when read back."""
    result = updated_text("", {"device_name": "on", "timezone": "UTC"})

    assert yaml.safe_load(result) == {"device_name": "on", "timezone": "UTC"}
    assert "VOF_API_TOKEN" in result  # the new file says where the token goes


def test_a_layout_the_page_cannot_change_safely_is_refused() -> None:
    """A value over several lines would be cut in two, so nothing is written."""
    text = "device_name: |\n  Smart Band\nhr_min: 30\n"

    with pytest.raises(SettingsChangeError) as caught:
        updated_text(text, {"device_name": "Other"})

    assert "settings" in caught.value.errors


def test_save_creates_the_file_and_settings_read_it_back(tmp_path: Path) -> None:
    """What the page saves is what the service reads at its next start."""
    path = tmp_path / "config.yaml"

    save_changes(path, {"hr_max": 220.0, "search_timezone": "America/Phoenix"})

    settings = Settings(_yaml_path=path)
    assert settings.hr_max == 220.0
    assert settings.search_timezone == "America/Phoenix"


def test_writable_depends_on_the_file_or_its_folder(tmp_path: Path) -> None:
    """A missing file is writable when its folder is; a read-only file is not."""
    path = tmp_path / "config.yaml"
    assert is_writable(path)

    path.write_text("hr_min: 30\n")
    path.chmod(0o444)
    try:
        if os.geteuid() != 0:  # root writes anything
            assert not is_writable(path)
    finally:
        path.chmod(0o644)


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("127.0.0.1", True),
        ("::1", True),
        ("localhost", True),
        ("0.0.0.0", False),
        ("10.0.0.2", False),
    ],
)
def test_loopback_addresses(host: str, expected: bool) -> None:
    """Only a loopback address keeps demo mode's settings page to this computer."""
    assert is_loopback(host) is expected
