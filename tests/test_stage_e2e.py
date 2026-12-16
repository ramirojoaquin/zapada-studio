"""Stage with real clicks on the whole window: the Viewer menu, Split with its proportion
saved per work, the Part menu with "Transcribe" (it queues transcribe-track with a simulated engine and shows in the
jobs panel with its progress and Cancel), "Back to my part" and the viewers saved per work.

The player of the mix is a double (tests/mix_player_double.py) and the CLI is replaced by a script that speaks the
progress protocol and writes the notes of the track when the test lets it: nothing opens a sound device or runs a
model."""
from __future__ import annotations

import functools
import json
import os
import shutil
import stat
import sys
from pathlib import Path

import pytest
from mix_player_double import FakeMixPlayer
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QContextMenuEvent, QIcon
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from ui_clicks import click, reveal

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.tasks import jobs as jobs_module
from zapada.app.tasks.jobs import JobStatus
from zapada.app.work import work_view as work_view_module
from zapada.app.work.work_view import WorkView
from zapada.instruments.catalog import load_catalog
from zapada.transcription.notes_io import write_notes_file
from zapada.works.view_state import VIEW_FILE_NAME, StageSlot, read_view_file

pytestmark = pytest.mark.usefixtures("process_pool")

FIXTURES = Path(__file__).parent / "fixtures"
SOURCE_ROOT = Path(__file__).resolve().parents[1] / "src"
LEFT = Qt.MouseButton.LeftButton
PIANO_NOTES = [{"pitch": 60, "start": 1.0, "end": 1.8, "velocity": 80, "hand": "R"},
               {"pitch": 48, "start": 2.0, "end": 2.8, "velocity": 80, "hand": "L"}]
BASS_NOTES = [{"pitch": pitch, "start": 0.5 + index, "end": 1.3 + index, "velocity": 90, "hand": None}
              for index, pitch in enumerate((28, 33, 38, 40, 43))]
# Position of each button in the header: video, Viewer, Split and sidebar.
HEADER = {"video": 0, "viewer": 1, "split": 2, "sidebar": 3}
FAKE_ENGINE = '''#!{python}
"""Fake engine: announces the step, goes halfway and waits for the `release` file to write the notes."""
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, {source!r})
from zapada.runtime.processes import exit_with_parent

# A crashed test worker never cancels its jobs: the engine ends with it instead of waiting for `release`.
exit_with_parent({parent})
from zapada.progress import PlannedStep, ProgressReporter

arguments = sys.argv[1:]
root, track = Path(arguments[1]), arguments[arguments.index("--track") + 1]
reporter = ProgressReporter(sys.stdout)
reporter.plan([PlannedStep("transcribe-track")])
reporter.start("transcribe-track")
reporter.update("transcribe-track", 1, 2, "seconds")
sys.stdout.flush()
release = Path({release!r})
while not release.exists():
    time.sleep(0.05)
shutil.copy({notes!r}, root / "Transcription" / "midi" / f"track-{{track}}.notes.json")
reporter.done("transcribe-track")
'''


@pytest.fixture(autouse=True)
def english(monkeypatch):
    install_language("en")
    monkeypatch.setattr(work_view_module, "find_unreliable_reason", lambda kind, original_midi: None)
    yield
    install_language("en")


