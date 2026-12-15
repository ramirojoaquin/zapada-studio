"""Cancelling a step ends it and every process it started within a second: a real POSIX test with an engine and a
helper under the step, and the Windows branch with mocks (the real one runs in the installer self-test of the
release workflow)."""
from __future__ import annotations

import io
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest
from job_queue_double import enqueue_stage, idle_queue, job_process

from zapada import errors
from zapada.app import self_test
from zapada.app.tasks import jobs as jobs_module
from zapada.runtime import engines, processes


def is_gone(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() in (psutil.STATUS_ZOMBIE, psutil.STATUS_DEAD)
    except psutil.NoSuchProcess:
        return True


@pytest.mark.skipif(sys.platform == "win32", reason="the Windows branch is checked by the installer self-test")
def test_cancelling_a_step_ends_it_and_what_it_started_within_a_second(tmp_path):
    report = tmp_path / "pids.json"
    step = self_test.start_cancel_step(report)
    try:
        deadline = time.monotonic() + 30
        while not report.is_file():
            assert time.monotonic() < deadline and step.poll() is None, "the dummy step did not start"
            time.sleep(0.02)
        engine_pid, helper_pid = json.loads(report.read_text(encoding="utf-8"))
        started = time.monotonic()
        assert processes.stop_tree(step.pid) is True
        step.wait(timeout=1)
        elapsed = time.monotonic() - started
        assert elapsed < 1.0
        assert is_gone(engine_pid) and is_gone(helper_pid)
    finally:
        if step.poll() is None:
            processes.kill_process_tree(step.pid)


@pytest.mark.skipif(sys.platform == "win32", reason="the Windows branch is checked by the installer self-test")
def test_closing_the_stdin_of_a_step_cancels_it_gracefully_without_any_signal(tmp_path):
    report = tmp_path / "pids.json"
    step = self_test.start_cancel_step(report)
    try:
        deadline = time.monotonic() + 30
        while not report.is_file():
            assert time.monotonic() < deadline and step.poll() is None, "the dummy step did not start"
            time.sleep(0.02)
        engine_pid, helper_pid = json.loads(report.read_text(encoding="utf-8"))
        started = time.monotonic()
        step.stdin.close()
        step.wait(timeout=1)
        assert time.monotonic() - started < 1.0
        assert step.returncode == errors.SIGNAL_EXIT_OFFSET + signal.SIGTERM
        assert Path(str(report) + ".cleaned").is_file()
        deadline = time.monotonic() + 1
        while not (is_gone(engine_pid) and is_gone(helper_pid)) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert is_gone(engine_pid) and is_gone(helper_pid)
    finally:
        if step.poll() is None:
            processes.kill_process_tree(step.pid)


STDIN_OF_CHILD_CODE = """
import subprocess, sys
from zapada.runtime import processes
processes.cancel_when_stdin_closes_from_environment()
child = subprocess.run([sys.executable, "-c", "import sys; print(repr(sys.stdin.read()))"], capture_output=True,
                       text=True, timeout=20)
print(child.stdout.strip(), flush=True)
import time
time.sleep(600)
"""


def test_what_a_step_starts_inherits_an_empty_stdin_and_only_the_step_reads_the_apps_pipe(tmp_path):
    environment = {**os.environ, processes.PARENT_PID_ENV: str(os.getpid())}
    step = subprocess.Popen([sys.executable, "-c", STDIN_OF_CHILD_CODE], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, env=environment, text=True)
    try:
        assert step.stdout.readline().strip() == "''"
        started = time.monotonic()
        step.stdin.close()
        step.wait(timeout=5)
        assert time.monotonic() - started < 5
    finally:
        if step.poll() is None:
            processes.kill_process_tree(step.pid)


def test_a_replaced_stdin_without_a_descriptor_is_read_as_it_is():
    stream = io.StringIO("cancel\n")
    assert processes.take_private_stdin(stream) is stream


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_stopping_a_tree_waits_the_grace_when_the_signal_cannot_be_delivered_but_the_stdin_was_closed(monkeypatch):
    monkeypatch.setattr(processes, "request_stop", lambda pid: False)
    code = "import sys, time\nsys.stdin.read()\ntime.sleep(0.3)\n"
    step = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE)
    try:
        assert processes.stop_tree(step.pid, grace_seconds=3, stdin=step.stdin) is True
        assert step.wait(timeout=1) == 0
    finally:
        if step.poll() is None:
            processes.kill_process_tree(step.pid)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_stopping_a_tree_escalates_at_once_when_nothing_could_ask_it_to_stop(monkeypatch):
    monkeypatch.setattr(processes, "request_stop", lambda pid: False)
    step = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    try:
        started = time.monotonic()
        assert processes.stop_tree(step.pid, grace_seconds=5) is False
        assert time.monotonic() - started < 3
    finally:
        if step.poll() is None:
            processes.kill_process_tree(step.pid)


