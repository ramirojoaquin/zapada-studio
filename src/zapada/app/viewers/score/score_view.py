"""Sibelius style score viewer inside the work view: read only, synchronized with playback.

The score is engraved once with Verovio (background thread) per load, transposition or layout; while it plays only
the cursor and the highlights of the sounding notes move, without drawing the SVG again. The SVG is painted by cached
tiles: QtSvg walks the whole document on each paint and the continuous strip of a long work weighs several MB.
"""
from __future__ import annotations

import json
import logging
import math
from bisect import bisect_right
from collections import OrderedDict
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import QByteArray, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPen, QPixmap, QWheelEvent
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGraphicsItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsView,
    QLabel,
    QMenu,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from zapada.app.dialogs.command_palette import PaletteCommand
from zapada.app.tasks.error_messages import error_text
from zapada.app.ui import theme
from zapada.app.ui.controls import ChipButton, IconButton, PanelCloseButton, SegmentedControl
from zapada.app.ui.live_text import bind_call, bind_text, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.ui.workers import LatestTask
from zapada.app.viewers.score.notes_view import NotesView
from zapada.app.viewers.score.score_bar import ScoreBar
from zapada.app.viewers.score.score_engraving import (
    LAYOUT_NOTES,
    LAYOUT_PAGES,
    LAYOUT_STRIP,
    LAYOUTS,
    EngravedScore,
    PageLayout,
    engrave,
    tint_notes,
)
from zapada.app.viewers.sounding_notes import DEFAULT_MINIMUM_FIGURE_SECONDS, minimum_figure_seconds
from zapada.app.viewers.time_window import PLAYHEAD_FRACTION
from zapada.audio.playback_clock import PlaybackClock
from zapada.errors import CodedError, ErrorInfo
from zapada.score.score_reliability import REASON_LIVE_MIDI, REASON_TRANSCRIBED_AUDIO
from zapada.score.score_sync import (
    ScoreSyncError,
    SyncAnchor,
    SyncTable,
    arm_from_downbeats,
    arm_from_grid,
    drag_seconds,
    read_sync_file,
    sync_clock,
    write_sync_file,
)
from zapada.score.score_timing import (
    QuarterClock,
    ScoreTiming,
    ScoreTimingError,
    grid_clock,
    interpolate_anchor,
    midi_clock,
    read_tempo_grid,
    strip_repeat_suffix,
)
from zapada.transcription.notes_io import read_notes_file
from zapada.works.markers import read_downbeats

logger = logging.getLogger(__name__)

TILE_PIXELS = 768
MAX_CACHED_TILES = 48
MAX_LOADED_SCORES = 6
READABLE_STAFF_SPACE_PIXELS = 12.0  # size of the score with the zoom at 1
ZOOM_STEP = 1.2
MIN_ZOOM = 0.5
MAX_ZOOM = 3.0
PAGE_MARGIN = 14
CLICK_TOLERANCE_PIXELS = 4
CURSOR_WIDTH = 3.0
MESSAGE_PAGE, GRAPHICS_PAGE, NOTES_PAGE = 0, 1, 2  # pages of the viewer stack
# Bar in the Notes view: 16 px on the sides, 12 top and bottom (the bottom 12 separate the bar from the body), the 32 px
# X and the vertical separator before it.
NOTES_BAR_MARGIN = 16
NOTES_BAR_TOP = 12
NOTES_CLOSE_SIZE = 32
BAR_SEPARATOR_HEIGHT = 20
DEFAULT_TEMPO_QUARTERS_PER_SECOND = 2.0  # 120 quarters per minute when there is neither tempo.json nor MIDI


@dataclass(frozen=True)
class ScoreSources:
    """The files of a work the score and its time come from."""

    musicxml: Path
    tempo: Path | None = None
    midi: Path | None = None
    notes: Path | None = None  # notes.json of an imported score: its notes carry the Verovio id (`score_id`)
    parts: Path | None = None  # <source>.parts.json: the parts of the full score
    sync: Path | None = None  # <source>.sync.json: the anchors (measure, second) that synchronize the score with the audio
    markers: Path | None = None  # markers.json: its downbeats build the anchors when there is no tempo map


@dataclass(frozen=True)
class LoadedScore:
    """The engraved score and its time. `base_clock` and `notes` keep what is needed to redo the time when the
    anchors change, without engraving again."""

    engraved: EngravedScore
    timing: ScoreTiming
    base_clock: QuarterClock
    notes: list[dict] | None = None
    anchors: tuple[SyncAnchor, ...] = ()


def measure_quarters(timemap) -> list[float]:
    return [float(entry["qstamp"]) for entry in timemap if "measureOn" in entry]


def build_timing(timemap, base_clock: QuarterClock, notes: list[dict] | None,
                 anchors: tuple[SyncAnchor, ...]) -> ScoreTiming:
    """With 2 or more valid anchors the time comes from them, that of the notes too (those of notes.json no longer
    apply: they belong to the previous tempo); without them, the usual tempo."""
    clock = sync_clock(anchors, measure_quarters(timemap))
    if clock is not None:
        return ScoreTiming(timemap, clock)
    return ScoreTiming(timemap, base_clock, notes)


def read_anchors(sources: ScoreSources, measure_count: int) -> tuple[SyncAnchor, ...]:
    """The saved anchors; empty if there is no file, it cannot be read or it belongs to a score with other measures
    (it is logged: the file is replaced on the next edit)."""
    if sources.sync is None or not sources.sync.is_file():
        return ()
    try:
        saved = read_sync_file(sources.sync)
    except ScoreSyncError as error:
        logger.warning("No se pudo leer la sincronía de %s: %s", sources.sync, error)
        return ()
    if saved.measure_count != measure_count:
        logger.warning("La sincronía de %s es de una partitura de %d compases y esta tiene %d: se ignora",
                       sources.sync, saved.measure_count, measure_count)
        return ()
    return saved.anchors


def build_clock(timemap, sources: ScoreSources) -> QuarterClock:
    end_quarter = max(float(timemap[-1]["qstamp"]), 1.0) if timemap else 1.0
    if sources.tempo is not None and sources.tempo.is_file():
        return grid_clock(measure_quarters(timemap), end_quarter, read_tempo_grid(sources.tempo))
    if sources.midi is not None and sources.midi.is_file():
        return midi_clock(sources.midi, end_quarter)
    return QuarterClock([0.0, end_quarter], [0.0, end_quarter / DEFAULT_TEMPO_QUARTERS_PER_SECOND])


