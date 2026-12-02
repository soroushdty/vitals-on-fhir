# SPDX-License-Identifier: AGPL-3.0-or-later
"""Settings the dashboard shows and changes, and how they are saved (ADR-0008).

This module knows which :class:`~vitals_on_fhir.config.Settings` fields the
dashboard may change, where each value comes from, how to check a set of
changes, and how to write them into ``config.yaml`` without disturbing the
rest of the file. Applying the changes to the running service is the
composition root's job (``cli.py``).

The API token is never described or changed here: :func:`describe` reports
only whether one is set (ADR-0008 decision 4).

Allowed imports: stdlib, ``pydantic``, ``yaml``, ``dotenv`` and
:mod:`vitals_on_fhir.config`. Must NOT import ``cli``.
"""

from __future__ import annotations

import ipaddress
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from dotenv import dotenv_values
from pydantic import ValidationError

from vitals_on_fhir.config import Settings

#: Adapters that produce simulated data, the only ones demo mode runs.
MOCK_ADAPTERS = frozenset(
    {"mock", "mock-bp", "mock-bp-backlog", "mock-spo2", "mock-temp", "mock-weight"}
)

#: Adapters that read a real device and so need a token.
REAL_ADAPTERS = frozenset({"miband10", "bp", "spo2", "temp", "weight"})

#: Settings that change how the device is reached or read. Saving a new value
#: for any of them reconnects the device.
DEVICE_FIELDS = ("adapter", "device_name", "device_user_id", "mock_interval", "timezone")

#: Each plausible range as (lowest, highest).
RANGE_PAIRS = (
    ("hr_min", "hr_max"),
    ("bp_systolic_min", "bp_systolic_max"),
    ("bp_diastolic_min", "bp_diastolic_max"),
    ("spo2_min", "spo2_max"),
    ("temp_min", "temp_max"),
    ("weight_min", "weight_max"),
)

#: Settings the dashboard may change.
EDITABLE_FIELDS = (
    *DEVICE_FIELDS[:4],
    *(name for pair in RANGE_PAIRS for name in pair),
    "timezone",
    "search_timezone",
)

#: Settings the dashboard shows but does not change (ADR-0008 decision 3).
READ_ONLY_FIELDS = ("patient_id", "store_max", "host", "port", "demo_mode")

#: Never shown and never changed from the dashboard.
SECRET_FIELDS = ("api_token",)

#: Command-line arguments that set a field, by field name.
CLI_ARGUMENTS = {"adapter": "--adapter", "demo_mode": "--demo / --no-demo"}

_ADDED_HEADING = "# Saved from the dashboard's Settings page"

_HEADER = (
    "# vitals-on-fhir settings. Keys are Settings field names; see\n"
    "# config.yaml.example for every key and what it does. The access token\n"
    "# does not belong here: keep it in .env or the environment (VOF_API_TOKEN).\n"
)


@dataclass(frozen=True)
class Source:
    """Where a setting's value comes from.

    ``kind`` is ``"default"``, ``"config"``, ``"env"`` (the environment or
    ``.env``) or ``"cli"``. ``name`` is the variable or argument that sets it,
    for ``"env"`` and ``"cli"``.
    """

    kind: str
    name: str | None = None

    @property
    def locked(self) -> bool:
        """Whether something above ``config.yaml`` sets this value."""
        return self.kind in ("env", "cli")


class SettingsChangeError(ValueError):
    """Changes that cannot be saved, with a reason for each field."""

    def __init__(self, errors: Mapping[str, str]) -> None:
        """Keep *errors*, which map a field name to why it was refused."""
        self.errors = dict(errors)
        super().__init__("; ".join(f"{k}: {v}" for k, v in self.errors.items()))


class SettingsRefusedError(Exception):
    """Saving is not possible at all; ``status`` is the HTTP status to answer."""

    def __init__(self, message: str, status: int = 409) -> None:
        """Keep the *message* shown to the user and the HTTP *status*."""
        self.status = status
        super().__init__(message)


def is_loopback(host: str) -> bool:
    """Return whether *host* (a ``host`` setting) only accepts this computer."""
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def _env_names(field: str, environ: Mapping[str, str | None]) -> str | None:
    """Return the ``VOF_`` variable in *environ* that sets *field*, if any.

    ``pydantic-settings`` matches names without regard to case, so this does too.
    """
    wanted = f"VOF_{field}".upper()
    for key in environ:
        if key.upper() == wanted:
            return key
    return None


