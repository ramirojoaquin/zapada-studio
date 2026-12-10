"""Las piezas del acorde que suena en la vista "Notes": el cartel (símbolo enorme y calidad) a la izquierda del
pentagrama y los 4 datos (fundamental, bajo, posición y cuántas notas suenan) a la derecha."""
from __future__ import annotations

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, Qt
from PySide6.QtGui import QFont, QFontMetricsF
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from zapada.app.ui import theme
from zapada.app.ui.live_text import bind_call
from zapada.score.harmony import INTERVAL_NAMES, ChordReading

# Tamaño del símbolo (px) según el alto y el ancho del panel; se achica si no entra en el ancho del cartel.
SYMBOL_SIZE = 104
SYMBOL_SIZE_TALL = 120
SYMBOL_SIZE_NARROW = 72
# Inter Display a -2,5 % de espaciado entre letras, como en el diseño.
SYMBOL_LETTER_SPACING = 97.5
QUALITY_SIZE = 17
QUALITY_MARGIN = 12
EMPTY_TITLE_SIZE = 20
EMPTY_HINT_MARGIN = 8
HINT_OPACITY = 0.8
# Datos: el título chico arriba y el valor grande; menor en un panel angosto.
FACT_VALUE_SIZE = 20
FACT_VALUE_SIZE_NARROW = 17
FACT_CAPTION_GAP = 2
FACT_GAP = 16
INVERSION_LABELS = {
    0: QT_TRANSLATE_NOOP("ChordPanel", "Root position"),
    1: QT_TRANSLATE_NOOP("ChordPanel", "First inversion"),
    2: QT_TRANSLATE_NOOP("ChordPanel", "Second inversion"),
    3: QT_TRANSLATE_NOOP("ChordPanel", "Third inversion"),
    -1: QT_TRANSLATE_NOOP("ChordPanel", "Inversion"),
}
QUALITY_LABELS = {
    "major": QT_TRANSLATE_NOOP("ChordPanel", "Major"),
    "minor": QT_TRANSLATE_NOOP("ChordPanel", "Minor"),
    "dominant": QT_TRANSLATE_NOOP("ChordPanel", "Dominant"),
    "diminished": QT_TRANSLATE_NOOP("ChordPanel", "Diminished"),
    "half-diminished": QT_TRANSLATE_NOOP("ChordPanel", "Half-diminished"),
    "augmented": QT_TRANSLATE_NOOP("ChordPanel", "Augmented"),
    "suspended": QT_TRANSLATE_NOOP("ChordPanel", "Suspended"),
    "power": QT_TRANSLATE_NOOP("ChordPanel", "Power chord"),
    "note": QT_TRANSLATE_NOOP("ChordPanel", "Single note"),
    "interval": QT_TRANSLATE_NOOP("ChordPanel", "Interval"),
}
INTERVAL_LABELS = {
    "minor second": QT_TRANSLATE_NOOP("ChordPanel", "minor second"),
    "major second": QT_TRANSLATE_NOOP("ChordPanel", "major second"),
    "minor third": QT_TRANSLATE_NOOP("ChordPanel", "minor third"),
    "major third": QT_TRANSLATE_NOOP("ChordPanel", "major third"),
    "perfect fourth": QT_TRANSLATE_NOOP("ChordPanel", "perfect fourth"),
    "tritone": QT_TRANSLATE_NOOP("ChordPanel", "tritone"),
    "perfect fifth": QT_TRANSLATE_NOOP("ChordPanel", "perfect fifth"),
    "minor sixth": QT_TRANSLATE_NOOP("ChordPanel", "minor sixth"),
    "major sixth": QT_TRANSLATE_NOOP("ChordPanel", "major sixth"),
    "minor seventh": QT_TRANSLATE_NOOP("ChordPanel", "minor seventh"),
    "major seventh": QT_TRANSLATE_NOOP("ChordPanel", "major seventh"),
}
assert set(INTERVAL_LABELS) == set(INTERVAL_NAMES.values())


def translate_chord_text(labels: dict, key) -> str:
    return QCoreApplication.translate("ChordPanel", labels[key])


def describe_position(reading: ChordReading) -> str:
    """Estado fundamental o inversión; vacío para una nota sola o un intervalo."""
    if reading.quality in ("note", "interval") or reading.interval_name:
        return ""
    return translate_chord_text(INVERSION_LABELS, min(reading.inversion, 3))


def describe_quality(reading: ChordReading) -> str:
    """La calidad bajo el símbolo; en un intervalo, con su nombre ("Intervalo: tercera mayor")."""
    quality = translate_chord_text(QUALITY_LABELS, reading.quality)
    if reading.interval_name:
        return f"{quality}: {translate_chord_text(INTERVAL_LABELS, reading.interval_name)}"
    return quality


def describe_sounding(played: int, held: int) -> str:
    """ "1 tocada · 4 con pedal", "7 tocadas" o "4 con pedal"; sin forma plural de Qt, se elige el texto según la
    cantidad."""
    if played == 1:
        text = QCoreApplication.translate("ChordPanel", "{count} played", "one").format(count=played)
    else:
        text = QCoreApplication.translate("ChordPanel", "{count} played", "many").format(count=played)
    if not held:
        return text
    with_pedal = QCoreApplication.translate("ChordPanel", "{count} with pedal").format(count=held)
    return with_pedal if played == 0 else f"{text} \u00b7 {with_pedal}"


