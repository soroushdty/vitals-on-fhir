# SPDX-License-Identifier: AGPL-3.0-or-later
"""The app's icons are sized copies of the logo at the top of the README.

``tools/make_app_icons.py`` makes them and records, in each PNG, the SHA-256 of
the logo it was made from. These tests fail when a logo changes and the icons
were not made again, so the favicon and the desktop icon never drift from the
logo the README and the dashboard show.
"""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_STATIC = _ROOT / "src" / "vitals_on_fhir" / "dashboard" / "static"

_ICONS = [
    *(
        (_ROOT / "packaging" / "linux" / "icons" / f"vitals-on-fhir-{size}.png", size, "light")
        for size in (16, 24, 32, 48, 64, 128, 256, 512)
    ),
    *(
        (_STATIC / "icons" / f"icon-{theme}-{size}.png", size, theme)
        for theme in ("light", "dark")
        for size in (32, 192)
    ),
]


def _png(path: Path) -> tuple[int, int, dict[str, str]]:
    """Return a PNG's width, height and text chunks (stdlib only)."""
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"{path} is not a PNG"
    pos, size, text = 8, (0, 0), {}
    while pos < len(data):
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        kind, body = data[pos + 4 : pos + 8], data[pos + 8 : pos + 8 + length]
        if kind == b"IHDR":
            size = struct.unpack(">II", body[:8])
        elif kind == b"tEXt":
            key, _, value = body.partition(b"\0")
            text[key.decode("latin-1")] = value.decode("latin-1")
        pos += 12 + length
    return size[0], size[1], text


@pytest.mark.parametrize(("icon", "size", "theme"), _ICONS, ids=[p.name for p, _, _ in _ICONS])
def test_icon_is_a_square_copy_of_the_current_logo(icon: Path, size: int, theme: str) -> None:
    logo = _STATIC / f"logo-{theme}.webp"
    width, height, text = _png(icon)
    assert (width, height) == (size, size)
    assert text.get("Source") == logo.relative_to(_ROOT).as_posix()
    assert text.get("Source-SHA256") == hashlib.sha256(logo.read_bytes()).hexdigest(), (
        f"{icon.name} was made from an older {logo.name}: "
        "run tools/make_app_icons.py (see its docstring)"
    )


def test_favicon_is_the_logo_icon_for_each_theme() -> None:
    html = (_STATIC / "index.html").read_text(encoding="utf-8")
    for theme in ("light", "dark"):
        for size in (32, 192):
            link = (
                f'<link rel="icon" type="image/png" sizes="{size}x{size}" '
                f'href="icons/icon-{theme}-{size}.png" '
                f'media="(prefers-color-scheme: {theme})" />'
            )
            assert link in html
