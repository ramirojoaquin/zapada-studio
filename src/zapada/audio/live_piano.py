"""Piano en tiempo real: convierte las notas de una fuente en eventos y los toca con sfizz en el hilo de audio, a la
posición del reloj de reproducción. A velocidad s los eventos se separan 1/s en tiempo real: bajar la velocidad toca
las mismas muestras más tarde, sin estirar el audio. Sin Qt; la app lo envuelve en zapada.app.player.live_piano.

Hilos: la interfaz deja órdenes en una cola (collections.deque, append y popleft son atómicas) y el hilo de audio las
toma al principio de cada bloque; el estado del reloj llega como un objeto inmutable que se reemplaza entero. Los
buffers se reservan una vez; por bloque solo se recorren los eventos que caen en él."""
from __future__ import annotations

import ctypes
from collections import deque
from dataclasses import dataclass
from enum import Enum
from typing import Protocol

import numpy as np

from zapada.audio.audio_output import SAMPLE_RATE
from zapada.audio.sfizz_library import ALL_SOUND_OFF_CONTROLLER, FLOAT_POINTER, SUSTAIN_CONTROLLER

BLOCK_FRAMES = 256
DEFAULT_VELOCITY = 80
PEDAL_DOWN = 127
PEDAL_UP = 0
# Orden dentro de un mismo instante: primero se sueltan notas, después el pedal, al final las notas nuevas (una nota
# repetida vuelve a sonar y un cambio de pedal en el ataque no se come la nota).
EVENT_NOTE_OFF = 0
EVENT_PEDAL = 1
EVENT_NOTE_ON = 2
# Si la posición retrocede más que esto o avanza más que esto respecto de lo ya tocado, es un salto (seek, cambio de
# fuente): se cortan las notas y se sigue desde ahí sin tocar lo salteado. Por debajo, son correcciones del reloj.
BACKWARD_TOLERANCE_SECONDS = 0.05
FORWARD_JUMP_SECONDS = 0.25
# sfizz deja el piano abierto unos 15 dB por debajo del máximo, y el WAV renderizado sale normalizado a -1 dBFS:
# este factor (+8 dB) acerca el nivel de pico de los dos caminos y deja margen para los pasajes densos (el recorte final protege).
LIVE_OUTPUT_GAIN = 2.5
LOWEST_MIDI_NOTE = 0
HIGHEST_MIDI_NOTE = 127


class LiveSynth(Protocol):
    def send_note_on(self, delay: int, note: int, velocity: int) -> None: ...
    def send_note_off(self, delay: int, note: int) -> None: ...
    def send_cc(self, delay: int, controller: int, value: int) -> None: ...
    def render_block(self, channels: ctypes.Array, frames: int) -> None: ...


class ClockSource(Protocol):
    """Lo que el piano lee del reloj de reproducción (PlaybackClock): un estado inmutable y la duración."""

    duration: float

    def state(self): ...


@dataclass(frozen=True)
class PianoEvents:
    """Eventos de una fuente ordenados por (tiempo, tipo): tipo EVENT_*, valor (altura o 0/127 del pedal) y
    velocidad MIDI. Los tramos de pedal quedan aparte para saber si está apretado en cualquier instante."""

    times: np.ndarray
    kinds: np.ndarray
    values: np.ndarray
    velocities: np.ndarray
    pedal_starts: np.ndarray
    pedal_ends: np.ndarray

    def __len__(self) -> int:
        return len(self.times)

    def is_pedal_down(self, position: float) -> bool:
        index = int(np.searchsorted(self.pedal_starts, position, side="right")) - 1
        return index >= 0 and position < float(self.pedal_ends[index])


def build_piano_events(starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray, velocities: np.ndarray,
                       pedal: list[dict]) -> PianoEvents:
    """Eventos de las notas (velocidad 0 es desconocida y suena a DEFAULT_VELOCITY) y del pedal de sostén."""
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
    order = np.lexsort((kinds, times))
    return PianoEvents(times[order], kinds[order], values[order], event_velocities[order], pedal_starts, pedal_ends)


def wrap_into_loop(position: float, loop: tuple[float, float] | None) -> float:
    """Con un loop A-B, lo que pasa de B sigue desde A (mpv vuelve a A al llegar a B; el piano se adelanta la
    latencia de salida y tiene que dar la vuelta antes de que mpv lo informe)."""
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


