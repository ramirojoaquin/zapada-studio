"""Diálogo Exportar audio (COMP-19): la mezcla actual y/o pistas separadas, en WAV de 24 bits, FLAC o MP3, de la obra
entera o del loop A-B, en una carpeta y con un nombre. El audio de la mezcla es el de hoy (Yo toco, volúmenes,
silencios, panorama y ecualizador) con la velocidad y la transposición de la vista; el diálogo lo dice y no lo cambia.
Al aceptar, `request()` arma el pedido del trabajo `export-audio` (zapada.works.audio_export)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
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

from zapada.app.player.transport import format_precise_time
from zapada.app.ui import theme
from zapada.app.ui.controls import SegmentedControl
from zapada.app.ui.data_names import track_name
from zapada.app.ui.live_text import bind_call, bind_text, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.audio.equalizer import EqChain
from zapada.works.audio_export import AUDIO_FORMATS, DEFAULT_FORMAT, AudioExportRequest

MUSIC_DIR = Path.home() / "music"
RANGE_WHOLE, RANGE_LOOP = "whole", "loop"
UNSAFE_NAME = re.compile(r"[/\\\x00-\x1f]+")


@dataclass(frozen=True)
class AudioExportContext:
    """Lo que la vista de obra sabe hoy y la exportación respeta. `gains` son las ganancias de la mezcla de pistas
    (None: suena el original); `tracks`, las pistas separadas que se pueden exportar una por una."""

    work_root: Path
    title: str
    tracks: tuple[str, ...]
    loop: tuple[float, float] | None
    speed_percent: int
    transpose: int
    is_coupled: bool
    gains: dict[str, float] | None
    pans: dict[str, float] = field(default_factory=dict)
    equalizers: dict[str, EqChain] = field(default_factory=dict)
    fine_semitones: float = 0.0
    output_folder: Path = field(default=MUSIC_DIR)


def default_name(title: str, folder: Path, audio_format: str = DEFAULT_FORMAT) -> str:
    """El título de la obra, con un número si ya hay un archivo de la mezcla con ese nombre en la carpeta."""
    name = UNSAFE_NAME.sub(" ", title).strip(" .") or "zapada"
    extension = AUDIO_FORMATS[audio_format].extension
    candidate, number = name, 2
    while (folder / f"{candidate}{extension}").exists():
        candidate = f"{name} ({number})"
        number += 1
    return candidate


class AudioExportDialog(QDialog):
    """Exportar audio: arma el pedido y lo valida; la vista de obra lo encola como trabajo."""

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
        tracks_box = QWidget()
        tracks_layout = QVBoxLayout(tracks_box)
        tracks_layout.setContentsMargins(0, 0, 0, 0)
        tracks_layout.setSpacing(theme.SPACE_1)
        tracks_layout.addWidget(self.mix_check)
        for track in context.tracks:
            check = QCheckBox()
            bind_text(check, lambda track=track: track_name(track))
            self.track_checks[track] = check
            check.toggled.connect(self.validate)
            tracks_layout.addWidget(check)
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
            details.append(translate("AudioExportDialog", "transposed {semitones:+d} semitones").format(
                semitones=context.transpose))
        if context.is_coupled:
            details.append(translate("AudioExportDialog", "pitch and tempo coupled"))
        return f"{sound}, {', '.join(details)}."

    # Elección del destino y validación -------------------------------------------------------------------------------

    def choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, translate("AudioExportDialog", "Save the audio in"), self.folder_edit.text())
        if folder:
            self.folder_edit.setText(folder)

    def output_folder(self) -> Path | None:
        """La carpeta de destino; None mientras lo escrito no es la ruta completa de una carpeta."""
        text = self.folder_edit.text().strip()
        path = Path(text).expanduser()
        if not text or not path.is_absolute() or path.is_file():
            return None
        return path

    def selected_tracks(self) -> tuple[str, ...]:
        return tuple(track for track, check in self.track_checks.items() if check.isChecked())

    def problem(self) -> str:
        """Por qué no se puede exportar todavía (vacío si se puede)."""
        if not self.mix_check.isChecked() and not self.selected_tracks():
            return translate("AudioExportDialog", "Choose the mix or at least one track")
        folder = self.output_folder()
        if folder is None:
            return translate("AudioExportDialog", "Choose the folder where to save the audio")
        if folder == Path.home():
            return translate("AudioExportDialog", "Choose a folder inside your home folder (for example music), "
                                                  "not the home folder itself")
        if not UNSAFE_NAME.sub(" ", self.name_edit.text()).strip(" ."):
            return translate("AudioExportDialog", "Write a name for the files")
        return ""

    def validate(self) -> None:
        problem = self.problem()
        self.error_label.setText(problem)
        self.error_label.setVisible(bool(problem))
        self.export_button.setEnabled(not problem)

    def request(self) -> AudioExportRequest:
        """El pedido del trabajo export-audio con lo elegido y la mezcla, la velocidad y la transposición actuales."""
        context = self.context
        loop = context.loop if self.range.current() == RANGE_LOOP and context.loop is not None else None
        return AudioExportRequest(
            work_root=context.work_root, output_dir=self.output_folder(), name=self.name_edit.text().strip(),
            audio_format=self.format.current(), is_mix=self.mix_check.isChecked(), tracks=self.selected_tracks(),
            start_seconds=loop[0] if loop else None, end_seconds=loop[1] if loop else None,
            speed=context.speed_percent / 100, pitch_semitones=context.transpose,
            fine_semitones=context.fine_semitones, is_coupled=context.is_coupled, gains=context.gains,
            pans=context.pans or None, equalizers=context.equalizers or None, is_original_audio=context.gains is None)

    def accept(self) -> None:
        if not self.problem():
            super().accept()


def audio_job_label(title: str) -> str:
    return translate("AudioExportDialog", "Export audio: {work}").format(work=title)

