"""Home screen: grid of works with thumbnail, search, dropping a URL or a video, and the dialog to create a new work."""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import (
    QAbstractListModel,
    QCoreApplication,
    QModelIndex,
    QPoint,
    QRect,
    QRectF,
    QSize,
    Qt,
    QUrl,
    Signal,
)
from PySide6.QtGui import QAction, QDesktopServices, QFont, QKeySequence, QMouseEvent, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QMenu,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from zapada.app.library.import_search import ImportSearchPanel, looks_like_url
from zapada.app.library.import_session import NewWorkRequest
from zapada.app.library.mode_decision_dialog import mode_name
from zapada.app.library.thumbnails import ThumbnailMaker
from zapada.app.shortcuts import SHORTCUTS_BY_ID, tooltip_for
from zapada.app.ui import brand, theme
from zapada.app.ui.display_format import format_clock, format_percent
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import bind_call, bind_text, bind_tooltip, on_language_change
from zapada.app.ui.reset_default import enable_reset_on_right_click, reset_hint
from zapada.app.ui.workers import LatestTask
from zapada.runtime import locations
from zapada.works import library
from zapada.works.media import MediaKind, guess_media_kind, has_media_suffix
from zapada.works.media_listing import ListedEntry
from zapada.works.modes import MODE_BAND, MODE_DETECT, MODE_ORCHESTRA, MODE_PIANO_SOLO

logger = logging.getLogger(__name__)

CARD_WIDTH = 280
CARD_HEIGHT = 228
# The picture box spans the card inside its 1 px border, with the shape of the thumbnails the library writes.
THUMB_HEIGHT = round((CARD_WIDTH - 2) / library.THUMBNAIL_ASPECT_RATIO)
EMPTY_MARK_HEIGHT = 72
KIND_ICONS = {MediaKind.VIDEO: "ph.film-strip", MediaKind.AUDIO: "ph.music-notes", MediaKind.MIDI: "ph.keyboard",
              MediaKind.SCORE: "ph.music-notes-simple"}
ENTRY_ROLE = Qt.ItemDataRole.UserRole
ACTIVITY_BAR_HEIGHT = 3
MENU_BUTTON_SIZE = 28
MENU_BUTTON_MARGIN = 6


def entry_matches(entry: library.WorkEntry, query: str) -> bool:
    """Search by words: each one has to appear in the title, the artist or the sources."""
    haystack = f"{entry.title} {entry.artist} {' '.join(entry.sources)}".lower()
    return all(word in haystack for word in query.lower().split())


def menu_button_rect(item_rect: QRect) -> QRect:
    """The three dots button of a card: top right corner of the thumbnail. The delegate uses it to paint it and the grid
    to know if a click falls on it."""
    card = item_rect.adjusted(theme.SPACE_2, theme.SPACE_2, -theme.SPACE_2, -theme.SPACE_2)
    return QRect(card.right() - MENU_BUTTON_MARGIN - MENU_BUTTON_SIZE + 1, card.top() + MENU_BUTTON_MARGIN,
                 MENU_BUTTON_SIZE, MENU_BUTTON_SIZE)


