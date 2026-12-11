"""The recording strip of the Tracks panel and of the docked mixer: the record button, why it cannot record, the camera,
"+ Recordable track" and, in the panel, one row per recorded track with its arm button and input level. It only shows
and asks; WorkView (with TakesSession) acts."""
from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QColor, QContextMenuEvent
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from zapada.app.mixer.recorded_lanes import RecordedLaneInfo
from zapada.app.mixer.recording_controls import ArmButton, InputLevelBar
from zapada.app.ui import theme
from zapada.app.ui.data_names import instrument_name
from zapada.app.ui.live_text import bind_call, bind_text, bind_tooltip, translate
from zapada.app.ui.record_chip import RecordChip
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.work.take_camera import CameraDevice

ROW_DOT_SIZE = 8


def add_track_button() -> QPushButton:
    """"+ Recordable track", the same in the multitrack bar and the Tracks panel."""
    button = QPushButton()
    button.setObjectName("AddRecordableTrack")
    button.setProperty("size", "small")
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    bind_text(button, lambda: translate("Recording", "+ Recordable track"))
    bind_tooltip(button, lambda: translate("Recording", "Add a track to record yourself playing into"))
    return button


class RecordedTrackRow(QFrame):
    """A recorded track in the Tracks panel: its name, how many versions it has, the arm button and, while armed, the
    input level. Right click opens the track menu."""

    arm_requested = Signal(str)
    menu_requested = Signal(str, QPoint)

    def __init__(self, info: RecordedLaneInfo, color: QColor, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.info = info
        self.color = color
        self.term = info.term
        self.setObjectName("TrackRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        dot = QLabel()
        dot.setFixedSize(ROW_DOT_SIZE, ROW_DOT_SIZE)
        dot.setStyleSheet(f"background: {color.name()}; border-radius: {ROW_DOT_SIZE // 2}px;")
        self.name_label = QLabel(info.name)
        self.name_label.setObjectName("TrackName")
        self.detail_label = QLabel()
        self.detail_label.setObjectName("TrackDetail")
        self.level = InputLevelBar()
        self.level.hide()
        self.arm_button = ArmButton()
        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(1)
        text.addWidget(self.name_label)
        text.addWidget(self.detail_label)
        text.addWidget(self.level)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_1, 3, theme.SPACE_1, 3)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(dot)
        layout.addLayout(text, 1)
        layout.addWidget(self.arm_button)
        self.arm_button.arm_requested.connect(lambda: self.arm_requested.emit(self.term))
        bind_call(self, self._retranslate)

    def set_armed(self, is_armed: bool) -> None:
        self.arm_button.set_armed(is_armed)
        self.level.setVisible(is_armed)
        if not is_armed:
            self.level.set_level(0.0)

    def set_level(self, level: float) -> None:
        self.level.set_level(level)

    def _retranslate(self) -> None:
        versions = len(self.info.versions)
        instrument = instrument_name(self.info.instrument) if self.info.instrument else ""
        count = translate("Recording", "%n versions", None, versions) if versions \
            else translate("Recording", "Nothing recorded yet")
        self.detail_label.setText(" · ".join(part for part in (instrument, count) if part))

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        self.menu_requested.emit(self.term, event.globalPos())
        event.accept()


class RecordingBar(QFrame):
    """Record, camera and recorded tracks. With `shows_tracks` False (the docked mixer, whose strips are the tracks)
    only the record button and its tools stay."""

    record_requested = Signal()
    add_track_requested = Signal()
    camera_selected = Signal(str)
    arm_requested = Signal(str)
    menu_requested = Signal(str, QPoint)

    def __init__(self, shows_tracks: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("RecordingBar")
        self.shows_tracks = shows_tracks
        self.rows: dict[str, RecordedTrackRow] = {}
        self._is_recording = False
        self.title_label = QLabel()
        self.title_label.setObjectName("TrackDetail")
        self.add_button = add_track_button()
        self.record_button = RecordChip()
        bind_call(self, lambda: self.record_button.set_stop_label(translate("Recording", "Stop")))
        self.reason_label = QLabel()
        self.reason_label.setObjectName("Muted")
        self.reason_label.setWordWrap(True)
        self.reason_label.hide()
        self.camera_label = QLabel()
        self.camera_label.setObjectName("TrackDetail")
        bind_text(self.camera_label, lambda: translate("Recording", "Camera"))
        self.camera_combo = QComboBox()
        self.camera_combo.setObjectName("TakeCamera")
        bind_tooltip(self.camera_combo, lambda: translate(
            "Recording", "Also record this camera's video with each take; it can be added to the exported video"))
        self.camera_row = QWidget()
        camera_layout = QHBoxLayout(self.camera_row)
        camera_layout.setContentsMargins(theme.SPACE_1, 0, theme.SPACE_1, 0)
        camera_layout.setSpacing(theme.SPACE_1)
        camera_layout.addWidget(self.camera_label)
        camera_layout.addWidget(self.camera_combo, 1)
        self.camera_row.setVisible(False)
        header = QHBoxLayout()
        header.setContentsMargins(theme.SPACE_1, 0, theme.SPACE_1, 0)
        header.setSpacing(theme.SPACE_1)
        header.addWidget(self.title_label)
        header.addStretch(1)
        header.addWidget(self.record_button)
        reason_row = QHBoxLayout()
        reason_row.setContentsMargins(theme.SPACE_1, 0, theme.SPACE_1, 0)
        reason_row.addWidget(self.reason_label)
        add_row = QHBoxLayout()
        add_row.setContentsMargins(theme.SPACE_1, 0, theme.SPACE_1, 0)
        add_row.addWidget(self.add_button)
        add_row.addStretch(1)
        self.rows_layout = QVBoxLayout()
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(2)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_1, 0, 0)
        layout.setSpacing(2)
        layout.addLayout(header)
        layout.addLayout(reason_row)
        layout.addWidget(self.camera_row)
        layout.addLayout(add_row)
        layout.addLayout(self.rows_layout)
        self.record_button.clicked.connect(self.record_requested)
        self.add_button.clicked.connect(self.add_track_requested)
        self.camera_combo.activated.connect(lambda index: self.camera_selected.emit(self.camera_combo.itemData(index)))
        enable_reset_on_right_click(self.camera_combo, self._reset_camera, lambda: translate("Recording", "no camera"))
        bind_call(self, self._retranslate)

    def set_cameras(self, devices: list[CameraDevice], selected_id: str) -> None:
        """The cameras to choose from (with none connected the row is hidden); an empty `selected_id` is no camera."""
        self.camera_combo.blockSignals(True)
        self.camera_combo.clear()
        self.camera_combo.addItem(translate("Recording", "No camera"), "")
        for device in devices:
            self.camera_combo.addItem(device.name, device.id)
        self.camera_combo.setCurrentIndex(max(0, self.camera_combo.findData(selected_id)))
        self.camera_combo.blockSignals(False)
        self.camera_row.setVisible(bool(devices))

    def _reset_camera(self) -> None:
        if self.camera_combo.currentIndex() != 0:
            self.camera_combo.setCurrentIndex(0)
            self.camera_selected.emit("")

    def set_record_block(self, reason: str) -> None:
        """Why recording is not possible ("" if it is): the button stays faint, with the reason in its tooltip and on a
        line."""
        self.record_button.set_block_reason(reason)
        self.reason_label.setText(reason)
        self.reason_label.setVisible(bool(reason) and not self._is_recording)

    def set_recording(self, is_recording: bool) -> None:
        self._is_recording = is_recording
        self.record_button.set_recording(is_recording)
        self.camera_combo.setEnabled(not is_recording)
        self.add_button.setEnabled(not is_recording)
        self.reason_label.setVisible(bool(self.reason_label.text()) and not is_recording)

    def set_elapsed(self, text: str) -> None:
        """The time of the recording in progress, shown on the record button next to "Stop"."""
        self.record_button.set_elapsed_text(text)

    def set_tracks(self, tracks: list[tuple[RecordedLaneInfo, QColor]], armed_term: str) -> None:
        """One row per recorded track; the rows that stay the same are kept."""
        if not self.shows_tracks:
            return
        if [(row.info, row.color) for row in self.rows.values()] != tracks:
            for row in self.rows.values():
                self.rows_layout.removeWidget(row)
                row.hide()
                row.deleteLater()
            self.rows = {}
            for info, color in tracks:
                row = RecordedTrackRow(info, color)
                row.arm_requested.connect(self.arm_requested)
                row.menu_requested.connect(self.menu_requested)
                self.rows[info.term] = row
                self.rows_layout.addWidget(row)
        self.set_armed(armed_term)

    def set_armed(self, armed_term: str) -> None:
        for term, row in self.rows.items():
            row.set_armed(term == armed_term)

    def set_level(self, armed_term: str, level: float) -> None:
        row = self.rows.get(armed_term)
        if row is not None:
            row.set_level(level)

    def _retranslate(self) -> None:
        self.title_label.setText(translate("Recording", "Recorded tracks"))
        if self.camera_combo.count():
            self.camera_combo.setItemText(0, translate("Recording", "No camera"))
