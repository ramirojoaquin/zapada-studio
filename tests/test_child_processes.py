"""The check of the conftest: a child a test leaves alive is killed with its descendants and reported; one that ends
within the grace, or that existed before the test, is not."""
from __future__ import annotations

import subprocess
import sys
import time

import psutil
from child_processes import living, stop_left_children

SLEEPER = [sys.executable, "-c", "import time; time.sleep(60)"]
# A child that starts a grandchild and then waits for it: killing only the child would orphan the grandchild.
PARENT_OF_SLEEPER = [sys.executable, "-c", f"import subprocess; subprocess.run({SLEEPER!r})"]


def test_a_child_left_alive_is_killed_with_its_descendants_and_reported():
    worker = psutil.Process()
    before = {child.pid for child in worker.children()}
    child = subprocess.Popen(PARENT_OF_SLEEPER)
    try:
        deadline = time.monotonic() + 10
        while not (grandchildren := psutil.Process(child.pid).children()) and time.monotonic() < deadline:
            time.sleep(0.01)
        assert grandchildren
        left = stop_left_children(worker, before, grace_seconds=0.2)
        assert len(left) == 1 and left[0].startswith(f"{child.pid} ")
        assert child.wait(timeout=5) != 0
        assert living(grandchildren) == []
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()


def test_a_child_that_ends_in_time_or_existed_before_is_not_reported():
    worker = psutil.Process()
    earlier = subprocess.Popen(SLEEPER)
    try:
        before = {child.pid for child in worker.children()}
        quick = subprocess.Popen([sys.executable, "-c", "pass"])
        assert stop_left_children(worker, before, grace_seconds=10) == []
        assert quick.wait(timeout=5) == 0
        assert earlier.poll() is None
    finally:
        earlier.kill()
        earlier.wait()
