"""Qt adapter of the wait mode: delivers the notes of the MIDI keyboard in the interface thread, stops and resumes
playback, sends the hand that is not practiced to the MIDI output and reports the statistics and the keys to light. The
logic lives in `wait_mode.py` and `midi_io.py`, without Qt; the MIDI ports and the microphone, in
`app/player/input_services.py`."""
from __future__ import annotations

import logging
import time
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer, Signal

from zapada.app.player.controller import PlayerController
from zapada.app.player.input_services import MicrophoneService, MidiService
from zapada.app.viewers.note_index import HandNoteIndex
from zapada.app.viewers.piano.keyboard import FEEDBACK_CORRECT, FEEDBACK_WRONG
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
from zapada.audio.midi_io import NoteEvent
from zapada.audio.voice_pitch import MatchKind, PresenceMatcher, SungNoteMatcher, SungPitch

logger = logging.getLogger(__name__)

FEEDBACK_INTERVAL_MS = 50
FEEDBACK_HOLD_SECONDS = 0.25
MILLISECONDS = 1000.0
DEFAULT_TOLERANCE_MS = round(DEFAULT_TOLERANCE_SECONDS * MILLISECONDS)
WAIT_INPUT_OWNER = "wait"  # name the wait mode uses to ask the service for the MIDI
LIGHTS_INPUT_OWNER = "lights"  # and the one of the lit keys, which only need the output
# What the wait mode is played with: the MIDI keyboard, the microphone with a single-voice part (voice, winds,
# strings) or the microphone with an acoustic piano (by blocks, experimental). The MIDI keyboard always works.
INPUT_MIDI = "midi"
INPUT_VOICE = "voice"
INPUT_PIANO = "piano"
INPUT_SOURCES = (INPUT_MIDI, INPUT_VOICE, INPUT_PIANO)


