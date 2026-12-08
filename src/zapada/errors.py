"""Errores estructurados de los procesos de fondo: un código estable, parámetros y el texto crudo de la herramienta.

El texto para el usuario no se arma acá: la app lo traduce a partir del código (`zapada.app.tasks.error_messages`).
Solo usa la biblioteca estándar para que lo importen todos los entornos (la raíz, engines/transkun y engines/omr).
Contrato del código y de la carga del protocolo en docs/formats.md.
"""
from __future__ import annotations

import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

ParamValue = str | int | float

# Falta de memoria de la GPU: el paso no está roto, compitió con otro por la placa. La cola lo reintenta a solas.
GPU_OUT_OF_MEMORY = "gpu-out-of-memory"
GPU_MEMORY_CODES = frozenset({GPU_OUT_OF_MEMORY, "separation-low-memory", "lyrics-low-memory"})
# Código de salida de un motor que terminó por falta de memoria de la GPU (EX_TEMPFAIL de sysexits.h).
EXIT_GPU_MEMORY = 75


def is_gpu_memory_exception(error: BaseException) -> bool:
    """Si la excepción es la falta de memoria de la GPU de PyTorch (`torch.cuda.OutOfMemoryError`, que se reconoce por
    su clase sin importar torch) o, en los motores que no usan torch (CTranslate2, onnxruntime), el RuntimeError de CUDA
    que lo dice en su texto, que es lo único que traen."""
    if any(kind.__name__ == "OutOfMemoryError" for kind in type(error).__mro__):
        return True
    return isinstance(error, RuntimeError) and "cuda" in str(error).lower() and "out of memory" in str(error).lower()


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


def run_cli(main: Callable[[], int]) -> int:
    """Código de salida de un CLI: un CodedError que nadie atendió se escribe en stderr (para desarrolladores,
    sin traducir) en lugar de un traceback. Si el error es la falta de memoria de la GPU, sale con EXIT_GPU_MEMORY:
    la cola de la app lo reconoce por ese código y reintenta el paso a solas."""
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
