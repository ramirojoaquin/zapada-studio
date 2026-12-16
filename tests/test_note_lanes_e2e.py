"""The lane piano roll of the fingering viewers with real clicks on the whole window: Valves opens in Scroll with the
first time hint, pointing at a note shows its tooltip and hides the hint for good, the Compact button goes to the
chips lane and back, and the Harmonics chip writes the harmonic number and is saved per work.

It uses the window and the sax work of test_fingering_viewers_e2e (double player, no audio or models)."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QToolTip
from test_fingering_viewers_e2e import make_sax_work
from test_stage_e2e import (  # noqa: F401
    bar,
    click,
    click_in_popup,
    click_menu_action,
    english,
    open_part_menu,
    open_work_in_part,
    window,
)
from ui_clicks import reveal, right_click

from zapada.app.viewers.winds.fingering_lines import HARMONICS_ON, OPTION_HARMONICS
from zapada.works.view_state import NOTES_OPTION, VIEW_FILE_NAME, read_view_file

pytestmark = pytest.mark.usefixtures("process_pool")

LEFT = Qt.MouseButton.LeftButton


def open_valves(qtbot, window, root):
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    click_in_popup(open_part_menu(qtbot, window, "piano").rows["other"])
    click(bar(window, "piano").viewer_button)
    viewer_menu = view.stage_slots.viewer_menu
    click_menu_action(qtbot, viewer_menu, viewer_menu.action_for("valves"))
    qtbot.waitUntil(lambda: len(view.fingering.line("valves")) > 0, timeout=15000)
    canvas = view.fingering.canvases["valves"]
    qtbot.waitUntil(lambda: canvas.isVisible() and len(canvas.roll_lane.notes) > 0, timeout=5000)
    QApplication.processEvents()
    return view, stage, canvas


def first_block_center(canvas) -> QPoint:
    """The center of the first note block the roll draws now."""
    _plot, _row, _start, _scale, _positions, rects = canvas.roll_lane._scroll_geometry(
        canvas.roll_rect(), canvas.clock.now(), canvas.window_seconds)
    assert len(rects)
    x, y, width, height = rects[0]
    return QPoint(int(x + width / 2), int(y + height / 2))


def saved_valves(root) -> dict:
    return read_view_file(root / "Transcription" / VIEW_FILE_NAME).viewer_options.get("valves", {})


def test_the_roll_shows_the_hint_and_the_tooltip_and_switches_to_compact(qtbot, window, tmp_path):
    root = make_sax_work(tmp_path / "band")
    view, stage, canvas = open_valves(qtbot, window, root)
    assert canvas.notes_mode == "scroll" and canvas.roll_lane.show_help
    assert not view.settings.is_roll_help_seen

    QTest.mouseMove(canvas, QPoint(2, 2))
    with qtbot.waitSignal(canvas.note_hovered, timeout=2000):
        QTest.mouseMove(canvas, first_block_center(canvas))
    assert QToolTip.isVisible()
    lines = QToolTip.text().split("\n")
    assert lines[1].startswith("Valves ") and lines[-1].startswith("Lasts ")
    assert view.settings.is_roll_help_seen and not canvas.roll_lane.show_help

    options = stage.notes_options["valves"]
    assert options.control.button("").text() == "Fingering"
    QTest.mouseClick(options.control.button(""), LEFT)
    assert canvas.notes_mode == ""
    qtbot.waitUntil(lambda: saved_valves(root).get(NOTES_OPTION) == "", timeout=5000)
    QTest.mouseMove(canvas, QPoint(canvas.width() // 2, canvas.height() - 10))
    assert canvas.hover_text_at(canvas.width() / 2, canvas.height() - 10) == ""
    right_click(options.control)
    assert canvas.notes_mode == "scroll"
    qtbot.waitUntil(lambda: NOTES_OPTION not in saved_valves(root), timeout=5000)


def close_the_open_panel(qtbot) -> None:
    """The panel a fold chip opened closes with Escape, as a person closes it, and leaves the pointer to the roll."""
    panel = QApplication.activePopupWidget()
    if panel is not None:
        QTest.keyClick(panel, Qt.Key.Key_Escape)
        qtbot.waitUntil(lambda: QApplication.activePopupWidget() is None, timeout=2000)


def test_the_harmonics_chip_writes_the_harmonic_and_is_saved(qtbot, window, tmp_path):
    root = make_sax_work(tmp_path / "band")
    view, _stage, canvas = open_valves(qtbot, window, root)
    chip = view.fingering.option_widgets["valves"].harmonics_chip
    assert chip is not None
    reveal(chip)
    assert not chip.isChecked()
    assert not canvas.roll_lane.show_harmonics
    click(chip)
    assert chip.isChecked() and canvas.roll_lane.show_harmonics
    qtbot.waitUntil(lambda: saved_valves(root).get(OPTION_HARMONICS) == HARMONICS_ON, timeout=5000)
    close_the_open_panel(qtbot)
    QTest.mouseMove(canvas, QPoint(2, 2))
    QTest.mouseMove(canvas, first_block_center(canvas))
    assert any(line.startswith("Harmonic ") for line in QToolTip.text().split("\n"))
    right_click(chip)
    assert not chip.isChecked() and not canvas.roll_lane.show_harmonics
    qtbot.waitUntil(lambda: OPTION_HARMONICS not in saved_valves(root), timeout=5000)
    assert view.fingering.option_widgets["woodwind"].harmonics_chip is None
