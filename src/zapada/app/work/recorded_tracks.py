"""The recorded tracks in the interface: the lanes, rows and strips that show them, the arm buttons, the banner and the
live waveform while recording, the toast when a version is saved and the menu of each track. It connects TakesSession
(which owns the data and the microphone) with the multitrack, the mixer and the Tracks panel."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import QDialog, QInputDialog, QMessageBox, QWidget

from zapada.app.mixer.multitrack_section import MultitrackSection
from zapada.app.mixer.recorded_lanes import RecordedLaneInfo, RecordedVersion, RecordingProgress
from zapada.app.mixer.recorded_menu import RecordedMenuActions, build_recorded_menu
from zapada.app.mixer.recording_bar import RecordingBar
from zapada.app.mixer.recording_controls import RecordableTrackDialog, format_elapsed
from zapada.app.player.controller import PlayerController
from zapada.app.settings import AppSettings
from zapada.app.ui import theme
from zapada.app.ui.live_text import translate
from zapada.app.viewers.song_viewers import VOICE_FAMILY
from zapada.app.viewers.viewer_catalog import find_instrument
from zapada.app.viewers.viewer_menus import part_color
from zapada.app.work.stage_slots import StageSlots
from zapada.app.work.takes_session import TakesSession
from zapada.audio.takes import track_id_of

# The live waveform and the elapsed time of a recording are redrawn about 30 times a second.
RECORDING_REDRAW_MILLISECONDS = 33


def is_voice_instrument(instrument_id: str) -> bool:
    """The instrument chosen for a track is a voice (the only kind whose recording can be transcribed into lyrics)."""
    instrument = find_instrument(instrument_id) if instrument_id else None
    return instrument is not None and instrument.family == VOICE_FAMILY


class RecordedTracksController(QObject):
    """One per work view. `notice_posted` carries a text, its kind and the (button text, function) pairs of a toast."""

    notice_posted = Signal(str, str, object)

    def __init__(self, takes: TakesSession, controller: PlayerController, multitrack: MultitrackSection,
                 stage_slots: StageSlots, recording_bar: RecordingBar, settings: AppSettings,
                 apply_work_layout: Callable[[], None], request_recording: Callable[[], None],
                 dialog_parent: QWidget) -> None:
        super().__init__(dialog_parent)
        self.takes = takes
        self.controller = controller
        self.multitrack = multitrack
        self.stage_slots = stage_slots
        self.settings = settings
        self._apply_work_layout = apply_work_layout
        self._dialog_parent = dialog_parent
        self.bars = (recording_bar, multitrack.dock.recording_bar)
        self.infos: dict[str, RecordedLaneInfo] = {}
        self.menu = None
        self._recording_term = ""
        self._timer = QTimer(self)
        self._timer.setInterval(RECORDING_REDRAW_MILLISECONDS)
        self._timer.timeout.connect(self._update_recording)
        self._menu_actions = RecordedMenuActions(
            transcribe=self._transcribe, transcribe_lyrics=self._transcribe_lyrics,
            set_instrument=self._set_instrument, choose_take=self._choose_take,
            delete_take=self._delete_take, show_folder=self._show_folder, rename=self._rename, remove=self._remove)
        self._connect(request_recording)

    def _connect(self, request_recording: Callable[[], None]) -> None:
        takes, section = self.takes, self.multitrack
        takes.takes_changed.connect(self.refresh)
        takes.armed_changed.connect(self._on_armed_changed)
        takes.input_level_changed.connect(self._on_input_level)
        takes.recording_changed.connect(self._on_recording_changed)
        takes.take_saved.connect(self._on_take_saved)
        section.add_track_requested.connect(self.add_track)
        section.arm_requested.connect(self._toggle_arm)
        section.recorded_menu_requested.connect(self.show_menu)
        section.record_stop_requested.connect(takes.stop_recording)
        for bar in self.bars:
            bar.record_requested.connect(request_recording)
            bar.add_track_requested.connect(self.add_track)
            bar.camera_selected.connect(self._on_camera_selected)
        panel_bar = self.bars[0]
        panel_bar.arm_requested.connect(self._toggle_arm)
        panel_bar.menu_requested.connect(self.show_menu)

    # The work ----------------------------------------------------------------------------------------------------

    def open_work(self) -> None:
        """The work opened: the cameras to choose from and the recorded tracks it already has."""
        cameras = [] if self.takes.camera is None else self.takes.camera.devices()
        for bar in self.bars:
            bar.set_cameras(cameras, self.settings.take_camera_id)
        self.infos = self._read_infos()
        self.multitrack.set_recorded(self.infos, self.takes.armed_term())
        self._show_tracks()

    def refresh(self) -> None:
        """The tracks or their versions changed: the parts, the lanes, the rows and the strips are read again."""
        self.infos = self._read_infos()
        self.stage_slots.refresh_parts()
        self.stage_slots.refresh_bars()
        self.multitrack.set_recorded(self.infos, self.takes.armed_term())
        self._apply_work_layout()
        self._show_tracks()

    def _read_infos(self) -> dict[str, RecordedLaneInfo]:
        document = self.takes.takes()
        infos = {}
        for track in document.tracks:
            versions = tuple(RecordedVersion(take.id, take.name, take.start_seconds, take.end_seconds)
                             for take in document.takes_of(track.id))
            infos[track.term] = RecordedLaneInfo(track.term, track.id, track.name, track.instrument, versions,
                                                 track.active_take, self.takes.sounding_file(track.id),
                                                 is_voice=is_voice_instrument(track.instrument))
        return infos

    def _show_tracks(self) -> None:
        tracks = []
        for term, info in self.infos.items():
            part = self.stage_slots.find_part(term)
            tracks.append((info, part_color(part) if part is not None else QColor(theme.ACCENT)))
        for bar in self.bars:
            bar.set_tracks(tracks, self.takes.armed_term())

    # Arming and recording ----------------------------------------------------------------------------------------

    def _toggle_arm(self, term: str) -> None:
        self.takes.toggle_arm(track_id_of(term))

    def _on_armed_changed(self, term: str) -> None:
        self.multitrack.set_armed(term)
        for bar in self.bars:
            bar.set_armed(term)

    def _on_input_level(self, level: float) -> None:
        term = self.takes.armed_term()
        self.multitrack.view.set_input_level(term, level)
        self.multitrack.dock.set_input_level(term, level)
        self.bars[0].set_level(term, level)

    def _on_recording_changed(self, is_recording: bool) -> None:
        for bar in self.bars:
            bar.set_recording(is_recording)
        if is_recording:
            self._recording_term = self.takes.armed_term()
            self._update_recording()
            self._timer.start()
        else:
            self._timer.stop()
            self._recording_term = ""
            self.multitrack.view.set_recording(None)

    def _update_recording(self) -> None:
        start, block, peaks = self.takes.recorded_peaks()
        info = self.infos.get(self._recording_term)
        name = info.name if info is not None else ""
        self.multitrack.view.set_recording(RecordingProgress(self._recording_term, start, block, peaks), name)
        elapsed = format_elapsed(len(peaks) * block)
        for bar in self.bars:
            bar.set_elapsed(elapsed)

    def _on_camera_selected(self, camera_id: str) -> None:
        self.settings.take_camera_id = camera_id

    def add_track(self) -> None:
        """"+ Recordable track": asks the name and the instrument and adds the track, armed."""
        instrument = self.controller.mix_state().your_part.instrument or ""
        dialog = RecordableTrackDialog(self.takes.default_track_name(), instrument, self._dialog_parent)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.takes.add_track(dialog.track_name(), dialog.instrument_id())

    # The toast of a saved version --------------------------------------------------------------------------------

    def _on_take_saved(self, track_name: str, file_path: str) -> None:
        term = self.takes.armed_term()
        actions: Sequence[tuple[str, Callable[[], None]]] = (
            (translate("Recording", "Show in folder"), lambda: self._open_folder(file_path)),
            (translate("Recording", "Transcribe"), lambda: self._transcribe_all(term)),
        )
        self.notice_posted.emit(translate("Recording", "Saved in {track}").format(track=track_name), "success",
                                list(actions))

    @staticmethod
    def _open_folder(file_path: str) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(file_path).parent)))

    # The menu of a track -----------------------------------------------------------------------------------------

    def show_menu(self, term: str, global_position: QPoint) -> None:
        info = self.infos.get(term)
        if info is None:
            return
        self.menu = build_recorded_menu(info, self._menu_actions, self._dialog_parent)
        self.menu.popup(global_position)

    def _transcribe(self, term: str) -> None:
        self.stage_slots.transcribe(term)

    def _transcribe_lyrics(self, term: str) -> None:
        self.stage_slots.transcribe_lyrics(term)

    def _transcribe_all(self, term: str) -> None:
        """The toast's Transcribe: the notes of the track and, if it is a voice, its lyrics too."""
        self._transcribe(term)
        info = self.infos.get(term)
        if info is not None and info.is_voice:
            self._transcribe_lyrics(term)

    def _set_instrument(self, term: str, instrument: str) -> None:
        self.takes.set_instrument(track_id_of(term), instrument)

    def _choose_take(self, term: str, take_id: str) -> None:
        self.takes.choose_take(track_id_of(term), take_id)

    def _delete_take(self, term: str, take_id: str) -> None:
        info = self.infos.get(term)
        version = next((entry for entry in info.versions if entry.take_id == take_id), None) if info else None
        if version is None:
            return
        text = translate("Recording", "Delete {version} of {track}? Its audio is removed from the work.").format(
            version=version.name, track=info.name)
        if self._confirm(translate("Recording", "Delete version"), text):
            self.takes.delete_take(take_id)

    def _show_folder(self, term: str) -> None:
        info = self.infos.get(term)
        if info is not None and info.file is not None:
            self._open_folder(str(info.file))

    def _rename(self, term: str) -> None:
        info = self.infos.get(term)
        if info is None:
            return
        name, is_accepted = QInputDialog.getText(self._dialog_parent, translate("Recording", "Rename track"),
                                                 translate("Recording", "Name"), text=info.name)
        if is_accepted and name.strip():
            self.takes.rename_track(info.track_id, name.strip())

    def _remove(self, term: str) -> None:
        info = self.infos.get(term)
        if info is None:
            return
        text = translate("Recording", "Remove {track} and all its versions? The recordings are deleted from the work.")
        if self._confirm(translate("Recording", "Remove track"), text.format(track=info.name)):
            self.takes.remove_track(info.track_id)

    def _confirm(self, title: str, text: str) -> bool:
        answer = QMessageBox.question(self._dialog_parent, title, text,
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes
