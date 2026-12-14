"""The suite's GPU lock: a test marked `gpu` holds it while it runs and the others do not."""
import pytest
from filelock import FileLock, Timeout


def is_lock_held(lock_path) -> bool:
    probe = FileLock(lock_path)
    try:
        probe.acquire(blocking=False)
    except Timeout:
        return True
    probe.release()
    return False


@pytest.mark.gpu
def test_a_gpu_test_holds_the_lock_while_it_runs(gpu_lock_path):
    assert is_lock_held(gpu_lock_path)


def test_a_plain_test_does_not_take_the_lock(gpu_lock_path):
    assert not is_lock_held(gpu_lock_path)