def read_config_file(path: Path) -> dict[str, Any]:
    """Return the mapping in ``config.yaml`` at *path*, or ``{}`` if it is absent."""
    if not path.is_file():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def field_sources(
    config_path: Path,
    *,
    cli_fields: Mapping[str, str] | None = None,
    environ: Mapping[str, str] | None = None,
    env_file: Path = Path(".env"),
) -> dict[str, Source]:
    """Return where every shown setting's value comes from.

    Follows the precedence of :class:`Settings`: command line, then the
    environment, then ``.env``, then ``config.yaml``, then the default.

    Args:
        config_path: The ``config.yaml`` the service reads.
        cli_fields: Fields set on the command line, mapped to the argument.
        environ: The process environment (defaults to :data:`os.environ`).
        env_file: The ``.env`` file :class:`Settings` reads.
    """
    environ = os.environ if environ is None else environ
    dotenv = dotenv_values(env_file) if env_file.is_file() else {}
    in_file = read_config_file(config_path)
    cli_fields = cli_fields or {}

    sources: dict[str, Source] = {}
    for field in (*EDITABLE_FIELDS, *READ_ONLY_FIELDS, *SECRET_FIELDS):
        if field in cli_fields:
            sources[field] = Source("cli", cli_fields[field])
        elif (name := _env_names(field, environ)) or (name := _env_names(field, dotenv)):
            sources[field] = Source("env", name)
        elif field in in_file:
            sources[field] = Source("config")
        else:
            sources[field] = Source("default")
    return sources


def is_writable(path: Path) -> bool:
    """Return whether *path* can be written, or created when it does not exist."""
    if path.exists():
        return path.is_file() and os.access(path, os.W_OK)
    parent = path.parent if str(path.parent) else Path(".")
    return os.access(parent, os.W_OK)


def describe(
    settings: Settings,
    sources: Mapping[str, Source],
    *,
    config_path: Path,
    writable: bool,
    save_blocked: str | None = None,
) -> dict[str, Any]:
    """Return what ``GET /settings`` answers: every shown setting, never the token.

    Args:
        settings: The settings in effect (with command-line values applied).
        sources: Where each value comes from (:func:`field_sources`).
        config_path: The ``config.yaml`` the service reads.
        writable: Whether that file can be written.
        save_blocked: Why saving is refused even with a writable file, if it is.
    """
    fields: dict[str, Any] = {}
    for name in (*EDITABLE_FIELDS, *READ_ONLY_FIELDS):
        source = sources.get(name, Source("default"))
        fields[name] = {
            "value": getattr(settings, name),
            "source": source.kind,
            "set_by": source.name,
            "editable": name in EDITABLE_FIELDS and not source.locked,
        }
    token_source = sources.get("api_token", Source("default"))
    return {
        "config_path": str(config_path.resolve()),
        "config_exists": config_path.is_file(),
        "writable": writable,
        "save_blocked": save_blocked,
        "fields": fields,
        "token": {
            "set": settings.api_token is not None,
            "set_by": token_source.name if token_source.kind == "env" else None,
        },
        "mock_adapters": sorted(MOCK_ADAPTERS),
        "real_adapters": sorted(REAL_ADAPTERS),
    }


