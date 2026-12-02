# SPDX-License-Identifier: AGPL-3.0-or-later
"""Structure of the static dashboard page (no browser, no server).

The page has three screens under one top bar. The start screen carries the safety
and scope notes and the access token; nothing connects until "I understand". The
app screen has the device details and the simulator in a sidebar, and the
connection status, the latest reading and the FHIR resource viewer in the main
column; Home in the top bar leads back. Settings, also in the top bar once
connected, shows every setting and changes some of them (ADR-0008). Readings
are presented by their LOINC code, for each of the five vital signs (#51). The
page loads nothing from a third party: its font is served with it.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from vitals_on_fhir.fhir.builders import BLUETOOTH_ADDRESS_SYSTEM, LOCAL_IDENTIFIER_SYSTEM
from vitals_on_fhir.settings_editor import (
    DEVICE_FIELDS,
    EDITABLE_FIELDS,
    MOCK_ADAPTERS,
    RANGE_PAIRS,
    READ_ONLY_FIELDS,
)
from vitals_on_fhir.validation import (
    ComponentRangeValidator,
    DeviceStatusValidator,
    DeviceUserValidator,
    DuplicateValidator,
    PlausibleRangeValidator,
    SensorContactValidator,
)
from vitals_on_fhir.vitals import (
    BloodPressure,
    BodyTemperature,
    BodyWeight,
    HeartRate,
    OxygenSaturation,
)

_STATIC = Path(__file__).resolve().parents[2] / "src" / "vitals_on_fhir" / "dashboard" / "static"


class _Outline(HTMLParser):
    """Record each element's id and the ids of the elements enclosing it."""

    _VOID = {"meta", "link", "input", "br", "img"}

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[str] = []
        self.ancestors: dict[str, list[str]] = {}
        self.text_by_ancestor: dict[str, list[str]] = {}
        self.attributes: dict[str, dict[str, str | None]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        element_id = dict(attrs).get("id") or f"<{tag}>"
        self.ancestors.setdefault(element_id, list(self.stack))
        self.attributes.setdefault(element_id, dict(attrs))
        if tag not in self._VOID:
            self.stack.append(element_id)

    def handle_endtag(self, tag: str) -> None:
        if tag not in self._VOID and self.stack:
            self.stack.pop()

    def handle_data(self, data: str) -> None:
        for element_id in self.stack:
            self.text_by_ancestor.setdefault(element_id, []).append(data)


def _outline() -> _Outline:
    parser = _Outline()
    parser.feed((_STATIC / "index.html").read_text(encoding="utf-8"))
    return parser


def _text_inside(outline: _Outline, element_id: str) -> str:
    return " ".join(" ".join(outline.text_by_ancestor.get(element_id, [])).split()).lower()


def _script() -> str:
    return (_STATIC / "app.js").read_text(encoding="utf-8")


def _function_body(script: str, name: str) -> str:
    body = script[script.index(f"function {name}(") :]
    return body[: body.index("\n  }\n")]


def test_start_screen_has_the_notes_and_the_token() -> None:
    """The warnings and the token field are on the start screen, before "I understand"."""
    outline = _outline()
    home_text = _text_inside(outline, "home-view")

    assert "unauthenticated" in home_text
    assert "not a medical device" in home_text
    assert "hipaa" in home_text
    for element_id in ("token-input", "connect-button", "connect-error", "demo-note"):
        assert "home-view" in outline.ancestors[element_id], element_id
    assert "i understand" in _text_inside(outline, "connect-button")


def test_app_screen_has_no_token_field_and_a_home_button() -> None:
    """The token is asked for only on the start screen; Home (once connected) leads back."""
    outline = _outline()
    show_view = _function_body(_script(), "showView")

    assert "app-view" not in outline.ancestors["token-input"]
    assert "settings-view" not in outline.ancestors["token-input"]
    assert "home-view" not in outline.ancestors["home-button"]
    assert "hidden" in outline.attributes["home-button"]
    assert 'els.homeButton.hidden = view === "home";' in show_view
    assert "home" in _text_inside(outline, "home-button")
    assert "home-view" not in outline.ancestors["reading-card"]


def test_page_connects_only_from_the_start_screen() -> None:
    """``init`` opens no connection; submitting the start screen does, after a token check."""
    script = _script()
    init = _function_body(script, "init")
    on_submit = _function_body(script, "onSubmit")

    assert "openSocket" not in init
    assert "enterApp" not in init
    assert "checkToken(token)" in on_submit
    assert "openSocket(currentToken)" in _function_body(script, "enterApp")


def test_home_forgets_the_token_and_disconnects() -> None:
    """Home closes the socket and clears the token; the token is never stored."""
    script = _script()
    disconnect = _function_body(script, "disconnect")

    assert 'currentToken = "";' in disconnect
    assert "socket.close()" in disconnect
    assert "localStorage" not in script
    assert "sessionStorage" not in script
    theme = (_STATIC / "theme.js").read_text(encoding="utf-8")
    assert "token" not in theme.lower()


def test_main_column_has_the_status_the_reading_and_the_fhir_viewer() -> None:
    """Status, reading, chart and FHIR viewer are in the main column; controls in the sidebar."""
    outline = _outline()

    for element_id in ("status-card", "reading-card", "vital-chart", "fhir-card", "fhir-json"):
        assert "app-main" in outline.ancestors[element_id], element_id
    for element_id in ("fhir-pause", "fhir-trail", "fhir-recent"):
        assert "fhir-card" in outline.ancestors[element_id], element_id
    for element_id in ("device-section", "sim-card"):
        assert "app-side" in outline.ancestors[element_id], element_id
    script = _script()
    for element_id in ("fhir-json", "fhir-pause", "fhir-trail", "fhir-recent"):
        assert f'"{element_id}"' in script, element_id
    css = (_STATIC / "style.css").read_text(encoding="utf-8")
    assert "grid-template-columns: 300px minmax(0, 1fr)" in css


def test_device_details_sit_in_the_sidebar() -> None:
    """Device details come from the FHIR Device: in the sidebar, and named in the top bar."""
    outline = _outline()
    script = _script()

    assert "device-section" in outline.ancestors["device-props"]
    assert "app-side" in outline.ancestors["device-props"]
    assert "app-view" not in outline.ancestors["device-chip"]
    assert '"device-props"' in script
    assert '"device-chip"' in script
    assert '"/fhir/"' in script


def test_device_identifiers_are_labelled_from_the_server_systems() -> None:
    """The page knows the server's identifier systems, so it never shows a URL as a label."""
    script = _script()

    assert f'var BLUETOOTH_ADDRESS_SYSTEM = "{BLUETOOTH_ADDRESS_SYSTEM}";' in script
    assert f'var LOCAL_IDENTIFIER_SYSTEM = "{LOCAL_IDENTIFIER_SYSTEM}";' in script


def test_chart_is_a_scrolling_strip_with_10_second_ticks() -> None:
    """The chart scrolls sideways and ticks every 10 s; it is hidden until a streaming reading."""
    outline = _outline()
    script = _script()
    css = (_STATIC / "style.css").read_text(encoding="utf-8")

    assert "chart-card" in outline.ancestors["vital-chart"]
    assert "hidden" in outline.attributes["chart-card"]
    assert "CHART_TICK_S = 10;" in script
    assert 'sec + " s"' in script
    assert "CHART_WINDOW_MS" not in script
    assert ".chart-scroll {" in css
    assert "overflow-x: auto;" in css[css.index(".chart-scroll {") :]
    assert "app-main" in outline.ancestors["chart-latest"]


def _is_webp_with_alpha(path: Path) -> bool:
    """A WebP whose header says it carries an alpha channel (no image library needed)."""
    data = path.read_bytes()
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return False
    chunk = data[12:16]
    if chunk == b"VP8X":
        return bool(data[20] & 0x10)  # the "alpha" flag
    return chunk == b"VP8L" and bool(data[24] & 0x10)  # lossless: alpha_is_used bit


def test_logo_variants_are_transparent_and_follow_the_theme() -> None:
    """Light and dark logo variants ship with transparency; each spot shows the theme's one."""
    html = (_STATIC / "index.html").read_text(encoding="utf-8")
    css = (_STATIC / "style.css").read_text(encoding="utf-8")
    readme = (_STATIC.parents[3] / "README.md").read_text(encoding="utf-8")

    for name in ("logo-light.webp", "logo-dark.webp"):
        assert _is_webp_with_alpha(_STATIC / name), name
    assert html.count('src="logo-light.webp"') == 2  # the top bar's mark and the start screen's
    assert html.count('src="logo-dark.webp"') == 2
    assert html.count("for-light") == html.count("for-dark") == 2
    assert 'href="icons/icon-light-32.png"' in html  # the favicon: tests/test_app_icons.py
    assert ".for-dark {\n  display: none;" in css
    assert ':root[data-theme="dark"] .for-light' in css
    dark_source = (
        '<source media="(prefers-color-scheme: dark)" '
        'srcset="src/vitals_on_fhir/dashboard/static/logo-dark.webp" />'
    )
    assert dark_source in readme
    assert 'src="src/vitals_on_fhir/dashboard/static/logo-light.webp"' in readme
    assert "logo.jpeg" not in html + readme


def test_toolbar_with_theme_switch_and_repo_link_is_on_both_screens() -> None:
    """The theme switch and the GitHub link sit outside both screens, so each shows them."""
    html = (_STATIC / "index.html").read_text(encoding="utf-8")
    toolbar = html[html.index('<nav class="toolbar"') : html.index("</nav>")]
    theme = (_STATIC / "theme.js").read_text(encoding="utf-8")

    assert "data-theme-toggle" in toolbar
    assert 'querySelectorAll("[data-theme-toggle]")' in theme
    assert 'href="https://github.com/soroushdty/vitals-on-fhir"' in toolbar
    assert 'target="_blank"' in toolbar
    assert 'rel="noopener noreferrer"' in toolbar
    assert html.index('<nav class="toolbar"') < html.index('id="home-view"')


def test_theme_script_runs_in_head_and_stores_only_the_theme() -> None:
    """``theme.js`` loads before the body is drawn and writes nothing but the theme name."""
    html = (_STATIC / "index.html").read_text(encoding="utf-8")
    theme = (_STATIC / "theme.js").read_text(encoding="utf-8")

    assert html.index('<script src="theme.js"></script>') < html.index("</head>")
    assert theme.count("setItem(") == 1
    assert "setItem(STORAGE_KEY, theme)" in theme
    assert "Storage" not in _script()  # app.js keeps nothing, the token included


def _tokens(block: str) -> set[str]:
    return {
        line.split(":")[0].strip() for line in block.splitlines() if line.strip().startswith("--")
    }


def test_dark_theme_defines_every_colour_token() -> None:
    """Both dark rules (system preference and explicit choice) cover every light token."""
    css = (_STATIC / "style.css").read_text(encoding="utf-8")

    def block(selector: str) -> str:
        start = css.index(selector)
        return css[start : css.index("}", start)]

    light = _tokens(block(":root {"))
    assert light
    assert _tokens(block(':root:not([data-theme="light"]) {')) == light
    assert _tokens(block(':root[data-theme="dark"] {')) == light


def test_connection_reason_is_shown_under_the_status() -> None:
    """The reason the server gives for not being connected appears under the status line."""
    outline = _outline()
    script = _script()

    assert "status-card" in outline.ancestors["connection-reason"]
    assert "handleConnectionState(envelope.state, envelope.reason)" in script
    assert '"connection-reason"' in script


def test_reading_counts_are_shown_under_the_status() -> None:
    """The ``reading_counts`` message fills the status line and the list it opens, as text (#80)."""
    outline = _outline()
    script = _script()

    assert "status-card" in outline.ancestors["reading-counts"]
    assert outline.attributes["status-toggle"].get("aria-controls") == "reading-counts"
    assert 'envelope.type === "reading_counts"' in script
    assert "handleReadingCounts(envelope.counts)" in script
    handler = script[script.index("function handleReadingCounts") :]
    handler = handler[: handler.index("\n  }\n")]
    assert "textContent" in handler
    assert "innerHTML" not in handler  # validator names come from the server


@pytest.mark.parametrize(
    "validator",
    [
        PlausibleRangeValidator,
        ComponentRangeValidator,
        SensorContactValidator,
        DeviceStatusValidator,
        DeviceUserValidator,
        DuplicateValidator,
    ],
    ids=lambda cls: cls.__name__,
)
def test_every_shipped_validator_has_a_rejection_label(validator: type) -> None:
    """Each shipped validator's rejections are named in words, not by its internal name."""
    script = _script()
    labels = script[script.index("var REJECTION_LABELS = {") :]
    labels = labels[: labels.index("};")]
    assert f"    {validator.name}: " in labels


# --- Every vital sign, not just heart rate (#51) --------------------------------


def _vitals_table() -> dict[str, str]:
    """Map each LOINC code in app.js's ``VITALS`` table to the text of its entry."""
    script = _script()
    table = script[script.index("var VITALS = {") :]
    table = table[: table.index("\n  };\n")]
    starts = list(re.finditer(r'^    "([0-9]+-[0-9])": \{', table, flags=re.MULTILINE))
    return {
        match.group(1): table[
            match.end() : (starts[i + 1].start() if i + 1 < len(starts) else None)
        ]
        for i, match in enumerate(starts)
    }


_ALL_VITALS = (HeartRate, OxygenSaturation, BodyTemperature, BodyWeight, BloodPressure)


@pytest.mark.parametrize("vital_class", _ALL_VITALS, ids=lambda cls: cls.__name__)
def test_every_vital_sign_has_a_name_and_unit_on_the_page(vital_class: type) -> None:
    """The tile names each built-in vital sign and gives its unit, by LOINC code."""
    entry = _vitals_table().get(vital_class.loinc_code)

    assert entry is not None, vital_class.loinc_code
    assert re.search(r'name: "[^"]+"', entry)
    assert re.search(r'unit: "[^"]+"', entry)


def test_only_streaming_vitals_are_charted() -> None:
    """Heart rate and SpO2 stream; cuffs, thermometers and scales send one reading each."""
    continuous = {code for code, entry in _vitals_table().items() if "continuous: true" in entry}

    assert continuous == {HeartRate.loinc_code, OxygenSaturation.loinc_code}
    for code in continuous:
        assert "chart:" in _vitals_table()[code]
        assert "silenceHint:" in _vitals_table()[code]


def test_blood_pressure_is_shown_as_systolic_over_diastolic() -> None:
    """The blood-pressure tile lists the component codes in systolic, diastolic order."""
    entry = _vitals_table()[BloodPressure.loinc_code]
    codes = [spec.loinc_code for spec in BloodPressure.components]

    assert [spec.field_name for spec in BloodPressure.components] == ["systolic", "diastolic"]
    assert f'components: ["{codes[0]}", "{codes[1]}"]' in entry
    assert 'unit: "mmHg"' in entry
    assert '.join("/")' in _function_body(_script(), "readingText")


def test_tile_has_no_heart_rate_wording_of_its_own() -> None:
    """The unit and the chart title come from the reading, not from the page."""
    html = (_STATIC / "index.html").read_text(encoding="utf-8").lower()
    script = _script()

    assert "beats per minute" not in html
    outline = _outline()
    for card in ("reading-card", "chart-card"):
        assert "heart" not in _text_inside(outline, card), card
    assert "receiving heart rate" not in script


def test_silence_note_is_only_for_streaming_vitals() -> None:
    """A reading from a cuff, thermometer or scale is not called stale between measurements."""
    note = _function_body(_script(), "updateSilenceNote")

    assert "currentVital.continuous" in note
    assert "streaming &&" in note
    assert "off the skin" not in note  # the hint comes from the vital sign


def test_start_screen_warns_about_every_supported_bluetooth_device() -> None:
    """Heart-rate broadcast is open; the other profiles encrypt but pair unauthenticated (#68)."""
    home_text = _text_inside(_outline(), "home-view")

    assert "heart rate service is an unauthenticated channel" in home_text
    for device in ("blood-pressure cuffs", "thermometers", "pulse oximeters", "scales"):
        assert device in home_text, device
    assert "encrypt" in home_text
    assert "unauthenticated pairing" in home_text


def test_only_streaming_vitals_show_lowest_average_highest() -> None:
    """The stats tiles are hidden with the chart for vitals measured one at a time."""
    outline = _outline()
    show_chart = _function_body(_script(), "showChartFor")

    assert "reading-card" in outline.ancestors["chart-stats"]
    assert "hidden" in outline.attributes["chart-stats"]
    assert "els.chartStats.hidden = !spec.continuous;" in show_chart


@pytest.mark.parametrize("vital_class", _ALL_VITALS, ids=lambda cls: cls.__name__)
def test_every_vital_sign_has_its_own_colour(vital_class: type) -> None:
    """Each built-in vital sign names a tone, and the stylesheet gives that tone a colour."""
    entry = _vitals_table()[vital_class.loinc_code]
    css = (_STATIC / "style.css").read_text(encoding="utf-8")

    tone = re.search(r'tone: "([a-z0-9]+)"', entry)
    assert tone is not None, vital_class.loinc_code
    assert f'[data-tone="{tone.group(1)}"] {{' in css


# --- The font ships with the page ------------------------------------------------


def test_font_is_served_with_the_page_and_nothing_is_fetched_from_elsewhere() -> None:
    """Public Sans comes from fonts/ with its licence; the page links no third-party file."""
    html = (_STATIC / "index.html").read_text(encoding="utf-8")
    css = (_STATIC / "style.css").read_text(encoding="utf-8")
    notice = (_STATIC.parents[3] / "NOTICE").read_text(encoding="utf-8")

    font_urls = re.findall(r'url\("(fonts/[^"]+)"\)', css)
    assert font_urls
    for url in font_urls:
        data = (_STATIC / url).read_bytes()
        assert data[:4] == b"wOF2", url  # a WOFF2 file
        assert url.split("/")[1] in notice, url
    assert "SIL OPEN FONT LICENSE" in (_STATIC / "fonts" / "OFL.txt").read_text(encoding="utf-8")
    assert 'font: 15px/1.5 "Public Sans"' in css
    assert "url(http" not in css
    assert "fonts.googleapis" not in html + css
    for attribute in re.findall(r'(?:src|href)="([^"]+)"', html):
        assert not attribute.startswith(("http:", "https:", "//")) or attribute == (
            "https://github.com/soroushdty/vitals-on-fhir"
        ), attribute


# --- Settings screen (ADR-0008) ------------------------------------------------


def _settings_script() -> str:
    return (_STATIC / "settings.js").read_text(encoding="utf-8")


def _js_list(script: str, name: str) -> list[str]:
    match = re.search(rf"var {name} = \[([^\]]*)\]", script)
    assert match, name
    return re.findall(r'"([^"]+)"', match.group(1))


def test_settings_button_appears_only_once_connected() -> None:
    """Settings sits in the top bar, hidden until the server says it has GET /settings."""
    outline = _outline()
    script = _script()

    assert "hidden" in outline.attributes["settings-button"]
    assert "home-view" not in outline.ancestors["settings-button"]
    assert "hidden" in outline.attributes["settings-view"]
    assert "settingsScreen.probe()" in _function_body(script, "enterApp")
    assert "settingsScreen.reset()" in _function_body(script, "disconnect")
    assert 'els.settingsView.hidden = view !== "settings";' in _function_body(script, "showView")


def test_settings_script_loads_before_the_app_script() -> None:
    """app.js hands settings.js what it needs, so settings.js must be defined first."""
    html = (_STATIC / "index.html").read_text(encoding="utf-8")

    assert html.index('src="settings.js"') < html.index('src="app.js"')


def test_every_editable_setting_has_one_input() -> None:
    """The page has an input for each setting the server lets it change, and no other."""
    html = (_STATIC / "index.html").read_text(encoding="utf-8")
    inputs = re.findall(r'class="set-input" data-field="([a-z0-9_]+)"', html)

    assert sorted(inputs) == sorted(EDITABLE_FIELDS)


def test_read_only_settings_are_shown_but_have_no_input() -> None:
    """Storage, network and demo mode are shown, never as a field to type in."""
    html = (_STATIC / "index.html").read_text(encoding="utf-8")

    assert sorted(re.findall(r'data-show="([a-z_]+)"', html)) == sorted(READ_ONLY_FIELDS)


def test_settings_page_and_server_agree_on_ranges_and_device_fields() -> None:
    """The page's lists match settings_editor, so its checks and messages match the server's."""
    script = _settings_script()
    html = (_STATIC / "index.html").read_text(encoding="utf-8")

    assert _js_list(script, "DEVICE_FIELDS") == list(DEVICE_FIELDS)
    rows = re.findall(r'<tr data-low="([a-z0-9_]+)" data-high="([a-z0-9_]+)">', html)
    assert rows == [tuple(pair) for pair in RANGE_PAIRS]
    for low, high in RANGE_PAIRS:
        assert f'["{low}", "{high}"]' in script
    for name in MOCK_ADAPTERS:
        assert f'"{name}"' in script, name


def test_the_settings_page_never_handles_the_token_value() -> None:
    """It shows only whether a token is set, and stores nothing in the browser."""
    script = _settings_script()

    assert "api_token" not in script
    assert "localStorage" not in script
    assert "sessionStorage" not in script
    assert "data.token.set" in script
