"""The Sensitivity slider and the Engine combo of the part viewers, driven with real clicks and key presses; nothing
transcribes but a stand-in engine (the controller's other reactions are covered in test_note_choices.py and
test_note_choice_options.py)."""
from __future__ import annotations

import io

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionSlider, QWidget
from test_note_choice_options import bass_part
from test_note_choices import bass_work
from test_track_transcription import FakeEngine, raw
from ui_clicks import click

from zapada.app.tasks.jobs import JobQueue
from zapada.app.viewers.note_choice_options import (
    AUTOMATIC_ENGINE,
    EngineOption,
    NoteChoiceController,
    NoteChoiceOptions,
    NoteChoiceState,
)
from zapada.progress import ProgressReporter
from zapada.transcription.track_notes import read_tracks_manifest
from zapada.transcription.track_transcription import transcribe_track

ENGINES = (EngineOption("swift-f0", True, True, 0.84), EngineOption("basic-pitch", True, False, 0.61),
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


def test_the_engine_combo_lists_the_automatic_choice_first_and_choosing_one_reports_it(qtbot, options):
    chosen: list[str] = []
    options.engine_chosen.connect(chosen.append)
    combo = options.engine_combo
    assert [combo.itemData(index) for index in range(combo.count())] == [AUTOMATIC_ENGINE, "swift-f0", "basic-pitch",
                                                                         "transkun"]
    assert combo.itemText(0) == "Automatic: SwiftF0" and combo.itemText(1) == "SwiftF0"
    assert combo.itemText(3) == "Transkun (transcribe)"
    assert combo.itemData(2, Qt.ItemDataRole.ToolTipRole) == "Scores 61 of 100 against this track's audio"
    assert combo.currentData() == AUTOMATIC_ENGINE
    combo.setFocus()
    QTest.keyClick(combo, Qt.Key.Key_Down)
    assert chosen == ["swift-f0"] and combo.currentData() == "swift-f0"
    right_click(combo)
    assert chosen == ["swift-f0", AUTOMATIC_ENGINE]


def test_a_chosen_engine_by_name_shows_as_itself_and_not_as_automatic(qtbot, options):
    options.set_state(NoteChoiceState(track="bass", notes_source="track-bass", engines=ENGINES, engine="swift-f0",
                                      sensitivity=0, is_adjustable=True, is_transcribing=False, is_automatic=False))
    assert options.engine_combo.currentData() == "swift-f0"


def choose_in_combo(qtbot, combo, data: str) -> None:
    """Opens the list with a click, moves to the item whose data is `data` with the arrows and chooses it with Enter
    (as tests/test_track_spectrogram_e2e.py does)."""
    click(combo)
    popup = combo.view()
    qtbot.waitUntil(popup.isVisible)
    target = combo.findData(data)
    key = Qt.Key.Key_Down if target > combo.currentIndex() else Qt.Key.Key_Up
    for _ in range(combo.count()):
        if popup.currentIndex().row() == target:
            break
        QTest.keyClick(popup, key)
    QTest.keyClick(popup, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: not popup.isVisible())


def test_clicking_an_engine_keeps_it_as_the_persons_choice_and_automatic_gives_the_choice_back(qtbot, tmp_path):
    """A transcribed bass whose Basic Pitch notes miss half the melody: the automatic choice is SwiftF0; clicking
    Basic Pitch makes it the person's choice, and clicking "Automatic: SwiftF0" gives the choice back to the app."""
    paths = bass_work(tmp_path)
    fake = FakeEngine([raw(45, 1.0, 3.95)], events_by_engine={"basic-pitch": [raw(45, 1.0, 1.6)]})
    transcribe_track(paths.root, "bass", "bass-4-string", ProgressReporter(io.StringIO()), fake)
    entry = read_tracks_manifest(paths)["tracks"]["bass"]
    assert entry["recommended_engine"] == "swift-f0" and entry["engine_choice"] == "automatic"
    options = NoteChoiceOptions()
    qtbot.addWidget(options)
    options.show()
    queue = JobQueue()
    controller = NoteChoiceController({"piano": options}, lambda _viewer: bass_part(), lambda: ["piano"], queue,
                                      lambda _track: None)
    controller.open_work(paths.root)
    controller.refresh()
    combo = options.engine_combo
    assert combo.currentText() == "Automatic: SwiftF0"
    choose_in_combo(qtbot, combo, "basic-pitch")
    entry = read_tracks_manifest(paths)["tracks"]["bass"]
    assert entry["engine"] == "basic-pitch" and entry["engine_choice"] == "user"
    assert combo.currentText() == "Basic Pitch"
    choose_in_combo(qtbot, combo, AUTOMATIC_ENGINE)
    entry = read_tracks_manifest(paths)["tracks"]["bass"]
    assert entry["engine"] == "swift-f0" and entry["engine_choice"] == "automatic"
    assert combo.currentText() == "Automatic: SwiftF0"


def test_a_part_that_cannot_be_adjusted_locks_both_controls_and_offers_transcribe_again(qtbot, options):
    requested: list[bool] = []
    options.retranscribe_requested.connect(lambda: requested.append(True))
    options.set_state(make_state(is_adjustable=False))
    assert not options.slider.isEnabled() and not options.engine_combo.isEnabled()
    assert options.retranscribe_button.isVisible()
    QTest.mouseClick(options.retranscribe_button, Qt.MouseButton.LeftButton)
    assert requested == [True]