def read_minimum_figure(sources: ScoreSources | None) -> float:
    """The minimum figure of the fixed staff (a sixteenth) at the tempo of the score map; without a map, or with one
    that cannot be read (it is logged), at 120 quarters per minute."""
    if sources is None or sources.tempo is None or not sources.tempo.is_file():
        return DEFAULT_MINIMUM_FIGURE_SECONDS
    try:
        return minimum_figure_seconds(read_tempo_grid(sources.tempo).beats)
    except ScoreTimingError as error:
        logger.warning("No se pudo leer el tempo de %s para el pentagrama fijo: %s", sources.tempo, error)
        return DEFAULT_MINIMUM_FIGURE_SECONDS


def read_score_notes(path: Path | None, timemap) -> list[dict] | None:
    """The notes of notes.json with `score_id`; None if there is no file, it predates that field or its ids are not
    the ones Verovio gives this score (another Verovio version): the staff then uses the time map."""
    if path is None or not path.is_file():
        return None
    notes = [note for note in read_notes_file(path)[0] if note.get("score_id")]
    known = {note_id for entry in timemap for note_id in entry.get("on", ())}
    if not notes or any(note["score_id"] not in known for note in notes):
        logger.warning("Las notas de %s no coinciden con la partitura grabada: la pauta sigue el mapa de tiempos", path)
        return None
    return notes


def read_part_rows(path: Path | None) -> list[dict]:
    """The rows of parts.json (one per instrument); empty if there is no file or it cannot be read (it is logged)."""
    if path is None or not path.is_file():
        return []
    try:
        return list(json.loads(path.read_text(encoding="utf-8")).get("parts", []))
    except (OSError, ValueError, AttributeError) as error:
        logger.warning("No se pudo leer %s: %s", path, error)
        return []


def load_score(sources: ScoreSources, layout: str, transpose: int, ink: str, part_indices=None) -> LoadedScore | ErrorInfo:
    """Runs in a background thread: an error with a code comes back as a value to show it translated."""
    try:
        engraved = engrave(sources.musicxml, layout, transpose, ink, part_indices)
        notes = read_score_notes(sources.notes, engraved.timemap)
        base_clock = build_clock(engraved.timemap, sources)
        anchors = read_anchors(sources, len(measure_quarters(engraved.timemap)))
        return LoadedScore(engraved, build_timing(engraved.timemap, base_clock, notes, anchors), base_clock, notes, anchors)
    except CodedError as error:
        logger.error("No se pudo preparar la partitura %s: %s", sources.musicxml, error)
        return error.info


