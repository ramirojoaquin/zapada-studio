"""The app's child processes end with it, even when the app dies abruptly, and so do the processes they started.

Every child of the app watches the app: a thread checks that the app's process is still running and, when it is gone
(it was killed, it crashed, or it died before the child started), it kills every process the child started and exits.
This covers Linux and macOS. On Windows the app also puts itself in a Job Object with KILL_ON_JOB_CLOSE, so the system
kills every process of the job the moment the app's last handle closes. The engines run in their own process group
(see engines.run_invocation), so a signal to a group would miss them: the tree is walked with psutil instead.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import psutil

logger = logging.getLogger(__name__)

PARENT_WATCH_SECONDS = 1.0
# The app passes its pid to the CLI steps it launches: the step watches that process.
PARENT_PID_ENV = "ZAPADA_PARENT_PID"

_job_handle: int | None = None


def console_interpreter() -> str:
    """The Python that child processes run with. The Windows launcher starts the app with pythonw.exe, which has no
    standard handles: a child under it exits without writing anything, so children use the python.exe next to it."""
    executable = Path(sys.executable)
    if sys.platform == "win32" and executable.name.lower() == "pythonw.exe":
        return str(executable.with_name("python.exe"))
    return sys.executable


def hidden_window_options() -> dict[str, Any]:
    """Keyword arguments for subprocess calls: on Windows the app has no console, so each console program it runs
    (ffprobe, ffmpeg, nvidia-smi) would open its own visible window; it is created hidden. Not CREATE_NO_WINDOW: that
    gives the child a console of its own, and a child that inherits its output (an engine under its step) would then
    write to that console instead of to the pipe the app reads. Other systems need nothing."""
    if sys.platform == "win32":
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
        return {"startupinfo": startup}
    return {}


def exit_with_parent(parent_pid: int) -> None:
    """For the start of a child process of the app: when the app with `parent_pid` dies, even abruptly, the child
    kills the processes it started and ends. It receives the app's pid to also cover a death before the child
    started."""
    app = find_app_ancestor(parent_pid)

    def exit_when_parent_gone() -> None:
        while app is not None and is_still_running(app):
            time.sleep(PARENT_WATCH_SECONDS)
        kill_descendants(os.getpid())
        os._exit(0)

    threading.Thread(target=exit_when_parent_gone, name="parent-watcher", daemon=True).start()


def find_app_ancestor(app_pid: int) -> psutil.Process | None:
    """The app's process among this process's ancestors, or None if it is no longer there. The app is not always the
    direct parent: on Windows the python.exe of a virtual environment is a launcher that starts the real interpreter as
    its own child. Looking among the ancestors also rules out a new process that reused the pid of a dead app."""
    try:
        return next((process for process in psutil.Process().parents() if process.pid == app_pid), None)
    except psutil.NoSuchProcess:
        return None


def is_still_running(process: psutil.Process) -> bool:
    """Running and the same process (psutil compares its start time); a dead one its parent has not reaped yet (a
    zombie) counts as gone."""
    try:
        return process.is_running() and process.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def exit_with_parent_from_environment() -> None:
    """A CLI step the app launched watches the app (PARENT_PID_ENV). The variable is removed at once: a CLI the step
    starts in turn has the step as its parent and dies with it through `kill_descendants`, it must not watch the app."""
    parent = os.environ.pop(PARENT_PID_ENV, "")
    if parent.isdigit():
        exit_with_parent(int(parent))


def kill_descendants(pid: int) -> list[int]:
    """Kills every process started by `pid`, at any depth, and returns their pids. The whole tree is read before
    killing, because a killed process hands its own children to init and they could no longer be found."""
    try:
        children = psutil.Process(pid).children(recursive=True)
    except psutil.NoSuchProcess:
        return []
    return _kill(children)


def kill_process_tree(pid: int) -> list[int]:
    """Kills `pid` and every process it started (the cancel of a step that ignored SIGTERM), and returns their
    pids."""
    try:
        root = psutil.Process(pid)
        processes = [*root.children(recursive=True), root]
    except psutil.NoSuchProcess:
        return []
    return _kill(processes)


def _kill(processes: list[psutil.Process]) -> list[int]:
    """SIGKILL (TerminateProcess on Windows) to each process, without waiting: the app must not block, and whoever is
    the parent of each one reaps it (QProcess for the step itself, init for the orphans)."""
    killed = []
    for process in processes:
        try:
            process.kill()
            killed.append(process.pid)
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied as error:
            logger.warning("Could not kill the process %s: %s", process.pid, error)
    return killed


def kill_children_with_app() -> bool:
    """On Windows, puts the app in a Job Object that kills every process of the job when the app ends, however it
    ends; the processes it starts from then on belong to the job. Elsewhere the children watch the app themselves
    (`exit_with_parent`). True if the job is in place."""
    global _job_handle
    if sys.platform != "win32" or _job_handle is not None:
        return _job_handle is not None
    try:
        _job_handle = _create_kill_on_close_job()
    except OSError as error:
        logger.error("Could not tie the child processes to the app with a Job Object: %s", error)
        return False
    return True


def _create_kill_on_close_job() -> int:
    """A Job Object with JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE (and BREAKAWAY_OK) holding the current process. Its handle
    is never closed: the system closes it when the app ends, and that kills the job."""
    import ctypes
    from ctypes import wintypes

    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount", "ReadTransferCount",
            "WriteTransferCount", "OtherTransferCount")]

    class BasicLimitInformation(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class ExtendedLimitInformation(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BasicLimitInformation), ("IoInfo", IoCounters),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    kill_on_job_close = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    # Only a process created with CREATE_BREAKAWAY_FROM_JOB leaves the job: the installer of an update has to outlive
    # the app (zapada.runtime.update_install).
    breakaway_ok = 0x0800  # JOB_OBJECT_LIMIT_BREAKAWAY_OK
    extended_limit_information = 9  # JobObjectExtendedLimitInformation
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    limits = ExtendedLimitInformation()
    limits.BasicLimitInformation.LimitFlags = kill_on_job_close | breakaway_ok
    if not kernel32.SetInformationJobObject(wintypes.HANDLE(job), extended_limit_information, ctypes.byref(limits),
                                            ctypes.sizeof(limits)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not kernel32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(kernel32.GetCurrentProcess())):
        raise ctypes.WinError(ctypes.get_last_error())
    return job
