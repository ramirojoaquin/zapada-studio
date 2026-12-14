"""A window as tall as its content: a wrapped label whose text grows after the window opens gets every line it needs,
the window shrinks back when the text is shorter, follows a change of width and keeps the height of its content."""
from __future__ import annotations

from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPushButton, QVBoxLayout

from zapada.app.ui.content_height import ContentHeight

LONG_TEXT = " ".join(["A sentence long enough to wrap over several lines in a narrow window."] * 6)


def make_window(qtbot) -> tuple[QDialog, QLabel]:
    window = QDialog()
    qtbot.addWidget(window)
    window.setMinimumWidth(320)
    label = QLabel("Short")
    label.setWordWrap(True)
    layout = QVBoxLayout(window)
    layout.addWidget(label)
    layout.addWidget(QPushButton("Close"))
    window.content_height = ContentHeight(window)
    window.show()
    qtbot.waitExposed(window)
    return window, label


def shows_whole(label: QLabel) -> bool:
    return label.heightForWidth(label.width()) <= label.height()


def test_a_text_that_grows_after_opening_makes_the_window_taller_and_a_shorter_one_shrinks_it(qtbot):
    window, label = make_window(qtbot)
    short_height = window.height()
    label.setText(LONG_TEXT)
    qtbot.waitUntil(lambda: window.height() > short_height)
    assert shows_whole(label)
    label.setText("Short")
    qtbot.waitUntil(lambda: window.height() == short_height)


def test_a_narrower_window_is_taller_and_a_wider_one_shorter(qtbot):
    window, label = make_window(qtbot)
    label.setText(LONG_TEXT)
    window.resize(900, window.height())
    qtbot.waitUntil(lambda: shows_whole(label))
    wide_height = window.height()
    window.resize(window.minimumWidth(), window.height())
    qtbot.waitUntil(lambda: window.height() > wide_height)
    assert shows_whole(label)
    window.resize(900, window.height())
    qtbot.waitUntil(lambda: window.height() == wide_height)
    assert shows_whole(label)


def test_the_window_keeps_the_height_of_its_content(qtbot):
    window, label = make_window(qtbot)
    label.setText(LONG_TEXT)
    qtbot.waitUntil(lambda: shows_whole(label))
    fitted = window.height()
    window.resize(window.width(), fitted - 40)
    assert window.height() == fitted and shows_whole(label)
    window.resize(window.width(), fitted + 200)
    assert window.height() == fitted


def test_a_child_shown_after_opening_is_laid_out_at_once(qtbot):
    """Showing a child lays the window out before the next event loop pass, so a click right after reaches it."""
    window, _ = make_window(qtbot)
    button = QPushButton("Shown later")
    button.hide()
    window.layout().insertWidget(1, button)
    QApplication.processEvents()
    button.show()
    assert button.height() > 0 and window.rect().contains(button.geometry())