class WaitSession(QObject):
    """Practice with a keyboard: plays up to the next chord of the practiced hand, waits for it to be played and goes on.
    The recording stays silent; the other hand sounds through the MIDI output if one is chosen. The lit keys (COMP-09)
    are a separate option, with or without the wait mode: they light the notes of the practiced hand on the guide
    channel, on the same output and only if the user chose it."""

    state_changed = Signal()
    stats_changed = Signal()
    feedback_changed = Signal(object, object)
    pass_completed = Signal(object)
    tolerance_changed = Signal()
    tolerance_edited = Signal(object)  # milliseconds chosen by the person; None, back to the default

    def __init__(self, controller: PlayerController, midi: MidiService, parent: QObject | None = None,
                 microphone: MicrophoneService | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.midi = midi
        self.microphone = microphone
        self.input_source = INPUT_MIDI
        self._voice_matcher = SungNoteMatcher()
        self._piano_matcher = PresenceMatcher()
        self._index: HandNoteIndex | None = None
        self.tracker = WaitTracker()
        self.hand_choice = HandChoice.BOTH
        self.is_enabled = False
        self.is_lighting = False
        self.guide_channel = DEFAULT_GUIDE_CHANNEL
        self.default_tolerance_ms = DEFAULT_TOLERANCE_MS  # the one of the settings when the span is not a saved loop
        self.find_loop_tolerance: Callable[[float | None, float | None], int | None] = lambda _start, _end: None
        self._scheduler: AccompanimentScheduler | None = None
        self._lights: KeyLightScheduler | None = None
        self._pressed: dict[int, tuple[int, float | None]] = {}
        self._feedback_timer = QTimer(self)
        self._feedback_timer.setInterval(FEEDBACK_INTERVAL_MS)
        self._feedback_timer.timeout.connect(self._tick_feedback)
        midi.note_received.connect(self._on_note)
        if microphone is not None:
            microphone.pitch_received.connect(self._on_sung_pitch)
            microphone.status_changed.connect(self.state_changed)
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
            self._acquire_microphone()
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
            self.tracker.stop_waiting()
            self.midi.release_input(WAIT_INPUT_OWNER)
            self._release_microphone()
            self.feedback_changed.emit({}, {})
        self.state_changed.emit()

    def set_input_source(self, source: str) -> None:
        """What is played with: the MIDI keyboard (always works), and also the microphone with a single-voice part, or with
        an acoustic piano (experimental). Without a microphone in the app, only the MIDI keyboard."""
        if source not in INPUT_SOURCES or (self.microphone is None and source != INPUT_MIDI) \
                or source == self.input_source:
            return
        self.input_source = source
        self._voice_matcher.reset()
        self._piano_matcher.reset()
        if self.is_enabled:
            self._release_microphone()
            self._acquire_microphone()
            self._emit_feedback()
        self.state_changed.emit()

    def is_using_microphone(self) -> bool:
        return self.is_enabled and self.input_source != INPUT_MIDI

    def _acquire_microphone(self) -> None:
        if self.input_source != INPUT_MIDI and self.microphone is not None:
            self.microphone.acquire(WAIT_INPUT_OWNER)

    def _release_microphone(self) -> None:
        if self.microphone is not None:
            self.microphone.release(WAIT_INPUT_OWNER)
            self.microphone.set_candidates(())

    def set_lights_enabled(self, is_lighting: bool) -> None:
        """Turns "Light keys" on or off. Off by default; without a chosen MIDI output it sends nothing."""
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
        """Guide channel (1 to 16) of the keyboard lights; the lit ones are turned off on the previous channel."""
        if channel == self.guide_channel:
            return
        self._silence_lights()
        self.guide_channel = channel
        self.on_tick()
        self.state_changed.emit()
    def tolerance_ms(self) -> int:
        return round(self.tracker.tolerance_seconds * MILLISECONDS)

    def apply_tolerance(self) -> None:
        """Sets the tolerance of the saved loop that matches the A-B span or, without one, the default."""
        saved = self.find_loop_tolerance(self.controller.loop_start, self.controller.loop_end)
        self.tracker.set_tolerance((saved if saved is not None else self.default_tolerance_ms) / MILLISECONDS)
        self.tolerance_changed.emit()

    def edit_tolerance(self, milliseconds: int | None) -> None:
        """The person changed the tolerance (None: back to the default); it is saved in the loop or in the settings."""
        self.tracker.set_tolerance((DEFAULT_TOLERANCE_MS if milliseconds is None else milliseconds) / MILLISECONDS)
        self.tolerance_edited.emit(milliseconds)
        self.tolerance_changed.emit()

    def streak(self) -> tuple[int, int]:
        """Current and best streak of chords played right."""
        return self.tracker.streak, self.tracker.best_streak

    def set_hand_choice(self, choice: HandChoice) -> None:
        self.hand_choice = choice
        if self.is_enabled:
            self.rebuild()
        self._rebuild_lights()
        self.state_changed.emit()

    def set_notes(self, index: HandNoteIndex | None) -> None:
        """The notes of the practiced source (the first one shown); rebuilds the chords."""
        self._index = index
        self.rebuild()

    def rebuild(self) -> None:
        """Rebuilds the chords, the accompaniment and the lights with the current notes and hands (also after correcting
        hands)."""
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
        """With the clock of the view: sends the notes of the hand that is not practiced and the keyboard lights."""
        if not self.midi.has_output():
            if self._lights is not None:
                self._lights.silence()  # the output was lost or not chosen: nothing to turn off and nothing lit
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
        self._apply_press(event.pitch, None, event.received_at)

    def _on_sung_pitch(self, sung: SungPitch) -> None:
        """A reading of the microphone: if the sung or played note matches an awaited one (within 50 cents, in any
        octave), it counts as a key; if it is another one and it is held, as a wrong one."""
        if not self.is_using_microphone():
            return
        expected = tuple(self.tracker.expected_pitches())
        if self.input_source == INPUT_PIANO:
            for pitch in self._piano_matcher.update(sung, expected):
                self._apply_press(pitch, time.monotonic())
            return
        match = self._voice_matcher.update(sung, expected)
        if match.kind != MatchKind.NONE and match.note is not None:
            self._apply_press(match.note, time.monotonic())

    def _apply_press(self, pitch: int, released_at: float | None, pressed_at: float | None = None) -> None:
        """A played note (from the keyboard or the microphone): the tracker counts it, the keyboard marks it and, if it
        completes the chord, playback goes on. `released_at` is when it was released (the microphone has no release)
        and `pressed_at`, when the note arrived (the keyboard stamps it on arrival; without a stamp, now counts)."""
        result = self.tracker.press(pitch, time.monotonic() if pressed_at is None else pressed_at)
        code = FEEDBACK_WRONG if result.kind == PressKind.WRONG else FEEDBACK_CORRECT
        self._pressed[pitch] = (code, released_at)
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
        expected = self.tracker.expected_pitches() if self.is_enabled else {}
        if self.microphone is not None and self.input_source == INPUT_PIANO:
            self.microphone.set_candidates(tuple(expected))
        self.feedback_changed.emit(pressed, expected)