class LivePianoEngine:
    """Planificador y render: en cada bloque toca los eventos cuya posición cae dentro de lo que ese bloque va a sonar,
    cada uno en su muestra exacta, y renderiza el bloque con el sintetizador."""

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
        self._was_playing = False

    # Órdenes desde la interfaz: se aplican en el hilo de audio al principio del bloque siguiente.

    def post_events(self, events: PianoEvents | None) -> None:
        self.commands.append((Command.EVENTS, events))

    def post_transpose(self, semitones: int) -> None:
        self.commands.append((Command.TRANSPOSE, int(semitones)))

    def post_loop(self, loop: tuple[float, float] | None) -> None:
        self.commands.append((Command.LOOP, loop))

    def post_gain(self, gain: float) -> None:
        self.commands.append((Command.GAIN, max(0.0, float(gain))))

    def _apply_commands(self) -> None:
        while self.commands:
            name, value = self.commands.popleft()
            if name is Command.EVENTS:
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

    # Hilo de audio.

    def render(self, output: np.ndarray, heard_at: float) -> None:
        """Llena `output` (cuadros x 2, float32) con lo que se oye a partir del instante monotónico `heard_at`."""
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
        # El bloque cruza el final del loop: hasta B, cortar, y desde A.
        loop_start, loop_end = self._loop
        self._dispatch(cursor, loop_end, start, samples_per_second, frames)
        wrap_offset = self._offset(loop_end, start, samples_per_second, frames)
        self._cut_sound(wrap_offset)
        self._set_pedal(wrap_offset, self._events.is_pedal_down(loop_start))
        self._dispatch(loop_start, end, loop_start - wrap_offset / samples_per_second, samples_per_second, frames)
        self._cursor = end

    def _restart_point(self, state, start: float) -> float:
        """Al arrancar (play o salto) el primer bloque se oye una latencia después del ancla del reloj: las notas
        entre el ancla y ese instante suenan al principio del bloque en lugar de perderse."""
        anchor = state.anchor_time
        if anchor <= start <= anchor + FORWARD_JUMP_SECONDS and wrap_into_loop(anchor, self._loop) == anchor:
            return anchor
        return start

    def _is_loop_wrap(self, cursor: float, start: float) -> bool:
        """El reloj ya volvió a A mientras lo tocado iba por el final del loop: sigue de corrido."""
        loop_start, loop_end = self._loop
        return cursor >= loop_end - FORWARD_JUMP_SECONDS and start <= loop_start + FORWARD_JUMP_SECONDS

    def _offset(self, position: float, block_start: float, samples_per_second: float, frames: int) -> int:
        return min(max(int((position - block_start) * samples_per_second), 0), frames - 1)

    def _dispatch(self, first: float, last: float, block_start: float, samples_per_second: float,
                  frames: int) -> None:
        """Toca los eventos con posición en [first, last); su muestra se mide desde block_start a la velocidad."""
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

    def _release_notes(self, offset: int) -> None:
        """Suelta las notas que suenan (con su apagado natural); el pedal decide si siguen resonando."""
        for note in self._sounding.values():
            self.synth.send_note_off(offset, note)
        self._sounding.clear()

    def _cut_sound(self, offset: int) -> None:
        """Corta todo lo que suena (salto, loop, otra fuente): notas, pedal y colas de resonancia."""
        self._release_notes(offset)
        self._set_pedal(offset, False)
        self.synth.send_cc(offset, ALL_SOUND_OFF_CONTROLLER, 0)

    def _restart_at(self, position: float) -> None:
        self._cut_sound(0)
        self._set_pedal(0, self._events.is_pedal_down(position))
        self._cursor = position

    def _write_output(self, output: np.ndarray, frames: int) -> None:
        """Copia el bloque a la salida con la ganancia en rampa (un cambio de volumen no hace clic) y sin pasar de 1."""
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


def render_offline(engine: LivePianoEngine, clock, seconds: float, start_stamp: float = 0.0) -> np.ndarray:
    """Renderiza `seconds` de tiempo real por la misma ruta que el hilo de audio, bloque a bloque, con el reloj
    corriendo desde `start_stamp`. Para pruebas, mediciones y para escuchar el resultado sin abrir un dispositivo."""
    frames = round(seconds * engine.sample_rate)
    output = np.zeros((frames, 2), dtype=np.float32)
    block = engine.max_block_frames
    for first in range(0, frames, block):
        engine.render(output[first:first + block], start_stamp + first / engine.sample_rate)
    return output
