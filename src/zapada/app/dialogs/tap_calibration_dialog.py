"""Manual input latency calibration (COMP-06): the app plays a regular click and the user taps along with it, with a
key, a note on the MIDI keyboard or a hit on the microphone. The median offset becomes the input latency."""
from __future__ import annotations

import time
from collections.abc import Callable

import numpy as np
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from zapada.app.player.input_services import MidiService
from zapada.app.tasks.error_messages import error_text
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.audio.audio_input import AudioInput
from zapada.audio.audio_output import SoundDeviceOutput
from zapada.audio.midi_io import NoteEvent
from zapada.audio.tap_calibration import (
    CLICK_COUNT,
    CLICK_PERIOD_SECONDS,
    MicrophoneHits,
    OutputFactory,
    TapCalibrationError,
    TapMetronome,
    estimate_tap_latency_ms,
)
from zapada.errors import CodedError

SOURCE_KEYBOARD = "keyboard"
SOURCE_MIDI = "midi"
SOURCE_MICROPHONE = "microphone"
MIDI_OWNER = "tap-calibration"
FINISH_POLL_MS = 100


def open_sound_output(render: Callable[[np.ndarray, float], None], sample_rate: int,
                      block_frames: int) -> SoundDeviceOutput:
    return SoundDeviceOutput(render, sample_rate, block_frames)