class SvgTileItem(QGraphicsItem):
    """An SVG page painted by on screen tiles of TILE_PIXELS, kept while the scale does not change."""

    def __init__(self, renderer: QSvgRenderer, width: float, height: float) -> None:
        super().__init__()
        self.renderer = renderer
        self.size = (width, height)
        self._scale = 0.0
        self._tiles: OrderedDict[tuple[int, int], QPixmap] = OrderedDict()
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemUsesExtendedStyleOption)

    def boundingRect(self) -> QRectF:
        return QRectF(0.0, 0.0, *self.size)

    def paint(self, painter: QPainter, option, _widget=None) -> None:
        scale = painter.deviceTransform().m11()
        if not math.isclose(scale, self._scale, rel_tol=1e-6):
            self._scale = scale
            self._tiles.clear()
        exposed = option.exposedRect.intersected(self.boundingRect())
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        tile_units = TILE_PIXELS / scale
        for column in range(int(exposed.left() // tile_units), int(exposed.right() // tile_units) + 1):
            for row in range(int(exposed.top() // tile_units), int(exposed.bottom() // tile_units) + 1):
                pixmap = self._tile(column, row)
                painter.drawPixmap(QRectF(column * tile_units, row * tile_units, tile_units, tile_units), pixmap,
                                   QRectF(pixmap.rect()))

    def _tile(self, column: int, row: int) -> QPixmap:
        key = (column, row)
        pixmap = self._tiles.get(key)
        if pixmap is not None:
            self._tiles.move_to_end(key)
            return pixmap
        pixmap = QPixmap(TILE_PIXELS, TILE_PIXELS)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(-column * TILE_PIXELS, -row * TILE_PIXELS)
        painter.scale(self._scale, self._scale)
        self.renderer.render(painter, self.boundingRect())
        painter.end()
        self._tiles[key] = pixmap
        if len(self._tiles) > MAX_CACHED_TILES:
            self._tiles.popitem(last=False)
        return pixmap


class OverlaySvgItem(QGraphicsItem):
    """An SVG with few elements drawn as a vector over the page; it only paints what is visible."""

    def __init__(self, renderer: QSvgRenderer, width: float, height: float) -> None:
        super().__init__()
        self.renderer = renderer
        self.size = (width, height)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemUsesExtendedStyleOption)

    def boundingRect(self) -> QRectF:
        return QRectF(0.0, 0.0, *self.size)

    def paint(self, painter: QPainter, option, _widget=None) -> None:
        painter.setClipRect(option.exposedRect)
        self.renderer.render(painter, self.boundingRect())


class AnchorHandle(QGraphicsRectItem):
    """The handle of a sync anchor: a vertical bar at the start of its measure dragged from side to side."""

    def __init__(self, measure: int, rect: QRectF, is_manual: bool) -> None:
        super().__init__(rect)
        self.measure = measure
        color = theme.ACCENT if is_manual else theme.with_alpha(theme.ACCENT, 140)
        self.setBrush(QBrush(color))
        self.setPen(QPen(Qt.PenStyle.NoPen))
        self.setZValue(2.5)
        self.setCursor(Qt.CursorShape.SizeHorCursor)
        self.setToolTip(translate("ScoreView", "Drag to move this measure's start. Right-click to remove it."))


class ScoreGraphicsView(QGraphicsView):
    """View dragged with the mouse; a click without a drag is reported in scene coordinates. The anchor handles are
    dragged with the left button (`handle_dropped` with what moved) and removed with the right one."""

    clicked = Signal(QPointF)
    zoom_requested = Signal(int)
    handle_dropped = Signal(int, float)  # measure, horizontal offset in scene units
    handle_removed = Signal(int)

    def __init__(self, scene: QGraphicsScene, parent: QWidget | None = None) -> None:
        super().__init__(scene, parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setBackgroundBrush(QBrush(theme.BACKGROUND))
        self.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate)
        self._press: QPoint | None = None
        self._dragged: AnchorHandle | None = None
        self._drag_origin = 0.0

    def _handle_at(self, position: QPoint) -> AnchorHandle | None:
        return next((item for item in self.items(position) if isinstance(item, AnchorHandle)), None)

    def mousePressEvent(self, event) -> None:
        handle = self._handle_at(event.position().toPoint())
        if handle is not None and event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            self._press = None
            if event.button() == Qt.MouseButton.RightButton:
                self.handle_removed.emit(handle.measure)
            else:
                self._dragged = handle
                self._drag_origin = self.mapToScene(event.position().toPoint()).x()
            event.accept()
            return
        self._press = event.position().toPoint() if event.button() == Qt.MouseButton.LeftButton else None
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._dragged is not None:
            self._dragged.setX(self.mapToScene(event.position().toPoint()).x() - self._drag_origin)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._dragged is not None and event.button() == Qt.MouseButton.LeftButton:
            handle, self._dragged = self._dragged, None
            delta = self.mapToScene(event.position().toPoint()).x() - self._drag_origin
            handle.setX(0.0)
            self.handle_dropped.emit(handle.measure, delta)
            event.accept()
            return
        super().mouseReleaseEvent(event)
        if self._press is not None and event.button() == Qt.MouseButton.LeftButton:
            moved = (event.position().toPoint() - self._press).manhattanLength()
            if moved <= CLICK_TOLERANCE_PIXELS:
                self.clicked.emit(self.mapToScene(event.position().toPoint()))
        self._press = None

    def wheelEvent(self, event: QWheelEvent) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom_requested.emit(1 if event.angleDelta().y() > 0 else -1)
            event.accept()
            return
        super().wheelEvent(event)


@dataclass
class _PageGeometry:
    """What is needed from QtSvg for a page: measures and systems with their rectangles, and the cursor points."""

    renderer: QSvgRenderer
    measure_rects: dict[str, QRectF]
    system_rects: list[QRectF]
    anchor_times: list[float]
    anchors: list[tuple[float, int]]  # (x, system) of each instant a note starts


class ScoreView(QWidget):
    """The viewer: control bar, message (no score, loading, error) and the score with a cursor."""

    seek_requested = Signal(float)
    generate_requested = Signal()
    close_requested = Signal()
    layout_chosen = Signal(str)  # only when the person presses Notes, Pages or Strip (not when restoring the view)
    analyze_chords_requested = Signal()
    chord_options_changed = Signal(str, str, bool)
    key_changed = Signal(object)  # the key the person chose on the fixed staff: Key or None
    sync_edited = Signal()  # the person changed the anchors: a new step for the shared undo
    sync_message = Signal(str)  # sync notices (mode, nothing to build, could not save)

    def __init__(self, clock: PlaybackClock, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ScoreView")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.clock = clock
        self.layout_name = LAYOUT_NOTES
        self._unreliable_reason: str | None = None
        self.zoom = 1.0
        self.transpose = 0
        self.sources: ScoreSources | None = None
        self.is_generating_possible = True
        self._state = "empty"
        self._error = ErrorInfo()
        # Each layout, transposition and part selection keeps its engraved SVG; only the latest few stay in memory.
        self._loaded: OrderedDict[tuple, LoadedScore] = OrderedDict()
        self._requested_key: tuple | None = None
        self.part_rows: list[dict] = []
        self.part_index: int | None = None  # chosen row of parts.json; None is the whole score
        self._current: LoadedScore | None = None
        self._geometry: dict[int, _PageGeometry] = {}
        self._page_starts: list[float] = []
        self._page_index = 0
        self._shown_page = -1
        self._highlight_item: OverlaySvgItem | None = None
        self._highlighted: frozenset[str] = frozenset()
        self._active: frozenset[str] = frozenset()
        self._marks: list[QGraphicsRectItem] = []
        self._marker_times: list[float] = []
        self._loop: tuple[float, float] | None = None
        self._cursor_item: QGraphicsRectItem | None = None
        self._tile_item: SvgTileItem | None = None
        self._followed_seconds = -1.0
        self._table: SyncTable | None = None
        self._is_syncing = False
        self._handles: list[AnchorHandle] = []
        self.task = LatestTask("score", self)
        self.task.finished.connect(self._on_loaded)
        self.task.failed.connect(self._on_failed)
        self._build_interface()
        bind_call(self, self._refresh_texts)

    def _build_interface(self) -> None:
        self.layout_control = SegmentedControl()
        self.layout_control.add_option(LAYOUT_NOTES, lambda: self.tr("Notes"),
                                       lambda: self._layout_tooltip(LAYOUT_NOTES), "ph.music-notes")
        self.layout_control.add_option(LAYOUT_PAGES, lambda: self.tr("Pages"),
                                       lambda: self._layout_tooltip(LAYOUT_PAGES), "ph.file-text")
        self.layout_control.add_option(LAYOUT_STRIP, lambda: self.tr("Strip"),
                                       lambda: self._layout_tooltip(LAYOUT_STRIP), "ph.rows")
        self.layout_control.selected.connect(self._on_layout_chosen)
        self.previous_button = IconButton("ph.caret-left", lambda: self.tr("Previous page"), size=28)
        self.next_button = IconButton("ph.caret-right", lambda: self.tr("Next page"), size=28)
        self.previous_button.clicked.connect(lambda: self.show_page(self._page_index - 1))
        self.next_button.clicked.connect(lambda: self.show_page(self._page_index + 1))
        self.page_label = QLabel()
        self.page_label.setObjectName("Caption")
        self.zoom_out_button = IconButton("ph.magnifying-glass-minus", lambda: self.tr("Zoom out the score"), size=28)
        self.zoom_in_button = IconButton("ph.magnifying-glass-plus", lambda: self.tr("Zoom in the score"), size=28)
        self.zoom_out_button.clicked.connect(lambda: self.change_zoom(-1))
        self.zoom_in_button.clicked.connect(lambda: self.change_zoom(1))
        self.layout_control.setProperty("size", "large")
        self.part_selector = QComboBox()
        self.part_selector.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.part_selector.activated.connect(self._on_part_chosen)
        self.part_selector.hide()
        self.notes_view = NotesView()
        self.notes_view.key_changed.connect(self.key_changed)
        self.notes_view.analyze_chords_requested.connect(self.analyze_chords_requested)
        self.notes_view.chord_options_changed.connect(self.chord_options_changed)
        self.bar_separator = QFrame()
        self.bar_separator.setFixedSize(1, BAR_SEPARATOR_HEIGHT)
        theme.bind_style_sheet(self.bar_separator, lambda: f"background: {theme.BORDER.name()};")
        self._build_sync_chip()
        bar = ScoreBar(self.layout_control, self.sync_chip, self.sync_label)
        self.bar_layout = bar.bar_layout
        for widget in (self.layout_control, self.part_selector, self.previous_button, self.page_label, self.next_button,
                       self.sync_chip, self.sync_menu_button, self.sync_label):
            self.bar_layout.addWidget(widget)
        self.bar_layout.addStretch(1)
        self.bar_layout.addWidget(self.zoom_out_button)
        self.bar_layout.addWidget(self.zoom_in_button)
        self.bar_layout.addWidget(bar.more_button)
        self.bar_layout.addWidget(self.notes_view.header_controls)
        bar.register_overflow([self.zoom_out_button, self.zoom_in_button, self.notes_view.header_controls])
        self.bar_layout.addSpacing(theme.SPACE_1)
        self.bar_layout.addWidget(self.bar_separator)
        self.bar_layout.addSpacing(theme.SPACE_1)
        self.close_button = PanelCloseButton(lambda: self.tr("Hide the staff"), "toggle_score")
        self.close_button.clicked.connect(self.close_requested)
        self.bar_layout.addWidget(self.close_button)
        enable_reset_on_right_click(self.part_selector, lambda: self.set_part(None), lambda: self.tr("All instruments"))
        self.scene = QGraphicsScene(self)
        self.view = ScoreGraphicsView(self.scene)
        self.view.clicked.connect(self._on_clicked)
        self.view.handle_dropped.connect(self._on_handle_dropped)
        self.view.handle_removed.connect(self._on_handle_removed)
        self.view.zoom_requested.connect(self.change_zoom)
        self.message = QLabel()
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.message.setWordWrap(True)
        self.message.setObjectName("Caption")
        self.generate_button = QPushButton()
        self.generate_button.setProperty("primary", True)
        self.generate_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.generate_button.clicked.connect(self.generate_requested)
        message_page = QWidget()
        message_layout = QVBoxLayout(message_page)
        message_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        message_layout.setSpacing(theme.SPACE_3)
        message_layout.addWidget(self.message)
        message_layout.addWidget(self.generate_button, 0, Qt.AlignmentFlag.AlignCenter)
        self.stack = QStackedWidget()
        self.stack.addWidget(message_page)
        self.stack.addWidget(self.view)
        self.stack.addWidget(self.notes_view)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.bar = bar
        layout.addWidget(bar)
        layout.addWidget(self.stack, 1)
        bind_text(self.generate_button, lambda: self.tr("Create score"))
        self._show_state("empty")

    def _build_sync_chip(self) -> None:
        """The Sync chip of the bar (with Pages or Strip), its anchors menu and how many there are."""
        self.sync_chip = ChipButton(lambda: self.tr("Sync"), "ph.arrows-left-right",
                                    lambda: self.tr("Click each measure as it starts, or drag its anchors"),
                                    is_checkable=True)
        self.sync_chip.setObjectName("ScoreSyncChip")
        self.sync_chip.clicked.connect(self.set_syncing)
        enable_reset_on_right_click(self.sync_chip, lambda: self.set_syncing(False), lambda: self.tr("not syncing"))
        self.sync_menu_button = IconButton("ph.caret-down", lambda: self.tr("Sync options"), size=28)
        self.sync_menu_button.setObjectName("ScoreSyncMenu")
        self.sync_menu = QMenu(self.sync_menu_button)
        for name, label, action in (
                ("arm_action", lambda: self.tr("Build from the beats"), self.arm_sync),
                ("tap_action", lambda: self.tr("Mark the next measure"), self.tap_next_measure),
                ("clear_action", lambda: self.tr("Clear the anchors"), self.clear_sync)):
            menu_action = self.sync_menu.addAction("")
            bind_text(menu_action, label)
            menu_action.triggered.connect(lambda _checked=False, run=action: run())
            setattr(self, f"sync_{name}", menu_action)
        self.sync_menu_button.clicked.connect(
            lambda: self.sync_menu.popup(self.sync_menu_button.mapToGlobal(QPoint(0, self.sync_menu_button.height()))))
        self.sync_label = QLabel()
        self.sync_label.setObjectName("Caption")
        self.sync_label.hide()

    def _refresh_sync_chip(self) -> None:
        """The chip follows the sync mode; it is only offered with a score engraved in Pages or Strip."""
        is_offered = self._table is not None and self._state == "ready" and self.layout_name != LAYOUT_NOTES
        self.sync_chip.setVisible(is_offered)
        self.sync_menu_button.setVisible(is_offered)
        self.sync_chip.setChecked(self._is_syncing)
        count = len(self._table.anchors) if self._table is not None else 0
        has_label = is_offered and (self._is_syncing or count > 0)
        self.sync_label.setText(self.tr("{count} anchors").format(count=count) if has_label else "")
        self.sync_label.setVisible(has_label and not self.bar.sync_label.property("is_compact"))

    def _refresh_texts(self) -> None:
        self._refresh_sync_chip()
        total = len(self._current.engraved.pages) if self._current else 0
        self.page_label.setText(self.tr("Page {page} of {total}").format(page=self._page_index + 1, total=total)
                                if total > 1 else "")
        self._apply_message()

    def _apply_message(self) -> None:
        texts = {
            "empty": self.tr("This work has no score yet. Create it from the notes to read along while it plays."),
            "loading": self.tr("Drawing the score..."),
            "error": error_text(self._error) if self._error else "",
        }
        self.message.setText(texts.get(self._state, ""))
        self.generate_button.setVisible(self._state == "empty" and self.is_generating_possible)

    def _show_state(self, state: str) -> None:
        self._state = state
        self._apply_message()
        is_notes = self.layout_name == LAYOUT_NOTES
        self.stack.setCurrentIndex(NOTES_PAGE if is_notes else (GRAPHICS_PAGE if state == "ready" else MESSAGE_PAGE))
        is_ready = state == "ready"
        pages_shown = is_ready and self.layout_name == LAYOUT_PAGES and len(self._current.engraved.pages) > 1
        for widget in (self.previous_button, self.next_button, self.page_label):
            widget.setVisible(pages_shown)
        for widget in (self.zoom_in_button, self.zoom_out_button):
            widget.setVisible(not is_notes)
            widget.setEnabled(is_ready)
        self.part_selector.setVisible(len(self.part_rows) > 1 and not is_notes)
        self._refresh_sync_chip()
        self._arrange_bar(is_notes)

    def _arrange_bar(self, is_notes: bool) -> None:
        """In Notes the bar carries the key, the separator and the big X, and the whole panel goes over the surface;
        in Pages and Strip the usual compact bar remains."""
        self.notes_view.header_controls.setVisible(is_notes)
        self.bar_separator.setVisible(is_notes)
        if is_notes:
            self.bar_layout.setContentsMargins(NOTES_BAR_MARGIN, NOTES_BAR_TOP, NOTES_BAR_MARGIN, NOTES_BAR_TOP)
        else:
            self.bar_layout.setContentsMargins(theme.SPACE_3, theme.SPACE_1, theme.SPACE_3, theme.SPACE_1)
        size = NOTES_CLOSE_SIZE if is_notes else PanelCloseButton.SIZE
        self.close_button.setFixedSize(size, size)
        if self.property("layout") != self.layout_name:
            self.setProperty("layout", self.layout_name)
            self.style().unpolish(self)
            self.style().polish(self)

    @property
    def state(self) -> str:
        return self._state

    def set_sources(self, sources: ScoreSources | None, can_generate: bool = True) -> None:
        """A new work (or its newly created score); if the viewer is visible, it loads it at once."""
        self.sources = sources
        self.is_generating_possible = can_generate
        self.part_rows = read_part_rows(sources.parts if sources else None)
        self.part_index = None
        self._fill_part_selector()
        self.notes_view.set_minimum_figure(read_minimum_figure(sources))
        self._loaded.clear()
        self._requested_key = None
        self._current = None
        self._table = None
        self._is_syncing = False
        self.task.cancel()
        self._clear_scene()
        self._show_state("empty" if sources is None else "loading")
        if self.isVisible() and sources is not None:
            self._request()

    def _fill_part_selector(self) -> None:
        self.part_selector.clear()
        self.part_selector.addItem(self.tr("All instruments"))
        for row in self.part_rows:
            self.part_selector.addItem(str(row.get("name") or row.get("track")))
        self.part_selector.setToolTip(self.tr("Choose which instrument's part to show"))
        self.part_selector.setVisible(len(self.part_rows) > 1 and self.layout_name != LAYOUT_NOTES)

    def set_part(self, index: int | None) -> None:
        """Shows all the parts (None) or the one of that row of parts.json."""
        if index is not None and not 0 <= index < len(self.part_rows):
            index = None
        self.part_selector.setCurrentIndex(0 if index is None else index + 1)
        if index == self.part_index:
            return
        self.part_index = index
        self._request_if_visible()

    def _on_part_chosen(self, position: int) -> None:
        self.set_part(None if position == 0 else position - 1)

    def _selected_indices(self) -> tuple[int, ...] | None:
        if self.part_index is None:
            return None
        return tuple(self.part_rows[self.part_index].get("parts", ()))

    def _cache_key(self) -> tuple:
        return (self.layout_name, self.transpose, self.part_index)

    def activate(self) -> None:
        """The viewer became visible: it loads the score if it was not asked for yet."""
        if self.sources is not None and self._requested_key is None:
            self._request()

    def set_transpose(self, semitones: int) -> None:
        self.notes_view.set_transpose(semitones)
        if semitones == self.transpose:
            return
        self.transpose = semitones
        self._request_if_visible()

    def set_layout(self, layout: str) -> None:
        """Changes the view without notifying. Pages and Strip are not allowed with an unreliable score: it goes back
        to Notes."""
        if layout not in LAYOUTS or (layout != LAYOUT_NOTES and self._unreliable_reason is not None):
            layout = LAYOUT_NOTES
        if layout == self.layout_name:
            return
        self.layout_name = layout
        self.layout_control.set_current(layout)
        self._show_state(self._state)
        if layout == LAYOUT_NOTES:
            self.notes_view.update_time(self.clock.now())
        else:
            self._request_if_visible()

    def _on_layout_chosen(self, layout: str) -> None:
        self.set_layout(layout)
        self.layout_chosen.emit(layout)

    def set_unreliable_reason(self, reason: str | None) -> None:
        """Why the score of this work does not serve for measures or meter (REASON_*), or None if it is reliable.
        With a reason, Pages and Strip are disabled with their explanation and, if one was open, it goes to Notes."""
        self._unreliable_reason = reason
        for layout in (LAYOUT_PAGES, LAYOUT_STRIP):
            button = self.layout_control.button(layout)
            button.setEnabled(reason is None)
            button.setToolTip(self._layout_tooltip(layout))
        if reason is not None and self.layout_name != LAYOUT_NOTES:
            self.set_layout(LAYOUT_NOTES)

    def _layout_tooltip(self, layout: str) -> str:
        if layout != LAYOUT_NOTES and self._unreliable_reason == REASON_TRANSCRIBED_AUDIO:
            return self.tr("Audio transcription does not give reliable measures, meter or key.")
        if layout != LAYOUT_NOTES and self._unreliable_reason == REASON_LIVE_MIDI:
            return self.tr("This MIDI was played live, not exported from notation software, so its measures and "
                           "meter are not reliable.")
        if layout == LAYOUT_PAGES:
            return self.tr("Show the score as pages")
        if layout == LAYOUT_STRIP:
            return self.tr("Show the score as one continuous strip")
        return self.tr("Show the notes sounding now on a fixed staff")

    def set_notes_source(self, index, is_transcribed: bool, pedal: list[dict] | None = None) -> None:
        """The notes of the main source of the work (where the fixed staff and the suggested key come from) and its
        sustain pedal spans."""
        self.notes_view.set_source(index, is_transcribed, pedal)

    def set_chords(self, document) -> None:
        """The chords read from the audio (or None if the work has none) for the Notes view."""
        self.notes_view.set_chords(document)

    def set_chord_options(self, source: str, style: str, is_simplified: bool) -> None:
        self.notes_view.set_chord_options(source, style, is_simplified)

    def set_staff_key(self, key) -> None:
        self.notes_view.set_key(key)

    def attach_midi(self, midi) -> None:
        self.notes_view.attach_midi(midi)

    def set_live_input_allowed(self, is_allowed: bool) -> None:
        self.notes_view.set_live_allowed(is_allowed)

    def _request_if_visible(self) -> None:
        """With the panel hidden nothing is engraved: it stays pending and `activate` asks for it when shown."""
        if self.sources is None:
            return
        if self.isVisible():
            self._request()
        else:
            self._requested_key = None

    def _request(self) -> None:
        if self.sources is None or self.layout_name == LAYOUT_NOTES:
            return
        key = self._cache_key()
        self._requested_key = key
        cached = self._loaded.get(key)
        if cached is not None:
            self._loaded.move_to_end(key)
            self._adopt(cached)
            return
        if self._current is None:
            self._show_state("loading")
        self.task.start(load_score, self.sources, self.layout_name, self.transpose, theme.TEXT.name(),
                        self._selected_indices())

    def _on_loaded(self, result) -> None:
        if isinstance(result, ErrorInfo):
            self._error = result
            self._clear_scene()
            self._show_state("error")
            return
        key = (result.engraved.layout, result.engraved.transpose, self._index_of(result.engraved.part_indices))
        if self._table is not None and result.anchors != self._table.anchors:
            result = self._retimed(result)
        self._loaded[key] = result
        self._loaded.move_to_end(key)
        while len(self._loaded) > MAX_LOADED_SCORES:
            self._loaded.popitem(last=False)
        if self._requested_key == key:
            self._adopt(result)

    def _index_of(self, part_indices) -> int | None:
        if part_indices is None:
            return None
        for position, row in enumerate(self.part_rows):
            if tuple(row.get("parts", ())) == tuple(part_indices):
                return position
        return None

    def _on_failed(self, message: str) -> None:
        self._error = ErrorInfo(detail=message)
        self._clear_scene()
        self._show_state("error")

    def _adopt(self, loaded: LoadedScore) -> None:
        previous_time = self.clock.now()
        self._current = loaded
        if self._table is None:
            self._table = SyncTable(len(loaded.timing.measures), loaded.anchors)
        self._geometry.clear()
        self._build_anchors()
        self._shown_page = -1
        self._active = frozenset()
        self._show_state("ready")
        self._page_index = self._page_for_time(previous_time)
        self._show_page_items(self._page_index)
        self.update_playhead(force=True)
        self._refresh_texts()

    def _build_anchors(self) -> None:
        timing = self._current.timing
        self._page_starts = []
        for index, page in enumerate(self._current.engraved.pages):
            by_time: dict[float, tuple[float, int]] = {}
            for note_id, glyph in page.notes.items():
                start = timing.start_seconds(note_id)
                if start is None:
                    continue
                known = by_time.get(start)
                by_time[start] = (glyph.x, glyph.system) if known is None or glyph.x < known[0] else known
            ordered = sorted(by_time)
            known = self._geometry.get(index)
            if known is None:
                self._geometry[index] = _PageGeometry(
                    QSvgRenderer(QByteArray(page.svg)), {}, [], ordered, [by_time[start] for start in ordered])
            else:
                known.anchor_times, known.anchors = ordered, [by_time[start] for start in ordered]
            self._page_starts.append(ordered[0] if ordered else math.inf)

    def _page_for_time(self, seconds: float) -> int:
        if not self._current or self.layout_name == LAYOUT_STRIP:
            return 0
        index = bisect_right(self._page_starts, seconds) - 1
        return min(max(index, 0), len(self._current.engraved.pages) - 1)

    def _clear_scene(self) -> None:
        self.scene.clear()
        self._highlight_item = None
        self._highlighted = frozenset()
        self._marks.clear()
        self._handles.clear()
        self._cursor_item = None
        self._tile_item = None
        self._shown_page = -1
        self._followed_seconds = -1.0

    def show_page(self, index: int) -> None:
        if not self._current:
            return
        index = min(max(index, 0), len(self._current.engraved.pages) - 1)
        if index != self._shown_page:
            self._page_index = index
            self._show_page_items(index)
            self.update_playhead(force=True)
            self._refresh_texts()

    def _show_page_items(self, index: int) -> None:
        self._clear_scene()
        page = self._current.engraved.pages[index]
        geometry = self._geometry[index]
        self._ensure_rects(page, geometry)
        paper = QGraphicsRectItem(0, 0, page.width, page.height)
        paper.setBrush(QBrush(theme.SURFACE))
        paper.setPen(QPen(theme.BORDER_STRONG, 0))
        paper.setZValue(-2)
        self.scene.addItem(paper)
        self._tile_item = SvgTileItem(geometry.renderer, page.width, page.height)
        self._tile_item.setZValue(0)
        self.scene.addItem(self._tile_item)
        self.scene.setSceneRect(QRectF(-PAGE_MARGIN, -PAGE_MARGIN, page.width + 2 * PAGE_MARGIN,
                                       page.height + 2 * PAGE_MARGIN))
        cursor = QGraphicsRectItem(0, 0, CURSOR_WIDTH, 10)
        cursor.setBrush(QBrush(theme.with_alpha(theme.TEXT, 120)))
        cursor.setPen(QPen(Qt.PenStyle.NoPen))
        cursor.setZValue(1.2)
        cursor.hide()
        self.scene.addItem(cursor)
        self._cursor_item = cursor
        self._shown_page = index
        self._apply_zoom()
        self.view.horizontalScrollBar().setValue(self.view.horizontalScrollBar().minimum())
        self.view.verticalScrollBar().setValue(self.view.verticalScrollBar().minimum())
        self._refresh_marks()
        self._refresh_handles()

    @staticmethod
    def _ensure_rects(page: PageLayout, geometry: _PageGeometry) -> None:
        if geometry.measure_rects:
            return
        def page_rect(element_id: str) -> QRectF:
            bounds = geometry.renderer.boundsOnElement(element_id)
            factor = page.unit_factor
            return QRectF(bounds.x() * factor + page.origin_x, bounds.y() * factor + page.origin_y,
                          bounds.width() * factor, bounds.height() * factor)

        for measure_id in page.measure_ids:
            geometry.measure_rects[measure_id] = page_rect(measure_id)
        for system_id in page.system_ids:
            geometry.system_rects.append(page_rect(system_id))

    def change_zoom(self, direction: int) -> None:
        self.zoom = min(max(self.zoom * (ZOOM_STEP if direction > 0 else 1 / ZOOM_STEP), MIN_ZOOM), MAX_ZOOM)
        self._apply_zoom()

    def _apply_zoom(self) -> None:
        if not self._current:
            return
        page = self._current.engraved.pages[max(self._shown_page, 0)]
        readable = READABLE_STAFF_SPACE_PIXELS / page.staff_space
        if self.layout_name == LAYOUT_PAGES:
            available = max(self.view.viewport().width() - 2 * PAGE_MARGIN, 1)
            base = min(available / page.width, readable * 1.5)
        else:
            base = readable
        scale = base * self.zoom
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff if self.layout_name == LAYOUT_PAGES
                                               else Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.view.resetTransform()
        self.view.scale(scale, scale)
        if self.layout_name == LAYOUT_STRIP:
            self.view.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        else:
            self.view.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_zoom()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.activate()

    def set_marks(self, marker_times: list[float], loop: tuple[float, float] | None) -> None:
        """The markers and the A-B loop of the work, in audio seconds."""
        self._marker_times = list(marker_times)
        self._loop = loop
        self._refresh_marks()

    def _refresh_marks(self) -> None:
        for item in self._marks:
            self.scene.removeItem(item)
        self._marks.clear()
        if not self._current or self._shown_page < 0:
            return
        if self._loop is not None:
            self._add_loop_band(*self._loop)
        for seconds in self._marker_times:
            located = self._locate(seconds)
            if located is not None:
                self._add_mark(located, theme.VIOLET, 2.0)

    def _add_mark(self, located: tuple[float, QRectF], color: QColor, width: float) -> QGraphicsRectItem:
        x, band = located
        item = QGraphicsRectItem(x - width / 2, band.top(), width, band.height())
        item.setBrush(QBrush(color))
        item.setPen(QPen(Qt.PenStyle.NoPen))
        item.setZValue(2)
        self.scene.addItem(item)
        self._marks.append(item)
        return item

    def _add_loop_band(self, start: float, end: float) -> None:
        first, last = self._locate(start), self._locate(end)
        if first is not None and last is not None and first[1] == last[1]:
            band = QGraphicsRectItem(QRectF(first[0], first[1].top(), last[0] - first[0], first[1].height()))
            band.setBrush(QBrush(theme.with_alpha(theme.ACCENT, 38)))
            band.setPen(QPen(Qt.PenStyle.NoPen))
            band.setZValue(1)
            self.scene.addItem(band)
            self._marks.append(band)
        for located in (first, last):
            if located is not None:
                self._add_mark(located, theme.ACCENT, 2.5)

    def _locate(self, seconds: float) -> tuple[float, QRectF] | None:
        """x position and system band of an instant, if it falls on the visible page."""
        geometry = self._geometry.get(self._shown_page)
        if geometry is None or not geometry.anchors:
            return None
        if self.layout_name == LAYOUT_PAGES and self._page_for_time(seconds) != self._shown_page:
            return None
        x, system = interpolate_anchor(geometry.anchor_times, geometry.anchors, seconds)
        page = self._current.engraved.pages[self._shown_page]
        offset = 0.45 * page.staff_space
        return x - offset, geometry.system_rects[min(system, len(geometry.system_rects) - 1)]

    def update_playhead(self, force: bool = False) -> None:
        """Once per frame while it plays: cursor, sounding notes and visible page (without redrawing the SVG)."""
        if self.layout_name == LAYOUT_NOTES:
            self.notes_view.update_time(self.clock.now())
            return
        if not self._current or self._state != "ready":
            return
        seconds = self.clock.now()
        if self.layout_name == LAYOUT_PAGES:
            target = self._page_for_time(seconds)
            if target != self._shown_page:
                self.show_page(target)
                return
        timing = self._current.timing
        active = timing.active_ids(seconds)
        if active is not self._active or force:
            self._set_highlights(active)
            self._active = active
        located = self._locate(seconds)
        if located is not None and self._cursor_item is not None:
            x, band = located
            self._cursor_item.setRect(x - CURSOR_WIDTH / 2, band.top(), CURSOR_WIDTH, band.height())
            self._cursor_item.show()
            self._follow(x, band)

    def _set_highlights(self, active: frozenset[str]) -> None:
        """The sounding notes are painted again in the color of their hand: a small SVG with only those notes, over
        the page, replacing the previous one."""
        if self._highlight_item is not None:
            self.scene.removeItem(self._highlight_item)
            self._highlight_item = None
        page = self._current.engraved.pages[self._shown_page]
        glyph_ids = {strip_repeat_suffix(note_id) for note_id in active}
        colors = {note_id: (theme.RIGHT_HAND if page.notes[note_id].staff == 0 else theme.LEFT_HAND).name()
                  for note_id in glyph_ids if note_id in page.notes}
        self._highlighted = frozenset(colors)
        if not colors:
            return
        renderer = QSvgRenderer(QByteArray(tint_notes(page, colors)))
        self._highlight_item = OverlaySvgItem(renderer, page.width, page.height)
        self._highlight_item.setZValue(1.5)
        self.scene.addItem(self._highlight_item)

    @property
    def highlighted_ids(self) -> frozenset[str]:
        return self._highlighted

    @property
    def cursor_rect(self) -> QRectF | None:
        return None if self._cursor_item is None else self._cursor_item.rect()

    def _follow(self, x: float, band: QRectF) -> None:
        """In "Strip" it keeps the cursor fixed at the same fraction of the width as the roll playhead and moves the
        strip under it, only with the scroll bar (without engraving again). With playback paused it only follows if
        the time changed (a jump or a drag of the timeline), so the user can scroll it by hand. In "Pages" it centers
        the system vertically when it leaves the visible area."""
        if self.layout_name == LAYOUT_STRIP:
            seconds = self.clock.now()
            if self.clock.is_playing or seconds != self._followed_seconds:
                bar = self.view.horizontalScrollBar()
                offset = self.view.mapFromScene(QPointF(x, band.center().y())).x() - PLAYHEAD_FRACTION * self.view.viewport().width()
                bar.setValue(bar.value() + round(offset))
            self._followed_seconds = seconds
            return
        visible = self.view.mapToScene(self.view.viewport().rect()).boundingRect()
        if not (visible.top() <= band.top() and band.bottom() <= visible.bottom()):
            self.view.centerOn(QPointF(visible.center().x(), band.center().y()))

    def _on_clicked(self, position: QPointF) -> None:
        if not self._current or self._shown_page < 0:
            return
        if self._is_syncing:
            measure = self.measure_at_point(position)
            if measure is not None:
                self._edit_sync(self._table.tap(measure, self.clock.now()))
            return
        seconds = self.seconds_at_point(position)
        if seconds is not None:
            self.seek_requested.emit(seconds)

    def seconds_at_point(self, position: QPointF) -> float | None:
        """Audio a click seeks to: the note under the pointer or, if there is none, the start of the measure."""
        page = self._current.engraved.pages[self._shown_page]
        timing = self._current.timing
        space = page.staff_space
        best: tuple[float, str] | None = None
        for note_id, glyph in page.notes.items():
            center_x, center_y = glyph.x + 0.6 * space, glyph.y
            if abs(position.x() - center_x) <= 1.1 * space and abs(position.y() - center_y) <= 0.9 * space:
                distance = math.hypot(position.x() - center_x, position.y() - center_y)
                if best is None or distance < best[0]:
                    best = (distance, note_id)
        if best is not None and (start := timing.start_seconds(best[1])) is not None:
            return start
        rects = self._geometry[self._shown_page].measure_rects
        containing = [(rect.width() * rect.height(), measure_id) for measure_id, rect in rects.items()
                      if rect.contains(position)]
        return timing.start_seconds(min(containing)[1]) if containing else None

    def measure_at_point(self, position: QPointF) -> int | None:
        """The index of the measure (the smallest containing the point) of the visible page."""
        rects = self._geometry[self._shown_page].measure_rects
        containing = [(rect.width() * rect.height(), measure_id) for measure_id, rect in rects.items()
                      if rect.contains(position)]
        return self._current.timing.measure_index(min(containing)[1]) if containing else None

    # --- sync of the score with the recording (COMP-15)

    @property
    def is_syncing(self) -> bool:
        return self._is_syncing

    @property
    def sync_anchors(self) -> tuple[SyncAnchor, ...]:
        return self._table.anchors if self._table is not None else ()

    @property
    def anchor_handles(self) -> list[AnchorHandle]:
        return list(self._handles)

    def set_syncing(self, is_syncing: bool) -> None:
        """Turns the sync mode on or off: clicks on a measure then mark that it starts now, and the anchors show to
        drag them. With an empty table it builds itself from the detected beats, if any."""
        if self._table is None or self.layout_name == LAYOUT_NOTES:
            return
        self._is_syncing = is_syncing
        if is_syncing:
            self.sync_message.emit(self.tr("Sync mode: click each measure as it starts, or drag its anchors"))
            if not self._table.anchors:
                self.arm_sync()
        self._refresh_handles()

    def arm_sync(self) -> bool:
        """Builds the anchors from the tempo map of the score or, without it, from the marked downbeats."""
        if self._table is None or self.sources is None:
            return False
        anchors: tuple[SyncAnchor, ...] = ()
        if self.sources.tempo is not None and self.sources.tempo.is_file():
            try:
                anchors = arm_from_grid(self._table.measure_count, read_tempo_grid(self.sources.tempo))
            except ScoreTimingError as error:
                logger.warning("No se pudo armar la sincronía desde %s: %s", self.sources.tempo, error)
        if len(anchors) < 2:
            anchors = arm_from_downbeats(self._table.measure_count, read_downbeats(self.sources.markers))
        if len(anchors) < 2:
            self.sync_message.emit(self.tr("There are no detected beats to arm the sync from: click the measures while it plays"))
            return False
        return self._edit_sync(self._table.replace_all(anchors))

    def tap_next_measure(self) -> bool:
        """Marks that the measure after the last one played starts now (to play with a key or the palette)."""
        if self._table is None:
            return False
        return self._edit_sync(self._table.tap(self._table.next_measure_to_tap(), self.clock.now()))

    def clear_sync(self) -> bool:
        return self._edit_sync(self._table is not None and self._table.replace_all([]))

    def can_undo(self) -> bool:
        return self._table is not None and self._table.can_undo()

    def can_redo(self) -> bool:
        return self._table is not None and self._table.can_redo()

    def undo(self) -> bool:
        return self._table is not None and self._table.undo() and self._apply_sync()

    def redo(self) -> bool:
        return self._table is not None and self._table.redo() and self._apply_sync()

    def _on_handle_dropped(self, measure: int, delta_x: float) -> None:
        anchor = self._table.anchor_at(measure) if self._table is not None else None
        if anchor is None or abs(delta_x) < 1e-6:
            return
        measures = self._current.timing.measures
        rect = self._geometry[self._shown_page].measure_rects.get(measures[measure][0])
        if rect is None:
            return
        if measure + 1 < len(measures):
            duration = measures[measure + 1][1] - measures[measure][1]
        else:
            duration = measures[measure][1] - measures[measure - 1][1] if measure else 1.0
        lower, upper = self._table.neighbor_limits(measure)
        seconds = drag_seconds(anchor.seconds, delta_x, rect.width(), duration, lower, upper)
        self._edit_sync(self._table.move(measure, seconds))

    def _on_handle_removed(self, measure: int) -> None:
        if self._table is not None:
            self._edit_sync(self._table.remove(measure))

    def _edit_sync(self, has_changed: bool) -> bool:
        """An edit by the person: if something changed, it is applied and recorded as an undo step."""
        if has_changed and self._apply_sync():
            self.sync_edited.emit()
        return has_changed

    def _retimed(self, loaded: LoadedScore) -> LoadedScore:
        anchors = self._table.anchors
        return replace(loaded, timing=build_timing(loaded.engraved.timemap, loaded.base_clock, loaded.notes, anchors),
                       anchors=anchors)

    def _apply_sync(self) -> bool:
        """Redoes the time of the score with the current anchors and saves it: the cursor and the handles move,
        without engraving the SVG again. A file that cannot be saved is reported, but the change stays in the
        session."""
        self._loaded = OrderedDict((key, self._retimed(loaded)) for key, loaded in self._loaded.items())
        if self._current is not None:
            self._current = self._loaded.get(self._requested_key) or self._retimed(self._current)
            self._build_anchors()
            self._active = frozenset()
            self._refresh_marks()
            self._refresh_handles()
            self.update_playhead(force=True)
        if self.sources is not None and self.sources.sync is not None:
            try:
                write_sync_file(self.sources.sync, self._table.measure_count, self._table.anchors)
            except ScoreSyncError as error:
                logger.error("No se pudo guardar la sincronía: %s", error)
                self.sync_message.emit(error_text(error.info))
        return True

    def _refresh_handles(self) -> None:
        self._refresh_sync_chip()
        for handle in self._handles:
            self.scene.removeItem(handle)
        self._handles.clear()
        if not self._is_syncing or not self._current or self._shown_page < 0 or self._table is None:
            return
        page = self._current.engraved.pages[self._shown_page]
        width = 1.2 * page.staff_space
        for measure_id, rect in self._geometry[self._shown_page].measure_rects.items():
            index = self._current.timing.measure_index(measure_id)
            anchor = self._table.anchor_at(index) if index is not None else None
            if anchor is None:
                continue
            handle = AnchorHandle(index, QRectF(rect.left() - width / 2, rect.top(), width, rect.height()),
                                  anchor.origin == "manual")
            self.scene.addItem(handle)
            self._handles.append(handle)

    def sync_palette_commands(self) -> list[PaletteCommand]:
        """The sync actions for the palette; empty if no engraved score is visible."""
        if self._table is None or self._state != "ready" or self.layout_name == LAYOUT_NOTES:
            return []
        group = translate("ScoreView", "Score sync")
        toggle = (translate("ScoreView", "Stop syncing the score") if self._is_syncing
                  else translate("ScoreView", "Sync the score with the recording"))
        return [
            PaletteCommand("score_sync:toggle", toggle, group, lambda: self.set_syncing(not self._is_syncing)),
            PaletteCommand("score_sync:tap", translate("ScoreView", "Mark the next measure as starting now"), group,
                           self.tap_next_measure),
            PaletteCommand("score_sync:arm", translate("ScoreView", "Arm the sync from the detected beats"), group,
                           self.arm_sync),
            PaletteCommand("score_sync:clear", translate("ScoreView", "Clear the sync anchors"), group, self.clear_sync),
        ]
