"""Errores estructurados de los procesos de fondo: un código estable, parámetros y el texto crudo de la herramienta.

El texto para el usuario no se arma acá: la app lo traduce a partir del código (`zapada.app.tasks.error_messages`).
Solo usa la biblioteca estándar para que lo importen todos los entornos (la raíz, engines/transkun y engines/omr).
Contrato del código y de la carga del protocolo en docs/formats.md.
"""
from __future__ import annotations

import signal
import sys
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

ParamValue = str | int | float

# Falta de memoria de la GPU: el paso no está roto, compitió con otro por la placa. La cola lo reintenta a solas.
GPU_OUT_OF_MEMORY = "gpu-out-of-memory"
GPU_MEMORY_CODES = frozenset({GPU_OUT_OF_MEMORY, "separation-low-memory", "lyrics-low-memory"})
# Código de salida de un motor que terminó por falta de memoria de la GPU (EX_TEMPFAIL de sysexits.h).
EXIT_GPU_MEMORY = 75
# Shell convention: a process killed by a signal exits with 128 plus its number.
SIGNAL_EXIT_OFFSET = 128


GPU_MEMORY_MESSAGES = ("cuda", "mps backend", "hip")


def is_gpu_memory_exception(error: BaseException) -> bool:
    """Whether the exception is a GPU out-of-memory error: PyTorch's `OutOfMemoryError` (recognized by class name so
    torch is not imported), or, for engines without torch (CTranslate2, onnxruntime) and Apple GPUs (a RuntimeError
    "MPS backend out of memory"), a RuntimeError that says so in its text, which is all they carry."""
    if any(kind.__name__ == "OutOfMemoryError" for kind in type(error).__mro__):
        return True
    text = str(error).lower()
    return isinstance(error,
                      RuntimeError) and "out of memory" in text and any(name in text for name in GPU_MEMORY_MESSAGES)


@dataclass(frozen=True)
class ErrorInfo:
    """`code` identifica el error (vacío: sin código, solo el detalle); `params` completa el mensaje traducido;
    `detail` es salida cruda de una herramienta externa (yt-dlp, ffmpeg, Transkun, Audiveris) y no se traduce."""

    code: str = ""
    params: Mapping[str, ParamValue] = field(default_factory=dict)
    detail: str = ""

    def __bool__(self) -> bool:
        return bool(self.code or self.detail)

    def to_payload(self) -> dict[str, Any]:
        return {"code": self.code, "params": dict(self.params), "detail": self.detail}

    @classmethod
    def from_payload(cls, payload: object) -> ErrorInfo:
        """Lee el campo `error` de un evento `fail`. Un texto suelto (protocolo viejo) queda como detalle; algo que no
        es ni diccionario ni texto no trae error."""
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
        """Un CodedError trae su información; cualquier otra excepción es un fallo sin código con su texto."""
        if isinstance(error, CodedError):
            return error.info
        if is_gpu_memory_exception(error):
            return cls(GPU_OUT_OF_MEMORY, detail=str(error))
        return cls(detail=str(error) or type(error).__name__)

    @property
    def is_gpu_memory(self) -> bool:
        return self.code in GPU_MEMORY_CODES

    def __str__(self) -> str:
        """Texto para desarrolladores (log y stderr del CLI): código, parámetros y detalle, sin traducir."""
        arguments = ", ".join(f"{key}={value}" for key, value in self.params.items())
        head = (self.code or "error") + (f" ({arguments})" if arguments else "")
        return f"{head}: {self.detail}" if self.detail else head


NO_ERROR = ErrorInfo()


class CodedError(RuntimeError):
    """Falla con un código estable; los parámetros van como argumentos con nombre y `detail` lleva la salida cruda."""

    def __init__(self, code: str, detail: str = "", **params: ParamValue) -> None:
        self.info = ErrorInfo(code, params, detail)
        super().__init__(str(self.info))

    def __reduce__(self):
        """Los errores cruzan procesos (el reparto de fuentes de la app usa un pool): se reconstruyen por código."""
        return _restore_error, (type(self), self.info.code, self.info.detail, dict(self.info.params))


def _restore_error(error_type: type[CodedError], code: str, detail: str, params: dict[str, ParamValue]) -> CodedError:
    return error_type(code, detail, **params)


def tail_lines(text: str, count: int) -> str:
    """Las últimas `count` líneas con texto: lo que importa de la salida de una herramienta que falló."""
    return "\n".join(text.strip().splitlines()[-count:])


def _exit_on_termination(number: int, _frame: object) -> None:
    raise SystemExit(SIGNAL_EXIT_OFFSET + number)


def run_cli(main: Callable[[], int]) -> int:
    """Exit code of a CLI. A CodedError nobody handled is written to stderr (for developers, untranslated) instead of
    a traceback. A GPU out-of-memory error exits with EXIT_GPU_MEMORY: the app's queue recognizes that code and
    retries the step on its own.

    Cancelling a step sends SIGTERM (SIGBREAK on Windows). Python's default would die on the spot, skipping every
    `finally` and leaving temporary folders and child processes (Audiveris, MuseScore, ffmpeg) behind. The handler
    turns the signal into SystemExit so cleanup runs and `subprocess.run` stops its child."""
    previous = _install_termination_handlers()
    try:
        return main()
    except CodedError as error:
        print(f"Error: {error}", file=sys.stderr)
        return EXIT_GPU_MEMORY if error.info.is_gpu_memory else 1
    except Exception as error:
        if not is_gpu_memory_exception(error):
            raise
        print(f"Error: {ErrorInfo.from_exception(error)}", file=sys.stderr)
        return EXIT_GPU_MEMORY
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def _install_termination_handlers() -> dict[int, Any]:
    """Installs the termination handler and returns the previous ones. Signals can only be handled on the main
    thread."""
    if threading.current_thread() is not threading.main_thread():
        return {}
    numbers = [getattr(signal, name) for name in ("SIGTERM", "SIGBREAK") if hasattr(signal, name)]
    return {number: signal.signal(number, _exit_on_termination) for number in numbers}