class LibraryModel(QAbstractListModel):
    """The visible works, preceded by those being imported (`pending`, still without obra.json).

    `activity` keeps, per work with running jobs, the progress quantized to the card width (None if unknown), so a
    card repaints only when its bar changes by a pixel.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.entries: list[library.WorkEntry] = []
        self.pending: list[library.WorkEntry] = []
        self.visible: list[library.WorkEntry] = []
        self._known_roots: set[Path] = set()
        self.activity: dict[Path, int | None] = {}
        self.thumbnails: dict[Path, QPixmap] = {}
        self._scaled: dict[tuple[Path, int, int], QPixmap] = {}

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.visible)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        entry = self.visible[index.row()]
        if role == ENTRY_ROLE:
            return entry
        if role == Qt.ItemDataRole.DisplayRole:
            return entry.title
        if role == Qt.ItemDataRole.ToolTipRole:
            return str(entry.root)
        return None

    def set_entries(self, entries: list[library.WorkEntry]) -> None:
        self.beginResetModel()
        self.entries = entries
        self._update_visible()
        self.endResetModel()

    def set_pending(self, pending: list[library.WorkEntry]) -> None:
        roots = [entry.root for entry in pending]
        if roots == [entry.root for entry in self.pending]:
            return
        self.beginResetModel()
        self.pending = pending
        self._update_visible()
        self.endResetModel()

    def _update_visible(self) -> None:
        self._known_roots = {entry.root for entry in self.entries}
        self.visible = [entry for entry in self.pending if entry.root not in self._known_roots] + self.entries

    def is_pending(self, entry: library.WorkEntry) -> bool:
        return entry.root not in self._known_roots

    def set_activity(self, activity: dict[Path, float | None]) -> None:
        quantized = {root: None if fraction is None else round(max(0.0, min(1.0, fraction)) * CARD_WIDTH)
                     for root, fraction in activity.items()}
        changed = {root for root in quantized.keys() | self.activity.keys()
                   if quantized.get(root, -1) != self.activity.get(root, -1)}
        self.activity = quantized
        self._emit_changed(changed)

    def activity_fraction(self, root: Path) -> tuple[bool, float | None]:
        """(there are running jobs, progress or None if unknown)."""
        if root not in self.activity:
            return False, None
        step = self.activity[root]
        return True, None if step is None else step / CARD_WIDTH

    def set_thumbnail(self, root: Path, pixmap: QPixmap) -> None:
        self.thumbnails[root] = pixmap
        self._scaled = {key: scaled for key, scaled in self._scaled.items() if key[0] != root}
        self._emit_changed({root})

    def _emit_changed(self, roots: set[Path]) -> None:
        if not roots:
            return
        for row, entry in enumerate(self.visible):
            if entry.root in roots:
                self.dataChanged.emit(self.index(row), self.index(row))

    def scaled_thumbnail(self, root: Path, size: QSize) -> QPixmap | None:
        """The thumbnail scaled to cover `size`; it is scaled once per size and not on every repaint."""
        pixmap = self.thumbnails.get(root)
        if pixmap is None or pixmap.isNull():
            return None
        key = (root, size.width(), size.height())
        scaled = self._scaled.get(key)
        if scaled is None:
            scaled = pixmap.scaled(size, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                   Qt.TransformationMode.SmoothTransformation)
            self._scaled[key] = scaled
        return scaled


class WorkCardDelegate(QStyledItemDelegate):
    """Card: thumbnail with the length on top, title and a line with the kind and the sources. With running jobs, a thin
    bar at the bottom of the thumbnail; a work being imported shows "Importing"."""

    def __init__(self, model: LibraryModel, parent=None) -> None:
        super().__init__(parent)
        self.model = model

    def sizeHint(self, _option, _index) -> QSize:
        return QSize(CARD_WIDTH + theme.SPACE_4, CARD_HEIGHT + theme.SPACE_4)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        entry: library.WorkEntry = index.data(ENTRY_ROLE)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = QRectF(option.rect).adjusted(theme.SPACE_2, theme.SPACE_2, -theme.SPACE_2, -theme.SPACE_2)
        is_selected = bool(option.state & QStyle.StateFlag.State_Selected)
        is_hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        painter.setPen(theme.ACCENT if is_selected else (theme.BORDER_STRONG if is_hover else theme.BORDER))
        painter.setBrush(theme.SURFACE_RAISED if is_hover or is_selected else theme.SURFACE)
        painter.drawRoundedRect(card.adjusted(0.5, 0.5, -0.5, -0.5), theme.RADIUS, theme.RADIUS)
        thumb = QRectF(card.left() + 1, card.top() + 1, card.width() - 2, THUMB_HEIGHT)
        clip = QPainterPath()
        clip.addRoundedRect(thumb, theme.RADIUS - 1, theme.RADIUS - 1)
        clip.addRect(QRectF(thumb.left(), thumb.bottom() - theme.RADIUS, thumb.width(), theme.RADIUS))
        painter.setClipPath(clip)
        scaled = self.model.scaled_thumbnail(entry.root, thumb.size().toSize())
        if scaled is not None:
            source = QRect((scaled.width() - int(thumb.width())) // 2, (scaled.height() - int(thumb.height())) // 2,
                           int(thumb.width()), int(thumb.height()))
            painter.drawPixmap(thumb.toRect(), scaled, source)
        else:
            painter.fillRect(thumb, theme.BACKGROUND)
            icon(KIND_ICONS[entry.kind], theme.TEXT_FAINT).paint(painter, thumb.toRect().adjusted(0, 44, 0, -44))
        painter.setClipping(False)
        is_active, fraction = self.model.activity_fraction(entry.root)
        if is_active:
            self._paint_activity(painter, thumb, fraction)
        if entry.duration > 0:
            painter.setFont(theme.tabular_font(theme.FONT_SIZE_SMALL, QFont.Weight.DemiBold))
            text = format_clock(entry.duration)
            width = painter.fontMetrics().horizontalAdvance(text) + theme.SPACE_3
            badge = QRectF(thumb.right() - width - theme.SPACE_2, thumb.bottom() - 22 - theme.SPACE_2, width, 22)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.SCRIM)
            painter.drawRoundedRect(badge, 4, 4)
            painter.setPen(theme.TEXT)
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)
        if is_selected or is_hover:
            self._paint_menu_button(painter, menu_button_rect(option.rect))
        text_left = card.left() + theme.SPACE_3
        text_width = card.width() - 2 * theme.SPACE_3
        title_font = theme.ui_font(theme.FONT_SIZE, QFont.Weight.DemiBold)
        painter.setFont(title_font)
        painter.setPen(theme.TEXT)
        title = painter.fontMetrics().elidedText(entry.title, Qt.TextElideMode.ElideRight, int(text_width))
        painter.drawText(QRectF(text_left, thumb.bottom() + theme.SPACE_2, text_width, 22),
                         int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), title)
        painter.setFont(theme.ui_font(theme.FONT_SIZE_SMALL))
        painter.setPen(theme.TEXT_MUTED)
        detail = painter.fontMetrics().elidedText(self._detail(entry, is_active, fraction), Qt.TextElideMode.ElideRight,
                                                  int(text_width))
        painter.drawText(QRectF(text_left, thumb.bottom() + theme.SPACE_2 + 24, text_width, 20),
                         int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), detail)
        painter.restore()

    def _detail(self, entry: library.WorkEntry, is_active: bool, fraction: float | None) -> str:
        translate = QCoreApplication.translate
        if self.model.is_pending(entry):
            text = translate("LibraryView", "Importing")
            return f"{text}  ·  {format_percent(fraction)}" if fraction is not None else f"{text}..."
        kind = translate("LibraryView", "Quick") if entry.is_quick else translate("LibraryView", "Project")
        if entry.artist:
            kind = f"{entry.artist}  ·  {kind}"
        if is_active:
            status = translate("LibraryView", "working")
            return f"{kind}  ·  {status} {format_percent(fraction)}" if fraction is not None else f"{kind}  ·  {status}..."
        sources = ", ".join(entry.sources) if entry.sources else translate("LibraryView", "not transcribed yet")
        return f"{kind}  ·  {sources}"

    @staticmethod
    def _paint_menu_button(painter: QPainter, rect: QRect) -> None:
        """Translucent dark circle with the three dots, readable over any thumbnail."""
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.SCRIM)
        painter.drawEllipse(QRectF(rect))
        icon("ph.dots-three-vertical", theme.TEXT, theme.TEXT).paint(painter, rect.adjusted(4, 4, -4, -4))

    @staticmethod
    def _paint_activity(painter: QPainter, thumb: QRectF, fraction: float | None) -> None:
        """Track at the bottom of the thumbnail; without a known total it stays whole and faint (it is not animated: the
        whole grid would repaint every frame)."""
        track = QRectF(thumb.left(), thumb.bottom() - ACTIVITY_BAR_HEIGHT, thumb.width(), ACTIVITY_BAR_HEIGHT)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.SCRIM_SOFT)
        painter.drawRect(track)
        if fraction is None:
            painter.setBrush(theme.with_alpha(theme.ACCENT, 110))
            painter.drawRect(track)
        elif fraction > 0:
            painter.setBrush(theme.ACCENT)
            painter.drawRect(QRectF(track.left(), track.top(), track.width() * fraction, track.height()))


class WorkGrid(QListView):
    """The grid of cards: a click on the three dots button of a card asks for its menu."""

    menu_button_clicked = Signal(QModelIndex)

    def _button_index(self, position: QPoint) -> QModelIndex:
        index = self.indexAt(position)
        if index.isValid() and menu_button_rect(self.visualRect(index)).contains(position):
            return index
        return QModelIndex()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        index = self._button_index(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and index.isValid():
            self.setCurrentIndex(index)
            self.menu_button_clicked.emit(index)
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        """A double click on the button does not open the work: it counts as one more click on the button."""
        if self._button_index(event.position().toPoint()).isValid():
            self.mousePressEvent(event)
            return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        is_over_button = self._button_index(event.position().toPoint()).isValid()
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor if is_over_button else Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(event)


class LibraryView(QWidget):
    open_requested = Signal(object)
    new_from_url_requested = Signal()
    open_local_requested = Signal()
    import_package_requested = Signal()
    url_dropped = Signal(str)
    file_dropped = Signal(str)
    pipeline_requested = Signal(object)
    import_requested = Signal(object)
    delete_requested = Signal(object)
    edit_requested = Signal(object)
    recreate_requested = Signal(object)
    export_score_requested = Signal(object, str)
    message_posted = Signal(str, str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.entries: list[library.WorkEntry] = []
        self.has_scanned = False
        self.model = LibraryModel(self)
        self.thumbnails = ThumbnailMaker(self.model, self)
        self.destroyed.connect(self.thumbnails.stop)
        self.scan_task = LatestTask("buscar las obras", self)
        self.scan_task.finished.connect(self._on_works_found)
        self.scan_task.failed.connect(self._on_scan_failed)
        title = QLabel()
        bind_text(title, lambda: self.tr("Library"))
        title.setObjectName("Title")
        self.count_label = QLabel()
        self.count_label.setObjectName("Muted")
        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("Search")
        bind_call(self.search_edit, lambda: self.search_edit.setPlaceholderText(self.tr("Search works")))
        self.search_edit.addAction(icon("ph.magnifying-glass"), QLineEdit.ActionPosition.LeadingPosition)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMaximumWidth(320)
        new_button = QPushButton(icon("ph.plus", theme.ON_ACCENT, theme.ON_ACCENT), "")
        bind_text(new_button, lambda: self.tr("New work"))
        new_button.setProperty("variant", "primary")
        bind_tooltip(new_button, lambda: tooltip_for(SHORTCUTS_BY_ID["new_from_url"]))
        local_button = QPushButton(icon("ph.folder-open"), "")
        bind_text(local_button, lambda: self.tr("Open local file"))
        bind_tooltip(local_button, lambda: tooltip_for(SHORTCUTS_BY_ID["open_local"]))
        package_button = QPushButton(icon("ph.package"), "")
        bind_text(package_button, lambda: self.tr("Import package"))
        bind_tooltip(package_button, lambda: self.tr("Opens a .zapada work package exported from Zapada Studio"))
        package_button.setObjectName("ImportPackageButton")
        self.package_button = package_button
        top = QHBoxLayout()
        top.setSpacing(theme.SPACE_3)
        top.addWidget(title)
        top.addWidget(self.count_label, 0, Qt.AlignmentFlag.AlignBottom)
        top.addStretch(1)
        top.addWidget(self.search_edit)
        top.addWidget(package_button)
        top.addWidget(local_button)
        top.addWidget(new_button)
        self.grid = WorkGrid()
        self.grid.setObjectName("LibraryGrid")
        self.grid.setModel(self.model)
        self.grid.setItemDelegate(WorkCardDelegate(self.model, self))
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setUniformItemSizes(True)
        self.grid.setSpacing(0)
        self.grid.setMouseTracking(True)
        self.grid.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.grid.setSelectionMode(QListView.SelectionMode.SingleSelection)
        self.empty_title = QLabel()
        self.empty_title.setObjectName("PanelTitle")
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_hint = QLabel()
        self.empty_hint.setObjectName("Muted")
        self.empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_hint.setWordWrap(True)
        self.empty_new_button = QPushButton(icon("ph.plus", theme.ON_ACCENT, theme.ON_ACCENT), "")
        bind_text(self.empty_new_button, lambda: self.tr("New work"))
        self.empty_new_button.setProperty("variant", "primary")
        bind_tooltip(self.empty_new_button, lambda: tooltip_for(SHORTCUTS_BY_ID["new_from_url"]))
        self.empty_local_button = QPushButton(icon("ph.folder-open"), "")
        bind_text(self.empty_local_button, lambda: self.tr("Open local file"))
        bind_tooltip(self.empty_local_button, lambda: tooltip_for(SHORTCUTS_BY_ID["open_local"]))
        self.empty_buttons = QWidget()
        empty_buttons_layout = QHBoxLayout(self.empty_buttons)
        empty_buttons_layout.setContentsMargins(0, 0, 0, 0)
        empty_buttons_layout.setSpacing(theme.SPACE_3)
        empty_buttons_layout.addStretch(1)
        empty_buttons_layout.addWidget(self.empty_new_button)
        empty_buttons_layout.addWidget(self.empty_local_button)
        empty_buttons_layout.addStretch(1)
        empty_icon = QLabel()
        empty_icon.setPixmap(brand.mark_pixmap(EMPTY_MARK_HEIGHT, brand.screen_pixel_ratio()))
        empty_icon.setAccessibleName("Zapada Studio")
        empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty = QWidget()
        empty_layout = QVBoxLayout(empty)
        empty_layout.addStretch(1)
        for widget in (empty_icon, self.empty_title, self.empty_hint, self.empty_buttons):
            empty_layout.addWidget(widget)
        empty_layout.addStretch(2)
        self.body = QStackedWidget()
        self.body.addWidget(self.grid)
        self.body.addWidget(empty)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_6, theme.SPACE_5, theme.SPACE_6, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_4)
        layout.addLayout(top)
        layout.addWidget(self.body, 1)
        new_button.clicked.connect(self.new_from_url_requested)
        local_button.clicked.connect(self.open_local_requested)
        self.empty_new_button.clicked.connect(self.new_from_url_requested)
        self.empty_local_button.clicked.connect(self.open_local_requested)
        package_button.clicked.connect(self.import_package_requested)
        self.search_edit.textChanged.connect(lambda _text: self._apply_filter())
        self.grid.activated.connect(self._open_index)  # a double click and Enter emit activated: a single open
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._show_card_menu)
        self.grid.menu_button_clicked.connect(self._show_card_menu_below_button)
        on_language_change(self, self._retranslate)

    def _retranslate(self) -> None:
        """The card texts are painted by the delegate: repainting is enough; the counter and the empty library notice
        are rebuilt with the filter."""
        self.grid.viewport().update()
        if self.has_scanned:
            self._apply_filter()
        elif not self.entries and self.count_label.text():
            self.count_label.setText(self.tr("Loading works..."))

    def set_activity(self, activity: dict[Path, float | None], importing: dict[Path, str]) -> None:
        """activity: progress per work with running jobs; importing: works being downloaded, with their title, that are
        not in the library yet."""
        pending = [library.WorkEntry(root, title, library.is_quick_work(root), 0.0, "")
                   for root, title in importing.items()]
        self.model.set_pending(pending)
        self.model.set_activity(activity)
        if self.model.rowCount():
            self.body.setCurrentIndex(0)
        elif self.has_scanned:
            self._apply_filter()

    def refresh(self) -> None:
        """Looks for the works in a worker thread; the previous grid stays visible until the result arrives."""
        if not self.entries:
            self.count_label.setText(self.tr("Loading works..."))
        self.scan_task.start(library.find_works)

    def _on_works_found(self, entries: list[library.WorkEntry]) -> None:
        self.entries = entries
        self.has_scanned = True
        self._apply_filter()
        self.thumbnails.request(self.entries)

    def _on_scan_failed(self, message: str) -> None:
        self.count_label.setText("")
        self.message_posted.emit(self.tr("Could not read the library: {error}").format(error=message), "error")

    def _apply_filter(self) -> None:
        query = self.search_edit.text().strip()
        visible = [entry for entry in self.entries if entry_matches(entry, query)] if query else list(self.entries)
        self.model.set_entries(visible)
        count = len(self.entries)
        if count == 1:
            self.count_label.setText(self.tr("1 work"))
        else:
            self.count_label.setText(self.tr("{count} works").format(count=count) if count else "")
        self.empty_buttons.setVisible(not self.entries)
        if not self.entries:
            self.empty_title.setText(self.tr("No works yet"))
            self.empty_hint.setText(self.tr("Create one from a link or a search, or open a local file. "
                                            "You can also drop a link, a video, an audio, a MIDI or a score here."))
        elif not visible:
            self.empty_title.setText(self.tr("Nothing matches \"{query}\"").format(query=query))
            self.empty_hint.setText(self.tr("Try another word from the title or a source name."))
        self.body.setCurrentIndex(0 if self.model.rowCount() else 1)
        if visible:
            self.grid.setCurrentIndex(self.model.index(0))

    def _open_index(self, index: QModelIndex) -> None:
        if not index.isValid():
            return
        entry = index.data(ENTRY_ROLE)
        if self.model.is_pending(entry):
            self.import_requested.emit(entry.root)
            return
        self.open_requested.emit(entry.root)

    def _show_card_menu(self, position: QPoint) -> None:
        index = self.grid.indexAt(position)
        if index.isValid():
            self.exec_card_menu(self.build_card_menu(index), self.grid.viewport().mapToGlobal(position))

    def _show_card_menu_below_button(self, index: QModelIndex) -> None:
        corner = menu_button_rect(self.grid.visualRect(index)).bottomLeft()
        self.exec_card_menu(self.build_card_menu(index), self.grid.viewport().mapToGlobal(corner))

    @staticmethod
    def exec_card_menu(menu: QMenu, position: QPoint) -> None:
        menu.exec(position)

    def build_card_menu(self, index: QModelIndex) -> QMenu:
        """The menu of a card (right click or three dots button). What does not apply stays disabled with a tooltip that
        says why."""
        entry: library.WorkEntry = index.data(ENTRY_ROLE)
        is_pending = self.model.is_pending(entry)
        is_busy = self.model.activity_fraction(entry.root)[0]
        importing_reason = self.tr("This work is still importing.")
        busy_reason = self.tr("A job is running on this work. Wait for it to finish or cancel it first.")
        menu = QMenu(self)
        menu.setToolTipsVisible(True)

        def add(icon_name: str, text: str, callback, reason: str = "", color=None) -> QAction:
            action = menu.addAction(icon(icon_name, color, color), text, callback)
            if reason:
                action.setEnabled(False)
                action.setToolTip(reason)
            return action

        add("ph.play", self.tr("Open"), lambda: self._open_index(index), importing_reason if is_pending else "")
        if is_pending:
            add("ph.arrow-line-down", self.tr("Show import progress"), lambda: self.import_requested.emit(entry.root))
        add("ph.queue", self.tr("Show steps"), lambda: self.pipeline_requested.emit(entry.root))
        locked_reason = importing_reason if is_pending else (busy_reason if is_busy else "")
        add("ph.pencil-simple", self.tr("Edit..."), lambda: self.edit_requested.emit(entry.root), locked_reason)
        add("ph.arrows-clockwise", self.tr("Recreate..."), lambda: self.recreate_requested.emit(entry.root),
            locked_reason)
        menu.addSeparator()
        add("ph.folder-open", self.tr("Show in folder"), lambda: self.show_in_folder(entry.root),
            importing_reason if is_pending else "")
        export_menu = menu.addMenu(icon("ph.export"), self.tr("Export score..."))
        export_menu.setToolTipsVisible(True)
        export_menu.menuAction().setObjectName("ExportScoreMenu")
        for extension, name in (("pdf", "PDF"), ("musicxml", "MusicXML"), ("mid", "MIDI")):
            export_menu.addAction(name, lambda value=extension: self.export_score_requested.emit(entry.root, value))
        if is_pending:
            export_menu.setEnabled(False)
            export_menu.menuAction().setToolTip(importing_reason)
        if entry.has_web_source:
            add("ph.link", self.tr("Copy source link"), lambda: QApplication.clipboard().setText(entry.source_url))
        menu.addSeparator()
        add("ph.trash", self.tr("Delete..."), lambda: self._request_delete(index), color=theme.DANGER)
        return menu

    @staticmethod
    def show_in_folder(root: Path) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(root)))

    def _request_delete(self, index: QModelIndex) -> None:
        if not index.isValid():
            return
        entry = index.data(ENTRY_ROLE)
        if self.model.is_pending(entry):
            self.message_posted.emit(self.tr("\"{title}\" is still importing.").format(title=entry.title), "info")
            return
        self.delete_requested.emit(entry.root)

    def setFocus(self) -> None:
        self.grid.setFocus()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.grid.currentIndex().isValid():
            self._open_index(self.grid.currentIndex())
            return
        if event.key() == Qt.Key.Key_Delete and self.grid.currentIndex().isValid():
            self._request_delete(self.grid.currentIndex())
            return
        if event.matches(QKeySequence.StandardKey.Find):
            self.search_edit.setFocus()
            return
        super().keyPressEvent(event)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        """A local video, audio, MIDI or score file opens the file dialog; a link, the URL one."""
        mime = event.mimeData()
        urls = mime.urls() if mime.hasUrls() else []
        if urls and urls[0].isLocalFile():
            path = urls[0].toLocalFile()
            if has_media_suffix(path):
                self.file_dropped.emit(path)
                event.acceptProposedAction()
            return
        text = urls[0].toString() if urls else mime.text().strip()
        if text.startswith(("http://", "https://", "spotify:")):
            self.url_dropped.emit(text)
            event.acceptProposedAction()


def confirm_work_deletion(title: str, parent: QWidget | None = None) -> bool:
    """Asks for confirmation to send the work to the system trash; returns True if approved."""
    box = QMessageBox(QMessageBox.Icon.Warning, QCoreApplication.translate("LibraryView", "Delete work"),
                      QCoreApplication.translate("LibraryView", "Move \"{title}\" to the trash?").format(title=title),
                      QMessageBox.StandardButton.NoButton, parent)
    box.setInformativeText(QCoreApplication.translate(
        "LibraryView", "Its media, notes, markers and analysis go to the system trash, so you can recover them "
                       "from there."))
    delete_button = box.addButton(QCoreApplication.translate("LibraryView", "Move to trash"),
                                  QMessageBox.ButtonRole.DestructiveRole)
    delete_button.setProperty("variant", "danger-solid")
    cancel_button = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(cancel_button)
    box.setEscapeButton(cancel_button)
    box.exec()
    return box.clickedButton() is delete_button


class NewWorkDialog(QDialog):
    """Asks for the source (URL or file), an optional name, where to save the work (quick or project), what to process
    (with or without video, with or without the lyrics) and what is in the recording."""

    def __init__(self, source: str = "", is_url: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.is_url = is_url
        self.setWindowTitle(self.tr("New work") if is_url else self.tr("Open local file"))
        self.source_edit = QLineEdit(source)
        if not is_url:
            self.source_edit.setPlaceholderText("/path/to/file.mp4")
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText(self.tr("Empty: the title of the source is used"))
        self.quick_radio = QRadioButton(self.tr("Quick, without a project ({folder})").format(folder=locations.quick_dir()))
        self.project_radio = QRadioButton(self.tr("Create a project in {folder}").format(folder=locations.projects_dir()))
        self.quick_radio.setChecked(True)
        for radio in (self.quick_radio, self.project_radio):
            enable_reset_on_right_click(radio, lambda: self.quick_radio.setChecked(True),
                                        lambda: self.quick_radio.text())
        self.video_radio = QRadioButton(self.tr("Video and audio"))
        self.audio_only_radio = QRadioButton(self.tr("Audio only"))
        self.audio_only_hint = self.tr(
            "The video is not downloaded and no preview of it is made: the work is audio only.")
        self.video_radio.setChecked(True)
        for radio in (self.video_radio, self.audio_only_radio):
            enable_reset_on_right_click(radio, lambda: self.video_radio.setChecked(True),
                                        lambda: self.video_radio.text())
        self.lyrics_check = QCheckBox(self.tr("Transcribe the lyrics"))
        self.lyrics_check.setChecked(True)
        enable_reset_on_right_click(self.lyrics_check, lambda: self.lyrics_check.setChecked(True),
                                    lambda: self.tr("checked"))
        self.mode_radios = {
            MODE_DETECT: QRadioButton(self.tr("Detect it for me")),
            **{mode: QRadioButton(mode_name(mode)) for mode in (MODE_PIANO_SOLO, MODE_BAND, MODE_ORCHESTRA)},
        }
        self.mode_radios[MODE_DETECT].setChecked(True)
        self.mode_radios[MODE_BAND].setToolTip(self.tr(
            "The instruments are separated first and only the piano is transcribed"))
        self.mode_radios[MODE_ORCHESTRA].setToolTip(self.tr(
            "Experimental: the whole audio is transcribed as it is, with no separation"))
        self.mode_hint = QLabel(self.tr(
            "You can change the mode later: \"Separate instruments\" in the Work panel turns a work into a band."))
        self.mode_hint.setWordWrap(True)
        self.mode_hint.setObjectName("Caption")
        form = QFormLayout()
        form.setSpacing(theme.SPACE_3)
        if not is_url:
            form.addRow(self.tr("File"), self.source_edit)
        form.addRow(self.tr("Name"), self.name_edit)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setProperty("variant", "primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_3)
        self.search_panel: ImportSearchPanel | None = None
        if is_url:
            self.search_panel = ImportSearchPanel(lambda: self.source_edit.text(), self.source_edit)
            self.search_panel.selection_changed.connect(self._update_options)
            layout.addWidget(self.search_panel)
        layout.addLayout(form)
        if not is_url:
            hint = QLabel(self.tr("MusicXML and MuseScore files are exact; PDFs and images are read optically and "
                                  "may have mistakes."))
            hint.setWordWrap(True)
            hint.setObjectName("Caption")
            layout.addWidget(hint)
        layout.addWidget(self._group(self.tr("Where to save it"), self.quick_radio, self.project_radio))
        layout.addWidget(self._group(self.tr("What to process"), self.video_radio, self.audio_only_radio,
                                     self.lyrics_check))
        layout.addWidget(self._group(self.tr("What is in the recording"), *self.mode_radios.values()))
        layout.addWidget(self.mode_hint)
        layout.addWidget(buttons)
        self.setMinimumWidth(640)
        self.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.source_edit.setFocus()
        self.source_edit.textChanged.connect(self._update_options)
        for radio in self.mode_radios.values():
            radio.toggled.connect(self._update_options)
        self._update_options()

    @staticmethod
    def _group(title: str, *widgets: QWidget) -> QGroupBox:
        box = QGroupBox(title)
        box_layout = QVBoxLayout(box)
        for widget in widgets:
            box_layout.addWidget(widget)
        return box

    def _update_options(self) -> None:
        """What does not apply to the source or the mode stays disabled, with a tooltip that says why."""
        self._update_ok_button()
        has_video = self.source_kind() == MediaKind.VIDEO or bool(self.checked_entries())
        no_video_reason = "" if has_video else self.tr("This source has no video, so there is nothing to choose.")
        for radio, explanation in ((self.video_radio, ""), (self.audio_only_radio, self.audio_only_hint)):
            radio.setEnabled(has_video)
            radio.setToolTip(self._with_reset_hint(no_video_reason or explanation, self.video_radio.text()))
        has_voice = self.source_kind() not in (MediaKind.MIDI, MediaKind.SCORE) and self.mode() not in (
            MODE_PIANO_SOLO, MODE_ORCHESTRA)
        self.lyrics_check.setEnabled(has_voice)
        if has_voice:
            lyrics_reason = ""
        elif self.source_kind() in (MediaKind.MIDI, MediaKind.SCORE):
            lyrics_reason = self.tr("A MIDI file or a score has no recording to take the lyrics from.")
        else:
            lyrics_reason = self.tr("This mode does not separate the voice, so there are no lyrics to transcribe. "
                                    "Choose \"Band\" or \"Detect it for me\" to have them.")
        self.lyrics_check.setToolTip(self._with_reset_hint(lyrics_reason, self.tr("checked")))

    def _update_ok_button(self) -> None:
        """In the URL dialog, Accept needs an address or checked results: a plain text is only searched."""
        if not self.is_url:
            return
        is_ready = looks_like_url(self.source_edit.text()) or bool(self.checked_entries())
        self.ok_button.setEnabled(is_ready)
        self.ok_button.setToolTip("" if is_ready else self.tr(
            "Paste a URL, or search and tick the results you want."))

    @staticmethod
    def _with_reset_hint(reason: str, default_text: str) -> str:
        hint = reset_hint(default_text)
        return f"{reason}\n{hint}" if reason else hint

    def source_kind(self) -> MediaKind:
        return guess_media_kind(self.source_edit.text(), self.is_url)

    def mode(self) -> str:
        return next(mode for mode, radio in self.mode_radios.items() if radio.isChecked())

    def checked_entries(self) -> list[ListedEntry]:
        return self.search_panel.checked_entries() if self.search_panel is not None else []

    def requests(self) -> list[NewWorkRequest]:
        """One work per checked result or song; without checks, the one of the typed URL or file. With only one checked,
        the typed name applies to it."""
        entries = self.checked_entries()
        if not entries:
            return [self.request()]
        is_video_wanted = not self.audio_only_radio.isChecked()
        name = self.name_edit.text().strip() if len(entries) == 1 else ""
        return [NewWorkRequest(entry.url, name or entry.title, self.quick_radio.isChecked(),
                               kind=MediaKind.VIDEO if is_video_wanted else MediaKind.AUDIO, mode=self.mode(),
                               is_video_wanted=is_video_wanted, is_lyrics_wanted=self.lyrics_check.isChecked())
                for entry in entries]

    def request(self) -> NewWorkRequest:
        """A source with video imported as audio only becomes of audio kind; the video choice only counts if the source
        has it."""
        kind = self.source_kind()
        is_video_wanted = not (kind == MediaKind.VIDEO and self.audio_only_radio.isChecked())
        return NewWorkRequest(self.source_edit.text().strip(), self.name_edit.text().strip(),
                              self.quick_radio.isChecked(), kind=kind if is_video_wanted else MediaKind.AUDIO,
                              mode=self.mode(), is_video_wanted=is_video_wanted,
                              is_lyrics_wanted=self.lyrics_check.isChecked())


class EditWorkDialog(QDialog):
    """Changes the title of a work."""

    def __init__(self, title: str, artist: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Edit work"))
        self.title_edit = QLineEdit(title)
        self.artist_edit = QLineEdit(artist)
        self.artist_edit.setPlaceholderText(self.tr("Unknown"))
        form = QFormLayout()
        form.setSpacing(theme.SPACE_3)
        form.addRow(self.tr("Title"), self.title_edit)
        form.addRow(self.tr("Artist"), self.artist_edit)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_button.setProperty("variant", "primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_3)
        layout.addLayout(form)
        layout.addWidget(buttons)
        self.setMinimumWidth(480)
        self.title_edit.textChanged.connect(self._update_ok)
        self._update_ok()

    def _update_ok(self) -> None:
        self.ok_button.setEnabled(bool(self.title_edit.text().strip()))

    def title(self) -> str:
        return self.title_edit.text().strip()

    def artist(self) -> str:
        return self.artist_edit.text().strip()


def confirm_work_recreation(title: str, parent: QWidget | None = None) -> bool:
    """Asks for confirmation to import the work again from its source and run the whole pipeline."""
    box = QMessageBox(QMessageBox.Icon.Question, QCoreApplication.translate("LibraryView", "Recreate work"),
                      QCoreApplication.translate("LibraryView", "Recreate \"{title}\" from its source?").format(
                          title=title), QMessageBox.StandardButton.NoButton, parent)
    box.setInformativeText(QCoreApplication.translate(
        "LibraryView", "The source is imported again and every step runs again. A copy of the previous results "
                       "goes to Transcripcion/backups first."))
    recreate_button = box.addButton(QCoreApplication.translate("LibraryView", "Recreate"),
                                    QMessageBox.ButtonRole.AcceptRole)
    recreate_button.setProperty("variant", "primary")
    cancel_button = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(cancel_button)
    box.setEscapeButton(cancel_button)
    box.exec()
    return box.clickedButton() is recreate_button
