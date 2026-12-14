"""Tuner: listens to the microphone chosen in Settings and shows the nearest note and how many cents it
deviates, with a needle. Chromatic, or with the open strings of an instrument sheet (the target note is the
nearest string). The reference A (415 to 466 Hz) is saved in Settings. It only listens while the window is open.
What it shows comes from `tuning.PitchTracker`, which holds the note and averages the readings so it does not jump."""
from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from zapada.app.player.pitch_speed import DEFAULT_REFERENCE_HZ, MAX_REFERENCE_HZ, MIN_REFERENCE_HZ
from zapada.app.settings import AppSettings
from zapada.app.tasks.error_messages import error_text
from zapada.app.ui import theme
from zapada.app.ui.controls import Stepper
from zapada.app.ui.data_names import instrument_name, tuning_name
from zapada.app.ui.live_text import bind_call, bind_text, bind_tooltip, on_language_change, relabel_combo, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.ui.style_sheet import repolish
from zapada.app.ui.workers import LatestTask
from zapada.audio import tuning
from zapada.audio.audio_input import AudioInput
from zapada.errors import CodedError
from zapada.instruments.catalog import Instrument, load_catalog

# How often the latest input is analyzed (ms), the pace the tracker counts its readings in.
ANALYSIS_INTERVAL_MS = round(tuning.READING_INTERVAL_SECONDS * 1000)
# Seconds of audio kept (more than enough for what is analyzed).
BUFFER_SECONDS = 1.0
# Within this tolerance (cents) the needle is painted as in tune.
IN_TUNE_CENTS = 5.0
NEEDLE_RANGE_CENTS = 50.0
CHROMATIC = ""
# Item data holding the name a tuning is stored under in the catalog, which its shown name is derived from.
STORED_NAME_ROLE = Qt.ItemDataRole.UserRole + 1


