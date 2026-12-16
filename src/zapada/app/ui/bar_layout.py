"""The layout of the viewer bars: which of the 3 forms the same 6 zones take, and how Automatic picks one by the size
of the viewer.

Every viewer bar has the same zones in the same order (`Zone`): the part (what is heard and where), its transcription,
what is shown, how it is seen (the notes mode and the zoom), the settings of the viewer, and the window buttons. The
3 layouts place those zones differently:

- Two rows: "What you see" (part and transcription) above, "How it looks" (show, view and settings) below.
- Chips: one row; transcription, show and settings are chips that open their controls below.
- Minimal: one row with the part and the view; everything else in one "Viewer settings" panel.

Automatic (the default) picks by the viewer's own size against the widths each bar measures on its own controls
(`ZoneBar.layout_thresholds`): Two rows while the viewer is as wide as that bar's two rows read whole and tall enough
to give up a second row, Chips while its one row of chips reads whole, Minimal below that. The widths change with the
viewer, its options and the language (scripts/measure-bar-layouts.py prints them for every viewer). A layout is left
only once the size moved `HYSTERESIS_PIXELS` past its threshold, so a size on the edge does not flip back and forth.

Pure logic without Qt, so the thresholds are tested on their own."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class BarLayout(StrEnum):
    AUTOMATIC = "automatic"
    TWO_ROWS = "two-rows"
    CHIPS = "chips"
    MINIMAL = "minimal"


BAR_LAYOUTS = tuple(BarLayout)
FIXED_LAYOUTS = (BarLayout.TWO_ROWS, BarLayout.CHIPS, BarLayout.MINIMAL)
DEFAULT_BAR_LAYOUT = BarLayout.AUTOMATIC


class Zone(StrEnum):
    """The zones of a viewer bar, left to right."""

    PART = "part"
    TRANSCRIPTION = "transcription"
    SHOW = "show"
    VIEW = "view"
    SETTINGS = "settings"
    WINDOW = "window"


ZONES = tuple(Zone)
# The zones a layout may fold into a chip with its panel (the part, the view and the window always stay in the row).
FOLDABLE_ZONES = (Zone.TRANSCRIPTION, Zone.SHOW, Zone.SETTINGS)


@dataclass(frozen=True)
class LayoutThresholds:
    """Viewer sizes (in pixels) from which each layout reads whole."""

    two_rows_width: int
    two_rows_height: int
    chips_width: int


# Before a bar has measured itself, and for the height: the widths of the piano bar in English with its texts whole
# (scripts/measure-bar-layouts.py --level 2: 1160 px in two rows and 1189 in chips), and the viewer height under which a
# second row of controls (about 40 px) takes more than an eighth of the drawing.
DEFAULT_THRESHOLDS = LayoutThresholds(two_rows_width=1160, two_rows_height=330, chips_width=1190)
HYSTERESIS_PIXELS = 24


def choose_layout(width: int, height: int, current: BarLayout | None = None,
                  thresholds: LayoutThresholds = DEFAULT_THRESHOLDS) -> BarLayout:
    """The layout Automatic gives a viewer of `width` x `height`. The layout it has now (`current`) keeps its place
    until the size moves `HYSTERESIS_PIXELS` past the threshold that would change it."""
    rank = {BarLayout.TWO_ROWS: 2, BarLayout.CHIPS: 1, BarLayout.MINIMAL: 0}.get(current, -1)

    def margin(target_rank: int) -> int:
        # Staying in (or above) the layout costs less than entering it: the threshold moves by the margin.
        return -HYSTERESIS_PIXELS if rank >= target_rank else HYSTERESIS_PIXELS if rank >= 0 else 0

    if (width >= thresholds.two_rows_width + margin(2)
            and height >= thresholds.two_rows_height + margin(2)):
        return BarLayout.TWO_ROWS
    if width >= thresholds.chips_width + margin(1):
        return BarLayout.CHIPS
    return BarLayout.MINIMAL


def resolve_layout(setting: BarLayout | str, width: int, height: int, current: BarLayout | None = None,
                   thresholds: LayoutThresholds = DEFAULT_THRESHOLDS) -> BarLayout:
    """The layout a viewer shows: the fixed one chosen in the settings, or the one Automatic picks for its size."""
    setting = BarLayout(setting) if setting in BAR_LAYOUTS else DEFAULT_BAR_LAYOUT
    if setting != BarLayout.AUTOMATIC:
        return setting
    return choose_layout(width, height, current, thresholds)
