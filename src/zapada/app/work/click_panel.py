"""Clic, cuenta previa e historial de práctica dentro del panel de práctica: activar el clic, cuántos compases cuenta
antes de arrancar, un tempo fijo opcional, y el tiempo practicado, la racha de días y la precisión por loop."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QMessageBox, QSpinBox, QVBoxLayout, QWidget

from zapada.app.player.controller import PlayerController
from zapada.app.player.transport import format_precise_time
from zapada.app.ui import theme
from zapada.app.ui.live_text import bind_call, bind_tooltip, on_language_change
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.work.panels import make_button, make_caption, make_label
from zapada.app.work.practice_journal import PracticeJournal
from zapada.audio.click import MAX_BPM, MAX_COUNT_IN_BARS, MIN_BPM

SECONDS_PER_MINUTE = 60
MINUTES_PER_HOUR = 60
AUTOMATIC_BPM = 0


class ClickPanel(QWidget):
    bpm_edited = Signal()

    def __init__(self, controller: PlayerController, journal: PracticeJournal, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.journal = journal
        self.click_check = QCheckBox()
        self.count_in_combo = QComboBox()
        for bars in range(MAX_COUNT_IN_BARS + 1):
            self.count_in_combo.addItem("", bars)
        self.bpm_spin = QSpinBox()
        self.bpm_spin.setRange(AUTOMATIC_BPM, round(MAX_BPM))
        self.bpm_spin.setSuffix(" bpm")
        self.status_label = make_caption("", "Muted")
        self.total_label = make_caption("", "Muted")
        self.loops_label = make_caption("", "Muted")
        self.clear_button = make_button(lambda: self.tr("Delete history"),
                                        lambda: self.tr("Delete the practice time and scores of this work."),
                                        "ph.trash")
        form = QFormLayout()
        form.setSpacing(theme.SPACE_2)
        form.addRow(make_label(lambda: self.tr("Count-in")), self.count_in_combo)
        form.addRow(make_label(lambda: self.tr("Fixed tempo")), self.bpm_spin)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_3, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(make_caption(lambda: self.tr("CLICK AND COUNT-IN"), "SectionTitle"))
        layout.addWidget(self.click_check)
        layout.addLayout(form)
        layout.addWidget(self.status_label)
        layout.addWidget(make_caption(lambda: self.tr("PRACTICE HISTORY"), "SectionTitle"))
        layout.addWidget(self.total_label)
        layout.addWidget(self.loops_label)
        layout.addWidget(self.clear_button)
        bind_tooltip(self.click_check, lambda: self.tr("Metronome over the music, following the tempo of the work."))
        bind_tooltip(self.count_in_combo, lambda: self.tr("Bars of click before playing starts from a pause."))
        bind_tooltip(self.bpm_spin, lambda: self.tr("Use this tempo instead of the one of the work (0: the one of the work)."))
        enable_reset_on_right_click(self.count_in_combo, lambda: self.count_in_combo.setCurrentIndex(0),
                                    lambda: self.tr("Off"))
        enable_reset_on_right_click(self.bpm_spin, lambda: self.bpm_spin.setValue(AUTOMATIC_BPM), lambda: self.tr("Auto"))
        self.click_check.toggled.connect(controller.set_click_enabled)
        self.count_in_combo.currentIndexChanged.connect(
            lambda _index: controller.set_count_in_bars(self.count_in_combo.currentData()))
        self.bpm_spin.valueChanged.connect(self._on_bpm_changed)
        self.clear_button.clicked.connect(self._confirm_clear)
        controller.click_changed.connect(self.refresh)
        journal.changed.connect(self.refresh_history)
        bind_call(self, self._fill_texts)
        self.refresh()
        on_language_change(self, self.refresh)

    def _fill_texts(self) -> None:
        self.click_check.setText(self.tr("Metronome click"))
        names = (self.tr("Off"), self.tr("1 bar"), self.tr("2 bars"))
        for position in range(self.count_in_combo.count()):
            self.count_in_combo.setItemText(position, names[self.count_in_combo.itemData(position)])
        self.bpm_spin.setSpecialValueText(self.tr("Auto"))

    def toggle_click(self) -> None:
        self.controller.set_click_enabled(not self.controller.click_settings().is_enabled)

    def cycle_count_in(self) -> None:
        bars = self.controller.click_settings().count_in_bars
        self.controller.set_count_in_bars((bars + 1) % (MAX_COUNT_IN_BARS + 1))

    def _on_bpm_changed(self, bpm: int) -> None:
        self.controller.set_click_bpm(None if bpm == AUTOMATIC_BPM else float(max(round(MIN_BPM), bpm)))
        self.bpm_edited.emit()

    def _confirm_clear(self) -> None:
        answer = QMessageBox.question(
            self, self.tr("Delete history"), self.tr("Delete the practice time and scores of this work? This cannot be undone."))
        if answer == QMessageBox.StandardButton.Yes:
            self.journal.clear_history()

    def format_duration(self, seconds: float) -> str:
        minutes = round(seconds / SECONDS_PER_MINUTE)
        if minutes >= MINUTES_PER_HOUR:
            return self.tr("{hours} h {minutes} min").format(hours=minutes // MINUTES_PER_HOUR,
                                                             minutes=minutes % MINUTES_PER_HOUR)
        if minutes >= 1:
            return self.tr("{minutes} min").format(minutes=minutes)
        return self.tr("{seconds} s").format(seconds=round(seconds))

    def refresh(self) -> None:
        settings = self.controller.click_settings()
        for widget, apply in ((self.click_check, lambda: self.click_check.setChecked(settings.is_enabled)),
                              (self.count_in_combo, lambda: self.count_in_combo.setCurrentIndex(
                                  self.count_in_combo.findData(settings.count_in_bars))),
                              (self.bpm_spin, lambda: self.bpm_spin.setValue(round(settings.bpm or AUTOMATIC_BPM)))):
            widget.blockSignals(True)
            apply()
            widget.blockSignals(False)
        if not self.controller.can_click():
            self.status_label.setText(self.tr("The click needs the separated tracks and a tempo (mark the bars or detect them)."))
        elif self.controller.is_counting_in():
            self.status_label.setText(self.tr("Counting in..."))
        else:
            self.status_label.setText("")
        self.refresh_history()

    def refresh_history(self) -> None:
        journal = self.journal
        self.total_label.setText(self.tr("Total: {total}  ·  this week: {week}  ·  streak: {days} days").format(
            total=self.format_duration(journal.total_seconds()), week=self.format_duration(journal.week_seconds()),
            days=journal.day_streak()))
        lines = []
        for summary in journal.loop_summaries():
            name = (self.tr("{start} to {end}").format(start=format_precise_time(summary.loop[0]),
                                                       end=format_precise_time(summary.loop[1]))
                    if summary.loop else self.tr("Whole work"))
            line = self.tr("{name}: {time}, up to {speed} %").format(
                name=name, time=self.format_duration(summary.seconds), speed=summary.best_speed_percent)
            if summary.chord_accuracy is not None:
                line += self.tr(", chords {accuracy} %").format(accuracy=round(summary.chord_accuracy))
            lines.append(line)
        self.loops_label.setText("\n".join(lines) if lines else self.tr("Nothing practiced yet."))
