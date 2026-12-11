"""The spectrogram of one separated track from the piano notes bar, with real clicks: the selector beside Spectrogram,
the job it queues, the notice on the roll while it is computed or after it failed, the tiles of the track once ready,
going back to the mix with a right click and computing it again when the track's audio changes."""
from __future__ import annotations

import io
import json
import os

import numpy as np
import pytest
from mix_player_double import FakeMixPlayer
from mix_work import make_mix_work, write_tone
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QWidget

from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobQueue, JobStatus
from zapada.app.work import work_loader
from zapada.audio import analyze, analyze_track
from zapada.audio.track_spectrogram import track_spectrogram_dir
from zapada.errors import ErrorInfo
from zapada.progress import ProgressReporter
from zapada.works.modes import CHOSEN_BY_USER, MODE_BAND, ModeChoice
from zapada.works.stages import TRACK_ANALYSIS_STAGE
from zapada.works.work import WorkPaths

SECONDS = 2.0
LEFT = Qt.MouseButton.LeftButton


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


@pytest.fixture(autouse=True)
def english():
    install_language("en")
    yield
    install_language("en")


def make_band_work(root) -> WorkPaths:
    """A separated band work (vocals, bass and piano) with the spectrogram of its mix."""
    paths = make_mix_work(root, seconds=SECONDS, tones={"vocals": 220.0, "bass": 110.0, "piano": 440.0})
    write_tone(paths.audio_file, 220.0, SECONDS)
    document = json.loads(paths.work_file.read_text(encoding="utf-8"))
    document["mode"] = ModeChoice(MODE_BAND, CHOSEN_BY_USER).to_payload()
    paths.work_file.write_text(json.dumps(document), encoding="utf-8")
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
    paths = make_band_work(tmp_path / "obra")
    view.open_work(paths.root)
    qtbot.waitUntil(lambda: not view.sources_task.is_running, timeout=15000)
    qtbot.waitUntil(lambda: "piano" in view.multitrack.view.headers, timeout=15000)
    click(view.multitrack.view.headers["piano"].open_button)
    qtbot.waitUntil(lambda: view.stage.roll_toolbar.isVisible(), timeout=5000)
    yield view, queue, paths
    view.shutdown()


def click(widget: QWidget) -> None:
    QApplication.processEvents()
    assert widget.isVisible() and widget.isEnabled(), widget
    QTest.mouseClick(widget, LEFT, Qt.KeyboardModifier.NoModifier, widget.rect().center())


def right_click(widget: QWidget) -> None:
    """The context menu a right click opens (the reset to the default listens to it)."""
    center = widget.rect().center()
    QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, center,
                                                     widget.mapToGlobal(center)))


def choose_in_combo(qtbot, combo: QComboBox, value: str) -> None:
    """Opens the list with a click, moves with the arrows and chooses with Enter."""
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


def analysis_jobs(queue: JobQueue, track: str):
    return [job for job in queue.jobs if job.stage == TRACK_ANALYSIS_STAGE and job.arguments[-1] == track]


def run_job(queue: JobQueue, job, paths: WorkPaths) -> None:
    """What the queue would run (the step itself, in this process) and its end."""
    analyze_track.analyze_track(paths, job.arguments[-1], ProgressReporter(io.StringIO()))
    queue._finish(job, JobStatus.DONE, exit_code=0)


