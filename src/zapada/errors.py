"""Structured errors of the background processes: a stable code, parameters and the tool's raw text.

The text for the user is not built here: the app translates it from the code (`zapada.app.tasks.error_messages`). It
only uses the standard library so every environment can import it (the root, engines/transkun and engines/omr). Contract
of the code and of the protocol payload in docs/formats.md.
"""
from __future__ import annotations

import errno
import os
import signal
import sys
import tempfile
import threading
import traceback
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

ParamValue = str | int | float

# Out of memory: the step is not broken, it competed for the GPU or the RAM with another step or another program. The
# queue waits for the memory and retries it by itself (docs/app.md, "Running on small graphics cards").
GPU_OUT_OF_MEMORY = "gpu-out-of-memory"
RAM_OUT_OF_MEMORY = "ram-out-of-memory"
GPU_MEMORY_CODES = frozenset({GPU_OUT_OF_MEMORY, "separation-low-memory", "lyrics-low-memory"})
MEMORY_CODES = GPU_MEMORY_CODES | {RAM_OUT_OF_MEMORY}
# Exit code of an engine that ended for lack of GPU or RAM memory (EX_TEMPFAIL from sysexits.h).
EXIT_OUT_OF_MEMORY = 75
# Shell convention: a process killed by a signal exits with 128 plus its number.
SIGNAL_EXIT_OFFSET = 128
# An exception without a code ended a background step or process: the app shows a generic message with the exception's
# summary, and the full traceback stays in the job's log.
UNEXPECTED_ERROR = "unexpected-error"
# A disk, or the quota of a user on it, is full. The step is not broken: it can be retried after freeing space.
DISK_FULL = "disk-full"
# The number of EDQUOT depends on the system (122 on Linux, 69 on macOS), so it is always read from errno; where it
# does not exist, only ENOSPC counts.
DISK_FULL_ERRNOS = frozenset(number for number in (errno.ENOSPC, getattr(errno, "EDQUOT", None)) if number is not None)
DISK_FULL_MESSAGES = ("no space left on device", "disk quota exceeded")
EXCEPTION_CHAIN_LIMIT = 16


GPU_MEMORY_MESSAGES = ("cuda", "mps backend", "hip")
# Allocation failures that carry no "out of memory": cuBLAS and cuDNN when the card is full, and onnxruntime's
# allocator ("Failed to allocate memory for requested buffer"), which says CUDA in its text when it is the GPU's.
GPU_ALLOCATION_MESSAGES = ("cublas_status_alloc_failed", "cudnn_status_alloc_failed")
ALLOCATION_FAILED_MESSAGE = "failed to allocate memory"
# PyTorch on the CPU: "DefaultCPUAllocator: can't allocate memory: you tried to allocate ... bytes".
CPU_ALLOCATOR_MESSAGE = "can't allocate memory"


def _is_runtime_failure(error: BaseException) -> bool:
    """A RuntimeError, or the exception of onnxruntime's bindings (`RuntimeException`, `Fail`), which does not derive
    from it; recognized by class name so onnxruntime is not imported."""
    return isinstance(error, RuntimeError) or type(error).__module__.startswith("onnxruntime")


def is_gpu_memory_exception(error: BaseException) -> bool:
    """Whether the exception is a GPU out-of-memory error: PyTorch's `OutOfMemoryError` (recognized by class name so
    torch is not imported), or, for engines without torch (CTranslate2, onnxruntime) and Apple GPUs (a RuntimeError
    "MPS backend out of memory"), a runtime error that says so in its text, which is all they carry."""
    if any(kind.__name__ == "OutOfMemoryError" for kind in type(error).__mro__):
        return True
    if not _is_runtime_failure(error):
        return False
    text = str(error).lower()
    if any(message in text for message in GPU_ALLOCATION_MESSAGES):
        return True
    is_memory_text = "out of memory" in text or ALLOCATION_FAILED_MESSAGE in text
    return is_memory_text and any(name in text for name in GPU_MEMORY_MESSAGES)


def is_ram_memory_exception(error: BaseException) -> bool:
    """Whether the exception is a lack of RAM: Python's MemoryError (NumPy's allocation error derives from it),
    PyTorch's CPU allocator or onnxruntime's allocator on the CPU. Checked after `is_gpu_memory_exception`."""
    if isinstance(error, MemoryError):
        return True
    text = str(error).lower()
    return _is_runtime_failure(error) and (CPU_ALLOCATOR_MESSAGE in text or ALLOCATION_FAILED_MESSAGE in text)


