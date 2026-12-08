"""Rubber Band en tiempo real por ctypes (librubberband, la misma biblioteca que usa mpv). Solo el motor R3
("finer") con las mismas opciones que el filtro de mpv de `app/player/pitch_speed.py`. Sin Qt.

Una instancia sirve a todo el mezclador: el estiramiento se aplica una vez sobre la suma de las pistas."""
from __future__ import annotations

import ctypes
import ctypes.util
import os
import sys
from ctypes import POINTER, c_double, c_float, c_int, c_size_t, c_uint, c_void_p

from zapada.errors import CodedError

LIBRARY_ENV = "ZAPADA_LIBRUBBERBAND"
# Nombre de la biblioteca compartida en cada plataforma, si find_library no la encuentra.
LIBRARY_NAMES = {"linux": ("librubberband.so.3", "librubberband.so"),
                 "darwin": ("librubberband.3.dylib", "librubberband.dylib"),
                 "win32": ("rubberband.dll", "librubberband-3.dll")}
# Opciones de rubberband-c.h. Las del modo independiente de la app: R3, calidad alta de altura, fase laminar,
# formantes desplazados, transitorios mixtos y ventana estándar. ProcessRealTime es el modo de entrada continua.
OPTION_PROCESS_REALTIME = 0x00000001
OPTION_ENGINE_FINER = 0x10000000
OPTION_PITCH_HIGH_QUALITY = 0x02000000
OPTION_TRANSIENTS_MIXED = 0x00000100
OPTION_PHASE_LAMINAR = 0x00000000
OPTION_FORMANT_SHIFTED = 0x00000000
OPTION_WINDOW_STANDARD = 0x00000000
OPTION_CHANNELS_TOGETHER = 0x00000000
R3_REALTIME_OPTIONS = (OPTION_PROCESS_REALTIME | OPTION_ENGINE_FINER | OPTION_PITCH_HIGH_QUALITY
                       | OPTION_TRANSIENTS_MIXED | OPTION_PHASE_LAMINAR | OPTION_FORMANT_SHIFTED
                       | OPTION_WINDOW_STANDARD | OPTION_CHANNELS_TOGETHER)

_library = None
# Estiradores abiertos en este proceso: la mezcla tiene que usar uno solo (TRK-06) y las pruebas lo verifican.
_open_count = 0


def open_stretcher_count() -> int:
    return _open_count


def library_candidates(environ: dict[str, str] | None = None, platform: str | None = None) -> list[str]:
    """Qué intentar abrir, en orden: ZAPADA_LIBRUBBERBAND, lo que ctypes.util.find_library encuentra y los nombres de la
    plataforma."""
    configured = (os.environ if environ is None else environ).get(LIBRARY_ENV)
    found = ctypes.util.find_library("rubberband")
    names = LIBRARY_NAMES.get(sys.platform if platform is None else platform, LIBRARY_NAMES["linux"])
    return [candidate for candidate in (configured, found, *names) if candidate]


def open_library() -> ctypes.CDLL:
    """Abre la primera candidata que el sistema carga; lanza CodedError con el error de la última si ninguna."""
    last_error: OSError | None = None
    for candidate in library_candidates():
        try:
            return ctypes.CDLL(candidate)
        except OSError as error:
            last_error = error
    raise CodedError("mix-stretch-unavailable", str(last_error))


