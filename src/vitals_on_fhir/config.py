# SPDX-License-Identifier: AGPL-3.0-or-later
"""Typed application settings loaded from environment variables and YAML.

All configuration is loaded once at startup (in ``cli.py``) and passed
explicitly to every component that needs it.  No module-level global config
object; no mutation after startup.

Configuration sources, highest priority first:

1. constructor keyword arguments (``init``),
2. environment variables (the ``VOF_`` prefix),
3. a ``.env`` file (same ``VOF_`` prefix),
4. a ``config.yaml`` file whose keys are :class:`Settings` field names
   (``hr_min``, ``timezone``, ...), *not* ``VOF_``-prefixed,
5. the built-in field defaults.

The ``config.yaml`` tier is always part of the precedence chain; when the file
is absent it simply contributes nothing (a no-op), exactly as ``.env`` does when
no ``.env`` file exists.  Unknown keys from any source are rejected at startup
(``extra = "forbid"``), and so is a ``config.yaml`` whose top level is not a
mapping, or a config path that is a directory, each naming the path (FR-CFG-3).
"""

from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    YamlConfigSettingsSource,
)

DEFAULT_CONFIG_PATH = Path("config.yaml")
"""Default ``config.yaml`` location: the process working directory (repo root)."""


def resolve_timezone(name: str) -> ZoneInfo | None:
    """Resolve a ``timezone`` setting to a ``tzinfo``, or ``None`` for host-local.

    ``"local"`` returns ``None`` (signalling "use the host's local zone", the
    default behaviour).  Any other value is treated as an IANA zone name (e.g.
    ``"UTC"`` or ``"America/Phoenix"``) and resolved to a :class:`zoneinfo.ZoneInfo`.
    An unresolvable value raises :class:`ValueError` naming the offending value.
    """
    if name == "local":
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"Invalid timezone setting: {name!r}") from exc


class ConfigFileError(ValueError):
    """A ``config.yaml`` that cannot be used as settings; the message names the file."""


class _MappingYamlSource(YamlConfigSettingsSource):
    """The YAML settings tier, refusing a file whose top level is not a mapping.

    ``pydantic-settings`` passes whatever the document holds to ``dict.update``:
    a list or scalar fails with a message naming neither the file nor the
    problem, and a list of pairs (``- [hr_min, 5]``) is silently accepted.
    """

    def _read_file(self, file_path: Path | Traversable) -> dict[str, Any]:
        data: object = super()._read_file(file_path)
        if not isinstance(data, dict):
            raise ConfigFileError(
                f"Config file {file_path} must be a mapping of setting names to values "
                f"(for example 'hr_min: 40'), not a {type(data).__name__}"
            )
        return data


class Settings(BaseSettings):
    """Application settings sourced from CLI init, env (``VOF_`` prefix), and YAML.

    Instantiate once in ``cli.py`` and pass to components explicitly.
    Never log the ``api_token`` field at any level.
    """

    model_config = SettingsConfigDict(
        env_prefix="VOF_",
        extra="forbid",
        env_file=".env",
        env_file_encoding="utf-8",
    )

    # Bearer token for the API and dashboard, supplied via VOF_API_TOKEN.  When
    # it is missing (or empty) the service may only run in demo mode, below.
    api_token: str | None = None

    # Demo mode: with no api_token, run a mock adapter with authentication
    # switched off instead of refusing to start.  A real device always needs
    # a token; cli.py enforces both rules at startup.
    demo_mode: bool = True

    # Network
    host: str = "127.0.0.1"
    port: int = 8000

    # Device
    adapter: str = "mock"
    device_name: str | None = None
    # The user to record on a multi-user cuff or scale (ADR-0004). 0xFF means
    # "unknown user" in the Bluetooth specs, so it cannot be chosen.
    device_user_id: int | None = Field(default=None, ge=0, le=254)

    # Every mock adapter: seconds between simulated readings.  The heart-rate
    # rhythm itself is chosen from the dashboard, not configured.
    mock_interval: float = Field(default=1.0, gt=0)

    # Validation bounds — heart rate (bpm)
    hr_min: float = 20.0
    hr_max: float = 250.0

    # Validation bounds — blood pressure components (mmHg)
    bp_systolic_min: float = 50.0
    bp_systolic_max: float = 250.0
    bp_diastolic_min: float = 30.0
    bp_diastolic_max: float = 150.0

    # Validation bounds — oxygen saturation (%)
    spo2_min: float = 70.0
    spo2_max: float = 100.0

    # Validation bounds — body temperature (Cel); physical-plausibility, not clinical
    temp_min: float = 10.0
    temp_max: float = 47.0

    # Validation bounds — body weight (kg); physical-plausibility, not clinical
    weight_min: float = 2.0
    weight_max: float = 650.0

    # Storage
    patient_id: str = "local-patient"
    store_max: int = 10000

    # Device-timestamp interpretation (FR-CFG-4).
    # "local" preserves today's host-local behaviour; an explicit zone name
    # (e.g. "UTC" or "America/Phoenix") interprets a device's zoneless
    # timestamp as being in that zone.
    timezone: str = "local"

    # FHIR date search: the zone of a ``date`` search value that has no UTC
    # offset (e.g. ``date=2026-10-07``). "UTC" (the default) gives the same
    # results on every host; "local" uses the host's zone, as FHIR suggests;
    # or an IANA name like "America/Phoenix".
    search_timezone: str = "UTC"

    # Runtime ``config.yaml`` path, chosen by the composition root and threaded
    # into the YAML source below.  Not a settings field; carried on the class so
    # the ``settings_customise_sources`` classmethod can read it.
    _yaml_path: Path = DEFAULT_CONFIG_PATH

    def __init__(self, _yaml_path: Path | str = DEFAULT_CONFIG_PATH, **kwargs: Any) -> None:
        """Construct settings, reading YAML from ``_yaml_path`` (default ``config.yaml``).

        ``_yaml_path`` selects which file the YAML tier reads; it is not itself a
        settings field.  When the file is absent the YAML tier contributes nothing.

        Raises:
            ConfigFileError: If ``_yaml_path`` is a directory, or the file's top
                level is not a mapping.
        """
        path = Path(_yaml_path)
        if path.is_dir():
            raise ConfigFileError(f"Config path {path} is a directory, not a YAML file")
        type(self)._yaml_path = path
        super().__init__(**kwargs)

    @field_validator("api_token", "device_name")
    @classmethod
    def _empty_is_unset(cls, value: str | None) -> str | None:
        """Treat an empty value (``VOF_API_TOKEN=``, ``VOF_DEVICE_NAME=``) as unset."""
        return value or None

    @field_validator("device_user_id", mode="before")
    @classmethod
    def _empty_user_id_is_unset(cls, value: object) -> object:
        """Treat an empty ``VOF_DEVICE_USER_ID=`` as unset."""
        return None if value == "" else value

    @field_validator("timezone", "search_timezone")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        """Fail at construction if a zone setting is neither ``local`` nor resolvable."""
        resolve_timezone(value)
        return value

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Order sources so YAML sits below env/dotenv but above field defaults.

        First entry = highest priority: init kwargs > env > ``.env`` >
        ``config.yaml`` > field defaults (FR-CFG-2).
        """
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            _MappingYamlSource(settings_cls, yaml_file=cls._yaml_path),
        )
