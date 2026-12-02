# SPDX-License-Identifier: AGPL-3.0-or-later
"""Make the app's icons from the logo at the top of the README and the dashboard.

The logo (``logo-light.webp``, and ``logo-dark.webp`` for dark themes) is the
one image everywhere; this writes square copies of it at the sizes each place
needs, so the icon is never a separate drawing that can drift from it:

- ``packaging/linux/icons/vitals-on-fhir-SIZE.png``: the desktop icon of the
  Linux packages (light logo), at the freedesktop sizes 16 to 512.
- ``src/vitals_on_fhir/dashboard/static/icons/icon-THEME-SIZE.png``: the
  dashboard's favicon, light and dark, at 32 (browser tab) and 192 (bookmarks,
  home screens).

Each copy is the logo cropped to its artwork, centred on a transparent square
with a small margin, and scaled down. Each records the SHA-256 of the logo it
was made from (PNG text ``Source-SHA256``); ``tests/test_app_icons.py`` fails
when a logo changes and the icons were not made again.

Run it after changing a logo (Pillow is not a project dependency)::

    uv run --no-project --with pillow python -I tools/make_app_icons.py
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from PIL import Image
from PIL.PngImagePlugin import PngInfo

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "vitals_on_fhir" / "dashboard" / "static"
LINUX_ICONS = ROOT / "packaging" / "linux" / "icons"
FAVICONS = STATIC / "icons"

#: freedesktop icon sizes for the Linux desktop icon.
LINUX_SIZES = (16, 24, 32, 48, 64, 128, 256, 512)
#: Favicon sizes: the browser tab, and bookmarks or home screens.
FAVICON_SIZES = (32, 192)
#: Margin around the artwork, as a fraction of the square's side.
MARGIN = 1 / 32
#: Alpha above which a pixel counts as artwork when cropping.
ALPHA_THRESHOLD = 8


def square(logo: Path) -> Image.Image:
    """Return *logo* cropped to its artwork and centred on a transparent square."""
    image = Image.open(logo).convert("RGBA")
    box = image.getchannel("A").point(lambda a: 255 if a > ALPHA_THRESHOLD else 0).getbbox()
    if box is None:
        raise SystemExit(f"{logo} is fully transparent")
    art = image.crop(box)
    side = round(max(art.size) / (1 - 2 * MARGIN))
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(art, ((side - art.width) // 2, (side - art.height) // 2))
    return canvas


def write(image: Image.Image, size: int, source: Path, dest: Path) -> None:
    """Write *image* scaled to *size*, recording which logo it was made from."""
    info = PngInfo()
    info.add_text("Source", source.relative_to(ROOT).as_posix())
    info.add_text("Source-SHA256", hashlib.sha256(source.read_bytes()).hexdigest())
    dest.parent.mkdir(parents=True, exist_ok=True)
    image.resize((size, size), Image.Resampling.LANCZOS).save(dest, pnginfo=info, optimize=True)
    print(f"wrote {dest.relative_to(ROOT)}")


def main() -> None:
    """Write every icon from the current logos."""
    light, dark = STATIC / "logo-light.webp", STATIC / "logo-dark.webp"
    light_square, dark_square = square(light), square(dark)
    for size in LINUX_SIZES:
        write(light_square, size, light, LINUX_ICONS / f"vitals-on-fhir-{size}.png")
    for size in FAVICON_SIZES:
        write(light_square, size, light, FAVICONS / f"icon-light-{size}.png")
        write(dark_square, size, dark, FAVICONS / f"icon-dark-{size}.png")


if __name__ == "__main__":
    main()
