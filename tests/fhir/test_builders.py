# SPDX-License-Identifier: AGPL-3.0-or-later
"""``build_device`` writes every ``Identifier.system`` as an absolute URI (#10, #42).

The HL7 FHIR validator reports a bare system such as ``mock`` as an error, so the
CI conformance job (``docs/conformance.md``) fails on it.
"""

from __future__ import annotations

import pytest

from vitals_on_fhir.fhir import build_device
from vitals_on_fhir.vitals import DeviceInfo

LOCAL = "https://github.com/soroushdty/vitals-on-fhir/identifier/"
BLUETOOTH = "http://hl7.org/fhir/sid/eui-48/bluetooth"


def _identifiers(identifiers: dict[str, str]) -> list[dict[str, str]]:
    device = build_device(DeviceInfo(manufacturer="m", model="x", identifiers=identifiers))
    dumped = device.model_dump(mode="json", exclude_none=True)
    result: list[dict[str, str]] = dumped.get("identifier", [])
    return result


@pytest.mark.parametrize("address", ["D9:AF:51:34:DC:33", "d9:af:51:34:dc:33", "D9-AF-51-34-DC-33"])
def test_bluetooth_mac_uses_the_phd_eui48_system(address: str) -> None:
    """A MAC address uses the PHD IG's Bluetooth EUI-48 system, as dashed upper-case hex."""
    assert _identifiers({"bluetooth_address": address}) == [
        {"system": BLUETOOTH, "value": "D9-AF-51-34-DC-33"}
    ]


def test_bluetooth_address_that_is_not_a_mac_stays_local() -> None:
    """macOS reports a UUID, not a MAC; it must not be labelled as an EUI-48."""
    uuid = "8F2C6A1E-3B4D-4E5F-9A0B-1C2D3E4F5A6B"
    assert _identifiers({"bluetooth_address": uuid}) == [
        {"system": f"{LOCAL}bluetooth_address", "value": uuid}
    ]


@pytest.mark.parametrize(
    ("key", "system"),
    [
        ("mock", f"{LOCAL}mock"),
        ("profile", f"{LOCAL}profile"),
        ("serial number", f"{LOCAL}serial%20number"),
    ],
)
def test_bare_keys_go_under_the_project_namespace(key: str, system: str) -> None:
    """A bare key becomes an absolute URI under the project's namespace."""
    assert _identifiers({key: "v"}) == [{"system": system, "value": "v"}]


@pytest.mark.parametrize("system", ["urn:oid:1.2.840.10004.1.1.1.0.0.1.0.0.1.2680", BLUETOOTH])
def test_absolute_uri_keys_are_kept(system: str) -> None:
    """An adapter that already names its system with a URI keeps it."""
    assert _identifiers({system: "v"}) == [{"system": system, "value": "v"}]


def test_no_identifiers_no_element() -> None:
    """A device without identifiers has no ``identifier`` element."""
    assert _identifiers({}) == []
