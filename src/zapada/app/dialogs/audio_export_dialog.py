"""Export audio dialog: the current mix and/or separated tracks, as 24-bit WAV, FLAC or MP3, of the whole
work or of the A-B loop, in a folder and with a name. The mix audio is the current one (I play, volumes, mutes, pan and
equalizer) with the view's speed and transposition; the dialog says so and does not change it. The tracks are the
mixer's tree (zapada.audio.track_tree): a family (Vocals, Drums, Other) exports its whole track and opens with its caret
to its children (lead vocal and backing vocals, the drum pieces, the instruments taken out of Other), each exported
alone. On accept, `request()` builds the `export-audio` job request (zapada.works.audio_export), with each track's
name in the person's language for its file name."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from zapada.app.dialogs.export_common import (
    ValidatedDialog,
    is_home_folder,
    music_folder,
    safe_file_stem,
    selected_loop,
)
from zapada.app.player.transport import format_precise_time
from zapada.app.ui import theme
from zapada.app.ui.controls import SegmentedControl
from zapada.app.ui.expand_caret import CARET_SIZE, ExpandCaret
from zapada.app.ui.live_text import bind_call, bind_text, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.ui.track_visuals import track_label
from zapada.audio.equalizer import EqChain
from zapada.audio.track_tree import TrackNode, walk
from zapada.works.audio_export import AUDIO_FORMATS, DEFAULT_FORMAT, AudioExportRequest

RANGE_WHOLE, RANGE_LOOP = "whole", "loop"


@dataclass(frozen=True)
class AudioExportContext:
    """What the work view knows now and the export honors. `gains` are the track mix gains (None: the original
    plays); `tracks` is the tree of separated tracks and `with_audio`, those that have their own file (None: all)."""

    work_root: Path
    title: str
    tracks: tuple[TrackNode, ...]
    loop: tuple[float, float] | None
    speed_percent: int
    transpose: int
    is_coupled: bool
    gains: dict[str, float] | None
    pans: dict[str, float] = field(default_factory=dict)
    equalizers: dict[str, EqChain] = field(default_factory=dict)
    fine_semitones: float = 0.0
    output_folder: Path = field(default_factory=music_folder)
    with_audio: frozenset[str] | None = None


def default_name(title: str, folder: Path, audio_format: str = DEFAULT_FORMAT) -> str:
    """The work title, with a number if the folder already has a mix file with that name."""
    name = safe_file_stem(title)
    extension = AUDIO_FORMATS[audio_format].extension
    candidate, number = name, 2
    while (folder / f"{candidate}{extension}").exists():
        candidate = f"{name} ({number})"
        number += 1
    return candidate


class AudioExportDialog(ValidatedDialog):
    """Export audio: builds the request and validates it; the work view queues it as a job."""

    def __init__(self, context: AudioExportContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("AudioExportDialog")
        self.context = context
        self.setMinimumWidth(520)
        bind_call(self, lambda: self.setWindowTitle(translate("AudioExportDialog", "Export audio")))
        title = QLabel()
        title.setObjectName("Title")
        bind_text(title, lambda: translate("AudioExportDialog", "Export audio"))
        self.mix_check = QCheckBox()
        bind_text(self.mix_check, lambda: translate("AudioExportDialog", "The current mix"))
        self.mix_check.setChecked(True)
        self.track_checks: dict[str, QCheckBox] = {}
        self.track_rows: dict[str, QWidget] = {}
        self.track_carets: dict[str, ExpandCaret] = {}
        tracks_box = QWidget()
        tracks_layout = QVBoxLayout(tracks_box)
        tracks_layout.setContentsMargins(0, 0, 0, 0)
        tracks_layout.setSpacing(theme.SPACE_1)
        tracks_layout.addWidget(self.mix_check)
        has_families = any(node.children for node in context.tracks)
        for node in walk(context.tracks):
            tracks_layout.addWidget(self._track_row(node, has_families))
        self._refresh_track_rows()
        self.format = SegmentedControl()
        for key in AUDIO_FORMATS:
            self.format.add_option(key, key.upper())
        self.format.set_current(DEFAULT_FORMAT)
        self.range = SegmentedControl()
        self.range.add_option(RANGE_WHOLE, lambda: translate("AudioExportDialog", "Whole work"))
        self.range.add_option(RANGE_LOOP, self._loop_text, self._loop_tooltip)
        self.range.button(RANGE_LOOP).setEnabled(context.loop is not None)

        self.folder_edit = QLineEdit(str(context.output_folder))
        self.choose_button = QPushButton()
        bind_text(self.choose_button, lambda: translate("AudioExportDialog", "Choose..."))
        self.choose_button.clicked.connect(self.choose_folder)
        folder_row = QWidget()
        folder_layout = QHBoxLayout(folder_row)
        folder_layout.setContentsMargins(0, 0, 0, 0)
        folder_layout.setSpacing(theme.SPACE_2)
        folder_layout.addWidget(self.folder_edit, 1)
        folder_layout.addWidget(self.choose_button)
        self.name_edit = QLineEdit(default_name(context.title, context.output_folder))
        self.mix_label = QLabel()
        self.mix_label.setObjectName("Caption")
        self.mix_label.setWordWrap(True)
        bind_text(self.mix_label, self._mix_text)
        self.error_label = QLabel()
        self.error_label.setObjectName("Error")
        self.error_label.setWordWrap(True)
        form = QFormLayout()
        form.setSpacing(theme.SPACE_3)
        rows = (
            (lambda: translate("AudioExportDialog", "Export"), tracks_box),
            (lambda: translate("AudioExportDialog", "Format"), self.format),
            (lambda: translate("AudioExportDialog", "Range"), self.range),
            (lambda: translate("AudioExportDialog", "Folder"), folder_row),
            (lambda: translate("AudioExportDialog", "Name"), self.name_edit),
        )
        for text, widget in rows:
            label = QLabel()
            bind_text(label, text)
            form.addRow(label, widget)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.export_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.export_button.setProperty("variant", "primary")
        bind_text(self.export_button, lambda: translate("AudioExportDialog", "Export"))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_4)
        layout.addWidget(title)
        layout.addLayout(form)
        layout.addWidget(self.mix_label)
        layout.addWidget(self.error_label)
        layout.addStretch(1)
        layout.addWidget(self.buttons)
        self.mix_check.toggled.connect(self.validate)
        self.folder_edit.textChanged.connect(self.validate)
        self.name_edit.textChanged.connect(self.validate)
        bind_call(self, self.validate)
        self._enable_resets()

    def _track_row(self, node: TrackNode, has_families: bool) -> QWidget:
        """A track: its caret if it is a family, and its check (off if it has no file of its own)."""
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(theme.SPACE_5 * node.depth(), 0, 0, 0)
        layout.setSpacing(theme.SPACE_1)
        if node.children:
            caret = ExpandCaret(lambda: translate("AudioExportDialog", "Show or hide its parts"))
            caret.toggled.connect(lambda _is_open: self._refresh_track_rows())
            self.track_carets[node.id] = caret
            layout.addWidget(caret)
        elif has_families:
            layout.addSpacing(CARET_SIZE + theme.SPACE_1)
        check = QCheckBox()
        bind_text(check, lambda node=node: track_label(node))
        with_audio = self.context.with_audio
        check.setEnabled(with_audio is None or node.id in with_audio)
        check.toggled.connect(self.validate)
        self.track_checks[node.id] = check
        layout.addWidget(check, 1)
        self.track_rows[node.id] = row
        return row

    def _refresh_track_rows(self) -> None:
        """Each child shows while all its families are open."""
        open_ids = {track for track, caret in self.track_carets.items() if caret.isChecked()}
        for node in walk(self.context.tracks):
            self.track_rows[node.id].setHidden(not open_ids.issuperset(node.ancestors))

    def _enable_resets(self) -> None:
        enable_reset_on_right_click(self.mix_check, lambda: self.mix_check.setChecked(True),
                                    lambda: translate("AudioExportDialog", "on"))
        for check in self.track_checks.values():
            enable_reset_on_right_click(check, lambda check=check: check.setChecked(False),
                                        lambda: translate("AudioExportDialog", "off"))
        enable_reset_on_right_click(self.format, lambda: self.format.choose(DEFAULT_FORMAT),
                                    DEFAULT_FORMAT.upper())
        enable_reset_on_right_click(self.range, lambda: self.range.choose(RANGE_WHOLE),
                                    lambda: translate("AudioExportDialog", "Whole work"))
        enable_reset_on_right_click(self.folder_edit, lambda: self.folder_edit.setText(str(self.context.output_folder)))
        enable_reset_on_right_click(self.name_edit, lambda: self.name_edit.setText(
            default_name(self.context.title, self.context.output_folder)))

    # Textos ----------------------------------------------------------------------------------------------------------

    def _loop_text(self) -> str:
        if self.context.loop is None:
            return translate("AudioExportDialog", "Loop A-B")
        start, end = self.context.loop
        return translate("AudioExportDialog", "Loop {start} to {end}").format(
            start=format_precise_time(start), end=format_precise_time(end))

    def _loop_tooltip(self) -> str:
        if self.context.loop is None:
            return translate("AudioExportDialog", "Mark an A-B loop first (press L)")
        return ""

    def _mix_text(self) -> str:
        context = self.context
        if context.gains is None:
            sound = translate("AudioExportDialog", "The mix is the original recording")
        else:
            sound = translate("AudioExportDialog", "The mix is the current track mix (Play along, volumes, mutes, "
                                                   "pan and equalizer)")
        details = [translate("AudioExportDialog", "at {percent}% speed").format(percent=context.speed_percent)]
        if context.transpose:
            details.append(translate("AudioExportDialog", "transposed {semitones:+d} semitones", None,
                                     abs(context.transpose)).format(semitones=context.transpose))
        if context.is_coupled:
            details.append(translate("AudioExportDialog", "pitch and tempo coupled"))
        return f"{sound}, {', '.join(details)}."

    # Destination choice and validation -------------------------------------------------------------------------------

    def choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, translate("AudioExportDialog", "Save the audio in"), self.folder_edit.text())
        if folder:
            self.folder_edit.setText(folder)

    def output_folder(self) -> Path | None:
        """The destination folder; None while what is typed is not the full path of a folder."""
        text = self.folder_edit.text().strip()
        path = Path(text).expanduser()
        if not text or not path.is_absolute() or path.is_file():
            return None
        return path

    def selected_tracks(self) -> tuple[str, ...]:
        """The checked tracks, in the tree's order: a family is its whole track, a child that child alone (a closed
        family keeps the children checked before closing it)."""
        return tuple(track for track, check in self.track_checks.items() if check.isChecked() and check.isEnabled())

    def problem(self) -> str:
        """Why it cannot be exported yet (empty if it can)."""
        if not self.mix_check.isChecked() and not self.selected_tracks():
            return translate("AudioExportDialog", "Choose the mix or at least one track")
        folder = self.output_folder()
        if folder is None:
            return translate("AudioExportDialog", "Choose the folder where to save the audio")
        if is_home_folder(folder):
            return translate("AudioExportDialog", "Choose a folder inside your home folder (for example music), "
                                                  "not the home folder itself")
        if not safe_file_stem(self.name_edit.text(), fallback=""):
            return translate("AudioExportDialog", "Write a name for the files")
        return ""

    def request(self) -> AudioExportRequest:
        """The export-audio job request with the chosen options and the current mix, speed and transposition."""
        context = self.context
        start_seconds, end_seconds = selected_loop(context.loop, self.range.current() == RANGE_LOOP)
        return AudioExportRequest(
            work_root=context.work_root, output_dir=self.output_folder(), name=self.name_edit.text().strip(),
            audio_format=self.format.current(), is_mix=self.mix_check.isChecked(), tracks=self.selected_tracks(),
            start_seconds=start_seconds, end_seconds=end_seconds,
            speed=context.speed_percent / 100, pitch_semitones=context.transpose,
            fine_semitones=context.fine_semitones, is_coupled=context.is_coupled, gains=context.gains,
            pans=context.pans or None, equalizers=context.equalizers or None, is_original_audio=context.gains is None,
            track_names=self._track_file_names() or None)

    def _track_file_names(self) -> dict[str, str]:
        """The name each chosen track takes in its file name: the one the dialog shows."""
        return {track: self.track_checks[track].text() for track in self.selected_tracks()}


def audio_job_label(title: str) -> str:
    return translate("AudioExportDialog", "Export audio: {work}").format(work=title)

