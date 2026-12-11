"""The brand's design tokens (assets/brand/tokens) follow the app and meet the contrast the manual promises."""
import importlib.util
import json
from pathlib import Path

import pytest

from zapada.app.ui import theme

REPOSITORY = Path(__file__).resolve().parent.parent
TOKENS_DIRECTORY = REPOSITORY / "assets" / "brand" / "tokens"
TOKENS = json.loads((TOKENS_DIRECTORY / "tokens.json").read_text(encoding="utf-8"))

BASE_COLORS_FROM_APP = {
    ("graphite", "950"): theme.BACKGROUND, ("graphite", "900"): theme.SURFACE,
    ("graphite", "850"): theme.SURFACE_RAISED, ("graphite", "800"): theme.SURFACE_HOVER,
    ("graphite", "750"): theme.SURFACE_PRESSED, ("graphite", "line"): theme.BORDER,
    ("graphite", "700"): theme.BORDER_STRONG, ("graphite", "200"): theme.TEXT,
    ("graphite", "400"): theme.TEXT_MUTED, ("graphite", "500"): theme.TEXT_FAINT,
    ("amber", "500"): theme.ACCENT, ("amber", "400"): theme.ACCENT_HOVER, ("amber", "600"): theme.ACCENT_PRESSED,
    ("amber", "950"): theme.ON_ACCENT, ("sky", "400"): theme.SKY, ("status", "danger"): theme.DANGER,
    ("status", "success"): theme.SUCCESS, ("status", "playhead"): theme.PLAYHEAD,
}


def load_build_script():
    spec = importlib.util.spec_from_file_location("build_brand", REPOSITORY / "scripts" / "build-brand.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def color(*path):
    node = TOKENS["color"]
    for key in path:
        node = node[key]
    return node["$value"]


def resolve(value):
    while value.startswith("{"):
        node = TOKENS
        for key in value[1:-1].split("."):
            node = node[key]
        value = node["$value"]
    return value


def relative_luminance(hex_color):
    channels = [int(hex_color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(first, second):
    lighter, darker = sorted((relative_luminance(first), relative_luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


@pytest.mark.parametrize("path", list(BASE_COLORS_FROM_APP))
def test_the_base_colors_are_those_of_the_app(path):
    assert color(*path) == BASE_COLORS_FROM_APP[path].name()


def test_the_track_and_family_colors_are_those_of_the_app():
    for key, token in TOKENS["color"]["track"].items():
        if not key.startswith("$"):
            assert token["$value"] == theme.TRACK_COLORS[key.replace("-", "_")].name(), key
    for key, token in TOKENS["color"]["family"].items():
        if not key.startswith("$"):
            assert token["$value"] == theme.FAMILY_COLORS[key].name(), key


def test_tokens_css_is_up_to_date_with_tokens_json():
    rendered = load_build_script().render_tokens_css(TOKENS)
    assert (TOKENS_DIRECTORY / "tokens.css").read_text(encoding="utf-8") == rendered


@pytest.mark.parametrize("theme_name", ["dark", "light"])
@pytest.mark.parametrize("foreground", ["text", "text-muted", "text-faint", "link", "structure"])
def test_the_text_reaches_aa_contrast_on_the_background(theme_name, foreground):
    tokens = TOKENS["semantic"][theme_name]
    minimum = 3.0 if (theme_name, foreground) == ("dark", "text-faint") else 4.5
    for background in ("background", "surface"):
        ratio = contrast(resolve(tokens[foreground]["$value"]), resolve(tokens[background]["$value"]))
        assert ratio >= minimum, f"{theme_name} {foreground} sobre {background}: {ratio:.2f}"


def test_the_text_on_amber_reaches_aa_contrast():
    assert contrast(color("amber", "950"), color("amber", "500")) >= 4.5
