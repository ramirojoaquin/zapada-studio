"""Shortcuts with real keys on the window with a work open: Ctrl+Shift+K cycles the count-in and Ctrl+Shift+M opens
the annotation at the current position."""
from __future__ import annotations

import pytest
from practice_window import SECONDS, backend, english, window  # noqa: F401
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog
from video_work import make_video_work

from zapada.app.work.annotations_panel import AnnotationDialog

pytestmark = pytest.mark.usefixtures("process_pool")

CTRL = Qt.KeyboardModifier.ControlModifier
CTRL_SHIFT = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier


@pytest.fixture
def work_view(qtbot, window, tmp_path):
    root = make_video_work(tmp_path / "work", SECONDS, stage=[{"viewer": "piano", "part": ""}]).root
    window.open_work(root)
    view = window.work_view
    qtbot.waitUntil(lambda: not view.sources_task.is_running, timeout=15000)
    qtbot.waitUntil(lambda: view.controller._is_mix_loaded, timeout=15000)
    qtbot.waitUntil(lambda: view.controller.clock.duration > SECONDS - 1, timeout=15000)
    return view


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
