"""The "Metronome" strip of the mixer: the metronome as one more track, with its switch, M and volume, and the reason in
one line when it cannot sound. The panel only shows and asks; whoever uses it (MixSection) talks to the player."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from zapada.app.mixer.tracks_panel import TrackVolume, make_toggle_letter
from zapada.app.ui import theme
from zapada.app.ui.controls import ToggleSwitch
from zapada.app.ui.live_text import bind_call, bind_text, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.audio.click import DEFAULT_CLICK_VOLUME_PERCENT, ClickSettings


class ClickStrip(QFrame):
    enabled_requested = Signal(bool)
    mute_requested = Signal(bool)
    volume_requested = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TrackRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self._can_click = False
        self.power_button = ToggleSwitch()
        self.power_button.setObjectName("ClickPower")
        self.title_label = QLabel()
        bind_text(self.title_label, lambda: translate("ClickStrip", "Metronome"))
        self.reason_label = QLabel()
        self.reason_label.setObjectName("Muted")
        self.reason_label.setWordWrap(True)
        self.reason_label.hide()
        self.mute_button = make_toggle_letter(lambda: translate("TracksPanel", "M", "mute"), "MuteButton",
                                              lambda: translate("ClickStrip", "Mute the click"))
        self.volume = TrackVolume(theme.ACCENT, default_percent=DEFAULT_CLICK_VOLUME_PERCENT)
        self.volume.meter.hide()
        row = self.title_row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(theme.SPACE_2)
        row.addWidget(self.power_button)
        row.addWidget(self.title_label)
        row.addStretch(1)
        row.addWidget(self.mute_button)
        row.addWidget(self.volume)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_1, 3, theme.SPACE_1, 3)
        layout.setSpacing(2)
        layout.addLayout(row)
        layout.addWidget(self.reason_label)
        self.power_button.toggled.connect(self.enabled_requested)
        self.mute_button.toggled.connect(self.mute_requested)
        self.volume.volume_changed.connect(self.volume_requested)
        enable_reset_on_right_click(self.mute_button, lambda: self.mute_button.setChecked(False),
                                    lambda: translate("TracksPanel", "off"))
        bind_call(self, self._refresh_tooltip)

    def apply(self, settings: ClickSettings, can_click: bool) -> None:
        """Brings the strip up to date with the player without emitting requests; without separated tracks or without a
        beat it stays off."""
        self._can_click = can_click
        for button, is_checked in ((self.power_button, settings.is_enabled), (self.mute_button, settings.is_muted)):
            button.blockSignals(True)
            button.setChecked(is_checked)
            button.blockSignals(False)
        self.volume.set_volume(settings.volume_percent)
        for child in (self.power_button, self.mute_button, self.volume):
            child.setEnabled(can_click)
        self._refresh_tooltip()

    def set_reason(self, text: str) -> None:
        """The reason the metronome cannot sound, in one line under the strip (empty: hidden)."""
        self.reason_label.setText(text)
        self.reason_label.setVisible(bool(text))
        self._reserve_reason_height()

    def resizeEvent(self, event: QResizeEvent) -> None:
        """The reason wraps and the parents (a stack, a splitter) do not ask for height for width: the strip asks for
        the height its text needs at its width, so it is not squeezed and its second line cut."""
        super().resizeEvent(event)
        self._reserve_reason_height()

    def _reserve_reason_height(self) -> None:
        needed = 0
        if self.reason_label.isVisibleTo(self):
            layout = self.layout()
            margins = layout.contentsMargins()
            frame = self.frameWidth()
            reason = self.reason_label.heightForWidth(self.width() - margins.left() - margins.right() - 2 * frame)
            needed = (2 * frame + margins.top() + margins.bottom() + self.title_row.sizeHint().height()
                      + layout.spacing() + reason)
        if needed != self.minimumHeight():
            self.setMinimumHeight(needed)

    def _refresh_tooltip(self) -> None:
        if self._can_click:
            self.power_button.setToolTip(translate("ClickStrip",
                                                   "Metronome click over the music, following the tempo of the work"))
        else:
            self.power_button.setToolTip(translate(
                "ClickStrip", "The click needs the separated tracks and a tempo (mark the bars or detect them)"))
        self.setToolTip(self.power_button.toolTip())
