"""The app's child processes end with it, even when the app dies abruptly, and so do the processes they started.

Every child of the app watches the app: a thread checks that the app's process is still running and, when it is gone
(it was killed, it crashed, or it died before the child started), it kills every process the child started and exits.
This covers Linux and macOS. On Windows the app also puts itself in a Job Object with KILL_ON_JOB_CLOSE, so the system
kills every process of the job the moment the app's last handle closes. The engines run in their own process group
(see engines.run_invocation), so a signal to a group would miss them: the tree is walked with psutil instead.
"""
from __future__ import annotations

import ctypes
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import IO, Any

import psutil

logger = logging.getLogger(__name__)

PARENT_WATCH_SECONDS = 1.0
WAIT_POLL_SECONDS = 0.02
# The app passes its pid to the CLI steps it launches: the step watches that process.
PARENT_PID_ENV = "ZAPADA_PARENT_PID"
# How long a step gets, after the request to stop, before its whole tree is killed. The engines inside the step get
# less (engines.TERMINATION_GRACE_SECONDS), so the step ends by itself before the app gives up on it.
STOP_GRACE_SECONDS = 1.0
# Windows: the child leads a new process group, the only kind of process CTRL_BREAK_EVENT can be sent to.
CREATE_NEW_PROCESS_GROUP = 0x00000200
TASKKILL_TIMEOUT_SECONDS = 5.0
# The app cancels a step through its standard input first (no console, no signal needed): it closes the pipe, or
# writes this line. Only a step launched by the app (PARENT_PID_ENV) listens, so a step run from a terminal is not
# cancelled by a closed or empty stdin.
CANCEL_LINE = "cancel"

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


# Windows error modes (SetErrorMode): no critical-error box, no crash report box, no file-open error box.
ERROR_MODE_NO_DIALOGS = 0x0001 | 0x0002 | 0x8000
# Variables Windows needs in the environment of every process it starts: without SYSTEMROOT, python.exe fails to
# initialize (its random seed) and aborts.
WINDOWS_REQUIRED_VARIABLES = ("SYSTEMROOT",)


def disable_error_dialogs() -> None:
    """Windows: neither this process nor the ones it starts (they inherit the error mode) can stop on an error box that
    nobody sees, as an app without a console would otherwise leave them: a crashed engine just ends. Other systems
    have no such boxes."""
    if sys.platform == "win32":
        ctypes.windll.kernel32.SetErrorMode(ERROR_MODE_NO_DIALOGS)


def with_required_variables(environment: dict[str, str]) -> dict[str, str]:
    """`environment` for a child process; on Windows with the variables the system needs (WINDOWS_REQUIRED_VARIABLES)
    taken from this process when the given environment lacks them."""
    if sys.platform != "win32":
        return environment
    missing = {name: os.environ[name] for name in WINDOWS_REQUIRED_VARIABLES
               if name not in {key.upper() for key in environment} and name in os.environ}
    return {**environment, **missing}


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


def take_private_stdin(stdin: IO[str]) -> IO[str]:
    """A private, non-inheritable copy of the standard input of this process, which is then replaced by the null
    device. The thread that waits for the cancel blocks in a synchronous read of the app's pipe; on Windows that read
    holds a lock on the pipe, and any process started with the pipe as its standard input (every `subprocess` call
    that does not redirect stdin, an engine for instance) hangs when Python starts, asking the pipe what it is. After
    this, whatever the step starts inherits an empty input and only the returned stream reads the app's pipe. Without a
    file descriptor to duplicate (a replaced `sys.stdin`) the stream is returned as it is."""
    try:
        descriptor = stdin.fileno()
    except (AttributeError, OSError, ValueError):
        return stdin
    private = os.fdopen(os.dup(descriptor), encoding=getattr(stdin, "encoding", None) or "utf-8", errors="replace")
    with open(os.devnull, "rb") as null_device:
        os.dup2(null_device.fileno(), descriptor)
    return private


