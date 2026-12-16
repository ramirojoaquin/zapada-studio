"""The staff is a stage viewer, next to the video and the piano viewer (keyboard and notes): it is shown or hidden
separately, combines with any other, persists per work and only works while it is seen. The clicks are real QTest
events;
the keyboard, the notes and the staff left the header and are requested with their action (shortcut or
palette)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QToolButton
from ui_clicks import reveal

from zapada.app.main_window import MainWindow
from zapada.app.settings import AppSettings
from zapada.app.viewers.time_window import PLAYHEAD_FRACTION
from zapada.app.work import work_view as work_view_module
from zapada.transcription.notes_io import write_notes_file
from zapada.works.view_state import VIEW_FILE_NAME, read_view_file

pytestmark = pytest.mark.usefixtures("process_pool", "english")

FIXTURE = Path(__file__).parent / "fixtures" / "two-hands.musicxml"
NOTES = [{"pitch": 60, "start": 1.0, "end": 1.8, "velocity": 80, "hand": "R"},
         {"pitch": 48, "start": 2.0, "end": 2.8, "velocity": 80, "hand": "L"}]
LEFT_BUTTON = Qt.MouseButton.LeftButton
PARTS = ("video", "keyboard", "roll", "score")


def make_work(root: Path, view_document: dict | None = None) -> Path:
    transcription = root / "Transcription"
    (transcription / "midi").mkdir(parents=True)
    (transcription / "score").mkdir()
    (transcription / "work.json").write_text(json.dumps({"title": root.name, "duration": 10.0}), encoding="utf-8")
    write_notes_file(transcription / "midi" / "piano-stem.notes.json", "piano-stem", NOTES, [])
    shutil.copy(FIXTURE, transcription / "score" / "piano-stem.musicxml")
    if view_document is not None:
        (transcription / VIEW_FILE_NAME).write_text(json.dumps(view_document), encoding="utf-8")
    return root


@pytest.fixture(autouse=True)
def reliable_score(monkeypatch):
    """These tests are about the panels and Pages/Strip: the test work (without a kind) counts as a reliable
    score one."""
    monkeypatch.setattr(work_view_module, "find_unreliable_reason", lambda kind, original_midi: None)


@pytest.fixture
def window(qtbot, tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = MainWindow(settings)
    qtbot.addWidget(window)
    window.resize(1920, 1080)
    window.show()
    yield window
    window.work_view.shutdown()


def open_work(qtbot, window, root: Path, is_video_shown: bool = True) -> None:
    """A work opens with the video hidden: the header's video switch shows it, as the person does."""
    window.open_work(root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    if is_video_shown:
        QTest.mouseClick(window.header.part_buttons[0], LEFT_BUTTON)


def click_header(window, part: str) -> None:
    """The video with its header button; the keyboard, the notes and the staff with their window action."""
    if part == "video":
        QTest.mouseClick(window.header.part_buttons[0], LEFT_BUTTON)
    else:
        window.actions_by_id[f"toggle_{part}"].trigger()


def shown(window) -> dict[str, bool]:
    stage = window.work_view.stage
    widgets = {"video": stage.video_frame, "keyboard": stage.keyboard_strip, "roll": stage.roll_part,
               "score": stage.panes["staff"]}
    return {name: widgets[name].isVisible() for name in PARTS}


def test_staff_starts_hidden_and_roll_has_two_modes(qtbot, window, tmp_path):
    open_work(qtbot, window, make_work(tmp_path / "work"))
    assert shown(window) == {"video": True, "keyboard": True, "roll": True, "score": False}
    assert list(window.work_view.stage.roll_controls.view_mode._buttons) == ["scroll", "falling"]


def test_each_pane_toggles_with_real_clicks(qtbot, window, tmp_path):
    open_work(qtbot, window, make_work(tmp_path / "work"))
    expected = {"video": True, "keyboard": True, "roll": True, "score": False}
    click_header(window, "score")
    expected["score"] = True
    assert shown(window) == expected
    for part in ("video", "roll", "keyboard"):
        click_header(window, part)
        expected[part] = False
        assert shown(window) == expected
        click_header(window, part)
        expected[part] = True
        assert shown(window) == expected
    click_header(window, "score")
    assert not shown(window)["score"]


def test_the_last_visible_pane_cannot_be_hidden(qtbot, window, tmp_path):
    open_work(qtbot, window, make_work(tmp_path / "work"))
    for part in ("keyboard", "video", "roll"):
        click_header(window, part)
    assert shown(window) == {"video": False, "keyboard": False, "roll": True, "score": False}


def is_in_bar(control, bar) -> bool:
    """In the bar, inline or folded into one of its panels (a panel is a popup window of the bar)."""
    widget = control.parentWidget()
    while widget is not None and widget is not bar:
        widget = widget.parentWidget()
    return widget is bar


def test_note_controls_stay_with_the_roll_when_the_staff_is_visible(qtbot, window, tmp_path):
    open_work(qtbot, window, make_work(tmp_path / "work"))
    click_header(window, "score")
    stage = window.work_view.stage
    controls = stage.roll_controls
    piano_bar = stage.panes["piano"].bar
    assert controls.notes_check.isEnabled() and is_in_bar(controls.compare_check, piano_bar)
    assert not controls.compare_check.isHidden()
    score_view = window.work_view.score_view
    assert is_in_bar(score_view.layout_control, stage.panes["staff"].bar)
    reveal(score_view.layout_control)
    assert score_view.zoom_in_button.isHidden()
    QTest.mouseClick(score_view.layout_control._buttons["pages"], LEFT_BUTTON)
    assert not score_view.zoom_in_button.isHidden()


def test_staff_has_no_close_button_of_its_own(qtbot, window, tmp_path):
    """Like the other parts, the staff is shown and hidden by its toggle; the only X is the one of the viewer's bar."""
    open_work(qtbot, window, make_work(tmp_path / "work"))
    click_header(window, "score")
    score_view = window.work_view.score_view
    assert not hasattr(score_view, "close_button")
    assert not score_view.findChildren(QToolButton, "PanelCloseButton")
    QTest.mouseClick(window.work_view.stage.panes["staff"].bar.close_button, LEFT_BUTTON)
    assert not shown(window)["score"]
    click_header(window, "score")
    assert shown(window)["score"]


def test_all_three_panes_with_the_staff_following_playback(qtbot, window, tmp_path):
    open_work(qtbot, window, make_work(tmp_path / "work"))
    click_header(window, "score")
    work_view = window.work_view
    assert all(shown(window)[name] for name in ("video", "roll", "score"))
    QTest.mouseClick(work_view.score_view.layout_control._buttons["pages"], LEFT_BUTTON)
    qtbot.waitUntil(lambda: work_view.score_view.state == "ready", timeout=60000)
    work_view.controller.clock.jump(1.2)
    work_view._repaint_visuals()
    assert work_view.score_view.highlighted_ids
    assert work_view.score_view.cursor_rect is not None


def test_a_hidden_staff_does_no_engraving_or_overlay_work(qtbot, window, tmp_path):
    open_work(qtbot, window, make_work(tmp_path / "work"))
    score_view = window.work_view.score_view
    assert not score_view.isVisible()
    score_view.set_layout("pages")
    assert score_view._requested_key is None
    calls = []
    score_view.update_playhead = lambda force=False: calls.append(force)
    window.work_view._repaint_visuals()
    assert calls == []
    click_header(window, "score")
    calls.clear()
    window.work_view._repaint_visuals()
    assert calls == [False]
    assert score_view._requested_key is not None


def test_visibility_persists_per_work(qtbot, window, tmp_path):
    root = make_work(tmp_path / "work")
    open_work(qtbot, window, root)
    click_header(window, "score")
    click_header(window, "roll")
    saved = read_view_file(root / "Transcription" / VIEW_FILE_NAME)
    assert [slot.viewer for slot in saved.stage_slots] == ["piano", "staff"] and saved.panels["roll"] is False
    window.work_view.close_work()
    open_work(qtbot, window, root, is_video_shown=False)
    assert shown(window) == {"video": True, "keyboard": True, "roll": False, "score": True}



def test_splitter_sizes_persist_per_roll_mode_and_survive_hiding(qtbot, window, tmp_path):
    open_work(qtbot, window, make_work(tmp_path / "work"))
    work_view, stage = window.work_view, window.work_view.stage
    click_header(window, "score")
    stage.work_splitter.setSizes([300, 500])
    stage.piano_splitter.setSizes([60, 300])
    work_view._save_splitter_sizes()
    saved = work_view.settings.splitter_sizes("scroll")
    assert len(saved) == 4 and saved[3] > saved[2]
    click_header(window, "score")
    click_header(window, "score")
    keyboard_height, notes_height = stage.piano_splitter.sizes()
    assert notes_height > keyboard_height


def make_long_score_work(root: Path, measures: int = 60) -> Path:
    """A work with a score of many quarter-note measures: the strip is much wider than the panel."""
    root = make_work(root)
    notes = "<note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>" * 4
    header = "<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>"
    body = "".join(f'<measure number="{number}">{header if number == 1 else ""}{notes}</measure>'
                   for number in range(1, measures + 1))
    (root / "Transcription" / "score" / "piano-stem.musicxml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?><score-partwise version="3.1"><part-list><score-part id="P1">'
        f'<part-name>Piano</part-name></score-part></part-list><part id="P1">{body}</part></score-partwise>',
        encoding="utf-8")
    (root / "Transcription" / "work.json").write_text(json.dumps({"title": "long", "duration": 200.0}),
                                                      encoding="utf-8")
    return root


def playhead_x(score_view) -> float:
    return score_view.view.mapFromScene(score_view.cursor_rect.center()).x()


def test_the_strip_scrolls_by_itself_keeping_the_playhead_at_the_fixed_position(qtbot, window, tmp_path, monkeypatch):
    open_work(qtbot, window, make_long_score_work(tmp_path / "work"))
    click_header(window, "score")
    work_view = window.work_view
    score_view = work_view.score_view
    QTest.mouseClick(score_view.layout_control._buttons["pages"], LEFT_BUTTON)
    qtbot.waitUntil(lambda: score_view.state == "ready", timeout=60000)
    QTest.mouseClick(score_view.layout_control._buttons["strip"], LEFT_BUTTON)
    qtbot.waitUntil(lambda: score_view.state == "ready" and score_view.layout_name == "strip"
                    and score_view._current.engraved.layout == "strip", timeout=60000)
    clock = work_view.controller.clock
    fake = {"now": 0.0}
    monkeypatch.setattr(clock, "now", lambda monotonic=None: fake["now"])
    bar = score_view.view.horizontalScrollBar()
    assert bar.maximum() > 1000
    fixed_x = PLAYHEAD_FRACTION * score_view.view.viewport().width()

    clock.set_playing(True)
    values = []
    for step in range(1, 61):
        fake["now"] = 5.0 + step * 0.5
        work_view._repaint_visuals()
        values.append(bar.value())
        assert abs(playhead_x(score_view) - fixed_x) <= 1.5
    assert values == sorted(values) and values[-1] > values[0] + 100
    assert len(set(values)) > 40  # advances little by little, not by page jumps

    clock.set_playing(False)
    fake["now"] = 20.0
    work_view._repaint_visuals()
    assert abs(playhead_x(score_view) - fixed_x) <= 1.5
    jumped = bar.value()
    fake["now"] = 10.0
    work_view._repaint_visuals()
    assert bar.value() < jumped

    bar.setValue(0)
    work_view._repaint_visuals()
    assert bar.value() == 0  # paused and with no time change, the strip stays where the user left it

    clock.set_playing(True)
    fake["now"] = 10.5
    work_view._repaint_visuals()
    assert bar.value() > 0 and abs(playhead_x(score_view) - fixed_x) <= 1.5