def test_a_step_not_launched_by_the_app_ignores_its_stdin(monkeypatch):
    monkeypatch.delenv(processes.PARENT_PID_ENV, raising=False)
    started = []
    monkeypatch.setattr(processes.threading, "Thread", lambda **options: started.append(options))
    processes.cancel_when_stdin_closes_from_environment()
    assert started == []


def test_the_queue_closes_the_stdin_of_a_running_step_when_cancelling(monkeypatch, tmp_path):
    queue = idle_queue()
    job = enqueue_stage(queue, tmp_path, "analyze")
    closed = []
    monkeypatch.setattr(job_process(queue, job), "closeWriteChannel", lambda: closed.append(True))
    queue.cancel(job)
    assert closed == [True]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_a_step_that_ignores_the_request_is_killed_with_its_tree_after_the_grace(tmp_path):
    code = ("import signal, subprocess, sys, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "sleeper = [sys.executable, '-c', 'import time; time.sleep(600)']\n"
            "helper = subprocess.Popen(sleeper, start_new_session=True)\n"
            "print(helper.pid, flush=True)\n"
            "time.sleep(600)\n")
    step = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    try:
        helper_pid = int(step.stdout.readline())
        started = time.monotonic()
        assert processes.stop_tree(step.pid, grace_seconds=0.3) is False
        step.wait(timeout=2)
        assert time.monotonic() - started < 1.5
        deadline = time.monotonic() + 2
        while not is_gone(helper_pid) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert is_gone(helper_pid)
    finally:
        if step.poll() is None:
            processes.kill_process_tree(step.pid)


def test_on_windows_the_request_is_ctrl_break_to_the_group_and_the_force_is_taskkill(monkeypatch):
    events: list[tuple] = []
    monkeypatch.setattr(processes.sys, "platform", "win32")
    monkeypatch.setattr(processes.signal, "CTRL_BREAK_EVENT", 1, raising=False)
    monkeypatch.setattr(processes.os, "kill", lambda pid, number: events.append(("kill", pid, number)))
    monkeypatch.setattr(processes, "hidden_window_options", dict)
    monkeypatch.setattr(processes.subprocess, "run", lambda command, **_options: events.append(("run", command)))
    monkeypatch.setattr(processes, "kill_process_tree", lambda pid: events.append(("sweep", pid)) or [pid])
    assert processes.request_stop(4242) is True
    assert processes.force_stop_tree(4242) == [4242]
    assert events == [("kill", 4242, 1), ("run", ["taskkill", "/PID", "4242", "/T", "/F"]), ("sweep", 4242)]


def test_on_windows_a_request_that_cannot_be_delivered_reports_false(monkeypatch):
    monkeypatch.setattr(processes.sys, "platform", "win32")
    monkeypatch.setattr(processes.signal, "CTRL_BREAK_EVENT", 1, raising=False)

    def refuse(_pid, _number):
        raise PermissionError("no console")

    monkeypatch.setattr(processes.os, "kill", refuse)
    assert processes.request_stop(4242) is False
    assert processes.request_stop(0) is False


def test_stop_tree_asks_first_and_forces_only_what_is_still_alive(monkeypatch):
    events: list[str] = []

    class FakeProcess:
        pid = 7

        def children(self, recursive):
            return []

    monkeypatch.setattr(processes.psutil, "Process", lambda pid: FakeProcess())
    monkeypatch.setattr(processes, "request_stop", lambda pid: events.append("request") or True)
    monkeypatch.setattr(processes, "wait_until_gone", lambda tree, timeout:
                        events.append(f"wait {timeout}") or tree)
    monkeypatch.setattr(processes, "force_stop_tree", lambda pid: events.append("force") or [])
    monkeypatch.setattr(processes, "_kill", lambda alive: events.append("kill"))
    assert processes.stop_tree(7, 0.4) is False
    assert events[:3] == ["request", "wait 0.4", "force"]
    events.clear()
    monkeypatch.setattr(processes, "wait_until_gone", lambda tree, timeout: [])
    assert processes.stop_tree(7, 0.4) is True
    assert events == ["request"]


