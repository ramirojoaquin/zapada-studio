"""La perilla del ecualizador (EqKnob): rangos, pasos, apagado del pasa altos y reposición al valor plano."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest

from zapada.app.mixer.mixer_controls import EqKnob, frequency_text, gain_text

LEFT = Qt.MouseButton.LeftButton
NO_MODIFIER = Qt.KeyboardModifier.NoModifier


def make_gain_knob(qtbot) -> EqKnob:
    knob = EqKnob("low", -12.0, 12.0, 0.0, gain_text)
    knob.resize(70, 16)
    qtbot.addWidget(knob)
    return knob


def make_high_pass_knob(qtbot) -> EqKnob:
    knob = EqKnob("high_pass", 20.0, 500.0, 0.0, frequency_text, step=5.0, is_logarithmic=True, has_off=True)
    knob.resize(70, 16)
    qtbot.addWidget(knob)
    return knob


def point_at(knob: EqKnob, value: float) -> QPoint:
    return QPoint(round(knob._x_of(value)), knob.height() // 2)


def test_a_click_sets_the_gain_in_half_db_steps(qtbot):
    knob = make_gain_knob(qtbot)
    with qtbot.waitSignal(knob.value_changed):
        QTest.mouseClick(knob, LEFT, NO_MODIFIER, point_at(knob, 6.0))
    assert knob.value() == pytest.approx(6.0, abs=0.5)
    assert knob.value() * 2 == round(knob.value() * 2)


def test_the_value_never_leaves_the_range(qtbot):
    knob = make_gain_knob(qtbot)
    QTest.mouseClick(knob, LEFT, NO_MODIFIER, QPoint(knob.width() - 1, 8))
    assert knob.value() == pytest.approx(12.0, abs=0.5)
    QTest.mouseClick(knob, LEFT, NO_MODIFIER, QPoint(0, 8))
    assert knob.value() == -12.0


def test_reset_returns_to_flat_and_signals_once(qtbot):
    knob = make_gain_knob(qtbot)
    knob.set_value(5.0)
    with qtbot.waitSignal(knob.value_changed) as signal:
        knob.reset()
    assert signal.args == [0.0]
    with qtbot.assertNotEmitted(knob.value_changed):
        knob.reset()


def test_set_value_does_not_signal(qtbot):
    knob = make_gain_knob(qtbot)
    with qtbot.assertNotEmitted(knob.value_changed):
        knob.set_value(-7.5)
    assert knob.value() == -7.5


def test_the_high_pass_turns_off_at_the_left_edge_and_runs_log_up_to_500(qtbot):
    knob = make_high_pass_knob(qtbot)
    QTest.mouseClick(knob, LEFT, NO_MODIFIER, QPoint(knob.width() - 1, 8))
    assert knob.value() == pytest.approx(500.0, abs=40)
    QTest.mouseClick(knob, LEFT, NO_MODIFIER, QPoint(0, 8))
    assert knob.value() == 0.0
    assert 0.0 < knob._fraction_of(100.0) < 1.0


def test_the_wheel_moves_the_value(qtbot):
    knob = make_gain_knob(qtbot)
    event = QWheelEvent(QPointF(10, 8), QPointF(10, 8), QPoint(), QPoint(0, 120), Qt.MouseButton.NoButton,
                        NO_MODIFIER, Qt.ScrollPhase.NoScrollPhase, False)
    knob.wheelEvent(event)
    assert knob.value() > 0


def test_texts():
    assert gain_text(0.0) == "0 dB"
    assert gain_text(3.0) == "+3.0 dB"
    assert frequency_text(0.0) == "off"
    assert frequency_text(1500.0) == "1.5 kHz"
    assert frequency_text(80.0) == "80 Hz"
