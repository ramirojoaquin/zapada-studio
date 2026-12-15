"""The readable log of a long job kept on disk."""
from __future__ import annotations

from datetime import datetime

from zapada.app.tasks.job_log import KEPT_LOGS, PROGRESS_INTERVAL_SECONDS, JobLogFile
from zapada.errors import ErrorInfo


def make_log(tmp_path, clock, stage="install-engines"):
    return JobLogFile.create(tmp_path / "logs", stage, datetime(2026, 12, 12, 10, 30, 5), clock)


def test_the_file_is_named_by_stage_and_time_and_holds_the_run(tmp_path):
    log = make_log(tmp_path, lambda: 0.0)
    assert log.path.name == "install-engines-20261212-103005.log"
    log.started("Install", ["install-engines", "--variant", "cpu"])
    log.write("output line")
    log.event({"event": "start", "step": "download-engine"})
    log.event({"event": "subject", "step": "download-engine", "kind": "downloads", "items": ["torch-2.9-x.whl"]})
    log.finished("failed", 1, ErrorInfo("model-download", {}, "timeout"))
    text = log.path.read_text(encoding="utf-8")
    assert "install-engines --variant cpu" in text and "output line" in text
    assert "download-engine" in text and "failed (exit code 1)" in text and "model-download" in text


def test_progress_is_written_every_few_seconds_and_when_it_ends(tmp_path):
    now = [0.0]
    log = make_log(tmp_path, lambda: now[0])

    def progress(done):
        log.event({"event": "progress", "step": "s", "done": done, "total": 100, "unit": "bytes",
                   "rate": None, "remaining": None})

    for done in (1, 2, 3):
        progress(done)
        now[0] += 1
    now[0] += PROGRESS_INTERVAL_SECONDS
    progress(50)
    progress(100)
    assert len(log.path.read_text(encoding="utf-8").splitlines()) == 3


def test_only_the_newest_logs_of_the_stage_are_kept(tmp_path):
    folder = tmp_path / "logs"
    folder.mkdir()
    for index in range(KEPT_LOGS + 3):
        (folder / f"install-engines-2026010{index % 10}-0000{index:02d}.log").write_text("x")
    (folder / "other-20260101-000000.log").write_text("x")
    JobLogFile.create(folder, "install-engines", datetime(2026, 12, 12, 10, 30, 5), lambda: 0.0)
    assert len(list(folder.glob("install-engines-*.log"))) == KEPT_LOGS
    assert (folder / "other-20260101-000000.log").exists()


def test_a_folder_that_cannot_be_written_gives_no_log(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    assert JobLogFile.create(blocker / "logs", "install-engines", datetime.now(), lambda: 0.0) is None


def test_a_write_that_fails_is_given_up_without_raising(tmp_path):
    log = make_log(tmp_path, lambda: 0.0)
    log.path.unlink()
    log.path.mkdir()
    log.write("x")
    log.write("y")
    assert log._is_broken


def test_two_runs_of_a_stage_in_the_same_second_get_their_own_file(tmp_path):
    first, second, third = (make_log(tmp_path, lambda: 0.0, "separate-stems") for _ in range(3))
    assert [log.path.name for log in (first, second, third)] == [
        "separate-stems-20261212-103005.log", "separate-stems-20261212-103005-2.log",
        "separate-stems-20261212-103005-3.log"]


def test_any_step_gets_a_log(tmp_path):
    log = make_log(tmp_path, lambda: 0.0, "transcribe-lyrics")
    assert log is not None and log.path.is_file()
