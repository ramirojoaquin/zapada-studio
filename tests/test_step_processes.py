"""The CLI steps the app launches end with it, even when the app dies abruptly, and take with them every process they
started; the last resort of a cancel kills the step's whole tree."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest
from job_queue_double import IdleProcess, enqueue_stage, idle_queue, job_process
from PySide6.QtCore import QProcess

from zapada.app.tasks.jobs import kill_step_tree
from zapada.runtime import engines, processes

SLEEPER = [sys.executable, "-c", "import time; time.sleep(600)"]
# A step like the real ones: it watches the app through the environment, starts an engine in its own session (as
# engines.run_invocation does) and a helper in its own group, and ignores SIGTERM like a stuck step.
STEP_CODE = """
import json, os, signal, subprocess, sys, time
from zapada.runtime import processes
processes.exit_with_parent_from_environment()
signal.signal(signal.SIGTERM, signal.SIG_IGN)
sleeper = [sys.executable, "-c", "import time; time.sleep(600)"]
engine = subprocess.Popen(sleeper, start_new_session=True)
helper = subprocess.Popen(sleeper)
with open(sys.argv[1] + ".tmp", "w") as report:
    json.dump({"step": os.getpid(), "grandchildren": [engine.pid, helper.pid],
               "is_variable_passed_on": processes.PARENT_PID_ENV in os.environ}, report)
os.replace(sys.argv[1] + ".tmp", sys.argv[1])
time.sleep(600)
"""
APP_CODE = """
import os, subprocess, sys, time
from zapada.runtime import processes
environment = {**os.environ, processes.PARENT_PID_ENV: str(os.getpid())}
subprocess.Popen([sys.executable, "-c", sys.argv[1], sys.argv[2]], env=environment)
time.sleep(600)
"""


def is_gone(pid: int) -> bool:
    """An ended process counts as gone even if its parent has not reaped it yet (zombie state) or is reaping it right
    now (dead state, the instant between zombie and leaving the process table)."""
    try:
        return psutil.Process(pid).status() in (psutil.STATUS_ZOMBIE, psutil.STATUS_DEAD)
    except psutil.NoSuchProcess:
        return True


def wait_for_report(report: Path) -> dict:
    deadline = time.monotonic() + 30
    while not report.is_file():
        assert time.monotonic() < deadline, "the fake step did not start in time"
        time.sleep(0.05)
    return json.loads(report.read_text())


def environment_with_source() -> dict[str, str]:
    return {**os.environ, "PYTHONPATH": str(engines.SOURCE_DIR)}


@pytest.mark.skipif(sys.platform == "win32", reason="Windows ties the steps to the app with a Job Object")
def test_when_the_app_dies_abruptly_the_step_and_its_grandchildren_die(tmp_path):
    report = tmp_path / "step.json"
    app = subprocess.Popen([sys.executable, "-c", APP_CODE, STEP_CODE, str(report)], env=environment_with_source())
    pids = []
    try:
        started = wait_for_report(report)
        pids = [started["step"], *started["grandchildren"]]
        assert not started["is_variable_passed_on"]
        os.kill(app.pid, signal.SIGKILL)
        app.wait(timeout=10)
        deadline = time.monotonic() + 5 * processes.PARENT_WATCH_SECONDS
        while not all(is_gone(pid) for pid in pids) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert [pid for pid in pids if not is_gone(pid)] == []
    finally:
        for pid in pids:
            if not is_gone(pid):
                os.kill(pid, signal.SIGKILL)
        if app.poll() is None:
            app.kill()


@pytest.mark.skipif(sys.platform == "win32", reason="a step cannot ignore a cancel the same way on Windows")
def test_the_last_resort_of_a_cancel_kills_the_step_and_everything_it_started(qtbot, tmp_path):
    report = tmp_path / "step.json"
    step = QProcess()
    environment = environment_with_source()
    step.setEnvironment([f"{name}={value}" for name, value in environment.items()])
    step.start(sys.executable, ["-c", STEP_CODE, str(report)])
    assert step.waitForStarted(10_000)
    started = wait_for_report(report)
    step.terminate()
    assert not step.waitForFinished(300), "the fake step must ignore SIGTERM"
    kill_step_tree(step)
    assert step.waitForFinished(10_000)
    deadline = time.monotonic() + 5
    while not all(is_gone(pid) for pid in started["grandchildren"]) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert [pid for pid in started["grandchildren"] if not is_gone(pid)] == []


# A step started through a launcher, as the python.exe of a virtual environment on Windows starts the real
# interpreter: the app is its grandparent. It must keep working while the app lives.
LAUNCHED_STEP_CODE = """
import sys, time
from zapada.runtime import processes
processes.exit_with_parent_from_environment()
time.sleep(3 * processes.PARENT_WATCH_SECONDS)
print("still working", flush=True)
"""
LAUNCHER_CODE = """
import subprocess, sys
sys.exit(subprocess.run([sys.executable, "-c", sys.argv[1]]).returncode)
"""


def test_a_step_whose_app_is_its_grandparent_keeps_working_while_the_app_lives():
    environment = {**environment_with_source(), processes.PARENT_PID_ENV: str(os.getpid())}
    result = subprocess.run([sys.executable, "-c", LAUNCHER_CODE, LAUNCHED_STEP_CODE], env=environment,
                            capture_output=True, text=True, timeout=60, check=False)
    assert (result.returncode, result.stdout.strip()) == (0, "still working"), result.stderr


def test_a_step_whose_app_is_already_gone_ends_at_once():
    finished = subprocess.Popen([sys.executable, "-c", "pass"])
    finished.wait(timeout=10)
    environment = {**environment_with_source(), processes.PARENT_PID_ENV: str(finished.pid)}
    started = time.monotonic()
    result = subprocess.run([sys.executable, "-c", LAUNCHED_STEP_CODE], env=environment, capture_output=True,
                            text=True, timeout=60, check=False)
    assert result.stdout == "" and time.monotonic() - started < 3 * processes.PARENT_WATCH_SECONDS


def test_killing_a_tree_that_already_ended_does_nothing():
    finished = subprocess.Popen([sys.executable, "-c", "pass"])
    finished.wait(timeout=10)
    assert processes.kill_process_tree(finished.pid) == []
    assert processes.kill_descendants(finished.pid) == []


def test_the_queue_tells_each_step_which_process_is_the_app(qtbot, tmp_path):
    queue = idle_queue()
    job = enqueue_stage(queue, tmp_path, "analyze")
    environment = job_process(queue, job).processEnvironment()
    assert environment.value(processes.PARENT_PID_ENV) == str(os.getpid())


def test_a_step_without_the_variable_watches_nothing(monkeypatch):
    started = []
    monkeypatch.delenv(processes.PARENT_PID_ENV, raising=False)
    monkeypatch.setattr(processes, "exit_with_parent", started.append)
    processes.exit_with_parent_from_environment()
    monkeypatch.setenv(processes.PARENT_PID_ENV, "4321")
    processes.exit_with_parent_from_environment()
    assert started == [4321]
    assert processes.PARENT_PID_ENV not in os.environ


def test_only_windows_needs_a_job_object():
    assert processes.kill_children_with_app() == (sys.platform == "win32")


def test_the_fallback_of_an_idle_double_still_ends_it(qtbot, tmp_path):
    process = IdleProcess()
    finished = []
    process.finished.connect(lambda *_: finished.append(True))
    kill_step_tree(process)
    assert finished == [True]
