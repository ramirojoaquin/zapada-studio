"""A step keeps the system's temporary folder when it has room and gets its own on disk when it does not; the folder
is removed when the step ends and the leftovers of a dead app are swept."""
from __future__ import annotations

import errno
import os
import subprocess
import sys
from pathlib import Path

import pytest
from job_queue_double import IdleProcess, end_job, enqueue_stage, idle_queue, job_process

from zapada.progress import PREFIX
from zapada.runtime import locations, step_temp

SHORTAGE = "the system temp is full"
DISK_FULL_LINE = PREFIX + '{"event": "error", "error": {"code": "disk-full", "params": {}, "detail": ""}}\n'


@pytest.fixture(autouse=True)
def app_temp(monkeypatch, tmp_path) -> Path:
    monkeypatch.setenv("ZAPADA_TEMP_DIR", str(tmp_path / "cache" / "tmp"))
    return tmp_path / "cache" / "tmp"


def start(queue, tmp_path):
    job = enqueue_stage(queue, tmp_path / "work", "separate-stems")
    process: IdleProcess = job_process(queue, job)
    return job, process, process.processEnvironment()


def test_the_default_location_is_inside_the_cache(monkeypatch, tmp_path):
    monkeypatch.delenv("ZAPADA_TEMP_DIR")
    monkeypatch.setenv("ZAPADA_CACHE_DIR", str(tmp_path / "cache"))
    assert locations.temp_dir() == tmp_path / "cache" / "tmp"
    assert locations.environment_for_engines()["ZAPADA_TEMP_DIR"] == str(tmp_path / "cache" / "tmp")


def test_a_healthy_system_temp_changes_nothing(monkeypatch, tmp_path, app_temp):
    monkeypatch.setattr(step_temp, "shortage", lambda needed, folder=None: "")
    monkeypatch.delenv("TMPDIR", raising=False)
    queue = idle_queue()
    job, _, environment = start(queue, tmp_path)
    assert not environment.contains("TMPDIR") and job.temp_folder is None and not app_temp.exists()


def test_a_full_system_temp_gives_the_child_its_own_folder_removed_when_it_ends(monkeypatch, tmp_path, app_temp):
    monkeypatch.setattr(step_temp, "shortage", lambda needed, folder=None: SHORTAGE)
    queue = idle_queue()
    job, _, environment = start(queue, tmp_path)
    folder = Path(environment.value("TMPDIR"))
    assert folder.is_dir() and folder.parent == app_temp
    assert environment.value("TEMP") == environment.value("TMP") == str(folder)
    (folder / "partial.wav").write_bytes(b"x" * 10)
    end_job(queue, job)
    assert not folder.exists() and job.temp_folder is None


@pytest.mark.parametrize("exit_code", [1, 15])
def test_the_folder_is_removed_after_a_failure_and_after_a_cancel(monkeypatch, tmp_path, exit_code):
    monkeypatch.setattr(step_temp, "shortage", lambda needed, folder=None: SHORTAGE)
    queue = idle_queue()
    job, _, environment = start(queue, tmp_path)
    folder = Path(environment.value("TMPDIR"))
    if exit_code == 15:
        queue.cancel(job)
    else:
        end_job(queue, job, exit_code=exit_code)
    assert not folder.exists()


def test_a_process_started_with_the_step_environment_writes_its_temporary_files_there(tmp_path):
    folder = step_temp.create_step_folder()
    code = "import tempfile; print(tempfile.gettempdir())"
    output = subprocess.run([sys.executable, "-c", code], env={**os.environ, **step_temp.step_environment(folder)},
                            capture_output=True, text=True, check=True).stdout.strip()
    assert output == str(folder)


def test_a_step_that_fails_with_disk_full_on_the_system_temp_runs_once_more_on_the_app_temp(monkeypatch, tmp_path):
    monkeypatch.setattr(step_temp, "shortage", lambda needed, folder=None: "")
    queue = idle_queue()
    job, process, _ = start(queue, tmp_path)
    assert job.temp_folder is None
    process.print_text(DISK_FULL_LINE)
    end_job(queue, job, exit_code=1)
    retry = job_process(queue, job)
    folder = Path(retry.processEnvironment().value("TMPDIR"))
    assert folder.is_dir() and job.status.value == "running"
    retry.print_text(DISK_FULL_LINE)
    end_job(queue, job, exit_code=1)
    assert job.status.value == "failed" and job.error.code == "disk-full" and not folder.exists()


def test_a_step_that_already_ran_on_its_own_folder_is_not_retried(monkeypatch, tmp_path):
    monkeypatch.setattr(step_temp, "shortage", lambda needed, folder=None: SHORTAGE)
    queue = idle_queue()
    job, process, _ = start(queue, tmp_path)
    process.print_text(DISK_FULL_LINE)
    end_job(queue, job, exit_code=1)
    assert job.status.value == "failed"


def test_the_decision_reads_the_free_space_and_the_quota(monkeypatch, tmp_path):
    class Usage:
        free = 10 * 1024**3

    monkeypatch.setattr(step_temp.shutil, "disk_usage", lambda folder: Usage)
    assert step_temp.shortage(step_temp.needed_bytes(None), tmp_path) == ""
    assert "MB free" in step_temp.shortage(20 * 1024**3, tmp_path)
    monkeypatch.setattr(step_temp, "probe_writing", lambda folder: OSError(errno.EDQUOT, "Disk quota exceeded"))
    assert "refused a write" in step_temp.shortage(step_temp.needed_bytes(None), tmp_path)


def test_the_needed_space_is_a_multiple_of_the_audio_with_a_floor(tmp_path):
    assert step_temp.needed_bytes(tmp_path) == step_temp.MINIMUM_FREE_BYTES
    with (tmp_path / "audio.wav").open("wb") as audio:
        audio.truncate(step_temp.MINIMUM_FREE_BYTES)
    assert step_temp.needed_bytes(tmp_path) == 4 * step_temp.MINIMUM_FREE_BYTES


def test_the_sweep_removes_old_folders_of_dead_apps_only_and_leaves_other_cache_folders(tmp_path, app_temp):
    app_temp.mkdir(parents=True)
    now = 1_000_000.0
    old, recent, alive = (app_temp / name for name in ("step-99999999-a", "step-99999998-b", f"step-{os.getpid()}-c"))
    sibling_cache = app_temp.parent / "proxies"
    other_in_temp = app_temp / "not-a-step"
    for folder in (old, recent, alive, sibling_cache, other_in_temp):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "file").write_bytes(b"x")
    for folder in (old, alive, sibling_cache, other_in_temp):
        os.utime(folder, (now - 10 * 3600, now - 10 * 3600))
    os.utime(recent, (now - 60, now - 60))
    step_temp.remove_stale(now=now)
    assert not old.exists()
    assert recent.is_dir() and alive.is_dir() and sibling_cache.is_dir() and other_in_temp.is_dir()
