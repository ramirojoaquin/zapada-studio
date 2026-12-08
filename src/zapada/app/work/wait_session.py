"""Adaptador Qt del modo de espera: entrega las notas del teclado MIDI en el hilo de la interfaz, para y reanuda la
reproducción, manda la mano que no se practica a la salida MIDI y avisa de las estadísticas y de las teclas que hay
que iluminar. La lógica está en `wait_mode.py` y `midi_io.py`, sin Qt."""
from __future__ import annotations

import time
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer, Signal

from zapada.app.player.controller import PlayerController
from zapada.app.viewers.piano.keyboard import FEEDBACK_CORRECT, FEEDBACK_WRONG, HandNoteIndex
from zapada.app.work.key_lights import DEFAULT_GUIDE_CHANNEL, KeyLightScheduler, guide_wire_channel
from zapada.app.work.wait_mode import (
    DEFAULT_TOLERANCE_SECONDS,
    AccompanimentScheduler,
    HandChoice,
    PressKind,
    Stats,
    WaitTracker,
    build_chords,
)
from zapada.audio.midi_io import AUTO_PORT, NO_PORT, MidiBackend, MidiIO, NoteEvent, RtMidiBackend
from zapada.errors import CodedError, ErrorInfo

PORT_POLL_INTERVAL_MS = 1500
FEEDBACK_INTERVAL_MS = 50
FEEDBACK_HOLD_SECONDS = 0.25
MILLISECONDS = 1000.0
DEFAULT_TOLERANCE_MS = round(DEFAULT_TOLERANCE_SECONDS * MILLISECONDS)
WAIT_INPUT_OWNER = "wait"  # nombre con el que el modo de espera pide el MIDI al servicio
LIGHTS_INPUT_OWNER = "lights"  # y el de las teclas iluminadas, que solo necesitan la salida


