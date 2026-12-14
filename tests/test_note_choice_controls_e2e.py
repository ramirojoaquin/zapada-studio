"""The Sensitivity slider and the Engine combo of the part viewers, driven with real clicks and key presses; nothing
transcribes (the controller's reactions are covered in test_note_choices.py and test_note_choice_options.py)."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionSlider, QWidget

from zapada.app.viewers.note_choice_options import EngineOption, NoteChoiceOptions, NoteChoiceState

ENGINES = (EngineOption("swift-f0", True, True), EngineOption("basic-pitch", True, False),
           EngineOption("transkun", False, False))


def make_state(engine: str = "swift-f0", sensitivity: int = 0, is_adjustable: bool = True) -> NoteChoiceState:
    return NoteChoiceState(track="bass", notes_source="track-bass", engines=ENGINES, engine=engine,
                           sensitivity=sensitivity, is_adjustable=is_adjustable, is_transcribing=False)


@pytest.fixture
def options(qtbot) -> NoteChoiceOptions:
    widget = NoteChoiceOptions()
    qtbot.addWidget(widget)
    widget.show()
    widget.set_state(make_state())
    return widget


def groove_point(options: NoteChoiceOptions, fraction: float) -> QPoint:
    """A point of the slider's groove at `fraction` of its length."""
    slider = options.slider
    style_option = QStyleOptionSlider()
    slider.initStyleOption(style_option)
    groove = slider.style().subControlRect(QStyle.ComplexControl.CC_Slider, style_option,
                                           QStyle.SubControl.SC_SliderGroove, slider)
    return QPoint(groove.left() + int(groove.width() * fraction), groove.center().y())


def right_click(widget: QWidget) -> None:
    """What the window system delivers for a right click: the context menu event of the mouse, which these controls
    turn into their reset."""
    point = widget.rect().center()
    QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, widget.mapToGlobal(point)))


def test_a_click_on_the_groove_moves_the_sensitivity_and_commits_it(qtbot, options):
    committed: list[int] = []
    options.sensitivity_committed.connect(committed.append)
    QTest.mouseClick(options.slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     groove_point(options, 0.95))
    assert options.slider.value() == 1 and committed == [1]
    assert options.value_label.text() == "+1"
    QTest.mouseClick(options.slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     groove_point(options, 0.02))
    assert options.slider.value() == 0 and committed == [1, 0]


def test_dragging_the_handle_previews_and_releasing_commits(qtbot, options):
    previewed: list[int] = []
    committed: list[int] = []
    options.sensitivity_previewed.connect(previewed.append)
    options.sensitivity_committed.connect(committed.append)
    slider = options.slider
    style_option = QStyleOptionSlider()
    slider.initStyleOption(style_option)
    handle = slider.style().subControlRect(QStyle.ComplexControl.CC_Slider, style_option,
                                           QStyle.SubControl.SC_SliderHandle, slider).center()
    QTest.mousePress(slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, handle)
    assert options.is_dragging()
    QTest.mouseMove(slider, groove_point(options, 0.9))
    QTest.mouseRelease(slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, groove_point(options, 0.9))
    assert not options.is_dragging()
    assert slider.value() > 0 and previewed and previewed[-1] == slider.value()
    assert committed and committed[-1] == slider.value()
    assert options.value_label.text() == f"+{slider.value()}"


def test_a_right_click_returns_the_sensitivity_to_the_measured_cut(qtbot, options):
    options.set_state(make_state(sensitivity=-4))
    assert options.slider.value() == -4 and options.value_label.text() == "-4"
    committed: list[int] = []
    options.sensitivity_committed.connect(committed.append)
    right_click(options.slider)
    assert committed == [0]


def test_the_engine_combo_lists_the_engines_and_choosing_one_reports_it(qtbot, options):
    chosen: list[str] = []
    options.engine_chosen.connect(chosen.append)
    combo = options.engine_combo
    assert [combo.itemData(index) for index in range(combo.count())] == ["swift-f0", "basic-pitch", "transkun"]
    assert combo.itemText(0) == "SwiftF0 (recommended)" and combo.itemText(2) == "Transkun (transcribe)"
    assert combo.currentData() == "swift-f0"
    combo.setFocus()
    QTest.keyClick(combo, Qt.Key.Key_Down)
    assert chosen == ["basic-pitch"] and combo.currentData() == "basic-pitch"
    right_click(combo)
    assert chosen == ["basic-pitch", "swift-f0"]


def test_a_part_that_cannot_be_adjusted_locks_both_controls_and_offers_transcribe_again(qtbot, options):
    requested: list[bool] = []
    options.retranscribe_requested.connect(lambda: requested.append(True))
    options.set_state(make_state(is_adjustable=False))
    assert not options.slider.isEnabled() and not options.engine_combo.isEnabled()
    assert options.retranscribe_button.isVisible()
    QTest.mouseClick(options.retranscribe_button, Qt.MouseButton.LeftButton)
    assert requested == [True]
