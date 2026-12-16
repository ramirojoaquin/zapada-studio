"""Sibelius style score viewer inside the work view: read only, synchronized with playback.

The score is engraved once with Verovio (background thread) per load, transposition or layout; while it plays only
the cursor and the highlights of the sounding notes move, without drawing the SVG again. The SVG is painted by cached
tiles: QtSvg walks the whole document on each paint and the continuous strip of a long work weighs several MB.
"""
from __future__ import annotations

import logging
import math
from bisect import bisect_right
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, replace

from PySide6.QtCore import QByteArray, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QPen
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QComboBox,
    QGraphicsRectItem,
    QGraphicsScene,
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
from zapada.app.ui.bar_layout import Zone
from zapada.app.ui.controls import ChipButton, IconButton, SegmentedControl, set_property
from zapada.app.ui.live_text import bind_call, bind_text, on_language_change, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.ui.workers import LatestTask
from zapada.app.viewers.score.notes_view import NotesView
from zapada.app.viewers.score.score_engraving import (
    LAYOUT_NOTES,
    LAYOUT_PAGES,
    LAYOUT_STRIP,
    LAYOUTS,
    PageLayout,
    tint_notes,
)
from zapada.app.viewers.score.score_graphics import (
    AnchorHandle,
    OverlaySvgItem,
    ScoreGraphicsView,
    StaffNamesItem,
    SvgTileItem,
)
from zapada.app.viewers.score.score_loading import (
    LoadedScore,
    PartRow,
    ScoreSources,
    build_timing,
    load_score,
    read_minimum_figure,
    read_part_rows,
)
from zapada.app.viewers.time_window import PLAYHEAD_FRACTION
from zapada.audio.playback_clock import PlaybackClock
from zapada.errors import ErrorInfo
from zapada.score.score_plan import unique_abbreviations
from zapada.score.score_reliability import REASON_LIVE_MIDI, REASON_TRANSCRIBED_AUDIO
from zapada.score.score_sync import (
    ScoreSyncError,
    SyncAnchor,
    SyncTable,
    arm_from_downbeats,
    arm_from_grid,
    drag_seconds,
    write_sync_file,
)
from zapada.score.score_timing import ScoreTimingError, interpolate_anchor, read_tempo_grid, strip_repeat_suffix
from zapada.works.markers import read_downbeats

logger = logging.getLogger(__name__)