def memory_error_code(error: BaseException) -> str:
    """GPU_OUT_OF_MEMORY or RAM_OUT_OF_MEMORY when the exception is a lack of memory, else ""."""
    if is_gpu_memory_exception(error):
        return GPU_OUT_OF_MEMORY
    return RAM_OUT_OF_MEMORY if is_ram_memory_exception(error) else ""


def _exception_chain(error: BaseException) -> list[BaseException]:
    """The exception and the ones it was raised from or while handling, without repeating or looping."""
    chain: list[BaseException] = []
    pending: BaseException | None = error
    while pending is not None and pending not in chain and len(chain) < EXCEPTION_CHAIN_LIMIT:
        chain.append(pending)
        pending = pending.__cause__ or pending.__context__
    return chain


def disk_full_folder(error: BaseException) -> str:
    """The folder a disk-full error is about: the folder of the file the OSError names, else the system temporary
    folder, where the tools a step runs (ffmpeg through pydub) write their intermediate files."""
    for link in _exception_chain(error):
        if isinstance(link, OSError) and link.errno in DISK_FULL_ERRNOS and link.filename:
            return os.path.dirname(os.fsdecode(link.filename)) or os.fsdecode(link.filename)
    return tempfile.gettempdir()


def is_disk_full_exception(error: BaseException) -> bool:
    """Whether the exception, or any in its chain, is a full disk or an exceeded quota: an OSError with ENOSPC or
    EDQUOT, or (a tool that only reports text, like ffmpeg run by pydub) the message of the system."""
    for link in _exception_chain(error):
        if isinstance(link, OSError) and link.errno in DISK_FULL_ERRNOS:
            return True
        if any(message in str(link).lower() for message in DISK_FULL_MESSAGES):
            return True
    return False


def exception_summary(error: BaseException) -> str:
    """The exception's type and the first line of its message: the useful line of a traceback. Some messages go on
    with context lines (a YAML error ends with the offending line and a caret under its column)."""
    first_line = next((line.strip() for line in str(error).splitlines() if line.strip()), "")
    name = type(error).__name__
    return f"{name}: {first_line}" if first_line else name


@dataclass(frozen=True)
class ErrorInfo:
    """`code` identifies the error (empty: no code, only the detail); `params` completes the translated message;
    `detail` is raw output of an external tool (yt-dlp, ffmpeg, Transkun, Audiveris) and is not translated."""

    code: str = ""
    params: Mapping[str, ParamValue] = field(default_factory=dict)
    detail: str = ""

    def __bool__(self) -> bool:
        return bool(self.code or self.detail)

    def to_payload(self) -> dict[str, Any]:
        return {"code": self.code, "params": dict(self.params), "detail": self.detail}

    @classmethod
    def from_payload(cls, payload: object) -> ErrorInfo:
        """Reads the `error` field of a `fail` event. A plain text stays as the detail; something that
        is neither a dictionary nor text carries no error."""
        if isinstance(payload, str):
            return cls(detail=payload)
        if not isinstance(payload, dict):
            return cls()
        params = payload.get("params")
        return cls(str(payload.get("code") or ""),
                   {str(key): value for key, value in params.items() if isinstance(value, (str, int, float))}
                   if isinstance(params, dict) else {},
                   str(payload.get("detail") or ""))

    @classmethod
    def from_exception(cls, error: BaseException) -> ErrorInfo:
        """A CodedError carries its information; any other exception is a failure without a code with its text."""
        if isinstance(error, CodedError):
            return error.info
        memory_code = memory_error_code(error)
        if memory_code:
            return cls(memory_code, detail=str(error) or type(error).__name__)
        if is_disk_full_exception(error):
            return cls(DISK_FULL, {"path": disk_full_folder(error)}, detail=exception_summary(error))
        return cls(detail=str(error) or type(error).__name__)

    @classmethod
    def from_process_exception(cls, error: BaseException) -> ErrorInfo:
        """The error a background step or process reports: a CodedError or an out-of-memory error keeps its code;
        any other exception is UNEXPECTED_ERROR with its summary (its traceback goes to stderr, the job's log)."""
        info = cls.from_exception(error)
        return info if info.code else cls(UNEXPECTED_ERROR, detail=exception_summary(error))

    @property
    def is_gpu_memory(self) -> bool:
        return self.code in GPU_MEMORY_CODES

    @property
    def is_out_of_memory(self) -> bool:
        """Lack of GPU or RAM memory: the queue waits for memory and retries the step instead of failing it."""
        return self.code in MEMORY_CODES

    def __str__(self) -> str:
        """Text for developers (log and CLI stderr): code, parameters and detail, untranslated."""
        arguments = ", ".join(f"{key}={value}" for key, value in self.params.items())
        head = (self.code or "error") + (f" ({arguments})" if arguments else "")
        return f"{head}: {self.detail}" if self.detail else head


