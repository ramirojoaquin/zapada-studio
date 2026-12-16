"""Mix of separated tracks: reading each track, adding them at the same instant and each one's level for the meters. The
gains (volume, M, S, Play along) come from `mix_state.source_gains`.

Without Qt. All the tracks are read with the same sample index, so a seek moves them together. The gain change is ramped
over a few milliseconds so an M, an S or a volume does not click."""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from zapada.audio.equalizer import EqualizerBank
from zapada.audio.mix_state import base_term
from zapada.audio.read_ahead import TrackBuffer
from zapada.errors import CodedError

# Ramp of the gain changes: short so the change is heard instantly, long so it does not click.
GAIN_RAMP_SECONDS = 0.01
# Frames each track decodes at once. Reading 512-blocks with one seek per call cost about 2.3 % of a core per track
# (measured with 14 tracks); with this buffer sequential reading does not decode again.
READ_CHUNK_FRAMES = 16384


class StemSource:
    """A FLAC or WAV track read in blocks. It goes past the end with silence; the rate must be the mix's.

    `stagger_frames` shortens the first block after a jump: with a different offset per track, each one decodes its next
    block in a different callback instead of all in the same one."""

    def __init__(self, name: str, path: Path, expected_sample_rate: int, stagger_frames: int = 0) -> None:
        import soundfile

        self.name = name
        self.path = path
        self._stagger_frames = stagger_frames
        try:
            self._file = soundfile.SoundFile(str(path), mode="r")
        except (OSError, RuntimeError) as error:
            raise CodedError("mix-stem-unreadable", str(error), path=str(path)) from error
        if self._file.samplerate != expected_sample_rate:
            raise CodedError("mix-stem-rate", f"{self._file.samplerate} Hz", path=str(path))
        self.channels = self._file.channels
        self.frames = self._file.frames
        self._buffer: np.ndarray | None = None
        self._buffer_start = 0
        self._buffer_end = 0
        # The decoded frames of the live mix (zapada.audio.read_ahead); None reads the file here, as the exports do.
        self.read_ahead: TrackBuffer | None = None

    def read(self, start_frame: int, frame_count: int) -> np.ndarray:
        """(2, n) float32 block from start_frame; if the track is mono, it duplicates it to stereo. What falls outside
        the file comes out as silence."""
        if self.read_ahead is not None:
            return self.read_ahead.read(start_frame, frame_count)
        out = np.zeros((2, frame_count), dtype=np.float32)
        if start_frame < 0 or start_frame >= self.frames or frame_count <= 0:
            return out
        end_frame = min(start_frame + frame_count, self.frames)
        if not self._is_buffered(start_frame, end_frame):
            is_sequential = self._buffer is not None and self._buffer_start <= start_frame <= self._buffer_end
            self._fill_buffer(start_frame, READ_CHUNK_FRAMES - (0 if is_sequential else self._stagger_frames))
        if not self._is_buffered(start_frame, end_frame):
            self._fill_buffer(start_frame, length=end_frame - start_frame)
        first = start_frame - self._buffer_start
        out[:, :end_frame - start_frame] = self._buffer[:, first:first + (end_frame - start_frame)]
        return out

    def _is_buffered(self, start_frame: int, end_frame: int) -> bool:
        return self._buffer is not None and self._buffer_start <= start_frame and end_frame <= self._buffer_end

    def _fill_buffer(self, start_frame: int, length: int = READ_CHUNK_FRAMES) -> None:
        length = min(length, self.frames - start_frame)
        self._file.seek(start_frame)
        block = self._file.read(length, dtype="float32", always_2d=True).T
        if self.channels == 1:
            block = np.vstack([block[0], block[0]])
        self._buffer = np.ascontiguousarray(block[:2])
        self._buffer_start = start_frame
        self._buffer_end = start_frame + self._buffer.shape[1]

    def decode_into(self, start_frame: int, out: np.ndarray) -> int:
        """Decodes frames from start_frame into `out` ((n, channels) float32, C-contiguous), without allocating;
        returns how many it decoded (fewer at the end of the file). Only the read-ahead calls it, with its lock."""
        self._file.seek(start_frame)
        return len(self._file.read(len(out), dtype="float32", always_2d=True, out=out))

    def close(self) -> None:
        self._file.close()


def open_sources(stem_paths: dict[str, str], sample_rate: int) -> dict[str, StemSource]:
    """Opens all the tracks or none: if one fails, it closes those already opened and propagates the error."""
    sources: dict[str, StemSource] = {}
    try:
        for index, (name, path) in enumerate(stem_paths.items()):
            stagger = index * READ_CHUNK_FRAMES // (2 * len(stem_paths))
            sources[name] = StemSource(name, Path(path), sample_rate, stagger)
    except CodedError:
        for source in sources.values():
            source.close()
        raise
    return sources


def pan_gains(pan: float, is_mono: bool) -> tuple[float, float]:
    """(left, right) gain of a track with pan `pan` from -1 (left) to 1 (right).

    Mono track: constant power law (L = root of 2 times cosine, R = root of 2 times sine, with an angle from 0 to 90
    degrees); the power L squared plus R squared is 2 along the whole travel, and at the center both channels are 1,
    so a pan at 0 does not change the mix. Stereo track: balance, the opposite side's channel goes down with the
    cosine and the same side's stays at 1."""
    pan = max(-1.0, min(1.0, pan))
    if is_mono:
        angle = (pan + 1.0) * math.pi / 4.0
        return math.sqrt(2.0) * math.cos(angle), math.sqrt(2.0) * math.sin(angle)
    reduction = math.cos(abs(pan) * math.pi / 2.0)
    return (1.0, reduction) if pan < 0.0 else (reduction, 1.0)


