"""Export video dialog: orientation, frames per second, the layout (the viewers over the original video, with
the position and size of their band, the viewers only or the video only), up to 2 viewers with their part, the
format (compatible H.264 or light AV1), the watermark (on by default), the range (the whole work or the A-B loop)
and the destination. The audio is the current mix (I play, volumes and mutes) with the view's speed and
transposition; the dialog says so and does not change it.

The viewers come from the catalog (`view_state.VIEWERS`), with no fixed list, and all of them can be drawn
offscreen (`video_frames.OFFSCREEN_VIEWERS`): a part that the chosen viewer cannot show is turned off with its
reason. Karaoke comes out with the look from the app settings. On accept, `request()` builds the `export-video`
job request (zapada.app.export.video_export)."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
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

from zapada.app.dialogs.export_common import (
    ValidatedDialog,
    is_home_folder,
    safe_file_stem,
    selected_loop,
    videos_folder,
)
from zapada.app.export.video_export import (
    DEFAULT_FPS,
    DEFAULT_ORIENTATION,
    DEFAULT_OVERLAY_POSITION,
    DEFAULT_OVERLAY_SIZE,
    FRAME_RATES,
    OVERLAY_LAYOUT,
    OVERLAY_POSITIONS,
    VIDEO_LAYOUT,
    VIEWERS_LAYOUT,
    ExportRequest,
    is_band_size_fixed,
    overlay_positions,
    readable_overlay_size,
)
from zapada.app.player.transport import format_precise_time
from zapada.app.ui import color_palettes, theme
from zapada.app.ui.controls import SegmentedControl
from zapada.app.ui.live_text import bind_call, bind_text, bind_tooltip, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click, set_tooltip_keeping_reset_hint
from zapada.app.ui.track_visuals import indented_label, track_label
from zapada.app.viewers.viewer_catalog import native_viewer, viewer_block_reason
from zapada.app.viewers.viewer_menus import viewer_label, viewer_reason_text
from zapada.audio.equalizer import EqChain
from zapada.audio.track_tree import TrackNode, TreeRow, read_work_tracks, walk
from zapada.errors import CodedError
from zapada.runtime.video_encoders import AV1_FORMAT, H264_FORMAT
from zapada.works.parts import Part, part_tree_rows
from zapada.works.view_state import VIEWERS, StageSlot

logger = logging.getLogger(__name__)

MINIMUM_WIDTH = 680
NO_VIEWER = ""
RANGE_WHOLE, RANGE_LOOP = "whole", "loop"


def default_output(title: str, folder: Path | None = None) -> Path:
    """`<videos folder>/<title>.mp4`, with a number if it already exists (never the root of the home folder)."""
    folder = folder or videos_folder()
    name = safe_file_stem(title)
    candidate = folder / f"{name}.mp4"
    number = 2
    while candidate.exists():
        candidate = folder / f"{name} ({number}).mp4"
        number += 1
    return candidate


@dataclass(frozen=True)
class ExportContext:
    """What the work view knows now and the video honors: the stage, the mix, the speed and the transposition.
    `gains` are the track mix gains (None: the original plays)."""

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
    # The displayed width and height of the work's video (None: unknown or no video).
    video_size: tuple[int, int] | None = None
    fine_semitones: float = 0.0
    language: str = ""
    palette: str = color_palettes.STANDARD
    is_high_contrast: bool = False
    # The karaoke look from the app settings (`karaoke_style.KaraokeStyle` as name and value).
    karaoke_style: dict[str, str | int] = field(default_factory=dict)
    output_folder: Path = field(default_factory=videos_folder)
    equalizers: dict[str, EqChain] = field(default_factory=dict)

    def part(self, track: str) -> Part | None:
        return next((part for part in self.parts if part.track == track), None)

    def default_viewers(self) -> list[tuple[str, str]]:
        """The stage viewers that can show their part; with none, the native one."""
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
    """A video viewer and the part it shows. The bottom one can be "None"."""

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
        # The parts in the tree of the Tracks panel; a family that is not a part (Vocals, split) is a title that
        # cannot be chosen.
        self.nodes: dict[str, TrackNode] = {}
        try:
            self.rows = part_tree_rows(context.work_root, list(context.parts))
            self.nodes = {node.id: node for node in walk(read_work_tracks(context.work_root).tree)}
        except CodedError as error:
            logger.warning("Cannot read the track tree of %s: %s", context.work_root, error)
            self.rows = tuple(TreeRow(part.track, 0) for part in context.parts)
        for row in self.rows:
            self.part_combo.addItem("", "" if row.is_title else row.track)
            if row.is_title:
                set_item_enabled(self.part_combo, self.part_combo.count() - 1, False, "")
        self.part_combo.setCurrentIndex(next((index for index, row in enumerate(self.rows) if not row.is_title), 0))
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
        """Viewer texts and, for the chosen viewer, the parts it cannot show (turned off)."""
        for index, viewer in enumerate(self.viewers):
            self.viewer_combo.setItemText(index, translate("ExportDialog", "None") if viewer == NO_VIEWER
                                          else viewer_label(viewer))
        viewer = self.viewer()
        self.part_combo.setEnabled(viewer != NO_VIEWER)
        for index, row in enumerate(self.rows):
            part = self.context.part(row.track)
            if part is None:
                title = track_label(self.nodes.get(row.track) or TrackNode(row.track))
                self.part_combo.setItemText(index, indented_label(title, row.depth))
                continue
            self.part_combo.setItemText(index, indented_label(track_label(part), row.depth))
            reason = viewer_block_reason(viewer, part.instrument) if viewer != NO_VIEWER else ""
            set_item_enabled(self.part_combo, index, not reason, viewer_reason_text(reason) if reason else "")


class ExportDialog(ValidatedDialog):
    """Export video: builds the request and validates it; the work view queues it as a job."""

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
        self.layout_choice = SegmentedControl()
        self.layout_choice.add_option(OVERLAY_LAYOUT, lambda: translate("ExportDialog", "Over the video"),
                                      lambda: self._needs_video_tooltip(translate(
                                          "ExportDialog", "The viewers in a band over the original video")),
                                      "ph.picture-in-picture")
        self.layout_choice.add_option(VIEWERS_LAYOUT, lambda: translate("ExportDialog", "Viewers only"),
                                      lambda: translate("ExportDialog", "The viewers fill the image"), "ph.rows")
        self.layout_choice.add_option(VIDEO_LAYOUT, lambda: translate("ExportDialog", "Video only"),
                                      lambda: self._needs_video_tooltip(translate(
                                          "ExportDialog", "The original video with the sound of the mix")),
                                      "ph.film-strip")
        for key in (OVERLAY_LAYOUT, VIDEO_LAYOUT):
            self.layout_choice.button(key).setEnabled(context.has_video)
        self.overlay_position = SegmentedControl()
        positions = (("bottom", lambda: translate("ExportDialog", "Bottom")),
                     ("top", lambda: translate("ExportDialog", "Top")),
                     ("left", lambda: translate("ExportDialog", "Left")),
                     ("right", lambda: translate("ExportDialog", "Right")))
        for key, text in positions:
            self.overlay_position.add_option(key, text, lambda key=key: self._position_tooltip(key))
        self.overlay_size = SegmentedControl()
        sizes = (("small", lambda: translate("ExportDialog", "Small")),
                 ("medium", lambda: translate("ExportDialog", "Medium")),
                 ("large", lambda: translate("ExportDialog", "Large")))
        for key, text in sizes:
            self.overlay_size.add_option(key, text, lambda: translate(
                "ExportDialog", "How much of the video the viewers cover"))
        # What the person picked; the band shown can be larger when the viewers would not be readable in it, and
        # in portrait it is never on a side.
        self.chosen_position = DEFAULT_OVERLAY_POSITION
        self.chosen_size = DEFAULT_OVERLAY_SIZE
        self.overlay_note = QLabel()
        self.overlay_note.setObjectName("Caption")
        self.overlay_note.setWordWrap(True)
        self.overlay_note.hide()
        self.overlay_row = QWidget()
        overlay_layout = QVBoxLayout(self.overlay_row)
        overlay_layout.setContentsMargins(0, 0, 0, 0)
        overlay_layout.setSpacing(theme.SPACE_1)
        overlay_layout.addWidget(self.overlay_position)
        overlay_layout.addWidget(self.overlay_size)
        overlay_layout.addWidget(self.overlay_note)
        self.viewer_header = QWidget()
        header_layout = QHBoxLayout(self.viewer_header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(theme.SPACE_2)
        for text in (lambda: translate("ExportDialog", "Viewer"), lambda: translate("ExportDialog", "Part")):
            header = QLabel()
            header.setObjectName("Caption")
            bind_text(header, text)
            header_layout.addWidget(header, 1)
        self.top_viewer = ViewerRow(context, is_optional=False)
        self.bottom_viewer = ViewerRow(context, is_optional=True)
        self.video_format = SegmentedControl()
        self.video_format.add_option(H264_FORMAT, lambda: translate("ExportDialog", "Compatible (H.264)"),
                                     lambda: translate("ExportDialog", "Plays on every phone, computer and video site"))
        self.video_format.add_option(AV1_FORMAT, lambda: translate("ExportDialog", "Light (AV1)"),
                                     lambda: translate("ExportDialog", "A smaller file with the same quality; some "
                                                                       "older phones and editors cannot play it"))
        self.watermark_check = QCheckBox()
        bind_text(self.watermark_check, lambda: translate("ExportDialog", "Add the Zapada Studio logo in a corner"))
        self.watermark_check.setChecked(True)
        self.watermark_check.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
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
            (lambda: translate("ExportDialog", "Layout"), self.layout_choice),
            (lambda: translate("ExportDialog", "Viewers band"), self.overlay_row),
            (lambda: "", self.viewer_header),
            (lambda: translate("ExportDialog", "Top viewer"), self.top_viewer),
            (lambda: translate("ExportDialog", "Bottom viewer"), self.bottom_viewer),
            (lambda: translate("ExportDialog", "Format"), self.video_format),
            (lambda: translate("ExportDialog", "Watermark"), self.watermark_check),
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
            row.viewer_combo.currentIndexChanged.connect(self.refresh_band)
        self.output_edit.textChanged.connect(self.validate)
        self.output_edit.textChanged.connect(self.output_edit.setToolTip)
        self.output_edit.setToolTip(self.output_edit.text())
        self.layout_choice.selected.connect(self.refresh_layout)
        self.orientation.selected.connect(self.refresh_band)
        self.overlay_position.selected.connect(self.choose_position)
        self.overlay_size.selected.connect(self.choose_size)
        self.layout_choice.set_current(self.default_layout())
        self.overlay_position.set_current(DEFAULT_OVERLAY_POSITION)
        self.overlay_size.set_current(DEFAULT_OVERLAY_SIZE)
        self.refresh_layout()
        bind_call(self.overlay_note, self.refresh_band)
        bind_call(self, self.validate)
        self._enable_resets()

    # Defaults ---------------------------------------------------------------------------------------------------------

    def default_layout(self) -> str:
        """The viewers over the video when the work has one; otherwise the viewers alone."""
        return OVERLAY_LAYOUT if self.context.has_video else VIEWERS_LAYOUT

    def refresh_layout(self) -> None:
        """The band options count only over the video, and the viewers not at all in the video alone."""
        layout = self.layout_choice.current()
        self.overlay_row.setEnabled(layout == OVERLAY_LAYOUT)
        for row in (self.top_viewer, self.bottom_viewer):
            row.setEnabled(layout != VIDEO_LAYOUT)
        self.validate()

    def choose_position(self, position: str) -> None:
        self.chosen_position = position
        self.refresh_band()

    def choose_size(self, size: str) -> None:
        self.chosen_size = size
        self.refresh_band()

    def refresh_band(self) -> None:
        """The band the video will have: the chosen side if the orientation allows it (Bottom otherwise) and the
        chosen size, or the next one up where the viewers are readable, said under the control."""
        orientation = self.orientation.current()
        positions = overlay_positions(orientation)
        for key in OVERLAY_POSITIONS:
            button = self.overlay_position.button(key)
            button.setEnabled(key in positions)
            set_tooltip_keeping_reset_hint(button, self._position_tooltip(key))
        position = self.chosen_position if self.chosen_position in positions else DEFAULT_OVERLAY_POSITION
        self.overlay_position.set_current(position)
        viewers = [viewer for viewer, _track in self.viewers()]
        is_fixed = is_band_size_fixed(orientation, position, self.context.video_size)
        self.overlay_size.setEnabled(not is_fixed)
        size = readable_overlay_size(orientation, position, self.chosen_size, viewers, self.context.split_sizes)
        self.overlay_size.set_current(size)
        if is_fixed:
            self.overlay_note.setText(translate("ExportDialog", "The viewers fill the space the video leaves."))
        else:
            self.overlay_note.setText(self._band_note(size) if size != self.chosen_size else "")
        self.overlay_note.setVisible(is_fixed or size != self.chosen_size)

    def reset_viewers(self) -> None:
        """The stage viewers (the ones that can be exported), with their part."""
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
        enable_reset_on_right_click(self.layout_choice, lambda: self.layout_choice.choose(self.default_layout()),
                                    lambda: translate("ExportDialog", "Over the video") if self.context.has_video
                                    else translate("ExportDialog", "Viewers only"))
        enable_reset_on_right_click(self.overlay_position, lambda: self.overlay_position.choose(
            DEFAULT_OVERLAY_POSITION), lambda: translate("ExportDialog", "Bottom"))
        enable_reset_on_right_click(self.overlay_size, lambda: self.overlay_size.choose(DEFAULT_OVERLAY_SIZE),
                                    lambda: translate("ExportDialog", "Medium"))
        enable_reset_on_right_click(self.video_format, lambda: self.video_format.choose(H264_FORMAT),
                                    lambda: translate("ExportDialog", "Compatible (H.264)"))
        enable_reset_on_right_click(self.watermark_check, lambda: self.watermark_check.setChecked(True),
                                    lambda: translate("ExportDialog", "on"))
        enable_reset_on_right_click(self.range, lambda: self.range.choose(RANGE_WHOLE),
                                    lambda: translate("ExportDialog", "Whole work"))
        enable_reset_on_right_click(self.output_edit, lambda: self.output_edit.setText(
            str(default_output(self.context.title, self.context.output_folder))))

    # Texts ------------------------------------------------------------------------------------------------------------

    def _position_tooltip(self, position: str) -> str:
        if position in overlay_positions(self.orientation.current()):
            return translate("ExportDialog", "The side of the video where the viewers go")
        return translate("ExportDialog", "In portrait a band on the side is too narrow to read: choose Bottom or Top")

    def _band_note(self, size: str) -> str:
        if size == "large":
            return translate("ExportDialog", "The viewers would not be readable in a smaller band: the video uses "
                                             "the Large band.")
        return translate("ExportDialog", "The viewers would not be readable in a smaller band: the video uses the "
                                         "Medium band.")

    def _needs_video_tooltip(self, text: str) -> str:
        return text if self.context.has_video else translate("ExportDialog", "This work has no video")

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
            details.append(translate("ExportDialog", "transposed {semitones:+d} semitones", None,
                                     abs(context.transpose)).format(semitones=context.transpose))
        if context.is_coupled:
            details.append(translate("ExportDialog", "pitch and tempo coupled"))
        return f"{sound}, {', '.join(details)}."

    # Destination choice and validation -------------------------------------------------------------------------------

    def choose_output(self) -> None:
        path, _filter = QFileDialog.getSaveFileName(
            self, translate("ExportDialog", "Save the video"), self.output_edit.text(),
            translate("ExportDialog", "MP4 video (*.mp4)"))
        if path:
            self.output_edit.setText(path)

    def output_path(self) -> Path | None:
        """The destination file with its .mp4; None while what is typed is not the full path of a file (empty,
        relative, a folder or the root)."""
        text = self.output_edit.text().strip()
        path = Path(text).expanduser()
        if not text or text.endswith(("/", "\\")) or not path.is_absolute() or not path.name or path.is_dir():
            return None
        return path if path.suffix.lower() == ".mp4" else path.with_name(f"{path.name}.mp4")

    def viewers(self) -> list[tuple[str, str]]:
        rows = [(row.viewer(), row.track()) for row in (self.top_viewer, self.bottom_viewer)]
        return [(viewer, track) for viewer, track in rows if viewer != NO_VIEWER]

    def problem(self) -> str:
        """Why it cannot be exported yet (empty if it can)."""
        layout = self.layout_choice.current()
        viewers = self.viewers() if layout != VIDEO_LAYOUT else []
        if len({viewer for viewer, _track in viewers}) < len(viewers):
            return translate("ExportDialog", "Choose 2 different viewers")
        for viewer, track in viewers:
            part = self.context.part(track)
            if part is None or viewer_block_reason(viewer, part.instrument):
                return translate("ExportDialog", "The {viewer} viewer cannot show the part {part}").format(
                    viewer=viewer_label(viewer), part=track_label(part) if part is not None else track)
        if not viewers and layout == VIEWERS_LAYOUT:
            return translate("ExportDialog", "Choose at least one viewer")
        output = self.output_path()
        if output is None:
            return translate("ExportDialog", "Choose where to save the video")
        if is_home_folder(output.parent):
            return translate("ExportDialog", "Choose a folder inside your home folder (for example videos), "
                                             "not the home folder itself")
        return ""

    def request(self) -> ExportRequest:
        """The export-video job request with the chosen options and the current mix, speed and transposition."""
        context = self.context
        start_seconds, end_seconds = selected_loop(context.loop, self.range.current() == RANGE_LOOP)
        sources = list(context.sources)
        layout = self.layout_choice.current()
        return ExportRequest(
            work_root=context.work_root, output=self.output_path(), orientation=self.orientation.current(),
            fps=int(self.fps.current()), viewers=self.viewers() if layout != VIDEO_LAYOUT else [],
            layout=layout, overlay_position=self.overlay_position.current(), overlay_size=self.overlay_size.current(),
            has_watermark=self.watermark_check.isChecked(), video_format=self.video_format.current(),
            split_sizes=context.split_sizes,
            piano_sizes=context.piano_sizes, roll_mode=context.roll_mode, lookahead_seconds=context.lookahead_seconds,
            source=sources[0] if sources else None, compare=sources[1] if len(sources) > 1 else None,
            tablature_instrument=context.tablature_instrument or None, play_along_track=context.my_track,
            start_seconds=start_seconds, end_seconds=end_seconds,
            speed=context.speed_percent / 100, pitch_semitones=context.transpose, fine_semitones=context.fine_semitones,
            is_coupled=context.is_coupled,
            gains=context.gains, pans=context.pans or None, equalizers=context.equalizers or None,
            is_original_audio=context.gains is None, language=context.language,
            karaoke_style=context.karaoke_style, palette=context.palette, is_high_contrast=context.is_high_contrast)


def video_job_label(title: str) -> str:
    return translate("ExportDialog", "Export video: {work}").format(work=title)

