"""Real-time Rubber Band through ctypes (librubberband, the same library mpv uses). Only the R3 ("finer") engine with
the same options as the mpv filter in `app/player/pitch_speed.py`. Without Qt.

One instance serves the whole mixer: the stretching is applied once over the sum of the tracks."""
from __future__ import annotations

import ctypes
import ctypes.util
import os
import sys
from ctypes import POINTER, c_double, c_float, c_int, c_size_t, c_uint, c_void_p

from zapada.errors import CodedError

LIBRARY_ENV = "ZAPADA_LIBRUBBERBAND"
# Name of the shared library on each platform, if find_library does not find it.
LIBRARY_NAMES = {"linux": ("librubberband.so.3", "librubberband.so"),
                 "darwin": ("librubberband.3.dylib", "librubberband.dylib"),
                 "win32": ("rubberband.dll", "librubberband-3.dll")}
# Options from rubberband-c.h. The app's independent mode ones: R3, high pitch quality, laminar phase, shifted formants,
# mixed transients and standard window. ProcessRealTime is the continuous input mode.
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
# Stretchers open in this process: the mix has to use only one (TRK-06) and the tests verify it.
_open_count = 0


def open_stretcher_count() -> int:
    return _open_count


def library_candidates(environ: dict[str, str] | None = None, platform: str | None = None) -> list[str]:
    """What to try to open, in order: ZAPADA_LIBRUBBERBAND, what ctypes.util.find_library finds and the platform's
    names."""
    configured = (os.environ if environ is None else environ).get(LIBRARY_ENV)
    found = ctypes.util.find_library("rubberband")
    names = LIBRARY_NAMES.get(sys.platform if platform is None else platform, LIBRARY_NAMES["linux"])
    return [candidate for candidate in (configured, found, *names) if candidate]


def open_library() -> ctypes.CDLL:
    """Opens the first candidate the system loads; raises CodedError with the last one's error if none."""
    last_error: OSError | None = None
    for candidate in library_candidates():
        try:
            return ctypes.CDLL(candidate)
        except OSError as error:
            last_error = error
    raise CodedError("mix-stretch-unavailable", str(last_error))


def load_library() -> ctypes.CDLL:
    """Loads the library once and declares the signatures of the API the app uses; raises CodedError if it is
    missing."""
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
    """A continuous-input R3 stretcher with channels separated in float32 lists."""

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
        """Output frames to discard at the start so the output is aligned with the input."""
        return int(self._library.rubberband_get_start_delay(self._handle))

    def preferred_start_pad_frames(self) -> int:
        """Silence to deliver before the first sample so the start sounds clean."""
        return int(self._library.rubberband_get_preferred_start_pad(self._handle))

    def available_frames(self) -> int:
        """Frames ready to take out; the library's -1 (it finished and nothing is left) counts as 0."""
        return max(0, int(self._library.rubberband_available(self._handle)))

    def feed(self, block, is_final: bool = False) -> None:
        """Delivers a (channels, samples) float32 block; it must not exceed the stretcher's maximum sample."""
        frames = block.shape[1]
        for channel in range(self.channels):
            ctypes.memmove(self._input_scratch[channel], block[channel].ctypes.data, frames * 4)
        pointers = (POINTER(c_float) * self.channels)(*[ctypes.cast(buffer, POINTER(c_float))
                                                        for buffer in self._input_scratch])
        self._library.rubberband_process(self._handle, pointers, frames, 1 if is_final else 0)

    def retrieve(self, frames: int):
        """Takes out up to `frames` already stretched samples, in (channels, samples) shape; it may return fewer."""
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
