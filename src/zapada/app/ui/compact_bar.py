"""Barras de una fila que se compactan por niveles cuando no entran: el transporte, las barras de los visores y la
barra de notas del piano.

Cada barra dice qué saca en cada nivel (`apply_compact_level`: rótulos, textos de los chips, controles que pasan al
menú Más). La barra elige el primer nivel con el que su fila entra en el ancho que tiene, y su mínimo es el de su
nivel más compacto: así una barra nunca le impone ancho a la ventana, y ningún control queda recortado.

`OverflowMenu` es ese menú Más: un panel flotante donde van, en orden, los controles que no entran en la barra; al
volver a haber lugar vuelven a su lugar en la barra."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
from PySide6.QtWidgets import QBoxLayout, QFrame, QLayout, QVBoxLayout, QWidget

from zapada.app.ui import theme


def invalidate_nested(layout: QLayout) -> None:
    """Invalidates a layout and every layout inside it: a control that hides only tells the layout of its window, and
    the nested layouts of the row would keep returning the minimum of the previous level.

    The nested layouts are found as QObject children, never through `itemAt`: the wrapper PySide returns for each
    QWidgetItem stays alive as long as the layout's wrapper, but Qt deletes the item in C++ when its widget leaves the
    layout (the More menu moves controls all the time) without Shiboken knowing. The next C++ object at that address
    then reaches Python as the stale QWidgetItem (`topLevelWidgets()` returned one, with no `isVisible`)."""
    layout.invalidate()
    for nested in layout.findChildren(QLayout):
        nested.invalidate()


class CompactBar(QFrame):
    """Una barra que se compacta por niveles (0 es la barra entera). Las subclases definen `compact_level_count` y
    `apply_compact_level`; si la fila que se mide no es el layout de la barra (el transporte tiene la línea de tiempo
    arriba), `compact_row`. Cuando algo cambia los anchos de la barra sin que cambie su propio ancho (un texto, otro
    idioma, un control que aparece), la barra recalcula su mínimo y su nivel sola."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.compact_level = 0
        self._fitted_width = -1
        self._is_fitting = False
        self._is_refresh_pending = False

    def compact_level_count(self) -> int:
        raise NotImplementedError

    def apply_compact_level(self, level: int) -> None:
        raise NotImplementedError

    def compact_row(self) -> QLayout:
        return self.layout()

    def refresh_compact_minimum(self) -> None:
        """El mínimo de la barra es el de su nivel más compacto; después vuelve al nivel que entra en su ancho."""
        self._is_refresh_pending = False
        self._apply_level(self.compact_level_count() - 1)
        self.setMinimumWidth(self._row_minimum_width() + self._outer_margins())
        self.compact_level_for(self.width())
        # Los controles quedan en su lugar ya, sin esperar al próximo reacomodo.
        self.layout().activate()
        # Lo medido es lo que la fila pide ya asentada: el reacomodo que sigue a este no lo vuelve a pedir (sin esto,
        # una fila que pide otro ancho que el del último nivel probado se refrescaba una vuelta tras otra, sin fin).
        self._fitted_width = self.compact_row().minimumSize().width()

    def compact_level_for(self, width: int) -> int:
        """Aplica y devuelve el primer nivel con el que la fila entra en `width`. Mientras prueba niveles, Qt puede
        cambiarle el tamaño a la barra (un control que aparece le cambia el alto): eso no vuelve a compactar, y si
        cambió el ancho se compacta de nuevo apenas vuelve el bucle de eventos."""
        self._is_fitting = True
        try:
            available = width - self._outer_margins()
            last = self.compact_level_count() - 1
            for level in range(last + 1):
                self._apply_level(level)
                self._fitted_width = self._row_minimum_width()
                if self._fitted_width <= available:
                    return level
            return last
        finally:
            self._is_fitting = False

    def _apply_level(self, level: int) -> None:
        self.compact_level = level
        self.apply_compact_level(level)

    def _outer_margins(self) -> int:
        """Márgenes que quedan fuera de la fila medida (los del layout de la barra, si la fila es otro)."""
        row = self.compact_row()
        if row is self.layout():
            return 0
        margins = self.layout().contentsMargins()
        return margins.left() + margins.right()

    def _row_minimum_width(self) -> int:
        """Mínimo actual de la fila. Los layouts de los controles se recalculan ya, de adentro hacia afuera, sin
        esperar al bucle de eventos: un control que se ocultó o cambió de texto cuenta enseguida."""
        for widget in reversed(self.findChildren(QWidget)):
            layout = widget.layout()
            if layout is not None and not widget.isWindow():
                layout.invalidate()
                layout.activate()
        row = self.compact_row()
        invalidate_nested(row)
        return row.minimumSize().width()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if event.size().width() == event.oldSize().width():
            return
        if self._is_fitting:
            self.refresh_soon()
        else:
            self.compact_level_for(event.size().width())

    def refresh_soon(self) -> None:
        """Recalcula el mínimo y el nivel apenas vuelve el bucle de eventos (una sola vez aunque se pida varias)."""
        if not self._is_refresh_pending:
            self._is_refresh_pending = True
            QTimer.singleShot(0, self, self.refresh_compact_minimum)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.refresh_compact_minimum()

    def event(self, event) -> bool:
        """Cuando el layout se rearma (ya con los tamaños nuevos de los hijos) y la fila pide otro ancho que el medido
        al compactar, algo cambió adentro: el mínimo y el nivel se recalculan apenas vuelve el bucle de eventos. Sin
        esto los controles se pisan o se recortan hasta el próximo reacomodo (la velocidad tapaba el tiempo, los
        textos en otro idioma quedaban cortados). El reacomodo que genera la propia compactación pide el mismo ancho
        que el medido y no dispara nada."""
        is_handled = super().event(event)
        if (event.type() == QEvent.Type.LayoutRequest and self.isVisible() and not self._is_fitting
                and self.compact_row().minimumSize().width() != self._fitted_width):
            self.refresh_soon()
        return is_handled


