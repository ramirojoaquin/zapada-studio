"""Multitrack end to end with real clicks on the whole window: the synthetic band work opens in the
multitrack with the real player (mpv with ao=null), each header control changes the same mix as the Tracks panel
(Ctrl+Z included), the ruler moves the playhead and makes the loop, zoom, height and follow playhead; opening a part
(Open, double click, strip), the breadcrumb, the Viewer menu, Split, Escape and the open part saved in view.json; the
4 states of the lane without notes follow the queue with a simulated engine; and a work with 1 instrument opens in
its viewer."""
from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile
from mix_work import make_mix_work
from PySide6.QtCore import QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_curation_palette_e2e import run_from_palette
from test_mix_ui_e2e import click, drag_slider, make_piano_solo_work, press_shortcut, right_click
from test_viewer_bar_layouts_e2e import choose_layout
from ui_clicks import reveal

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.mixer.lane_transcription import LaneNotes
from zapada.app.mixer.multitrack_canvas import DEFAULT_LANE_HEIGHT, RULER_BARS_HEIGHT, STRIP_LANE_HEIGHT
from zapada.app.mixer.multitrack_lanes import PERCUSSION_ROW_HEIGHT, lane_state_text, mine_badge_text
from zapada.app.settings import AppSettings
from zapada.app.tasks import jobs as jobs_module
from zapada.app.tasks.jobs import JobStatus
from zapada.app.ui import theme
from zapada.app.ui.bar_layout import BarLayout
from zapada.app.ui.gpu import COLOR0, CORNER_RADIUS, QuadBatch, premultiplied
from zapada.app.ui.zone_bar import Zone
from zapada.app.viewers.viewer_engine import OffscreenImages
from zapada.app.work import work_view as work_view_module
from zapada.audio.mix_state import PartMode
from zapada.score.harmony import find_key
from zapada.transcription.notes_io import write_notes_file
from zapada.works.multitrack import ChordSpan
from zapada.works.pipeline import TRACKS_TRANSCRIPTION_STAGE
from zapada.works.step_versions import plan_reprocess_sections
from zapada.works.view_state import (
    MAX_PART_SHARE,
    PART_SHARE_TOP_ROW,
    VIEW_FILE_NAME,
    StageSlot,
    ViewSettings,
    write_view_file,
)
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool")

SECONDS = 20.0
TONES = {name: 110.0 + 40.0 * index for index, name in enumerate(
    ("vocals", "lead_vocals", "backing_vocals", "drums", "kick", "snare", "toms", "hi_hat", "ride", "crash", "bass",
     "guitar", "piano", "other"))}
PIANO_NOTES = [{"pitch": 60 + index % 12, "start": 0.5 * index, "end": 0.5 * index + 0.4, "velocity": 80,
                "hand": "R" if index % 2 else "L"} for index in range(30)]
BASS_NOTES = [{"pitch": 40, "start": 1.0, "end": 1.5, "velocity": 90, "hand": None}]
LEFT = Qt.MouseButton.LeftButton
NO_MODIFIER = Qt.KeyboardModifier.NoModifier
CONTROL = Qt.KeyboardModifier.ControlModifier
SOURCE_ROOT = Path(__file__).resolve().parents[1] / "src"
# simulated engine: announces the step, advances halfway and waits for `release`; the guitar fails, the rest leave their
# notes.
FAKE_ENGINE = '''#!{python}
import sys
import time
from pathlib import Path

sys.path.insert(0, {source!r})
from zapada.runtime.processes import exit_with_parent

# A crashed test worker never cancels its jobs: the engine ends with it instead of waiting for `release`.
exit_with_parent({parent})
from zapada.transcription.notes_io import write_notes_file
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
if track == "guitar":
    sys.exit(1)
write_notes_file(root / "Transcription" / "midi" / f"track-{{track}}.notes.json", f"track-{{track}}", {notes!r}, [])
reporter.done("transcribe-track")
'''


@pytest.fixture(autouse=True)
def english(monkeypatch):
    install_language("en")
    monkeypatch.setattr(work_view_module, "find_unreliable_reason", lambda kind, original_midi: None)
    yield
    install_language("en")


