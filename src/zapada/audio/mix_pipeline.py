"""Mixer pipeline: adds the tracks at the input position and passes them through ONE tempo and pitch stage.

In independent mode the stage is Signalsmith Stretch (speed and transposition separately); in coupled mode it is a soxr
resampling (speed drags the pitch, as on a turntable), without any stretching. Without Qt or a device: `read` returns
float32 stereo blocks and the audio output (audio/mix_output.py) asks for them from its callback.

The media position (the work sample that corresponds to the next frame delivered) comes from an anchor: the position at
the last jump or speed change plus what has been delivered since then times the speed. On a jump the stage is reset
and primed with the audio that follows, so the output is aligned with the requested sample. The A-B loop is resolved
at the input (the stage is not reset on returning to A, so the loop does not cut) and in the media position."""
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

import numpy as np

from zapada.audio.audio_output import is_null_output
from zapada.audio.equalizer import EqChain, EqualizerBank
from zapada.audio.mix_state import base_term
from zapada.audio.read_ahead import JUMP_HEAD, LOOP_HEAD, ReadAhead
from zapada.audio.stretch import StreamingStretcher
from zapada.audio.track_mix import GAIN_RAMP_SECONDS, StemSource, render_block

MIN_SPEED = 0.25
MAX_SPEED = 2.0
SEEK_FADE_SECONDS = 0.005
INPUT_BLOCK_FRAMES = 1024
CHANNELS = 2
RESAMPLE_QUALITY = "VHQ"


def clamp_speed(speed: float) -> float:
    return max(MIN_SPEED, min(MAX_SPEED, speed))


def pitch_scale(semitones: float) -> float:
    return 2.0 ** (semitones / 12.0)


def mix_speed(user_speed: float, pitch_semitones: float, is_coupled: bool) -> float:
    """Real speed of the mix: the user's, or the one that comes from the transposition in coupled mode."""
    return pitch_scale(pitch_semitones) if is_coupled else clamp_speed(user_speed)


def attach_read_ahead(sources: Iterable[StemSource], sample_rate: int) -> ReadAhead:
    """Starts the read-ahead of the tracks and points each one at its decoded frames; in real time unless the output
    is the null one (the tests)."""
    read_ahead = ReadAhead(sources, sample_rate, is_realtime=not is_null_output())
    for source in sources:
        source.read_ahead = read_ahead.buffers[source.name]
    read_ahead.start()
    return read_ahead


def detach_read_ahead(pipeline: MixPipeline | ProxyPipeline) -> None:
    """Stops the read-ahead of a pipeline, before its files close."""
    if pipeline.read_ahead is not None:
        pipeline.read_ahead.close()
        pipeline.read_ahead = None


def apply_fade_in(block: np.ndarray, frames_left: int, fade_frames: int) -> int:
    """Input ramp after a jump: applies what is left of the ramp to the block and returns what is still left."""
    if frames_left <= 0:
        return 0
    count = min(frames_left, block.shape[1])
    done = fade_frames - frames_left
    block[:, :count] *= (np.arange(done, done + count, dtype=np.float32) / fade_frames)
    return frames_left - count


class StretchStage:
    """Independent mode: Signalsmith Stretch, speed and transposition separately."""

    def __init__(self, sample_rate: int, speed: float, pitch_semitones: float) -> None:
        self._stretcher = StreamingStretcher(sample_rate, CHANNELS, speed, pitch_semitones)

    def restart(self) -> None:
        """Clean start at the next frame fed: the stretcher primes itself with real audio, so its output is aligned
        with that frame."""
        self._stretcher.restart()

    def set_audio(self, speed: float, pitch_semitones: float) -> None:
        self._stretcher.set_speed(speed)
        self._stretcher.set_semitones(pitch_semitones)

    def wanted_input(self) -> int:
        return self._stretcher.wanted_input(INPUT_BLOCK_FRAMES)

    def feed(self, block: np.ndarray, is_final: bool = False) -> None:
        self._stretcher.feed(block, is_final=is_final)

    def available(self) -> int:
        return self._stretcher.available_frames()

    def take(self, frames: int) -> np.ndarray:
        return self._stretcher.retrieve(frames)

    def close(self) -> None:
        self._stretcher.close()