class ChordPoster(QWidget):
    """El símbolo enorme del acorde y su calidad; sin notas, "No notes" y cómo hacer que suene algo."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._reading: ChordReading | None = None
        self._label = ""
        self._symbol_size = SYMBOL_SIZE
        self.symbol_label = QLabel()
        self.symbol_label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.quality_label = QLabel()
        theme.style_label(self.quality_label, theme.ui_font(QUALITY_SIZE), theme.TEXT_MUTED,
                          f"margin-top: {QUALITY_MARGIN}px;")
        self.quality_label.setWordWrap(True)
        self.empty_label = QLabel()
        theme.style_label(self.empty_label, theme.display_font(EMPTY_TITLE_SIZE), theme.TEXT_MUTED)
        self.hint_label = QLabel()
        self.hint_label.setWordWrap(True)
        theme.style_label(self.hint_label, theme.ui_font(),
                          lambda: theme.mix_colors(theme.TEXT_MUTED, theme.SURFACE, HINT_OPACITY), f"margin-top: {EMPTY_HINT_MARGIN}px;")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addStretch(1)
        for label in (self.symbol_label, self.quality_label, self.empty_label, self.hint_label):
            layout.addWidget(label)
        layout.addStretch(1)
        bind_call(self, self._refresh_texts)
        self._refresh_texts()

    @property
    def reading(self) -> ChordReading | None:
        return self._reading

    def show_reading(self, reading: ChordReading | None, label: str = "") -> None:
        """La lectura de las notas, con `label` como texto del símbolo (grados, simplificado); sin él, el de la lectura."""
        self._reading = reading
        self._label = label
        self._refresh_texts()

    def show_label(self, label: str) -> None:
        """Un acorde del audio: solo su texto, sin calidad (no hay notas que leer); vacío es sin acorde."""
        self._reading = None
        self._label = label
        self._refresh_texts()

    def set_symbol_size(self, pixel_size: int) -> None:
        if pixel_size != self._symbol_size:
            self._symbol_size = pixel_size
            self._fit_symbol()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_symbol()

    def _fit_symbol(self) -> None:
        """El símbolo al tamaño pedido, o más chico si no entra en el ancho del cartel."""
        font = theme.display_font(self._symbol_size, QFont.Weight.DemiBold)
        font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, SYMBOL_LETTER_SPACING)
        text_width = QFontMetricsF(font).horizontalAdvance(self.symbol_label.text())
        if self.width() > 0 and text_width > self.width():
            font.setPixelSize(max(1, int(self._symbol_size * self.width() / text_width)))
        theme.style_label(self.symbol_label, font, theme.TEXT)

    def _refresh_texts(self) -> None:
        reading = self._reading
        is_shown = reading is not None or bool(self._label)
        self.empty_label.setText(self.tr("No notes"))
        self.hint_label.setText(self.tr("Play the work or your MIDI keyboard."))
        self.empty_label.setVisible(not is_shown)
        self.hint_label.setVisible(not is_shown)
        self.symbol_label.setVisible(is_shown)
        self.quality_label.setVisible(reading is not None)
        self.symbol_label.setText(self._label or ("" if reading is None else reading.symbol))
        self.quality_label.setText("" if reading is None else describe_quality(reading))
        self._fit_symbol()


class ChordFacts(QWidget):
    """Fundamental, bajo, posición y cuántas notas suenan (tocadas y con pedal); sin notas, vacío."""

    FACT_NAMES = ("root", "bass", "position", "sounding")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._reading: ChordReading | None = None
        self._played = 0
        self._held = 0
        self.caption_labels = {name: QLabel() for name in self.FACT_NAMES}
        self.value_labels = {name: QLabel() for name in self.FACT_NAMES}
        self._rows: dict[str, QWidget] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(FACT_GAP)
        layout.addStretch(1)
        for name in self.FACT_NAMES:
            row = QWidget()
            row_layout = QVBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(FACT_CAPTION_GAP)
            caption = self.caption_labels[name]
            theme.style_label(caption, theme.ui_font(theme.FONT_SIZE_SMALL), theme.TEXT_MUTED)
            row_layout.addWidget(caption)
            row_layout.addWidget(self.value_labels[name])
            layout.addWidget(row)
            self._rows[name] = row
        layout.addStretch(1)
        self.set_value_size(FACT_VALUE_SIZE)
        bind_call(self, self._refresh_texts)
        self._refresh_texts()

    @property
    def reading(self) -> ChordReading | None:
        return self._reading

    def set_value_size(self, pixel_size: int) -> None:
        font = theme.display_font(pixel_size)
        font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 99)
        for label in self.value_labels.values():
            theme.style_label(label, font, theme.TEXT)

    def show_reading(self, reading: ChordReading | None, played: int, held: int) -> None:
        self._reading, self._played, self._held = reading, played, held
        self._refresh_texts()

    def _refresh_texts(self) -> None:
        captions = {"root": self.tr("Root"), "bass": self.tr("Bass"), "position": self.tr("Position"),
                    "sounding": self.tr("Sounding")}
        reading = self._reading
        values = dict.fromkeys(self.FACT_NAMES, "")
        if reading is not None:
            values = {
                "root": reading.root.name() if reading.root is not None and reading.quality != "interval" else "",
                "bass": reading.bass.name(),
                "position": describe_position(reading),
                "sounding": describe_sounding(self._played, self._held),
            }
        for name in self.FACT_NAMES:
            self.caption_labels[name].setText(captions[name])
            self.value_labels[name].setText(values[name])
            self._rows[name].setVisible(bool(values[name]))
