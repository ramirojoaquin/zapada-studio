"""Every viewer with a time window zooms by the same factor per wheel notch and seeks with a click on its notes, not on
its label column (real events through QtTest)."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication

from zapada.app.viewers.drums.drum_viewer import DrumWidget
from zapada.app.viewers.percussion.percussion_viewer import PercussionWidget
from zapada.app.viewers.piano.piano_roll import PianoRollWidget
from zapada.app.viewers.scrolling_scene import ZOOM_FACTOR
from zapada.app.viewers.strings.string_viewer import StringViewerWidget
from zapada.app.viewers.strings.string_viewer_controls import STRING_VIEWER_KINDS
from zapada.app.viewers.strings.tablature import TablatureWidget
from zapada.app.viewers.voice.voice_viewer import VoiceWidget
from zapada.app.viewers.winds.fingering_lines import VALVES_VIEWER
from zapada.app.viewers.winds.fingering_viewers import FingeringCanvas
from zapada.audio.playback_clock import PlaybackClock

WIDGETS = {
    "tablature": lambda clock: TablatureWidget(clock),
    "strings": lambda clock: StringViewerWidget(clock, next(iter(STRING_VIEWER_KINDS.values()))),
    "fingering": lambda clock: FingeringCanvas(VALVES_VIEWER, clock),
    "roll": lambda clock: PianoRollWidget(clock),
    "drums": lambda clock: DrumWidget(clock),
    "percussion": lambda clock: PercussionWidget(clock),
    "voice": lambda clock: VoiceWidget(clock),
}


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def shown_widget(name: str):
    widget = WIDGETS[name](PlaybackClock(duration=60.0))
    widget.resize(900, 300)
    widget.show()
    QTest.qWaitForWindowExposed(widget)
    return widget


def roll_wheel(widget, notches: int) -> None:
    center = QPointF(widget.width() / 2, widget.height() / 2)
    event = QWheelEvent(center, widget.mapToGlobal(center), QPoint(0, 0), QPoint(0, 120 * notches),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(widget, event)


@pytest.mark.parametrize("name", WIDGETS)
def test_one_wheel_notch_zooms_every_viewer_by_the_same_factor(name):
    widget = shown_widget(name)
    widget.set_window_seconds(8.0)
    roll_wheel(widget, 1)
    assert widget.window_seconds == pytest.approx(8.0 * ZOOM_FACTOR)
    roll_wheel(widget, -2)
    assert widget.window_seconds == pytest.approx(8.0 * ZOOM_FACTOR ** -1)
    widget.close()


@pytest.mark.parametrize("name", WIDGETS)
def test_a_click_on_the_notes_seeks_and_one_on_the_labels_does_not(name):
    widget = shown_widget(name)
    spy = QSignalSpy(widget.seek_requested)
    if widget.label_column_width >= 1:
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=QPoint(int(widget.label_column_width / 2), 150))
        assert spy.count() == 0
    lane = widget.lane_rect() if name in ("fingering", "strings") else widget.plot_rect()
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=lane.center().toPoint())
    assert spy.count() == 1
    widget.close()