@pytest.fixture
def band_work(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    paths = make_mix_work(tmp_path / "band", seconds=SECONDS, tones=TONES, work_id="band")
    notes_file = paths.notes_file("piano-stem")
    notes_file.parent.mkdir(parents=True, exist_ok=True)
    write_notes_file(notes_file, "track-piano", PIANO_NOTES, [])
    return paths.root


@pytest.fixture
def engine(tmp_path, monkeypatch) -> Path:
    """Installs the simulated engine and returns the file that lets it finish."""
    release = tmp_path / "release"
    script = tmp_path / "fake_engine.py"
    script.write_text(FAKE_ENGINE.format(python=sys.executable, source=str(SOURCE_ROOT), parent=os.getpid(),
                                         release=str(release), notes=BASS_NOTES), encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(jobs_module, "RUN_COMMAND", [sys.executable, str(script)])
    return release


@pytest.fixture
def window(qtbot, tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    assert QTest.qWaitForWindowActive(window)
    yield window
    for job in list(window.queue.jobs):
        window.queue.cancel(job)
    qtbot.waitUntil(lambda: not window.queue.running_jobs(), timeout=10000)
    window.work_view.mix.popover.hide()
    window.work_view.shutdown()


def open_band_work(qtbot, window, root: Path) -> None:
    window.open_work(root)
    view = window.work_view
    qtbot.waitUntil(lambda: not view.sources_task.is_running, timeout=15000)
    qtbot.waitUntil(lambda: view.controller._is_mix_loaded, timeout=15000)
    qtbot.waitUntil(lambda: view.controller.clock.duration > SECONDS - 1, timeout=15000)
    qtbot.waitUntil(lambda: "piano" in view.multitrack.view.headers, timeout=15000)
    QApplication.processEvents()


def multitrack(window):
    return window.work_view.multitrack.view


def header(window, track: str):
    return multitrack(window).headers[track]


def state(window):
    return window.work_view.controller.mix_state()


def paint(window) -> None:
    """Builds the frame as the GPU would (offscreen there is no QRhi): the drawn buttons are there for the click."""
    multitrack(window).canvas.paint_scene(QuadBatch(), OffscreenImages())


def lane_point(window, track: str, time: float) -> QPoint:
    canvas = multitrack(window).canvas
    position = [lane.track for lane in canvas.lanes].index(track)
    return QPoint(round(canvas.x_of(time)), int(canvas.lane_top(position) + canvas.row_height() / 2))


def ruler_point(window, time: float) -> QPoint:
    return QPoint(round(multitrack(window).canvas.x_of(time)), RULER_BARS_HEIGHT // 2)


def bar(window, index: int = 0):
    view = window.work_view
    return view.stage.panes[view.stage.slots[index].viewer].bar


def is_muted(window, track: str) -> bool:
    settings = state(window).tracks.get(track)
    return settings is not None and settings.is_muted


def is_soloed(window, track: str) -> bool:
    settings = state(window).tracks.get(track)
    return settings is not None and settings.is_soloed


def wheel(widget, point: QPoint, delta: int, modifiers: Qt.KeyboardModifier) -> None:
    global_point = widget.mapToGlobal(point)
    QApplication.sendEvent(widget, QWheelEvent(QPointF(point), QPointF(global_point), QPoint(), QPoint(0, delta),
                                               Qt.MouseButton.NoButton, modifiers, Qt.ScrollPhase.NoScrollPhase,
                                               False))


def test_a_band_opens_in_the_multitrack_and_every_lane_control_works_with_clicks(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    lanes = multitrack(window)
    assert lanes.isVisible() and not view.stage.isVisible()
    assert {"drums", "bass", "guitar", "piano"} <= set(lanes.headers)
    assert view.mix.panel.lane_tracks == frozenset(track for track, header in lanes.headers.items()
                                                   if not header.lane.is_family)
    assert lanes.canvas.time_view.duration > SECONDS - 1

    # M, S and volume: the same mix as the player, with right click to go back to the default value.
    click(header(window, "bass").mute_button)
    assert is_muted(window, "bass")
    assert view.mix.panel.source_label.text() == ("Every track plays its recording, with your mix. M, S and volume of "
                                                  "each track are in its lane.")
    right_click(header(window, "bass").mute_button)
    assert not is_muted(window, "bass")
    click(header(window, "drums").solo_button)
    assert is_soloed(window, "drums")
    qtbot.waitUntil(lambda: "bass" not in lanes.canvas.audible_tracks, timeout=3000)
    right_click(header(window, "drums").solo_button)
    assert not is_soloed(window, "drums") and "bass" in lanes.canvas.audible_tracks
    drag_slider(header(window, "guitar").volume.slider, 40)
    assert abs(state(window).tracks["guitar"].volume_percent - 40) <= 2
    right_click(header(window, "guitar").volume.slider)
    assert header(window, "guitar").volume.slider.value() == 100

    # Ctrl+Z undoes what was touched in the lane, as in the Tracks panel.
    click(header(window, "piano").mute_button)
    assert is_muted(window, "piano")
    assert press_shortcut(window, Qt.Key.Key_Z, CONTROL) == "Mixer change undone"
    assert not is_muted(window, "piano") and not header(window, "piano").mute_button.isChecked()

    # Play along: the lane switch and the bar switch are the same, and the lane is tinted.
    click(header(window, "guitar").mine_switch)
    assert state(window).is_your_part_enabled and state(window).your_part.track == "guitar"
    assert view.mix.control.switch.isChecked() and lanes.canvas.mine_track == "guitar"
    click(header(window, "bass").mine_switch)
    assert state(window).your_part.track == "bass" and not header(window, "guitar").mine_switch.isChecked()
    click(view.mix.control.switch)
    assert not state(window).is_your_part_enabled and not header(window, "bass").mine_switch.isChecked()
    assert lanes.canvas.mine_track == ""

    # A click on a lane moves the playhead; dragging on the ruler makes the player's A-B loop.
    QTest.mouseClick(lanes.canvas, LEFT, NO_MODIFIER, lane_point(window, "bass", 12.0))
    assert abs(view.controller.clock.now() - 12.0) < 0.3
    assert lanes.canvas.selected_track == "bass"
    QTest.mousePress(lanes.canvas, LEFT, NO_MODIFIER, ruler_point(window, 4.0))
    QTest.mouseMove(lanes.canvas, ruler_point(window, 7.0))
    QTest.mouseRelease(lanes.canvas, LEFT, NO_MODIFIER, ruler_point(window, 10.0))
    qtbot.waitUntil(lambda: view.controller.loop_end is not None, timeout=5000)
    assert abs(view.controller.loop_start - 4.0) < 0.3 and abs(view.controller.loop_end - 10.0) < 0.3
    qtbot.waitUntil(lambda: lanes.canvas.loop is not None, timeout=3000)

    # Zoom: keyboard +, the magnifiers, Ctrl+wheel and right click to see the whole work.
    whole = lanes.canvas.time_view.shown_seconds()
    press_shortcut(window, Qt.Key.Key_Plus, NO_MODIFIER)
    assert lanes.canvas.time_view.shown_seconds() < whole
    click(lanes.zoom_out_button)
    assert abs(lanes.canvas.time_view.shown_seconds() - whole) < 1e-6
    wheel(lanes.canvas, lane_point(window, "bass", 10.0), 120, CONTROL)
    assert lanes.canvas.time_view.shown_seconds() < whole
    right_click(lanes.zoom_in_button)
    assert lanes.canvas.time_view.shown_seconds() == whole

    # Lane height and follow playhead, with their right click and their palette command.
    slider = lanes.height_slider
    QTest.mouseClick(slider, LEFT, NO_MODIFIER, QPoint(slider.width() - 2, slider.height() // 2))
    assert lanes.lane_height() > DEFAULT_LANE_HEIGHT
    right_click(slider)
    assert lanes.lane_height() == DEFAULT_LANE_HEIGHT
    click(lanes.follow_chip)
    assert not lanes.is_following() and not window.actions_by_id["toggle_follow_playhead"].isChecked()
    run_from_palette(window, "follow the playhead", "Multitrack: follow the playhead")
    assert lanes.is_following()


def test_open_a_part_with_the_strip_breadcrumb_viewer_menu_split_and_escape(qtbot, window, band_work):
    root = band_work
    open_band_work(qtbot, window, root)
    view = window.work_view
    lanes = multitrack(window)

    # Double click on the lane: the multitrack becomes a strip and the stage shows the part in its viewer.
    QTest.mouseDClick(lanes.canvas, LEFT, NO_MODIFIER, lane_point(window, "piano", 5.0))
    assert view.requested_part_track == "piano" and view.stage.isVisible() and lanes.canvas.is_strip
    # With the video beside it the strip is as tall as the top row; its lanes keep the strip's height.
    assert lanes.height() >= lanes.strip_height() and header(window, "piano").property("open") is True
    assert bar(window).all_parts_button.isVisible() and bar(window).part_button.text() == "Piano"
    assert view.stage.shown_viewers() == ("piano",)

    # A click on another row of the strip switches part.
    QTest.mouseClick(lanes.canvas, LEFT, NO_MODIFIER, lane_point(window, "bass", 5.0))
    assert view.requested_part_track == "bass" and bar(window).part_button.text() == "Bass"
    assert header(window, "bass").property("open") is True and header(window, "piano").property("open") is False

    # The Viewer menu of the breadcrumb changes the viewer of the open part.
    click(bar(window).viewer_button)
    menu = view.stage_slots.viewer_menu
    qtbot.waitUntil(menu.isVisible)
    click(menu, menu.actionGeometry(menu.action_for("roll")).center())
    assert view.stage.shown_viewers() == ("roll",) and bar(window).all_parts_button.isVisible()
    assert view.requested_part_track == "bass"

    # Split adds a viewer below with the same part; the breadcrumb stays only on top.
    click(bar(window).split_button)
    assert len(view.stage.slots) == 2 and view.stage.slots[1].part == view.stage.slots[0].part
    assert not bar(window, 1).all_parts_button.isVisible()
    click(bar(window, 1).close_button)
    assert len(view.stage.slots) == 1 and view.is_part_open()

    # "All parts" of the breadcrumb goes back to the whole multitrack.
    click(bar(window).all_parts_button)
    assert not view.is_part_open() and not view.stage.isVisible() and not lanes.canvas.is_strip

    # Open in the header; the X of the breadcrumb goes back.
    click(header(window, "guitar").open_button)
    assert view.requested_part_track == "guitar" and view.stage.isVisible()
    assert bar(window).close_button.toolTip() == "Closes the part and goes back to all of them (Escape)."
    click(bar(window).close_button)
    assert not view.is_part_open() and lanes.top_bar.isVisible()

    # Double click on the header and Escape.
    QTest.mouseDClick(header(window, "drums"), LEFT, NO_MODIFIER, QPoint(60, 10))
    assert view.requested_part_track == "drums" and view.stage.shown_viewers() == ("drum-kit",)
    press_shortcut(window, Qt.Key.Key_Escape, NO_MODIFIER)
    assert not view.is_part_open() and not view.stage.isVisible()

    # The notes button of the Tracks panel row also opens the part (the piano, which already has notes).
    if view.sidebar.current_page() != "tracks" or view.sidebar.is_collapsed():
        click(view.sidebar._buttons["tracks"])
    click(view.mix.panel.rows["piano"].notes_button)
    assert view.requested_part_track == "piano" and view.stage.isVisible() and lanes.canvas.is_strip
    press_shortcut(window, Qt.Key.Key_Escape, NO_MODIFIER)
    assert not view.is_part_open()

    # And from the palette.
    click(header(window, "piano").open_button)
    assert view.is_part_open()
    run_from_palette(window, "back to all", "Multitrack: back to all the parts")
    assert not view.is_part_open()


def test_the_4_lane_states_without_notes_follow_the_queue(qtbot, window, band_work, engine):
    root = band_work
    open_band_work(qtbot, window, root)
    section = window.work_view.multitrack
    canvas = multitrack(window).canvas
    qtbot.waitUntil(lambda: section.contents["guitar"].peaks is not None, timeout=15000)

    def lane_text(track: str) -> str:
        return lane_state_text(section.contents[track].transcription)

    def buttons() -> dict[str, QPoint]:
        paint(window)
        return {track: rect.center().toPoint() for rect, track in canvas.button_rects()}

    assert section.contents["piano"].transcription.state == LaneNotes.HAS_NOTES
    assert lane_text("bass") == "No notes yet" and "bass" in buttons()

    # Transcribe in the lane: it runs with its progress; the second waits in the queue with its waveform.
    QTest.mouseClick(canvas, LEFT, NO_MODIFIER, buttons()["bass"])
    bass_job = window.queue.active_track_job(root, "bass")
    assert bass_job is not None
    qtbot.waitUntil(lambda: lane_text("bass") == "Transcribing... 50%", timeout=10000)
    QTest.mouseClick(canvas, LEFT, NO_MODIFIER, buttons()["guitar"])
    guitar_job = window.queue.active_track_job(root, "guitar")
    assert guitar_job is not None and guitar_job.status == JobStatus.QUEUED
    assert lane_text("guitar") == "Queued for transcription"
    assert "bass" not in buttons() and "guitar" not in buttons()

    # When done, the bass has notes and the guitar fails with Retry.
    engine.write_text("", encoding="utf-8")
    qtbot.waitUntil(lambda: bass_job.status == JobStatus.DONE and guitar_job.status == JobStatus.FAILED,
                    timeout=20000)
    qtbot.waitUntil(lambda: lane_text("guitar") == "Could not transcribe", timeout=5000)
    qtbot.waitUntil(lambda: section.contents["bass"].transcription.state == LaneNotes.HAS_NOTES, timeout=10000)
    QTest.mouseClick(canvas, LEFT, NO_MODIFIER, buttons()["guitar"])
    retry_job = window.queue.last_track_job(root, "guitar")
    assert retry_job is not guitar_job
    # The simulated engine fails again with the guitar: the lane offers Retry again.
    qtbot.waitUntil(lambda: retry_job.status == JobStatus.FAILED, timeout=10000)
    qtbot.waitUntil(lambda: lane_text("guitar") == "Could not transcribe" and "guitar" in buttons(), timeout=5000)


def test_a_work_with_1_instrument_opens_in_its_viewer(qtbot, window, tmp_path):
    window.open_work(make_piano_solo_work(tmp_path / "piano"))
    view = window.work_view
    qtbot.waitUntil(lambda: not view.sources_task.is_running, timeout=15000)
    QApplication.processEvents()
    assert not multitrack(window).isVisible() and view.stage.isVisible()
    assert not view.is_part_open()


def test_the_lane_and_part_names_follow_the_language(qtbot, window, band_work):
    """A work open in English: when switching to Spanish, the header of each lane and the rows of the Part menu are
    rebuilt (title and instrument), like the Tracks panel."""
    open_band_work(qtbot, window, band_work)
    lane_names = ("lead_vocals", "backing_vocals", "drums", "bass", "guitar")
    assert header(window, "drums").name_label.text() == "Drums"
    install_language("es")
    QApplication.processEvents()
    # The instrument shows only when it says more than the name (no "Guitar" under "Guitar").
    expected = {
        "lead_vocals": ("Voz principal", "Tenor"),
        "backing_vocals": ("Coros", ""),
        "drums": ("Batería", ""),
        "bass": ("Bajo", "Bajo de 4"),
        "guitar": ("Guitarra", ""),
    }
    lanes = {track: (header(window, track).name_label.text(), header(window, track).instrument_label.text())
             for track in lane_names}
    assert lanes == expected
    stage_slots = window.work_view.stage_slots
    stage_slots.part_menu.set_rows(stage_slots.part_rows(None))
    rows = {track: (row.name_label.text(), row.instrument_label.text())
            for track, row in stage_slots.part_menu.rows.items() if track in expected}
    assert rows == expected


def test_a_part_finished_by_transcribe_tracks_shows_its_notes_while_the_job_still_runs(qtbot, window, band_work):
    """transcribe-tracks finishes part by part: the bass lane has notes as soon as its steps end and its file appears,
    without waiting for the job to end; the guitar lane shows its progress and does not offer to transcribe (no
    duplicate is queued)."""
    root = band_work
    open_band_work(qtbot, window, root)
    section = window.work_view.multitrack
    canvas = multitrack(window).canvas
    qtbot.waitUntil(lambda: section.contents["bass"].peaks is not None, timeout=15000)
    job = jobs_module.Job(900, "Transcribe the notes", [], root, TRACKS_TRANSCRIPTION_STAGE,
                          status=JobStatus.RUNNING)
    job.steps = [jobs_module.StepProgress("bass:transcribe", 1.0, "track:bass", jobs_module.StepStatus.DONE),
                 jobs_module.StepProgress("guitar:transcribe", 1.0, "track:guitar", jobs_module.StepStatus.RUNNING,
                                          done=1, total=4)]
    window.queue.jobs.append(job)
    window.queue.job_changed.emit(job)
    assert section.contents["bass"].transcription.state == LaneNotes.MISSING
    write_notes_file(root / "Transcription" / "midi" / "track-bass.notes.json", "track-bass", BASS_NOTES, [])
    window.queue.job_changed.emit(job)
    assert section.contents["bass"].transcription.state == LaneNotes.HAS_NOTES
    qtbot.waitUntil(lambda: section.contents["bass"].notes is not None, timeout=10000)
    assert section.contents["guitar"].transcription.state == LaneNotes.RUNNING
    assert lane_state_text(section.contents["guitar"].transcription) == "Transcribing... 25%"
    paint(window)
    assert "guitar" not in [track for _rect, track in canvas.button_rects()]
    jobs_before = len(window.queue.jobs)
    window.work_view.stage_slots.transcribe("guitar")
    assert len(window.queue.jobs) == jobs_before
    window.queue.jobs.remove(job)


def test_an_open_part_keeps_its_track_when_play_along_changes(qtbot, window, band_work):
    """Opening the part that is "my part" keeps it with its track: changing Play along afterwards moves neither the
    viewer, nor the strip, nor what view.json saved."""
    root = band_work
    open_band_work(qtbot, window, root)
    view = window.work_view
    click(header(window, "bass").mine_switch)
    assert state(window).your_part.track == "bass"
    click(header(window, "bass").open_button)
    assert view.requested_part_track == "bass" and view.stage.slots[0].part == "bass"
    view.multitrack.set_mine("guitar", True)
    assert state(window).your_part.track == "guitar"
    QApplication.processEvents()
    assert view.requested_part_track == "bass" and view.stage.slots[0].part == "bass"
    assert bar(window).part_button.text() == "Bass"
    assert view.stage_slots.part_of(view.stage.slots[0].viewer).track == "bass"


def test_the_waveform_is_recalculated_when_the_separation_is_redone(qtbot, window, band_work):
    """The waveform in memory is identified by path, size and date: redoing the separation reads it again."""
    open_band_work(qtbot, window, band_work)
    section = window.work_view.multitrack
    qtbot.waitUntil(lambda: section.contents["bass"].peaks is not None, timeout=15000)
    before = section.contents["bass"].peaks
    stem = next(lane.audio_file for lane in section.lanes if lane.track == "bass")
    soundfile.write(str(stem), np.zeros((4000, 2), dtype=np.float32) + 0.25, 8000)
    section.refresh_work()
    qtbot.waitUntil(lambda: section.contents["bass"].peaks is not None and section.contents["bass"].peaks is not before,
                    timeout=15000)
    assert section.contents["bass"].peaks.duration < before.duration


def test_the_badge_of_my_part_says_silenced_only_when_muted_and_the_guide_level_when_guide(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    lanes = multitrack(window)
    window.work_view.multitrack.set_mine("guitar", True)
    qtbot.waitUntil(lambda: lanes.canvas.mine_track == "guitar", timeout=3000)
    assert lanes.canvas.mine_guide_percent is None
    assert mine_badge_text(lanes.canvas.mine_guide_percent) == "Muted: you play it"
    window.work_view.controller.set_part_mode(PartMode.GUIDE)
    window.work_view.controller.set_guide_level(0.3)
    qtbot.waitUntil(lambda: lanes.canvas.mine_guide_percent == 30, timeout=3000)
    assert mine_badge_text(30) == "Guide, 30 %"
    paint(window)
    window.work_view.controller.set_part_mode(PartMode.MUTED)
    qtbot.waitUntil(lambda: lanes.canvas.mine_guide_percent is None, timeout=3000)


def test_refreshing_the_work_keeps_the_lane_height_and_the_headers(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    section = window.work_view.multitrack
    lanes = multitrack(window)
    lanes.set_lane_height(97)
    before = dict(lanes.headers)
    section.refresh_work()
    QApplication.processEvents()
    assert lanes.lane_height() == 97 and lanes.height_slider.value() == 97
    assert lanes.headers == before and all(lanes.headers[track] is before[track] for track in before)
    assert all(lanes.headers[lane.track].lane is lane for lane in lanes.canvas.lanes)


def test_opening_another_work_resets_the_time_view_the_height_and_follow(qtbot, window, band_work, tmp_path):
    open_band_work(qtbot, window, band_work)
    lanes = multitrack(window)
    lanes.set_following(False)
    lanes.set_lane_height(120)
    lanes.canvas.zoom(4.0)
    assert lanes.canvas.time_view.shown_seconds() < SECONDS - 1
    window.work_view.multitrack.open_work(window.work_view.paths)
    QApplication.processEvents()
    assert lanes.is_following()
    assert lanes.canvas.time_view.seconds == 0.0 and lanes.canvas.time_view.start == 0.0
    assert lanes.lane_height() != 120


def test_choosing_a_part_that_is_not_a_lane_closes_the_open_part(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    click(header(window, "bass").open_button)
    assert view.requested_part_track == "bass"
    view.stage_slots.set_slots([StageSlot("roll", "mix")])
    qtbot.waitUntil(lambda: not view.is_part_open(), timeout=3000)
    assert view.requested_part_track == "" and not view.stage.isVisible()


def test_the_notes_button_of_a_part_without_lane_opens_it_as_a_part(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    del view.multitrack.contents["other"]
    view.show_track_notes("other")
    assert view.requested_part_track == "other" and view.stage.isVisible() and view.stage_slots.slots[0].part == "other"
    press_shortcut(window, Qt.Key.Key_Escape, NO_MODIFIER)
    assert not view.is_part_open()


def test_a_work_curated_by_an_older_version_opens_in_the_multitrack_and_every_part_goes_back_to_it(
        qtbot, window, band_work):
    """A curation.json of an older format left the work without lanes: it opened in a viewer with no multitrack and
    no way to reach it. Its lanes are the tracks of stems.json until Reprocess curates it again."""
    curation = WorkPaths(band_work).curation_file
    curation.parent.mkdir(parents=True, exist_ok=True)
    curation.write_text(json.dumps({"version": 1, "heads": []}), encoding="utf-8")
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    lanes = multitrack(window)
    assert lanes.isVisible() and not view.stage.isVisible() and not lanes.canvas.is_strip
    assert "lead_vocals" in lanes.headers and "bass" in lanes.headers

    # Double click on a lane, back with All parts.
    QTest.mouseDClick(lanes.canvas, LEFT, NO_MODIFIER, lane_point(window, "piano", 5.0))
    assert view.requested_part_track == "piano" and lanes.isVisible() and lanes.canvas.is_strip
    click(bar(window).all_parts_button)
    assert not view.is_part_open() and not lanes.canvas.is_strip

    # Open in the header, back with Escape.
    click(header(window, "bass").open_button)
    assert view.requested_part_track == "bass" and view.stage.isVisible() and lanes.isVisible()
    press_shortcut(window, Qt.Key.Key_Escape, NO_MODIFIER)
    assert not view.is_part_open() and not view.stage.isVisible()

    # Open the selected lane with its shortcut, back with the X of the breadcrumb.
    QTest.mouseClick(lanes.canvas, LEFT, NO_MODIFIER, lane_point(window, "guitar", 12.0))
    press_shortcut(window, Qt.Key.Key_9, CONTROL | Qt.KeyboardModifier.ShiftModifier)
    assert view.requested_part_track == "guitar" and lanes.isVisible()
    click(bar(window).close_button)
    assert not view.is_part_open()

    # Back with the shortcut, and from the palette both ways.
    click(header(window, "piano").open_button)
    press_shortcut(window, Qt.Key.Key_8, CONTROL | Qt.KeyboardModifier.ShiftModifier)
    assert not view.is_part_open()
    run_from_palette(window, "open the selected", "Multitrack: open the selected part")
    assert view.requested_part_track == "guitar" and lanes.isVisible()
    run_from_palette(window, "back to all", "Multitrack: back to all the parts")
    assert not view.is_part_open() and lanes.top_bar.isVisible()


def test_a_work_made_by_an_older_version_posts_a_single_notice_with_reprocess(qtbot, window, band_work):
    """The outputs of an older format are outdated steps, not errors: the only notice is the one that offers Reprocess,
    in English with its plural, and no message about the outdated files is posted besides it. The notice counts the
    steps the Reprocess dialog checks: the 2 made by an older version and the ones the work never had."""
    install_language("en")
    paths = WorkPaths(band_work)
    paths.curation_file.parent.mkdir(parents=True, exist_ok=True)
    paths.curation_file.write_text(json.dumps({"version": 1, "heads": []}), encoding="utf-8")
    paths.steps_dir.mkdir(parents=True, exist_ok=True)
    for stage in ("separate-stems", "curate-stems"):
        paths.step_record_file(stage).write_text(json.dumps({"version": 0, "engine": "old"}), encoding="utf-8")
    view = window.work_view
    messages, notices = [], []
    view.message_posted.connect(messages.append)
    view.notice_posted.connect(lambda text, kind, actions: notices.append((text, kind, [name for name, _ in actions])))
    open_band_work(qtbot, window, band_work)
    qtbot.wait(500)
    outdated = [notice for notice in notices if "older version" in notice[0]]
    required = plan_reprocess_sections(paths, view.work_kind, set()).required
    assert {"separate-stems", "curate-stems"} <= set(required) and len(required) > 2
    assert outdated == [(f"{len(required)} steps made by an older version or missing", "info", ["Reprocess"])]
    assert not [text for text in messages if "older version" in text]


def test_extreme_saved_shares_and_a_huge_mixer_still_leave_the_strip_and_the_way_back(qtbot, window, band_work):
    paths = WorkPaths(band_work)
    paths.transcription_dir.mkdir(parents=True, exist_ok=True)
    write_view_file(paths.transcription_dir / VIEW_FILE_NAME, ViewSettings(
        part_shares={PART_SHARE_TOP_ROW: MAX_PART_SHARE, "piano": MAX_PART_SHARE}, is_mixer_open=True,
        mixer_height=5000))
    window.resize(1366, 768)
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    lanes = multitrack(window)
    click(header(window, "bass").open_button)
    assert view.requested_part_track == "bass" and lanes.canvas.is_strip
    assert lanes.isVisible() and lanes.height() >= lanes.strip_minimum_height() > lanes.canvas.ruler_height()
    assert view.stage.isVisible() and bar(window).all_parts_button.isVisible()
    click(bar(window).all_parts_button)
    assert not view.is_part_open() and lanes.isVisible() and not lanes.canvas.is_strip


def test_open_the_selected_part_and_go_back_to_all_from_shortcuts_and_the_palette(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    QTest.mouseClick(multitrack(window).canvas, LEFT, NO_MODIFIER, lane_point(window, "bass", 12.0))
    assert multitrack(window).canvas.selected_track == "bass"
    press_shortcut(window, Qt.Key.Key_9, CONTROL | Qt.KeyboardModifier.ShiftModifier)
    assert view.requested_part_track == "bass" and view.stage.isVisible()
    press_shortcut(window, Qt.Key.Key_8, CONTROL | Qt.KeyboardModifier.ShiftModifier)
    assert not view.is_part_open()
    run_from_palette(window, "open the selected", "Multitrack: open the selected part")
    assert view.requested_part_track == "bass"


def test_the_source_combos_show_the_open_part_in_the_piano_viewer_and_recover_the_choice(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    click(header(window, "piano").open_button)
    assert view.stage.shown_viewers() == ("piano",)
    chosen = view.source_combo.currentData()
    assert chosen and view.source_combo.isEnabled()
    view.stage_slots.set_slots([StageSlot("piano", "guitar")])
    qtbot.waitUntil(lambda: view.source_combo.currentText() == "Guitar", timeout=3000)
    assert view.compare_combo.currentText() == "Guitar"
    assert not view.source_combo.isEnabled() and not view.compare_check.isEnabled()
    assert view.chosen_source() == chosen
    view.stage_slots.set_slots([StageSlot("piano", "piano")])
    qtbot.waitUntil(lambda: view.source_combo.currentData() == chosen, timeout=3000)
    assert view.source_combo.isEnabled() and view.source_combo.count() == len(view.available_sources)


def test_loop_handles_chords_row_drag_scroll_scrollbar_strip_header_and_the_part_chip_with_real_clicks(
        qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    lanes = multitrack(window)
    canvas = lanes.canvas
    lanes.set_following(False)
    # The work opens with the video hidden; the header's video switch shows it and hides it again, and the multitrack
    # takes the whole row.
    assert not view.stage.video_frame.isVisible()
    click(window.header.part_buttons[0])
    qtbot.waitUntil(view.stage.video_frame.isVisible, timeout=3000)
    click(window.header.part_buttons[0])
    qtbot.waitUntil(lambda: not view.stage.video_frame.isVisible() and lanes.width() == view.video_splitter.width(),
                    timeout=3000)

    # New loop on the ruler; handle A is dragged back, B forward and the body moves the loop.
    QTest.mousePress(canvas, LEFT, NO_MODIFIER, ruler_point(window, 8.0))
    QTest.mouseMove(canvas, ruler_point(window, 12.0))
    QTest.mouseRelease(canvas, LEFT, NO_MODIFIER, ruler_point(window, 16.0))
    qtbot.waitUntil(lambda: canvas.loop is not None, timeout=3000)
    start, end = canvas.loop
    y = RULER_BARS_HEIGHT // 2
    x_start = round(canvas.x_of(start)) + 2
    QTest.mousePress(canvas, LEFT, NO_MODIFIER, QPoint(x_start, y))
    QTest.mouseMove(canvas, QPoint(x_start - 60, y))
    QTest.mouseRelease(canvas, LEFT, NO_MODIFIER, QPoint(x_start - 60, y))
    qtbot.waitUntil(lambda: canvas.loop is not None and canvas.loop[0] < start - 0.5, timeout=3000)
    assert abs(canvas.loop[1] - end) < 0.3
    start, end = canvas.loop
    x_end = round(canvas.x_of(end)) - 2
    QTest.mousePress(canvas, LEFT, NO_MODIFIER, QPoint(x_end, y))
    QTest.mouseMove(canvas, QPoint(x_end + 60, y))
    QTest.mouseRelease(canvas, LEFT, NO_MODIFIER, QPoint(x_end + 60, y))
    qtbot.waitUntil(lambda: canvas.loop is not None and canvas.loop[1] > end + 0.5, timeout=3000)
    assert abs(canvas.loop[0] - start) < 0.3
    start, end = canvas.loop
    middle = round(canvas.x_of((start + end) / 2))
    QTest.mousePress(canvas, LEFT, NO_MODIFIER, QPoint(middle, y))
    QTest.mouseMove(canvas, QPoint(middle + 80, y))
    QTest.mouseRelease(canvas, LEFT, NO_MODIFIER, QPoint(middle + 80, y))
    qtbot.waitUntil(lambda: canvas.loop is not None and canvas.loop[0] > start + 0.5, timeout=3000)
    assert abs((canvas.loop[1] - canvas.loop[0]) - (end - start)) < 0.3

    view.controller.clear_loop()
    qtbot.waitUntil(lambda: canvas.loop is None, timeout=3000)

    # A click on the chord row moves the playhead to the start of the chord.
    lanes.set_chords([ChordSpan(8.0, 12.0, "Am7"), ChordSpan(12.0, 16.0, "C")], find_key("A minor"))
    QApplication.processEvents()
    QTest.mouseClick(canvas, LEFT, NO_MODIFIER, QPoint(round(canvas.x_of(14.0)), RULER_BARS_HEIGHT + 4))
    assert abs(view.controller.clock.now() - 12.0) < 0.3

    # Dragging the canvas moves the time window.
    press_shortcut(window, Qt.Key.Key_Plus, NO_MODIFIER)
    press_shortcut(window, Qt.Key.Key_Plus, NO_MODIFIER)
    canvas.time_view.start = 6.0
    before = canvas.time_view.start
    point = lane_point(window, "bass", 10.0)
    QTest.mousePress(canvas, LEFT, NO_MODIFIER, point)
    QTest.mouseMove(canvas, point + QPoint(120, 0))
    QTest.mouseRelease(canvas, LEFT, NO_MODIFIER, point + QPoint(120, 0))
    assert canvas.time_view.start < before - 0.1

    # The vertical bar moves the lanes when they do not fit.
    lanes.set_lane_height(140)
    QApplication.processEvents()
    assert lanes.scroll_bar.maximum() > 0 and canvas.scroll_y == 0
    bar_rect = lanes.scroll_bar.rect()
    QTest.mouseClick(lanes.scroll_bar, LEFT, NO_MODIFIER, QPoint(bar_rect.center().x(), bar_rect.bottom() - 3))
    assert lanes.scroll_bar.value() > 0 and canvas.scroll_y == lanes.scroll_bar.value()
    lanes.set_lane_height(DEFAULT_LANE_HEIGHT)

    # With a part open, a click on the strip header opens that part.
    click(header(window, "piano").open_button)
    assert view.requested_part_track == "piano" and canvas.is_strip
    QTest.mouseClick(header(window, "bass"), LEFT, NO_MODIFIER, QPoint(20, 4))
    assert view.requested_part_track == "bass" and bar(window).part_button.text() == "Bass"

    # The Part chip of the breadcrumb switches part with a click on its menu row.
    click(bar(window).part_button)
    menu = view.stage_slots.part_menu
    assert menu.isVisible()
    row = menu.rows["guitar"]
    QTest.mouseClick(row, LEFT, NO_MODIFIER, row.rect().center())
    qtbot.waitUntil(lambda: view.requested_part_track == "guitar", timeout=3000)
    assert bar(window).part_button.text() == "Guitar"


def test_the_strip_keeps_mute_solo_and_volume_on_every_lane_with_the_same_mix_as_the_full_lanes(
        qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    lanes = multitrack(window)
    QTest.mouseDClick(lanes.canvas, LEFT, NO_MODIFIER, lane_point(window, "piano", 5.0))
    assert view.requested_part_track == "piano" and lanes.canvas.is_strip
    bass = header(window, "bass")

    # Each strip lane shows M, S and a small volume inside the thin row, without meter.
    for track in ("drums", "bass", "guitar", "piano"):
        strip_header = header(window, track)
        assert strip_header.mute_button.isVisible() and strip_header.solo_button.isVisible()
        assert strip_header.volume.isVisible() and not strip_header.volume.meter.isVisible()
        assert strip_header.height() == STRIP_LANE_HEIGHT
        assert strip_header.mute_button.height() < STRIP_LANE_HEIGHT
        assert strip_header.volume.slider.height() < STRIP_LANE_HEIGHT
    assert bass.mute_button.toolTip().startswith("Mute this track")

    # The clicks and the drag on the strip change the mix without switching part.
    click(bass.mute_button)
    assert is_muted(window, "bass") and view.requested_part_track == "piano"
    click(header(window, "drums").solo_button)
    assert is_soloed(window, "drums") and view.requested_part_track == "piano"
    drag_slider(header(window, "guitar").volume.slider, 40)
    assert abs(state(window).tracks["guitar"].volume_percent - 40) <= 2 and view.requested_part_track == "piano"

    # When the part closes, the full lanes show that same mix.
    press_shortcut(window, Qt.Key.Key_Escape, NO_MODIFIER)
    assert not lanes.canvas.is_strip
    assert header(window, "bass").mute_button.isChecked() and header(window, "drums").solo_button.isChecked()
    assert abs(header(window, "guitar").volume.slider.value() - 40) <= 2
    assert header(window, "guitar").volume.meter.isVisible()

    # And the right click of each control resets them in the strip too.
    QTest.mouseDClick(lanes.canvas, LEFT, NO_MODIFIER, lane_point(window, "piano", 5.0))
    right_click(header(window, "bass").mute_button)
    right_click(header(window, "drums").solo_button)
    right_click(header(window, "guitar").volume.slider)
    assert not is_muted(window, "bass") and not is_soloed(window, "drums")
    assert "guitar" not in state(window).tracks or state(window).tracks["guitar"].volume_percent == 100
    assert header(window, "guitar").volume.slider.value() == 100


def test_the_lanes_are_a_tree_of_families_and_the_caret_folds_the_children(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    lanes = multitrack(window)
    tracks = [lane.track for lane in lanes.canvas.lanes]
    # Vocals comes once, as a family lane above its 2 children, indented under it; no lane is repeated.
    assert tracks.index("vocals") + 1 == tracks.index("lead_vocals")
    assert tracks.index("lead_vocals") + 1 == tracks.index("backing_vocals")
    assert len(tracks) == len(set(tracks))
    family, child = header(window, "vocals"), header(window, "lead_vocals")
    assert family.caret is not None and family.caret.isChecked() and child.caret is None
    assert not family.open_button.isVisible() and child.open_button.isVisible()
    assert child.color_bar.x() > family.color_bar.x()
    assert window.work_view.multitrack.is_multitrack()

    # The caret closes the family: its children leave the canvas and their headers hide; it opens them again.
    click(family.caret)
    assert [lane.track for lane in lanes.canvas.lanes] == [track for track in tracks
                                                          if track not in ("lead_vocals", "backing_vocals")]
    assert not child.isVisible() and family.isVisible()
    # A double click on the family lane opens no part (it has none of its own).
    QTest.mouseDClick(lanes.canvas, LEFT, NO_MODIFIER, lane_point(window, "vocals", 2.0))
    assert lanes.canvas.is_strip is False
    click(family.caret)
    assert [lane.track for lane in lanes.canvas.lanes] == tracks and child.isVisible()

    # The family's M mutes its whole track, as in the Tracks panel.
    click(family.mute_button)
    assert is_muted(window, "vocals")


def test_the_part_menu_lists_the_tree_and_a_click_on_a_child_shows_it(qtbot, window, band_work):
    from test_stage_e2e import click_in_popup

    open_band_work(qtbot, window, band_work)
    view = window.work_view
    click(header(window, "bass").open_button)
    qtbot.waitUntil(lambda: view.is_part_open(), timeout=3000)
    part_button = bar(window).part_button
    click(part_button)
    menu = view.stage_slots.part_menu
    qtbot.waitUntil(menu.isVisible, timeout=3000)
    # Vocals is a group part (it opens in the voice viewer with both voices); its lead and backing go indented under it.
    assert list(menu.family_titles) == []
    order = [menu.rows_layout.itemAt(index).widget().track for index in range(menu.rows_layout.count())]
    assert order[:3] == ["vocals", "lead_vocals", "backing_vocals"]
    lead, drums = menu.rows["lead_vocals"], menu.rows["drums"]
    assert lead.icon_label.mapTo(menu, QPoint()).x() > drums.icon_label.mapTo(menu, QPoint()).x()
    assert menu.rows["vocals"].name_label.text() == "Vocals"
    click_in_popup(lead)
    qtbot.waitUntil(lambda: view.stage_slots.slots[0].part == "lead_vocals", timeout=3000)
    assert not menu.isVisible()


# ---------------------------------------------------------------- groups, percussion set and guitar roll

PERCUSSION_PITCHES = {"tambourine": 54, "cowbell": 56, "bongos": 60, "congas": 62, "timbales": 65, "claves": 75}
HITS_PER_PERCUSSION_LANE = 10
GUITAR_NOTES = [{"pitch": 55 + index % 5, "start": 0.4 * index, "end": 0.4 * index + 0.3, "velocity": 80}
                for index in range(24)]
LEAD_NOTES = [{"pitch": 64 + index % 3, "start": 1.0 * index, "end": 1.0 * index + 0.8, "velocity": 85}
              for index in range(12)]
BACKING_NOTES = [{"pitch": 52 + index % 3, "start": 1.0 * index + 0.5, "end": 1.0 * index + 1.2, "velocity": 70}
                 for index in range(10)]


@pytest.fixture
def percussion_work(band_work) -> Path:
    """The band with percussion in its drums (6 instruments, 10 hits each), a guitar, and a lead and a backing voice."""
    from curated_work import write_stem_curation

    from zapada.transcription.track_notes import record_track, track_notes_file

    paths = WorkPaths(band_work)
    write_stem_curation(paths, {"drums": -6.0, "bass": -8.0, "vocals": -7.0, "other": -9.0}, drums_kind="percussion")
    hits = [{"pitch": pitch, "start": 0.25 + 0.4 * index + 0.05 * row, "end": 0.3 + 0.4 * index + 0.05 * row,
             "velocity": 40 + 8 * index, "lane": lane}
            for row, (lane, pitch) in enumerate(PERCUSSION_PITCHES.items())
            for index in range(HITS_PER_PERCUSSION_LANE)]
    for track, notes in (("drums", hits), ("guitar", GUITAR_NOTES), ("lead_vocals", LEAD_NOTES),
                         ("backing_vocals", BACKING_NOTES)):
        write_notes_file(track_notes_file(paths, track), f"track-{track}", notes, [])
    record_track(paths, "drums", {"instrument": "percussion", "lanes": {lane: HITS_PER_PERCUSSION_LANE
                                                                        for lane in PERCUSSION_PITCHES}})
    return band_work


def lane_of(window, track: str):
    return next(lane for lane in multitrack(window).canvas.lanes if lane.track == track)


def open_percussion_work(qtbot, window, root: Path) -> None:
    open_band_work(qtbot, window, root)
    qtbot.waitUntil(lambda: lane_of(window, "guitar").has_drawing() and lane_of(window, "drums").has_drawing(),
                    timeout=15000)
    qtbot.waitUntil(lambda: len(lane_of(window, "vocals").layers) == 2, timeout=15000)
    QApplication.processEvents()


def test_a_group_lane_draws_its_children_in_their_colors_and_its_caret_opens_and_closes_them(
        qtbot, window, percussion_work):
    open_percussion_work(qtbot, window, percussion_work)
    lanes = multitrack(window)
    group = lane_of(window, "vocals")
    assert group.is_group and group.is_family
    # One layer per child, each in its child's own color, so the voices can be told apart on the group lane.
    (lead_color, lead), (backing_color, backing) = group.layers
    assert (len(lead), len(backing)) == (len(LEAD_NOTES), len(BACKING_NOTES))
    assert lead_color != backing_color
    assert lead_color == lane_of(window, "lead_vocals").color
    assert backing_color == lane_of(window, "backing_vocals").color
    batch = QuadBatch()
    lanes.canvas.paint_scene(batch, OffscreenImages())
    colors = batch.instances()[:, COLOR0]
    for color in (lead_color, backing_color):
        assert np.any(np.all(np.isclose(colors[:, :3], premultiplied(color)[:3], atol=0.02), axis=1))

    tracks = [lane.track for lane in lanes.canvas.lanes]
    caret = header(window, "vocals").caret
    click(caret)
    assert [lane.track for lane in lanes.canvas.lanes] == [track for track in tracks
                                                          if track not in ("lead_vocals", "backing_vocals")]
    assert lane_of(window, "vocals").has_drawing()
    click(caret)
    assert [lane.track for lane in lanes.canvas.lanes] == tracks


def test_a_percussion_set_lane_has_a_row_per_instrument_and_draws_every_hit(qtbot, window, percussion_work):
    open_percussion_work(qtbot, window, percussion_work)
    canvas = multitrack(window).canvas
    drums = lane_of(window, "drums")
    assert drums.drawing == "percussion" and drums.is_group
    hits = drums.percussion_hits
    assert len(hits.lane_list) == len(PERCUSSION_PITCHES) == 6
    assert len(hits) == 6 * HITS_PER_PERCUSSION_LANE
    # Every instrument of the set has its own lane under the group, and no hit is left out of the rows.
    tracks = [lane.track for lane in canvas.lanes]
    assert {track for track in tracks if track.startswith("drums/")} == {f"drums/{lane}" for lane in PERCUSSION_PITCHES}

    canvas.time_view.start = 0.0
    batch = QuadBatch()
    canvas.paint_scene(batch, OffscreenImages())
    rows = batch.instances()
    top = canvas.lane_top(tracks.index("drums"))
    position = tracks.index("drums")
    inside = (rows[:, 1] >= top) & (rows[:, 1] < top + canvas.height_of(position))
    is_dot = inside & (rows[:, CORNER_RADIUS] > 0) & (rows[:, 2] == rows[:, 3])
    assert int(np.sum(is_dot)) == len(hits)
    # Each row's label sits in a band of its own above its hits: no label chip covers a hit.
    chip_color = premultiplied(theme.DRUM_LABEL_BACKGROUND)
    is_chip = inside & np.all(np.isclose(rows[:, COLOR0], chip_color, atol=0.01), axis=1)
    chips, dots = rows[is_chip, :4], rows[is_dot, :4]
    assert len(chips) == 6
    overlaps = ((dots[:, None, 0] < chips[None, :, 0] + chips[None, :, 2])
                & (chips[None, :, 0] < dots[:, None, 0] + dots[:, None, 2])
                & (dots[:, None, 1] < chips[None, :, 1] + chips[None, :, 3])
                & (chips[None, :, 1] < dots[:, None, 1] + dots[:, None, 3]))
    assert not overlaps.any()
    # The lane is as tall as its 6 rows need (a line of label each), its header follows it and the next lane starts
    # right below, so the rows never squeeze into the shared height.
    assert canvas.height_of(position) >= 6 * PERCUSSION_ROW_HEIGHT
    assert canvas.height_of(position + 1) == canvas.lane_height
    header = multitrack(window).headers["drums"]
    assert header.height() == canvas.height_of(position)
    assert canvas.lane_at(top + canvas.height_of(position) + 1) == position + 1
    # Harder hits are drawn brighter (the velocity grows along each row).
    brightness = rows[is_dot][:, COLOR0].sum(axis=1)
    assert brightness.max() > brightness.min()


def test_the_guitar_lane_is_a_roll_fitted_to_its_notes_without_strums_or_chords(qtbot, window, percussion_work):
    open_percussion_work(qtbot, window, percussion_work)
    canvas = multitrack(window).canvas
    guitar = lane_of(window, "guitar")
    assert guitar.drawing == "melodic"
    pitches = [note["pitch"] for note in GUITAR_NOTES]
    assert guitar.range_low <= min(pitches) and guitar.range_high >= max(pitches)
    assert guitar.range_high - guitar.range_low <= (max(pitches) - min(pitches)) + 2 * 2 + 12
    assert not hasattr(guitar, "chords") and not hasattr(guitar, "strums")
    tracks = [lane.track for lane in canvas.lanes]
    # The guitar lane is the last one: scrolled into view whatever the height the bar leaves the lanes.
    multitrack(window).scroll_bar.setValue(multitrack(window).scroll_bar.maximum())
    canvas.time_view.start = 0.0
    batch = QuadBatch()
    canvas.paint_scene(batch, OffscreenImages())
    rows = batch.instances()
    top = canvas.lane_top(tracks.index("guitar"))
    assert top + canvas.row_height() <= canvas.height()
    inside = (rows[:, 1] >= top) & (rows[:, 1] < top + canvas.row_height())
    bars = inside & np.all(np.isclose(rows[:, COLOR0][:, :3], premultiplied(guitar.color)[:3], atol=0.02), axis=1)
    # Every note is a bar in the guitar's color, except the one under the playhead, which is lit.
    assert int(np.sum(bars)) >= len(GUITAR_NOTES) - 1


def test_the_multitrack_bar_takes_the_layouts_of_the_viewer_bars_with_clicks(qtbot, window, band_work):
    """The multitrack bar has the zones and the layout button of the viewer bars: Automatic picks a layout for the size
    of the multitrack, and a layout chosen there is the setting of every bar, the viewers' included."""
    open_band_work(qtbot, window, band_work)
    bar = multitrack(window).top_bar
    assert bar.layout_setting == BarLayout.AUTOMATIC
    assert bar.zones[Zone.SHOW].controls() == [multitrack(window).follow_chip, multitrack(window).mixer_chip]
    choose_layout(qtbot, bar, BarLayout.CHIPS)
    assert bar.bar_layout == BarLayout.CHIPS and not bar.second_row.isVisible()
    assert window.work_view.settings.bar_layout == BarLayout.CHIPS
    assert {pane.bar.layout_setting for pane in window.work_view.stage.panes.values()} == {BarLayout.CHIPS}
    assert bar.minimumWidth() <= bar.width()
    choose_layout(qtbot, bar, BarLayout.AUTOMATIC)
    assert bar.layout_setting == BarLayout.AUTOMATIC
    assert window.work_view.settings.bar_layout == BarLayout.AUTOMATIC
    # Automatic picks the layout for the size of the multitrack and the bar reads whole without widening the window;
    # the follow chip still works with a click.
    qtbot.waitUntil(lambda: bar.bar_layout == bar._chosen_layout(), timeout=3000)
    assert bar.minimumWidth() <= bar.width()
    reveal(multitrack(window).follow_chip)
    click(multitrack(window).follow_chip)
    assert not multitrack(window).is_following()