def _terms(sources: dict[str, StemSource]) -> list[tuple[str, StemSource, bool]]:
    """The mix's terms: each source and, apart, the one that subtracts a curated source's base (`base_term`)."""
    return [term for name, source in sources.items()
            for term in ((name, source, False), (base_term(name), source, True))]


def render_block(sources: dict[str, StemSource], gains: dict[str, float], start_frame: int, frame_count: int,
                 previous_gains: dict[str, float] | None = None, ramp_frames: int = 0,
                 peaks: dict[str, tuple[float, float]] | None = None, meter_gains: dict[str, float] | None = None,
                 pans: dict[str, float] | None = None, previous_pans: dict[str, float] | None = None,
                 equalizers: EqualizerBank | None = None) -> np.ndarray:
    """Sum of the tracks in [start_frame, start_frame + frame_count). If there are previous gains or pans, each
    channel of each track is ramped from the previous value to the new one over ramp_frames samples and the rest of
    the block stays at the new one. A negative gain subtracts the track (a curated unit that goes quiet inside
    Others). `pans` is each track's pan (`pan_gains`); without it, or at 0, the track sounds centered. With `peaks`,
    it stores there the peak of each channel (left, right) of each track that is read, the maximum between what it had
    and this block, already with its gain and pan or, if it is in `meter_gains`, with the gain it is heard with (that
    of a curated unit, which sounds by difference). A silent track in `meter_gains` is read only for its meter: the
    stems while the original audio sounds in their place. With `equalizers`, each track is equalized as soon as it is
    read (before the peaks, the gain and the pan), with the same code in the live mix, the proxy and the export."""
    mix = np.zeros((2, frame_count), dtype=np.float32)
    # One work buffer for the whole block, whatever the number of tracks: each track is scaled into it and added.
    scaled = np.empty((2, frame_count), dtype=np.float32)
    envelope: np.ndarray | None = None
    if (previous_gains is None and previous_pans is None) or ramp_frames <= 0:
        ramp_frames = 0
    for name, source, is_base_term in _terms(sources):
        target = gains.get(name, 0.0)
        before = previous_gains.get(name, target) if previous_gains is not None else target
        is_heard = target != 0.0 or before != 0.0
        is_metered = peaks is not None and not is_base_term and bool(meter_gains) and meter_gains.get(name, 0.0) != 0.0
        if not is_heard and not is_metered:
            continue
        pan_target = pans.get(name, 0.0) if pans is not None else 0.0
        pan_before = previous_pans.get(name, pan_target) if previous_pans is not None else pan_target
        is_mono = source.channels == 1
        left_target, right_target = pan_gains(pan_target, is_mono)
        left_before, right_before = pan_gains(pan_before, is_mono)
        block = source.read(start_frame, frame_count)
        if equalizers is not None:
            block = equalizers.process(name, block, start_frame, ramp_frames)
        if (before == target and pan_before == pan_target) or ramp_frames == 0:
            np.multiply(block[0], target * left_target, out=scaled[0])
            np.multiply(block[1], target * right_target, out=scaled[1])
        else:
            if envelope is None:
                envelope = np.empty((2, frame_count), dtype=np.float32)
            ramp_length = min(ramp_frames, frame_count)
            envelope[0, :ramp_length] = np.linspace(before * left_before, target * left_target, ramp_length)
            envelope[1, :ramp_length] = np.linspace(before * right_before, target * right_target, ramp_length)
            envelope[0, ramp_length:] = target * left_target
            envelope[1, ramp_length:] = target * right_target
            np.multiply(block, envelope, out=scaled)
        if is_heard:
            mix += scaled
        if peaks is not None and frame_count > 0 and not is_base_term:
            if meter_gains and name in meter_gains:
                scale_left = scale_right = abs(meter_gains[name])
                scale_left *= left_target
                scale_right *= right_target
            else:
                scale_left = max(abs(before * left_before), abs(target * left_target))
                scale_right = max(abs(before * right_before), abs(target * right_target))
            peak_left, peak_right = np.abs(block).max(axis=1)
            old_left, old_right = peaks.get(name, (0.0, 0.0))
            peaks[name] = (max(old_left, float(peak_left) * scale_left),
                           max(old_right, float(peak_right) * scale_right))
    return mix


def track_levels(source_peaks: dict[str, tuple[float, float]],
                 children_of: dict[str, list[str]]) -> dict[str, tuple[float, float]]:
    """Level of each track for the meters, from 0 to 1 per channel (left, right): the peak of its file, and for a
    mother that sounds through its daughters, the greatest of them in each channel."""
    levels = {name: (min(1.0, left), min(1.0, right)) for name, (left, right) in source_peaks.items()}
    for parent, children in children_of.items():
        if levels.get(parent, (0.0, 0.0)) == (0.0, 0.0):
            levels[parent] = (max((levels.get(child, (0.0, 0.0))[0] for child in children), default=0.0),
                              max((levels.get(child, (0.0, 0.0))[1] for child in children), default=0.0))
    return levels
