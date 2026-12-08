"""Enlace ctypes con libsfizz (la biblioteca compartida de sfizz 1.2.3, compilada por `zapada-studio install-piano-sound`):
el piano en tiempo real. Sin Qt: ctypes suelta el GIL mientras corre cada función de C, así cargar el SFZ o renderizar
un bloque no frena a la interfaz."""
from __future__ import annotations

import ctypes
import ctypes.util
import os
import sys
from pathlib import Path

from zapada import locations
from zapada.errors import CodedError

LIBSFIZZ_ENV = "ZAPADA_LIBSFIZZ"
# Nombre de la biblioteca compartida en cada plataforma (la instala `zapada-studio install-piano-sound`).
LIBSFIZZ_NAMES = {"linux": ("libsfizz.so.1", "libsfizz.so"), "darwin": ("libsfizz.1.dylib", "libsfizz.dylib"),
                  "win32": ("sfizz.dll", "libsfizz.dll")}
SUSTAIN_CONTROLLER = 64
ALL_SOUND_OFF_CONTROLLER = 120
PROCESS_LIVE = 0
PROCESS_FREEWHEELING = 1
FLOAT_POINTER = ctypes.POINTER(ctypes.c_float)


def libsfizz_candidates(platform: str | None = None, bin_directory: Path | None = None,
                        lib_directory: Path | None = None) -> tuple[Path, ...]:
    """Dónde la deja la instalación: la carpeta de bibliotecas de zapada.locations (y la de programas en Windows, donde
    las DLL viven junto a los programas), con el nombre de la plataforma."""
    platform = sys.platform if platform is None else platform
    bin_directory = locations.bin_dir() if bin_directory is None else bin_directory
    lib_directory = locations.lib_dir() if lib_directory is None else lib_directory
    names = LIBSFIZZ_NAMES.get(platform, LIBSFIZZ_NAMES["linux"])
    folders = (bin_directory, lib_directory) if platform == "win32" else (lib_directory,)
    return tuple(folder / name for folder in folders for name in names)


def find_libsfizz(environ: dict[str, str] | None = None) -> Path | None:
    """La biblioteca de ZAPADA_LIBSFIZZ si está definida; si no la de la instalación por defecto y, a falta de ella, la
    que el sistema encuentre con ctypes.util.find_library."""
    configured = (os.environ if environ is None else environ).get(LIBSFIZZ_ENV)
    candidates = (Path(configured).expanduser(),) if configured else libsfizz_candidates()
    installed = next((candidate for candidate in candidates if candidate.is_file()), None)
    if installed is not None or configured:
        return installed
    system = ctypes.util.find_library("sfizz")
    return Path(system) if system else None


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
