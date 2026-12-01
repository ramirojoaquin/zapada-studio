"""Panel del acorde que suena: símbolo grande, calidad, posición, fundamental, bajo, intervalos y notas escritas."""
from __future__ import annotations

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QGridLayout, QLabel, QVBoxLayout, QWidget

from piano_lab.app import theme
from piano_lab.app.live_text import bind_call
from piano_lab.harmony import INTERVAL_NAMES, ChordReading

SYMBOL_POINT_SIZE = 30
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


class ChordPanel(QWidget):
    """Muestra una lectura de `read_chord`; sin lectura, "No notes"."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._reading: ChordReading | None = None
        self._held_count = 0
        self.symbol_label = QLabel()
        font = QFont(self.symbol_label.font())
        font.setPointSize(SYMBOL_POINT_SIZE)
        font.setBold(True)
        self.symbol_label.setFont(font)
        self.symbol_label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.quality_label = QLabel()
        self.quality_label.setObjectName("Muted")
        self.quality_label.setWordWrap(True)
        self.empty_label = QLabel()
        self.empty_label.setObjectName("Muted")
        self._caption_labels = {name: QLabel() for name in ("root", "bass", "intervals", "notes", "held")}
        self._value_labels = {name: QLabel() for name in self._caption_labels}
        grid = QGridLayout()
        grid.setHorizontalSpacing(theme.SPACE_3)
        grid.setVerticalSpacing(theme.SPACE_1)
        grid.setColumnStretch(1, 1)
        for row, name in enumerate(self._caption_labels):
            caption = self._caption_labels[name]
            caption.setObjectName("Caption")
            caption.setAlignment(Qt.AlignmentFlag.AlignTop)
            value = self._value_labels[name]
            value.setWordWrap(True)
            grid.addWidget(caption, row, 0)
            grid.addWidget(value, row, 1)
        self.details = QWidget()
        self.details.setLayout(grid)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_3, theme.SPACE_3, theme.SPACE_3, theme.SPACE_3)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.symbol_label)
        layout.addWidget(self.quality_label)
        layout.addWidget(self.empty_label)
        layout.addWidget(self.details)
        layout.addStretch(1)
        bind_call(self, self._refresh_texts)

    def show_reading(self, reading: ChordReading | None, held_count: int) -> None:
        self._reading = reading
        self._held_count = held_count
        self._refresh_texts()

    @property
    def reading(self) -> ChordReading | None:
        return self._reading

    def _refresh_texts(self) -> None:
        reading = self._reading
        captions = {
            "root": self.tr("Root"), "bass": self.tr("Bass"), "intervals": self.tr("Intervals"),
            "notes": self.tr("Notes"), "held": self.tr("Notes held"),
        }
        for name, text in captions.items():
            self._caption_labels[name].setText(text)
        self.empty_label.setText(self.tr("No notes"))
        self.empty_label.setVisible(reading is None)
        self.symbol_label.setVisible(reading is not None)
        self.quality_label.setVisible(reading is not None)
        self.details.setVisible(reading is not None)
        if reading is None:
            self.symbol_label.setText("")
            self.quality_label.setText("")
            return
        self.symbol_label.setText(reading.symbol)
        quality = translate_chord_text(QUALITY_LABELS, reading.quality)
        if reading.interval_name:
            quality = f"{quality}: {translate_chord_text(INTERVAL_LABELS, reading.interval_name)}"
        elif reading.quality not in ("note", "interval"):
            quality = f"{quality}, {translate_chord_text(INVERSION_LABELS, min(reading.inversion, 3))}"
        self.quality_label.setText(quality)
        values = {
            "root": reading.root.name() if reading.root is not None else "",
            "bass": reading.bass.name(),
            "intervals": " ".join(reading.intervals),
            "notes": " ".join(note.name() for note in reading.spelled),
            "held": str(self._held_count),
        }
        for name, text in values.items():
            self._value_labels[name].setText(text)
            is_shown = bool(text)
            self._value_labels[name].setVisible(is_shown)
            self._caption_labels[name].setVisible(is_shown)
