"""Click and count-in inside the practice panel: turning the click on, how many bars it counts before starting and an
optional fixed tempo."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFormLayout, QSpinBox, QVBoxLayout, QWidget

from zapada.app.player.controller import PlayerController
from zapada.app.ui import theme
from zapada.app.ui.controls import SegmentedControl
from zapada.app.ui.live_text import bind_call, bind_tooltip, on_language_change
from zapada.app.ui.panel_widgets import SwitchRow, make_button, make_caption, make_label, set_caption_text
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.audio.click import MAX_BPM, MAX_COUNT_IN_BARS, MIN_BPM

AUTOMATIC_BPM = 0


class ClickPanel(QWidget):
    """The metronome and the count-in, at the top of the practice. Without separated tracks it cannot sound: it says so
    and brings the button that fixes it."""

    bpm_edited = Signal()
    separate_requested = Signal()
    beats_requested = Signal()

    def __init__(self, controller: PlayerController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.click_check = SwitchRow(lambda: self.tr("Metronome"),
                                     lambda: self.tr("Metronome over the music, following the tempo of the work  "
                                                     "(Shift+K)"))
        self.count_in_control = SegmentedControl()
        for bars, text in ((0, lambda: self.tr("Off")), (1, lambda: self.tr("1 bar")), (2, lambda: self.tr("2 bars"))):
            self.count_in_control.add_option(str(bars), text)
        self.bpm_spin = QSpinBox()
        self.bpm_spin.setRange(AUTOMATIC_BPM, round(MAX_BPM))
        self.bpm_spin.setSuffix(" bpm")
        self.status_label = make_caption("", "Muted")
        self.separate_button = make_button(
            lambda: self.tr("Separate instruments"),
            lambda: self.tr("The metronome plays over the separated tracks: separate the instruments to use it"),
            "ph.faders")
        self.beats_button = make_button(
            lambda: self.tr("Detect the beat"),
            lambda: self.tr("Find the beats of the song in its audio so the metronome follows its tempo"),
            "painted.metronome")
        form = QFormLayout()
        form.setSpacing(theme.SPACE_2)
        form.addRow(make_label(lambda: self.tr("Fixed tempo")), self.bpm_spin)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_3, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(make_caption(lambda: self.tr("METRONOME AND COUNT-IN"), "SectionTitle"))
        layout.addWidget(self.click_check)
        # The count-in goes below its label: in Spanish the 3 options do not fit beside it in the width of the bar.
        layout.addWidget(make_label(lambda: self.tr("Count-in")))
        layout.addWidget(self.count_in_control)
        layout.addLayout(form)
        layout.addWidget(self.status_label)
        layout.addWidget(self.separate_button)
        layout.addWidget(self.beats_button)
        bind_tooltip(self.count_in_control, lambda: self.tr("Bars of click before playing starts from a pause."))
        bind_tooltip(self.bpm_spin,
                     lambda: self.tr("Use this tempo instead of the one of the work (0: the one of the work)."))
        enable_reset_on_right_click(self.count_in_control, lambda: self.count_in_control.choose("0"),
                                    lambda: self.tr("Off"))
        enable_reset_on_right_click(self.bpm_spin, lambda: self.bpm_spin.setValue(AUTOMATIC_BPM),
                                    lambda: self.tr("Auto"))
        self.click_check.toggled.connect(controller.set_click_enabled)
        self.count_in_control.selected.connect(lambda key: controller.set_count_in_bars(int(key)))
        self.bpm_spin.valueChanged.connect(self._on_bpm_changed)
        self.separate_button.clicked.connect(self.separate_requested)
        self.beats_button.clicked.connect(self.beats_requested)
        controller.click_changed.connect(self.refresh)
        bind_call(self, self._fill_texts)
        self.refresh()
        on_language_change(self, self.refresh)

    def _fill_texts(self) -> None:
        self.bpm_spin.setSpecialValueText(self.tr("Auto"))

    def toggle_click(self) -> None:
        self.controller.set_click_enabled(not self.controller.click_settings().is_enabled)

    def cycle_count_in(self) -> None:
        bars = self.controller.click_settings().count_in_bars
        self.controller.set_count_in_bars((bars + 1) % (MAX_COUNT_IN_BARS + 1))

    def _on_bpm_changed(self, bpm: int) -> None:
        self.controller.set_click_bpm(None if bpm == AUTOMATIC_BPM else float(max(round(MIN_BPM), bpm)))
        self.bpm_edited.emit()

    def refresh(self) -> None:
        settings = self.controller.click_settings()
        for widget, apply in ((self.click_check, lambda: self.click_check.setChecked(settings.is_enabled)),
                              (self.count_in_control, lambda: self.count_in_control.set_current(
                                  str(settings.count_in_bars))),
                              (self.bpm_spin, lambda: self.bpm_spin.setValue(round(settings.bpm or AUTOMATIC_BPM)))):
            widget.blockSignals(True)
            apply()
            widget.blockSignals(False)
        needs_separation = not self.controller.can_click() and not self.controller.are_tracks_loaded()
        if needs_separation:
            status = self.tr("The metronome needs the separated tracks.")
        elif not self.controller.can_click():
            status = self.tr("The metronome needs a beat: detect the beat, mark the bars (B) or set a fixed tempo.")
        elif self.controller.is_counting_in():
            status = self.tr("Counting in...")
        else:
            status = ""
        set_caption_text(self.status_label, status)
        self.separate_button.setVisible(needs_separation)
        self.beats_button.setVisible(not needs_separation and not self.controller.can_click())

