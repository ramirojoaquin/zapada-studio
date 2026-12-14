"""Exit handling of background-process CLIs: cancellation by signal and GPU memory detection."""
from __future__ import annotations

import os
import signal
import sys

import pytest

from zapada.errors import (
    SIGNAL_EXIT_OFFSET,
    UNEXPECTED_ERROR,
    CodedError,
    exception_summary,
    is_gpu_memory_exception,
    run_cli,
)
from zapada.progress import parse_line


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


def read_protocol_events(output: str) -> list[dict]:
    return [event for event in map(parse_line, output.splitlines()) if event is not None]


def test_a_coded_error_outside_any_step_reaches_the_app_with_its_code(capsys):
    def failing() -> int:
        raise CodedError("lyrics-lead-vocals-silent", path="lead_vocals.flac")

    assert run_cli(failing) == 1
    captured = capsys.readouterr()
    assert read_protocol_events(captured.out) == [{"event": "error", "error": {
        "code": "lyrics-lead-vocals-silent", "params": {"path": "lead_vocals.flac"}, "detail": ""}}]
    assert "lyrics-lead-vocals-silent" in captured.err


def test_an_exception_without_a_code_is_unexpected_with_its_useful_line_and_the_traceback_on_stderr(capsys):
    def failing() -> int:
        raise ValueError("could not determine a constructor\n  in line 19, column 20:\n      value: !!tag\n   ^")

    assert run_cli(failing) == 1
    captured = capsys.readouterr()
    assert read_protocol_events(captured.out) == [{"event": "error", "error": {
        "code": UNEXPECTED_ERROR, "params": {}, "detail": "ValueError: could not determine a constructor"}}]
    assert "Traceback (most recent call last):" in captured.err


def test_the_summary_of_an_exception_without_a_message_is_its_type():
    assert exception_summary(KeyError()) == "KeyError"
