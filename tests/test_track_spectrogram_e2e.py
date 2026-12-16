"""The spectrogram of a separated track from the piano notes bar, with real clicks: the selector beside Spectrogram
switching between the tracks the pipeline already computed, the batch it asks for in a work that lacks them, the notice
on the roll while it is computed or after it failed, going back to the mix with a right click, computing it again when
the track's audio changes and what a recuration does (missing ones for new tracks, none for discarded ones)."""
from __future__ import annotations

import io
import json
import os
from dataclasses import replace

import numpy as np
import pytest
from mix_player_double import FakeMixPlayer
from mix_work import make_mix_work, mark_separation_done, write_tone
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QWidget
from ui_clicks import click, reveal

from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobQueue, JobStatus
from zapada.audio import analyze, analyze_tracks
from zapada.audio.track_spectrogram import track_spectrogram_dir
from zapada.errors import ErrorInfo
from zapada.formats import CURATION_VERSION
from zapada.progress import ProgressReporter
from zapada.separation.stems import StemEntry, read_manifest, write_manifest
from zapada.works.stages import TRACKS_ANALYSIS_STAGE
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool", "english")

SECONDS = 2.0
LEFT = Qt.MouseButton.LeftButton


def make_band_work(root) -> WorkPaths:
    """A separated band work (vocals, bass and piano) with the spectrogram of its mix."""
    paths = make_mix_work(root, seconds=SECONDS, tones={"vocals": 220.0, "bass": 110.0, "piano": 440.0})
    mark_separation_done(paths)
    paths.curation_file.write_text(json.dumps({"version": CURATION_VERSION, "heads": [], "units": [], "questions": [],
                                               "discarded": [], "folds": [], "user_decisions": []}), encoding="utf-8")
    manifest = read_manifest(paths.stems_manifest_file)
    manifest.split_sources.extend(["vocals", "drums"])
    write_manifest(paths.stems_manifest_file, manifest)
    write_tone(paths.audio_file, 220.0, SECONDS)
    analyze.write_tiles(np.zeros((264, int(SECONDS * analyze.PIXELS_PER_SECOND)), dtype=np.uint8),
                        paths.analysis_dir, SECONDS)
    return paths


@pytest.fixture
def opened(qtbot, tmp_path):
    """The work view with the band work open in the piano lane, as a person reaches the piano notes (a band work
    opens in the multitrack), and a queue that starts no processes."""
    from zapada.app.work.work_view import WorkView

    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    queue = JobQueue()
    queue._schedule = lambda: None
    view = WorkView(queue, settings, mix_player_factory=lambda parent: FakeMixPlayer(parent))
    qtbot.addWidget(view)
    view.resize(1400, 900)
    view.show()
    paths = make_band_work(tmp_path / "work")
    view.open_work(paths.root)
    qtbot.waitUntil(lambda: not view.sources_task.is_running, timeout=15000)
    qtbot.waitUntil(lambda: "piano" in view.multitrack.view.headers, timeout=15000)
    click(view.multitrack.view.headers["piano"].open_button)
    qtbot.waitUntil(lambda: view.stage.panes["piano"].bar.isVisible(), timeout=5000)
    yield view, queue, paths
    view.shutdown()


def right_click(widget: QWidget) -> None:
    """The context menu a right click opens (the reset to the default listens to it)."""
    center = widget.rect().center()
    QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, center,
                                                     widget.mapToGlobal(center)))


def choose_in_combo(qtbot, combo: QComboBox, value: str) -> None:
    """Opens the list with a click (first the panel of the bar that holds it, if it is folded), moves with the arrows
    and chooses with Enter."""
    reveal(combo)
    click(combo)
    popup = combo.view()
    qtbot.waitUntil(popup.isVisible)
    target = combo.findData(value)
    key = Qt.Key.Key_Down if target > combo.currentIndex() else Qt.Key.Key_Up
    for _ in range(combo.count()):
        if popup.currentIndex().row() == target:
            break
        QTest.keyClick(popup, key)
    QTest.keyClick(popup, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: combo.currentData() == value)


def click_spectrogram(toolbar) -> None:
    """Spectrogram, in the piano bar or in the panel of its folded zone."""
    reveal(toolbar.spectrogram_check)
    click(toolbar.spectrogram_check)


def analysis_jobs(queue: JobQueue):
    return [job for job in queue.jobs if job.stage == TRACKS_ANALYSIS_STAGE]


def run_batch(paths: WorkPaths) -> None:
    """What the queue would run: the step itself, in this process, with its pool."""
    analyze_tracks.analyze_tracks(paths, ProgressReporter(io.StringIO()), workers=2)


def finish_batch(queue: JobQueue, job, paths: WorkPaths) -> None:
    run_batch(paths)
    queue._finish(job, JobStatus.DONE, exit_code=0)


def test_the_tracks_the_pipeline_computed_are_shown_as_they_are_chosen(opened, qtbot):
    view, queue, paths = opened
    run_batch(paths)
    toolbar = view.stage.roll_controls
    combo = toolbar.spectrogram_track_combo
    assert combo.isHidden()
    click_spectrogram(toolbar)
    assert combo.isVisible()
    assert [combo.itemText(index) for index in range(combo.count())] == ["Mix", "Vocals", "Bass", "Piano"]
    assert combo.currentData() == ""
    assert view.roll.spectrogram.directory == paths.analysis_dir

    for track in ("bass", "vocals", "piano"):
        choose_in_combo(qtbot, combo, track)
        qtbot.waitUntil(lambda track=track: view.roll.spectrogram.directory == track_spectrogram_dir(paths, track))
        assert view.falling.spectrogram is view.roll.spectrogram
        assert view.stage.spectrogram_notice.isHidden()
    assert queue.jobs == []

    # Hiding the spectrogram hides its selector; a right click on the selector goes back to the mix.
    click_spectrogram(toolbar)
    assert combo.isHidden()
    click_spectrogram(toolbar)
    right_click(combo)
    qtbot.waitUntil(lambda: combo.currentData() == "")
    assert view.roll.spectrogram.directory == paths.analysis_dir


