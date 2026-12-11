"""New shortcuts of package E with real keys on the window with a work open: Ctrl+R records a take (fake microphone),
Ctrl+Shift+K cycles the count-in and Ctrl+Shift+M opens the annotation at the current position."""
from __future__ import annotations

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

# The tests reuse the fake window, microphone and camera of the takes.
from test_takes_e2e import SECONDS, backend, camera, english, play_into_microphone, window  # noqa: F401
from video_work import make_video_work

from zapada.app.work.annotations_panel import AnnotationDialog
from zapada.audio.takes import read_takes

pytestmark = pytest.mark.usefixtures("process_pool")

CTRL = Qt.KeyboardModifier.ControlModifier
CTRL_SHIFT = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier


@pytest.fixture
def work_view(qtbot, window, tmp_path):
    root = make_video_work(tmp_path / "obra", SECONDS, stage=[{"viewer": "piano", "part": ""}]).root
    window.open_work(root)
    view = window.work_view
    qtbot.waitUntil(lambda: not view.sources_task.is_running, timeout=15000)
    qtbot.waitUntil(view.controller.is_mix_loaded, timeout=15000)
    qtbot.waitUntil(lambda: view.controller.clock.duration > SECONDS - 1, timeout=15000)
    return view


def test_ctrl_r_starts_and_ends_a_take(qtbot, window, work_view, backend):
    QTest.keyClick(window, Qt.Key.Key_R, CTRL)
    qtbot.waitUntil(lambda: work_view.takes.is_recording(), timeout=5000)
    play_into_microphone(qtbot, backend)
    QTest.keyClick(window, Qt.Key.Key_R, CTRL)
    qtbot.waitUntil(lambda: len(read_takes(work_view.paths)) == 1, timeout=10000)
    assert not work_view.takes.is_recording() and work_view.takes.armed_term()


def test_ctrl_shift_k_cycles_the_count_in(window, work_view):
    controller = work_view.controller
    first = controller.click_settings().count_in_bars
    QTest.keyClick(window, Qt.Key.Key_K, CTRL_SHIFT)
    second = controller.click_settings().count_in_bars
    assert second != first
    QTest.keyClick(window, Qt.Key.Key_K, CTRL_SHIFT)
    assert controller.click_settings().count_in_bars not in (second,)


def test_ctrl_shift_m_opens_the_annotation_at_the_current_position(qtbot, window, work_view):
    work_view.controller.seek(2.0)
    opened: list[AnnotationDialog] = []

    def inspect_and_close() -> None:
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, AnnotationDialog):
            opened.append(dialog)
            dialog.reject()
        else:
            QTimer.singleShot(50, inspect_and_close)

    QTimer.singleShot(100, inspect_and_close)
    QTest.keyClick(window, Qt.Key.Key_M, CTRL_SHIFT)
    assert len(opened) == 1 and opened[0].result() == QDialog.DialogCode.Rejected
