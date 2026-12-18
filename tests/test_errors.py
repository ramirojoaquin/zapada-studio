"""Exit handling of background-process CLIs: cancellation by signal and GPU and RAM memory detection."""
from __future__ import annotations

import errno
import os
import signal
import sys

import pytest

from zapada.errors import (
    DISK_FULL,
    EXIT_OUT_OF_MEMORY,
    GPU_OUT_OF_MEMORY,
    RAM_OUT_OF_MEMORY,
    SIGNAL_EXIT_OFFSET,
    UNEXPECTED_ERROR,
    CodedError,
    ErrorInfo,
    exception_summary,
    is_gpu_memory_exception,
    memory_error_code,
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


def onnx_error(message: str) -> Exception:
    """An exception like onnxruntime's bindings raise: it does not derive from RuntimeError."""
    kind = type("RuntimeException", (Exception,), {"__module__": "onnxruntime.capi.onnxruntime_pybind11_state"})
    return kind(message)


@pytest.mark.parametrize(("error", "code"), [
    (type("OutOfMemoryError", (RuntimeError,), {})("Tried to allocate 2.00 GiB"), GPU_OUT_OF_MEMORY),
    (RuntimeError("CUDA error: CUBLAS_STATUS_ALLOC_FAILED when calling cublasCreate(handle)"), GPU_OUT_OF_MEMORY),
    (onnx_error("Failed to allocate memory for requested buffer of size 8 (CUDA_CALL)"), GPU_OUT_OF_MEMORY),
    (onnx_error("Failed to allocate memory for requested buffer of size 8"), RAM_OUT_OF_MEMORY),
    (MemoryError("Unable to allocate 3.1 GiB for an array"), RAM_OUT_OF_MEMORY),
    (RuntimeError("DefaultCPUAllocator: can't allocate memory: you tried to allocate 8 bytes"), RAM_OUT_OF_MEMORY),
    (RuntimeError("out of memory on the host"), ""),
    (onnx_error("Invalid input name"), ""),
])
def test_each_lack_of_memory_gets_its_code(error, code):
    assert memory_error_code(error) == code


def test_a_lack_of_ram_exits_with_the_out_of_memory_code_and_logs_the_free_memory(capsys):
    def failing() -> int:
        raise MemoryError("Unable to allocate 3.1 GiB for an array")

    assert run_cli(failing) == EXIT_OUT_OF_MEMORY
    captured = capsys.readouterr()
    assert read_protocol_events(captured.out)[0]["error"]["code"] == RAM_OUT_OF_MEMORY
    assert "Out of memory: " in captured.err and "RAM " in captured.err


def test_both_memory_codes_are_out_of_memory_and_only_the_gpu_one_is_a_gpu_error():
    assert ErrorInfo(RAM_OUT_OF_MEMORY).is_out_of_memory and not ErrorInfo(RAM_OUT_OF_MEMORY).is_gpu_memory
    assert ErrorInfo(GPU_OUT_OF_MEMORY).is_out_of_memory and ErrorInfo(GPU_OUT_OF_MEMORY).is_gpu_memory
    assert not ErrorInfo("model-download").is_out_of_memory


class AudioExportError(Exception):
    """Like audio-separator's: it wraps what ffmpeg printed."""


# EDQUOT is a different number on Linux (122), macOS (69) and Windows (10069): the test takes the runner's own.
@pytest.mark.parametrize("number", [errno.ENOSPC, errno.EDQUOT])
def test_an_os_error_of_a_full_disk_or_quota_gets_the_disk_full_code_with_its_folder(number, tmp_path):
    error = OSError(number, os.strerror(number), str(tmp_path / "work" / "mix.wav"))
    info = ErrorInfo.from_process_exception(error)
    assert info.code == DISK_FULL and info.params == {"path": str(tmp_path / "work")}
    assert not info.is_out_of_memory


def test_a_wrapped_tool_error_that_says_the_quota_was_exceeded_is_disk_full_in_the_temporary_location(monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", "/cache/tmp")
    try:
        try:
            raise RuntimeError("ffmpeg: /tmp/tmp1.wav: Disk quota exceeded")
        except RuntimeError as inner:
            raise AudioExportError("Error exporting audio") from inner
    except AudioExportError as error:
        info = ErrorInfo.from_process_exception(error)
    assert info.code == DISK_FULL and info.params == {"path": "/cache/tmp"}
    assert info.detail.startswith("AudioExportError")


def test_a_message_without_the_disk_text_is_not_disk_full():
    assert ErrorInfo.from_process_exception(OSError(errno.EACCES, "Permission denied", "x")).code == UNEXPECTED_ERROR


def test_a_disk_full_step_reports_its_code_and_can_be_retried(capsys):
    def failing() -> int:
        raise OSError(errno.ENOSPC, "No space left on device")

    assert run_cli(failing) == 1
    assert read_protocol_events(capsys.readouterr().out)[0]["error"]["code"] == DISK_FULL
