"""Real-time piano: turns a source's notes into events and plays them with sfizz on the audio thread, at the playback
clock's position. At speed s the events are spaced 1/s apart in real time: lowering the speed plays the same samples
later, without stretching the audio. Without Qt; the app wraps it in zapada.app.player.live_piano.

Threads: the interface leaves orders in a queue (collections.deque, append and popleft are atomic) and the audio
thread takes them at the start of each block; the clock state arrives as an immutable object that is replaced whole.
The buffers are allocated once; per block only the events that fall in it are walked."""
from __future__ import annotations

import ctypes
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Protocol

import numpy as np

from zapada.audio.audio_output import SAMPLE_RATE
from zapada.audio.sfizz_library import ALL_SOUND_OFF_CONTROLLER, FLOAT_POINTER, SUSTAIN_CONTROLLER

BLOCK_FRAMES = 256
DEFAULT_VELOCITY = 80
PEDAL_DOWN = 127
PEDAL_UP = 0
# Order within the same instant: first notes are released, then the pedal, then the pitch bend of a glide, and last
# the new notes (a repeated note sounds again, a pedal change on the attack does not eat the note and a note a glide
# arrives at starts with its own bend).
EVENT_NOTE_OFF = 0
EVENT_PEDAL = 1
EVENT_BEND = 2
EVENT_NOTE_ON = 3
# If the position goes back more than this or forward more than this relative to what was already played, it is a jump
# (seek, source change): the notes are cut and it continues from there without playing what was skipped. Below that,
# they are clock corrections.
BACKWARD_TOLERANCE_SECONDS = 0.05
FORWARD_JUMP_SECONDS = 0.25
# sfizz leaves the open piano about 15 dB below the maximum, and the rendered WAV comes out normalized to -1 dBFS: this
# factor (+8 dB) brings the peak level of the two paths closer and leaves headroom for dense passages (the final clip
# protects).
LIVE_OUTPUT_GAIN = 2.5
LOWEST_MIDI_NOTE = 0
HIGHEST_MIDI_NOTE = 127


class LiveSynth(Protocol):
    def send_note_on(self, delay: int, note: int, velocity: int) -> None: ...
    def send_note_off(self, delay: int, note: int) -> None: ...
    def send_cc(self, delay: int, controller: int, value: int) -> None: ...
    def send_pitch_wheel(self, delay: int, value: int) -> None: ...
    def render_block(self, channels: ctypes.Array, frames: int) -> None: ...
    def set_tuning_frequency(self, hertz: float) -> None: ...


class ClockSource(Protocol):
    """What the piano reads from the playback clock (PlaybackClock): an immutable state and the duration."""

    duration: float

    def state(self): ...


@dataclass(frozen=True)
class PianoEvents:
    """A source's events sorted by (time, type): EVENT_* type, value (pitch, the pedal's 0/127 or the pitch wheel's
    -8192 to 8191) and MIDI velocity. The pedal spans and the bends are kept apart too, to know whether the pedal is
    down and how much the pitch is bent at any instant."""

    times: np.ndarray
    kinds: np.ndarray
    values: np.ndarray
    velocities: np.ndarray
    pedal_starts: np.ndarray
    pedal_ends: np.ndarray
    bend_times: np.ndarray = field(default_factory=lambda: np.zeros(0))
    bend_values: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))

    def __len__(self) -> int:
        return len(self.times)

    def is_pedal_down(self, position: float) -> bool:
        index = int(np.searchsorted(self.pedal_starts, position, side="right")) - 1
        return index >= 0 and position < float(self.pedal_ends[index])

    def bend_at(self, position: float) -> int:
        """The pitch wheel value in force at `position` (0 before the first bend)."""
        index = int(np.searchsorted(self.bend_times, position, side="right")) - 1
        return int(self.bend_values[index]) if index >= 0 else 0


