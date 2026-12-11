"""Paleta de comandos (Ctrl+K): todas las acciones habilitadas, con su grupo y su atajo, filtradas al escribir. Además
de las acciones fijas de la ventana (shortcuts.SHORTCUTS), la obra abierta suma las que dependen de lo que tiene, como
cada decisión sobre la curación de Otros (`PaletteCommand`)."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PySide6.QtCore import QAbstractListModel, QModelIndex, QObject, QRectF, QSize, Qt
from PySide6.QtGui import QAction, QFontMetrics, QKeyEvent, QPainter
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QLabel,
    QLineEdit,
    QListView,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from zapada.app.shortcuts import SHORTCUTS, translated
from zapada.app.ui import theme

ROW_HEIGHT = 40


@dataclass(frozen=True)
class PaletteEntry:
    action_id: str
    label: str
    group: str
    keys: tuple[str, ...]
    action: QAction


@dataclass(frozen=True)
class PaletteCommand:
    """Una acción de la obra abierta que no es fija (no está en SHORTCUTS): su id, texto y grupo ya traducidos, y lo
    que hace."""

    command_id: str
    label: str
    group: str
    run: Callable[[], None]


def matches(query: str, text: str) -> bool:
    """Coincidencia por subsecuencia sin distinguir mayúsculas: "tsp" encuentra "Toggle spectrogram"."""
    position = 0
    lowered = text.lower()
    for character in query.lower():
        if character == " ":
            continue
        position = lowered.find(character, position)
        if position < 0:
            return False
        position += 1
    return True


def score(query: str, text: str) -> int:
    lowered, query = text.lower(), query.lower().strip()
    if not query:
        return 0
    if lowered.startswith(query):
        return 0
    if f" {query}" in f" {lowered}":
        return 1
    return 2


class PaletteModel(QAbstractListModel):
    def __init__(self, entries: list[PaletteEntry], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.all_entries = entries
        self.entries = list(entries)

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.entries)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        entry = self.entries[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return entry.label
        if role == Qt.ItemDataRole.UserRole:
            return entry
        return None

    def set_query(self, query: str) -> None:
        self.beginResetModel()
        found = [entry for entry in self.all_entries if matches(query, f"{entry.label} {entry.group}")]
        self.entries = sorted(found, key=lambda entry: score(query, entry.label))
        self.endResetModel()


class PaletteDelegate(QStyledItemDelegate):
    def sizeHint(self, _option, _index) -> QSize:
        return QSize(560, ROW_HEIGHT)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        entry: PaletteEntry = index.data(Qt.ItemDataRole.UserRole)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(option.rect).adjusted(6, 2, -6, -2)
        if option.state & QStyle.StateFlag.State_Selected:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.SURFACE_HOVER)
            painter.drawRoundedRect(rect, theme.RADIUS_SMALL, theme.RADIUS_SMALL)
            painter.setBrush(theme.ACCENT)
            painter.drawRoundedRect(QRectF(rect.left(), rect.top() + 9, 3, rect.height() - 18), 1.5, 1.5)
        icon = entry.action.icon()
        # Columna de ícono reservada siempre: todos los textos empiezan en la misma x.
        text_left = rect.left() + 42
        if not icon.isNull():
            icon.paint(painter, int(rect.left() + 12), int(rect.center().y() - 9), 18, 18)
        keys_width = 0
        if entry.keys:
            keys_font = theme.ui_font(theme.FONT_SIZE_CAPTION)
            painter.setFont(keys_font)
            metrics = QFontMetrics(keys_font)
            right = rect.right() - 10
            for key in reversed(entry.keys):
                width = metrics.horizontalAdvance(key) + 12
                chip = QRectF(right - width, rect.center().y() - 10, width, 20)
                painter.setPen(theme.BORDER_STRONG)
                painter.setBrush(theme.BACKGROUND)
                painter.drawRoundedRect(chip, 4, 4)
                painter.setPen(theme.TEXT_MUTED)
                painter.drawText(chip, Qt.AlignmentFlag.AlignCenter, key)
                right -= width + 4
            keys_width = rect.right() - right
        group_font = theme.ui_font(theme.FONT_SIZE_CAPTION)
        group_width = QFontMetrics(group_font).horizontalAdvance(entry.group) + 16
        painter.setFont(theme.ui_font(theme.FONT_SIZE))
        painter.setPen(theme.TEXT)
        label_rect = QRectF(text_left, rect.top(), rect.width() - (text_left - rect.left()) - keys_width - group_width,
                            rect.height())
        elided = QFontMetrics(painter.font()).elidedText(entry.label, Qt.TextElideMode.ElideRight,
                                                         int(label_rect.width()))
        painter.drawText(label_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), elided)
        painter.setFont(group_font)
        painter.setPen(theme.TEXT_FAINT)
        group_rect = QRectF(rect.right() - keys_width - group_width, rect.top(), group_width - 6, rect.height())
        painter.drawText(group_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight), entry.group)
        painter.restore()


class CommandPalette(QDialog):
    """Diálogo sin marco; Enter ejecuta, Esc cierra, flechas recorren."""

    def __init__(self, actions: dict[str, QAction], parent: QWidget | None = None,
                 commands: Sequence[PaletteCommand] = ()) -> None:
        super().__init__(parent, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setModal(True)
        self.chosen: QAction | None = None
        entries = []
        for spec in SHORTCUTS:
            action = actions.get(spec.action_id)
            if action is None or not action.isEnabled() or spec.action_id == "command_palette":
                continue
            entries.append(PaletteEntry(spec.action_id, translated(spec.label), translated(spec.menu), tuple(spec.keys),
                                        action))
        for command in commands:
            action = QAction(command.label, self)
            action.triggered.connect(lambda _checked=False, run=command.run: run())
            entries.append(PaletteEntry(command.command_id, command.label, command.group, (), action))
        self.model = PaletteModel(entries, self)
        frame = QFrame()
        frame.setObjectName("Palette")
        frame.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.input = QLineEdit()
        self.input.setObjectName("PaletteInput")
        self.input.setPlaceholderText(self.tr("Type a command"))
        self.list_view = QListView()
        self.list_view.setObjectName("PaletteList")
        self.list_view.setModel(self.model)
        self.list_view.setItemDelegate(PaletteDelegate(self.list_view))
        self.list_view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list_view.setUniformItemSizes(True)
        self.list_view.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.empty_label = QLabel(self.tr("No matching command"))
        self.empty_label.setObjectName("Muted")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.hide()
        footer = QLabel(self.tr("Enter runs  ·  Esc closes  ·  Up and Down move"))
        footer.setObjectName("Caption")
        inner = QVBoxLayout(frame)
        inner.setContentsMargins(0, 0, 0, theme.SPACE_2)
        inner.setSpacing(theme.SPACE_1)
        inner.addWidget(self.input)
        inner.addWidget(self.list_view, 1)
        inner.addWidget(self.empty_label)
        inner.addWidget(footer, 0, Qt.AlignmentFlag.AlignHCenter)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(frame)
        self.resize(620, 440)
        self.input.textChanged.connect(self._on_query)
        self.list_view.clicked.connect(lambda _index: self._run_current())
        self._on_query("")

    def place_over(self, window: QWidget) -> None:
        center = window.mapToGlobal(window.rect().center())
        self.move(center.x() - self.width() // 2, window.mapToGlobal(window.rect().topLeft()).y() + 96)

    def _on_query(self, text: str) -> None:
        self.model.set_query(text)
        has_rows = self.model.rowCount() > 0
        self.empty_label.setVisible(not has_rows)
        if has_rows:
            self.list_view.setCurrentIndex(self.model.index(0))

    def _run_current(self) -> None:
        index = self.list_view.currentIndex()
        if index.isValid():
            self.chosen = index.data(Qt.ItemDataRole.UserRole).action
            self.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key in (Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_PageDown, Qt.Key.Key_PageUp):
            rows = self.model.rowCount()
            if rows:
                step = {Qt.Key.Key_Down: 1, Qt.Key.Key_Up: -1, Qt.Key.Key_PageDown: 8, Qt.Key.Key_PageUp: -8}[key]
                row = max(0, min(rows - 1, self.list_view.currentIndex().row() + step))
                self.list_view.setCurrentIndex(self.model.index(row))
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._run_current()
            return
        super().keyPressEvent(event)


