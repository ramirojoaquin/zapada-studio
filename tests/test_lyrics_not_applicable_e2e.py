"""An instrumental work queued with its lyrics: separate-vocals leaves the lead vocals silent while the lyrics job is
already queued. The real lyrics engine decision skips every step, the progress dialog ends as ready (never "Something
failed") and the Work panel shows the lyrics as not applicable, with the run button disabled."""
import io
import json

import pytest
from job_queue_double import end_job, idle_queue, job_process
from PySide6.QtCore import QSettings, Qt
from test_engine_devices import load_engine_module

from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus, StepStatus
from zapada.app.tasks.pipeline_runner import PipelineRunner
from zapada.app.tasks.pipeline_view import PipelineView
from zapada.app.tasks.task_progress import TaskProgressDialog
from zapada.app.tasks.task_session import TaskSession
from zapada.progress import ProgressReporter
from zapada.separation.stems import StemEntry, StemsManifest, write_manifest
from zapada.works.modes import CHOSEN_BY_USER, MODE_BAND, ModeChoice
from zapada.works.stages import LYRICS_STAGE, SEPARATE_VOCALS_STAGE
from zapada.works.work import WorkPaths, load_work

SW_STEMS = [StemEntry("vocals", "vocals.flac", "BS-Roformer-SW.ckpt", -36.0),
            StemEntry("other", "other.flac", "BS-Roformer-SW.ckpt", -20.0)]


@pytest.fixture
def instrumental_work(tmp_path):
    paths = WorkPaths(tmp_path / "work")
    paths.work_file.parent.mkdir(parents=True)
    paths.work_file.write_text(json.dumps({"title": "Sample song", "mode": ModeChoice(MODE_BAND, CHOSEN_BY_USER)
                                           .to_payload()}), encoding="utf-8")
    paths.audio_file.write_bytes(b"audio")
    paths.stems_dir.mkdir()
    write_manifest(paths.stems_manifest_file, StemsManifest(44100, list(SW_STEMS)))
    return paths


@pytest.fixture
def lyrics_engine(monkeypatch):
    return load_engine_module(monkeypatch, "lyrics/transcribe_lyrics.py", "lyrics_e2e_under_test")


def split_the_vocals_into_silent_lead_vocals(paths: WorkPaths) -> None:
    """What separate-vocals leaves in an instrumental work: lead vocals far below the silence threshold."""
    stems = [*SW_STEMS, StemEntry("lead_vocals", "lead_vocals.flac", "karaoke.ckpt", -53.0),
             StemEntry("backing_vocals", "backing_vocals.flac", "karaoke.ckpt", -36.5)]
    write_manifest(paths.stems_manifest_file, StemsManifest(44100, stems, split_sources=["vocals"]))


def lyrics_engine_output(lyrics_engine, paths: WorkPaths) -> str:
    stream = io.StringIO()
    reporter = ProgressReporter(stream)
    reporter.plan(lyrics_engine.LYRICS_PLAN)
    assert lyrics_engine.skip_if_not_applicable(*load_work(paths.root), reporter)
    return stream.getvalue()


def test_silent_lead_vocals_leave_the_lyrics_not_applicable_and_the_dialog_ready(qtbot, tmp_path, instrumental_work,
                                                                                 lyrics_engine):
    paths = instrumental_work
    queue = idle_queue()
    runner = PipelineRunner(queue, AppSettings(QSettings(str(tmp_path / "settings.ini"),
                                                         QSettings.Format.IniFormat)))
    group = runner.run_full_pipeline(paths.root, [SEPARATE_VOCALS_STAGE, LYRICS_STAGE], "Sample song")
    vocals_job, lyrics_job = group.jobs
    dialog = TaskProgressDialog(TaskSession(queue, runner, "Separating instruments", "Sample song", paths.root,
                                            group.jobs))
    qtbot.addWidget(dialog)
    dialog.show()

    split_the_vocals_into_silent_lead_vocals(paths)
    end_job(queue, vocals_job)
    qtbot.waitUntil(lambda: lyrics_job.status == JobStatus.RUNNING)
    job_process(queue, lyrics_job).print_text(lyrics_engine_output(lyrics_engine, paths))
    end_job(queue, lyrics_job)

    assert lyrics_job.status == JobStatus.DONE
    assert dialog.step_rows[-1].row.status == StepStatus.SKIPPED
    assert dialog.status_label.text() == "Ready."
    assert not dialog.retry_button.isVisible()
    qtbot.mouseClick(dialog.close_button, Qt.MouseButton.LeftButton)
    assert not dialog.isVisible()

    view = PipelineView(queue, runner, queue.clock)
    qtbot.addWidget(view)
    view.set_work(paths.root, "Sample song")
    view.show()
    lyrics_row = view.rows[LYRICS_STAGE]
    assert lyrics_row.status.text() == "The lead vocals are silent"
    assert not lyrics_row.action.isEnabled()
    qtbot.mouseClick(lyrics_row.action, Qt.MouseButton.LeftButton)
    assert queue.active_job(paths.root, LYRICS_STAGE) is None