class NeedleMeter(QWidget):
    """A scale from -50 to +50 cents with a needle; green when in tune."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.cents: float | None = None
        self.setMinimumSize(320, 90)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_cents(self, cents: float | None) -> None:
        self.cents = cents
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        margin = theme.SPACE_4
        left, right = margin, self.width() - margin
        baseline = self.height() - theme.SPACE_3
        for tick in range(-50, 51, 10):
            x = left + (tick + NEEDLE_RANGE_CENTS) / (2 * NEEDLE_RANGE_CENTS) * (right - left)
            length = 22 if tick == 0 else 12
            painter.setPen(QPen(theme.TEXT_MUTED if tick == 0 else theme.TEXT_FAINT, 2 if tick == 0 else 1))
            painter.drawLine(QPointF(x, baseline), QPointF(x, baseline - length))
        if self.cents is None:
            return
        shown = max(-NEEDLE_RANGE_CENTS, min(NEEDLE_RANGE_CENTS, self.cents))
        x = left + (shown + NEEDLE_RANGE_CENTS) / (2 * NEEDLE_RANGE_CENTS) * (right - left)
        color: QColor = theme.SUCCESS if abs(self.cents) <= IN_TUNE_CENTS else theme.ACCENT_TEXT
        painter.setPen(QPen(color, 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(x, baseline + 2), QPointF(x, theme.SPACE_2))
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QRectF(x - 5, baseline - 4, 10, 10))


class TunerDialog(QDialog):
    def __init__(self, settings: AppSettings, audio_input: AudioInput, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.audio_input = audio_input
        self.setObjectName("TunerDialog")
        self.setModal(False)
        self.detector = tuning.PitchDetector()
        self.reference_hz = settings.tuner_reference_hz
        self.tracker = tuning.PitchTracker(float(self.reference_hz))
        self.last_reading: tuning.PitchReading | None = None
        self.state: tuning.TunerState | None = None
        self.is_listening = False
        self._hint: Callable[[], str] | None = None
        self._blocks: deque[np.ndarray] = deque()
        self._buffered_frames = 0
        self._sample_rate = 0
        self._lock = threading.Lock()
        self._instruments = [instrument for instrument in load_catalog().instruments if instrument.tunings]
        self._task = LatestTask("read the tuner", self)
        self._task.finished.connect(self._show_reading)
        self._task.failed.connect(self._show_failure)
        self._timer = QTimer(self)
        self._timer.setInterval(ANALYSIS_INTERVAL_MS)
        self._timer.timeout.connect(self._analyze)
        self._build_ui()
        bind_call(self, lambda: self.setWindowTitle(translate("TunerDialog", "Tuner")))

    def _build_ui(self) -> None:
        self.heading = QLabel()
        self.heading.setObjectName("Title")
        bind_text(self.heading, lambda: translate("TunerDialog", "Tuner"))
        self.microphone_label = QLabel()
        self.microphone_label.setObjectName("Caption")
        self.note_label = QLabel("-")
        self.note_label.setObjectName("TunerNote")
        self.note_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        note_font = theme.tabular_font(56)
        note_font.setBold(True)
        self.note_label.setFont(note_font)
        self.cents_label = QLabel()
        self.cents_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cents_label.setFont(theme.tabular_font(theme.FONT_SIZE + 3))
        self.hint_label = QLabel()
        self.hint_label.setObjectName("Caption")
        self.hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint_label.setWordWrap(True)
        self.meter = NeedleMeter()
        self.instrument_combo = QComboBox()
        self.tuning_combo = QComboBox()
        self.strings_label = QLabel()
        self.strings_label.setObjectName("Caption")
        self.strings_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.reference_stepper = Stepper(lambda: translate("TunerDialog", "Reference A 1 Hz lower"),
                                         lambda: translate("TunerDialog", "Reference A 1 Hz higher"))
        self.reference_stepper.set_caption(lambda: translate("TunerDialog", "A ="))
        self.reference_stepper.step_requested.connect(self._step_reference)
        enable_reset_on_right_click(self.reference_stepper, lambda: self.set_reference(DEFAULT_REFERENCE_HZ),
                                    f"{DEFAULT_REFERENCE_HZ} Hz")
        bind_tooltip(self.reference_stepper, lambda: translate("TunerDialog", "Reference pitch of the A4 note"))
        self._fill_instruments()
        self.instrument_combo.currentIndexChanged.connect(self._on_instrument_changed)
        self.tuning_combo.currentIndexChanged.connect(self._refresh_strings)
        bind_tooltip(self.instrument_combo, lambda: translate(
            "TunerDialog", "Chromatic, or the open strings of an instrument"))
        controls = QHBoxLayout()
        controls.addWidget(self.instrument_combo, 1)
        controls.addWidget(self.tuning_combo, 1)
        controls.addWidget(self.reference_stepper)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_3)
        layout.addWidget(self.heading)
        layout.addWidget(self.microphone_label)
        layout.addWidget(self.note_label)
        layout.addWidget(self.meter)
        layout.addWidget(self.cents_label)
        layout.addWidget(self.hint_label)
        layout.addLayout(controls)
        layout.addWidget(self.strings_label)
        self.setMinimumWidth(420)
        self.set_reference(self.reference_hz)
        self._select_saved_instrument()
        self._show_idle()
        on_language_change(self, self._relabel_tunings)
        bind_call(self, self._refresh_hint)

    def _fill_instruments(self) -> None:
        self.instrument_combo.addItem("", CHROMATIC)
        for instrument in self._instruments:
            self.instrument_combo.addItem("", instrument.id)
        names = {instrument.id: instrument.name for instrument in self._instruments}
        relabel_combo(self, self.instrument_combo, lambda instrument_id: (
            translate("TunerDialog", "Chromatic") if instrument_id == CHROMATIC
            else instrument_name(instrument_id, names[instrument_id])))

    def _select_saved_instrument(self) -> None:
        index = max(0, self.instrument_combo.findData(self.settings.tuner_instrument))
        self.instrument_combo.setCurrentIndex(index)
        self._on_instrument_changed()

    def _current_instrument(self) -> Instrument | None:
        instrument_id = self.instrument_combo.currentData()
        return next((instrument for instrument in self._instruments if instrument.id == instrument_id), None)

    def _on_instrument_changed(self) -> None:
        instrument = self._current_instrument()
        self.tuning_combo.blockSignals(True)
        self.tuning_combo.clear()
        if instrument is not None:
            for tuning_option in instrument.tunings:
                self.tuning_combo.addItem(tuning_name(tuning_option.name), tuning_option.strings)
                self.tuning_combo.setItemData(self.tuning_combo.count() - 1, tuning_option.name, STORED_NAME_ROLE)
        self.tuning_combo.blockSignals(False)
        self.tuning_combo.setVisible(instrument is not None and self.tuning_combo.count() > 1)
        self.settings.tuner_instrument = self.instrument_combo.currentData() or CHROMATIC
        self._refresh_strings()

    def _relabel_tunings(self) -> None:
        for index in range(self.tuning_combo.count()):
            self.tuning_combo.setItemText(index, tuning_name(self.tuning_combo.itemData(index, STORED_NAME_ROLE)))

    @property
    def target_strings(self) -> tuple[int, ...]:
        """The chosen open strings (MIDI notes); empty in chromatic mode."""
        if self._current_instrument() is None:
            return ()
        return tuple(self.tuning_combo.currentData() or ())

    def _refresh_strings(self) -> None:
        strings = self.target_strings
        self.strings_label.setVisible(bool(strings))
        self.strings_label.setText("  ".join(tuning.note_name(note) for note in strings))
        self._configure_tracker()

    def _configure_tracker(self) -> None:
        """The reference or the strings changed: the tracker starts over and the needle waits for the next note."""
        previous = self.tracker.state
        self.tracker.configure(float(self.reference_hz), self.target_strings)
        if previous is not None and self.tracker.state is None:
            self.state = None
            self._show_idle()

    def set_reference(self, reference_hz: int) -> None:
        self.reference_hz = max(MIN_REFERENCE_HZ, min(MAX_REFERENCE_HZ, int(reference_hz)))
        self.settings.tuner_reference_hz = self.reference_hz
        self.reference_stepper.set_value_text(str(self.reference_hz), self.reference_hz == DEFAULT_REFERENCE_HZ)
        self._configure_tracker()

    def _step_reference(self, direction: int) -> None:
        self.set_reference(self.reference_hz + direction)

    def _show_microphone(self) -> None:
        name = self.audio_input.device_name
        self.microphone_label.setText(translate("TunerDialog", "Microphone: {name}").format(
            name=name or translate("TunerDialog", "system default")))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._show_microphone()
        self.start_listening()

    def hideEvent(self, event) -> None:
        self.stop_listening()
        super().hideEvent(event)

    def start_listening(self) -> None:
        if self.is_listening:
            return
        try:
            self.audio_input.subscribe(self._on_block)
        except CodedError as error:
            info = error.info
            self._set_hint(lambda: error_text(info))
            return
        self.is_listening = True
        self._timer.start()
        self._show_idle()

    def stop_listening(self) -> None:
        if not self.is_listening:
            return
        self._timer.stop()
        self._task.cancel()
        self.audio_input.unsubscribe(self._on_block)
        self.is_listening = False
        self.tracker.reset()
        self.state = None
        with self._lock:
            self._blocks.clear()
            self._buffered_frames = 0

    def _on_block(self, block: np.ndarray, sample_rate: int) -> None:
        """Runs on the audio thread: it only stores the block."""
        with self._lock:
            self._sample_rate = sample_rate
            self._blocks.append(block)
            self._buffered_frames += len(block)
            limit = int(BUFFER_SECONDS * sample_rate)
            while self._buffered_frames - len(self._blocks[0]) >= limit:
                self._buffered_frames -= len(self._blocks.popleft())

    def _latest_window(self) -> tuple[np.ndarray, int] | None:
        with self._lock:
            needed = int(tuning.ANALYSIS_SECONDS * self._sample_rate)
            if self._sample_rate == 0 or self._buffered_frames < needed:
                return None
            return np.concatenate(self._blocks)[-needed:], self._sample_rate

    def _analyze(self) -> None:
        latest = self._latest_window()
        if latest is None or self._task.is_running:
            return
        window, sample_rate = latest
        self._task.start(self.detector.detect, window, sample_rate, float(self.reference_hz))

    def _show_failure(self, message: str) -> None:
        self._set_hint(lambda: message)

    def _set_hint(self, text: Callable[[], str]) -> None:
        """Shows a hint that is rebuilt when the language changes."""
        self._hint = text
        self._refresh_hint()

    def _refresh_hint(self) -> None:
        self.hint_label.setText(self._hint() if self._hint is not None else "")

    def _show_reading(self, reading: tuning.PitchReading | None) -> None:
        if reading is not None:
            self.last_reading = reading
        state = self.tracker.update(None if reading is None else reading.frequency_hz)
        if state == self.state:
            return
        self.state = state
        if state is None:
            self.last_reading = None
            self._show_idle()
            return
        self.note_label.setText(tuning.note_name(state.midi_note))
        self.meter.set_cents(state.cents)
        self.cents_label.setText(self._cents_text(state.shown_cents))
        is_in_tune = abs(state.shown_cents) <= IN_TUNE_CENTS
        self._set_hint(lambda: self._direction_text(is_in_tune, state.shown_cents))
        self.cents_label.setProperty("in_tune", is_in_tune)
        repolish(self.cents_label)

    @staticmethod
    def _cents_text(cents: int) -> str:
        return f"{cents:+d} ¢"

    @staticmethod
    def _direction_text(is_in_tune: bool, cents: int) -> str:
        if is_in_tune:
            return translate("TunerDialog", "In tune")
        return (translate("TunerDialog", "Too high: tune it down") if cents > 0
                else translate("TunerDialog", "Too low: tune it up"))

    def _show_idle(self) -> None:
        self.note_label.setText("-")
        self.meter.set_cents(None)
        self.cents_label.setText("")
        self._set_hint(lambda: translate("TunerDialog", "Play a note near the microphone") if self.is_listening
                       else translate("TunerDialog", "The microphone is not available"))

    def done(self, result: int) -> None:
        self.stop_listening()
        super().done(result)
