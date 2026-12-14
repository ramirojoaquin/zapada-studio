"""Design tokens (colors, spacing, radii, typography, timings) and the app's complete style sheet.

Two themes, dark (layered, near-black toasted surfaces) and light (the brand's warm paper), with a single amber
accent (right hand) and sky blue for the left hand. The whole interface takes its values from here: there are no
loose colors in the widgets. Each color is its own object that `apply_theme` changes in place, so whatever already
references it (views, painters, viewer constants that are aliases of these) picks it up without restarting.
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QWidget

from zapada.app.ui import color_palettes

logger = logging.getLogger(__name__)

DARK = "dark"
LIGHT = "light"
SYSTEM = "system"
THEMES = (DARK, LIGHT)
THEME_CHOICES = (SYSTEM, DARK, LIGHT)

# Each token: (dark, light), as "#rrggbb" or (r, g, b, a). The light values follow the semantic tokens of the brand
# (assets/brand/tokens/tokens.json, `semantic.light`): graphite 100 paper, graphite 950 ink, links and accent as text in
# amber 700 and structure in sky 700.
INK = (27, 23, 21)  # the ink of the light theme, for lines and translucent shadows
THEME_TOKENS: dict[str, tuple[str | tuple[int, ...], str | tuple[int, ...]]] = {
    # Surfaces, from the deepest to the most elevated.
    "BACKGROUND": ("#14100d", "#f9f3ef"),
    "SURFACE": ("#1a1613", "#fef9f5"),
    "SURFACE_RAISED": ("#211d1a", "#ffffff"),
    "SURFACE_HOVER": ("#292421", "#eee8e4"),
    "SURFACE_PRESSED": ("#302c28", "#e4ded9"),
    "OVERLAY": ((20, 16, 13, 214), (249, 243, 239, 224)),
    "BORDER": ("#2a2522", "#e2ddd9"),
    "BORDER_STRONG": ("#3e3936", "#c8c3bf"),
    # Text (AA contrast on BACKGROUND and SURFACE in both themes).
    "TEXT": ("#eee8e4", "#1b1715"),
    "TEXT_MUTED": ("#afaaa5", "#56524e"),
    "TEXT_FAINT": ("#847f7b", "#6d6864"),
    "TEXT_DISABLED": ((175, 170, 165, 90), (86, 82, 78, 90)),  # truly off: the gray at ~35 % opacity
    # Accent and states. The fill amber is the same in both themes (with dark text on top); as text, focus border or
    # checked icon, in light it uses amber 700 (ACCENT_TEXT), which contrasts 4.5:1 with the paper.
    "ACCENT": ("#fa9b1d", "#fa9b1d"),
    "ACCENT_HOVER": ("#ffb15f", "#ffb15f"),
    "ACCENT_PRESSED": ("#de8705", "#de8705"),
    "ACCENT_SOFT": ((250, 155, 29, 36), (250, 155, 29, 46)),
    "ACCENT_TEXT": ("#fa9b1d", "#a16002"),
    "ON_ACCENT": ("#1d1105", "#1d1105"),
    "SKY": ("#56b4e9", "#0277a9"),
    "PLAYHEAD": ("#fcf9f7", "#1b1715"),
    "DOWNBEAT_COLOR": ((175, 149, 223, 190), (112, 84, 170, 170)),
    "LOOP_FILL": ((250, 155, 29, 46), (250, 155, 29, 60)),
    # Piano roll and keyboard.
    "ROLL_WHITE_ROW": ("#191411", "#fcf7f3"),
    "ROLL_BLACK_ROW": ("#14100d", "#f3ede8"),
    "ROLL_OCTAVE_LINE": ("#2a2522", "#e2ddd9"),
    "ROLL_GRID": ((255, 255, 255, 18), (*INK, 20)),
    "KEY_WHITE": ("#eee7e0", "#fffdfb"),
    "KEY_WHITE_SHADE": ("#d3cdc6", "#e2ddd9"),
    "KEY_BLACK": ("#1b1714", "#2a2522"),
    "KEY_BLACK_TOP": ("#433e3b", "#4d4743"),
    "KEY_EDGE": ("#0a0807", "#141110"),
    "KEY_FALLBOARD": ("#000000", "#d9d2cc"),
    "KEY_FALLBOARD_EDGE": ("#0a0807", "#bdb6af"),
    "KEY_LABEL": ("#847f7b", "#6d6864"),
    "KEY_GUIDE": ((255, 255, 255, 26), (*INK, 22)),
    "KEY_MEASURE_LINE": ((255, 255, 255, 44), (*INK, 44)),
    "LANE_BLACK": ((0, 0, 0, 70), (*INK, 14)),
    "HANDLE_OUTLINE": ((0, 0, 0, 160), (249, 243, 239, 200)),
    "HANDLE_GRIP": ("#14161c", "#f9f3ef"),
    # Viewer lines and shadows, from the faintest to the most marked.
    "GRID_FAINT": ((255, 255, 255, 8), (*INK, 10)),
    "GRID_SOFT": ((255, 255, 255, 22), (*INK, 24)),
    "GRID_LINE": ((255, 255, 255, 34), (*INK, 40)),
    "GRID_STRONG": ((255, 255, 255, 60), (*INK, 64)),
    "PAST_SHADE": ((20, 16, 13, 140), (249, 243, 239, 150)),
    "OUT_OF_RANGE_SHADE": ((0, 0, 0, 90), (*INK, 26)),
    "KEY_SEPARATOR": ((0, 0, 0, 40), (*INK, 30)),
    "PITCH_CURVE": ((232, 234, 239, 200), (*INK, 190)),
    # Strings and tablature.
    "STRING_LINE": ((154, 161, 174, 190), (110, 104, 98, 200)),
    "FRET": ("#443f3b", "#bdb6af"),
    "FRETLESS_LINE": ((61, 67, 80, 90), (110, 104, 98, 70)),
    "FRETBOARD": ("#1b1714", "#efe6dc"),
    "INLAY": ("#302c28", "#d6cdc4"),
    "TAB_LINE": ("#524c48", "#b9b2ab"),
    # Drawn drums.
    "DRUM_SHELL": ("#2b2623", "#d9d1ca"),
    "DRUM_HEAD": ("#443e3a", "#efe9e3"),
    "DRUM_CYMBAL": ("#5b5340", "#d8c58f"),
    "DRUM_STAND": ("#524c48", "#a59d96"),
    # Multitrack view: lanes, ruler, chords and sections.
    "LANE_BACKGROUND": ("#17130f", "#fcf7f3"),
    "LANE_BACKGROUND_ODD": ("#18140f", "#f9f3ee"),
    "LANE_SELECTED": ("#1e1a17", "#f3ece6"),
    "LANE_MINE": ("#16150f", "#fdf3e6"),
    "LANE_OPEN_FILL": ((250, 155, 29, 26), (250, 155, 29, 40)),
    "LANE_MEASURE_LINE": ((175, 149, 223, 46), (112, 84, 170, 46)),
    "LANE_LOOP_FILL": ((250, 155, 29, 14), (250, 155, 29, 22)),
    "LOOP_EDGE": ((250, 155, 29, 140), (161, 96, 2, 170)),
    "DRUM_LABEL_BACKGROUND": ((20, 23, 28, 217), (254, 249, 245, 224)),
    "BADGE_FILL": ((250, 155, 29, 41), (250, 155, 29, 60)),
    "NOTE_OUTLINE": ("#ffffff", "#000000"),
    "NOTE_GLOW": ("#ffffff", "#1b1715"),  # what sounds lightens in dark and darkens in light
    "ANNOTATION": ((96, 165, 250, 255), (2, 119, 169, 255)),
    "ANNOTATION_FILL": ((96, 165, 250, 64), (2, 119, 169, 48)),
    "CHORD_CELL": ((255, 255, 255, 11), (*INK, 10)),
    "CHORD_CELL_ODD": ((255, 255, 255, 6), (*INK, 5)),
    "CHORD_CELL_CURRENT": ((250, 155, 29, 31), (250, 155, 29, 46)),
    "SECTION_1": ((96, 165, 250, 52), (96, 165, 250, 70)),
    "SECTION_2": ((52, 211, 153, 52), (52, 211, 153, 70)),
    "SECTION_3": ((244, 114, 182, 52), (244, 114, 182, 70)),
    "SECTION_4": ((175, 149, 223, 52), (175, 149, 223, 70)),
    "SECTION_5": ((251, 191, 36, 52), (251, 191, 36, 70)),
    "SECTION_6": ((236, 93, 75, 52), (236, 93, 75, 70)),
}


# The high contrast variant (low vision), a second set of values for the tokens that carry text, borders, lines and
# the surfaces they sit on. It replaces those of THEME_TOKENS (what is not here keeps its value): the dark theme goes
# to pure black and white and the light one to pure white and black; every text, border and line that has to be seen
# is opaque and contrasts at least 7:1 (WCAG AAA) with BACKGROUND and SURFACE, and the veils and grids that were faint
# get a much higher alpha. `NOTE_OUTLINE` (a base token) surrounds the notes, only drawn in this variant.
HIGH_CONTRAST_TOKENS: dict[str, tuple[str | tuple[int, ...], str | tuple[int, ...]]] = {
    "BACKGROUND": ("#000000", "#ffffff"),
    "SURFACE": ("#0a0a0a", "#ffffff"),
    "SURFACE_RAISED": ("#141414", "#ffffff"),
    "SURFACE_HOVER": ("#2b2b2b", "#e6e6e6"),
    "SURFACE_PRESSED": ("#3a3a3a", "#cccccc"),
    "OVERLAY": ((0, 0, 0, 240), (255, 255, 255, 240)),
    "BORDER": ("#b0b0b0", "#4a4a4a"),
    "BORDER_STRONG": ("#e0e0e0", "#000000"),
    "TEXT": ("#ffffff", "#000000"),
    "TEXT_MUTED": ("#f0f0f0", "#141414"),
    "TEXT_FAINT": ("#d6d6d6", "#2b2b2b"),
    "TEXT_DISABLED": ("#a8a8a8", "#4d4d4d"),
    "ACCENT_TEXT": ("#ffc266", "#7a4500"),
    "ACCENT_SOFT": ((250, 155, 29, 90), (250, 155, 29, 110)),
    "SKY": ("#9ddcff", "#004f78"),
    "PLAYHEAD": ("#ffffff", "#000000"),
    "DOWNBEAT_COLOR": ((205, 185, 245, 255), (70, 40, 130, 255)),
    "LOOP_EDGE": ((255, 190, 90, 255), (122, 69, 0, 255)),
    "ROLL_OCTAVE_LINE": ("#9e9e9e", "#595959"),
    "ROLL_GRID": ((255, 255, 255, 70), (0, 0, 0, 90)),
    "KEY_LABEL": ("#1a1a1a", "#1a1a1a"),
    "KEY_GUIDE": ((255, 255, 255, 80), (0, 0, 0, 90)),
    "KEY_MEASURE_LINE": ((255, 255, 255, 140), (0, 0, 0, 150)),
    "GRID_FAINT": ((255, 255, 255, 40), (0, 0, 0, 50)),
    "GRID_SOFT": ((255, 255, 255, 90), (0, 0, 0, 100)),
    "GRID_LINE": ((255, 255, 255, 140), (0, 0, 0, 150)),
    "GRID_STRONG": ((255, 255, 255, 200), (0, 0, 0, 210)),
    "PITCH_CURVE": ((255, 255, 255, 255), (0, 0, 0, 255)),
    "STRING_LINE": ((235, 235, 235, 255), (40, 40, 40, 255)),
    "FRET": ("#8a8a8a", "#6a6a6a"),
    "FRETLESS_LINE": ((200, 200, 200, 200), (60, 60, 60, 200)),
    "TAB_LINE": ("#bdbdbd", "#4a4a4a"),
    "LANE_MEASURE_LINE": ((205, 185, 245, 140), (70, 40, 130, 150)),
    "ANNOTATION": ((150, 200, 255, 255), (0, 80, 120, 255)),
    "ANNOTATION_FILL": ((150, 200, 255, 110), (0, 80, 120, 90)),
}


def _color(value: str | tuple[int, ...]) -> QColor:
    return QColor(value) if isinstance(value, str) else QColor(*value)


_tokens: dict[str, QColor] = {name: _color(dark) for name, (dark, _light) in THEME_TOKENS.items()}

BACKGROUND = _tokens["BACKGROUND"]
SURFACE = _tokens["SURFACE"]
SURFACE_RAISED = _tokens["SURFACE_RAISED"]
SURFACE_HOVER = _tokens["SURFACE_HOVER"]
SURFACE_PRESSED = _tokens["SURFACE_PRESSED"]
OVERLAY = _tokens["OVERLAY"]
BORDER = _tokens["BORDER"]
BORDER_STRONG = _tokens["BORDER_STRONG"]
TEXT = _tokens["TEXT"]
TEXT_MUTED = _tokens["TEXT_MUTED"]
TEXT_FAINT = _tokens["TEXT_FAINT"]
TEXT_DISABLED = _tokens["TEXT_DISABLED"]
ACCENT = _tokens["ACCENT"]
ACCENT_HOVER = _tokens["ACCENT_HOVER"]
ACCENT_PRESSED = _tokens["ACCENT_PRESSED"]
ACCENT_SOFT = _tokens["ACCENT_SOFT"]
ACCENT_TEXT = _tokens["ACCENT_TEXT"]
ON_ACCENT = _tokens["ON_ACCENT"]
SKY = _tokens["SKY"]
PLAYHEAD = _tokens["PLAYHEAD"]
DOWNBEAT_COLOR = _tokens["DOWNBEAT_COLOR"]
LOOP_FILL = _tokens["LOOP_FILL"]
ROLL_WHITE_ROW = _tokens["ROLL_WHITE_ROW"]
ROLL_BLACK_ROW = _tokens["ROLL_BLACK_ROW"]
ROLL_OCTAVE_LINE = _tokens["ROLL_OCTAVE_LINE"]
ROLL_GRID = _tokens["ROLL_GRID"]
KEY_WHITE = _tokens["KEY_WHITE"]
KEY_WHITE_SHADE = _tokens["KEY_WHITE_SHADE"]
KEY_BLACK = _tokens["KEY_BLACK"]
KEY_BLACK_TOP = _tokens["KEY_BLACK_TOP"]
KEY_EDGE = _tokens["KEY_EDGE"]
KEY_FALLBOARD = _tokens["KEY_FALLBOARD"]
KEY_FALLBOARD_EDGE = _tokens["KEY_FALLBOARD_EDGE"]
KEY_LABEL = _tokens["KEY_LABEL"]
KEY_GUIDE = _tokens["KEY_GUIDE"]
KEY_MEASURE_LINE = _tokens["KEY_MEASURE_LINE"]
LANE_BLACK = _tokens["LANE_BLACK"]
HANDLE_OUTLINE = _tokens["HANDLE_OUTLINE"]
HANDLE_GRIP = _tokens["HANDLE_GRIP"]
GRID_FAINT = _tokens["GRID_FAINT"]
GRID_SOFT = _tokens["GRID_SOFT"]
GRID_LINE = _tokens["GRID_LINE"]
GRID_STRONG = _tokens["GRID_STRONG"]
PAST_SHADE = _tokens["PAST_SHADE"]
OUT_OF_RANGE_SHADE = _tokens["OUT_OF_RANGE_SHADE"]
KEY_SEPARATOR = _tokens["KEY_SEPARATOR"]
PITCH_CURVE = _tokens["PITCH_CURVE"]
STRING_LINE = _tokens["STRING_LINE"]
FRET = _tokens["FRET"]
FRETLESS_LINE = _tokens["FRETLESS_LINE"]
FRETBOARD = _tokens["FRETBOARD"]
INLAY = _tokens["INLAY"]
TAB_LINE = _tokens["TAB_LINE"]
DRUM_SHELL = _tokens["DRUM_SHELL"]
DRUM_HEAD = _tokens["DRUM_HEAD"]
DRUM_CYMBAL = _tokens["DRUM_CYMBAL"]
DRUM_STAND = _tokens["DRUM_STAND"]
LANE_BACKGROUND = _tokens["LANE_BACKGROUND"]
LANE_BACKGROUND_ODD = _tokens["LANE_BACKGROUND_ODD"]
LANE_SELECTED = _tokens["LANE_SELECTED"]
LANE_MINE = _tokens["LANE_MINE"]
LANE_OPEN_FILL = _tokens["LANE_OPEN_FILL"]
LANE_MEASURE_LINE = _tokens["LANE_MEASURE_LINE"]
LANE_LOOP_FILL = _tokens["LANE_LOOP_FILL"]
LOOP_EDGE = _tokens["LOOP_EDGE"]
DRUM_LABEL_BACKGROUND = _tokens["DRUM_LABEL_BACKGROUND"]
BADGE_FILL = _tokens["BADGE_FILL"]
NOTE_GLOW = _tokens["NOTE_GLOW"]
NOTE_OUTLINE = _tokens["NOTE_OUTLINE"]
ANNOTATION = _tokens["ANNOTATION"]
ANNOTATION_FILL = _tokens["ANNOTATION_FILL"]
CHORD_CELL = _tokens["CHORD_CELL"]
CHORD_CELL_ODD = _tokens["CHORD_CELL_ODD"]
CHORD_CELL_CURRENT = _tokens["CHORD_CELL_CURRENT"]
SECTION_COLORS = tuple(_tokens[f"SECTION_{index}"] for index in range(1, 7))

# Same in both themes: the black veil over the library covers and the messages over the video, and the ink of the texts
# that go over a data color (the string dots).
SCRIM = QColor(0, 0, 0, 170)
SCRIM_SOFT = QColor(0, 0, 0, 150)
ON_DATA = QColor("#10130c")

# Data colors (hands, sources, compare, tracks, families, hits and errors): their own objects that `apply_palette` and
# `apply_theme` change in place with the chosen data palette and its theme variant.
DANGER = QColor("#ec5d4b")
SUCCESS = QColor("#67d283")
VIOLET = QColor("#af95df")
ACCENT_WARM = ACCENT
RIGHT_HAND = QColor(ACCENT)
LEFT_HAND = QColor("#56b4e9")
RIGHT_HAND_SOUNDING = QColor("#ffbf7f")
LEFT_HAND_SOUNDING = QColor("#7bcdfe")
COMPARE_SECOND_COLOR = QColor("#56b4e9")

# Mixer tracks: one color per track, the same in the Tracks panel, I play and the header. The drum pieces go in violets
# and the choirs in the light pink of the voice.
TRACK_COLORS = {
    "vocals": QColor("#e170a0"), "lead_vocals": QColor("#e170a0"), "backing_vocals": QColor("#f09ebe"),
    "drums": QColor("#7679de"), "kick": QColor("#6061c3"), "snare": QColor("#7679de"), "toms": QColor("#6b6dd0"),
    "hi_hat": QColor("#bcc1eb"), "ride": QColor("#a2a8e7"), "crash": QColor("#cfd2ed"),
    "bass": QColor("#52d0b3"), "guitar": QColor("#c5df66"), "piano": QColor("#f1eae3"), "other": QColor("#7e726a"),
}
# Instrument catalog families in I play.
FAMILY_COLORS = {
    "keyboard": QColor("#f1eae3"), "fretted": QColor("#c5df66"), "bowed": QColor("#ed756e"),
    "woodwind": QColor("#f49752"), "brass": QColor("#f4d660"), "harmonica": QColor("#8ec5ec"),
    "percussion": QColor("#7679de"), "voice": QColor("#e170a0"), "generic": QColor("#7e726a"),
}
TRACK_METER_HEIGHT = 3
FOCUS_WIDTH = 1
HIGH_CONTRAST_FOCUS_WIDTH = 3
HIGH_CONTRAST_NOTE_OUTLINE = 1.5

# Spacing (4 and 8 px grid), radii and sizes.
SPACE_1 = 4
SPACE_2 = 8
SPACE_3 = 12
SPACE_4 = 16
SPACE_5 = 24
SPACE_6 = 32
RADIUS = 8
RADIUS_SMALL = 6
ICON_SIZE = 18
ICON_BUTTON_SIZE = 34
HEADER_HEIGHT = 52
RAIL_WIDTH = 52
SIDEBAR_WIDTH = 372

# Typography.
FONT_FAMILY = "Inter"
DISPLAY_FONT_FAMILY = "Inter Display"  # the Inter variant for large sizes (chord symbol, data)
# Inter comes with the app (OFL-1.1, its license beside the files): the layouts are measured with it, so the interface
# cannot depend on the system having it. Only the weights the interface uses are shipped.
FONTS_DIR = Path(__file__).resolve().parent / "fonts"
FONT_SIZE = 13
FONT_SIZE_SMALL = 12
FONT_SIZE_CAPTION = 11
FONT_SIZE_TITLE = 15

# Movimiento (milisegundos).
DURATION_BASE = 180
DURATION_SLOW = 240
OVERLAY_HIDE_DELAY_MS = 2500


def rgba(color: QColor) -> str:
    return f"rgba({color.red()}, {color.green()}, {color.blue()}, {color.alpha()})"


def mix_colors(color: QColor, base: QColor, amount: float) -> QColor:
    """`color` placed with opacity `amount` over `base`, as an opaque color."""
    return QColor(*(round(top * amount + bottom * (1 - amount))
                    for top, bottom in zip(color.getRgb()[:3], base.getRgb()[:3], strict=False)))


# Notes held only by the sustain pedal: the head carries the hand color at 40% over the surface and the note name at
# 70% (dimmer than a played note, but legible). Each row is (token, color it is mixed from, amount).
RIGHT_HAND_HELD = QColor()
LEFT_HAND_HELD = QColor()
RIGHT_HAND_HELD_TEXT = QColor()
LEFT_HAND_HELD_TEXT = QColor()
TEXT_HELD = QColor()
HELD_MIXES = ((RIGHT_HAND_HELD, RIGHT_HAND, 0.4), (LEFT_HAND_HELD, LEFT_HAND, 0.4),
              (RIGHT_HAND_HELD_TEXT, RIGHT_HAND, 0.7), (LEFT_HAND_HELD_TEXT, LEFT_HAND, 0.7),
              (TEXT_HELD, TEXT, 0.7))


def _refresh_held_colors() -> None:
    """Rebuilds the dimmed tones from the current colors, in place."""
    for held, top, amount in HELD_MIXES:
        held.setRgb(mix_colors(top, SURFACE, amount).rgb())


_refresh_held_colors()


class _PaletteNotifier(QObject):
    """Notifies the views that stored a color (icons, styles, caches) that the data palette or the theme changed."""

    changed = Signal()


palette_notifier = _PaletteNotifier()
_active_palette = color_palettes.STANDARD
_is_high_contrast = False
_active_theme = DARK
_theme_choice = DARK
_is_following_system = False
_revision = 0


def revision() -> int:
    """Goes up with every theme or palette change: the drawing caches that paint with tokens add it to their key."""
    return _revision


def active_palette() -> str:
    return _active_palette


def theme_choice() -> str:
    """What was chosen in Settings (THEME_CHOICES)."""
    return _theme_choice


def is_light() -> bool:
    return _active_theme == LIGHT


def is_high_contrast() -> bool:
    return _is_high_contrast


def note_outline_width() -> float:
    """The width of the line around the notes of the viewers: none in the usual look, a thick one in high contrast."""
    return HIGH_CONTRAST_NOTE_OUTLINE if _is_high_contrast else 0.0


def focus_border_width() -> int:
    """The width of the border of the control that has the keyboard focus."""
    return HIGH_CONTRAST_FOCUS_WIDTH if _is_high_contrast else FOCUS_WIDTH


def _set_tokens() -> None:
    """Puts the value of every token for the current theme and contrast into its own object."""
    index = THEMES.index(_active_theme)
    for name, values in THEME_TOKENS.items():
        if _is_high_contrast:
            values = HIGH_CONTRAST_TOKENS.get(name, values)
        _tokens[name].setRgba(_color(values[index]).rgba())


def _set_data_colors(name: str) -> None:
    palettes = color_palettes.LIGHT_PALETTES if is_light() else color_palettes.PALETTES
    palette = palettes[name]
    if _is_high_contrast:
        palette = color_palettes.high_contrast_variant(palette, BACKGROUND.name())
    targets = [(RIGHT_HAND, palette.right_hand), (LEFT_HAND, palette.left_hand),
               (RIGHT_HAND_SOUNDING, palette.right_hand_sounding), (LEFT_HAND_SOUNDING, palette.left_hand_sounding),
               (COMPARE_SECOND_COLOR, palette.compare_second), (VIOLET, palette.compare),
               (SUCCESS, palette.success), (DANGER, palette.danger)]
    targets.extend((TRACK_COLORS[track], value) for track, value in palette.tracks.items())
    targets.extend((FAMILY_COLORS[family], value) for family, value in palette.families.items())
    for color, value in targets:
        color.setRgb(QColor(value).rgb())
    _refresh_held_colors()
    global _revision
    _revision += 1


def apply_palette(name: str, *, is_style_sheet_deferred: bool = False) -> None:
    """Sets the data palette `name` (color_palettes.PALETTE_NAMES), in its variant of the current theme, into the
    theme colors and notifies the change. See apply_theme for `is_style_sheet_deferred`."""
    global _active_palette
    _set_data_colors(name)
    _active_palette = name
    application = QApplication.instance()
    if application is not None:
        _apply_to_application(application, is_style_sheet_deferred)
    palette_notifier.changed.emit()


def system_theme() -> str:
    """The system theme (`QStyleHints.colorScheme`); if the system does not say, dark."""
    scheme = QGuiApplication.styleHints().colorScheme()
    return LIGHT if scheme == Qt.ColorScheme.Light else DARK


def resolve_theme(choice: str) -> str:
    return system_theme() if choice == SYSTEM else choice


def apply_theme(choice: str, application: QApplication | None = None, *,
                is_style_sheet_deferred: bool = False) -> None:
    """Sets the theme `choice` (THEME_CHOICES) live: changes every token in the same object, the data palette
    variant, the Qt palette and the style sheet, repaints everything and notifies through `palette_notifier`. With
    SYSTEM it follows the system changes while it stays chosen.

    At startup `is_style_sheet_deferred` leaves the style sheet for apply_style_sheet: building the main window's
    hundreds of widgets with the sheet already set polishes each one as it is added (2.5 s against 0.4 s), and the sheet
    is applied once to the finished window."""
    global _active_theme, _theme_choice, _is_following_system
    application = application or QApplication.instance()
    if choice not in THEME_CHOICES:
        raise ValueError(f"Unknown theme: {choice}")
    _theme_choice = choice
    _active_theme = resolve_theme(choice)
    if not _is_following_system:
        QGuiApplication.styleHints().colorSchemeChanged.connect(_follow_system_scheme)
        _is_following_system = True
    _set_tokens()
    _set_data_colors(_active_palette)
    _apply_to_application(application, is_style_sheet_deferred)
    palette_notifier.changed.emit()
    for widget in application.allWidgets():
        widget.update()


def apply_high_contrast(is_enabled: bool, *, is_style_sheet_deferred: bool = False) -> None:
    """Turns the high contrast variant of the theme on or off live: the tokens, the data palette (which keeps its
    choice, so it combines with the colorblind one), the Qt palette and the style sheet change in place and
    everything repaints. See apply_theme for `is_style_sheet_deferred`."""
    global _is_high_contrast
    _is_high_contrast = is_enabled
    _set_tokens()
    _set_data_colors(_active_palette)
    application = QApplication.instance()
    if application is not None:
        _apply_to_application(application, is_style_sheet_deferred)
    palette_notifier.changed.emit()
    if application is not None:
        for widget in application.allWidgets():
            widget.update()


def _follow_system_scheme(_scheme: Qt.ColorScheme) -> None:
    if _theme_choice == SYSTEM and resolve_theme(SYSTEM) != _active_theme:
        apply_theme(SYSTEM)


def with_alpha(color: QColor, alpha: int) -> QColor:
    result = QColor(color)
    result.setAlpha(alpha)
    return result


_fonts_lock = threading.Lock()
_are_fonts_loaded = False


def load_bundled_fonts() -> None:
    """Registers the app's Inter files with Qt, once per process and only once a QGuiApplication exists (Qt needs it).
    A file that does not load is logged and its texts use the system's fallback."""
    global _are_fonts_loaded
    if _are_fonts_loaded or QGuiApplication.instance() is None:
        return
    with _fonts_lock:
        if _are_fonts_loaded:
            return
        for path in sorted(FONTS_DIR.glob("*.ttf")):
            if QFontDatabase.addApplicationFont(str(path)) < 0:
                logger.error("Could not load the font %s", path)
        _are_fonts_loaded = True


