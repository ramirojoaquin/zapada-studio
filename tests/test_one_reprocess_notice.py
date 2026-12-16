"""A work with files of an older format opens with one notice, the Reprocess one: the readers that meet those files log
it and leave the person to that notice, which counts the steps that wrote them."""
from __future__ import annotations

import json
import shutil

import pytest
from job_queue_double import IdleProcess
from PySide6.QtCore import QSettings
from test_work_actions_e2e import make_piano_work

from zapada.app.main_window import MainWindow
from zapada.app.settings import AppSettings
from zapada.app.ui.toasts import Toast
from zapada.works import pipeline
from zapada.works.media import MediaKind
from zapada.works.pipeline import OUTDATED_FORMAT, StageStatus
from zapada.works.step_versions import plan_reprocess_sections
from zapada.works.work import WorkPaths

pytestmark = [pytest.mark.usefixtures("english"),
              pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")]

OLDER_FORMAT = 0


def write_outdated(path, document: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**document, "version": OLDER_FORMAT}), encoding="utf-8")


def outdated_files(paths: WorkPaths) -> dict[str, tuple]:
    """Each file a reader of the work view opens, of an older format, with the step that writes it."""
    return {
        "percussion": (paths.percussion_tracks_file, {"tracks": []}, "separate-drums"),
        "tracks": (paths.tracks_manifest_file, {"tracks": {}}, "transcribe-tracks"),
        "chords": (paths.chords_file, {"general": [], "expanded": []}, "chords"),
        "structure": (paths.structure_file, {"sections": []}, "structure"),
    }


@pytest.fixture
def window(qtbot, tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "window.ini"), QSettings.Format.IniFormat))
    window = MainWindow(settings)
    qtbot.addWidget(window)
    window.queue.create_process = IdleProcess
    window.resize(1400, 900)
    window.show()
    yield window
    window.queue.cancel_all()


def open_and_list_notices(window, qtbot, root) -> list[Toast]:
    window.open_work(root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    qtbot.wait(300)
    return window.toasts.toasts()


@pytest.mark.parametrize("name", ["percussion", "tracks", "chords", "structure"])
def test_a_file_of_an_older_format_posts_only_the_reprocess_notice(window, qtbot, tmp_path, name):
    root = make_piano_work(tmp_path / "work")
    path, document, _stage = outdated_files(WorkPaths(root))[name]
    write_outdated(path, document)
    notices = open_and_list_notices(window, qtbot, root)
    assert [[button.text() for button in notice.action_buttons] for notice in notices] == [["Reprocess"]]


def test_every_file_of_an_older_format_together_post_one_notice(window, qtbot, tmp_path):
    root = make_piano_work(tmp_path / "work")
    for path, document, _stage in outdated_files(WorkPaths(root)).values():
        write_outdated(path, document)
    notices = open_and_list_notices(window, qtbot, root)
    assert [[button.text() for button in notice.action_buttons] for notice in notices] == [["Reprocess"]]


def test_the_notice_counts_the_steps_that_wrote_the_files(tmp_path):
    root = make_piano_work(tmp_path / "work")
    paths = WorkPaths(root)
    files = outdated_files(paths)
    for path, document, _stage in files.values():
        write_outdated(path, document)
    required = set(plan_reprocess_sections(paths, MediaKind.AUDIO, set()).required)
    for name, (_path, _document, stage) in files.items():
        assert stage in required, name
    for stage in ("chords", "structure"):
        state = pipeline.derive_stage_state(paths, stage, MediaKind.AUDIO)
        assert (state.status, state.outdated_reason) == (StageStatus.OUTDATED, OUTDATED_FORMAT)