@pytest.fixture
def engine(tmp_path, monkeypatch) -> Path:
    """Installs the simulated engine and returns the file that lets it finish."""
    release = tmp_path / "release"
    notes = tmp_path / "bass.notes.json"
    write_notes_file(notes, "track-bass", BASS_NOTES, [])
    script = tmp_path / "fake_engine.py"
    script.write_text(FAKE_ENGINE.format(python=sys.executable, source=str(SOURCE_ROOT), parent=os.getpid(),
                                         release=str(release), notes=str(notes)), encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(jobs_module, "RUN_COMMAND", [sys.executable, str(script)])
    return release


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(main_window, "WorkView",
                        functools.partial(WorkView, mix_player_factory=lambda parent: FakeMixPlayer(parent)))
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    assert QTest.qWaitForWindowActive(window)
    yield window
    window.work_view.shutdown()


def make_band_work(root: Path, has_bass_notes: bool = False) -> Path:
    """A work separated into tracks (without the flac files): work.json, stems.json and the notes of the separated
    piano."""
    transcription = root / "Transcription"
    (transcription / "midi").mkdir(parents=True)
    (transcription / "stems").mkdir()
    (transcription / "work.json").write_text(json.dumps({"title": "Band", "duration": 10.0}), encoding="utf-8")
    shutil.copy(FIXTURES / "band-stems.json", transcription / "stems" / "stems.json")
    write_notes_file(transcription / "midi" / "piano-stem.notes.json", "piano-stem", PIANO_NOTES, [])
    if has_bass_notes:
        write_notes_file(transcription / "midi" / "track-bass.notes.json", "track-bass", BASS_NOTES, [])
    return root


def open_work(qtbot, window, root: Path) -> None:
    window.open_work(root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    qtbot.wait(100)


def open_lane_part(qtbot, window, track: str) -> None:
    """A band work opens in the multitrack: the stage appears when Open is pressed on the lane."""
    view = window.work_view
    qtbot.waitUntil(lambda: track in view.multitrack.view.headers, timeout=15000)
    assert view.multitrack.view.isVisible() and not view.stage.isVisible()
    click(view.multitrack.view.headers[track].open_button)
    assert view.stage.isVisible() and view.requested_part_track == track


def open_work_in_part(qtbot, window, root: Path, track: str | None = None) -> None:
    """Opens the work and reaches the stage as the person does: a band work opens in the multitrack and Open is pressed
    on the lane `track` (by default the piano, which opens in the piano viewer, or the first lane without a piano). A
    work of 1 instrument or with a saved open part already shows the stage."""
    open_work(qtbot, window, root)
    view = window.work_view
    if view.multitrack.is_multitrack() and not view.is_part_open():
        qtbot.waitUntil(lambda: bool(view.multitrack.view.headers), timeout=15000)
        headers = view.multitrack.view.headers
        open_lane_part(qtbot, window, track or ("piano" if "piano" in headers else next(iter(headers))))


def click_menu_action(qtbot, menu, action) -> None:
    qtbot.waitUntil(menu.isVisible)
    click(menu, menu.actionGeometry(action).center())


def bar(window, viewer: str):
    return window.work_view.stage.panes[viewer].bar


def open_part_menu(qtbot, window, viewer: str):
    click(bar(window, viewer).part_button)
    menu = window.work_view.stage_slots.part_menu
    assert menu.isVisible()
    return menu


def click_in_popup(widget: QWidget) -> None:
    """Click on the Part menu as soon as it opens, without going through the event loop first: offscreen and without a
    GPU, the first repaint of the window with QRhi viewers creates it again and that closes the floating panels (with a
    GPU the window already has its surface and it does not happen)."""
    assert widget.isVisible() and widget.isEnabled(), widget
    QTest.mouseClick(widget, LEFT, Qt.KeyboardModifier.NoModifier, widget.rect().center())


def test_the_viewer_menu_of_the_header_changes_the_top_viewer(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "band"))
    open_lane_part(qtbot, window, "piano")
    view = window.work_view
    assert view.stage.shown_viewers() == ("piano",)
    assert bar(window, "piano").part_button.text() == "Piano"
    assert bar(window, "piano").viewer_button.text() == "Piano"
    click(window.header.part_buttons[HEADER["viewer"]])
    menu = view.stage_slots.viewer_menu
    assert menu.action_for("piano").text() == "Piano (its own viewer)" and menu.action_for("piano").isChecked()
    click_menu_action(qtbot, menu, menu.action_for("roll"))
    assert view.stage.shown_viewers() == ("roll",)
    assert view.stage.panes["roll"].isVisible() and not view.stage.panes["piano"].isVisible()
    assert bar(window, "roll").viewer_button.text() == "Roll"
    assert view.generic_roll.layers and view.generic_roll.layers[0].name == "Separated piano"
    assert window.actions_by_id["toggle_keyboard"].isChecked() is False


def test_the_drums_go_to_their_viewer_and_the_pitched_viewers_are_disabled(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "band"))
    open_lane_part(qtbot, window, "piano")
    view = window.work_view
    menu = open_part_menu(qtbot, window, "piano")
    assert set(menu.rows) >= {"drums", "bass", "guitar", "piano"}
    assert menu.rows["piano"].status_label.text() == "Has notes"
    click_in_popup(menu.rows["drums"])
    assert view.stage.shown_viewers() == ("drum-kit",)
    assert bar(window, "drum-kit").part_button.text() == "Drums"
    assert bar(window, "drum-kit").notice_label.text() == "No notes yet"
    click(bar(window, "drum-kit").viewer_button)
    viewer_menu = view.stage_slots.viewer_menu
    qtbot.waitUntil(viewer_menu.isVisible)
    assert viewer_menu.action_for("drum-kit").isChecked()
    assert viewer_menu.action_for("roll").isEnabled() and viewer_menu.action_for("karaoke").isEnabled()
    for viewer in ("piano", "staff", "tablature", "voice"):
        action = viewer_menu.action_for(viewer)
        assert not action.isEnabled() and "no pitches" in action.text()
    viewer_menu.close()


