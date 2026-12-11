"""Controls of the wait mode and of the keyboard with lights inside the practice panel: on, hand, statistics, summary
and restart; and the lights of the keyboard, which work with or without the wait."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QSpinBox, QVBoxLayout, QWidget

from zapada.app.shortcuts import SHORTCUTS_BY_ID, tooltip_with_keys
from zapada.app.tasks.error_messages import error_text
from zapada.app.ui import theme
from zapada.app.ui.live_text import bind_call, bind_tooltip, on_language_change
from zapada.app.ui.panel_widgets import SwitchRow, make_button, make_caption, make_label, set_caption_text
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.viewers.note_index import HAND_LEFT, HAND_RIGHT
from zapada.app.work.wait_mode import MAX_TOLERANCE_SECONDS, MIN_TOLERANCE_SECONDS, HandChoice, Stats
from zapada.app.work.wait_session import (
    DEFAULT_TOLERANCE_MS,
    INPUT_MIDI,
    INPUT_PIANO,
    INPUT_SOURCES,
    INPUT_VOICE,
    MILLISECONDS,
    WaitSession,
)


class KeyLightsPanel(QWidget):
    """Keyboard with lights: a switch of its own, because it works without the wait mode. Without a chosen MIDI output
    it says why nothing lights up and brings the button that opens the Settings."""

    output_settings_requested = Signal()

    def __init__(self, session: WaitSession, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self.switch_row = SwitchRow(lambda: self.tr("Light the keys"),
                                    lambda: self.tr("Light on your keyboard the notes of the hand you practice."))
        self.status_label = make_caption("", "Muted")
        self.output_button = make_button(lambda: self.tr("Choose the MIDI output..."),
                                         lambda: self.tr("Opens the Settings to pick the MIDI output of the keyboard"),
                                         "ph.gear-six")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_3, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(make_caption(lambda: self.tr("KEYBOARD WITH LIGHTS"), "SectionTitle"))
        layout.addWidget(self.switch_row)
        layout.addWidget(self.status_label)
        layout.addWidget(self.output_button)
        self.switch_row.toggled.connect(session.set_lights_enabled)
        self.output_button.clicked.connect(self.output_settings_requested)
        enable_reset_on_right_click(self.switch_row, lambda: self.switch_row.setChecked(False), lambda: self.tr("off"))
        session.state_changed.connect(self.refresh)
        self.refresh()
        on_language_change(self, self.refresh)

    def toggle(self) -> None:
        self.switch_row.switch.toggle()

    def refresh(self) -> None:
        session = self.session
        self.switch_row.switch.blockSignals(True)
        self.switch_row.setChecked(session.is_lighting)
        self.switch_row.switch.blockSignals(False)
        needs_output = not session.midi.has_output()
        if session.is_lighting and needs_output:
            status = self.tr("No MIDI output chosen: the keys cannot light.")
        elif session.is_lighting:
            status = self.tr("Lighting the keys of the hand to practice (channel {channel}).").format(
                channel=session.guide_channel)
        else:
            status = ""
        set_caption_text(self.status_label, status)
        self.output_button.setVisible(needs_output)


class WaitPanel(QWidget):
    """The wait mode in the practice panel: the switch, the hand and the input that move it forward, its statistics
    and the summary of each section; it also holds the keyboard with lights (`lights_panel`)."""

    def __init__(self, session: WaitSession, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self.toggle_button = make_button("", "", "ph.keyboard", "primary")
        self.hand_combo = QComboBox()
        for choice in HandChoice:
            self.hand_combo.addItem("", choice)
        self.tolerance_spin = QSpinBox()
        self.tolerance_spin.setRange(round(MIN_TOLERANCE_SECONDS * MILLISECONDS),
                                     round(MAX_TOLERANCE_SECONDS * MILLISECONDS))
        self.tolerance_spin.setSuffix(" ms")
        self.tolerance_spin.setValue(DEFAULT_TOLERANCE_MS)
        # What moves the wait forward: the MIDI keyboard or, with an audio input, the microphone (COMP-05).
        self.source_combo = QComboBox()
        # The names are long: the combo shrinks to the width of the panel instead of widening it.
        self.source_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.source_combo.setMinimumContentsLength(12)
        for source in INPUT_SOURCES:
            self.source_combo.addItem("", source)
        self.status_label = make_caption("", "Muted")
        self.stats_label = make_caption("", "Muted")
        self.summary_label = make_caption("", "Muted")
        self.error_label = QLabel()
        self.error_label.setObjectName("Muted")
        self.error_label.setWordWrap(True)
        theme.bind_style_sheet(self.error_label, lambda: f"color: {theme.DANGER.name()};")
        self.reset_button = make_button(lambda: self.tr("Reset counts"), lambda: self.tr("Clear hits and wrong notes."),
                                        "ph.arrow-counter-clockwise")
        self.lights_panel = KeyLightsPanel(session)
        form = QFormLayout()
        form.setSpacing(theme.SPACE_2)
        form.addRow(make_label(lambda: self.tr("Hand to practice")), self.hand_combo)
        form.addRow(make_label(lambda: self.tr("Tolerance")), self.tolerance_spin)
        self.source_label = make_label(lambda: self.tr("Advance with"))
        form.addRow(self.source_label, self.source_combo)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_3, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(make_caption(lambda: self.tr("WAIT MODE"), "SectionTitle"))
        layout.addWidget(make_caption(
            lambda: self.tr("Playback stops at each chord of your hand until you play it on the MIDI keyboard or sing "
                            "or play it into the microphone.")
        ))
        layout.addLayout(form)
        layout.addWidget(self.toggle_button)
        layout.addWidget(self.status_label)
        layout.addWidget(self.stats_label)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.reset_button)
        layout.addWidget(self.error_label)
        bind_tooltip(self.toggle_button, lambda: tooltip_with_keys(self.tr("Stop at each chord until you play it."),
                                                                   SHORTCUTS_BY_ID["toggle_wait_mode"]))
        self.toggle_button.clicked.connect(self.toggle)
        bind_tooltip(self.tolerance_spin, lambda: self.tr(
            "How far apart the notes of a chord may be to count as well played. Saved with the loop that is set."))
        enable_reset_on_right_click(self.tolerance_spin, lambda: session.edit_tolerance(None),
                                    f"{DEFAULT_TOLERANCE_MS} ms")
        self.tolerance_spin.valueChanged.connect(self._on_tolerance_changed)
        session.tolerance_changed.connect(self._show_tolerance)
        self.hand_combo.currentIndexChanged.connect(self._on_hand_changed)
        self.source_combo.currentIndexChanged.connect(self._on_source_changed)
        enable_reset_on_right_click(self.source_combo, lambda: self.source_combo.setCurrentIndex(
            self.source_combo.findData(INPUT_MIDI)), lambda: self.tr("MIDI keyboard"))
        bind_tooltip(self.source_combo, lambda: self.tr(
            "What moves the wait forward. The microphone picks up the speakers: use headphones."))
        self.reset_button.clicked.connect(self._reset)
        session.state_changed.connect(self.refresh)
        session.stats_changed.connect(self.refresh)
        session.pass_completed.connect(self._show_summary)
        self._summary = ""
        bind_call(self, self._fill_hand_combo)
        bind_call(self, self._fill_source_combo)
        has_microphone = session.microphone is not None
        self.source_label.setVisible(has_microphone)
        self.source_combo.setVisible(has_microphone)
        self.refresh()
        on_language_change(self, self.refresh)

    def toggle(self) -> None:
        self.session.set_enabled(not self.session.is_enabled)

    def toggle_microphone(self) -> None:
        """Switches between the MIDI keyboard and the microphone (voice or a single-note instrument)."""
        is_midi = self.session.input_source == INPUT_MIDI
        self.source_combo.setCurrentIndex(self.source_combo.findData(INPUT_VOICE if is_midi else INPUT_MIDI))

    def toggle_lights(self) -> None:
        self.lights_panel.toggle()

    def _fill_hand_combo(self) -> None:
        names = {HandChoice.BOTH: self.tr("Both hands"), HandChoice.RIGHT: self.tr("Right hand"),
                 HandChoice.LEFT: self.tr("Left hand")}
        for position in range(self.hand_combo.count()):
            self.hand_combo.setItemText(position, names[self.hand_combo.itemData(position)])

    def _fill_source_combo(self) -> None:
        names = {INPUT_MIDI: self.tr("MIDI keyboard"),
                 INPUT_VOICE: self.tr("Microphone: voice or single-note instrument"),
                 INPUT_PIANO: self.tr("Microphone: acoustic piano (experimental)")}
        for position in range(self.source_combo.count()):
            self.source_combo.setItemText(position, names[self.source_combo.itemData(position)])

    def _on_source_changed(self) -> None:
        source = self.source_combo.currentData()
        if source is not None and source != self.session.input_source:
            self.session.set_input_source(source)

    def _on_hand_changed(self) -> None:
        choice = self.hand_combo.currentData()
        if choice is not None and choice != self.session.hand_choice:
            self.session.set_hand_choice(choice)

    def _on_tolerance_changed(self, milliseconds: int) -> None:
        if milliseconds != self.session.tolerance_ms():
            self.session.edit_tolerance(milliseconds)

    def _show_tolerance(self) -> None:
        self.tolerance_spin.blockSignals(True)
        self.tolerance_spin.setValue(self.session.tolerance_ms())
        self.tolerance_spin.blockSignals(False)

    def _reset(self) -> None:
        self._summary = ""
        self.session.reset_stats()

    def _show_summary(self, stats: Stats) -> None:
        self._summary = self.tr("Section done: {line}").format(line=self._stats_line(stats))
        self.refresh()

    def _stats_line(self, stats: Stats) -> str:
        parts = []
        for hand, name in ((HAND_RIGHT, self.tr("Right hand")), (HAND_LEFT, self.tr("Left hand"))):
            item = stats.hand(hand)
            if item.hits or item.wrong:
                parts.append(self.tr("{hand}: hits {hits}, wrong {wrong}, {accuracy} %").format(
                    hand=name, hits=item.hits, wrong=item.wrong, accuracy=round(item.accuracy or 0)))
        return "  ·  ".join(parts) if parts else self.tr("nothing played yet")

    def _score_line(self, stats: Stats) -> str:
        total = stats.total()
        if not total.chords_total:
            return ""
        current, best = self.session.streak()
        return self.tr("Chords: %n of {total} well played ({accuracy} %)  ·  streak {current} (best {best})", None,
                       total.chords_ok).format(total=total.chords_total, accuracy=round(total.chord_accuracy or 0),
                                               current=current, best=best)

    def refresh(self) -> None:
        session = self.session
        label = self.tr("Stop wait mode") if session.is_enabled else self.tr("Start wait mode")
        self.toggle_button.setText(tooltip_with_keys(label, SHORTCUTS_BY_ID["toggle_wait_mode"]))
        if not session.is_enabled:
            self.status_label.setText(self.tr("Off. The recording plays normally."))
        elif not session.has_chords():
            self.status_label.setText(self.tr("There are no notes of this hand in the section."))
        elif session.is_waiting:
            self.status_label.setText(self.tr("Waiting for you to play the chord."))
        elif session.is_using_microphone():
            self.status_label.setText(self.tr("Listening to the microphone."))
        else:
            name = session.midi.input_name()
            self.status_label.setText(self.tr("Keyboard: {port}").format(port=name) if name
                                      else self.tr("No MIDI keyboard connected."))
        stats_text = "\n".join(line for line in (self._stats_line(session.stats()), self._score_line(session.stats()))
                               if line)
        set_caption_text(self.stats_label, stats_text if session.is_enabled else "")
        set_caption_text(self.summary_label, self._summary if session.is_enabled else "")
        errors = session.midi.errors() if session.is_enabled else []
        if session.is_enabled and session.is_using_microphone() and session.microphone.error:
            errors = [*errors, session.microphone.error]
        set_caption_text(self.error_label, "\n".join(error_text(error) for error in errors))
        self.reset_button.setVisible(session.is_enabled)
        self.hand_combo.setCurrentIndex(self.hand_combo.findData(session.hand_choice))
        self.source_combo.setCurrentIndex(self.source_combo.findData(session.input_source))