def test_a_work_without_them_asks_for_the_batch_once_and_shows_the_track_when_it_is_ready(opened, qtbot):
    view, queue, paths = opened
    toolbar = view.stage.roll_controls
    combo = toolbar.spectrogram_track_combo
    notice = view.stage.spectrogram_notice
    click_spectrogram(toolbar)
    assert queue.jobs == []

    choose_in_combo(qtbot, combo, "bass")
    [job] = analysis_jobs(queue)
    assert job.label == "Spectrogram of the separated tracks"
    assert notice.isVisible()
    assert notice.text() == "Computing the spectrogram of Bass. Meanwhile it shows the mix."
    assert view.roll.spectrogram.directory == paths.analysis_dir

    choose_in_combo(qtbot, combo, "vocals")
    assert len(analysis_jobs(queue)) == 1
    assert notice.text() == "Computing the spectrogram of Vocals. Meanwhile it shows the mix."

    finish_batch(queue, job, paths)
    qtbot.waitUntil(lambda: view.roll.spectrogram.directory == track_spectrogram_dir(paths, "vocals"))
    assert notice.isHidden()
    choose_in_combo(qtbot, combo, "bass")
    qtbot.waitUntil(lambda: view.roll.spectrogram.directory == track_spectrogram_dir(paths, "bass"))
    assert len(analysis_jobs(queue)) == 1


def test_a_track_whose_audio_changed_is_computed_again(opened, qtbot):
    view, queue, paths = opened
    run_batch(paths)
    toolbar = view.stage.roll_controls
    click_spectrogram(toolbar)
    choose_in_combo(qtbot, toolbar.spectrogram_track_combo, "bass")
    qtbot.waitUntil(lambda: view.roll.spectrogram.directory == track_spectrogram_dir(paths, "bass"))

    # The separation is redone: the track and the manifest are written again.
    audio = paths.stems_dir / "bass.wav"
    write_tone(audio, 55.0, SECONDS + 1)
    later = audio.stat().st_mtime + 2
    for path in (audio, paths.stems_manifest_file):
        os.utime(path, (later, later))
    view._poll_files()
    qtbot.waitUntil(lambda: len(analysis_jobs(queue)) == 1)
    assert view.roll.spectrogram.directory == paths.analysis_dir
    assert view.stage.spectrogram_notice.text().startswith("Computing the spectrogram of Bass")


def test_a_failed_batch_says_why_and_retries_when_a_track_is_chosen_again(opened, qtbot):
    view, queue, paths = opened
    toolbar = view.stage.roll_controls
    combo = toolbar.spectrogram_track_combo
    click_spectrogram(toolbar)
    choose_in_combo(qtbot, combo, "vocals")
    [job] = analysis_jobs(queue)
    job.error = ErrorInfo("track-spectrogram-failed", {"tracks": "vocals"})
    queue._finish(job, JobStatus.FAILED, exit_code=1)
    notice = view.stage.spectrogram_notice
    qtbot.waitUntil(lambda: notice.text().startswith("Could not compute the spectrogram of Vocals"))
    assert "Could not compute the spectrogram of vocals" in notice.text()
    assert view.roll.spectrogram.directory == paths.analysis_dir

    choose_in_combo(qtbot, combo, "")
    assert notice.isHidden()
    choose_in_combo(qtbot, combo, "vocals")
    assert len(analysis_jobs(queue)) == 2
    assert notice.text() == "Computing the spectrogram of Vocals. Meanwhile it shows the mix."


def test_a_cancelled_batch_goes_back_to_the_mix(opened, qtbot):
    view, queue, _paths = opened
    toolbar = view.stage.roll_controls
    combo = toolbar.spectrogram_track_combo
    click_spectrogram(toolbar)
    choose_in_combo(qtbot, combo, "bass")
    queue.cancel(analysis_jobs(queue)[0])
    qtbot.waitUntil(lambda: combo.currentData() == "")
    assert view.stage.spectrogram_notice.isHidden()
    assert len(analysis_jobs(queue)) == 1


def test_a_recuration_asks_for_the_new_tracks_and_drops_the_discarded_ones(opened, qtbot):
    view, queue, paths = opened
    run_batch(paths)
    (paths.stems_dir / "piano.wav").unlink()
    paths.stems_manifest_file.write_text(
        paths.stems_manifest_file.read_text(encoding="utf-8").replace('"piano"', '"piano-discarded"'), encoding="utf-8")
    view._on_curation_changed()
    qtbot.waitUntil(lambda: not track_spectrogram_dir(paths, "piano").exists())
    assert track_spectrogram_dir(paths, "bass").is_dir()
    assert analysis_jobs(queue) == []

    write_tone(paths.stems_dir / "guitar.wav", 330.0, SECONDS)
    manifest = read_manifest(paths.stems_manifest_file)
    write_manifest(paths.stems_manifest_file, replace(
        manifest, stems=[*manifest.stems, StemEntry("guitar", "guitar.wav", "test", -20.0)]))
    view._on_curation_changed()
    [job] = analysis_jobs(queue)
    finish_batch(queue, job, paths)
    assert track_spectrogram_dir(paths, "guitar").is_dir()
    view._on_curation_changed()
    assert len(analysis_jobs(queue)) == 1