def build_piano_events(starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray, velocities: np.ndarray,
                       pedal: list[dict], bends: tuple[np.ndarray, np.ndarray] | None = None) -> PianoEvents:
    """Events of the notes (velocity 0 is unknown and sounds at DEFAULT_VELOCITY), of the sustain pedal and of the
    pitch bend of the glides (`bends`: times and pitch wheel values, notes_io.bend_value)."""
    count = len(starts)
    note_velocities = np.where(velocities > 0, np.clip(velocities, 1, 127), DEFAULT_VELOCITY).astype(np.int16)
    spans = sorted((float(span["start"]), float(span["end"])) for span in pedal)
    pedal_starts = np.array([span[0] for span in spans], dtype=np.float64)
    pedal_ends = np.array([span[1] for span in spans], dtype=np.float64)
    times = np.concatenate([starts, np.maximum(ends, starts), pedal_starts, pedal_ends]).astype(np.float64)
    kinds = np.concatenate([np.full(count, EVENT_NOTE_ON), np.full(count, EVENT_NOTE_OFF),
                            np.full(len(spans) * 2, EVENT_PEDAL)]).astype(np.int8)
    values = np.concatenate([pitches, pitches, np.full(len(spans), PEDAL_DOWN),
                             np.full(len(spans), PEDAL_UP)]).astype(np.int16)
    event_velocities = np.concatenate([note_velocities, np.zeros(count + len(spans) * 2)]).astype(np.int16)
    bend_times, bend_values = (np.zeros(0), np.zeros(0, dtype=np.int16)) if bends is None else bends
    bend_times = np.asarray(bend_times, dtype=np.float64)
    bend_values = np.asarray(bend_values, dtype=np.int16)
    times = np.concatenate([times, bend_times])
    kinds = np.concatenate([kinds, np.full(len(bend_times), EVENT_BEND, dtype=np.int8)])
    values = np.concatenate([values, bend_values]).astype(np.int16)
    event_velocities = np.concatenate([event_velocities, np.zeros(len(bend_times), dtype=np.int16)])
    order = np.lexsort((kinds, times))
    bend_order = np.argsort(bend_times, kind="stable")
    return PianoEvents(times[order], kinds[order], values[order], event_velocities[order], pedal_starts, pedal_ends,
                       bend_times[bend_order], bend_values[bend_order])


def wrap_into_loop(position: float, loop: tuple[float, float] | None) -> float:
    """With an A-B loop, what goes past B continues from A (mpv returns to A on reaching B; the piano runs ahead by
    the output latency and has to wrap around before mpv reports it)."""
    if loop is None or position < loop[1]:
        return position
    length = loop[1] - loop[0]
    return loop[0] + (position - loop[0]) % length if length > 0 else loop[0]


class Command(Enum):
    """What the interface can post to the audio thread (see `LivePianoEngine.commands`)."""

    EVENTS = "events"
    TRANSPOSE = "transpose"
    LOOP = "loop"
    GAIN = "gain"
    TUNING = "tuning"