class MidiService(QObject):
    """Los puertos MIDI de la app. No abre nada hasta `acquire_input`: sin modo de espera ni pentagrama en vivo la app no toca el MIDI.
    `note_received` llega siempre en el hilo de la interfaz aunque rtmidi llame desde el suyo."""

    note_received = Signal(object)
    pedal_changed = Signal(object)
    status_changed = Signal()
    _note_from_thread = Signal(object)
    _pedal_from_thread = Signal(object)

    def __init__(self, backend_factory: Callable[[], MidiBackend] = RtMidiBackend, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._backend_factory = backend_factory
        self._io: MidiIO | None = None
        self._unavailable = ErrorInfo()
        self._input_choice = AUTO_PORT
        self._output_choice = NO_PORT
        self._owners: dict[str, bool] = {}  # quién tiene la entrada abierta y si pidió también la salida
        self._note_from_thread.connect(self.note_received)
        self._pedal_from_thread.connect(self.pedal_changed)
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(PORT_POLL_INTERVAL_MS)
        self._poll_timer.timeout.connect(self.refresh)

    def configure(self, input_choice: str, output_choice: str) -> None:
        self._input_choice = input_choice
        self._output_choice = output_choice
        if self._poll_timer.isActive() and self._io is not None:
            self._io.choose(input_choice, self._effective_output_choice())
            self.status_changed.emit()

    def acquire_input(self, owner: str, with_output: bool = False) -> None:
        """Un usuario del MIDI (el modo de espera, el pentagrama) pide la entrada abierta. Los puertos se abren con el
        primero y se cierran cuando el último los suelta; la salida solo se abre si alguno la pidió (`with_output`):
        el pentagrama nunca manda nada a un sintetizador."""
        was_output_needed = self._needs_output()
        self._owners[owner] = with_output
        if self._poll_timer.isActive():
            if self._needs_output() != was_output_needed and self._io is not None:
                self._io.choose(self._input_choice, self._effective_output_choice())
                self.status_changed.emit()
            return
        if self._io is None:
            try:
                self._io = MidiIO(self._backend_factory(), self._note_from_thread.emit, self._pedal_from_thread.emit)
            except CodedError as error:
                self._unavailable = error.info
                self.status_changed.emit()
                return
        self._io.choose(self._input_choice, self._effective_output_choice())
        self._poll_timer.start()
        self.status_changed.emit()

    def release_input(self, owner: str) -> None:
        """Suelta lo que pidió `owner`; con el último, cierra los puertos. Si el que queda no usa la salida, la cierra."""
        if owner not in self._owners:
            return
        was_output_needed = self._needs_output()
        del self._owners[owner]
        if self._owners:
            if self._needs_output() != was_output_needed and self._io is not None:
                self._io.choose(self._input_choice, self._effective_output_choice())
                self.status_changed.emit()
            return
        self._poll_timer.stop()
        if self._io is not None:
            self._io.close()
        self.status_changed.emit()

    def is_input_open(self) -> bool:
        return self._poll_timer.isActive()

    def _needs_output(self) -> bool:
        return any(self._owners.values())

    def _effective_output_choice(self) -> str:
        return self._output_choice if self._needs_output() else NO_PORT

    def refresh(self) -> None:
        if self._io is not None and self._io.refresh():
            self.status_changed.emit()

    def errors(self) -> list[ErrorInfo]:
        if self._unavailable:
            return [self._unavailable]
        if self._io is None:
            return []
        return [error for error in (self._io.input_error, self._io.output_error) if error]

    def input_name(self) -> str:
        return self._io.input_name if self._io is not None else ""

    def has_output(self) -> bool:
        return self._io is not None and self._io.has_output()

    def send(self, event: NoteEvent, channel: int = 0) -> None:
        if self._io is not None:
            self._io.send(event, channel)

    def silence_output(self) -> None:
        if self._io is not None:
            self._io.silence_output()


class WaitSession(QObject):
    """Una práctica con teclado: reproduce hasta el próximo acorde de la mano practicada, espera a que se toque y
    sigue. La grabación queda callada; la otra mano suena por la salida MIDI si hay una elegida. Las teclas iluminadas
    (COMP-09) son una opción aparte, con o sin modo de espera: prenden por el canal de guía las notas de la mano que
    se practica, en la misma salida y solo si el usuario la eligió."""

    state_changed = Signal()
    stats_changed = Signal()
    feedback_changed = Signal(object, object)
    pass_completed = Signal(object)
    tolerance_changed = Signal()
    tolerance_edited = Signal(object)  # milisegundos elegidos por la persona; None, volvió al valor por omisión

    def __init__(self, controller: PlayerController, midi: MidiService, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.midi = midi
        self._index: HandNoteIndex | None = None
        self.tracker = WaitTracker()
        self.hand_choice = HandChoice.BOTH
        self.is_enabled = False
        self.is_lighting = False
        self.guide_channel = DEFAULT_GUIDE_CHANNEL
        self.default_tolerance_ms = DEFAULT_TOLERANCE_MS  # el de los ajustes cuando el tramo no es un loop guardado
        self.find_loop_tolerance: Callable[[float | None, float | None], int | None] = lambda _start, _end: None
        self._scheduler: AccompanimentScheduler | None = None
        self._lights: KeyLightScheduler | None = None
        self._pressed: dict[int, tuple[int, float | None]] = {}
        self._feedback_timer = QTimer(self)
        self._feedback_timer.setInterval(FEEDBACK_INTERVAL_MS)
        self._feedback_timer.timeout.connect(self._tick_feedback)
        midi.note_received.connect(self._on_note)
        midi.status_changed.connect(self.state_changed)
        controller.position_changed.connect(self._on_position)
        controller.pause_changed.connect(self._on_pause_changed)
        controller.loop_changed.connect(self._on_loop_changed)
        controller.transpose_changed.connect(self._on_transpose_changed)

    @property
    def is_waiting(self) -> bool:
        return self.is_enabled and self.tracker.waiting is not None

    def set_enabled(self, is_enabled: bool) -> None:
        if is_enabled == self.is_enabled:
            return
        self.is_enabled = is_enabled
        if is_enabled:
            self.controller.set_silenced(True)
            self.midi.acquire_input(WAIT_INPUT_OWNER, with_output=True)
            self._on_loop_changed(self.controller.loop_start, self.controller.loop_end)
            self.tracker.set_transpose(self.controller.transpose_semitones)
            self.rebuild()
            self._feedback_timer.start()
        else:
            self._feedback_timer.stop()
            self.controller.set_silenced(False)
            self._send_all(self._scheduler.silence() if self._scheduler else [])
            self._scheduler = None
            self._pressed.clear()
            self.tracker.waiting = None
            self.midi.release_input(WAIT_INPUT_OWNER)
            self.feedback_changed.emit({}, {})
        self.state_changed.emit()

    def set_lights_enabled(self, is_lighting: bool) -> None:
        """Prende o apaga "Iluminar teclas". Apagada por omisión; sin salida MIDI elegida no manda nada."""
        if is_lighting == self.is_lighting:
            return
        self.is_lighting = is_lighting
        if is_lighting:
            self.midi.acquire_input(LIGHTS_INPUT_OWNER, with_output=True)
            self._rebuild_lights()
            self.on_tick()
        else:
            self._silence_lights()
            self._lights = None
            self.midi.release_input(LIGHTS_INPUT_OWNER)
        self.state_changed.emit()

    def set_guide_channel(self, channel: int) -> None:
        """Canal de guía (1 a 16) de las luces del teclado; las prendidas se apagan en el canal anterior."""
        if channel == self.guide_channel:
            return
        self._silence_lights()
        self.guide_channel = channel
        self.on_tick()
        self.state_changed.emit()
    def tolerance_ms(self) -> int:
        return round(self.tracker.tolerance_seconds * MILLISECONDS)

    def apply_tolerance(self) -> None:
        """Pone la tolerancia del loop guardado que coincide con el tramo A-B o, si no hay, la de por omisión."""
        saved = self.find_loop_tolerance(self.controller.loop_start, self.controller.loop_end)
        self.tracker.set_tolerance((saved if saved is not None else self.default_tolerance_ms) / MILLISECONDS)
        self.tolerance_changed.emit()

    def edit_tolerance(self, milliseconds: int | None) -> None:
        """La persona cambió la tolerancia (None: volvió al valor por omisión); se guarda en el loop o en los ajustes."""
        self.tracker.set_tolerance((DEFAULT_TOLERANCE_MS if milliseconds is None else milliseconds) / MILLISECONDS)
        self.tolerance_edited.emit(milliseconds)
        self.tolerance_changed.emit()

    def streak(self) -> tuple[int, int]:
        """Racha actual y mejor racha de acordes bien tocados."""
        return self.tracker.streak, self.tracker.best_streak

    def set_hand_choice(self, choice: HandChoice) -> None:
        self.hand_choice = choice
        if self.is_enabled:
            self.rebuild()
        self._rebuild_lights()
        self.state_changed.emit()

    def set_notes(self, index: HandNoteIndex | None) -> None:
        """Las notas de la fuente que se practica (la primera que se ve); rehace los acordes."""
        self._index = index
        self.rebuild()

    def rebuild(self) -> None:
        """Rehace los acordes, el acompañamiento y las luces con las notas y manos de hoy (también tras corregir
        manos)."""
        self._rebuild_lights()
        if not self.is_enabled:
            return
        self._send_all(self._scheduler.silence() if self._scheduler else [])
        index = self._index
        if index is None or len(index) == 0:
            self.tracker.set_chords([])
            self._scheduler = None
        else:
            self.tracker.set_chords(build_chords(index.starts, index.pitches, index.hands, self.hand_choice))
            self._scheduler = AccompanimentScheduler(index.starts, index.ends, index.pitches, index.velocities,
                                                     index.hands, self.hand_choice)
        self.state_changed.emit()

    def _rebuild_lights(self) -> None:
        if not self.is_lighting:
            return
        self._silence_lights()
        index = self._index
        if index is None or len(index) == 0:
            self._lights = None
            return
        self._lights = KeyLightScheduler(index.starts, index.ends, index.pitches, index.velocities, index.hands,
                                         self.hand_choice)
        self.on_tick()

    def _silence_lights(self) -> None:
        if self._lights is None:
            return
        events = self._lights.silence()
        if self.midi.has_output():
            self._send_all(events, guide_wire_channel(self.guide_channel))

    def has_chords(self) -> bool:
        return self.tracker.has_chords()

    def reset_stats(self) -> None:
        self.tracker.reset_stats()
        self.stats_changed.emit()

    def stats(self) -> Stats:
        return self.tracker.stats

    def _on_loop_changed(self, start: float | None, end: float | None) -> None:
        self.apply_tolerance()
        if not self.is_enabled:
            return
        self.tracker.set_bounds((start, end) if start is not None and end is not None else None)
        self.state_changed.emit()

    def _on_transpose_changed(self, semitones: int) -> None:
        self.tracker.set_transpose(semitones)
        self._emit_feedback()

    def _on_position(self, seconds: float) -> None:
        if not self.is_enabled:
            return
        chord = self.tracker.advance_to(seconds)
        if chord is None:
            return
        self.controller.pause()
        self.controller.seek(chord.time)
        self._emit_feedback()
        self.state_changed.emit()

    def _on_pause_changed(self, is_paused: bool) -> None:
        if not self.is_enabled:
            return
        if not is_paused and self.tracker.waiting is not None:
            self.controller.pause()
            return
        self.on_tick()

    def on_tick(self) -> None:
        """Con el reloj de la vista: manda las notas de la mano que no se practica y las luces del teclado."""
        if not self.midi.has_output():
            if self._lights is not None:
                self._lights.silence()  # la salida se perdió o no se eligió: nada que apagar y nada prendido
            return
        clock = self.controller.clock
        if self.is_enabled and self._scheduler is not None:
            events = self._scheduler.advance(clock.now(), clock.is_playing, self.controller.transpose_semitones,
                                             self.tracker.next_stop_time())
            self._send_all(events)
        if self.is_lighting and self._lights is not None:
            self._send_all(self._lights.update(clock.now(), self.controller.transpose_semitones),
                           guide_wire_channel(self.guide_channel))

    def _send_all(self, events: list[NoteEvent], channel: int = 0) -> None:
        for event in events:
            self.midi.send(event, channel)

    def _on_note(self, event: NoteEvent) -> None:
        if not self.is_enabled:
            return
        if not event.is_on:
            if event.pitch in self._pressed:
                code, _released = self._pressed[event.pitch]
                self._pressed[event.pitch] = (code, time.monotonic())
            return
        result = self.tracker.press(event.pitch, time.monotonic())
        code = FEEDBACK_WRONG if result.kind == PressKind.WRONG else FEEDBACK_CORRECT
        self._pressed[event.pitch] = (code, None)
        if result.kind != PressKind.IDLE:
            self.stats_changed.emit()
        self._emit_feedback()
        if result.is_chord_done:
            self.controller.resume()
            self.state_changed.emit()
        if result.is_pass_done:
            self.pass_completed.emit(self.tracker.last_pass)

    def _tick_feedback(self) -> None:
        now = time.monotonic()
        expired = [pitch for pitch, (_code, released) in self._pressed.items()
                   if released is not None and now - released > FEEDBACK_HOLD_SECONDS]
        for pitch in expired:
            del self._pressed[pitch]
        self._emit_feedback()

    def _emit_feedback(self) -> None:
        pressed = {pitch: code for pitch, (code, _released) in self._pressed.items()}
        self.feedback_changed.emit(pressed, self.tracker.expected_pitches() if self.is_enabled else {})