NO_ERROR = ErrorInfo()


class CodedError(RuntimeError):
    """Fails with a stable code; the parameters go as named arguments and `detail` carries the raw output."""

    def __init__(self, code: str, detail: str = "", **params: ParamValue) -> None:
        self.info = ErrorInfo(code, params, detail)
        super().__init__(str(self.info))

    def __reduce__(self):
        """Errors cross processes (the app's source distribution uses a pool): they are rebuilt by code."""
        return _restore_error, (type(self), self.info.code, self.info.detail, dict(self.info.params))


def _restore_error(error_type: type[CodedError], code: str, detail: str, params: dict[str, ParamValue]) -> CodedError:
    return error_type(code, detail, **params)


def tail_lines(text: str, count: int) -> str:
    """The last `count` lines with text: what matters in the output of a tool that failed."""
    return "\n".join(text.strip().splitlines()[-count:])


_is_terminating = False


def _exit_on_termination(number: int, _frame: object) -> None:
    """Only the first request ends the step: a cancel arrives through stdin and as a signal, and a second exception
    in the middle of the cleanup would cut it short."""
    global _is_terminating
    if _is_terminating:
        return
    _is_terminating = True
    raise SystemExit(SIGNAL_EXIT_OFFSET + number)


def report_process_error(info: ErrorInfo) -> None:
    """Sends the error that ends the process through the progress protocol (`error` event), so the app shows the
    message of its code even when it happened outside any step."""
    # zapada.progress imports this module: importing it at the top would be circular.
    from zapada.progress import ProgressReporter
    ProgressReporter().error(info)


def run_cli(main: Callable[[], int]) -> int:
    """Exit code of a CLI. An exception nobody handled is reported through the protocol (`report_process_error`): a
    CodedError with its code, written to stderr for developers instead of a traceback; any other exception as
    UNEXPECTED_ERROR, with its full traceback on stderr. An out-of-memory error (GPU or RAM) exits with
    EXIT_OUT_OF_MEMORY and writes the free memory at that moment to stderr: the app's queue recognizes that code, waits
    for memory and retries the step on its own.

    Cancelling a step sends SIGTERM (SIGBREAK on Windows). Python's default would die on the spot, skipping every
    `finally` and leaving temporary folders and child processes (Audiveris, MuseScore, ffmpeg) behind. The handler
    turns the signal into SystemExit so cleanup runs and `subprocess.run` stops its child."""
    previous = _install_termination_handlers()
    try:
        return main()
    except CodedError as error:
        report_process_error(error.info)
        print(f"Error: {error}", file=sys.stderr)
        if error.info.is_out_of_memory:
            print_free_memory()
            return EXIT_OUT_OF_MEMORY
        return 1
    except Exception as error:
        info = ErrorInfo.from_process_exception(error)
        report_process_error(info)
        if info.is_out_of_memory:
            print(f"Error: {info}", file=sys.stderr)
            print_free_memory()
            return EXIT_OUT_OF_MEMORY
        traceback.print_exc()
        return 1
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def print_free_memory() -> None:
    """Writes to stderr (the job's log) the free VRAM and RAM at the moment a step ran out of memory. The reading lives
    in zapada.runtime.resource_budget, imported here so this module keeps importing only the standard library."""
    from zapada.runtime.resource_budget import describe_free_memory
    print(f"Out of memory: {describe_free_memory()}", file=sys.stderr)


def _install_termination_handlers() -> dict[int, Any]:
    """Installs the termination handler and returns the previous ones. Signals can only be handled on the main
    thread."""
    if threading.current_thread() is not threading.main_thread():
        return {}
    numbers = [getattr(signal, name) for name in ("SIGTERM", "SIGBREAK") if hasattr(signal, name)]
    return {number: signal.signal(number, _exit_on_termination) for number in numbers}