class LivePianoEngine:
    """Scheduler and render: in each block it plays the events whose position falls within what that block will sound,
    each at its exact sample, and renders the block with the synthesizer."""

    def __init__(self, synth: LiveSynth, clock: ClockSource, sample_rate: int = SAMPLE_RATE,
                 max_block_frames: int = BLOCK_FRAMES) -> None:
        self.synth = synth
        self.clock = clock
        self.sample_rate = sample_rate
        self.max_block_frames = max_block_frames
        self.commands: deque = deque()
        self._left = np.zeros(max_block_frames, dtype=np.float32)
        self._right = np.zeros(max_block_frames, dtype=np.float32)
        self._ramp = np.zeros(max_block_frames, dtype=np.float32)
        self._steps = (np.arange(1, max_block_frames + 1, dtype=np.float32) / max_block_frames)
        self._channels = (FLOAT_POINTER * 2)(self._left.ctypes.data_as(FLOAT_POINTER),
                                            self._right.ctypes.data_as(FLOAT_POINTER))
        self._events: PianoEvents | None = None
        self._transpose = 0
        self._loop: tuple[float, float] | None = None
        self._gain = 0.0
        self._target_gain = 0.0
        self._cursor: float | None = None
        self._sounding: dict[int, int] = {}
        self._is_pedal_down = False
        self._bend = 0
        self._was_playing = False

    # Orders from the interface: they are applied on the audio thread at the start of the next block.

    def post_events(self, events: PianoEvents | None) -> None:
        self.commands.append((Command.EVENTS, events))

    def post_transpose(self, semitones: int) -> None:
        self.commands.append((Command.TRANSPOSE, int(semitones)))

    def post_loop(self, loop: tuple[float, float] | None) -> None:
        self.commands.append((Command.LOOP, loop))

    def post_gain(self, gain: float) -> None:
        self.commands.append((Command.GAIN, max(0.0, float(gain))))

    def post_tuning(self, reference_hz: float) -> None:
        """The frequency of A4 the synthesizer plays with (fine tuning)."""
        self.commands.append((Command.TUNING, float(reference_hz)))

    def _apply_commands(self) -> None:
        while self.commands:
            name, value = self.commands.popleft()
            if name is Command.TUNING:
                self.synth.set_tuning_frequency(value)
            elif name is Command.EVENTS:
                self._events = value
                self._cut_sound(0)
                self._cursor = None
            elif name is Command.TRANSPOSE and value != self._transpose:
                self._release_notes(0)
                self._transpose = value
            elif name is Command.LOOP:
                self._loop = value if value is not None and value[1] > value[0] else None
            elif name is Command.GAIN:
                self._target_gain = value

    # Audio thread.

    def is_silent(self) -> bool:
        """With the pending orders applied, its gain is 0 and the ramp down has ended: nothing of it is heard, so its
        owner may skip rendering it (`resume` before rendering it again)."""
        self._apply_commands()
        return self._target_gain == 0.0 and self._gain == 0.0

    def resume(self) -> None:
        """It was not rendered while silent: what still rang is cut and it starts again where the clock is."""
        self._cut_sound(0)
        self._cursor = None

    def render(self, output: np.ndarray, heard_at: float) -> None:
        """Fills `output` (frames x 2, float32) with what is heard starting at the monotonic instant `heard_at`."""
        frames = len(output)
        done = 0
        while done < frames:
            count = min(self.max_block_frames, frames - done)
            self._render_block(output[done:done + count], count, heard_at + done / self.sample_rate)
            done += count

    def _render_block(self, output: np.ndarray, frames: int, heard_at: float) -> None:
        self._apply_commands()
        state = self.clock.state()
        if state.is_playing and self._events is not None:
            self._schedule(state, frames, heard_at)
        elif self._was_playing:
            self._release_notes(0)
            self._set_pedal(0, False)
            self._was_playing = False
        self.synth.render_block(self._channels, frames)
        self._write_output(output, frames)

    def _song_position(self, state, monotonic: float) -> float:
        position = state.position(monotonic)
        duration = self.clock.duration
        if duration > 0:
            position = min(position, duration)
        return wrap_into_loop(max(position, 0.0), self._loop)

    def _schedule(self, state, frames: int, heard_at: float) -> None:
        start = self._song_position(state, heard_at)
        end = self._song_position(state, heard_at + frames / self.sample_rate)
        self._was_playing = True
        cursor = self._cursor
        is_jump = cursor is None or start < cursor - BACKWARD_TOLERANCE_SECONDS or start > cursor + FORWARD_JUMP_SECONDS
        if is_jump and not (self._loop is not None and cursor is not None and self._is_loop_wrap(cursor, start)):
            cursor = self._restart_point(state, start)
            self._restart_at(cursor)
        samples_per_second = self.sample_rate / state.speed
        if end >= cursor and not (self._loop is not None and end < start):
            self._dispatch(cursor, end, start, samples_per_second, frames)
            self._cursor = max(cursor, end)
            return
        if self._loop is None:
            return
        # The block crosses the end of the loop: up to B, cut, and from A.
        loop_start, loop_end = self._loop
        self._dispatch(cursor, loop_end, start, samples_per_second, frames)
        wrap_offset = self._offset(loop_end, start, samples_per_second, frames)
        self._cut_sound(wrap_offset)
        self._set_pedal(wrap_offset, self._events.is_pedal_down(loop_start))
        self._dispatch(loop_start, end, loop_start - wrap_offset / samples_per_second, samples_per_second, frames)
        self._cursor = end

    def _restart_point(self, state, start: float) -> float:
        """On start (play or jump) the first block is heard one latency after the clock's anchor: the notes between
        the anchor and that instant sound at the start of the block instead of being lost."""
        anchor = state.anchor_time
        if anchor <= start <= anchor + FORWARD_JUMP_SECONDS and wrap_into_loop(anchor, self._loop) == anchor:
            return anchor
        return start

    def _is_loop_wrap(self, cursor: float, start: float) -> bool:
        """The clock already went back to A while what was played was at the end of the loop: it continues straight
        on."""
        loop_start, loop_end = self._loop
        return cursor >= loop_end - FORWARD_JUMP_SECONDS and start <= loop_start + FORWARD_JUMP_SECONDS

    def _offset(self, position: float, block_start: float, samples_per_second: float, frames: int) -> int:
        return min(max(int((position - block_start) * samples_per_second), 0), frames - 1)

    def _dispatch(self, first: float, last: float, block_start: float, samples_per_second: float,
                  frames: int) -> None:
        """Plays the events with position in [first, last); its sample is measured from block_start at the speed."""
        events = self._events
        begin = int(np.searchsorted(events.times, first, side="left"))
        stop = int(np.searchsorted(events.times, last, side="left"))
        if stop <= begin:
            return
        times = events.times[begin:stop].tolist()
        kinds = events.kinds[begin:stop].tolist()
        values = events.values[begin:stop].tolist()
        velocities = events.velocities[begin:stop].tolist()
        for position, kind, value, velocity in zip(times, kinds, values, velocities, strict=True):
            offset = self._offset(position, block_start, samples_per_second, frames)
            if kind == EVENT_NOTE_ON:
                self._note_on(offset, value, velocity)
            elif kind == EVENT_NOTE_OFF:
                self._note_off(offset, value)
            elif kind == EVENT_BEND:
                self._set_bend(offset, value)
            else:
                self._set_pedal(offset, value >= 64)

    def _note_on(self, offset: int, pitch: int, velocity: int) -> None:
        note = pitch + self._transpose
        if note < LOWEST_MIDI_NOTE or note > HIGHEST_MIDI_NOTE:
            return
        previous = self._sounding.get(pitch)
        if previous is not None:
            self.synth.send_note_off(offset, previous)
        self.synth.send_note_on(offset, note, velocity)
        self._sounding[pitch] = note

    def _note_off(self, offset: int, pitch: int) -> None:
        note = self._sounding.pop(pitch, None)
        if note is not None:
            self.synth.send_note_off(offset, note)

    def _set_pedal(self, offset: int, is_down: bool) -> None:
        if is_down != self._is_pedal_down:
            self.synth.send_cc(offset, SUSTAIN_CONTROLLER, PEDAL_DOWN if is_down else PEDAL_UP)
            self._is_pedal_down = is_down

    def _set_bend(self, offset: int, value: int) -> None:
        if value != self._bend:
            self.synth.send_pitch_wheel(offset, value)
            self._bend = value

    def _release_notes(self, offset: int) -> None:
        """Releases the notes that are sounding (with their natural release); the pedal decides whether they keep
        resonating."""
        for note in self._sounding.values():
            self.synth.send_note_off(offset, note)
        self._sounding.clear()

    def _cut_sound(self, offset: int) -> None:
        """Cuts everything that sounds (jump, loop, another source): notes, pedal, bend and resonance tails."""
        self._release_notes(offset)
        self._set_pedal(offset, False)
        self._set_bend(offset, 0)
        self.synth.send_cc(offset, ALL_SOUND_OFF_CONTROLLER, 0)

    def _restart_at(self, position: float) -> None:
        self._cut_sound(0)
        self._set_pedal(0, self._events.is_pedal_down(position))
        self._set_bend(0, self._events.bend_at(position))
        self._cursor = position

    def _write_output(self, output: np.ndarray, frames: int) -> None:
        """Copies the block to the output with the gain ramped (a volume change does not click) and without exceeding
        1."""
        ramp = self._ramp[:frames]
        target, current = self._target_gain, self._gain
        if target == current:
            ramp.fill(current)
        else:
            np.multiply(self._steps[:frames], (target - current) * self.max_block_frames / frames, out=ramp)
            ramp += current
            self._gain = target
        np.multiply(self._left[:frames], ramp, out=output[:, 0])
        np.multiply(self._right[:frames], ramp, out=output[:, 1])
        np.clip(output, -1.0, 1.0, out=output)

