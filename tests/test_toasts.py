"""Toasts: the stack is capped, an action toast stays open and the timer pauses while the mouse is over one."""
from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from zapada.app.ui import toasts
from zapada.app.ui.controls import IconButton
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


def test_a_toast_with_a_button_waits_for_the_person_and_an_info_one_goes_away(qtbot, monkeypatch) -> None:
    monkeypatch.setitem(toasts.TOAST_SECONDS, "info", 0.05)
    window = make_window(qtbot)
    host = window.host
    clicked = []
    actionable = host.show_message("2 steps made by an older version",
                                   actions=[("Reprocess", lambda: clicked.append(1))])
    passing = host.show_message("Saved")
    qtbot.waitUntil(lambda: passing not in host.toasts(), timeout=3000)
    qtbot.wait(200)
    assert actionable in host.toasts() and not actionable._timer.isActive()
    QApplication.sendEvent(actionable, QEvent(QEvent.Type.Leave))
    assert not actionable._timer.isActive()
    QTest.mouseClick(actionable.action_buttons[0], Qt.MouseButton.LeftButton)
    assert clicked == [1]
    qtbot.waitUntil(lambda: actionable not in host.toasts(), timeout=3000)


def test_clicking_the_action_runs_it_and_closes_the_toast_and_the_close_button_closes_another(qtbot) -> None:
    window = make_window(qtbot)
    host = window.host
    clicked = []
    actionable = host.show_message("2 steps made by an older version",
                                   actions=[("Reprocess", lambda: clicked.append(1))])
    plain = host.show_message("Saved")
    qtbot.wait(50)
    button = actionable.action_buttons[0]
    assert button.property("variant") == "primary"
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert clicked == [1]
    qtbot.waitUntil(lambda: actionable not in host.toasts(), timeout=3000)
    close = plain.findChild(IconButton)
    QTest.mouseClick(close, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: plain not in host.toasts(), timeout=3000)


def test_the_same_offer_again_takes_the_place_of_the_one_shown(qtbot) -> None:
    """A notice with the same kind and actions replaces the one shown (the Reprocess notice offered again with a new
    count is never doubled); one with another action, or a job's notice with its single button, never does."""
    window = make_window(qtbot)
    host = window.host
    first = host.show_message("2 steps to redo", "info", actions=[("Reprocess", lambda: None)])
    second = host.show_message("3 steps to redo", "info", actions=[("Reprocess", lambda: None)])
    assert first not in host.toasts() and second in host.toasts()
    other = host.show_message("Missing video", "info", actions=[("Redo Import", lambda: None)])
    failed = [host.show_message(f"Job {number} failed", "error", "Details", lambda: None) for number in (1, 2)]
    assert {second, other, *failed} <= set(host.toasts())
