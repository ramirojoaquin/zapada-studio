"""The "Takes" strip of the mixer (COMP-04): the record button and one lane per recorded take, with its editable name,
M, S, volume and delete (with confirmation). It only shows and asks; whoever uses it (WorkView with TakesSession and
the player) acts."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QVBoxLayout, QWidget

from zapada.app.mixer.mixer_controls import PanControl
from zapada.app.mixer.tracks_panel import TrackVolume, make_toggle_letter
from zapada.app.ui import theme
from zapada.app.ui.controls import IconButton
from zapada.app.ui.live_text import bind_call, bind_text, bind_tooltip, translate
from zapada.app.ui.record_chip import RecordChip
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.work.take_camera import CameraDevice
from zapada.audio.mix_state import MixState
from zapada.audio.takes import Take
from zapada.audio.track_tree import track_settings


class TakeRow(QFrame):
    """Una toma: nombre, M, S, volumen y borrar."""

    mute_toggled = Signal(str, bool)
    solo_toggled = Signal(str, bool)
    volume_changed = Signal(str, int)
    pan_changed = Signal(str, int)
    rename_requested = Signal(str, str)
    delete_requested = Signal(str)

    def __init__(self, take: Take, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.take = take
        self.setObjectName("TrackRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.name_edit = QLineEdit(take.name)
        self.name_edit.setObjectName("TakeName")
        self.mute_button = make_toggle_letter(lambda: translate("TracksPanel", "M", "mute"), "MuteButton",
                                              lambda: translate("TakesStrip", "Mute this take"))
        self.solo_button = make_toggle_letter(lambda: translate("TracksPanel", "S", "solo"), "SoloButton",
                                              lambda: translate("TakesStrip", "Play only this take"))
        self.volume = TrackVolume(theme.ACCENT)
        self.volume.set_compact(True)
        self.pan = PanControl()
        self.delete_button = IconButton("ph.trash", lambda: translate("TakesStrip", "Delete this take"))
        self.delete_button.setObjectName("TakeDelete")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_1, 3, theme.SPACE_1, 3)
        layout.setSpacing(theme.SPACE_1)
        layout.addWidget(self.name_edit, 1)
        layout.addWidget(self.mute_button)
        layout.addWidget(self.solo_button)
        layout.addWidget(self.volume)
        layout.addWidget(self.pan)
        layout.addWidget(self.delete_button)
        self.name_edit.editingFinished.connect(self._on_name_edited)
        self.mute_button.toggled.connect(lambda is_muted: self.mute_toggled.emit(take.term, is_muted))
        self.solo_button.toggled.connect(lambda is_solo: self.solo_toggled.emit(take.term, is_solo))
        self.volume.volume_changed.connect(lambda percent: self.volume_changed.emit(take.term, percent))
        self.pan.value_changed.connect(lambda percent: self.pan_changed.emit(take.term, percent))
        self.delete_button.clicked.connect(self._on_delete_clicked)
        enable_reset_on_right_click(self.mute_button, lambda: self.mute_button.setChecked(False),
                                    lambda: translate("TracksPanel", "off"))
        enable_reset_on_right_click(self.solo_button, lambda: self.solo_button.setChecked(False),
                                    lambda: translate("TracksPanel", "off"))

    def apply(self, state: MixState) -> None:
        """Brings M, S and volume up to date with the mixer without emitting requests."""
        settings = track_settings(state, self.take.term)
        for button, is_checked in ((self.mute_button, settings.is_muted), (self.solo_button, settings.is_soloed)):
            button.blockSignals(True)
            button.setChecked(is_checked)
            button.blockSignals(False)
        self.volume.set_volume(settings.volume_percent)
        self.pan.set_value(settings.pan_percent)

    def _on_name_edited(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            self.name_edit.setText(self.take.name)
        elif name != self.take.name:
            self.rename_requested.emit(self.take.id, name)

    def _on_delete_clicked(self) -> None:
        answer = QMessageBox.question(
            self, translate("TakesStrip", "Delete take"),
            translate("TakesStrip", "Delete \"{name}\"? The recording is removed from the work and this cannot be "
                                    "undone.").format(name=self.take.name))
        if answer == QMessageBox.StandardButton.Yes:
            self.delete_requested.emit(self.take.id)


class TakesStrip(QFrame):
    """The record button and the list of takes. Without takes or a recording only the button stays."""

    record_requested = Signal()
    mute_requested = Signal(str, bool)
    solo_requested = Signal(str, bool)
    volume_requested = Signal(str, int)
    pan_requested = Signal(str, int)
    camera_selected = Signal(str)
    rename_requested = Signal(str, str)
    delete_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TakesStrip")
        self.rows: dict[str, TakeRow] = {}
        self._state = MixState()
        self._is_recording = False
        self._take_count = 0
        self.title_label = QLabel()
        self.title_label.setObjectName("TrackDetail")
        self.record_button = RecordChip()
        self.reason_label = QLabel()
        self.reason_label.setObjectName("Muted")
        self.reason_label.setWordWrap(True)
        self.reason_label.hide()
        self.record_label = QLabel()
        self.record_label.setObjectName("TrackDetail")
        header = QHBoxLayout()
        header.setContentsMargins(theme.SPACE_1, 0, theme.SPACE_1, 0)
        header.setSpacing(theme.SPACE_1)
        header.addWidget(self.title_label)
        header.addWidget(self.record_label, 1)
        header.addWidget(self.record_button)
        reason_row = QHBoxLayout()
        reason_row.setContentsMargins(theme.SPACE_1, 0, theme.SPACE_1, 0)
        reason_row.addWidget(self.reason_label)
        self.camera_label = QLabel()
        self.camera_label.setObjectName("TrackDetail")
        bind_text(self.camera_label, lambda: translate("TakesStrip", "Camera"))
        self.camera_combo = QComboBox()
        self.camera_combo.setObjectName("TakeCamera")
        bind_tooltip(self.camera_combo, lambda: translate(
            "TakesStrip", "Also record this camera's video with each take; it can be added to the exported video"))
        self.camera_row = QWidget()
        camera_layout = QHBoxLayout(self.camera_row)
        camera_layout.setContentsMargins(theme.SPACE_1, 0, theme.SPACE_1, 0)
        camera_layout.setSpacing(theme.SPACE_1)
        camera_layout.addWidget(self.camera_label)
        camera_layout.addWidget(self.camera_combo, 1)
        self.camera_row.setVisible(False)
        self.rows_layout = QVBoxLayout()
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(2)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.SPACE_1, 0, 0)
        layout.setSpacing(2)
        layout.addLayout(header)
        layout.addLayout(reason_row)
        layout.addWidget(self.camera_row)
        layout.addLayout(self.rows_layout)
        self.record_button.clicked.connect(self.record_requested)
        self.camera_combo.activated.connect(lambda index: self.camera_selected.emit(self.camera_combo.itemData(index)))
        enable_reset_on_right_click(self.camera_combo, self._reset_camera, lambda: translate("TakesStrip", "no camera"))
        bind_call(self, self._retranslate)

    def set_cameras(self, devices: list[CameraDevice], selected_id: str) -> None:
        """The list of cameras to choose from (with none connected, the row is hidden); an empty `selected_id` is no
        camera."""
        self.camera_combo.blockSignals(True)
        self.camera_combo.clear()
        self.camera_combo.addItem(translate("TakesStrip", "No camera"), "")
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
        self.reason_label.setVisible(bool(self.reason_label.text()) and not is_recording)
        self._retranslate()

    def set_takes(self, takes: list[Take]) -> None:
        """Builds one row per take; those that stay the same are kept (a slider mid-drag does not break)."""
        self._take_count = len(takes)
        self._retranslate()
        if [(row.take.id, row.take.name) for row in self.rows.values()] != [(take.id, take.name) for take in takes]:
            for row in self.rows.values():
                self.rows_layout.removeWidget(row)
                row.deleteLater()
            self.rows = {}
            for take in takes:
                row = TakeRow(take)
                row.mute_toggled.connect(self.mute_requested)
                row.solo_toggled.connect(self.solo_requested)
                row.volume_changed.connect(self.volume_requested)
                row.pan_changed.connect(self.pan_requested)
                row.rename_requested.connect(self.rename_requested)
                row.delete_requested.connect(self.delete_requested)
                self.rows[take.id] = row
                self.rows_layout.addWidget(row)
        self.apply_state(self._state)

    def apply_state(self, state: MixState) -> None:
        self._state = state
        for row in self.rows.values():
            row.apply(state)

    def _retranslate(self) -> None:
        self.title_label.setText(translate("TakesStrip", "Takes ({count})").format(count=self._take_count))
        self.record_label.setText(translate("TakesStrip", "Recording...") if self._is_recording else "")
        if self.camera_combo.count():
            self.camera_combo.setItemText(0, translate("TakesStrip", "No camera"))
