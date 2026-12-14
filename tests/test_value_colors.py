"""Stepper and speed values: muted at their default, accent text when changed, through style rules and properties."""
from __future__ import annotations

from zapada.app.ui import theme
from zapada.app.ui.controls import SpeedControl, Stepper
from zapada.app.ui.style_sheet import build_style_sheet


def test_a_stepper_value_follows_the_changed_property(qtbot) -> None:
    stepper = Stepper()
    qtbot.addWidget(stepper)
    stepper.setStyleSheet(build_style_sheet())
    stepper.set_value_text("3", is_default=False)
    assert stepper.value_label.property("changed") is True
    assert stepper.value_label.palette().windowText().color() == theme.ACCENT_TEXT
    stepper.set_value_text("0", is_default=True)
    assert stepper.value_label.property("changed") is False
    assert stepper.value_label.palette().windowText().color() == theme.TEXT_MUTED


def test_the_speed_value_is_muted_only_at_100_percent(qtbot) -> None:
    control = SpeedControl()
    qtbot.addWidget(control)
    control.setStyleSheet(build_style_sheet())
    control.set_speed(80)
    assert control.value_button.property("changed") is True
    control.set_speed(100)
    assert control.value_button.property("changed") is False
