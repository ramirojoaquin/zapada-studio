"""Work panel: "Complete what is missing" with real clicks. It is offered while something runnable is missing; with
everything done, or what was missing already queued, it is disabled and the tooltip says why."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from curated_work import write_stem_curation
from mix_work import mark_separation_done
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest

from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobQueue, JobStatus
from zapada.separation.stems import StemEntry, StemsManifest, write_manifest
from zapada.works import pipeline
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("english")

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
NOTES = [{"start": index * 0.25, "end": index * 0.25 + 0.2, "pitch": 50 + index, "velocity": 64, "hand": None}
         for index in range(6)]
# The score is not among them: it is made on demand.
MISSING_TOOLTIP = ("Runs in order: Spectrogram of the full mix, Find the beat, Work out the chords, Find verses and "
                   "choruses")


def make_piano_work(root: Path) -> Path:
    """An audio work with the transcription done: the analysis and the score are missing."""
    transcription = root / "Transcription"
    (transcription / "midi").mkdir(parents=True)
    (root / "Video").mkdir()
    document = {"title": "Work", "duration": 2.0, "kind": "audio", "proxy": "", "original": "Video/original.wav"}
    (transcription / "work.json").write_text(json.dumps(document), encoding="utf-8")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                    str(transcription / "audio.wav")], check=True)
    shutil.copy(transcription / "audio.wav", root / "Video" / "original.wav")
    write_manifest(WorkPaths(root).stems_manifest_file, StemsManifest(
        44100, [StemEntry("piano", "piano.flac", "m", -20.0)], split_sources=["vocals", "drums"]))
    write_stem_curation(WorkPaths(root), {"piano": -20.0})
    (transcription / "midi" / "piano-stem.notes.json").write_text(
        json.dumps({"version": 1, "source": "piano-stem", "notes": NOTES, "pedal": []}), encoding="utf-8")
    (transcription / "midi" / "piano-stem.mid").write_bytes(b"")
    mark_separation_done(WorkPaths(root))
    return root


@pytest.fixture
def opened(qtbot, tmp_path):
    """The work view with the work open, the Work panel in sight and a queue that starts no processes."""
    from zapada.app.work.work_view import WorkView

    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    queue = JobQueue()
    queue._schedule = lambda: None
    view = WorkView(queue, settings)
    qtbot.addWidget(view)
    view.resize(1280, 800)
    view.show()
    requests = []
    view.task_requested.connect(requests.append)
    root = make_piano_work(tmp_path / "work")
    view.open_work(root)
    qtbot.waitUntil(lambda: not view.sources_task.is_running, timeout=15000)
    view.sidebar.show_page("work")
    yield view, queue, requests, root
    view.shutdown()


@needs_ffmpeg
def test_complete_missing_steps_is_off_with_its_reason_when_nothing_is_missing(opened, qtbot):
    view, queue, requests, root = opened
    button = view.actions_panel.pipeline_button
    assert button.isVisible() and button.isEnabled()
    assert button.toolTip() == MISSING_TOOLTIP

    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert len(requests) == 1
    jobs = requests[0].enqueue()
    assert [job.stage for job in jobs] == ["analyze", "beats", "chords", "structure"]
    qtbot.waitUntil(lambda: not button.isEnabled(), timeout=2000)
    assert button.toolTip() == "Nothing else to run: the missing steps are already in the Jobs panel"

    paths = WorkPaths(root)
    for job in jobs:
        output = pipeline.stage_files(paths, job.stage)[0][0]
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text("{}", encoding="utf-8")
        job.status = JobStatus.DONE
        queue.job_finished.emit(job)
    assert not button.isEnabled()
    assert button.toolTip() == "Nothing is missing: every step of this work is done"
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert len(requests) == 1

    install_language("es")
    assert button.toolTip() == "No falta nada: todos los pasos de esta obra están hechos"


@needs_ffmpeg
def test_a_cancelled_missing_step_turns_complete_missing_steps_back_on(opened, qtbot):
    view, queue, requests, _root = opened
    button = view.actions_panel.pipeline_button
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    requests[0].enqueue()
    qtbot.waitUntil(lambda: not button.isEnabled(), timeout=2000)
    queue.cancel_all()
    assert button.isEnabled()
    assert button.toolTip() == MISSING_TOOLTIP


@needs_ffmpeg
def test_a_job_that_finishes_after_closing_the_work_does_not_touch_it(opened):
    view, queue, _requests, root = opened
    refreshes = []
    view._refresh_after_new_notes = lambda: refreshes.append(True)
    view.close_work()
    assert view.paths is None and view.work_document == {}
    assert view.markers is None and view.annotations is None
    assert view.markers_panel.document is None and view.annotations_panel.document is None

    job = queue.enqueue("Transcribe", ["transcribe-piano-stem", str(root)], root, "transcribe")
    job.status = JobStatus.DONE
    queue.job_finished.emit(job)
    assert refreshes == []


@needs_ffmpeg
def test_export_video_opens_without_an_audio_input(opened):
    view, _queue, _requests, _root = opened
    view.open_export_dialog()
    assert view.export_dialog is not None and view.export_dialog.isVisible()
    assert not view.export_dialog.layout_choice.button("overlay").isEnabled()
    assert view.export_dialog.layout_choice.current() == "viewers"
    view.export_dialog.reject()


def test_a_burst_of_queued_jobs_refreshes_complete_missing_steps_once(opened, qtbot, monkeypatch):
    view, _queue, requests, _root = opened
    QTest.mouseClick(view.actions_panel.pipeline_button, Qt.MouseButton.LeftButton)
    refreshes = []
    original = view.actions_panel.set_missing_steps
    monkeypatch.setattr(view.actions_panel, "set_missing_steps", lambda *args: refreshes.append(1) or original(*args))
    jobs = requests[0].enqueue()
    assert len(jobs) > 1
    qtbot.waitUntil(lambda: not view.actions_panel.pipeline_button.isEnabled(), timeout=2000)
    assert len(refreshes) == 1


def test_the_bar_lines_follow_the_detected_beats_when_the_beats_step_ends(opened):
    """The bar lines of the falling notes, the stage and the multitrack come from `analysis/beats.json` as soon as the
    beats step finishes, without reopening the work."""
    from zapada.app.tasks.jobs import Job
    from zapada.score.beat_map import write_beats_file

    view, _queue, _requests, root = opened
    assert view.falling._measure_times.size == 0
    beats = [0.1 + 0.25 * index for index in range(8)]
    write_beats_file(WorkPaths(root).beats_file, beats, beats[::4])
    view.refresh_click_grid_after_job(Job(1, "beats", [], work_root=root, stage=pipeline.BEATS_STAGE,
                                          status=JobStatus.DONE))
    assert list(view.falling._measure_times) == pytest.approx([0.1, 1.1])
    assert list(view.multitrack._measure_times) == pytest.approx([0.1, 1.1])
