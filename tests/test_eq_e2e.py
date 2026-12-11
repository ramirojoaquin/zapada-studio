"""Per-track equalizer in the mixer (COMP-18), with real clicks: each knob changes the mix state, goes back
to flat with a double click and right click, and all at once with a right click on the EQ button."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from test_mix_ui_e2e import click, right_click
from test_mixer_e2e import band_work, double_click, open_band_work, open_mixer, state, strip, window  # noqa: F401

from zapada.audio.equalizer import DEFAULT_MID_HZ, FLAT_EQ

pytestmark = pytest.mark.usefixtures("process_pool")

LEFT = Qt.MouseButton.LeftButton
NO_MODIFIER = Qt.KeyboardModifier.NoModifier

BANDS = {
    "low": ("low_db", 6.0, 0.0),
    "mid": ("mid_db", -6.0, 0.0),
    "mid_hz": ("mid_hz", 2000.0, DEFAULT_MID_HZ),
    "high": ("high_db", 8.0, 0.0),
    "high_pass": ("high_pass_hz", 120.0, 0.0),
}


def open_eq(qtbot, window, track: str = "piano"):
    open_mixer(qtbot, window)
    tile = strip(window, track)
    click(tile.eq_button)
    qtbot.waitUntil(tile.eq_popover.isVisible, timeout=3000)
    return tile


def point_at(knob, value: float) -> QPoint:
    return QPoint(round(knob._x_of(value)), knob.height() // 2)


def saved_eq(window, track: str = "piano"):
    return state(window).settings(track).eq


def test_the_eq_popover_is_hidden_until_the_eq_button_is_clicked(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_mixer(qtbot, window)
    tile = strip(window, "piano")
    assert not tile.eq_popover.isVisible()
    click(tile.eq_button)
    assert tile.eq_popover.isVisible()
    click(tile.eq_button)
    assert not tile.eq_popover.isVisible()


@pytest.mark.parametrize("band", list(BANDS))
def test_each_eq_knob_changes_the_mix_resets_with_right_click_and_with_double_click(qtbot, window, band_work, band):
    open_band_work(qtbot, window, band_work)
    tile = open_eq(qtbot, window)
    field, target, flat = BANDS[band]
    knob = tile.eq_knobs[band]
    QTest.mouseClick(knob, LEFT, NO_MODIFIER, point_at(knob, target))
    assert getattr(saved_eq(window), field) == pytest.approx(target, rel=0.15, abs=0.6)
    right_click(knob)
    assert getattr(saved_eq(window), field) == flat
    assert knob.value() == flat
    QTest.mouseClick(knob, LEFT, NO_MODIFIER, point_at(knob, target))
    assert getattr(saved_eq(window), field) != flat
    double_click(knob, point_at(knob, target))
    assert getattr(saved_eq(window), field) == flat


def test_the_eq_button_right_click_flattens_every_knob(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    tile = open_eq(qtbot, window)
    for band, (_field, target, _flat) in BANDS.items():
        QTest.mouseClick(tile.eq_knobs[band], LEFT, NO_MODIFIER, point_at(tile.eq_knobs[band], target))
    assert saved_eq(window) != FLAT_EQ
    right_click(tile.eq_button)
    assert saved_eq(window) == FLAT_EQ
    for band, (_field, _target, flat) in BANDS.items():
        assert tile.eq_knobs[band].value() == flat
