"""La partitura es un panel más del escenario, junto al video y el rollo: se muestra u oculta por separado, se
combina con cualquiera, persiste por obra y solo trabaja mientras se ve. Los clics son eventos reales de QTest."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest

from piano_lab.app import work_loader
from piano_lab.app.i18n import install_language
from piano_lab.app.main_window import MainWindow
from piano_lab.app.settings import AppSettings
from piano_lab.app.view_state import VIEW_FILE_NAME, read_view_file
from piano_lab.notes_io import write_notes_file

FIXTURE = Path(__file__).parent / "fixtures" / "two-hands.musicxml"
NOTES = [{"pitch": 60, "start": 1.0, "end": 1.8, "velocity": 80, "hand": "R"},
         {"pitch": 48, "start": 2.0, "end": 2.8, "velocity": 80, "hand": "L"}]
LEFT_BUTTON = Qt.MouseButton.LeftButton
# Posición de cada panel en los botones del encabezado (video, teclado, notas, partitura, barra lateral).
PART_BUTTON = {"video": 0, "keyboard": 1, "roll": 2, "score": 3}


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


@pytest.fixture(autouse=True)
def english():
    install_language("en")
    yield
    install_language("en")


def make_work(root: Path, view_document: dict | None = None) -> Path:
    transcription = root / "Transcripcion"
    (transcription / "midi").mkdir(parents=True)
    (transcription / "score").mkdir()
    (transcription / "obra.json").write_text(json.dumps({"title": root.name, "duration": 10.0}), encoding="utf-8")
    write_notes_file(transcription / "midi" / "audio.notes.json", "audio", NOTES, [])
    shutil.copy(FIXTURE, transcription / "score" / "audio.musicxml")
    if view_document is not None:
        (transcription / VIEW_FILE_NAME).write_text(json.dumps(view_document), encoding="utf-8")
    return root


@pytest.fixture
def window(qtbot, tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = MainWindow(settings)
    qtbot.addWidget(window)
    window.resize(1920, 1080)
    window.show()
    yield window
    window.work_view.shutdown()


def open_work(qtbot, window, root: Path) -> None:
    window.open_work(root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)


def click_header(window, part: str) -> None:
    QTest.mouseClick(window.header.part_buttons[PART_BUTTON[part]], LEFT_BUTTON)


def shown(window) -> dict[str, bool]:
    stage = window.work_view.stage
    return {name: stage._widgets[name].isVisible() for name in PART_BUTTON}


def test_staff_starts_hidden_and_roll_has_two_modes(qtbot, window, tmp_path):
    open_work(qtbot, window, make_work(tmp_path / "obra"))
    assert shown(window) == {"video": True, "keyboard": True, "roll": True, "score": False}
    assert list(window.work_view.stage.roll_toolbar.view_mode._buttons) == ["scroll", "falling"]


def test_each_pane_toggles_with_real_clicks(qtbot, window, tmp_path):
    open_work(qtbot, window, make_work(tmp_path / "obra"))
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
    open_work(qtbot, window, make_work(tmp_path / "obra"))
    for part in ("keyboard", "roll", "video"):
        click_header(window, part)
    assert shown(window) == {"video": True, "keyboard": False, "roll": False, "score": False}


def test_note_controls_stay_with_the_roll_when_the_staff_is_visible(qtbot, window, tmp_path):
    open_work(qtbot, window, make_work(tmp_path / "obra"))
    click_header(window, "score")
    toolbar = window.work_view.stage.roll_toolbar
    assert toolbar.notes_check.isVisibleTo(toolbar) and toolbar.compare_check.isVisibleTo(toolbar)
    score_view = window.work_view.score_view
    assert score_view.layout_control.isVisible() and score_view.zoom_in_button.isVisible()


def test_staff_close_button_hides_the_pane(qtbot, window, tmp_path):
    open_work(qtbot, window, make_work(tmp_path / "obra"))
    click_header(window, "score")
    QTest.mouseClick(window.work_view.score_view.close_button, LEFT_BUTTON)
    assert not shown(window)["score"]


def test_all_three_panes_with_the_staff_following_playback(qtbot, window, tmp_path):
    open_work(qtbot, window, make_work(tmp_path / "obra"))
    click_header(window, "score")
    work_view = window.work_view
    assert all(shown(window)[name] for name in ("video", "roll", "score"))
    qtbot.waitUntil(lambda: work_view.score_view.state == "ready", timeout=60000)
    work_view.controller.clock.jump(1.2)
    work_view._repaint_visuals()
    assert work_view.score_view.highlighted_ids
    assert work_view.score_view.cursor_rect is not None


def test_a_hidden_staff_does_no_engraving_or_overlay_work(qtbot, window, tmp_path):
    open_work(qtbot, window, make_work(tmp_path / "obra"))
    score_view = window.work_view.score_view
    assert not score_view.isVisible()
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
    root = make_work(tmp_path / "obra")
    open_work(qtbot, window, root)
    click_header(window, "score")
    click_header(window, "roll")
    panels = read_view_file(root / "Transcripcion" / VIEW_FILE_NAME).panels
    assert panels["score"] is True and panels["roll"] is False
    window.work_view.close_work()
    open_work(qtbot, window, root)
    assert shown(window) == {"video": True, "keyboard": True, "roll": False, "score": True}


def test_old_score_roll_mode_opens_as_scroll_with_the_staff(qtbot, window, tmp_path):
    root = make_work(tmp_path / "obra", {"version": 1, "roll": {"mode": "score"}})
    open_work(qtbot, window, root)
    assert window.work_view.stage.roll_mode == "scroll"
    assert shown(window) == {"video": True, "keyboard": True, "roll": True, "score": True}


def test_splitter_sizes_persist_per_roll_mode_and_survive_hiding(qtbot, window, tmp_path):
    open_work(qtbot, window, make_work(tmp_path / "obra"))
    work_view, stage = window.work_view, window.work_view.stage
    click_header(window, "score")
    stage.splitter.setSizes([300, 400, 100, 200])
    work_view._save_splitter_sizes()
    saved = work_view.settings.splitter_sizes("scroll")
    assert len(saved) == 4 and saved[1] > saved[3]
    click_header(window, "score")
    click_header(window, "score")
    assert stage.splitter.sizes()[1] >= saved[3]
