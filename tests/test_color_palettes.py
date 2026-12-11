"""Data palettes: the usual one does not change, the color-blind one is distinguishable with protanopia, deuteranopia
and
tritanopia (simulation by Machado et al., 2009, severity 1.0) and `apply_palette` changes the theme colors on
the same object, so that whatever already saved them follows."""
from itertools import combinations

import numpy as np
import pytest
from PySide6.QtGui import QColor

from zapada.app.ui import color_palettes, theme

# Machado, Oliveira and Fernandes (2009), severity 1.0, over linear RGB.
SIMULATIONS = {
    "normal": np.eye(3),
    "protanopia": np.array([[0.152286, 1.052583, -0.204868], [0.114503, 0.786281, 0.099216],
                            [-0.003882, -0.048116, 1.051998]]),
    "deuteranopia": np.array([[0.367322, 0.860646, -0.227968], [0.280085, 0.672501, 0.047413],
                              [-0.011820, 0.042940, 0.968881]]),
    "tritanopia": np.array([[1.255528, -0.076749, -0.178779], [-0.078411, 0.930809, 0.147602],
                            [0.004733, 0.691367, 0.303900]]),
}
SRGB_TO_XYZ = np.array([[0.4124564, 0.3575761, 0.1804375], [0.2126729, 0.7151522, 0.0721750],
                        [0.0193339, 0.1191920, 0.9503041]])
WHITE_D65 = np.array([0.95047, 1.0, 1.08883])
MINIMUM_DELTA_E = 12.0  # CIE76: a difference that is clear at a glance, between colors that are seen together
MINIMUM_CONTRAST = 3.0  # WCAG for graphical elements
BACKGROUNDS = ("#1a1613", "#14100d")
LIGHT_BACKGROUNDS = ("#f9f3ef", "#fef9f5", "#ffffff")  # paper, surface and raised surface of the light theme


def linear_rgb(hex_color: str) -> np.ndarray:
    channels = np.array([int(hex_color[index:index + 2], 16) for index in (1, 3, 5)]) / 255
    return np.where(channels <= 0.04045, channels / 12.92, ((channels + 0.055) / 1.055) ** 2.4)


def lab(linear: np.ndarray) -> np.ndarray:
    xyz = SRGB_TO_XYZ @ np.clip(linear, 0, 1) / WHITE_D65
    f = np.where(xyz > 216 / 24389, np.cbrt(xyz), (24389 / 27 * xyz + 16) / 116)
    return np.array([116 * f[1] - 16, 500 * (f[0] - f[1]), 200 * (f[1] - f[2])])


def delta_e(first: str, second: str, matrix: np.ndarray) -> float:
    return float(np.linalg.norm(lab(matrix @ linear_rgb(first)) - lab(matrix @ linear_rgb(second))))


def contrast(first: str, second: str) -> float:
    lighter, darker = sorted((linear_rgb(first) @ [0.2126, 0.7152, 0.0722],
                              linear_rgb(second) @ [0.2126, 0.7152, 0.0722]), reverse=True)
    return float((lighter + 0.05) / (darker + 0.05))


def coexisting_groups(palette: color_palettes.DataPalette) -> dict[str, dict[str, str]]:
    """The data colors seen at the same time: hands and hits, tracks on top, drum pieces and families."""
    tracks, families = palette.tracks, palette.families
    return {
        "manos y aciertos": {"derecha": palette.right_hand, "izquierda": palette.left_hand,
                             "comparar": palette.compare, "acierto": palette.success, "error": palette.danger},
        "pistas": {name: tracks[name] for name in ("vocals", "backing_vocals", "drums", "bass", "guitar", "piano",
                                                   "other")},
        "batería": {name: tracks[name] for name in ("kick", "snare", "toms", "hi_hat", "ride", "crash")},
        "familias": dict(families),
    }


GROUPS = [(f"{palette_name}/{theme_name}", group_name, colors)
          for palette_name in (color_palettes.COLORBLIND,)
          for theme_name, palettes in (("oscuro", color_palettes.PALETTES), ("claro", color_palettes.LIGHT_PALETTES))
          for group_name, colors in coexisting_groups(palettes[palette_name]).items()]


@pytest.fixture(autouse=True)
def restore_standard_palette():
    yield
    theme.apply_palette(color_palettes.STANDARD)


@pytest.mark.parametrize("simulation", SIMULATIONS)
@pytest.mark.parametrize(("palette_name", "group_name", "colors"), GROUPS)
def test_the_colors_seen_together_are_distinguishable_in_each_type_of_vision(palette_name, group_name, colors,
                                                                            simulation):
    matrix = SIMULATIONS[simulation]
    for (first_name, first), (second_name, second) in combinations(colors.items(), 2):
        difference = delta_e(first, second, matrix)
        assert difference >= MINIMUM_DELTA_E, (
            f"{palette_name}/{group_name}: {first_name} {first} y {second_name} {second} se confunden con "
            f"{simulation} (delta E {difference:.1f})")