def ui_font(pixel_size: int = FONT_SIZE, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    load_bundled_fonts()
    font = QFont(FONT_FAMILY)
    font.setPixelSize(pixel_size)
    font.setWeight(weight)
    return font


def display_font(pixel_size: int, weight: QFont.Weight = QFont.Weight.Medium) -> QFont:
    """Inter Display for large texts, with tabular figures."""
    load_bundled_fonts()
    font = QFont(DISPLAY_FONT_FAMILY)
    font.setPixelSize(pixel_size)
    font.setWeight(weight)
    font.setFeature(QFont.Tag("tnum"), 1)
    return font


def tabular_font(pixel_size: int = FONT_SIZE, weight: QFont.Weight = QFont.Weight.Medium) -> QFont:
    """Inter with tabular figures: times and numbers do not jitter when they change."""
    font = ui_font(pixel_size, weight)
    font.setFeature(QFont.Tag("tnum"), 1)
    return font


class _StyleBinding(QObject):
    """A widget's own style sheet built from the tokens: it is rebuilt on every theme or palette change. It is a
    child of the widget, so the connection is cut by itself when the widget is destroyed."""

    def __init__(self, widget: QWidget, build: Callable[[], str]) -> None:
        super().__init__(widget)
        self.widget = widget
        self.build = build
        palette_notifier.changed.connect(self.apply)
        self.apply()

    def apply(self) -> None:
        self.widget.setStyleSheet(self.build())


def bind_style_sheet(widget: QWidget, build: Callable[[], str]) -> None:
    """Sets on `widget` the sheet built by `build` and rebuilds it when the theme or palette change (replaces the
    widget's previous binding)."""
    previous = widget.findChild(_StyleBinding, options=Qt.FindChildOption.FindDirectChildrenOnly)
    if previous is not None:
        palette_notifier.changed.disconnect(previous.apply)
        previous.setParent(None)
        previous.deleteLater()
    _StyleBinding(widget, build)


def style_label(label, font: QFont, color: QColor | Callable[[], QColor], extra_rules: str = "") -> None:
    """Font and color of a QLabel that does not use the style sheet's typeface: the general `*` rule would beat
    setFont, so the family, size and weight go in its own sheet too (spacing and tabular figures stay in the
    QFont). The color is a token (or a function that computes it from the tokens): the sheet is rebuilt when the
    theme changes."""
    label.setFont(font)

    def build() -> str:
        current = color() if callable(color) else color
        return (f'font-family: "{font.family()}"; font-size: {font.pixelSize()}px; '
                f"font-weight: {font.weight().value}; color: {current.name()}; {extra_rules}")

    bind_style_sheet(label, build)


def apply_style_sheet(application: QApplication | None = None) -> None:
    """Sets the style sheet with the current tokens (what apply_theme left out when it was deferred)."""
    # Imported here because style_sheet reads the tokens of this module.
    from zapada.app.ui.style_sheet import build_style_sheet

    (application or QApplication.instance()).setStyleSheet(build_style_sheet())


def _apply_to_application(application: QApplication, is_style_sheet_deferred: bool = False) -> None:
    """The Qt palette, the typeface and, unless deferred, the style sheet with the current tokens."""
    application.setStyle("Fusion")
    palette = QPalette()
    roles = {
        QPalette.ColorRole.Window: BACKGROUND, QPalette.ColorRole.WindowText: TEXT,
        QPalette.ColorRole.Base: BACKGROUND, QPalette.ColorRole.AlternateBase: SURFACE,
        QPalette.ColorRole.Text: TEXT, QPalette.ColorRole.Button: SURFACE_RAISED,
        QPalette.ColorRole.ButtonText: TEXT, QPalette.ColorRole.Highlight: ACCENT,
        QPalette.ColorRole.HighlightedText: ON_ACCENT, QPalette.ColorRole.ToolTipBase: SURFACE_HOVER,
        QPalette.ColorRole.ToolTipText: TEXT, QPalette.ColorRole.PlaceholderText: TEXT_FAINT,
        QPalette.ColorRole.Light: BORDER_STRONG, QPalette.ColorRole.Mid: BORDER,
        QPalette.ColorRole.Dark: BACKGROUND, QPalette.ColorRole.Link: ACCENT_TEXT,
    }
    for role, color in roles.items():
        palette.setColor(role, color)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, TEXT_FAINT)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, TEXT_FAINT)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, TEXT_FAINT)
    application.setPalette(palette)
    application.setFont(ui_font())
    if not is_style_sheet_deferred:
        apply_style_sheet(application)