def check_changes(
    current: Settings,
    changes: Mapping[str, object],
    sources: Mapping[str, Source],
) -> Settings:
    """Return *current* with *changes* applied, or raise if any change is refused.

    The same rules as at startup apply (field types, bounds, time zones, a real
    device needs a token), plus lowest below highest for every range. Fields
    that are not editable, or that the environment or command line sets, are
    refused by name.

    Raises:
        SettingsChangeError: Naming each refused field and why.
    """
    errors: dict[str, str] = {}
    for name in changes:
        if name in SECRET_FIELDS:
            errors[name] = "The access token cannot be changed here."
        elif name in READ_ONLY_FIELDS:
            errors[name] = "This setting is changed in config.yaml, followed by a restart."
        elif name not in EDITABLE_FIELDS:
            errors[name] = "Not a setting."
        elif (source := sources.get(name)) is not None and source.locked:
            errors[name] = f"Set by {source.name}, which wins over config.yaml."

    # Check the rest too, so every problem is reported at once.
    data = current.model_dump()
    data.update({name: value for name, value in changes.items() if name not in errors})
    try:
        updated = Settings.model_validate(data)
    except ValidationError as exc:
        for error in exc.errors():
            field = str(error["loc"][0]) if error["loc"] else "settings"
            errors.setdefault(field, _field_message(field, error["msg"]))
        raise SettingsChangeError(errors) from None

    for low, high in RANGE_PAIRS:
        if getattr(updated, low) >= getattr(updated, high):
            errors[low] = "The lowest value must be below the highest."
    adapter = updated.adapter
    if adapter not in MOCK_ADAPTERS and adapter not in REAL_ADAPTERS and "." not in adapter:
        errors["adapter"] = f"Unknown adapter '{adapter}'."
    elif updated.api_token is None and adapter not in MOCK_ADAPTERS:
        errors["adapter"] = "A real device needs an access token (VOF_API_TOKEN)."
    if errors:
        raise SettingsChangeError(errors)
    return updated


def _field_message(field: str, message: str) -> str:
    """Turn a pydantic message about *field* into a sentence for the page."""
    if field in ("timezone", "search_timezone"):
        return "Not a time zone this computer knows: use local, UTC or a name like Europe/London."
    return _plain_message(message)


def _plain_message(message: str) -> str:
    """Turn a pydantic message into a sentence for the page."""
    message = message.removeprefix("Value error, ")
    return message[:1].upper() + message[1:] + ("" if message.endswith(".") else ".")


def _yaml_scalar(value: object) -> str:
    """Return *value* as one line of YAML (a whole float is written as an integer)."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(yaml.safe_dump(value, default_flow_style=True, allow_unicode=True))
    return text.removesuffix("\n").removesuffix("\n...").strip()


def _key_line(key: str) -> re.Pattern[str]:
    """Match a top-level ``key: value`` line, keeping any trailing comment."""
    return re.compile(rf"^{re.escape(key)}[ \t]*:(?P<rest>.*)$")


def _trailing_comment(rest: str) -> str:
    """Return the `` # comment`` after a plain value, or ``""``."""
    if "'" in rest or '"' in rest:
        return ""
    found = re.search(r"[ \t]+#.*$", rest)
    return found.group(0) if found else ""


def updated_text(text: str, changes: Mapping[str, object]) -> str:
    """Return *text* (a ``config.yaml``) with *changes* written into it.

    A key already on its own top-level line gets its value replaced there,
    keeping a trailing comment. Any other key is added at the end. Nothing else
    in the file changes.

    Raises:
        SettingsChangeError: If the result would not read back with exactly
            the values written.
    """
    lines = text.splitlines()
    added: list[str] = []
    for key, value in changes.items():
        pattern = _key_line(key)
        scalar = _yaml_scalar(value)
        for index, line in enumerate(lines):
            match = pattern.match(line)
            if match:
                lines[index] = f"{key}: {scalar}{_trailing_comment(match.group('rest'))}"
                break
        else:
            added.append(f"{key}: {scalar}")
    if added:
        if not text.strip():
            lines = _HEADER.splitlines()
        # One heading for what the page adds, followed by every later key.
        if _ADDED_HEADING not in lines:
            if lines and lines[-1].strip():
                lines.append("")
            lines.append(_ADDED_HEADING)
        lines.extend(added)
    result = "\n".join(lines) + "\n"

    try:
        parsed = yaml.safe_load(result)
    except yaml.YAMLError:
        parsed = None
    if not isinstance(parsed, dict) or any(
        parsed.get(key) != yaml.safe_load(_yaml_scalar(value)) for key, value in changes.items()
    ):
        raise SettingsChangeError(
            {"settings": "config.yaml is laid out in a way this page cannot change safely."}
        )
    return result


def save_changes(path: Path, changes: Mapping[str, object]) -> None:
    """Write *changes* into the ``config.yaml`` at *path*, creating it if needed.

    The file is written in place, not replaced, so a file mounted into a
    container keeps working.

    Raises:
        SettingsChangeError: See :func:`updated_text`.
        OSError: If the file cannot be written.
    """
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    path.write_text(updated_text(text, changes), encoding="utf-8")