class ResampleStage:
    """Coupled mode: soxr resampling of very high quality; without stretching, the pitch follows the speed."""

    def __init__(self, sample_rate: int, speed: float) -> None:
        self._sample_rate = sample_rate
        self._speed = speed
        self._stream = None
        self._pending = np.zeros((CHANNELS, 0), dtype=np.float32)
        self.restart()

    def restart(self) -> None:
        import soxr

        self._stream = soxr.ResampleStream(self._sample_rate * self._speed, self._sample_rate, CHANNELS,
                                           dtype="float32", quality=RESAMPLE_QUALITY)
        self._pending = np.zeros((CHANNELS, 0), dtype=np.float32)

    def wanted_input(self) -> int:
        return INPUT_BLOCK_FRAMES

    def feed(self, block: np.ndarray, is_final: bool = False) -> None:
        resampled = self._stream.resample_chunk(np.ascontiguousarray(block.T), last=is_final)
        if len(resampled):
            self._pending = np.concatenate([self._pending, resampled.T], axis=1)

    def available(self) -> int:
        return self._pending.shape[1]

    def take(self, frames: int) -> np.ndarray:
        out, self._pending = self._pending[:, :frames], self._pending[:, frames:]
        return out

    def close(self) -> None:
        self._stream = None


class MixPipeline:
    """Mixes and stretches continuously; the media time comes from the samples that were delivered."""

    def __init__(self, sources: dict[str, StemSource], sample_rate: int, total_frames: int,
                 speed: float = 1.0, pitch_semitones: float = 0, is_coupled: bool = False,
                 gains: dict[str, float] | None = None, meter_gains: dict[str, float] | None = None,
                 pans: dict[str, float] | None = None, eqs: dict[str, EqChain] | None = None) -> None:
        self.sources = sources
        self.sample_rate = sample_rate
        self.total_frames = total_frames
        self.user_speed = clamp_speed(speed)
        self.pitch_semitones = pitch_semitones
        self.is_coupled = is_coupled
        # The initial gains apply from the first sample, without a ramp.
        self.gains = {name: 1.0 if gains is None and name in sources else float((gains or {}).get(name, 0.0))
                      for name in self._term_names(sources, gains)}
        self.meter_gains = dict(meter_gains or {})
        self.pans = {name: float((pans or {}).get(name, 0.0)) for name in self._term_names(sources, gains)}
        self.equalizers = EqualizerBank(sample_rate)
        self.equalizers.set_chains(eqs)
        self._previous_gains: dict[str, float] | None = None
        self._previous_pans: dict[str, float] | None = None
        self._ramp_frames = max(1, int(GAIN_RAMP_SECONDS * sample_rate))
        self._fade_frames = max(1, int(SEEK_FADE_SECONDS * sample_rate))
        self._peaks: dict[str, tuple[float, float]] = {}
        self._loop: tuple[int, int] | None = None
        self._is_loop_armed = False
        self._input_frame = 0
        self._is_flushed = False
        self._anchor_media = 0.0
        self._anchor_output = 0
        self._delivered_frames = 0
        self._fade_frames_left = 0
        self._stage = self._build_stage()
        self.read_ahead: ReadAhead | None = None

    @property
    def speed(self) -> float:
        """Real speed of the mix: the user's, or the one that comes from the transposition in coupled mode."""
        return mix_speed(self.user_speed, self.pitch_semitones, self.is_coupled)

    def _build_stage(self) -> StretchStage | ResampleStage:
        if self.is_coupled:
            return ResampleStage(self.sample_rate, self.speed)
        return StretchStage(self.sample_rate, self.speed, self.pitch_semitones)

    def close(self) -> None:
        detach_read_ahead(self)
        self._stage.close()
        for source in self.sources.values():
            source.close()

    def start_read_ahead(self) -> None:
        """Live playback: the tracks are decoded ahead in a thread of their own (zapada.audio.read_ahead)."""
        self.read_ahead = attach_read_ahead(self.sources.values(), self.sample_rate)

    def prefetch_jump(self, frame: int) -> None:
        """Decodes the tracks at a jump target before the jump reaches the audio callback."""
        if self.read_ahead is not None:
            self.read_ahead.load_head(JUMP_HEAD, max(0, min(frame, self.total_frames)))

    def prefetch_loop(self, start_frame: int | None) -> None:
        """Decodes the tracks at A of the loop (None: no loop), where every lap goes back."""
        if self.read_ahead is not None:
            self.read_ahead.load_head(LOOP_HEAD, start_frame)

    @staticmethod
    def _term_names(sources: dict[str, StemSource], gains: dict[str, float] | None) -> list[str]:
        """The sources and, only if the mix brings them, their base terms (`base_term`)."""
        return [*sources, *(base_term(name) for name in sources if gains is not None and base_term(name) in gains)]

    def set_gains(self, gains: dict[str, float], meter_gains: dict[str, float] | None = None,
                  pans: dict[str, float] | None = None, eqs: dict[str, EqChain] | None = None) -> None:
        """Effective gains of each track (from mix_state.source_gains), for the curated units' meters the gain they
        are heard with (mix_state.meter_gains), the pan (mix_state.source_pans) and the equalizer
        (mix_state.source_eqs) of each track. They are ramped on the next block."""
        self._previous_gains = dict(self.gains)
        self._previous_pans = dict(self.pans)
        self.gains = {name: float(gains.get(name, 0.0)) for name in self._term_names(self.sources, gains)}
        self.pans = {name: float((pans or {}).get(name, 0.0)) for name in self._term_names(self.sources, gains)}
        self.meter_gains = dict(meter_gains or {})
        self.equalizers.set_chains(eqs, is_ramped=True)

    def set_audio(self, speed: float, pitch_semitones: float, is_coupled: bool) -> None:
        """Speed, transposition and mode. In independent mode the stretch changes live; going from one mode to the
        other, or changing the coupled speed, rebuilds the stage from the current position (with the input ramp)."""
        position = self.media_frame()
        is_rebuilt = is_coupled != self.is_coupled or (is_coupled and pitch_semitones != self.pitch_semitones)
        self.user_speed = clamp_speed(speed)
        self.pitch_semitones = pitch_semitones
        self.is_coupled = is_coupled
        if is_rebuilt:
            self._stage.close()
            self._stage = self._build_stage()
            self.seek(round(position))
            return
        self._stage.set_audio(self.speed, pitch_semitones)
        self._reanchor(position)

    def set_speed(self, speed: float) -> None:
        self.set_audio(speed, self.pitch_semitones, self.is_coupled)

    def set_loop(self, start_frame: int | None, end_frame: int | None) -> None:
        """A-B loop in work samples (None removes it). As in mpv, it returns to A only if playback is before B; if the
        input already passed B (what is inside the stretcher), it returns to A right away."""
        position = self.media_frame()
        bounds = None
        if start_frame is not None and end_frame is not None:
            bounds = (max(0, start_frame), min(end_frame, self.total_frames))
        self._loop = bounds if bounds is not None and bounds[1] > bounds[0] else None
        self._reanchor(position)
        self._arm_loop(position)
        if self._is_loop_armed and self._input_frame >= self._loop[1]:
            self._input_frame = self._loop[0]

    def _arm_loop(self, position: float) -> None:
        self._is_loop_armed = self._loop is not None and position < self._loop[1]

    def _reanchor(self, position: float) -> None:
        self._anchor_media = position
        self._anchor_output = self._delivered_frames

    def seek(self, frame: int) -> None:
        """Seek: all the tracks jump to the same sample and the stage starts anew (without leftovers from the old
        stretch)."""
        self._input_frame = max(0, min(frame, self.total_frames))
        self._delivered_frames = 0
        self._reanchor(float(self._input_frame))
        self._arm_loop(float(self._input_frame))
        self._stage.restart()
        self._is_flushed = False
        self._fade_frames_left = self._fade_frames

    def media_frame(self) -> float:
        """Work sample that corresponds to the next frame delivered."""
        position = self._anchor_media + (self._delivered_frames - self._anchor_output) * self.speed
        return min(float(self.total_frames), self.fold_into_loop(position))

    def fold_into_loop(self, position: float) -> float:
        """The work sample a position past B of the armed loop stands for (it went back to A); any other, unchanged."""
        if self._is_loop_armed and position >= self._loop[1]:
            start, end = self._loop
            return start + (position - start) % (end - start)
        return position

    def take_peaks(self) -> dict[str, tuple[float, float]]:
        """Peak of each track, per channel (left, right), since the last reading (for the meters)."""
        peaks, self._peaks = self._peaks, {}
        return peaks

    def _feed_next_block(self) -> None:
        end = self._loop[1] if self._is_loop_armed else self.total_frames
        count = min(self._stage.wanted_input(), end - self._input_frame)
        block = render_block(self.sources, self.gains, self._input_frame, count,
                             previous_gains=self._previous_gains, ramp_frames=self._ramp_frames, peaks=self._peaks,
                             meter_gains=self.meter_gains, pans=self.pans, previous_pans=self._previous_pans,
                             equalizers=self.equalizers)
        self._previous_gains = None
        self._previous_pans = None
        self._stage.feed(block)
        self._input_frame += count
        if self._is_loop_armed and self._input_frame >= self._loop[1]:
            self._input_frame = self._loop[0]

    def read(self, frame_count: int) -> np.ndarray:
        """Next `frame_count` stereo (2, n) float32 frames; at the end of the work, silence."""
        while self._stage.available() < frame_count and not self._is_flushed:
            if self._input_frame >= self.total_frames:
                self._stage.feed(np.zeros((CHANNELS, 0), dtype=np.float32), is_final=True)
                self._is_flushed = True
                break
            self._feed_next_block()
        available = min(frame_count, self._stage.available())
        out = np.zeros((CHANNELS, frame_count), dtype=np.float32)
        if available:
            out[:, :available] = self._stage.take(available)
        self._delivered_frames += available
        self._fade_frames_left = apply_fade_in(out, self._fade_frames_left, self._fade_frames)
        return out

    def is_finished(self) -> bool:
        """Everything already came out: the input reached the end and the stage has nothing more."""
        return self._is_flushed and self._stage.available() == 0


