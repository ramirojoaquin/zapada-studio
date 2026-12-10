"""El selector de tonalidad del pentagrama fijo: un botón con la tonalidad vigente que abre una grilla de las 24
tonalidades por armadura (cada mayor al lado de su relativa menor), con "Sin tonalidad" y la sugerida por la obra
arriba. Se maneja entero con el teclado: flechas para moverse, Enter o Espacio para elegir y Escape para cerrar."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QFont, QGuiApplication, QKeyEvent
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from zapada.app.ui import theme
from zapada.app.ui.icons import solid_icon
from zapada.app.ui.live_text import bind_call
from zapada.app.viewers.score.key_names import key_display_name
from zapada.score.harmony import ALL_KEYS, Key

# Medidas del selector cerrado y de la grilla abierta (px).
SELECT_HEIGHT = 32
SELECT_MIN_WIDTH = 196
POPUP_WIDTH = 400
POPUP_GAP = 4
# Alto de la etiqueta "Sugerida": 16 px de renglón más el borde.
SUGGESTED_TAG_HEIGHT = 18
SIGNATURE_COLUMN_WIDTH = 40
OPTION_HEIGHT = 28
NONE_ROW_HEIGHT = 32
SUGGESTION_ROW_HEIGHT = 36
SMALL_ICON_SIZE = 13
CHEVRON_SIZE = 14
MAJOR_KEYS = tuple(key for key in ALL_KEYS if key.mode == "major")
MINOR_KEYS = tuple(key for key in ALL_KEYS if key.mode == "minor")


def describe_signature(key: Key) -> str:
    """La armadura abreviada: "0", "3#" o "2b"."""
    if key.sharps == 0:
        return "0"
    return f"{abs(key.sharps)}{'#' if key.sharps > 0 else 'b'}"


def build_muted_label(pixel_size: int = theme.FONT_SIZE_SMALL) -> QLabel:
    label = QLabel()
    theme.style_label(label, theme.ui_font(pixel_size), theme.TEXT_MUTED)
    return label


def build_icon_label(name: str, size: int, color=None) -> QLabel:
    label = QLabel()
    label.setPixmap(solid_icon(name, color or theme.TEXT_MUTED).pixmap(QSize(size, size)))
    label.setFixedSize(size, size)
    return label


class KeySelect(QPushButton):
    """El botón cerrado: "Tonalidad", la vigente, una tilde si es la sugerida y la flecha. Al pulsarlo abre la grilla."""

    key_chosen = Signal(object)  # Key | None

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("KeySelect")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(SELECT_HEIGHT)
        self.setMinimumWidth(SELECT_MIN_WIDTH)
        self._key: Key | None = None
        self._suggested: Key | None = None
        self.popup: KeyPopup | None = None
        self.caption_label = build_muted_label()
        self.value_label = QLabel()
        theme.style_label(self.value_label, theme.ui_font(theme.FONT_SIZE, QFont.Weight.Medium), theme.TEXT)
        self.check_label = build_icon_label("ph.check", SMALL_ICON_SIZE)
        chevron = build_icon_label("ph.caret-down", CHEVRON_SIZE)
        for label in (self.caption_label, self.value_label, chevron):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 8, 0)
        layout.setSpacing(8)
        layout.addWidget(self.caption_label)
        layout.addWidget(self.value_label, 1)
        layout.addWidget(self.check_label)
        layout.addWidget(chevron)
        self.clicked.connect(self.open_popup)
        bind_call(self, self._refresh_texts)
        self._refresh_texts()

    def set_keys(self, key: Key | None, suggested: Key | None) -> None:
        self._key, self._suggested = key, suggested
        self._refresh_texts()

    def sizeHint(self) -> QSize:
        return self.layout().sizeHint().expandedTo(QSize(SELECT_MIN_WIDTH, SELECT_HEIGHT))

    def _refresh_texts(self) -> None:
        self.caption_label.setText(self.tr("Key"))
        self.value_label.setText(self.tr("No key") if self._key is None else key_display_name(self._key))
        self.setToolTip(self.tr("Key used to write the notes and name the chords"))
        self.setAccessibleName(f"{self.caption_label.text()}: {self.value_label.text()}")
        self.check_label.setToolTip(self.tr("This is the key suggested by the work"))
        self.check_label.setVisible(self._key is not None and self._key == self._suggested)
        self.updateGeometry()

    def open_popup(self) -> None:
        """Abre la grilla debajo del botón, alineada a su borde derecho y dentro de la pantalla."""
        self.popup = KeyPopup(self._key, self._suggested, self)
        self.popup.key_chosen.connect(self.key_chosen)
        self.popup.adjustSize()
        corner = self.mapToGlobal(QPoint(self.width(), self.height() + POPUP_GAP))
        position = QPoint(corner.x() - self.popup.width(), corner.y())
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            if position.y() + self.popup.height() > area.bottom():
                position.setY(self.mapToGlobal(QPoint(0, 0)).y() - POPUP_GAP - self.popup.height())
            position.setX(max(area.left(), min(position.x(), area.right() - self.popup.width())))
            position.setY(max(area.top(), position.y()))
        self.popup.move(position)
        self.popup.show()
        self.popup.focus_current()


class KeyPopup(QFrame):
    """La grilla abierta. Emite la tonalidad elegida (o None para "Sin tonalidad") y se cierra."""

    key_chosen = Signal(object)

    def __init__(self, key: Key | None, suggested: Key | None, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._key, self._suggested = key, suggested
        self.key_buttons: dict[Key, QPushButton] = {}
        card = QFrame()
        card.setObjectName("KeyPopup")
        card.setFixedWidth(POPUP_WIDTH)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(0)
        self.none_button = self._build_option(self.tr("No key"), None)
        self.none_button.setFixedHeight(NONE_ROW_HEIGHT)
        if key is None:
            self.none_button.setIcon(solid_icon("ph.check", theme.TEXT))
            self.none_button.setIconSize(QSize(SMALL_ICON_SIZE, SMALL_ICON_SIZE))
        layout.addWidget(self.none_button)
        self.use_button: QPushButton | None = None
        if suggested is not None:
            layout.addSpacing(4)
            layout.addWidget(self._build_suggestion_row(suggested))
        layout.addSpacing(8)
        divider = QFrame()
        divider.setFixedHeight(1)
        theme.bind_style_sheet(divider, lambda: f"background: {theme.BORDER_STRONG.name()};")
        layout.addWidget(divider)
        layout.addSpacing(8)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(0)
        grid.setVerticalSpacing(0)
        grid.setColumnMinimumWidth(0, SIGNATURE_COLUMN_WIDTH)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(2, 1)
        for column, text in ((1, self.tr("Majors")), (2, self.tr("Minors"))):
            header = build_muted_label()
            header.setText(text)
            header.setContentsMargins(8, 0, 0, 4)
            grid.addWidget(header, 0, column)
        self._rows: list[list[QPushButton]] = [[self.none_button]]
        if self.use_button is not None:
            self._rows.append([self.use_button])
        for row, (major, minor) in enumerate(zip(MAJOR_KEYS, MINOR_KEYS, strict=False), start=1):
            signature = build_muted_label()
            signature.setText(describe_signature(major))
            signature.setContentsMargins(8, 0, 0, 0)
            signature.setFixedWidth(SIGNATURE_COLUMN_WIDTH)
            grid.addWidget(signature, row, 0)
            pair = []
            for column, option in ((1, major), (2, minor)):
                button = self._build_option(key_display_name(option), option)
                grid.addWidget(button, row, column)
                pair.append(button)
            self._rows.append(pair)
        layout.addLayout(grid)

    def _build_option(self, text: str, key: Key | None) -> QPushButton:
        """Un botón de la grilla con el nombre (y la etiqueta "Sugerida" si es la sugerida)."""
        button = QPushButton()
        button.setObjectName("KeyOption")
        button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        button.setFixedHeight(OPTION_HEIGHT)
        button.setProperty("selected", key == self._key)
        button.setAccessibleName(text)
        is_suggested = key is not None and key == self._suggested
        button.setProperty("suggested", is_suggested)
        if key is None or not is_suggested:
            button.setText(text)
        else:
            row = QHBoxLayout(button)
            row.setContentsMargins(8, 0, 8, 0)
            row.setSpacing(8)
            name = QLabel(text)
            theme.style_label(name, theme.ui_font(), theme.ACCENT_TEXT)
            tag = QLabel(self.tr("Suggested"))
            tag.setObjectName("SuggestedTag")
            tag.setFixedHeight(SUGGESTED_TAG_HEIGHT)
            for label in (name, tag):
                label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                row.addWidget(label)
            row.addStretch(1)
        button.clicked.connect(lambda: self.choose(key))
        if key is not None:
            self.key_buttons[key] = button
        return button

    def _build_suggestion_row(self, suggested: Key) -> QWidget:
        row = QWidget()
        row.setFixedHeight(SUGGESTION_ROW_HEIGHT)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(8, 0, 4, 0)
        layout.setSpacing(8)
        caption = build_muted_label()
        caption.setText(self.tr("Suggested by the work"))
        name = QLabel(key_display_name(suggested))
        theme.style_label(name, theme.ui_font(theme.FONT_SIZE, QFont.Weight.DemiBold), theme.TEXT)
        self.use_button = QPushButton(self.tr("Use"))
        self.use_button.setObjectName("KeyPopupUse")
        self.use_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.use_button.setFixedHeight(OPTION_HEIGHT)
        self.use_button.setToolTip(self.tr("Use the key suggested by the work"))
        self.use_button.clicked.connect(lambda: self.choose(suggested))
        layout.addWidget(caption)
        layout.addWidget(name, 1)
        layout.addWidget(self.use_button)
        return row

    def choose(self, key: Key | None) -> None:
        self.key_chosen.emit(key)
        self.close()

    def focus_current(self) -> None:
        """Al abrir, el foco en la tonalidad vigente (o en "Sin tonalidad")."""
        button = self.none_button if self._key is None else self.key_buttons.get(self._key, self.none_button)
        button.setFocus(Qt.FocusReason.PopupFocusReason)

    def _find_focus(self) -> tuple[int, int] | None:
        focused = self.focusWidget()
        for row, buttons in enumerate(self._rows):
            if focused in buttons:
                return row, buttons.index(focused)
        return None

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Flechas: moverse por la grilla; Enter: elegir; Escape: cerrar sin cambiar."""
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.close()
            return
        position = self._find_focus()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and position is not None:
            self._rows[position[0]][position[1]].click()
            return
        moves = {Qt.Key.Key_Up: (-1, 0), Qt.Key.Key_Down: (1, 0), Qt.Key.Key_Left: (0, -1), Qt.Key.Key_Right: (0, 1)}
        if key not in moves or position is None:
            super().keyPressEvent(event)
            return
        row_step, column_step = moves[key]
        row = max(0, min(len(self._rows) - 1, position[0] + row_step))
        column = max(0, min(len(self._rows[row]) - 1, position[1] + column_step))
        self._rows[row][column].setFocus(Qt.FocusReason.TabFocusReason)
