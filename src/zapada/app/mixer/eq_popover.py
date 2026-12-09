"""La ventanita del ecualizador de una pista: las 5 perillas a lo ancho, con su nombre y su valor legibles, y "Plano".
Se ancla al botón EQ de la tira (marco `Popover`, como la afinación fina) y se cierra al hacer clic afuera."""
from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from zapada.app.mixer.mixer_controls import EqKnob
from zapada.app.ui import theme
from zapada.app.ui.live_text import bind_call, translate

POPOVER_WIDTH = 240
KNOB_HEIGHT = 22


class EqPopover(QFrame):
    """Las perillas ya armadas por la tira se acomodan acá; `flat_requested` pide devolverlas todas a plano."""

    flat_requested = Signal()

    def __init__(self, knobs: dict[str, EqKnob], parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("Popover")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedWidth(POPOVER_WIDTH)
        self.title_label = QLabel()
        self.title_label.setObjectName("Title")
        self.flat_button = QPushButton()
        self.flat_button.setProperty("size", "small")
        self.flat_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.flat_button.setCursor(Qt.CursorShape.PointingHandCursor)
        header = QHBoxLayout()
        header.setSpacing(theme.SPACE_2)
        header.addWidget(self.title_label, 1)
        header.addWidget(self.flat_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_3, theme.SPACE_3, theme.SPACE_3, theme.SPACE_3)
        layout.setSpacing(theme.SPACE_2)
        layout.addLayout(header)
        for knob in knobs.values():
            knob.setParent(self)
            knob.setFixedHeight(KNOB_HEIGHT)
            layout.addWidget(knob)
        self.flat_button.clicked.connect(self.flat_requested)
        bind_call(self, self._retranslate)

    def _retranslate(self) -> None:
        self.title_label.setText(translate("Mixer", "Equalizer"))
        self.flat_button.setText(translate("Mixer", "Flat"))
        self.flat_button.setToolTip(translate("Mixer", "Return every band to flat"))

    def show_beside(self, anchor: QWidget) -> None:
        """Abre la ventanita a la derecha del botón (a la izquierda si no entra) y dentro de la pantalla."""
        self.adjustSize()
        corner = anchor.mapToGlobal(QPoint(0, 0))
        x = corner.x() + anchor.width() + theme.SPACE_1
        y = corner.y() + anchor.height() - self.height()
        screen = QGuiApplication.screenAt(corner) or QGuiApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            if x + self.width() > area.right():
                x = corner.x() - self.width() - theme.SPACE_1
            y = max(area.top(), min(y, area.bottom() - self.height()))
        self.move(x, y)
        self.show()