def cancel_when_stdin_closes_from_environment() -> None:
    """For the start of a CLI step the app launched (PARENT_PID_ENV is set): a daemon thread reads its stdin and, on
    end of file or a CANCEL_LINE, raises SIGTERM in the step, which takes the same graceful path as a cancel by signal
    (partial outputs removed, its engines stopped). It works without a console and on the 3 systems, unlike
    CTRL_BREAK_EVENT, which needs the app and the step to share a console. The thread reads a private copy of the
    stdin (see `take_private_stdin`), so what the step starts never shares the pipe. Call it before
    `exit_with_parent_from_environment`, which removes the variable."""
    if not os.environ.get(PARENT_PID_ENV) or sys.stdin is None:
        return
    stdin = take_private_stdin(sys.stdin)

    def watch() -> None:
        try:
            for line in stdin:
                if line.strip() == CANCEL_LINE:
                    break
        except (OSError, ValueError) as error:
            logger.warning("Could not read the stdin of the step, taking it as a cancel: %s", error)
        signal.raise_signal(signal.SIGTERM)

    threading.Thread(target=watch, name="stdin-cancel", daemon=True).start()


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
    """Kills `pid` and every process it started (the cancel of a step that ignored the request to stop), and returns
    their pids."""
    try:
        root = psutil.Process(pid)
        processes = [*root.children(recursive=True), root]
    except psutil.NoSuchProcess:
        return []
    return _kill(processes)


def request_stop(pid: int) -> bool:
    """The first, graceful half of ending a step or an engine: SIGTERM on POSIX, CTRL_BREAK_EVENT on Windows (for a
    process that leads its own group, see CREATE_NEW_PROCESS_GROUP), where the child's SIGBREAK handler cleans its
    partial outputs and stops its own children. QProcess.terminate would post WM_CLOSE on Windows, which a console
    process ignores. False if the request could not be delivered; the caller then escalates at once."""
    if pid <= 0:
        return False
    try:
        if sys.platform == "win32":
            os.kill(pid, signal.CTRL_BREAK_EVENT)
        else:
            os.kill(pid, signal.SIGTERM)
    except OSError as error:
        logger.warning("Could not ask the process %s to stop: %s", pid, error)
        return False
    return True


def force_stop_tree(pid: int) -> list[int]:
    """The second, forceful half: `pid` and every process it started die at once. On Windows `taskkill /T /F` walks the
    tree by parent links first; the psutil walk then finishes whatever it left. Returns the pids the walk killed."""
    if sys.platform == "win32":
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False,
                           timeout=TASKKILL_TIMEOUT_SECONDS, **hidden_window_options())
        except (OSError, subprocess.TimeoutExpired) as error:
            logger.warning("taskkill of the process %s failed: %s", pid, error)
    return kill_process_tree(pid)


def stop_tree(pid: int, grace_seconds: float = STOP_GRACE_SECONDS, stdin: IO | None = None) -> bool:
    """Ends `pid` and everything it started, waiting, like the app's queue does: closes the step's `stdin` (the
    channel that needs no console), asks it to stop with a signal and, if the tree is not gone after `grace_seconds`,
    kills it. True if the graceful request alone was enough. Without a console the signal cannot be delivered, but the
    closed stdin is still asking the step to stop, so the grace is waited whenever one of the two channels was used."""
    try:
        root = psutil.Process(pid)
        tree = [*root.children(recursive=True), root]
    except psutil.NoSuchProcess:
        return True
    if stdin is not None:
        stdin.close()
    is_signal_delivered = request_stop(pid)
    alive = wait_until_gone(tree, grace_seconds) if is_signal_delivered or stdin is not None else tree
    if alive:
        force_stop_tree(pid)
        _kill(alive)
        wait_until_gone(alive, grace_seconds)
    return not alive


def wait_until_gone(tree: list[psutil.Process], timeout: float) -> list[psutil.Process]:
    """The processes of `tree` still running after at most `timeout` seconds. A zombie counts as gone: when the one
    that should reap it is not there (an orphan under a container's `sh` as pid 1, which never reaps), it stays in the
    table for good, and psutil.wait_procs would wait for it the whole time."""
    deadline = time.monotonic() + timeout
    alive = [process for process in tree if is_still_running(process)]
    while alive and time.monotonic() < deadline:
        time.sleep(WAIT_POLL_SECONDS)
        alive = [process for process in alive if is_still_running(process)]
    return alive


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