def test_split_saves_the_proportion_per_work_even_when_a_viewer_closes(qtbot, window, tmp_path):
    root = make_band_work(tmp_path / "band")
    # Tall enough for both viewers to have room to move the handle: at their minimum heights it would not move.
    window.resize(window.width(), 1400)
    open_work(qtbot, window, root)
    open_lane_part(qtbot, window, "piano")
    view, stage = window.work_view, window.work_view.stage
    click(window.header.part_buttons[HEADER["split"]])
    assert stage.shown_viewers() == ("piano", "staff")
    assert window.actions_by_id["toggle_split"].isChecked()
    assert stage.panes["staff"].isVisible() and bar(window, "staff").split_button.isChecked()
    QApplication.processEvents()
    handle = stage.viewer_splitter.handle(1)
    start = handle.rect().center()
    QTest.mousePress(handle, LEFT, Qt.KeyboardModifier.NoModifier, start)
    QTest.mouseMove(handle, start + QPoint(0, 120))
    QTest.mouseRelease(handle, LEFT, Qt.KeyboardModifier.NoModifier, start + QPoint(0, 120))
    QApplication.processEvents()
    top, bottom = stage.split_sizes()
    assert top > bottom + 60
    view_file = root / "Transcription" / VIEW_FILE_NAME
    qtbot.waitUntil(lambda: read_view_file(view_file).split_sizes == (top, bottom), timeout=3000)
    click(bar(window, "staff").close_button)
    assert stage.shown_viewers() == ("piano",)
    assert read_view_file(view_file).split_sizes == (top, bottom)
    view.close_work()
    open_work_in_part(qtbot, window, root)
    assert view.requested_part_track == "piano" and stage.isVisible()
    assert stage.shown_viewers() == ("piano",)
    click(bar(window, "piano").split_button)
    QApplication.processEvents()
    reopened_top, reopened_bottom = stage.split_sizes()
    assert abs(reopened_top / (reopened_top + reopened_bottom) - top / (top + bottom)) < 0.03


