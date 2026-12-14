"""Toasts: the stack is capped, an action toast stays open and the timer pauses while the mouse is over one."""
from __future__ import annotations

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QWidget

from zapada.app.ui.toasts import MAX_TOASTS, ToastHost


def make_window(qtbot) -> QWidget:
    """A window with a toast host as `window.host`."""
    window = QWidget()
    qtbot.addWidget(window)
    window.resize(800, 600)
    window.show()
    host = ToastHost(window)
    window.host = host
    return window


def test_the_stack_keeps_at_most_the_maximum_number_of_toasts(qtbot) -> None:
    window = make_window(qtbot)
    host = window.host
    for number in range(MAX_TOASTS + 1):
        host.show_message(f"message {number}")
    assert len(host.toasts()) == MAX_TOASTS


def test_keep_open_stops_the_timer(qtbot) -> None:
    window = make_window(qtbot)
    host = window.host
    toast = host.show_message("stays")
    assert toast._timer.isActive()
    toast.keep_open()
    assert not toast._timer.isActive()


def test_hovering_a_toast_pauses_its_timer_and_leaving_resumes_it(qtbot) -> None:
    window = make_window(qtbot)
    host = window.host
    toast = host.show_message("hover")
    QApplication.sendEvent(toast, QEvent(QEvent.Type.Enter))
    assert not toast._timer.isActive()
    QApplication.sendEvent(toast, QEvent(QEvent.Type.Leave))
    assert toast._timer.isActive()