def settle_layouts(top: QWidget) -> None:
    """Reacomoda ya, de adentro hacia afuera, los layouts visibles de `top` y sus barras compactas. Cuando cambian
    muchos textos a la vez (otro idioma), Qt los reacomoda de a un nivel por vuelta del bucle de eventos: mientras
    tanto los textos nuevos quedan cortados ("Izquierda '", "De...ar") y las barras en el nivel del idioma anterior."""
    for widget in reversed(top.findChildren(QWidget)):
        if widget.isWindow() or not widget.isVisible():
            continue
        if isinstance(widget, CompactBar):
            widget.refresh_compact_minimum()
        elif widget.layout() is not None:
            widget.layout().invalidate()
            widget.layout().activate()
    if top.layout() is not None:
        top.layout().activate()


@dataclass
class OverflowSlot:
    """Un control que puede pasar al menú Más: el layout de la barra donde vive y su lugar en él."""

    control: QWidget
    home: QBoxLayout
    index: int


class OverflowMenu(QFrame):
    """El menú Más de una barra: un panel flotante con los controles que no entran en ella, uno debajo del otro."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("Popover")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.slots: list[OverflowSlot] = []
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(theme.SPACE_2, theme.SPACE_2, theme.SPACE_2, theme.SPACE_2)
        self.column.setSpacing(theme.SPACE_2)

    def register(self, control: QWidget, home: QBoxLayout) -> None:
        """Un control de la barra que puede pasar al menú (en el orden de la barra)."""
        self.slots.append(OverflowSlot(control, home, home.indexOf(control)))

    def candidates(self) -> list[OverflowSlot]:
        """Los controles que se muestran (los ocultos a propósito no cuentan, estén donde estén)."""
        return [slot for slot in self.slots if not slot.control.isHidden()]

    def overflow(self, count: int) -> list[QWidget]:
        """Manda al menú los últimos `count` controles que se muestran; los demás vuelven a la barra. Devuelve los
        que quedaron en el menú."""
        candidates = self.candidates()
        count = max(0, min(count, len(candidates)))
        moved = {id(slot.control) for slot in candidates[len(candidates) - count:]}
        for slot in self.slots:
            is_in_menu = slot.control.parentWidget() is self
            if id(slot.control) in moved and not is_in_menu:
                self._move(slot.control, lambda control: self.column.addWidget(control))
            elif id(slot.control) not in moved and is_in_menu:
                self._move(slot.control, lambda control, slot=slot: slot.home.insertWidget(
                    min(slot.index, slot.home.count()), control))
        self._sort_column()
        return [slot.control for slot in self.slots if slot.control.parentWidget() is self]

    @staticmethod
    def _move(control: QWidget, place) -> None:
        """Mueve un control conservando si estaba oculto a propósito (cambiar de padre lo oculta)."""
        is_hidden = control.isHidden()
        place(control)
        control.setVisible(not is_hidden)

    def _sort_column(self) -> None:
        """Los controles del menú en el orden de la barra."""
        for slot in self.slots:
            if slot.control.parentWidget() is self:
                self.column.removeWidget(slot.control)
                self.column.addWidget(slot.control)

    def show_below(self, anchor: QWidget) -> None:
        self.adjustSize()
        position = anchor.mapToGlobal(QPoint(anchor.width() - self.sizeHint().width(), anchor.height()))
        self.move(position)
        self.show()
