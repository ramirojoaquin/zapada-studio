"""Dibujo de la hoja de acordes (COMP-14): reparte los renglones de `zapada.chords.sheet` en filas con su posición y
las pinta en pantalla o en una página impresa (QPrinter, PDF). Una sola regla de dibujo para los dos destinos."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter

from zapada.chords.sheet import ChordOptions, SheetLine, SheetSection, chords_text, key_text
from zapada.score.harmony import Key
from zapada.structure.document import Section

TITLE_SCALE = 1.5
SECTION_SCALE = 1.1
CHORD_GAP_EM = 0.6
LINE_GAP_EM = 0.55
SECTION_GAP_EM = 1.3
FOOTER_TEXT = "Zapada Studio"  # el pie de la hoja en PDF y texto
FOOTER_SCALE = 0.8


@dataclass(frozen=True)
class SheetPalette:
    """Los colores con los que se pinta: la interfaz oscura o el papel."""

    background: QColor
    text: QColor
    chord: QColor
    heading: QColor
    muted: QColor
    highlight: QColor


@dataclass(frozen=True)
class SheetRow:
    """Una fila ya repartida: su `kind` (`title`, `section`, `chords`, `lyrics`, `bars`), su alto, su texto y los
    acordes con su posición horizontal. `line` es (sección, renglón) de la hoja, o None si es un encabezado."""

    kind: str
    top: float
    height: float
    text: str = ""
    chords: tuple[tuple[float, str], ...] = ()
    line: tuple[int, int] | None = None


class SheetLayout:
    """Las filas de la hoja para un ancho dado, con la fuente de la letra (`font`) y la de los acordes
    (`chord_font`)."""

    def __init__(self, sheet: Sequence[SheetSection], options: ChordOptions, name_of: Callable[[Section], str],
                 title: str, capo_label: str, width: float, font: QFont,
                 key_name: Callable[[Key], str] = Key.label, footer: str = "") -> None:
        self.font = QFont(font)
        self.chord_font = QFont(font)
        self.chord_font.setBold(True)
        self.title_font = QFont(font)
        self.title_font.setPixelSize(round(font.pixelSize() * TITLE_SCALE))
        self.title_font.setBold(True)
        self.footer_font = QFont(font)
        self.footer_font.setPixelSize(round(font.pixelSize() * FOOTER_SCALE))
        self.section_font = QFont(font)
        self.section_font.setBold(True)
        self.width = width
        self.rows: list[SheetRow] = []
        self._metrics = QFontMetricsF(self.font)
        self._chord_metrics = QFontMetricsF(self.chord_font)
        self._em = self._metrics.height()
        self._cursor = 0.0
        self._build(sheet, options, name_of, title, capo_label, key_name, footer)

    @property
    def height(self) -> float:
        return self._cursor

    def _add(self, kind: str, height: float, text: str = "", chords: tuple[tuple[float, str], ...] = (),
             line: tuple[int, int] | None = None) -> None:
        self.rows.append(SheetRow(kind, self._cursor, height, text, chords, line))
        self._cursor += height

    def _build(self, sheet: Sequence[SheetSection], options: ChordOptions, name_of: Callable[[Section], str],
               title: str, capo_label: str, key_name: Callable[[Key], str], footer: str) -> None:
        key = key_text(options, key_name)
        heading = " · ".join(part for part in (title, key, capo_label if options.capo else "") if part)
        if heading:
            self._add("title", QFontMetricsF(self.title_font).height() + self._em * SECTION_GAP_EM, heading)
        for section_index, section in enumerate(sheet):
            if section.section is not None:
                self._add("section", self._em * (SECTION_SCALE + SECTION_GAP_EM / 2), name_of(section.section))
            for line_index, line in enumerate(section.lines):
                self._add_line(line, options, (section_index, line_index))
            self._cursor += self._em * SECTION_GAP_EM
        if footer:
            self._add("footer", QFontMetricsF(self.footer_font).height(), footer)

    def _add_line(self, line: SheetLine, options: ChordOptions, index: tuple[int, int]) -> None:
        if line.bars:
            text = "   ".join(f"| {chords_text(bar, options)}" for bar in line.bars) + " |"
            self._add("bars", self._chord_metrics.height() + self._em * LINE_GAP_EM, text, line=index)
            return
        placed_at: list[tuple[float, str]] = []
        next_free = 0.0
        for placed in line.chords:
            x = max(self._metrics.horizontalAdvance(line.text[:placed.offset]), next_free)
            text = chords_text(placed.symbols, options)
            placed_at.append((x, text))
            next_free = x + self._chord_metrics.horizontalAdvance(text) + self._em * CHORD_GAP_EM
        if placed_at:
            self._add("chords", self._chord_metrics.height(), chords=tuple(placed_at), line=index)
        self._add("lyrics", self._metrics.height() + self._em * LINE_GAP_EM, line.text, line=index)


def paint_rows(painter: QPainter, layout: SheetLayout, palette: SheetPalette, left: float, top: float,
               rows: Sequence[SheetRow], playing_line: tuple[int, int] | None = None, y_offset: float = 0.0) -> None:
    """Pinta `rows` con su esquina en (`left`, `top`); `y_offset` es lo que se resta a la posición de cada fila (el
    comienzo de la página). La fila que corresponde a `playing_line` lleva el fondo de resaltado."""
    metrics = QFontMetricsF(layout.font)
    chord_metrics = QFontMetricsF(layout.chord_font)
    for row in rows:
        y = top + row.top - y_offset
        if playing_line is not None and row.line == playing_line:
            painter.fillRect(QRectF(left - 8, y, layout.width + 16, row.height), palette.highlight)
        if row.kind == "title":
            painter.setFont(layout.title_font)
            painter.setPen(palette.text)
            painter.drawText(QPointF(left, y + QFontMetricsF(layout.title_font).ascent()), row.text)
        elif row.kind == "section":
            painter.setFont(layout.section_font)
            painter.setPen(palette.heading)
            painter.drawText(QPointF(left, y + row.height - QFontMetricsF(layout.section_font).descent() - 2), row.text)
        elif row.kind == "footer":
            painter.setFont(layout.footer_font)
            painter.setPen(palette.muted)
            painter.drawText(QPointF(left, y + QFontMetricsF(layout.footer_font).ascent()), row.text)
        elif row.kind == "chords":
            painter.setFont(layout.chord_font)
            painter.setPen(palette.chord)
            for x, text in row.chords:
                painter.drawText(QPointF(left + x, y + chord_metrics.ascent()), text)
        elif row.kind == "bars":
            painter.setFont(layout.chord_font)
            painter.setPen(palette.chord)
            painter.drawText(QPointF(left, y + chord_metrics.ascent()), row.text)
        else:
            painter.setFont(layout.font)
            painter.setPen(palette.text)
            painter.drawText(QPointF(left, y + metrics.ascent()), row.text)


def row_at_line(layout: SheetLayout, line: tuple[int, int]) -> SheetRow | None:
    """La primera fila de un renglón de la hoja (la de acordes si la tiene, si no la de la letra)."""
    return next((row for row in layout.rows if row.line == line), None)


def page_breaks(layout: SheetLayout, page_height: float) -> list[tuple[float, float]]:
    """Los tramos (desde, hasta) de cada página: una fila nunca se parte entre dos páginas ni una fila de acordes
    queda sin la letra que lleva debajo."""
    pages: list[tuple[float, float]] = []
    start = 0.0
    index = 0
    rows = layout.rows
    while index < len(rows):
        end = start
        while index < len(rows):
            unit = [rows[index]]
            if rows[index].kind == "chords" and index + 1 < len(rows):
                unit.append(rows[index + 1])
            unit_end = unit[-1].top + unit[-1].height
            if unit_end - start > page_height and end > start:
                break
            end = unit_end
            index += len(unit)
        pages.append((start, end))
        start = end
    return pages or [(0.0, 0.0)]