class ProxyPipeline:
    """Plays the Optimize proxy: the mix already stretched to `proxy_speed`, so the cost is reading a file. The
    proxy's frame p is the work's sample p * proxy_speed; the A-B loop is resolved at that scale."""

    def __init__(self, path: Path, sample_rate: int, total_frames: int, proxy_speed: float) -> None:
        self._source = StemSource("proxy", path, sample_rate)
        self.sample_rate = sample_rate
        self.total_frames = total_frames
        self.speed = proxy_speed
        self._frame = 0
        self._loop: tuple[int, int] | None = None
        self._is_loop_armed = False
        self._fade_frames = max(1, int(SEEK_FADE_SECONDS * sample_rate))
        self._fade_frames_left = 0
        self.read_ahead: ReadAhead | None = None

    def close(self) -> None:
        detach_read_ahead(self)
        self._source.close()

    def start_read_ahead(self) -> None:
        self.read_ahead = attach_read_ahead([self._source], self.sample_rate)

    def prefetch_jump(self, frame: int) -> None:
        if self.read_ahead is not None:
            self.read_ahead.load_head(JUMP_HEAD, max(0, min(round(frame / self.speed), self._source.frames)))

    def prefetch_loop(self, start_frame: int | None) -> None:
        if self.read_ahead is not None:
            self.read_ahead.load_head(LOOP_HEAD, None if start_frame is None else round(start_frame / self.speed))

    def media_frame(self) -> float:
        return min(float(self.total_frames), self._frame * self.speed)

    def fold_into_loop(self, position: float) -> float:
        """As MixPipeline.fold_into_loop, with the loop taken from the proxy's frames to the work's samples."""
        if not self._is_loop_armed:
            return position
        start, end = self._loop[0] * self.speed, self._loop[1] * self.speed
        return start + (position - start) % (end - start) if position >= end else position

    def seek(self, frame: int) -> None:
        self._frame = max(0, min(round(frame / self.speed), self._source.frames))
        self._is_loop_armed = self._loop is not None and self._frame < self._loop[1]
        self._fade_frames_left = self._fade_frames

    def set_loop(self, start_frame: int | None, end_frame: int | None) -> None:
        bounds = None
        if start_frame is not None and end_frame is not None:
            bounds = (round(start_frame / self.speed), round(min(end_frame, self.total_frames) / self.speed))
        self._loop = bounds if bounds is not None and bounds[1] > bounds[0] else None
        self._is_loop_armed = self._loop is not None and self._frame < self._loop[1]

    def take_peaks(self) -> dict[str, tuple[float, float]]:
        return {}

    def read(self, frame_count: int) -> np.ndarray:
        out = np.zeros((CHANNELS, frame_count), dtype=np.float32)
        done = 0
        while done < frame_count:
            end = self._loop[1] if self._is_loop_armed else self._source.frames
            count = min(frame_count - done, end - self._frame)
            if count <= 0:
                if not self._is_loop_armed:
                    break
                self._frame = self._loop[0]
                continue
            out[:, done:done + count] = self._source.read(self._frame, count)
            self._frame += count
            done += count
        self._fade_frames_left = apply_fade_in(out, self._fade_frames_left, self._fade_frames)
        return out
