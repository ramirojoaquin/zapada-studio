"""Diálogo Exportar video (VID-01): orientación, cuadros por segundo, hasta 2 visores con su parte, el video original
arriba (apagado por omisión), el rango (la obra entera o el loop A-B) y el destino. El audio es la mezcla actual (Yo
toco, volúmenes y silencios) con la velocidad y la transposición de la vista; el diálogo lo dice y no lo cambia.

Los visores salen del catálogo (`view_state.VIEWERS`), sin lista fija, y todos se pueden dibujar fuera de pantalla
(`video_frames.OFFSCREEN_VIEWERS`): una parte que el visor elegido no puede mostrar sale apagada con su motivo. El
karaoke sale con el aspecto de los ajustes de la app. Al aceptar, `request()` arma el pedido del trabajo `export-video` (zapada.app.export.video_export)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from zapada.app.export.video_export import (
    DEFAULT_FPS,
    DEFAULT_ORIENTATION,
    DEFAULT_TAKE_VIDEO_CORNER,
    FRAME_RATES,
    TAKE_VIDEO_CORNERS,
    ExportRequest,
)
from zapada.app.player.transport import format_precise_time
from zapada.app.ui import theme
from zapada.app.ui.controls import SegmentedControl
from zapada.app.ui.live_text import bind_call, bind_text, bind_tooltip, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.viewers.viewer_catalog import native_viewer, viewer_block_reason
from zapada.app.viewers.viewer_menus import part_name, viewer_label, viewer_reason_text
from zapada.audio.equalizer import EqChain
from zapada.works.parts import Part
from zapada.works.view_state import VIEWERS, StageSlot

MINIMUM_WIDTH = 680
VIDEOS_DIR = Path.home() / "videos"
NO_VIEWER = ""
RANGE_WHOLE, RANGE_LOOP = "whole", "loop"
UNSAFE_NAME = re.compile(r"[/\\\x00-\x1f]+")


def default_output(title: str, folder: Path = VIDEOS_DIR) -> Path:
    """`~/videos/<título>.mp4`, con un número si ya existe (nunca la raíz de la carpeta personal)."""
    name = UNSAFE_NAME.sub(" ", title).strip(" .") or "zapada"
    candidate = folder / f"{name}.mp4"
    number = 2
    while candidate.exists():
        candidate = folder / f"{name} ({number}).mp4"
        number += 1
    return candidate


@dataclass(frozen=True)
class ExportContext:
    """Lo que la vista de obra sabe hoy y el video respeta: el escenario, la mezcla, la velocidad y la transposición.
    `gains` son las ganancias de la mezcla de pistas (None: suena el original)."""

    work_root: Path
    title: str
    parts: tuple[Part, ...]
    slots: tuple[StageSlot, ...]
    my_track: str
    has_video: bool
    loop: tuple[float, float] | None
    speed_percent: int
    transpose: int
    is_coupled: bool
    gains: dict[str, float] | None
    pans: dict[str, float]
    roll_mode: str
    lookahead_seconds: float
    piano_sizes: tuple[int, int] | None
    split_sizes: tuple[int, int]
    tablature_instrument: str
    sources: tuple[str, ...] = ()
    fine_semitones: float = 0.0
    language: str = ""
    # El aspecto del karaoke de los ajustes de la app (`karaoke_style.KaraokeStyle` como nombre y valor).
    karaoke_style: dict[str, str | int] = field(default_factory=dict)
    output_folder: Path = field(default=VIDEOS_DIR)
    equalizers: dict[str, EqChain] = field(default_factory=dict)
    # Alguna toma grabada tiene el video de la cámara (COMP-04): se puede sumar en un recuadro.
    has_take_video: bool = False

    def part(self, track: str) -> Part | None:
        return next((part for part in self.parts if part.track == track), None)

    def default_viewers(self) -> list[tuple[str, str]]:
        """Los visores del escenario que pueden mostrar su parte; sin ninguno, el nativo de mi parte."""
        chosen = []
        for slot in self.slots:
            track = slot.part or self.my_track
            part = self.part(track)
            if part is not None and not viewer_block_reason(slot.viewer, part.instrument):
                chosen.append((slot.viewer, track))
        if not chosen and self.part(self.my_track) is not None:
            chosen.append((native_viewer(self.part(self.my_track).instrument), self.my_track))
        return chosen


def set_item_enabled(combo: QComboBox, index: int, is_enabled: bool, tooltip: str) -> None:
    item = combo.model().item(index)
    item.setEnabled(is_enabled)
    item.setToolTip(tooltip)


class ViewerRow(QWidget):
    """Un visor del video y la parte que muestra. El de abajo puede ser "Ninguno"."""

    def __init__(self, context: ExportContext, is_optional: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.context = context
        self.is_optional = is_optional
        self.viewer_combo = QComboBox()
        self.viewer_combo.setModel(QStandardItemModel(self.viewer_combo))
        self.part_combo = QComboBox()
        self.part_combo.setModel(QStandardItemModel(self.part_combo))
        self.viewers = ([NO_VIEWER] if is_optional else []) + list(VIEWERS)
        for viewer in self.viewers:
            self.viewer_combo.addItem("", viewer)
        for part in context.parts:
            self.part_combo.addItem(part_name(part), part.track)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.viewer_combo, 1)
        layout.addWidget(self.part_combo, 1)
        bind_call(self, self.refresh_items)
        bind_tooltip(self.part_combo, lambda: translate("ExportDialog", "The part this viewer shows"))
        self.viewer_combo.currentIndexChanged.connect(self.refresh_items)

    def viewer(self) -> str:
        return self.viewer_combo.currentData() or NO_VIEWER

    def track(self) -> str:
        return self.part_combo.currentData() or ""

    def set_choice(self, viewer: str, track: str) -> None:
        self.viewer_combo.setCurrentIndex(max(0, self.viewer_combo.findData(viewer)))
        if track:
            self.part_combo.setCurrentIndex(max(0, self.part_combo.findData(track)))
        self.refresh_items()

    def refresh_items(self) -> None:
        """Textos de los visores y, para el visor elegido, las partes que no puede mostrar (apagadas)."""
        for index, viewer in enumerate(self.viewers):
            self.viewer_combo.setItemText(index, translate("ExportDialog", "None") if viewer == NO_VIEWER
                                          else viewer_label(viewer))
        viewer = self.viewer()
        self.part_combo.setEnabled(viewer != NO_VIEWER)
        for index, part in enumerate(self.context.parts):
            self.part_combo.setItemText(index, part_name(part))
            reason = viewer_block_reason(viewer, part.instrument) if viewer != NO_VIEWER else ""
            set_item_enabled(self.part_combo, index, not reason, viewer_reason_text(reason) if reason else "")


class ExportDialog(QDialog):
    """Exportar video: arma el pedido y lo valida; la vista de obra lo encola como trabajo."""

    def __init__(self, context: ExportContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ExportDialog")
        self.context = context
        self.defaults = context.default_viewers()
        self.setMinimumWidth(MINIMUM_WIDTH)
        bind_call(self, lambda: self.setWindowTitle(translate("ExportDialog", "Export video")))
        title = QLabel()
        title.setObjectName("Title")
        bind_text(title, lambda: translate("ExportDialog", "Export video"))
        self.orientation = SegmentedControl()
        self.orientation.add_option("landscape", lambda: translate("ExportDialog", "Landscape"),
                                    lambda: translate("ExportDialog", "1920 x 1080, for screens and video sites"),
                                    "ph.monitor")
        self.orientation.add_option("portrait", lambda: translate("ExportDialog", "Portrait"),
                                    lambda: translate("ExportDialog", "1080 x 1920, for phones"), "ph.device-mobile")
        self.fps = SegmentedControl()
        for rate in FRAME_RATES:
            self.fps.add_option(str(rate), lambda rate=rate: translate("ExportDialog", "{fps} fps").format(fps=rate))
        self.top_viewer = ViewerRow(context, is_optional=False)
        self.bottom_viewer = ViewerRow(context, is_optional=True)
        self.video_check = QCheckBox()
        bind_text(self.video_check, lambda: translate("ExportDialog", "Show the original video above the viewers"))
        self.video_check.setEnabled(context.has_video)
        self.video_check.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        bind_tooltip(self.video_check, lambda: "" if context.has_video else translate(
            "ExportDialog", "This work has no video"))
        self.take_video_check = QCheckBox()
        bind_text(self.take_video_check, lambda: translate("ExportDialog", "Show the camera video of the takes"))
        self.take_video_check.setEnabled(context.has_take_video)
        self.take_video_check.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        bind_tooltip(self.take_video_check, lambda: "" if context.has_take_video else translate(
            "ExportDialog", "None of the takes has a camera video"))
        self.take_video_corner = SegmentedControl()
        corner_texts = {
            "bottom-right": lambda: translate("ExportDialog", "Bottom right"),
            "bottom-left": lambda: translate("ExportDialog", "Bottom left"),
            "top-right": lambda: translate("ExportDialog", "Top right"),
            "top-left": lambda: translate("ExportDialog", "Top left")}
        for corner in TAKE_VIDEO_CORNERS:
            self.take_video_corner.add_option(corner, corner_texts[corner])
        self.take_video_corner.setEnabled(False)
        self.take_video_row = QWidget()
        take_video_layout = QVBoxLayout(self.take_video_row)
        take_video_layout.setContentsMargins(0, 0, 0, 0)
        take_video_layout.setSpacing(theme.SPACE_2)
        take_video_layout.addWidget(self.take_video_check)
        take_video_layout.addWidget(self.take_video_corner)
        self.range = SegmentedControl()
        self.range.add_option(RANGE_WHOLE, lambda: translate("ExportDialog", "Whole work"))
        self.range.add_option(RANGE_LOOP, self._loop_text, lambda: "" if context.loop else translate(
            "ExportDialog", "Mark a loop (L) to export only that part"))
        self.range.button(RANGE_LOOP).setEnabled(context.loop is not None)
        self.audio_label = QLabel()
        self.audio_label.setObjectName("Caption")
        self.audio_label.setWordWrap(True)
        bind_text(self.audio_label, self._audio_text)
        self.output_edit = QLineEdit(str(default_output(context.title, context.output_folder)))
        self.choose_button = QPushButton()
        bind_text(self.choose_button, lambda: translate("ExportDialog", "Choose..."))
        self.choose_button.clicked.connect(self.choose_output)
        output_row = QWidget()
        output_layout = QHBoxLayout(output_row)
        output_layout.setContentsMargins(0, 0, 0, 0)
        output_layout.setSpacing(theme.SPACE_2)
        output_layout.addWidget(self.output_edit, 1)
        output_layout.addWidget(self.choose_button)
        self.error_label = QLabel()
        self.error_label.setObjectName("Error")
        self.error_label.setWordWrap(True)
        form = QFormLayout()
        form.setSpacing(theme.SPACE_3)
        rows = (
            (lambda: translate("ExportDialog", "Orientation"), self.orientation),
            (lambda: translate("ExportDialog", "Frame rate"), self.fps),
            (lambda: translate("ExportDialog", "Top viewer"), self.top_viewer),
            (lambda: translate("ExportDialog", "Bottom viewer"), self.bottom_viewer),
            (lambda: translate("ExportDialog", "Video"), self.video_check),
            (lambda: translate("ExportDialog", "Camera"), self.take_video_row),
            (lambda: translate("ExportDialog", "Range"), self.range),
            (lambda: translate("ExportDialog", "Save to"), output_row),
        )
        for text, widget in rows:
            label = QLabel()
            bind_text(label, text)
            form.addRow(label, widget)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.export_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.export_button.setProperty("variant", "primary")
        bind_text(self.export_button, lambda: translate("ExportDialog", "Export"))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_4)
        layout.addWidget(title)
        layout.addLayout(form)
        layout.addWidget(self.audio_label)
        layout.addWidget(self.error_label)
        layout.addStretch(1)
        layout.addWidget(self.buttons)
        self.reset_viewers()
        for row in (self.top_viewer, self.bottom_viewer):
            row.viewer_combo.currentIndexChanged.connect(self.validate)
            row.part_combo.currentIndexChanged.connect(self.validate)
        self.output_edit.textChanged.connect(self.validate)
        self.output_edit.textChanged.connect(self.output_edit.setToolTip)
        self.output_edit.setToolTip(self.output_edit.text())
        self.video_check.toggled.connect(self.validate)
        self.take_video_check.toggled.connect(self.take_video_corner.setEnabled)
        bind_call(self, self.validate)
        self._enable_resets()

    # Valores por omisión ---------------------------------------------------------------------------------------------

    def reset_viewers(self) -> None:
        """Los visores del escenario (los que se pueden exportar), con su parte."""
        top = self.defaults[0] if self.defaults else (VIEWERS[0], self.context.my_track)
        bottom = self.defaults[1] if len(self.defaults) > 1 else (NO_VIEWER, "")
        self.top_viewer.set_choice(*top)
        self.bottom_viewer.set_choice(bottom[0], bottom[1] or top[1])

    def _enable_resets(self) -> None:
        enable_reset_on_right_click(self.orientation, lambda: self.orientation.choose(DEFAULT_ORIENTATION),
                                    lambda: translate("ExportDialog", "Landscape"))
        enable_reset_on_right_click(self.fps, lambda: self.fps.choose(str(DEFAULT_FPS)), f"{DEFAULT_FPS} fps")
        for row in (self.top_viewer, self.bottom_viewer):
            enable_reset_on_right_click(row, self.reset_viewers,
                                        lambda: translate("ExportDialog", "the viewers on the stage"))
        enable_reset_on_right_click(self.video_check, lambda: self.video_check.setChecked(False),
                                    lambda: translate("ExportDialog", "off"))
        enable_reset_on_right_click(self.take_video_check, lambda: self.take_video_check.setChecked(False),
                                    lambda: translate("ExportDialog", "off"))
        enable_reset_on_right_click(self.take_video_corner,
                                    lambda: self.take_video_corner.choose(DEFAULT_TAKE_VIDEO_CORNER),
                                    lambda: translate("ExportDialog", "Bottom right"))
        enable_reset_on_right_click(self.range, lambda: self.range.choose(RANGE_WHOLE),
                                    lambda: translate("ExportDialog", "Whole work"))
        enable_reset_on_right_click(self.output_edit, lambda: self.output_edit.setText(
            str(default_output(self.context.title, self.context.output_folder))))

    # Textos ----------------------------------------------------------------------------------------------------------

    def _loop_text(self) -> str:
        if self.context.loop is None:
            return translate("ExportDialog", "Loop A-B")
        start, end = self.context.loop
        return translate("ExportDialog", "Loop {start} to {end}").format(
            start=format_precise_time(start), end=format_precise_time(end))

    def _audio_text(self) -> str:
        context = self.context
        if context.gains is None:
            sound = translate("ExportDialog", "Audio: the original recording")
        else:
            sound = translate("ExportDialog", "Audio: the current track mix (Play along, volumes and mutes)")
        details = [translate("ExportDialog", "at {percent}% speed").format(percent=context.speed_percent)]
        if context.transpose:
            details.append(translate("ExportDialog", "transposed {semitones:+d} semitones").format(
                semitones=context.transpose))
        if context.is_coupled:
            details.append(translate("ExportDialog", "pitch and tempo coupled"))
        return f"{sound}, {', '.join(details)}."

    # Elección del destino y validación -------------------------------------------------------------------------------

    def choose_output(self) -> None:
        path, _filter = QFileDialog.getSaveFileName(
            self, translate("ExportDialog", "Save the video"), self.output_edit.text(),
            translate("ExportDialog", "MP4 video (*.mp4)"))
        if path:
            self.output_edit.setText(path)

    def output_path(self) -> Path | None:
        """El archivo de destino con su .mp4; None mientras lo escrito no es la ruta completa de un archivo (vacío,
        relativo, una carpeta o la raíz)."""
        text = self.output_edit.text().strip()
        path = Path(text).expanduser()
        if not text or text.endswith(("/", "\\")) or not path.is_absolute() or not path.name or path.is_dir():
            return None
        return path if path.suffix.lower() == ".mp4" else path.with_name(f"{path.name}.mp4")

    def viewers(self) -> list[tuple[str, str]]:
        rows = [(row.viewer(), row.track()) for row in (self.top_viewer, self.bottom_viewer)]
        return [(viewer, track) for viewer, track in rows if viewer != NO_VIEWER]

    def problem(self) -> str:
        """Por qué no se puede exportar todavía (vacío si se puede)."""
        viewers = self.viewers()
        if len({viewer for viewer, _track in viewers}) < len(viewers):
            return translate("ExportDialog", "Choose 2 different viewers")
        for viewer, track in viewers:
            part = self.context.part(track)
            if part is None or viewer_block_reason(viewer, part.instrument):
                return translate("ExportDialog", "The {viewer} viewer cannot show the part {part}").format(
                    viewer=viewer_label(viewer), part=part_name(part) if part is not None else track)
        if not viewers and not self.video_check.isChecked():
            return translate("ExportDialog", "Choose at least one viewer or the original video")
        output = self.output_path()
        if output is None:
            return translate("ExportDialog", "Choose where to save the video")
        if output.parent == Path.home():
            return translate("ExportDialog", "Choose a folder inside your home folder (for example videos), "
                                             "not the home folder itself")
        return ""

    def validate(self) -> None:
        problem = self.problem()
        self.error_label.setText(problem)
        self.error_label.setVisible(bool(problem))
        self.export_button.setEnabled(not problem)

    def request(self) -> ExportRequest:
        """El pedido del trabajo export-video con lo elegido y la mezcla, la velocidad y la transposición actuales."""
        context = self.context
        loop = context.loop if self.range.current() == RANGE_LOOP and context.loop is not None else None
        sources = list(context.sources)
        return ExportRequest(
            work_root=context.work_root, output=self.output_path(), orientation=self.orientation.current(),
            fps=int(self.fps.current()), viewers=self.viewers(), split_sizes=context.split_sizes,
            piano_sizes=context.piano_sizes, roll_mode=context.roll_mode, lookahead_seconds=context.lookahead_seconds,
            source=sources[0] if sources else None, compare=sources[1] if len(sources) > 1 else None,
            tablature_instrument=context.tablature_instrument or None, play_along_track=context.my_track,
            has_background_video=self.video_check.isChecked() and context.has_video,
            take_video_corner=self.take_video_corner.current()
            if self.take_video_check.isChecked() and context.has_take_video else "",
            start_seconds=loop[0] if loop else None, end_seconds=loop[1] if loop else None,
            speed=context.speed_percent / 100, pitch_semitones=context.transpose, fine_semitones=context.fine_semitones, is_coupled=context.is_coupled,
            gains=context.gains, pans=context.pans or None, equalizers=context.equalizers or None,
            is_original_audio=context.gains is None, language=context.language,
            karaoke_style=context.karaoke_style)

    def accept(self) -> None:
        if not self.problem():
            super().accept()


def video_job_label(title: str) -> str:
    return translate("ExportDialog", "Export video: {work}").format(work=title)

