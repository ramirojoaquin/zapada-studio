"""Annotations of the work (COMP-30): the dialog to create and edit them and the panel with their list."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from zapada.app.player.transport import format_precise_time
from zapada.app.shortcuts import SHORTCUTS_BY_ID, display_keys
from zapada.app.ui import theme
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import on_language_change
from zapada.app.ui.panel_widgets import ListWithEmptyState, make_button, make_caption, make_list, panel_layout
from zapada.app.work.annotations_store import AnnotationsDocument
from zapada.works.annotations import Annotation


def display_keys_hint(action_id: str) -> str:
    """"(Ctrl+Shift+M)" of the shortcut of the action, or nothing if it has none yet."""
    spec = SHORTCUTS_BY_ID[action_id]
    return f"({display_keys(spec)})" if spec.keys else ""


def describe_time_range(annotation: Annotation) -> str:
    start = format_precise_time(annotation.start)
    return f"{start} - {format_precise_time(annotation.end)}" if annotation.is_range else start


class AnnotationDialog(QDialog):
    """Text, author and part of an annotation anchored to an instant or to a span."""

    def __init__(self, annotation: Annotation, parts: list[tuple[str, str]], default_author: str,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("AnnotationDialog")
        self.setWindowTitle(self.tr("Annotation"))
        self.setModal(True)
        self.text_edit = QPlainTextEdit(annotation.text)
        self.text_edit.setObjectName("AnnotationText")
        self.text_edit.setPlaceholderText(self.tr("What to remember here"))
        self.author_edit = QLineEdit(annotation.author or default_author)
        self.author_edit.setObjectName("AnnotationAuthor")
        self.part_combo = QComboBox()
        self.part_combo.setObjectName("AnnotationPart")
        self.part_combo.addItem(self.tr("Whole work"), "")
        for track, name in parts:
            self.part_combo.addItem(name, track)
        index = self.part_combo.findData(annotation.part)
        self.part_combo.setCurrentIndex(max(index, 0))
        heading = QLabel(self.tr("Annotation at {position}").format(position=describe_time_range(annotation)))
        heading.setObjectName("SectionTitle")
        form = QFormLayout()
        form.addRow(QLabel(self.tr("Position")), QLabel(describe_time_range(annotation)))
        form.addRow(QLabel(self.tr("Text")), self.text_edit)
        form.addRow(QLabel(self.tr("Author")), self.author_edit)
        form.addRow(QLabel(self.tr("Part")), self.part_combo)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(heading)
        layout.addLayout(form)
        layout.addWidget(self.buttons)
        self.setMinimumWidth(380)

    def values(self) -> dict[str, str]:
        return {"text": self.text_edit.toPlainText().strip(), "author": self.author_edit.text().strip(),
                "part": self.part_combo.currentData() or ""}


class AnnotationsPanel(QWidget):
    jump_requested = Signal(float)
    add_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.document: AnnotationsDocument | None = None
        self.parts: list[tuple[str, str]] = []
        self.last_author = ""
        self.annotation_list = make_list()
        self.annotation_list.setUniformItemSizes(False)
        self.add_button = make_button(
            lambda: self.tr("Add here"),
            lambda: (self.tr("Note at the current position, or over the loop if there is one") + "  "
                     + display_keys_hint("add_annotation")).rstrip(), "ph.plus", "primary")
        self.edit_button = make_button(lambda: self.tr("Edit"), "", "ph.pencil-simple")
        self.delete_button = make_button(lambda: self.tr("Delete"), "", "ph.trash")
        layout = panel_layout(self)
        self.list_area = ListWithEmptyState(
            self.annotation_list, "ph.note-pencil",
            lambda: self.tr("No annotations yet. Add one to leave a note on a moment or a stretch."))
        layout.addWidget(self.list_area, 1)
        layout.addWidget(self.add_button)
        row = QHBoxLayout()
        row.setSpacing(theme.SPACE_2)
        row.addWidget(self.edit_button)
        row.addWidget(self.delete_button)
        layout.addLayout(row)
        layout.addWidget(make_caption(lambda: self.tr("Double click a note to jump to it. They travel in the "
                                                      "work package."), "Caption"))
        self.add_button.clicked.connect(self.add_requested)
        self.edit_button.clicked.connect(self.edit_selected)
        self.delete_button.clicked.connect(self.delete_selected)
        self.annotation_list.itemDoubleClicked.connect(self._jump_to_item)
        self.refresh()
        on_language_change(self, self.refresh)

    def set_document(self, document: AnnotationsDocument | None) -> None:
        if self.document is not None:
            self.document.changed.disconnect(self.refresh)
        self.document = document
        if document is not None:
            document.changed.connect(self.refresh)
        self.refresh()

    def set_parts(self, parts: list[tuple[str, str]]) -> None:
        self.parts = parts

    def refresh(self) -> None:
        selected = self._selected_id()
        self.annotation_list.clear()
        annotations = [] if self.document is None else self.document.annotations
        self.list_area.set_empty(not annotations)
        names = dict(self.parts)
        for annotation in annotations:
            summary = annotation.text.replace("\n", " ") or self.tr("(no text)")
            owner = " · ".join(filter(None, (annotation.author, names.get(annotation.part, annotation.part))))
            item = QListWidgetItem(f"{describe_time_range(annotation)}   {summary}" + (f"\n{owner}" if owner else ""))
            item.setIcon(icon("ph.note-pencil", theme.ACCENT_TEXT))
            item.setData(Qt.ItemDataRole.UserRole, annotation.id)
            self.annotation_list.addItem(item)
            if annotation.id == selected:
                self.annotation_list.setCurrentItem(item)

    def _selected_id(self) -> str | None:
        item = self.annotation_list.currentItem()
        return None if item is None else item.data(Qt.ItemDataRole.UserRole)

    def _jump_to_item(self, item: QListWidgetItem) -> None:
        annotation = None if self.document is None else self.document.get(item.data(Qt.ItemDataRole.UserRole))
        if annotation is not None:
            self.jump_requested.emit(annotation.start)

    def create(self, start: float, end: float) -> None:
        """Asks for the text of a new annotation over [start, end] and saves it if accepted."""
        if self.document is None:
            return
        draft = Annotation("", min(start, end), max(start, end), "")
        dialog = AnnotationDialog(draft, self.parts, self.last_author, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        values = dialog.values()
        self.last_author = values["author"]
        self.document.add(draft.start, draft.end, values["text"], values["author"], values["part"])

    def edit(self, annotation_id: str) -> None:
        annotation = None if self.document is None else self.document.get(annotation_id)
        if annotation is None:
            return
        dialog = AnnotationDialog(annotation, self.parts, self.last_author, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            values = dialog.values()
            self.last_author = values["author"]
            self.document.edit(annotation_id, **values)

    def select(self, annotation_id: str) -> None:
        for row in range(self.annotation_list.count()):
            if self.annotation_list.item(row).data(Qt.ItemDataRole.UserRole) == annotation_id:
                self.annotation_list.setCurrentRow(row)

    def edit_selected(self) -> None:
        annotation_id = self._selected_id()
        if annotation_id is not None:
            self.edit(annotation_id)

    def delete_selected(self) -> None:
        annotation_id = self._selected_id()
        if annotation_id is None or self.document is None:
            return
        answer = QMessageBox.question(self, self.tr("Delete annotation"), self.tr("Delete the selected annotation?"))
        if answer == QMessageBox.StandardButton.Yes:
            self.document.delete(annotation_id)
