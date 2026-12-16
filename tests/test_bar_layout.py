"""Automatic layout of the viewer bars: thresholds and hysteresis (pure logic)."""
from __future__ import annotations

import pytest

from zapada.app.ui.bar_layout import (
    DEFAULT_THRESHOLDS,
    HYSTERESIS_PIXELS,
    BarLayout,
    LayoutThresholds,
    choose_layout,
    resolve_layout,
)

THRESHOLDS = LayoutThresholds(two_rows_width=1000, two_rows_height=300, chips_width=800)


@pytest.mark.parametrize(("width", "height", "expected"), [
    (1400, 700, BarLayout.TWO_ROWS),
    (1000, 300, BarLayout.TWO_ROWS),
    (999, 700, BarLayout.CHIPS),
    (1400, 299, BarLayout.CHIPS),
    (800, 700, BarLayout.CHIPS),
    (799, 700, BarLayout.MINIMAL),
    (400, 200, BarLayout.MINIMAL),
])
def test_without_a_current_layout_the_thresholds_decide(width, height, expected):
    assert choose_layout(width, height, None, THRESHOLDS) == expected


def test_a_layout_is_kept_until_the_size_moves_past_the_margin():
    margin = HYSTERESIS_PIXELS
    assert choose_layout(1000 - margin, 700, BarLayout.TWO_ROWS, THRESHOLDS) == BarLayout.TWO_ROWS
    assert choose_layout(1000 - margin - 1, 700, BarLayout.TWO_ROWS, THRESHOLDS) == BarLayout.CHIPS
    assert choose_layout(1400, 300 - margin, BarLayout.TWO_ROWS, THRESHOLDS) == BarLayout.TWO_ROWS
    assert choose_layout(1400, 300 - margin - 1, BarLayout.TWO_ROWS, THRESHOLDS) == BarLayout.CHIPS
    assert choose_layout(800 - margin, 700, BarLayout.CHIPS, THRESHOLDS) == BarLayout.CHIPS
    assert choose_layout(800 - margin - 1, 700, BarLayout.CHIPS, THRESHOLDS) == BarLayout.MINIMAL


def test_a_bigger_layout_is_entered_only_past_the_margin():
    margin = HYSTERESIS_PIXELS
    assert choose_layout(1000 + margin - 1, 700, BarLayout.CHIPS, THRESHOLDS) == BarLayout.CHIPS
    assert choose_layout(1000 + margin, 700, BarLayout.CHIPS, THRESHOLDS) == BarLayout.TWO_ROWS
    assert choose_layout(800 + margin - 1, 700, BarLayout.MINIMAL, THRESHOLDS) == BarLayout.MINIMAL
    assert choose_layout(800 + margin, 700, BarLayout.MINIMAL, THRESHOLDS) == BarLayout.CHIPS


def test_a_size_on_the_edge_does_not_flip_back_and_forth():
    layout = None
    for width in (1000, 990, 1001, 985, 1010, 980):
        layout = choose_layout(width, 700, layout, THRESHOLDS)
        assert layout == BarLayout.TWO_ROWS


def test_a_fixed_setting_wins_over_the_size():
    assert resolve_layout(BarLayout.MINIMAL, 1900, 900) == BarLayout.MINIMAL
    assert resolve_layout(BarLayout.TWO_ROWS, 500, 200) == BarLayout.TWO_ROWS
    assert resolve_layout("chips", 500, 200) == BarLayout.CHIPS


def test_automatic_and_unknown_settings_pick_by_size():
    wide = DEFAULT_THRESHOLDS.two_rows_width + HYSTERESIS_PIXELS
    tall = DEFAULT_THRESHOLDS.two_rows_height + HYSTERESIS_PIXELS
    assert resolve_layout(BarLayout.AUTOMATIC, wide, tall) == BarLayout.TWO_ROWS
    assert resolve_layout("sideways", wide, tall) == BarLayout.TWO_ROWS
    assert resolve_layout(BarLayout.AUTOMATIC, 300, 200) == BarLayout.MINIMAL