@pytest.mark.parametrize("background", BACKGROUNDS)
def test_each_color_blindness_data_color_contrasts_with_the_background(background):
    palette = color_palettes.COLORBLIND_PALETTE
    colors = {"derecha": palette.right_hand, "izquierda": palette.left_hand, "comparar": palette.compare,
              "acierto": palette.success, "error": palette.danger, **palette.tracks, **palette.families}
    for name, color in colors.items():
        assert contrast(color, background) >= MINIMUM_CONTRAST, f"{name} {color} has low contrast on {background}"


@pytest.mark.parametrize("palette_name", color_palettes.PALETTE_NAMES)
@pytest.mark.parametrize("background", LIGHT_BACKGROUNDS)
def test_in_light_each_data_color_contrasts_with_the_paper(palette_name, background):
    """In light, all the palettes reach 3:1 (graphical elements) and what is read as text, 4.5:1."""
    palette = color_palettes.LIGHT_PALETTES[palette_name]
    graphics = {"derecha": palette.right_hand, "izquierda": palette.left_hand, "comparar": palette.compare,
                **palette.tracks, **palette.families}
    texts = {"acierto": palette.success, "error": palette.danger, "derecha sonando": palette.right_hand_sounding,
             "izquierda sonando": palette.left_hand_sounding}
    for name, color in graphics.items():
        assert contrast(color, background) >= MINIMUM_CONTRAST, f"{name} {color} has low contrast on {background}"
    for name, color in texts.items():
        assert contrast(color, background) >= 4.5, f"{name} {color} is not readable on {background}"


@pytest.mark.parametrize("palette_name", color_palettes.PALETTE_NAMES)
def test_in_light_what_sounds_stands_out_from_the_resting_note(palette_name):
    palette = color_palettes.LIGHT_PALETTES[palette_name]
    for resting, sounding in ((palette.right_hand, palette.right_hand_sounding),
                              (palette.left_hand, palette.left_hand_sounding)):
        assert contrast(sounding, LIGHT_BACKGROUNDS[0]) > contrast(resting, LIGHT_BACKGROUNDS[0])


def test_in_light_the_drum_pieces_keep_their_luminosity_order():
    """The standard palette separates kick, snare, toms and cymbals by lightness: in light the order is kept."""
    dark, light = color_palettes.STANDARD_PALETTE.tracks, color_palettes.LIGHT_PALETTES[color_palettes.STANDARD].tracks
    pieces = ("kick", "snare", "toms", "hi_hat", "ride", "crash")
    order = sorted(pieces, key=lambda name: color_palettes.relative_luminance(dark[name]))
    assert sorted(pieces, key=lambda name: color_palettes.relative_luminance(light[name])) == order


def test_the_check_detects_colors_that_get_confused():
    """Pure red and green are the classic case: with deuteranopia they are barely separated."""
    assert delta_e("#ff0000", "#00ff00", SIMULATIONS["normal"]) > 100
    assert delta_e("#c8501e", "#6e8c1e", SIMULATIONS["deuteranopia"]) < MINIMUM_DELTA_E


def test_the_standard_palette_keeps_the_usual_colors():
    standard = color_palettes.STANDARD_PALETTE
    assert (standard.right_hand, standard.left_hand) == ("#fa9b1d", "#56b4e9")
    assert (standard.success, standard.danger, standard.compare) == ("#67d283", "#ec5d4b", "#af95df")
    assert standard.tracks["bass"] == "#52d0b3"
    assert standard.families["fretted"] == "#c5df66"


def test_both_palettes_cover_the_same_tracks_and_families():
    standard, colorblind = color_palettes.STANDARD_PALETTE, color_palettes.COLORBLIND_PALETTE
    assert set(standard.tracks) == set(colorblind.tracks) == set(theme.TRACK_COLORS)
    assert set(standard.families) == set(colorblind.families) == set(theme.FAMILY_COLORS)


def test_the_theme_starts_with_the_standard_palette():
    assert theme.active_palette() == color_palettes.STANDARD
    assert theme.RIGHT_HAND.name() == "#fa9b1d"
    assert theme.TRACK_COLORS["bass"].name() == "#52d0b3"


def test_apply_palette_changes_the_colors_in_the_same_object_and_notifies(qapp):
    right_hand = theme.RIGHT_HAND
    bass = theme.TRACK_COLORS["bass"]
    held = theme.RIGHT_HAND_HELD
    notices: list[int] = []
    theme.palette_notifier.changed.connect(lambda: notices.append(1))
    theme.apply_palette(color_palettes.COLORBLIND)
    assert theme.active_palette() == color_palettes.COLORBLIND
    assert right_hand is theme.RIGHT_HAND and right_hand.name() == "#e69f00"
    assert bass is theme.TRACK_COLORS["bass"] and bass.name() == "#009e73"
    assert held.name() == theme.mix_colors(QColor("#E69F00"), theme.SURFACE, 0.4).name()
    assert notices == [1]


def test_going_back_to_standard_leaves_the_colors_as_they_were(qapp):
    before = {name: color.name() for name, color in theme.TRACK_COLORS.items()}
    theme.apply_palette(color_palettes.COLORBLIND)
    theme.apply_palette(color_palettes.STANDARD)
    assert {name: color.name() for name, color in theme.TRACK_COLORS.items()} == before
    assert theme.SUCCESS.name() == "#67d283" and theme.DANGER.name() == "#ec5d4b"
