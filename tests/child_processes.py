"""Child processes a test leaves alive.

A test that ends with a child still running (a job of the queue, an export, a fake engine) leaves it to the next
tests of the worker or, when the worker ends, orphaned for hours. The conftest fixture `no_child_process_left` takes
a snapshot of the worker's children before each test and calls `stop_left_children` after it."""
from __future__ import annotations

import time

import psutil

EXIT_GRACE_SECONDS = 5.0
POLL_SECONDS = 0.05


def shared_helper_pids() -> set[int]:
    """Children that live as long as the worker on purpose: the processes of the work loader's pool (shut down by
    the modules that use it) and the resource tracker of multiprocessing."""
    from multiprocessing import resource_tracker

    from zapada.app.work import work_loader

    pids = set()
    pool = work_loader._executor
    if pool is not None and pool._processes:
        pids.update(pool._processes)
    tracker_pid = resource_tracker._resource_tracker._pid
    if tracker_pid is not None:
        pids.add(tracker_pid)
    return pids


def living(processes: list[psutil.Process]) -> list[psutil.Process]:
    """The ones still running. A zombie already ended: its owner (QProcess, Popen) reaps it."""
    alive = []
    for process in processes:
        try:
            if process.status() != psutil.STATUS_ZOMBIE:
                alive.append(process)
        except psutil.NoSuchProcess:
            continue
    return alive


def wait_for_exit(processes: list[psutil.Process], timeout: float) -> list[psutil.Process]:
    """Waits up to `timeout` without reaping (a wait here would take the exit code from their owner); returns the
    ones still alive."""
    deadline = time.monotonic() + timeout
    alive = living(processes)
    while alive and time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)
        alive = living(alive)
    return alive


def describe(process: psutil.Process) -> str:
    try:
        return f"{process.pid} {' '.join(process.cmdline())}"
    except psutil.NoSuchProcess:
        return f"{process.pid} (ended)"


def stop_left_children(parent: psutil.Process, before: set[int],
                       grace_seconds: float = EXIT_GRACE_SECONDS) -> list[str]:
    """Children of `parent` started after the snapshot `before` that are still alive after `grace_seconds` (a
    cancelled job takes a moment to end): they are killed with their descendants, and their command lines are
    returned."""
    shared = shared_helper_pids()
    started = [child for child in parent.children() if child.pid not in before and child.pid not in shared]
    alive = wait_for_exit(started, grace_seconds)
    killed = []
    for process in alive:
        try:
            tree = [process, *process.children(recursive=True)]
        except psutil.NoSuchProcess:
            continue
        killed.append(describe(process))
        for member in tree:
            try:
                member.kill()
            except psutil.NoSuchProcess:
                continue
        wait_for_exit(tree, grace_seconds)
    return killed
