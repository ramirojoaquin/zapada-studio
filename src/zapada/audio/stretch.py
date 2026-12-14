"""Signalsmith Stretch through ctypes (the zapada-stretch library built from native/stretch): pitch and tempo in
streaming, without Qt.

One instance serves the whole mixer: the stretching is applied once over the sum of the tracks. Its startup latency is
compensated with a pre-roll of real audio, so the first frame that comes out is the first frame that went in."""
from __future__ import annotations

import ctypes
import ctypes.util
import os
import sys
from ctypes import POINTER, c_char_p, c_double, c_float, c_int, c_void_p
from pathlib import Path

import numpy as np

from zapada.errors import CodedError
from zapada.runtime import locations

LIBRARY_ENV = "ZAPADA_LIBSTRETCH"
LIBRARY_STEM = "zapada-stretch"
# File name of the library on each platform (as the CMake build in native/stretch leaves it).
LIBRARY_NAMES = {"linux": "libzapada-stretch.so", "darwin": "libzapada-stretch.dylib", "win32": "zapada-stretch.dll"}
# Where `zapada-studio build-stretch` leaves it in a checkout.
CHECKOUT_BUILD_DIR = Path(__file__).resolve().parents[3] / "native" / "stretch" / "build"
FLOAT_POINTER = POINTER(c_float)

_library: ctypes.CDLL | None = None


def library_file_name(platform: str | None = None) -> str:
    platform = sys.platform if platform is None else platform
    return LIBRARY_NAMES.get("linux" if platform.startswith("linux") else platform, LIBRARY_NAMES["linux"])


def library_candidates(environ: dict[str, str] | None = None, platform: str | None = None,
                       lib_directory: Path | None = None) -> list[str]:
    """What to try to open, in order: ZAPADA_LIBSTRETCH (the installed app sets it to the bundled file), the libraries
    folder of zapada.runtime.locations, the build folder of a checkout and what ctypes.util.find_library finds."""
    configured = (os.environ if environ is None else environ).get(LIBRARY_ENV)
    name = library_file_name(platform)
    lib_directory = locations.lib_dir() if lib_directory is None else lib_directory
    found = ctypes.util.find_library(LIBRARY_STEM)
    candidates = [configured, str(lib_directory / name), str(CHECKOUT_BUILD_DIR / name), found]
    return [candidate for candidate in candidates if candidate]


def open_library() -> ctypes.CDLL:
    """Opens the first candidate that exists and loads; raises CodedError with the reason if none."""
    errors = []
    for candidate in library_candidates():
        if os.sep in candidate and not Path(candidate).is_file():
            errors.append(f"{candidate}: not found")
            continue
        try:
            return ctypes.CDLL(candidate)
        except OSError as error:
            errors.append(f"{candidate}: {error}")
    raise CodedError("mix-stretch-unavailable", "; ".join(errors))


def load_library() -> ctypes.CDLL:
    """Loads the library once and declares the signatures of its API; raises CodedError if it is missing."""
    global _library
    if _library is not None:
        return _library
    library = open_library()
    library.zapada_stretch_version.restype = c_char_p
    library.zapada_stretch_version.argtypes = []
    library.zapada_stretch_create.restype = c_void_p
    library.zapada_stretch_create.argtypes = [c_int, c_double]
    library.zapada_stretch_destroy.argtypes = [c_void_p]
    library.zapada_stretch_reset.argtypes = [c_void_p]
    library.zapada_stretch_set_transpose_semitones.argtypes = [c_void_p, c_double]
    for name in ("zapada_stretch_input_latency", "zapada_stretch_output_latency"):
        getattr(library, name).restype = c_int
        getattr(library, name).argtypes = [c_void_p]
    library.zapada_stretch_output_seek_length.restype = c_int
    library.zapada_stretch_output_seek_length.argtypes = [c_void_p, c_double]
    library.zapada_stretch_output_seek.argtypes = [c_void_p, FLOAT_POINTER, c_int]
    library.zapada_stretch_process.argtypes = [c_void_p, FLOAT_POINTER, c_int, FLOAT_POINTER, c_int]
    library.zapada_stretch_flush.argtypes = [c_void_p, FLOAT_POINTER, c_int, c_double]
    _library = library
    return library


def library_version() -> str:
    return load_library().zapada_stretch_version().decode()


def planar(block: np.ndarray) -> np.ndarray:
    """The (channels, frames) block as contiguous float32, the layout the library reads."""
    return np.ascontiguousarray(block, dtype=np.float32)


def float_pointer(array: np.ndarray):
    return array.ctypes.data_as(FLOAT_POINTER)


