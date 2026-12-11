"""The small controls of the recorded tracks: the arm button, the input level, the banner of a recording in progress and
the dialog that adds a recordable track. They only show and ask; the work view acts through TakesSession."""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from zapada.app.mixer.mixer_controls import ZONE_COLORS, ZONE_EDGES
from zapada.app.mixer.tracks_panel import MUTE_SOLO_SIZE
from zapada.app.ui import theme
from zapada.app.ui.data_names import instrument_name
from zapada.app.ui.live_text import bind_call, bind_text, bind_tooltip, translate
from zapada.app.ui.track_visuals import family_label, load_catalog

LEVEL_HEIGHT = 7
ARM_LEVEL_HEIGHT = 3
LEVEL_MIN_WIDTH = 40
PULSE_MILLISECONDS = 500
BANNER_DOT_SIZE = 10


def level_color(level: float) -> QColor:
    """Green, amber near the top and red when it is about to clip, like the mixer meters."""
    for zone, edge in enumerate(ZONE_EDGES[1:]):
        if level <= edge:
            return QColor(ZONE_COLORS[zone])
    return QColor(ZONE_COLORS[-1])


class ArmButton(QToolButton):
    """"R" of a recorded track: red outline, filled while the track is armed. It emits `arm_requested`; the state it
    shows comes from `set_armed` (the session decides whether the track really is armed)."""

    arm_requested = Signal()

    def __init__(self, size: QSize = MUTE_SOLO_SIZE, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ArmButton")
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(size)
        bind_text(self, lambda: translate("Recording", "R", "record arm"))
        bind_tooltip(self, lambda: translate("Recording", "Arm this track: Record goes into it"))
        self.clicked.connect(self._on_clicked)
        self._level = 0.0

    def set_level(self, level: float) -> None:
        """The input level, drawn as a thin bar along the bottom edge while the button is armed."""
        level = min(1.0, max(0.0, level)) if self.isChecked() else 0.0
        if level != self._level:
            self._level = level
            self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._level <= 0.0:
            return
        painter = QPainter(self)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(level_color(self._level))
        inner = self.rect().adjusted(3, 0, -3, -2)
        painter.drawRect(QRectF(inner.left(), inner.bottom() - ARM_LEVEL_HEIGHT + 1,
                                inner.width() * self._level, ARM_LEVEL_HEIGHT))
        painter.end()

    def _on_clicked(self) -> None:
        self.arm_requested.emit()

    def set_armed(self, is_armed: bool) -> None:
        self.blockSignals(True)
        self.setChecked(is_armed)
        self.blockSignals(False)


class InputLevelBar(QWidget):
    """The level of the microphone, from 0 to 1, as a thin bar."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("InputLevel")
        self.setFixedHeight(LEVEL_HEIGHT)
        self.setMinimumWidth(LEVEL_MIN_WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._level = 0.0

    def level(self) -> float:
        return self._level

    def set_level(self, level: float) -> None:
        level = min(1.0, max(0.0, level))
        if level != self._level:
            self._level = level
            self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        radius = self.height() / 2
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.BORDER_STRONG)
        painter.drawRoundedRect(QRectF(self.rect()), radius, radius)
        if self._level > 0.0:
            painter.setBrush(level_color(self._level))
            painter.drawRoundedRect(QRectF(0, 0, self.width() * self._level, self.height()), radius, radius)
        painter.end()


def format_elapsed(seconds: float) -> str:
    """Minutes and seconds of a recording: 0:07, 12:03."""
    whole = int(seconds)
    return f"{whole // 60}:{whole % 60:02d}"


class RecordingBanner(QFrame):
    """The red band of the multitrack bar while recording: a pulsing dot, where it goes, the time and Stop."""

    stop_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("RecordingBanner")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self._track_name = ""
        self._is_dot_on = True
        self.dot = QLabel()
        self.dot.setObjectName("RecordingDot")
        self.dot.setFixedSize(BANNER_DOT_SIZE, BANNER_DOT_SIZE)
        self.message_label = QLabel()
        self.message_label.setObjectName("RecordingMessage")
        self.elapsed_label = QLabel(format_elapsed(0.0))
        self.elapsed_label.setObjectName("RecordingElapsed")
        self.stop_button = QPushButton()
        self.stop_button.setObjectName("RecordingStop")
        self.stop_button.setProperty("size", "small")
        self.stop_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        bind_text(self.stop_button, lambda: translate("Recording", "Stop"))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_2, 1, 2, 1)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.dot)
        layout.addWidget(self.message_label)
        layout.addWidget(self.elapsed_label)
        layout.addWidget(self.stop_button)
        self.stop_button.clicked.connect(self.stop_requested)
        self._pulse = QTimer(self)
        self._pulse.setInterval(PULSE_MILLISECONDS)
        self._pulse.timeout.connect(self._toggle_dot)
        self._paint_dot()
        self.hide()
        bind_call(self, self._retranslate)

    def start(self, track_name: str) -> None:
        self._track_name = track_name
        self._is_dot_on = True
        self._paint_dot()
        self.elapsed_label.setText(format_elapsed(0.0))
        self._retranslate()
        self._pulse.start()
        self.show()

    def finish(self) -> None:
        self._pulse.stop()
        self.hide()

    def set_elapsed(self, seconds: float) -> None:
        self.elapsed_label.setText(format_elapsed(seconds))

    def _retranslate(self) -> None:
        self.message_label.setText(translate("Recording", "Recording into {name}").format(name=self._track_name))

    def _toggle_dot(self) -> None:
        self._is_dot_on = not self._is_dot_on
        self._paint_dot()

    def _paint_dot(self) -> None:
        color = theme.DANGER.name() if self._is_dot_on else "transparent"
        self.dot.setStyleSheet(f"background: {color}; border-radius: {BANNER_DOT_SIZE // 2}px;")


NO_INSTRUMENT = ""


class RecordableTrackDialog(QDialog):
    """Asks for the name and the instrument of a new recordable track. The instrument is a catalog one (it decides how
    the track is transcribed); `default_instrument` is the person's own part."""

    def __init__(self, default_name: str, default_instrument: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("RecordableTrackDialog")
        self.setModal(True)
        self.name_edit = QLineEdit(default_name)
        self.name_edit.setObjectName("RecordableTrackName")
        self.name_edit.selectAll()
        self.instrument_combo = QComboBox()
        self.instrument_combo.setObjectName("RecordableTrackInstrument")
        self.instrument_combo.addItem(translate("Recording", "Not set"), NO_INSTRUMENT)
        entries = sorted((family_label(entry.family), instrument_name(entry.id, entry.name), entry.id)
                         for entry in load_catalog())
        for family, name, instrument_id in entries:
            self.instrument_combo.addItem(f"{name} ({family})", instrument_id)
        self.instrument_combo.setCurrentIndex(max(0, self.instrument_combo.findData(default_instrument)))
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText(translate("Recording", "Add track"))
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setObjectName("RecordableTrackAdd")
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(translate("Recording", "Cancel"))
        form = QFormLayout()
        form.addRow(translate("Recording", "Name"), self.name_edit)
        form.addRow(translate("Recording", "Instrument"), self.instrument_combo)
        hint = QLabel(translate("Recording", "The instrument decides how the track is transcribed into notes."))
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.SPACE_3)
        layout.addLayout(form)
        layout.addWidget(hint)
        layout.addWidget(self.buttons)
        self.setWindowTitle(translate("Recording", "Recordable track"))
        self.setMinimumWidth(380)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

    def track_name(self) -> str:
        return self.name_edit.text().strip()

    def instrument_id(self) -> str:
        return self.instrument_combo.currentData() or NO_INSTRUMENT