def load_library() -> ctypes.CDLL:
    """Carga la biblioteca una vez y declara las firmas de la API que usa la app; lanza CodedError si falta."""
    global _library
    if _library is not None:
        return _library
    library = open_library()
    library.rubberband_new.restype = c_void_p
    library.rubberband_new.argtypes = [c_uint, c_uint, c_int, c_double, c_double]
    library.rubberband_delete.argtypes = [c_void_p]
    library.rubberband_reset.argtypes = [c_void_p]
    library.rubberband_set_time_ratio.argtypes = [c_void_p, c_double]
    library.rubberband_set_pitch_scale.argtypes = [c_void_p, c_double]
    library.rubberband_set_max_process_size.argtypes = [c_void_p, c_uint]
    library.rubberband_get_samples_required.restype = c_uint
    library.rubberband_get_samples_required.argtypes = [c_void_p]
    library.rubberband_get_start_delay.restype = c_uint
    library.rubberband_get_start_delay.argtypes = [c_void_p]
    library.rubberband_get_preferred_start_pad.restype = c_uint
    library.rubberband_get_preferred_start_pad.argtypes = [c_void_p]
    library.rubberband_available.restype = c_int
    library.rubberband_available.argtypes = [c_void_p]
    library.rubberband_process.argtypes = [c_void_p, POINTER(POINTER(c_float)), c_size_t, c_int]
    library.rubberband_retrieve.restype = c_size_t
    library.rubberband_retrieve.argtypes = [c_void_p, POINTER(POINTER(c_float)), c_size_t]
    _library = library
    return library


class RealtimeStretcher:
    """Un estirador R3 de entrada continua con canales separados en listas de float32."""

    def __init__(self, sample_rate: int, channels: int, time_ratio: float, pitch_scale: float,
                 block_frames: int = 4096) -> None:
        self._library = load_library()
        self.channels = channels
        self._handle = self._library.rubberband_new(sample_rate, channels, R3_REALTIME_OPTIONS, time_ratio, pitch_scale)
        if not self._handle:
            raise CodedError("mix-stretch-unavailable", "rubberband_new devolvió nulo")
        global _open_count
        _open_count += 1
        self._library.rubberband_set_max_process_size(self._handle, block_frames)
        self.block_frames = block_frames
        self._input_scratch = [(c_float * block_frames)() for _ in range(channels)]
        self._output_scratch = [(c_float * block_frames)() for _ in range(channels)]

    def set_time_ratio(self, ratio: float) -> None:
        self._library.rubberband_set_time_ratio(self._handle, ratio)

    def set_pitch_scale(self, scale: float) -> None:
        self._library.rubberband_set_pitch_scale(self._handle, scale)

    def reset(self) -> None:
        self._library.rubberband_reset(self._handle)

    def samples_required(self) -> int:
        return int(self._library.rubberband_get_samples_required(self._handle))

    def start_delay_frames(self) -> int:
        """Cuadros de salida que hay que descartar al empezar para que la salida quede alineada con la entrada."""
        return int(self._library.rubberband_get_start_delay(self._handle))

    def preferred_start_pad_frames(self) -> int:
        """Silencio que conviene entregar antes de la primera muestra para que el comienzo suene limpio."""
        return int(self._library.rubberband_get_preferred_start_pad(self._handle))

    def available_frames(self) -> int:
        """Cuadros listos para sacar; -1 de la biblioteca (terminó y no queda nada) vale 0."""
        return max(0, int(self._library.rubberband_available(self._handle)))

    def feed(self, block, is_final: bool = False) -> None:
        """Entrega un bloque de forma (canales, muestras) float32; no debe pasar de la muestra máxima del estirador."""
        frames = block.shape[1]
        for channel in range(self.channels):
            ctypes.memmove(self._input_scratch[channel], block[channel].ctypes.data, frames * 4)
        pointers = (POINTER(c_float) * self.channels)(*[ctypes.cast(buffer, POINTER(c_float))
                                                        for buffer in self._input_scratch])
        self._library.rubberband_process(self._handle, pointers, frames, 1 if is_final else 0)

    def retrieve(self, frames: int):
        """Saca hasta `frames` muestras ya estiradas, en forma (canales, muestras); puede devolver menos."""
        import numpy as np

        pointers = (POINTER(c_float) * self.channels)(*[ctypes.cast(buffer, POINTER(c_float))
                                                        for buffer in self._output_scratch])
        got = int(self._library.rubberband_retrieve(self._handle, pointers, frames))
        out = np.empty((self.channels, got), dtype=np.float32)
        for channel in range(self.channels):
            ctypes.memmove(out[channel].ctypes.data, self._output_scratch[channel], got * 4)
        return out

    def close(self) -> None:
        global _open_count
        if self._handle:
            self._library.rubberband_delete(self._handle)
            self._handle = None
            _open_count -= 1