def test_a_track_spectrogram_is_computed_on_request_and_replaces_the_mix_when_ready(opened, qtbot):
    view, queue, paths = opened
    toolbar = view.stage.roll_toolbar
    combo = toolbar.spectrogram_track_combo
    notice = view.stage.spectrogram_notice
    assert combo.isHidden()
    click(toolbar.spectrogram_check)
    assert combo.isVisible()
    assert [combo.itemText(index) for index in range(combo.count())] == ["Mix", "Vocals", "Bass", "Piano"]
    assert combo.currentData() == ""
    assert queue.jobs == []

    choose_in_combo(qtbot, combo, "bass")
    [job] = analysis_jobs(queue, "bass")
    assert job.label == "Spectrogram of Bass"
    assert notice.isVisible()
    assert notice.text() == "Computing the spectrogram of Bass. Meanwhile it shows the mix."
    assert view.roll.spectrogram.directory == paths.analysis_dir

    run_job(queue, job, paths)
    qtbot.waitUntil(lambda: view.roll.spectrogram.directory == track_spectrogram_dir(paths, "bass"))
    assert view.falling.spectrogram is view.roll.spectrogram
    assert notice.isHidden()

    # Choosing it again reuses it: nothing new is queued.
    choose_in_combo(qtbot, combo, "")
    choose_in_combo(qtbot, combo, "bass")
    assert len(analysis_jobs(queue, "bass")) == 1
    assert view.roll.spectrogram.directory == track_spectrogram_dir(paths, "bass")

    # Hiding the spectrogram hides its selector; a right click on the selector goes back to the mix.
    click(toolbar.spectrogram_check)
    assert combo.isHidden()
    click(toolbar.spectrogram_check)
    right_click(combo)
    qtbot.waitUntil(lambda: combo.currentData() == "")
    assert view.roll.spectrogram.directory == paths.analysis_dir


def test_a_track_whose_audio_changed_is_computed_again(opened, qtbot):
    view, queue, paths = opened
    toolbar = view.stage.roll_toolbar
    click(toolbar.spectrogram_check)
    choose_in_combo(qtbot, toolbar.spectrogram_track_combo, "bass")
    run_job(queue, analysis_jobs(queue, "bass")[0], paths)
    qtbot.waitUntil(lambda: view.roll.spectrogram.directory == track_spectrogram_dir(paths, "bass"))

    # The separation is redone: the track and the manifest are written again.
    audio = paths.stems_dir / "bass.wav"
    write_tone(audio, 55.0, SECONDS + 1)
    later = audio.stat().st_mtime + 2
    for path in (audio, paths.stems_manifest_file):
        os.utime(path, (later, later))
    view._poll_files()
    qtbot.waitUntil(lambda: len(analysis_jobs(queue, "bass")) == 2)
    assert view.roll.spectrogram.directory == paths.analysis_dir
    assert view.stage.spectrogram_notice.text().startswith("Computing the spectrogram of Bass")


def test_a_failed_track_spectrogram_says_why_and_retries_when_chosen_again(opened, qtbot):
    view, queue, paths = opened
    toolbar = view.stage.roll_toolbar
    combo = toolbar.spectrogram_track_combo
    click(toolbar.spectrogram_check)
    choose_in_combo(qtbot, combo, "vocals")
    [job] = analysis_jobs(queue, "vocals")
    job.error = ErrorInfo("track-audio-missing", {"track": "vocals"})
    queue._finish(job, JobStatus.FAILED, exit_code=1)
    notice = view.stage.spectrogram_notice
    qtbot.waitUntil(lambda: notice.text().startswith("Could not compute the spectrogram of Vocals"))
    assert "This work has no audio for the track vocals" in notice.text()
    assert view.roll.spectrogram.directory == paths.analysis_dir

    choose_in_combo(qtbot, combo, "")
    assert notice.isHidden()
    choose_in_combo(qtbot, combo, "vocals")
    assert len(analysis_jobs(queue, "vocals")) == 2
    assert notice.text() == "Computing the spectrogram of Vocals. Meanwhile it shows the mix."


def test_a_cancelled_track_spectrogram_goes_back_to_the_mix(opened, qtbot):
    view, queue, _paths = opened
    toolbar = view.stage.roll_toolbar
    combo = toolbar.spectrogram_track_combo
    click(toolbar.spectrogram_check)
    choose_in_combo(qtbot, combo, "bass")
    queue.cancel(analysis_jobs(queue, "bass")[0])
    qtbot.waitUntil(lambda: combo.currentData() == "")
    assert view.stage.spectrogram_notice.isHidden()
    assert len(analysis_jobs(queue, "bass")) == 1
