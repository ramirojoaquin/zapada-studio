"""ctypes binding with libsfizz (the shared library of sfizz 1.2.3, built by `zapada-studio install-piano-sound`): the
real-time piano. Without Qt: ctypes releases the GIL while each C function runs, so loading the SFZ or rendering a block
does not stall the interface."""
from __future__ import annotations

import ctypes
import ctypes.util
import os
import sys
from pathlib import Path

from zapada.errors import CodedError
from zapada.runtime import locations

LIBSFIZZ_ENV = "ZAPADA_LIBSFIZZ"
# Name of the shared library on each platform (installed by `zapada-studio install-piano-sound`).
LIBSFIZZ_NAMES = {"linux": ("libsfizz.so.1", "libsfizz.so"), "darwin": ("libsfizz.1.dylib", "libsfizz.dylib"),
                  "win32": ("sfizz.dll", "libsfizz.dll")}
SUSTAIN_CONTROLLER = 64
ALL_SOUND_OFF_CONTROLLER = 120
PROCESS_LIVE = 0
PROCESS_FREEWHEELING = 1
FLOAT_POINTER = ctypes.POINTER(ctypes.c_float)


def libsfizz_candidates(platform: str | None = None, bin_directory: Path | None = None,
                        lib_directory: Path | None = None) -> tuple[Path, ...]:
    """Where the installation leaves it: the libraries folder of zapada.runtime.locations (and the programs one on
    Windows, where DLLs live next to the programs), with the platform's name."""
    platform = sys.platform if platform is None else platform
    bin_directory = locations.bin_dir() if bin_directory is None else bin_directory
    lib_directory = locations.lib_dir() if lib_directory is None else lib_directory
    names = LIBSFIZZ_NAMES.get(platform, LIBSFIZZ_NAMES["linux"])
    folders = (bin_directory, lib_directory) if platform == "win32" else (lib_directory,)
    return tuple(folder / name for folder in folders for name in names)


def find_libsfizz(environ: dict[str, str] | None = None) -> Path | None:
    """The ZAPADA_LIBSFIZZ library if defined; otherwise the default installation's and, failing that, the one the
    system finds with ctypes.util.find_library."""
    configured = (os.environ if environ is None else environ).get(LIBSFIZZ_ENV)
    candidates = (Path(configured).expanduser(),) if configured else libsfizz_candidates()
    installed = next((candidate for candidate in candidates if candidate.is_file()), None)
    if installed is not None or configured:
        return installed
    system = ctypes.util.find_library("sfizz")
    return Path(system) if system else None


def load_library(path: Path) -> ctypes.CDLL:
    """Opens libsfizz and declares the signatures the app uses; raises CodedError if it cannot be opened."""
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
        "sfizz_set_num_voices": ([synth, ctypes.c_int], None),
        "sfizz_set_sample_quality": ([synth, ctypes.c_int, ctypes.c_int], None),
        "sfizz_send_note_on": ([synth, ctypes.c_int, ctypes.c_int, ctypes.c_int], None),
        "sfizz_send_note_off": ([synth, ctypes.c_int, ctypes.c_int, ctypes.c_int], None),
        "sfizz_send_cc": ([synth, ctypes.c_int, ctypes.c_int, ctypes.c_int], None),
        "sfizz_send_pitch_wheel": ([synth, ctypes.c_int, ctypes.c_int], None),
        "sfizz_set_tuning_frequency": ([synth, ctypes.c_float], None),
        "sfizz_render_block": ([synth, ctypes.POINTER(FLOAT_POINTER), ctypes.c_int, ctypes.c_int], None),
    }
    for name, (arguments, result) in signatures.items():
        function = getattr(library, name)
        function.argtypes = arguments
        function.restype = result
    return library


class SfizzSynth:
    """A sfizz synthesizer. The control calls (configure, load) come from a control thread; the event and render ones,
    from a single audio thread, as sfizz's documentation asks."""

    def __init__(self, library: ctypes.CDLL, sample_rate: int, block_frames: int) -> None:
        self._library = library
        self._handle = library.sfizz_create_synth()
        if not self._handle:
            raise CodedError("live-piano-load-failed", "sfizz_create_synth", path="")
        self.sample_rate = sample_rate
        self.block_frames = block_frames
        library.sfizz_set_sample_rate(self._handle, float(sample_rate))
        library.sfizz_set_samples_per_block(self._handle, block_frames)
        # Direct references: on the audio thread the attribute is not looked up in the library on every event.
        self._note_on = library.sfizz_send_note_on
        self._note_off = library.sfizz_send_note_off
        self._cc = library.sfizz_send_cc
        self._pitch_wheel = library.sfizz_send_pitch_wheel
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

    def send_pitch_wheel(self, delay: int, value: int) -> None:
        """The pitch wheel, from -8192 to 8191; the SFZ's bend_up and bend_down say how far it bends."""
        self._pitch_wheel(self._handle, delay, value)

    def set_tuning_frequency(self, hertz: float) -> None:
        """The frequency of A4 (440 Hz is the standard): every note sounds as much higher or lower as it differs."""
        self._library.sfizz_set_tuning_frequency(self._handle, float(hertz))

    def render_block(self, channels: ctypes.Array, frames: int) -> None:
        """Renders `frames` frames into the two channels of `channels` (pointers to preallocated floats)."""
        self._render(self._handle, channels, 2, frames)

    def close(self) -> None:
        if self._handle:
            self._library.sfizz_free(self._handle)
            self._handle = None
