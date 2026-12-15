"""Layout checks for the window tests: clipped texts and controls that do not fit.

A text is clipped when the width its font asks for is greater than the one the widget gives it: a one-line QLabel
narrower than its text (Qt cuts it or, in `ElidedLabel`, adds an ellipsis), a wrapping QLabel shorter
than the height its width asks for, a combo narrower than what its current text asks for, and a button with text
narrower
than its suggested size (Qt elides it in the middle, "Altu...real"). In addition, the content of a vertical-only
scrolling list cannot be wider than its view: what is left over is cut off on the right with no bar to see it."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QSize
from PySide6.QtGui import QFontMetrics, Qt
from PySide6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QLabel,
    QScrollArea,
    QStyle,
    QStyleOptionComboBox,
    QToolButton,
    QWidget,
)

from zapada.app.mixer.multitrack_view import WholeTextLabel
from zapada.app.ui.controls import ElidedLabel, ShrinkableComboBox


@dataclass(frozen=True)
class CutText:
    """A text that does not fit: the widget, its text and the width (or height) it asks for against the one it has."""

    widget: QWidget
    text: str
    needed: int
    available: int

    def __str__(self) -> str:
        name = self.widget.objectName() or type(self.widget).__name__
        parent = self.widget.parentWidget()
        owner = type(parent).__name__ if parent is not None else ""
        return f"{owner}/{name} {self.text!r}: needs {self.needed}, has {self.available}"


def label_cut(label: QLabel) -> CutText | None:
    text = label.text()
    if not text or Qt.mightBeRichText(text):
        return None
    rect = label.contentsRect()
    margin = 2 * label.margin() + max(0, label.indent())
    if label.wordWrap():
        needed = label.heightForWidth(label.width())
        return CutText(label, text, needed, label.height()) if needed > label.height() else None
    metrics = QFontMetrics(label.font())
    needed = max(metrics.horizontalAdvance(line) for line in text.split("\n")) + margin
    return CutText(label, text, needed, rect.width()) if needed > rect.width() else None


def combo_cut(combo: QComboBox) -> CutText | None:
    """What the combo asks for to show its current text in full (with the icon, if it has one) against its width."""
    text = combo.currentText()
    if not text or combo.isEditable():
        return None
    option = QStyleOptionComboBox()
    combo.initStyleOption(option)
    metrics = QFontMetrics(combo.font())
    width = metrics.horizontalAdvance(text)
    if not combo.itemIcon(combo.currentIndex()).isNull():
        width += combo.iconSize().width() + 4
    needed = combo.style().sizeFromContents(
        QStyle.ContentsType.CT_ComboBox, option, QSize(width, metrics.height()), combo).width()
    return CutText(combo, text, needed, combo.width()) if needed > combo.width() else None


def button_cut(button: QAbstractButton) -> CutText | None:
    text = button.text()
    if not text or (isinstance(button, QToolButton) and not button.icon().isNull()
                    and button.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly):
        return None
    needed = button.sizeHint().width()
    if isinstance(button, QToolButton):
        # QToolButton.sizeHint adds the width of 2 spaces of air around the text, which are not needed to read it.
        needed -= 2 * QFontMetrics(button.font()).horizontalAdvance(" ")
    return CutText(button, text, needed, button.width()) if needed > button.width() else None


def find_cut_texts(top: QWidget) -> list[CutText]:
    """The visible texts of `top` that do not fit in their widget."""
    found = []
    for widget in top.findChildren(QWidget):
        if not widget.isVisibleTo(top) or not widget.isVisible() or widget.width() <= 0:
            continue
        if isinstance(widget, ElidedLabel | ShrinkableComboBox | WholeTextLabel):
            # they elide their text with an ellipsis, or show it whole or not at all, by design: never widen the window
            continue
        if isinstance(widget, QLabel):
            cut = label_cut(widget)
        elif isinstance(widget, QComboBox):
            cut = combo_cut(widget)
        elif isinstance(widget, QAbstractButton):
            cut = button_cut(widget)
        else:
            continue
        if cut is not None:
            found.append(cut)
    return found


def find_clipped_scroll_contents(top: QWidget) -> list[CutText]:
    """The visible lists without a horizontal bar whose content is wider than their view (it is cut off on the
    right)."""
    found = []
    for area in top.findChildren(QScrollArea):
        content = area.widget()
        if (content is None or not area.isVisible()
                or area.horizontalScrollBarPolicy() != Qt.ScrollBarPolicy.ScrollBarAlwaysOff):
            continue
        if content.width() > area.viewport().width():
            found.append(CutText(content, area.objectName() or type(area.parentWidget()).__name__, content.width(),
                                 area.viewport().width()))
    return found
