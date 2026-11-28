"""Pantalla de inicio: grilla de obras con miniatura, búsqueda, arrastrar una URL o un video, y los diálogos para
crear una obra nueva y lanzar el pipeline."""
from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import (
    QAbstractListModel, QCoreApplication, QModelIndex, QPoint, QProcess, QRect, QRectF, QSize, Qt, Signal,
)
from PySide6.QtGui import QColor, QFont, QImage, QKeySequence, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListView, QMenu, QMessageBox, QPushButton,
    QRadioButton, QStackedWidget, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QVBoxLayout, QWidget,
)

from piano_lab import library
from piano_lab.app import theme
from piano_lab.app.icons import icon
from piano_lab.app.live_text import bind_call, bind_text, bind_tooltip, on_language_change
from piano_lab.app.shortcuts import SHORTCUTS_BY_ID, tooltip_for
from piano_lab.app.workers import KeyedTasks, LatestTask

logger = logging.getLogger(__name__)

CARD_WIDTH = 280
CARD_HEIGHT = 228
THUMB_HEIGHT = 158
VIDEO_SUFFIXES = (".mp4", ".mkv", ".webm", ".mov", ".avi")
ENTRY_ROLE = Qt.ItemDataRole.UserRole
ACTIVITY_BAR_HEIGHT = 3


def format_duration(seconds: float) -> str:
    minutes, rest = divmod(int(round(seconds)), 60)
    return f"{minutes}:{rest:02d}"


def entry_matches(entry: library.WorkEntry, query: str) -> bool:
    """Búsqueda por palabras: cada una tiene que aparecer en el título o en las fuentes."""
    haystack = f"{entry.title} {' '.join(entry.sources)}".lower()
    return all(word in haystack for word in query.lower().split())


@dataclass(frozen=True)
class NewWorkRequest:
    source: str
    name: str
    is_quick: bool


def read_thumbnail(path: Path) -> QImage:
    """Decodifica una miniatura en un hilo de trabajo; el QPixmap se arma después en el hilo de la interfaz."""
    image = QImage(str(path))
    if image.isNull():
        raise ValueError(f"No se pudo leer la miniatura {path}")
    return image