class TapCalibrationDialog(QDialog):
    """`latency_ms` holds the measurement when it ends well; "Use" accepts it."""

    _tap_from_thread = Signal(float)

    def __init__(self, audio_input: AudioInput | None = None, midi: MidiService | None = None,
                 output_factory: OutputFactory | None = None, clock: Callable[[], float] | None = None,
                 period_seconds: float = CLICK_PERIOD_SECONDS, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.audio_input = audio_input
        self.midi = midi
        self._output_factory = output_factory or open_sound_output
        self._clock = clock or time.monotonic
        self._period_seconds = period_seconds
        self._metronome: TapMetronome | None = None
        self._microphone_hits = MicrophoneHits(self._tap_from_thread.emit, self._clock)
        self._tap_times: list[float] = []
        self.latency_ms: float | None = None
        self.is_running = False
        self._is_midi_connected = False
        self.setObjectName("TapCalibrationDialog")
        self.setWindowTitle(self.tr("Calibrate by tapping"))
        self.setMinimumWidth(420)
        self._tap_from_thread.connect(self.register_tap)
        self._finish_timer = QTimer(self)
        self._finish_timer.setInterval(FINISH_POLL_MS)
        self._finish_timer.timeout.connect(self._finish_if_done)
        self._build_ui()

    def _build_ui(self) -> None:
        heading = QLabel(self.tr("Calibrate the latency by tapping"))
        heading.setObjectName("Title")
        intro = QLabel(self.tr("Press Start and tap along with the click, as exactly as you can. The first taps and "
                               "the stray ones are discarded and the median is the input latency."))
        intro.setWordWrap(True)
        self.source_combo = QComboBox()
        self.source_combo.addItem(self.tr("Keyboard (Space)"), SOURCE_KEYBOARD)
        if self.midi is not None:
            self.source_combo.addItem(self.tr("MIDI keyboard"), SOURCE_MIDI)
        if self.audio_input is not None:
            self.source_combo.addItem(self.tr("Microphone (a clap or a knock)"), SOURCE_MICROPHONE)
        self.start_button = QPushButton(self.tr("Start"))
        self.start_button.clicked.connect(self.start)
        self.tap_button = QPushButton(self.tr("Tap"))
        self.tap_button.setEnabled(False)
        self.tap_button.pressed.connect(lambda: self.register_tap(self._clock()))
        self.progress_label = QLabel(self.tr("Taps: {count} of {total}").format(count=0, total=CLICK_COUNT))
        self.progress_label.setObjectName("Caption")
        self.result_label = QLabel(self.tr("Not measured"))
        self.result_label.setWordWrap(True)
        enable_reset_on_right_click(self.result_label, self.reset_measurement, self.tr("not measured"))
        buttons = QDialogButtonBox()
        self.use_button = buttons.addButton(self.tr("Use this value"), QDialogButtonBox.ButtonRole.AcceptRole)
        self.use_button.setEnabled(False)
        cancel_button = buttons.addButton(self.tr("Cancel"), QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        cancel_button.setAutoDefault(False)
        row = QHBoxLayout()
        row.addWidget(self.source_combo, 1)
        row.addWidget(self.start_button)
        layout = QVBoxLayout(self)
        layout.addWidget(heading)
        layout.addWidget(intro)
        layout.addLayout(row)
        layout.addWidget(self.tap_button)
        layout.addWidget(self.progress_label)
        layout.addWidget(self.result_label)
        layout.addWidget(buttons)

    def start(self) -> None:
        """Starts the click and listens to the chosen source. A failure opening the speaker or the microphone is
        shown."""
        if self.is_running:
            return
        self.reset_measurement()
        self._metronome = TapMetronome(self._output_factory, self._period_seconds)
        try:
            self._listen()
            self._metronome.start()
        except CodedError as error:
            self._stop_listening()
            self.result_label.setText(error_text(error.info))
            return
        self.is_running = True
        self.start_button.setEnabled(False)
        self.source_combo.setEnabled(False)
        self.tap_button.setEnabled(True)
        self._finish_timer.start()

    def register_tap(self, at: float) -> None:
        """A tap stamped with the `time.monotonic` clock; before starting it does not count."""
        if not self.is_running:
            return
        self._tap_times.append(at)
        self.progress_label.setText(self.tr("Taps: {count} of {total}").format(
            count=len(self._tap_times), total=CLICK_COUNT))

    def reset_measurement(self) -> None:
        """Discards the taps and the measurement; right click on the result leaves it as when opened."""
        self._tap_times = []
        self.latency_ms = None
        self.use_button.setEnabled(False)
        self.result_label.setText(self.tr("Not measured"))
        self.progress_label.setText(self.tr("Taps: {count} of {total}").format(count=0, total=CLICK_COUNT))

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat() and self._source() == SOURCE_KEYBOARD:
            self.register_tap(self._clock())
            return
        super().keyPressEvent(event)

    def done(self, result: int) -> None:
        self._end_run()
        super().done(result)

    def _source(self) -> str:
        return str(self.source_combo.currentData())

    def _listen(self) -> None:
        source = self._source()
        if source == SOURCE_MIDI and self.midi is not None:
            self.midi.note_received.connect(self._on_midi_note)
            self._is_midi_connected = True
            self.midi.acquire_input(MIDI_OWNER)
        elif source == SOURCE_MICROPHONE and self.audio_input is not None:
            self.audio_input.subscribe(self._microphone_hits.on_block)

    def _stop_listening(self) -> None:
        if self._is_midi_connected and self.midi is not None:
            self._is_midi_connected = False
            self.midi.note_received.disconnect(self._on_midi_note)
            self.midi.release_input(MIDI_OWNER)
        if self.audio_input is not None:
            self.audio_input.unsubscribe(self._microphone_hits.on_block)

    def _on_midi_note(self, event: NoteEvent) -> None:
        if event.is_on and event.velocity > 0:
            self.register_tap(self._clock())

    def _finish_if_done(self) -> None:
        if self._metronome is not None and self._metronome.is_finished:
            self._end_run()
            self._show_measurement()

    def _end_run(self) -> None:
        self._finish_timer.stop()
        if self._metronome is not None and self.is_running:
            self._metronome.stop()
        self.is_running = False
        self._stop_listening()
        self.start_button.setEnabled(True)
        self.source_combo.setEnabled(True)
        self.tap_button.setEnabled(False)

    def _show_measurement(self) -> None:
        clicks = self._metronome.click_times if self._metronome is not None else []
        try:
            self.latency_ms = estimate_tap_latency_ms(clicks, self._tap_times)
        except TapCalibrationError as error:
            self.result_label.setText(error_text(error.info))
            return
        self.result_label.setText(self.tr("Input latency: {ms} ms").format(ms=f"{self.latency_ms:.1f}"))
        self.use_button.setEnabled(True)
