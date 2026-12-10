"""Exit handling of background-process CLIs: cancellation by signal and GPU memory detection."""
from __future__ import annotations

import os
import signal
import sys

import pytest

from zapada.errors import SIGNAL_EXIT_OFFSET, is_gpu_memory_exception, run_cli


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM delivery to itself is POSIX")
def test_a_cancellation_signal_unwinds_through_the_finally_blocks_and_restores_the_handler():
    cleaned: list[str] = []
    before = signal.getsignal(signal.SIGTERM)

    def cancelled_step() -> int:
        try:
            os.kill(os.getpid(), signal.SIGTERM)
            signal.pause()
            return 0
        finally:
            cleaned.append("temporary folder removed")

    with pytest.raises(SystemExit) as raised:
        run_cli(cancelled_step)
    assert raised.value.code == SIGNAL_EXIT_OFFSET + signal.SIGTERM
    assert cleaned == ["temporary folder removed"]
    assert signal.getsignal(signal.SIGTERM) is before


@pytest.mark.parametrize("message", ["MPS backend out of memory (MPS allocated: 8.00 GB)", "CUDA out of memory. Tried"])
def test_gpu_memory_errors_of_cuda_and_apple_gpus_are_recognized(message):
    assert is_gpu_memory_exception(RuntimeError(message))


def test_other_runtime_errors_are_not_gpu_memory_errors():
    assert not is_gpu_memory_exception(RuntimeError("out of memory on the host"))