class StreamingStretcher:
    """Continuous pitch and tempo: every block fed comes out stretched by the speed of that moment, aligned with the
    input from the first frame after `restart`.

    `restart` starts a stretch at the next frame fed (a jump): the first `pre-roll` frames only fill the analysis and
    the output starts with them. `feed` turns input into output at the current speed, keeping the fraction of a frame
    for the next block; `feed(..., is_final=True)` also takes out what the latency still holds."""

    def __init__(self, sample_rate: int, channels: int, speed: float = 1.0, semitones: float = 0.0) -> None:
        self._library = load_library()
        self.channels = channels
        self._handle = self._library.zapada_stretch_create(channels, float(sample_rate))
        if not self._handle:
            raise CodedError("mix-stretch-unavailable", "zapada_stretch_create returned null")
        self.speed = speed
        self.set_semitones(semitones)
        self._input_latency = int(self._library.zapada_stretch_input_latency(self._handle))
        self._output_latency = int(self._library.zapada_stretch_output_latency(self._handle))
        self._pre_roll = np.zeros((channels, 0), dtype=np.float32)
        self._pre_roll_frames = 0
        self._input_carry = 0.0
        self._pending = np.zeros((channels, 0), dtype=np.float32)
        self.restart()

    def set_speed(self, speed: float) -> None:
        self.speed = speed

    def set_semitones(self, semitones: float) -> None:
        """Transposition in semitones; the fraction carries the cents."""
        self._library.zapada_stretch_set_transpose_semitones(self._handle, float(semitones))

    def pre_roll_frames(self) -> int:
        """Input frames a restart needs before the first output frame, at the current speed."""
        return int(self._library.zapada_stretch_output_seek_length(self._handle, self.speed))

    def restart(self) -> None:
        self._library.zapada_stretch_reset(self._handle)
        self._pre_roll_frames = self.pre_roll_frames()
        self._pre_roll = np.zeros((self.channels, 0), dtype=np.float32)
        self._input_carry = 0.0
        self._pending = np.zeros((self.channels, 0), dtype=np.float32)

    def is_priming(self) -> bool:
        return self._pre_roll_frames > 0

    def wanted_input(self, block_frames: int) -> int:
        """Frames to feed next: what the pre-roll still lacks (at most `block_frames`), or a block."""
        missing = self._pre_roll_frames - self._pre_roll.shape[1]
        return max(1, min(missing, block_frames)) if self.is_priming() else block_frames

    def feed(self, block: np.ndarray, is_final: bool = False) -> None:
        """Delivers a (channels, frames) float32 block of input."""
        if self.is_priming():
            self._pre_roll = np.concatenate([self._pre_roll, block], axis=1)
            if self._pre_roll.shape[1] < self._pre_roll_frames and not is_final:
                return
            block = self._start_from_pre_roll()
        if block.shape[1]:
            self._process(block)
        if is_final:
            self._flush()

    def _start_from_pre_roll(self) -> np.ndarray:
        """Primes the stretch with the pre-roll (zero-padded if the input ended first); returns the surplus input."""
        frames = self._pre_roll_frames
        received = self._pre_roll.shape[1]
        seek = np.zeros((self.channels, frames), dtype=np.float32)
        seek[:, :min(received, frames)] = self._pre_roll[:, :frames]
        self._library.zapada_stretch_output_seek(self._handle, float_pointer(seek), frames)
        # Input that is really silence (the end came first) does not count: it must not come out as output.
        self._input_carry = float(min(received, frames) - frames)
        surplus = self._pre_roll[:, frames:]
        self._pre_roll = np.zeros((self.channels, 0), dtype=np.float32)
        self._pre_roll_frames = 0
        return surplus

    def _process(self, block: np.ndarray) -> None:
        frames = block.shape[1]
        output_frames = max(0, int((self._input_carry + frames) / self.speed))
        self._input_carry += frames - output_frames * self.speed
        block = planar(block)
        out = np.empty((self.channels, output_frames), dtype=np.float32)
        self._library.zapada_stretch_process(self._handle, float_pointer(block), frames, float_pointer(out),
                                             output_frames)
        self._append(out)

    def _flush(self) -> None:
        """What the latency holds: the input still in the analysis plus the output not yet delivered."""
        output_frames = round((self._input_latency + self._input_carry) / self.speed) + self._output_latency
        output_frames = max(0, output_frames)
        out = np.zeros((self.channels, output_frames), dtype=np.float32)
        if output_frames:
            self._library.zapada_stretch_flush(self._handle, float_pointer(out), output_frames, self.speed)
        self._input_carry = 0.0
        self._append(out)

    def _append(self, out: np.ndarray) -> None:
        if out.shape[1]:
            self._pending = np.concatenate([self._pending, out], axis=1) if self._pending.shape[1] else out

    def available_frames(self) -> int:
        return self._pending.shape[1]

    def retrieve(self, frames: int) -> np.ndarray:
        """Takes out up to `frames` stretched frames, (channels, frames)."""
        out, self._pending = self._pending[:, :frames], self._pending[:, frames:]
        return out

    def close(self) -> None:
        if self._handle:
            self._library.zapada_stretch_destroy(self._handle)
            self._handle = None
