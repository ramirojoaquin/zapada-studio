"""Controles del mezclador: la escala en dB de faders y vúmetros, la ley del panorama que muestran y
el comportamiento del vúmetro (caída, retención del pico y luz de saturación)."""
from __future__ import annotations

import math
import time

import pytest
from PySide6.QtWidgets import QApplication

from zapada.app.mixer import mixer_controls
from zapada.app.i18n import install_language
from zapada.app.mixer.mixer_controls import (ChannelFader, ChannelMeter, PanControl, format_db, meter_fraction, pan_text,
                                       percent_to_db, percent_to_position, position_to_percent)


@pytest.fixture(autouse=True)
def english():
    install_language("en")
    yield
    install_language("en")


def test_the_track_fader_is_linear_in_amplitude_and_the_master_is_cubic():
    assert percent_to_db(100) == pytest.approx(0.0)
    assert percent_to_db(50) == pytest.approx(20 * math.log10(0.5))
    assert percent_to_db(50, 3) == pytest.approx(60 * math.log10(0.5))
    assert math.isinf(percent_to_db(0))
    assert format_db(100) == "0.0" and format_db(0) == "-inf"


def test_position_and_percent_are_inverse_across_the_scale():
    for exponent in (1, 3):
        assert percent_to_position(100, exponent) == pytest.approx(1.0)
        assert percent_to_position(0, exponent) == pytest.approx(0.0)
        audible = [percent for percent in range(1, 101) if percent_to_db(percent, exponent) > -55]
        for percent in audible[::5]:
            assert abs(position_to_percent(percent_to_position(percent, exponent), exponent) - percent) <= 1


def test_the_meter_fraction_maps_the_decibel_floor_to_zero_and_full_scale_to_one():
    assert meter_fraction(0.0) == 0.0
    assert meter_fraction(1.0) == pytest.approx(1.0)
    assert meter_fraction(10 ** (-60 / 20)) == pytest.approx(0.0, abs=1e-6)
    assert meter_fraction(0.5) == pytest.approx(1.0 - 6.02 / 60.0, abs=1e-3)


def test_the_pan_text_goes_from_the_center_to_a_side():
    assert (pan_text(0), pan_text(-30), pan_text(30)) == ("C", "L 30", "R 30")


def test_the_meter_rises_at_once_falls_slowly_and_holds_the_peak(qtbot):
    meter = ChannelMeter()
    qtbot.addWidget(meter)
    meter.resize(11, 100)
    meter.set_levels(1.0, 0.1)
    left, right = meter.shown()
    assert left == pytest.approx(1.0) and 0.0 < right < left
    time.sleep(0.1)
    meter.set_levels(0.0, 0.0)
    assert meter.shown()[0] < left and meter.shown()[0] > 0.5
    assert meter._held[0] == pytest.approx(1.0)
    meter.reset()
    assert meter.shown() == (0.0, 0.0)


def test_the_clip_light_latches_until_clicked(qtbot):
    meter = ChannelMeter()
    qtbot.addWidget(meter)
    meter.set_levels(0.5, 0.5)
    assert not meter.is_clipping
    meter.set_levels(0.5, 1.0)
    meter.set_levels(0.0, 0.0)
    assert meter.is_clipping
    meter.clear()
    assert not meter.is_clipping


def test_the_fader_and_the_pan_set_silently_and_reset_to_their_defaults(qtbot):
    fader, pan = ChannelFader(), PanControl()
    for widget in (fader, pan):
        qtbot.addWidget(widget)
    emitted: list[int] = []
    fader.value_changed.connect(emitted.append)
    pan.value_changed.connect(emitted.append)
    fader.set_value(40)
    pan.set_value(-30)
    assert emitted == [] and fader.value() == 40 and pan.value() == -30
    fader.reset()
    pan.reset()
    assert emitted == [100, 0] and fader.value() == 100 and pan.value() == 0
    assert mixer_controls.PAN_RANGE == 100
    QApplication.processEvents()


def test_the_track_fader_has_fine_resolution_below_minus_40_db_and_minus_inf_only_at_the_bottom():
    fader = ChannelFader(digits=4)
    top, bottom = fader._track_bounds()
    values = {fader._percent_at(y) for y in range(top, bottom + 1)}
    audible = sorted(value for value in values if value > 0)
    assert min(audible) < 1.0
    quiet = [value for value in audible if percent_to_db(value) < -40]
    assert len(quiet) >= 8
    assert 0 in values and all(value > 0 for value in values if percent_to_position(value) > 0.0)
    assert abs(percent_to_db(fader._percent_at(fader._y_of(percent_from_db(-48)))) - -48) < 1.5
    assert position_to_percent(0.2, digits=4) < 1.0 and position_to_percent(1.0, digits=4) == 100


def percent_from_db(decibels: float) -> float:
    return 100.0 * 10.0 ** (decibels / 20.0)