MAX_LOADED_SCORES = 6
READABLE_STAFF_SPACE_PIXELS = 12.0  # size of the score with the zoom at 1
# The staff names: their size and their distance to the staff lines, in staff spaces.
NAME_SIZE_STAFF_SPACES = 1.1
NAME_GAP_STAFF_SPACES = 1.0
ZOOM_STEP = 1.2
MIN_ZOOM = 0.5
MAX_ZOOM = 3.0
PAGE_MARGIN = 14
CURSOR_WIDTH = 3.0
MESSAGE_PAGE, GRAPHICS_PAGE, NOTES_PAGE = 0, 1, 2  # pages of the viewer stack
# Bar in the Notes view: 16 px on the sides, 12 top and bottom (the bottom 12 separate the bar from the body), the 32 px
# X and the vertical separator before it.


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
    layout_chosen = Signal(str)  # only when the person presses Notes, Pages or Strip (not when restoring the view)
    analyze_chords_requested = Signal()
    chord_options_changed = Signal(str, str, bool)
    chord_level_changed = Signal(bool)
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
        self.has_scroll_bars = True  # without them in the video export, where nobody scrolls
        self.transpose = 0
        self.sources: ScoreSources | None = None
        self.is_generating_possible = True
        self._state = "empty"
        self._error = ErrorInfo()
        # Each layout, transposition and part selection keeps its engraved SVG; only the latest few stay in memory.
        self._loaded: OrderedDict[tuple, LoadedScore] = OrderedDict()
        self._requested_key: tuple | None = None
        self.part_rows: list[PartRow] = []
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
        # Who names the staves (`set_staff_namer`), the names drawn before each system and, in Strip, the column of
        # short names that stays at the left edge once the start of the strip scrolls out of view.
        self.staff_namer: Callable[[PartRow | None], tuple[str, ...]] | None = None
        self._name_items: list[StaffNamesItem] = []
        self._sticky_names: StaffNamesItem | None = None
        self._names_start = 0.0
        self.task = LatestTask("score", self)
        self.task.finished.connect(self._on_loaded)
        self.task.failed.connect(self._on_failed)
        self._build_interface()
        bind_call(self, self._refresh_texts)
        on_language_change(self, self.refresh_staff_names)

    def _build_interface(self) -> None:
        self.layout_control = SegmentedControl()
        self.layout_control.add_option(LAYOUT_NOTES, lambda: self.tr("Current chord"),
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
        self.notes_view.chord_level_changed.connect(self.chord_level_changed)
        self._build_sync_chip()
        # The staff has no bar of its own: its controls go to the zones of its viewer bar.
        self.bar_controls: tuple[tuple[Zone, QWidget], ...] = (
            (Zone.VIEW, self.layout_control), (Zone.VIEW, self.previous_button), (Zone.VIEW, self.page_label),
            (Zone.VIEW, self.next_button), (Zone.VIEW, self.zoom_out_button), (Zone.VIEW, self.zoom_in_button),
            (Zone.SETTINGS, self.part_selector), (Zone.SETTINGS, self.sync_chip),
            (Zone.SETTINGS, self.sync_menu_button), (Zone.SETTINGS, self.sync_label),
            (Zone.SETTINGS, self.notes_view.header_controls))
        enable_reset_on_right_click(self.part_selector, lambda: self.set_part(None), lambda: self.tr("All instruments"))
        self.scene = QGraphicsScene(self)
        self.view = ScoreGraphicsView(self.scene)
        self.view.clicked.connect(self._on_clicked)
        self.view.handle_dropped.connect(self._on_handle_dropped)
        self.view.handle_removed.connect(self._on_handle_removed)
        self.view.zoom_requested.connect(self.change_zoom)
        self.view.horizontalScrollBar().valueChanged.connect(self._on_scrolled)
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
        self.sync_label.setText(self.tr("%n anchors", None, count) if has_label else "")
        self.sync_label.setVisible(has_label)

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
        """In Current chord the bar carries the key and the chord options; in Pages and Strip, the pages and sync."""
        self.notes_view.header_controls.setVisible(is_notes)
        set_property(self, "layout", self.layout_name)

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
            self.part_selector.addItem(row.name)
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
        return self.part_rows[self.part_index].parts

    def _cache_key(self) -> tuple:
        return (self.layout_name, self.transpose, self.part_index)

    def load_now(self) -> bool:
        """Engraves the score in this thread, for the offscreen viewers of the video export, which cannot draw a frame
        before it is ready; True if it is ready (False without a score or when it could not be engraved)."""
        if self.sources is None or self.layout_name == LAYOUT_NOTES:
            return False
        self._requested_key = self._cache_key()
        self._on_loaded(load_score(self.sources, self.layout_name, self.transpose, theme.TEXT.name(),
                                   self._selected_indices()))
        return self._state == "ready"

    def fit_height(self) -> None:
        """In Strip, the zoom that fills the height of the view with the whole strip (within the zoom limits): the video
        export, where nobody can scroll or zoom it."""
        if not self._current or self.layout_name != LAYOUT_STRIP:
            return
        page = self._current.engraved.pages[0]
        natural = (page.height + 2 * PAGE_MARGIN) * READABLE_STAFF_SPACE_PIXELS / page.staff_space
        self.zoom = min(max(self.view.viewport().height() / natural, MIN_ZOOM), MAX_ZOOM)
        self._apply_zoom()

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

    def set_chord_level(self, is_expanded: bool) -> None:
        self.notes_view.set_chord_level(is_expanded)

    def set_staff_key(self, key) -> None:
        self.notes_view.set_key(key)

    def attach_midi(self, midi) -> None:
        self.notes_view.attach_midi(midi)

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
            if row.parts == tuple(part_indices):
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
        self._name_items = []
        self._sticky_names = None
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
        self._add_staff_names(page, geometry)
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

    def set_staff_namer(self, namer: Callable[[PartRow | None], tuple[str, ...]] | None) -> None:
        """Who names the staves: `namer(row)` gives the name of each `<part>` of that row of parts.json (None, the
        whole score), in the current language. Without a namer, or when its names do not match the staves of the
        engraved score (an imported part with 2 staves), no names are written."""
        self.staff_namer = namer
        self.refresh_staff_names()

    def refresh_staff_names(self) -> None:
        """Writes the names again (the language or the part's name changed)."""
        if not self._current or self._shown_page < 0:
            return
        for item in self._name_items:
            self.scene.removeItem(item)
        if self._sticky_names is not None:
            self.scene.removeItem(self._sticky_names)
        self._add_staff_names(self._current.engraved.pages[self._shown_page], self._geometry[self._shown_page])
        self._place_sticky_names()

    @property
    def staff_names(self) -> tuple[str, ...]:
        """The names written before the first system, as they show (cut where they do not fit)."""
        return self._name_items[0].shown_names if self._name_items else ()

    @property
    def sticky_staff_names(self) -> tuple[str, ...]:
        """The short names of the column at the left edge of the strip; empty while it is hidden."""
        is_shown = self._sticky_names is not None and self._sticky_names.isVisible()
        return self._sticky_names.shown_names if is_shown else ()

    def _add_staff_names(self, page: PageLayout, geometry: _PageGeometry) -> None:
        """The full name of each staff before the first system and the short one before the rest, like a printed
        score; in Strip, also the column of short names that `_place_sticky_names` shows once the start scrolls out."""
        self._name_items = []
        self._sticky_names = None
        if self.staff_namer is None or not page.system_staves:
            return
        row_index = self._index_of(self._current.engraved.part_indices)
        names = tuple(self.staff_namer(None if row_index is None else self.part_rows[row_index]))
        if not names or any(len(system.lines) != len(names) for system in page.system_staves):
            return
        short_names = tuple(unique_abbreviations(names))
        size = NAME_SIZE_STAFF_SPACES * page.staff_space
        gap = NAME_GAP_STAFF_SPACES * page.staff_space
        for index, system in enumerate(page.system_staves):
            room = system.left - 2 * gap
            if room < size:
                continue
            texts = names if index == 0 else short_names
            item = StaffNamesItem([(text, (top + bottom) / 2) for text, (top, bottom) in zip(texts, system.lines,
                                                                                            strict=True)], size, room)
            item.setPos(system.left - gap, 0.0)
            item.setZValue(1.1)
            self.scene.addItem(item)
            self._name_items.append(item)
        if self.layout_name != LAYOUT_STRIP or not self._name_items or not geometry.system_rects:
            return
        first = page.system_staves[0]
        self._names_start = first.left - gap - max(StaffNamesItem.text_width(name, size) for name in names)
        room = min(max(StaffNamesItem.text_width(name, size) for name in short_names) + gap / 2, first.left - 2 * gap)
        band = geometry.system_rects[0]
        backing = QRectF(-room - gap, band.top() - gap, room + 2 * gap, band.height() + 2 * gap)
        self._sticky_names = StaffNamesItem([(text, (top + bottom) / 2) for text, (top, bottom)
                                             in zip(short_names, first.lines, strict=True)], size, room, backing)
        self._sticky_names.setZValue(1.8)
        self._sticky_names.hide()
        self.scene.addItem(self._sticky_names)

    def _on_scrolled(self, _value: int) -> None:
        self._place_sticky_names()

    def _place_sticky_names(self) -> None:
        """In Strip, once the full names start to leave the left edge, the short ones stay there over the notes."""
        if self._sticky_names is None:
            return
        visible_left = self.view.mapToScene(QPoint(0, 0)).x()
        is_cut = visible_left > self._names_start
        if is_cut:
            gap = NAME_GAP_STAFF_SPACES * self._current.engraved.pages[self._shown_page].staff_space
            self._sticky_names.setPos(visible_left + self._sticky_names.room + gap, 0.0)
        self._sticky_names.setVisible(is_cut)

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
        is_scrolled_by_hand = self.layout_name != LAYOUT_PAGES and self.has_scroll_bars
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded if is_scrolled_by_hand
                                               else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view.resetTransform()
        self.view.scale(scale, scale)
        if self.layout_name == LAYOUT_STRIP:
            self.view.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        else:
            self.view.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self._place_sticky_names()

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
                center = self.view.mapFromScene(QPointF(x, band.center().y())).x()
                offset = center - PLAYHEAD_FRACTION * self.view.viewport().width()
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

    # --- sync of the score with the recording

    @property
    def is_syncing(self) -> bool:
        return self._is_syncing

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
                logger.warning("Could not build the sync from %s: %s", self.sources.tempo, error)
        if len(anchors) < 2:
            anchors = arm_from_downbeats(self._table.measure_count, read_downbeats(self.sources.markers))
        if len(anchors) < 2:
            self.sync_message.emit(self.tr("There are no detected beats to arm the sync from: click the measures while "
                                           "it plays"))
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
                logger.error("Could not save the sync: %s", error)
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
            PaletteCommand("score_sync:clear", translate("ScoreView", "Clear the sync anchors"), group,
                           self.clear_sync),
        ]