@pytest.mark.parametrize("viewer", ["roll", "bandoneon", "button-accordion", "piano-accordion", "drum-kit"])
def test_a_part_without_notes_shows_a_card_over_its_viewer_with_transcribe(qtbot, window, tmp_path, engine, viewer):
    """No viewer is left as an empty instrument: a card over its drawing area says there are no notes and transcribes
    the part with one click; while the job runs it shows the progress instead of the button."""
    root = make_band_work(tmp_path / "band")
    open_work(qtbot, window, root)
    open_lane_part(qtbot, window, "piano")
    view = window.work_view
    assert not window.work_view.stage.panes["piano"].empty_notice.isVisible()
    click_in_popup(open_part_menu(qtbot, window, "piano").rows["bass"])
    if viewer != "drum-kit":
        click(bar(window, view.stage.shown_viewers()[0]).viewer_button)
        menu = view.stage_slots.viewer_menu
        click_menu_action(qtbot, menu, menu.action_for(viewer))
    else:
        click_in_popup(open_part_menu(qtbot, window, view.stage.shown_viewers()[0]).rows["drums"])
    shown = view.stage.shown_viewers()[0]
    assert shown == viewer
    card = view.stage.panes[shown].empty_notice
    track = "drums" if viewer == "drum-kit" else "bass"
    assert card.isVisible() and card.text_label.text() == "No notes yet for this part"
    assert card.transcribe_button.isVisible()
    body = view.stage.panes[shown].body
    assert abs(card.geometry().center().x() - body.width() // 2) <= 2
    assert abs(card.geometry().center().y() - body.height() // 2) <= 2
    assert window.queue.active_track_job(root, track) is None
    click(card.transcribe_button)
    job = window.queue.active_track_job(root, track)
    assert job is not None and job.arguments[:2] == ["transcribe-track", str(root)]
    assert not card.transcribe_button.isVisible()
    assert card.isVisible() and card.text_label.text() != "No notes yet for this part"
    engine.write_text("", encoding="utf-8")


def test_transcribing_a_part_from_the_part_menu_shows_in_the_jobs_panel(qtbot, window, tmp_path, engine):
    root = make_band_work(tmp_path / "band")
    open_work(qtbot, window, root)
    open_lane_part(qtbot, window, "piano")
    view = window.work_view
    menu = open_part_menu(qtbot, window, "piano")
    row = menu.rows["bass"]
    assert row.status_label.text() == "No notes yet" and row.instrument_label.text() == "4-string bass"
    click_in_popup(row.transcribe_button)
    job = window.queue.active_track_job(root, "bass")
    assert job is not None and job.arguments == ["transcribe-track", str(root), "--track", "bass",
                                                 "--instrument", "bass-4-string", "--instrument-choice", "suggested"]
    window.jobs_dock.show()
    pipeline_row = window.jobs_panel.pipeline_view.rows["transcribe-track"]
    qtbot.waitUntil(lambda: job.status == JobStatus.RUNNING and pipeline_row.action.text() == "Cancel",
                    timeout=10000)
    assert pipeline_row.isVisibleTo(window.jobs_panel)
    qtbot.waitUntil(lambda: "50%" in pipeline_row.status.text(), timeout=10000)
    menu = open_part_menu(qtbot, window, "piano")
    assert menu.rows["bass"].status_label.text() == "Transcribing..."
    assert not menu.rows["bass"].transcribe_button.isVisible()
    menu.close()
    engine.write_text("", encoding="utf-8")
    qtbot.waitUntil(lambda: job.status == JobStatus.DONE, timeout=15000)
    menu = open_part_menu(qtbot, window, "piano")
    assert menu.rows["bass"].status_label.text() == "Has notes"
    click_in_popup(menu.rows["bass"])
    assert view.stage.slots == (StageSlot("piano", "bass"),)
    assert bar(window, "piano").part_button.text() == "Bass"
    qtbot.waitUntil(lambda: view.roll.layers and view.roll.layers[0].name == "Bass", timeout=15000)
    click(bar(window, "piano").back_button)
    assert view.stage.slots == (StageSlot("piano"),)
    assert not bar(window, "piano").back_button.isVisible()


def test_cancelling_the_transcription_from_the_jobs_panel(qtbot, window, tmp_path, engine):
    root = make_band_work(tmp_path / "band")
    open_work(qtbot, window, root)
    open_lane_part(qtbot, window, "piano")
    click_in_popup(open_part_menu(qtbot, window, "piano").rows["guitar"].transcribe_button)
    job = window.queue.active_track_job(root, "guitar")
    pipeline_row = window.jobs_panel.pipeline_view.rows["transcribe-track"]
    qtbot.waitUntil(lambda: job.status == JobStatus.RUNNING, timeout=10000)
    window.jobs_dock.show()
    pipeline_row.set_expanded(True)
    click(pipeline_row.action)
    # The fake engine has no termination handler (it does not watch its stdin either): the queue's kill after
    # CANCEL_KILL_MILLISECONDS is what may end it, so the wait covers that fallback plus a margin.
    qtbot.waitUntil(lambda: job.status == JobStatus.CANCELLED and not window.queue.running_jobs(),
                    timeout=jobs_module.CANCEL_KILL_MILLISECONDS + 10000)
    menu = open_part_menu(qtbot, window, "piano")
    assert menu.rows["guitar"].transcribe_button.isVisible()
    menu.close()


def test_the_tablature_reads_the_bass_and_the_viewers_come_back_on_reopening(qtbot, window, tmp_path):
    root = make_band_work(tmp_path / "band", has_bass_notes=True)
    open_work(qtbot, window, root)
    open_lane_part(qtbot, window, "piano")
    view, stage = window.work_view, window.work_view.stage
    click(window.header.part_buttons[HEADER["split"]])
    click(bar(window, "staff").viewer_button)
    viewer_menu = view.stage_slots.viewer_menu
    click_menu_action(qtbot, viewer_menu, viewer_menu.action_for("tablature"))
    assert stage.shown_viewers() == ("piano", "tablature")
    click_in_popup(open_part_menu(qtbot, window, "tablature").rows["bass"])
    assert stage.slots[1] == StageSlot("tablature", "bass")
    qtbot.waitUntil(lambda: len(view.tablature.tab_notes) == len(BASS_NOTES), timeout=15000)
    assert view.tablature.tuning == (28, 33, 38, 43)
    assert bar(window, "tablature").back_button.isVisible()

    def sounding() -> list[int]:
        tab = view.tablature.tab_notes
        return [view.tablature.tuning[string] + fret - 12 * octaves
                for string, fret, octaves in zip(tab.strings, tab.frets, tab.octaves, strict=True)]

    assert sounding() == [note["pitch"] for note in BASS_NOTES]
    view.controller.set_transpose(2)
    assert sounding() == [note["pitch"] + 2 for note in BASS_NOTES]
    combo = stage.tablature_options.instrument_combo
    assert combo.currentData() == "bass-4-string"
    reveal(combo)
    click(combo)
    popup = combo.view()
    assert popup.isVisible()
    # With the list open the arrows go down to the ukulele and Enter chooses it (Qt ignores a click on a list just
    # opened during the double click interval, and waiting closes the list offscreen).
    steps = combo.findData("ukulele") - combo.currentIndex()
    key = Qt.Key.Key_Down if steps > 0 else Qt.Key.Key_Up
    for _ in range(abs(steps)):
        QTest.keyClick(popup, key)
    QTest.keyClick(popup, Qt.Key.Key_Return)
    assert view.tablature_instrument_id == "ukulele"
    assert view.tablature.tuning == load_catalog().get("ukulele").strings
    assert "Octave shift +" in bar(window, "tablature").notice_label.text()
    view.close_work()
    open_work_in_part(qtbot, window, root)
    view.stage_slots.set_slots([StageSlot("piano", "piano"), StageSlot("tablature", "bass")])
    assert view.tablature_instrument_id == "ukulele" and combo.currentData() == "ukulele"
    QApplication.sendEvent(combo, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(2, 2), QPoint(2, 2)))
    assert view.tablature_instrument_id == "" and combo.currentData() == "bass-4-string"
    assert read_view_file(root / "Transcription" / VIEW_FILE_NAME).tablature_instrument == ""
    combo.setCurrentIndex(combo.findData("ukulele"))
    combo.activated.emit(combo.currentIndex())
    view.close_work()
    open_work_in_part(qtbot, window, root)
    view.stage_slots.set_slots([StageSlot("piano", "piano"), StageSlot("tablature", "bass")])
    assert view.tablature_instrument_id == "ukulele" and combo.currentData() == "ukulele"
    assert stage.panes["tablature"].isVisible() and view.tablature.tuning == load_catalog().get("ukulele").strings


def test_a_long_notice_goes_whole_to_its_own_line_without_widening_the_bar(qtbot):
    """The notice of a viewer (the suggested sax, the shifted octave) cannot ask for more width: a Keys bar with its
    notice asked for 1549 px and the window with the sidebar open could not go below 1918 px. It goes in the row if it
    fits and otherwise on its own line below the controls, whole."""
    from layout_checks import find_cut_texts

    from zapada.app.work.stage import ViewerPane
    pane = ViewerPane("roll", QWidget())
    qtbot.addWidget(pane)
    bar = pane.bar
    bar.set_part("Sax", QIcon())
    bar.set_viewer("Keys", QIcon())
    pane.resize(500, 300)
    pane.show()
    qtbot.waitExposed(pane)
    QApplication.processEvents()
    width_without_notice = bar.minimumWidth()
    notice = "Suggested: alto saxophone (calculated, may have errors) · Octave shift +1: the part does not fit " * 3
    bar.set_notice(notice)
    qtbot.waitUntil(lambda: bar.notice_label.wordWrap(), timeout=2000)
    QApplication.processEvents()
    assert bar.notice_label.isVisible() and bar.notice_label.text() == notice
    assert bar.minimumWidth() <= width_without_notice + 60
    assert bar.notice_label.geometry().top() >= bar.part_button.geometry().bottom()
    assert not find_cut_texts(pane)
    bar.set_notice("Octave shift +1")
    qtbot.waitUntil(lambda: not bar.notice_label.wordWrap(), timeout=2000)
    assert bar.notice_label.geometry().left() > bar.viewer_button.geometry().right()
    bar.set_notice("")
    assert not bar.notice_label.isVisible()


def test_the_empty_part_card_is_not_a_pane_of_the_piano_splitter(qtbot, window, tmp_path):
    """The card is a child of the viewer's pane, so the splitter of the piano keeps one size per part."""
    open_work(qtbot, window, make_band_work(tmp_path / "band"))
    stage = window.work_view.stage
    assert stage.piano_splitter.count() == 2 and len(stage.piano_splitter.sizes()) == 2
    assert stage.panes["piano"].empty_notice.parentWidget() is stage.panes["piano"]
