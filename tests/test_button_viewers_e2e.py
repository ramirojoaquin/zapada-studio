"""Button viewers with real clicks on the whole window: the bandoneon tablature, the anticipation cue and the
Upcoming toggle of its bar, the button accordion with its system (C or B) and its rows (3 or 5), the click on the
lane that seeks, the wheel that zooms and the right click that returns each option to its value.

It uses the window, the synthetic band work and the clicks of test_stage_e2e (double player, no audio or models)."""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_fingering_viewers_e2e import SAX_NOTES, make_sax_work, right_click
from test_stage_e2e import (  # noqa: F401
    bar,
    click,
    click_in_popup,
    click_menu_action,
    english,
    make_band_work,
    open_part_menu,
    open_work_in_part,
    window,
)
from ui_clicks import reveal

from zapada.app.viewers.approach_cues import UPCOMING, CueMode
from zapada.app.viewers.winds.fingering_diagrams import bandoneon_lit
from zapada.app.viewers.winds.fingering_lines import OPTION_ROWS, OPTION_SYSTEM
from zapada.works.view_state import VIEW_FILE_NAME, read_view_file

pytestmark = pytest.mark.usefixtures("process_pool")


def open_button_viewer(qtbot, window, viewer: str, root: Path):
    open_work_in_part(qtbot, window, root)
    view = window.work_view
    click_in_popup(open_part_menu(qtbot, window, "piano").rows["other"])
    click(bar(window, "piano").viewer_button)
    viewer_menu = view.stage_slots.viewer_menu
    click_menu_action(qtbot, viewer_menu, viewer_menu.action_for(viewer))
    qtbot.waitUntil(lambda: len(view.fingering.line(viewer)) == len(SAX_NOTES), timeout=15000)
    return view, view.fingering.canvases[viewer]


def click_lane(canvas) -> None:
    lane = canvas.lane_rect()
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(int(lane.center().x()), int(lane.center().y())))


def test_the_bandoneon_has_tablature_and_the_anticipation_cue_with_real_clicks(qtbot, window, tmp_path):
    root = make_sax_work(tmp_path / "band")
    view, canvas = open_button_viewer(qtbot, window, "bandoneon", root)
    assert canvas.time_lane is not None and canvas.isVisible()
    stage = view.stage
    group = stage.upcoming_controls["bandoneon"]
    control = group.choice
    reveal(control)
    assert control.current() == CueMode.RING and UPCOMING.cue_mode() == CueMode.RING
    for mode in (CueMode.FADE, CueMode.OFF, CueMode.RING):
        reveal(control)
        click(control.button(mode.value))
        assert UPCOMING.cue == mode and view.settings.anticipation == mode
        # The same setting in every viewer with an instrument drawing.
        assert {other.choice.current() for other in stage.upcoming_controls.values()} == {mode.value}
    # No cue is Upcoming off: the toggle (shortcut and palette) switches between it and the last style chosen.
    click(control.button(CueMode.FADE.value))
    view.toggle_upcoming()
    assert UPCOMING.cue_mode() == CueMode.OFF and control.current() == CueMode.OFF.value
    view.toggle_upcoming()
    assert UPCOMING.cue_mode() == CueMode.FADE and control.current() == CueMode.FADE.value
    reveal(control)
    right_click(control)
    assert UPCOMING.cue == CueMode.RING
    # The window: a click on the slider moves it a quarter of a second, saved in the settings; right click resets.
    reveal(group.slider)
    assert UPCOMING.seconds == 0.5 and group.seconds_label.text() == "0.50 s"
    click(group.slider, QPoint(group.slider.width() - 2, group.slider.height() // 2))
    assert UPCOMING.seconds == 0.75 and view.settings.anticipation_seconds == 0.75
    assert {other.slider.value() for other in stage.upcoming_controls.values()} == {3}
    assert group.seconds_label.text() == "0.75 s"
    right_click(group.slider)
    assert UPCOMING.seconds == 0.5 and view.settings.anticipation_seconds == 0.5
    group.window().hide()

    seeks: list[float] = []
    canvas.seek_requested.connect(seeks.append)
    click_lane(canvas)
    assert len(seeks) == 1 and seeks[0] >= 0.0
    before = canvas.window_seconds
    center = QPointF(canvas.lane_rect().center())
    QApplication.sendEvent(canvas, QWheelEvent(center, center, QPoint(), QPoint(0, 120), Qt.MouseButton.NoButton,
                                               Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
    assert canvas.window_seconds != before


def test_the_button_accordion_changes_system_and_rows_and_saves_the_options(qtbot, window, tmp_path):
    root = make_sax_work(tmp_path / "band")
    view, canvas = open_button_viewer(qtbot, window, "button-accordion", root)
    options = view.fingering.option_widgets["button-accordion"]
    context = view.fingering.context("button-accordion")
    assert context.system == "C" and context.row_count == 5
    reveal(options.system_control)
    click(options.system_control.button("B"))
    qtbot.waitUntil(lambda: view.fingering.context("button-accordion").system == "B", timeout=15000)
    reveal(options.rows_control)
    click(options.rows_control.button("3"))
    qtbot.waitUntil(lambda: view.fingering.context("button-accordion").row_count == 3, timeout=15000)
    steps = view.fingering.line("button-accordion").steps
    assert all(note.button.row <= 3 for step in steps for note in step.notes)
    view_file = root / "Transcription" / VIEW_FILE_NAME
    assert read_view_file(view_file).viewer_options == {"button-accordion": {OPTION_SYSTEM: "B", OPTION_ROWS: "3"}}
    view.fingering.choose_accordion("system", "C")
    assert view.fingering.accordion_choice("system") == "C"
    right_click(options.system_control)
    right_click(options.rows_control)
    qtbot.waitUntil(lambda: view.fingering.context("button-accordion").row_count == 5, timeout=15000)
    assert view.fingering.context("button-accordion").system == "C"
    assert read_view_file(view_file).viewer_options == {}
    seeks: list[float] = []
    canvas.seek_requested.connect(seeks.append)
    click_lane(canvas)
    assert len(seeks) == 1


def test_the_bandoneon_lights_the_alternatives_only_with_their_lit_notes_while_seeking(qtbot, window, tmp_path):
    root = make_sax_work(tmp_path / "band")
    view, canvas = open_button_viewer(qtbot, window, "bandoneon", root)
    line = canvas.line
    seen = 0
    for note in SAX_NOTES:
        seconds = note["start"] + 0.1
        view.controller.seek(seconds)
        qtbot.waitUntil(lambda: abs(canvas.clock.now() - seconds) < 0.05, timeout=5000)
        canvas.grab()
        step, is_next = canvas.panel_state(canvas.clock.now())
        assert step is not None and not is_next
        state = bandoneon_lit(step)
        assert state.lit
        for places, kind in ((state.same, "same_direction"), (state.other, "other_direction")):
            for place, direction in places.items():
                seen += 1
                assert place not in state.lit
                assert any(lit_note.choice.chosen.direction == direction and place in {
                    (candidate.hand, candidate.number) for candidate in getattr(lit_note.choice, kind)}
                    for lit_note in step.notes)
    assert len(line) == len(SAX_NOTES) and seen > 0