class LibraryModel(QAbstractListModel):
    """Las obras visibles, antecedidas por las que se están importando (`pending`, todavía sin obra.json).

    `activity` guarda, por obra con trabajos en marcha, el avance cuantizado al ancho de la tarjeta (None si no
    se sabe), así una tarjeta se repinta solo cuando su barra cambia de píxel.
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
        """(hay trabajos en marcha, avance o None si no se sabe)."""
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
        """La miniatura escalada para cubrir `size`; se escala una vez por tamaño y no en cada repintado."""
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
    """Tarjeta: miniatura con la duración encima, título y una línea con el tipo y las fuentes. Con trabajos en
    marcha, una barra fina al pie de la miniatura; una obra que se está importando muestra "Importing"."""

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
            icon("ph.film-strip", theme.TEXT_FAINT).paint(painter, thumb.toRect().adjusted(0, 44, 0, -44))
        painter.setClipping(False)
        is_active, fraction = self.model.activity_fraction(entry.root)
        if is_active:
            self._paint_activity(painter, thumb, fraction)
        if entry.duration > 0:
            painter.setFont(theme.tabular_font(theme.FONT_SIZE_SMALL, QFont.Weight.DemiBold))
            text = format_duration(entry.duration)
            width = painter.fontMetrics().horizontalAdvance(text) + theme.SPACE_3
            badge = QRectF(thumb.right() - width - theme.SPACE_2, thumb.bottom() - 22 - theme.SPACE_2, width, 22)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 170))
            painter.drawRoundedRect(badge, 4, 4)
            painter.setPen(theme.TEXT)
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)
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
            return f"{text}  ·  {fraction:.0%}" if fraction is not None else f"{text}..."
        kind = translate("LibraryView", "Quick") if entry.is_quick else translate("LibraryView", "Project")
        if is_active:
            status = translate("LibraryView", "working")
            return f"{kind}  ·  {status} {fraction:.0%}" if fraction is not None else f"{kind}  ·  {status}..."
        sources = ", ".join(entry.sources) if entry.sources else translate("LibraryView", "not transcribed yet")
        return f"{kind}  ·  {sources}"

    @staticmethod
    def _paint_activity(painter: QPainter, thumb: QRectF, fraction: float | None) -> None:
        """Pista al pie de la miniatura; sin total conocido queda entera y tenue (no se anima: la grilla
        entera se repintaría en cada cuadro)."""
        track = QRectF(thumb.left(), thumb.bottom() - ACTIVITY_BAR_HEIGHT, thumb.width(), ACTIVITY_BAR_HEIGHT)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 150))
        painter.drawRect(track)
        if fraction is None:
            painter.setBrush(theme.with_alpha(theme.ACCENT, 110))
            painter.drawRect(track)
        elif fraction > 0:
            painter.setBrush(theme.ACCENT)
            painter.drawRect(QRectF(track.left(), track.top(), track.width() * fraction, track.height()))


class ThumbnailMaker:
    """Genera miniaturas con ffmpeg de a una, en segundo plano, y las cachea en analysis/thumb.jpg. Las que ya
    existen se decodifican en hilos de trabajo."""

    def __init__(self, model: LibraryModel, parent) -> None:
        self.model = model
        self.parent = parent
        self.ffmpeg = shutil.which("ffmpeg")
        self.pending: list[library.WorkEntry] = []
        self.process: QProcess | None = None
        self.current: library.WorkEntry | None = None
        self.readers = KeyedTasks("leer una miniatura", parent)
        self.readers.finished.connect(self._on_thumbnail_read)
        self.readers.failed.connect(self._on_thumbnail_failed)

    def request(self, entries: list[library.WorkEntry]) -> None:
        self.pending = []
        for entry in entries:
            target = library.thumbnail_file(entry.paths)
            if target.is_file():
                self.readers.submit(entry.root, read_thumbnail, target)
            elif entry.video is not None and self.ffmpeg:
                self.pending.append(entry)
        self._start_next()

    def _on_thumbnail_read(self, root: Path, image: QImage) -> None:
        self.model.set_thumbnail(root, QPixmap.fromImage(image))

    def _on_thumbnail_failed(self, root: Path, message: str) -> None:
        logger.error("Sin miniatura para %s: %s", root, message)

    def stop(self) -> None:
        """Corta el ffmpeg en curso sin tocar la caché (el parcial se descarta en la próxima corrida)."""
        self.pending = []
        self.readers.cancel_all()
        if self.process is not None:
            self.process.finished.disconnect(self._on_finished)
            self.process.errorOccurred.disconnect(self._on_error)
            self.process.kill()
            self.process.waitForFinished(1000)
            self.process = None

    def _on_error(self, error: QProcess.ProcessError) -> None:
        logger.error("ffmpeg de miniatura falló: %s", error)

    def _start_next(self) -> None:
        if self.process is not None or not self.pending:
            return
        self.current = self.pending.pop(0)
        target = library.thumbnail_file(self.current.paths)
        target.parent.mkdir(parents=True, exist_ok=True)
        command = library.build_thumbnail_command(self.ffmpeg, self.current.video, target,
                                                  library.thumbnail_seconds(self.current.duration))
        self.process = QProcess(self.parent)
        self.process.finished.connect(self._on_finished)
        self.process.errorOccurred.connect(self._on_error)
        self.process.start(command[0], command[1:])

    def _on_finished(self, exit_code: int, _status) -> None:
        entry, process = self.current, self.process
        self.process, self.current = None, None
        target = library.thumbnail_file(entry.paths)
        partial = library.partial_thumbnail(target)
        if exit_code == 0 and partial.is_file():
            partial.replace(target)
            self.readers.submit(entry.root, read_thumbnail, target)
        else:
            message = bytes(process.readAllStandardError()).decode(errors="replace").strip()
            logger.error("No se pudo generar la miniatura de %s: %s", entry.root, message)
            partial.unlink(missing_ok=True)
        process.deleteLater()
        self._start_next()


class LibraryView(QWidget):
    open_requested = Signal(object)
    new_from_url_requested = Signal()
    open_local_requested = Signal()
    url_dropped = Signal(str)
    file_dropped = Signal(str)
    pipeline_requested = Signal(object)
    delete_requested = Signal(object)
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
        new_button = QPushButton(icon("ph.link", theme.ON_ACCENT, theme.ON_ACCENT), "")
        bind_text(new_button, lambda: self.tr("New from URL"))
        new_button.setProperty("variant", "primary")
        bind_tooltip(new_button, lambda: tooltip_for(SHORTCUTS_BY_ID["new_from_url"]))
        local_button = QPushButton(icon("ph.folder-open"), "")
        bind_text(local_button, lambda: self.tr("Open local video"))
        bind_tooltip(local_button, lambda: tooltip_for(SHORTCUTS_BY_ID["open_local"]))
        top = QHBoxLayout()
        top.setSpacing(theme.SPACE_3)
        top.addWidget(title)
        top.addWidget(self.count_label, 0, Qt.AlignmentFlag.AlignBottom)
        top.addStretch(1)
        top.addWidget(self.search_edit)
        top.addWidget(local_button)
        top.addWidget(new_button)
        self.grid = QListView()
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
        empty_icon = QLabel()
        empty_icon.setPixmap(icon("ph.music-notes", theme.TEXT_FAINT).pixmap(56, 56))
        empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty = QWidget()
        empty_layout = QVBoxLayout(empty)
        empty_layout.addStretch(1)
        for widget in (empty_icon, self.empty_title, self.empty_hint):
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
        self.search_edit.textChanged.connect(lambda _text: self._apply_filter())
        self.grid.activated.connect(self._open_index)
        self.grid.doubleClicked.connect(self._open_index)
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._show_card_menu)
        on_language_change(self, self._retranslate)

    def _retranslate(self) -> None:
        """Los textos de las tarjetas se pintan con el delegado: basta con repintar; el contador y el aviso de
        biblioteca vacía se rearman con el filtro."""
        self.grid.viewport().update()
        if self.has_scanned:
            self._apply_filter()
        elif not self.entries and self.count_label.text():
            self.count_label.setText(self.tr("Loading works..."))

    def set_activity(self, activity: dict[Path, float | None], importing: dict[Path, str]) -> None:
        """activity: avance por obra con trabajos en marcha; importing: obras que se están bajando, con su
        título, que todavía no están en la biblioteca."""
        pending = [library.WorkEntry(root, title, root.parent == library.QUICK_ROOT, 0.0, "")
                   for root, title in importing.items()]
        self.model.set_pending(pending)
        self.model.set_activity(activity)
        if self.model.rowCount():
            self.body.setCurrentIndex(0)
        elif self.has_scanned:
            self._apply_filter()

    def refresh(self) -> None:
        """Busca las obras en un hilo de trabajo; la grilla anterior queda visible hasta que llega el resultado."""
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
        if not self.entries:
            self.empty_title.setText(self.tr("No works yet"))
            self.empty_hint.setText(self.tr("Create one from a URL or open a local video. "
                                            "You can also drop a link or a video file here."))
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
            self.message_posted.emit(self.tr("\"{title}\" is still importing.").format(title=entry.title), "info")
            return
        self.open_requested.emit(entry.root)

    def _show_card_menu(self, position: QPoint) -> None:
        index = self.grid.indexAt(position)
        if not index.isValid():
            return
        entry = index.data(ENTRY_ROLE)
        menu = QMenu(self)
        open_action = menu.addAction(icon("ph.play"), self.tr("Open"), lambda: self._open_index(index))
        open_action.setEnabled(not self.model.is_pending(entry))
        menu.addAction(icon("ph.queue"), self.tr("Show pipeline status"),
                       lambda: self.pipeline_requested.emit(entry.root))
        menu.addSeparator()
        menu.addAction(icon("ph.trash"), self.tr("Delete work..."), lambda: self._request_delete(index))
        menu.exec(self.grid.viewport().mapToGlobal(position))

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
        """Un video local abre el diálogo de archivo; un enlace web, el de URL."""
        mime = event.mimeData()
        urls = mime.urls() if mime.hasUrls() else []
        if urls and urls[0].isLocalFile():
            path = urls[0].toLocalFile()
            if Path(path).suffix.lower() in VIDEO_SUFFIXES:
                self.file_dropped.emit(path)
                event.acceptProposedAction()
            return
        text = urls[0].toString() if urls else mime.text().strip()
        if text.startswith(("http://", "https://")):
            self.url_dropped.emit(text)
            event.acceptProposedAction()


def confirm_work_deletion(title: str, parent: QWidget | None = None) -> bool:
    """Pide confirmación para mandar la obra a la papelera del sistema; devuelve True si se aprobó."""
    box = QMessageBox(QMessageBox.Icon.Warning, QCoreApplication.translate("LibraryView", "Delete work"),
                      QCoreApplication.translate("LibraryView", "Move \"{title}\" to the trash?").format(title=title),
                      QMessageBox.StandardButton.NoButton, parent)
    box.setInformativeText(QCoreApplication.translate(
        "LibraryView", "Its video, notes, markers and analysis go to the system trash, so you can recover them "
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
    """Pide la fuente (URL o archivo), un nombre opcional y si es proyecto o rápida."""

    def __init__(self, source: str = "", is_url: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("New work from URL") if is_url else self.tr("Open local video"))
        self.source_edit = QLineEdit(source)
        self.source_edit.setPlaceholderText("https://www.youtube.com/watch?v=..." if is_url else "/path/to/video.mp4")
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText(self.tr("Empty: the video title is used"))
        self.project_radio = QRadioButton(self.tr("Create a project in ~/projects"))
        self.quick_radio = QRadioButton(self.tr("Quick, without a project (<ruta local>)"))
        self.project_radio.setChecked(True)
        form = QFormLayout()
        form.setSpacing(theme.SPACE_3)
        form.addRow(self.tr("URL") if is_url else self.tr("File"), self.source_edit)
        form.addRow(self.tr("Name"), self.name_edit)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setProperty("variant", "primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_3)
        layout.addLayout(form)
        layout.addWidget(self.project_radio)
        layout.addWidget(self.quick_radio)
        layout.addWidget(buttons)
        self.setMinimumWidth(520)

    def request(self) -> NewWorkRequest:
        return NewWorkRequest(self.source_edit.text().strip(), self.name_edit.text().strip(), self.quick_radio.isChecked())


class PipelineDialog(QDialog):
    """Ofrece correr el pipeline completo tras bajar el video."""

    def __init__(self, title: str, includes_video: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Run the pipeline"))
        self.video_check = QCheckBox(self.tr("Video with falling notes"))
        self.video_check.setChecked(includes_video)
        self.video_check.setToolTip(self.tr("Also transcribes the video and fuses it with the audio "
                                            "(for Synthesia style videos)"))
        buttons = QDialogButtonBox()
        run_button = buttons.addButton(self.tr("Run pipeline"), QDialogButtonBox.ButtonRole.AcceptRole)
        run_button.setProperty("variant", "primary")
        buttons.addButton(self.tr("Not now"), QDialogButtonBox.ButtonRole.RejectRole)
        run_button.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        message = QLabel(self.tr("\"{title}\" is ready.\nThe audio is transcribed and the spectrogram analyzed.")
                         .format(title=title))
        message.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_5, theme.SPACE_5, theme.SPACE_5, theme.SPACE_4)
        layout.setSpacing(theme.SPACE_3)
        layout.addWidget(message)
        layout.addWidget(self.video_check)
        layout.addWidget(buttons)
        self.setMinimumWidth(440)

    def includes_video(self) -> bool:
        return self.video_check.isChecked()
