"""Chequeos de diseño para las pruebas de ventana: textos recortados y controles que no entran.

Un texto está recortado cuando el ancho que pide su fuente es mayor que el que el widget le da: una QLabel de una línea
más angosta que su texto (Qt la corta o, en `ElidedLabel`, le pone elipsis), una QLabel con salto de línea más baja
que el alto que pide su ancho, un combo más angosto que lo que pide su texto actual, y un botón con texto más angosto
que su tamaño sugerido (Qt lo elide al medio, "Altu...real"). Además, el contenido de una lista con desplazamiento
solo vertical no puede ser más ancho que su vista: lo que sobra queda cortado a la derecha sin barra para verlo."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QFontMetrics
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


@dataclass(frozen=True)
class CutText:
    """Un texto que no entra: el widget, su texto y el ancho (o el alto) que pide contra el que tiene."""

    widget: QWidget
    text: str
    needed: int
    available: int

    def __str__(self) -> str:
        name = self.widget.objectName() or type(self.widget).__name__
        parent = self.widget.parentWidget()
        owner = type(parent).__name__ if parent is not None else ""
        return f"{owner}/{name} {self.text!r}: pide {self.needed}, tiene {self.available}"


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
    """Lo que el combo pide para mostrar entero su texto actual (con el ícono, si tiene) contra su ancho."""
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
        # QToolButton.sizeHint suma el ancho de 2 espacios de aire alrededor del texto, que no hacen falta para leerlo.
        needed -= 2 * QFontMetrics(button.font()).horizontalAdvance(" ")
    return CutText(button, text, needed, button.width()) if needed > button.width() else None


def find_cut_texts(top: QWidget) -> list[CutText]:
    """Los textos visibles de `top` que no entran en su widget."""
    found = []
    for widget in top.findChildren(QWidget):
        if not widget.isVisibleTo(top) or not widget.isVisible() or widget.width() <= 0:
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
    """Las listas visibles sin barra horizontal cuyo contenido es más ancho que su vista (se corta a la derecha)."""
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