def test_on_windows_the_engine_is_stopped_with_ctrl_break_and_then_forced(monkeypatch):
    calls: list[str] = []
    process = type("Process", (), {"pid": 4242, "poll": lambda self: None})()
    monkeypatch.setattr(engines.sys, "platform", "win32")
    monkeypatch.setattr(engines.processes, "request_stop", lambda pid: calls.append(f"request {pid}") or True)
    monkeypatch.setattr(engines.processes, "force_stop_tree", lambda pid: calls.append(f"force {pid}") or [])
    engines.terminate_process_tree(process)
    engines.terminate_process_tree(process, force=True)
    assert calls == ["request 4242", "force 4242"]
    monkeypatch.setattr(engines.processes, "request_stop", lambda pid: False)
    calls.clear()
    engines.terminate_process_tree(process)
    assert calls == ["force 4242"]


def test_the_queue_asks_a_running_step_to_stop_and_falls_back_to_terminate(monkeypatch, tmp_path):
    requested = []
    monkeypatch.setattr(jobs_module.processes, "request_stop", lambda pid: requested.append(pid) or True)
    queue = idle_queue()
    job = enqueue_stage(queue, tmp_path, "analyze")
    monkeypatch.setattr(job_process(queue, job), "processId", lambda: 99)
    queue.cancel(job)
    assert requested == [99]
    assert job_process(queue, job).terminate_count == 0
    assert jobs_module.CANCEL_KILL_MILLISECONDS <= 1000


def test_the_cancel_deadline_of_the_app_leaves_the_engines_time_to_finish_first():
    assert engines.TERMINATION_GRACE_SECONDS < processes.STOP_GRACE_SECONDS


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX zombies")
def test_a_zombie_nobody_reaps_counts_as_gone_at_once():
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    deadline = time.monotonic() + 5
    while psutil.Process(child.pid).status() != psutil.STATUS_ZOMBIE and time.monotonic() < deadline:
        time.sleep(0.01)
    started = time.monotonic()
    assert processes.wait_until_gone([psutil.Process(child.pid)], 1.0) == []
    assert time.monotonic() - started < 0.5
    child.wait()


@pytest.mark.skipif(sys.platform == "win32", reason="the Windows branch is checked by the installer self-test")
def test_the_harness_that_plays_the_app_works_without_standard_streams(tmp_path):
    """pythonw.exe has no stdin, stdout or stderr (they are None): the harness must still start the step, cancel it
    and write its result."""
    result = tmp_path / "result.json"
    code = ("import sys; sys.stdin = sys.stdout = sys.stderr = None\n"
            + self_test.CANCEL_APP_CODE.format(result=result))
    subprocess.run([sys.executable, "-c", code], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=60, check=False)
    outcome = json.loads(result.read_text(encoding="utf-8"))
    assert "error" not in outcome, outcome.get("error")
    assert outcome["survivors"] == [] and outcome["is_graceful"] and outcome["has_cleaned"]
    assert outcome["elapsed"] < 1.0


def test_the_harness_writes_its_error_when_it_fails(tmp_path, monkeypatch):
    def fail():
        raise RuntimeError("boom")

    monkeypatch.setattr(self_test, "run_cancel_tree", fail)
    with pytest.raises(RuntimeError):
        self_test.run_cancel_tree_as_app(str(tmp_path / "result.json"))
    assert "boom" in json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))["error"]


def test_windows_children_get_systemroot_and_no_error_dialogs(monkeypatch):
    monkeypatch.setattr(processes.sys, "platform", "win32")
    monkeypatch.setenv("SYSTEMROOT", r"C:\Windows")
    assert processes.with_required_variables({"PATH": "x"})["SYSTEMROOT"] == r"C:\Windows"
    assert processes.with_required_variables({"SystemRoot": "kept"}) == {"SystemRoot": "kept"}
    modes = []
    kernel = type("Kernel", (), {"SetErrorMode": staticmethod(modes.append)})
    monkeypatch.setattr(processes.ctypes, "windll", type("Windll", (), {"kernel32": kernel}), raising=False)
    processes.disable_error_dialogs()
    assert modes == [processes.ERROR_MODE_NO_DIALOGS]


def test_other_systems_leave_the_environment_and_error_mode_alone(monkeypatch):
    monkeypatch.setattr(processes.sys, "platform", "linux")
    assert processes.with_required_variables({"PATH": "x"}) == {"PATH": "x"}
    processes.disable_error_dialogs()
