"""The reading pool leaves no process alive: it closes with the app and, if the app dies suddenly, its workers and the
multiprocessing tracker die too."""
from __future__ import annotations

import json
import os
import select
import signal
import subprocess
import sys
import time

import psutil
import pytest

from zapada.app.work import work_loader

ABRUPT_PARENT_CODE = (
    "import json, multiprocessing.resource_tracker as tracker, time\n"
    "from zapada.app.work import work_loader\n"
    "pool = work_loader.process_pool()\n"
    "pool.submit(work_loader.warm_up).result(timeout=60)\n"
    "workers = [process.pid for process in pool._processes.values()]\n"
    "print(json.dumps({'workers': workers, 'tracker': tracker._resource_tracker._pid}), flush=True)\n"
    "time.sleep(600)\n"
)


def is_gone(pid: int) -> bool:
    """An ended process counts as gone even if its parent has not reaped it yet (zombie state)."""
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


def test_closing_the_pool_leaves_no_worker_alive():
    executor = work_loader.process_pool()
    executor.submit(work_loader.warm_up).result(timeout=60)
    processes = list(executor._processes.values())
    assert processes
    work_loader.shutdown_process_pool()
    for process in processes:
        process.join(timeout=10)
        # Asked to psutil and not with os.kill(pid, 0), which on Windows terminates a live process instead.
        assert not process.is_alive() and is_gone(process.pid)


@pytest.mark.skipif(sys.platform == "win32", reason="select and SIGKILL on pipes are POSIX only")
def test_if_the_app_dies_suddenly_its_workers_and_the_tracker_die():
    parent = subprocess.Popen([sys.executable, "-c", ABRUPT_PARENT_CODE], stdout=subprocess.PIPE, text=True)
    try:
        ready, _, _ = select.select([parent.stdout], [], [], 60)
        assert ready, "the test app did not start the pool in time"
        info = json.loads(parent.stdout.readline())
        pids = info["workers"] + [info["tracker"]]
        os.kill(parent.pid, signal.SIGKILL)
        parent.wait(timeout=10)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not all(is_gone(pid) for pid in pids):
            time.sleep(0.1)
        assert [pid for pid in pids if not is_gone(pid)] == []
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait(timeout=10)
