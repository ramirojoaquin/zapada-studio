"""Enlace ctypes con libsfizz (la biblioteca compartida de sfizz 1.2.3, compilada por scripts/install-piano-sound.sh):
el piano en tiempo real. Sin Qt: ctypes suelta el GIL mientras corre cada función de C, así cargar el SFZ o renderizar
un bloque no frena a la interfaz."""
from __future__ import annotations

import ctypes
import os
from pathlib import Path

from piano_lab.errors import CodedError

LIBSFIZZ_ENV = "PIANO_LAB_LIBSFIZZ"
LIBSFIZZ_CANDIDATES = (Path.home() / ".local/lib/libsfizz.so.1",)
SUSTAIN_CONTROLLER = 64
ALL_SOUND_OFF_CONTROLLER = 120
PROCESS_LIVE = 0
PROCESS_FREEWHEELING = 1
FLOAT_POINTER = ctypes.POINTER(ctypes.c_float)


def find_libsfizz(environ: dict[str, str] | None = None) -> Path | None:
    """La biblioteca de PIANO_LAB_LIBSFIZZ si está definida, si no la de la instalación por defecto."""
    configured = (os.environ if environ is None else environ).get(LIBSFIZZ_ENV)
    candidates = (Path(configured).expanduser(),) if configured else LIBSFIZZ_CANDIDATES
    return next((candidate for candidate in candidates if candidate.is_file()), None)


def load_library(path: Path) -> ctypes.CDLL:
    """Abre libsfizz y declara las firmas que usa la app; lanza CodedError si no se puede abrir."""
    try:
        library = ctypes.CDLL(str(path))
    except OSError as error:
        raise CodedError("live-piano-library-unloadable", str(error), path=str(path)) from error
    synth = ctypes.c_void_p
    signatures = {
        "sfizz_create_synth": ([], synth),
        "sfizz_free": ([synth], None),
        "sfizz_load_file": ([synth, ctypes.c_char_p], ctypes.c_bool),
        "sfizz_set_sample_rate": ([synth, ctypes.c_float], None),
        "sfizz_set_samples_per_block": ([synth, ctypes.c_int], None),
        "sfizz_set_preload_size": ([synth, ctypes.c_uint], None),
        "sfizz_get_preload_size": ([synth], ctypes.c_uint),
        "sfizz_set_num_voices": ([synth, ctypes.c_int], None),
        "sfizz_set_sample_quality": ([synth, ctypes.c_int, ctypes.c_int], None),
        "sfizz_send_note_on": ([synth, ctypes.c_int, ctypes.c_int, ctypes.c_int], None),
        "sfizz_send_note_off": ([synth, ctypes.c_int, ctypes.c_int, ctypes.c_int], None),
        "sfizz_send_cc": ([synth, ctypes.c_int, ctypes.c_int, ctypes.c_int], None),
        "sfizz_render_block": ([synth, ctypes.POINTER(FLOAT_POINTER), ctypes.c_int, ctypes.c_int], None),
        "sfizz_get_num_active_voices": ([synth], ctypes.c_int),
    }
    for name, (arguments, result) in signatures.items():
        function = getattr(library, name)
        function.argtypes = arguments
        function.restype = result
    return library


class SfizzSynth:
    """Un sintetizador sfizz. Las llamadas de control (configurar, cargar) van desde un hilo de control; las de
    eventos y render, desde un solo hilo de audio, como pide la documentación de sfizz."""

    def __init__(self, library: ctypes.CDLL, sample_rate: int, block_frames: int) -> None:
        self._library = library
        self._handle = library.sfizz_create_synth()
        if not self._handle:
            raise CodedError("live-piano-load-failed", "sfizz_create_synth", path="")
        self.sample_rate = sample_rate
        self.block_frames = block_frames
        library.sfizz_set_sample_rate(self._handle, float(sample_rate))
        library.sfizz_set_samples_per_block(self._handle, block_frames)
        # Referencias directas: en el hilo de audio no se busca el atributo en la biblioteca en cada evento.
        self._note_on = library.sfizz_send_note_on
        self._note_off = library.sfizz_send_note_off
        self._cc = library.sfizz_send_cc
        self._render = library.sfizz_render_block

    def configure(self, voices: int, preload_frames: int, quality: int) -> None:
        self._library.sfizz_set_num_voices(self._handle, voices)
        self._library.sfizz_set_preload_size(self._handle, preload_frames)
        self._library.sfizz_set_sample_quality(self._handle, PROCESS_LIVE, quality)
        self._library.sfizz_set_sample_quality(self._handle, PROCESS_FREEWHEELING, quality)

    def load(self, sfz: Path) -> None:
        if not self._library.sfizz_load_file(self._handle, str(sfz).encode()):
            raise CodedError("live-piano-load-failed", path=str(sfz))

    def send_note_on(self, delay: int, note: int, velocity: int) -> None:
        self._note_on(self._handle, delay, note, velocity)

    def send_note_off(self, delay: int, note: int) -> None:
        self._note_off(self._handle, delay, note, 0)

    def send_cc(self, delay: int, controller: int, value: int) -> None:
        self._cc(self._handle, delay, controller, value)

    def render_block(self, channels: ctypes.Array, frames: int) -> None:
        """Renderiza `frames` cuadros en los dos canales de `channels` (punteros a float preasignados)."""
        self._render(self._handle, channels, 2, frames)

    def active_voices(self) -> int:
        return self._library.sfizz_get_num_active_voices(self._handle)

    def preload_size(self) -> int:
        return self._library.sfizz_get_preload_size(self._handle)

    def close(self) -> None:
        if self._handle:
            self._library.sfizz_free(self._handle)
            self._handle = None
