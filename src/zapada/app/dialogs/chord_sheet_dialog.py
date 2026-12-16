"""Chord sheet: the song lyrics with each chord above the syllable where it changes, by section. It follows
playback (highlights the sounding verse and keeps it in view), honors transport and capo, and is written as PDF,
plain text or ChordPro, or printed. Without lyrics, it shows the chords per bar. The calculations live in
`zapada.chords.sheet`; the drawing, in `chord_sheet_paint`."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QMarginsF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPageLayout, QPageSize, QPainter, QPaintEvent
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from zapada.app.dialogs.chord_sheet_paint import (
    FOOTER_TEXT,
    SheetLayout,
    SheetPalette,
    SheetRow,
    page_breaks,
    paint_rows,
    row_at_line,
)
from zapada.app.dialogs.export_common import safe_file_stem
from zapada.app.dialogs.file_folders import FileKind, ask_save_file
from zapada.app.mixer.section_names import section_text
from zapada.app.settings import AppSettings
from zapada.app.ui import theme
from zapada.app.ui.controls import ChipButton, SegmentedControl, Stepper
from zapada.app.ui.live_text import Text, bind_call, translate
from zapada.app.ui.panel_widgets import make_button
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.viewers.score.key_names import key_display_name
from zapada.chords.document import ChordSegment
from zapada.chords.sheet import ChordOptions, SheetSection, build_sheet, line_index_at, sheet_to_chordpro, sheet_to_text
from zapada.lyrics.timeline import LyricLine
from zapada.score.harmony import Key
from zapada.structure.document import Section
from zapada.works.view_state import DEFAULT_CHORD_STYLE, MAX_CAPO_FRET

FOLLOW_INTERVAL_MS = 100
CANVAS_MARGIN = 24
SHEET_FONT_SIZE = 17
PRINT_FONT_SIZE = 15
PRINT_MARGIN_MM = 15.0
MIN_CANVAS_WIDTH = 480
SCREEN_PALETTE = SheetPalette(theme.BACKGROUND, theme.TEXT, theme.ACCENT, theme.TEXT_MUTED, theme.TEXT_FAINT,
                              theme.ACCENT_SOFT)
PAPER_PALETTE = SheetPalette(QColor("#ffffff"), QColor("#111111"), QColor("#a35c00"), QColor("#444444"),
                             QColor("#777777"), QColor(0, 0, 0, 0))


@dataclass(frozen=True)
class SheetSource:
    """What the sheet needs from the work: title, lyrics, chords (the general level, and the expanded one), sections,
    bar grid and key of the audio."""

    title: str = ""
    lyric_lines: Sequence[LyricLine] = ()
    chords: Sequence[ChordSegment] = ()
    sections: Sequence[Section] = ()
    bar_starts: Sequence[float] = ()
    key: Key | None = None
    expanded: Sequence[ChordSegment] = ()

    def chords_of(self, is_expanded: bool) -> Sequence[ChordSegment]:
        """The chords of the level shown: the general ones, or the expanded ones when asked for and there are any."""
        return self.expanded if is_expanded and self.expanded else self.chords


class SheetCanvas(QWidget):
    """The sheet painted on screen; it lays out the rows for its width and gives the scroll area its height."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sheet_layout: SheetLayout | None = None
        self.make_layout: Callable[[float], SheetLayout] | None = None
        self.playing_line: tuple[int, int] | None = None

    def refresh(self) -> None:
        """Rebuilds the rows (the sheet or its style changed) and the height."""
        if self.make_layout is None:
            return
        self.sheet_layout = self.make_layout(max(MIN_CANVAS_WIDTH, self.width()) - 2 * CANVAS_MARGIN)
        self.setMinimumHeight(round(self.sheet_layout.height + 2 * CANVAS_MARGIN))
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.sheet_layout is not None and abs(self.sheet_layout.width + 2 * CANVAS_MARGIN - self.width()) > 1:
            self.refresh()

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), SCREEN_PALETTE.background)
        if self.sheet_layout is not None:
            paint_rows(painter, self.sheet_layout, SCREEN_PALETTE, CANVAS_MARGIN, CANVAS_MARGIN,
                       self.sheet_layout.rows, self.playing_line)

    def row_of_line(self, line: tuple[int, int]) -> SheetRow | None:
        return None if self.sheet_layout is None else row_at_line(self.sheet_layout, line)


class ChordSheetDialog(QDialog):
    """Non-modal window with the work's sheet open. It emits `style_chosen(style, is_simplified)` when the user
    changes how chords are written and `level_chosen(is_expanded)` when they switch between the general and the
    expanded chords, so the rest of the app shows them the same way, and `capo_chosen(fret)` when the work's capo
    changes. `analyze_requested` asks to read the chords from the audio from the empty state."""

    style_chosen = Signal(str, bool)
    level_chosen = Signal(bool)
    capo_chosen = Signal(int)
    analyze_requested = Signal()

    def __init__(self, settings: AppSettings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.setObjectName("ChordSheetDialog")
        self.setModal(False)
        self.source = SheetSource()
        self.sheet: list[SheetSection] = []
        self.semitones = 0
        self.capo = 0
        self.style = DEFAULT_CHORD_STYLE
        self.is_simplified = False
        self.is_expanded = False
        self.position_provider: Callable[[], float] | None = None
        self.playing_line: tuple[int, int] | None = None
        self.last_error = ""
        self._timer = QTimer(self)
        self._timer.setInterval(FOLLOW_INTERVAL_MS)
        self._timer.timeout.connect(self.follow_playback)
        self._build_ui()
        bind_call(self, self._apply_texts)
        self.resize(760, 640)

    def _build_ui(self) -> None:
        self.title_label = QLabel()
        self.title_label.setObjectName("SheetTitle")
        self.title_label.setFont(theme.ui_font(theme.FONT_SIZE_TITLE, QFont.Weight.DemiBold))
        self.transpose_label = QLabel()
        self.transpose_label.setObjectName("Caption")
        self.empty_label = QLabel()
        self.empty_label.setObjectName("Caption")
        self.empty_label.setWordWrap(True)
        self.analyze_button = make_button(lambda: translate("ChordSheet", "Read the chords from the audio"),
                                          icon_name="ph.music-notes", variant="primary")
        self.analyze_button.setObjectName("SheetAnalyze")
        self.analyze_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.analyze_button.clicked.connect(self.analyze_requested)
        self.status_label = QLabel()
        self.status_label.setObjectName("Caption")
        self.status_label.setWordWrap(True)
        self.capo_stepper = Stepper(lambda: translate("ChordSheet", "Capo one fret lower"),
                                    lambda: translate("ChordSheet", "Capo one fret higher"))
        self.capo_stepper.setObjectName("SheetCapo")
        bind_call(self.capo_stepper, lambda: self.capo_stepper.set_caption(translate("ChordSheet", "Capo")))
        self.capo_stepper.step_requested.connect(lambda step: self.set_capo(self.capo + step))
        enable_reset_on_right_click(self.capo_stepper, lambda: self.set_capo(0),
                                    lambda: translate("ChordSheet", "none"))
        self.capo_stepper.set_value_text(translate("ChordSheet", "No capo"), True)
        self.style_control = SegmentedControl()
        self.style_control.setObjectName("SheetStyle")
        self.style_control.add_option("names", lambda: translate("ChordControls", "Names"),
                                      lambda: translate("ChordControls", "Chord names (Am)"))
        self.style_control.add_option("degrees", lambda: translate("ChordControls", "Degrees"),
                                      lambda: translate("ChordControls", "Roman numerals in the key (vi)"))
        self.style_control.add_option("both", lambda: translate("ChordControls", "Both"),
                                      lambda: translate("ChordControls", "Name and degree (Am · vi)"))
        self.style_control.set_current(DEFAULT_CHORD_STYLE)
        self.style_control.selected.connect(self._on_style_selected)
        enable_reset_on_right_click(self.style_control, lambda: self.choose_style(DEFAULT_CHORD_STYLE),
                                    lambda: translate("ChordControls", "Names"))
        self.simplified_check = ChipButton(lambda: translate("ChordControls", "Simplify"),
                                           tooltip=lambda: translate("ChordControls", "Reduce each chord to its triad"),
                                           is_checkable=True)
        self.simplified_check.setObjectName("SheetSimplified")
        self.simplified_check.clicked.connect(self._on_simplified_clicked)
        enable_reset_on_right_click(self.simplified_check, lambda: self.set_simplified(False),
                                    lambda: translate("ChordControls", "off"))
        self.expanded_check = ChipButton(lambda: translate("ChordControls", "Expanded"),
                                         tooltip=lambda: translate(
                                             "ChordControls",
                                             "Show the extensions, alterations and passing chords as they sound"),
                                         is_checkable=True)
        self.expanded_check.setObjectName("SheetExpanded")
        self.expanded_check.clicked.connect(self._on_expanded_clicked)
        enable_reset_on_right_click(self.expanded_check, lambda: self.set_expanded(False),
                                    lambda: translate("ChordControls", "off"))
        self.pdf_button = self._button("SheetExportPdf", self.choose_pdf_file,
                                       lambda: translate("ChordSheet", "Export PDF"),
                                       lambda: translate("ChordSheet", "Write the sheet as a PDF"), "ph.file-pdf")
        self.text_button = self._button("SheetExportText", self.choose_text_file,
                                        lambda: translate("ChordSheet", "Export text"),
                                        lambda: translate("ChordSheet",
                                                          "Write the sheet as plain text, chords over the lyrics"),
                                        "ph.file-text")
        self.chordpro_button = self._button("SheetExportChordPro", self.choose_chordpro_file,
                                            lambda: translate("ChordSheet", "Export ChordPro"),
                                            lambda: translate("ChordSheet", "Write the sheet as a ChordPro file"),
                                            "ph.export")
        self.print_button = self._button("SheetPrint", self.print_sheet,
                                       lambda: translate("ChordSheet", "Print"),
                                       lambda: translate("ChordSheet", "Print the sheet"), "ph.printer")
        self.canvas = SheetCanvas()
        self.canvas.make_layout = self._make_layout
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.setWidget(self.canvas)
        options = QHBoxLayout()
        options.setSpacing(theme.SPACE_3)
        for widget in (self.capo_stepper, self.style_control, self.simplified_check, self.expanded_check):
            options.addWidget(widget)
        options.addStretch(1)
        options.addWidget(self.transpose_label)
        exports = QHBoxLayout()
        exports.setSpacing(theme.SPACE_2)
        for button in (self.pdf_button, self.text_button, self.chordpro_button, self.print_button):
            exports.addWidget(button)
        exports.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_4, theme.SPACE_4, theme.SPACE_4, theme.SPACE_3)
        layout.setSpacing(theme.SPACE_3)
        layout.addWidget(self.title_label)
        layout.addLayout(options)
        layout.addWidget(self.empty_label)
        layout.addWidget(self.analyze_button, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.scroll, 1)
        layout.addWidget(self.status_label)
        layout.addLayout(exports)

    def _button(self, name: str, handler: Callable[[], None], text: Text, tooltip: Text,
                icon_name: str) -> QPushButton:
        button = make_button(text, tooltip, icon_name, "ghost")
        button.setObjectName(name)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.clicked.connect(lambda _checked=False: handler())
        return button

    def _apply_texts(self) -> None:
        self.setWindowTitle(translate("ChordSheet", "Chord sheet"))
        self.empty_label.setText(translate("ChordSheet", "There are no chords yet."))
        self._refresh_header()

    # Contenido ---------------------------------------------------------------------------------------------------
    def set_source(self, source: SheetSource) -> None:
        """The sheet of another work, or the same one with new chords, sections or lyrics."""
        self.source = source
        self._build_sheet()

    def _build_sheet(self) -> None:
        source = self.source
        self.sheet = build_sheet(source.lyric_lines, source.chords_of(self.is_expanded), source.sections,
                                 source.bar_starts)
        self.playing_line = None
        self.canvas.playing_line = None
        self._refresh_header()
        self.canvas.refresh()

    def chord_options(self) -> ChordOptions:
        return ChordOptions(self.source.key, self.semitones, self.capo, self.style, self.is_simplified)

    def set_transpose(self, semitones: int) -> None:
        self.semitones = semitones
        self._refresh_header()
        self.canvas.refresh()

    def set_capo(self, fret: int) -> None:
        """The user picks the capo: it is written on the sheet and reported so it is saved with the work."""
        self.show_capo(fret)
        self.capo_chosen.emit(self.capo)

    def show_capo(self, fret: int) -> None:
        """Takes the work's capo without reporting back."""
        self.capo = max(0, min(MAX_CAPO_FRET, fret))
        self.capo_stepper.set_value_text(str(self.capo) if self.capo else translate("ChordSheet", "No capo"),
                                         self.capo == 0)
        self.canvas.refresh()

    def show_style(self, style: str, is_simplified: bool) -> None:
        """Takes the Notes view style without reporting back."""
        self.style, self.is_simplified = style, is_simplified
        self.style_control.set_current(style)
        self.simplified_check.setChecked(is_simplified)
        self.canvas.refresh()

    def show_level(self, is_expanded: bool) -> None:
        """Takes the level the rest of the app shows (general or expanded) without reporting back."""
        self.expanded_check.setChecked(is_expanded)
        if is_expanded != self.is_expanded:
            self.is_expanded = is_expanded
            self._build_sheet()

    def set_expanded(self, is_expanded: bool) -> None:
        self.expanded_check.setChecked(is_expanded)
        self._on_expanded_clicked()

    def _on_expanded_clicked(self) -> None:
        self.show_level(self.expanded_check.isChecked())
        self.level_chosen.emit(self.is_expanded)

    def choose_style(self, style: str) -> None:
        self.style_control.set_current(style)
        self._on_style_selected(style)

    def set_simplified(self, is_simplified: bool) -> None:
        self.simplified_check.setChecked(is_simplified)
        self._on_simplified_clicked()

    def _on_style_selected(self, style: str) -> None:
        self.style = style
        self.canvas.refresh()
        self.style_chosen.emit(self.style, self.is_simplified)

    def _on_simplified_clicked(self) -> None:
        self.is_simplified = self.simplified_check.isChecked()
        self.canvas.refresh()
        self.style_chosen.emit(self.style, self.is_simplified)

    def _refresh_header(self) -> None:
        self.title_label.setText(self.source.title or translate("ChordSheet", "Chord sheet"))
        transposed = translate("ChordSheet", "Transposed {semitones} semitones", None, abs(self.semitones))
        self.transpose_label.setText(transposed.format(semitones=f"{self.semitones:+d}") if self.semitones else "")
        has_content = bool(self.sheet)
        self.expanded_check.setVisible(bool(self.source.expanded))
        self.empty_label.setVisible(not has_content)
        self.analyze_button.setVisible(not has_content)
        for button in (self.pdf_button, self.text_button, self.chordpro_button, self.print_button):
            button.setEnabled(has_content)

    def _make_layout(self, width: float, font_size: int = SHEET_FONT_SIZE, footer: str = "") -> SheetLayout:
        return SheetLayout(self.sheet, self.chord_options(), section_text, self.source.title, self._capo_label(),
                           width, theme.ui_font(font_size), key_display_name, footer)

    def _capo_label(self) -> str:
        return translate("ChordSheet", "Capo {fret}").format(fret=self.capo)

    # Follow playback --------------------------------------------------------------------------------------------------
    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._timer.start()
        self.canvas.refresh()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def follow_playback(self) -> None:
        """Highlights the sounding verse and, when it changes, scrolls it into view."""
        if self.position_provider is None or not self.sheet:
            return
        line = line_index_at(self.sheet, self.position_provider())
        if line == self.playing_line:
            return
        self.playing_line = line
        self.canvas.playing_line = line
        self.canvas.update()
        row = None if line is None else self.canvas.row_of_line(line)
        if row is not None:
            self.scroll.ensureVisible(0, round(CANVAS_MARGIN + row.top + row.height), 0, self.scroll.height() // 3)

    # Write and print --------------------------------------------------------------------------------------------------
    def text_of_sheet(self) -> str:
        return sheet_to_text(self.sheet, self.chord_options(), section_text, self.source.title, self._capo_label(),
                             key_display_name, FOOTER_TEXT)

    def chordpro_of_sheet(self) -> str:
        return sheet_to_chordpro(self.sheet, self.chord_options(), section_text, self.source.title)

    def export_text(self, path: Path) -> None:
        path.write_text(self.text_of_sheet(), encoding="utf-8")

    def export_chordpro(self, path: Path) -> None:
        path.write_text(self.chordpro_of_sheet(), encoding="utf-8")

    def export_pdf(self, path: Path) -> None:
        printer = QPrinter(QPrinter.PrinterMode.ScreenResolution)
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(str(path))
        self.print_to(printer)

    def print_to(self, printer: QPrinter) -> None:
        """Paints the sheet on the pages of `printer`, in black on paper; a chord row is never separated from the
        lyrics line below it."""
        printer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
        printer.setPageMargins(QMarginsF(PRINT_MARGIN_MM, PRINT_MARGIN_MM, PRINT_MARGIN_MM, PRINT_MARGIN_MM),
                               QPageLayout.Unit.Millimeter)
        painter = QPainter(printer)
        if not painter.isActive():
            raise OSError(f"Could not write {printer.outputFileName() or 'the printer output'}")
        try:
            page = printer.pageRect(QPrinter.Unit.DevicePixel)
            sheet_layout = self._make_layout(page.width(), PRINT_FONT_SIZE, FOOTER_TEXT)
            for number, (start, end) in enumerate(page_breaks(sheet_layout, page.height())):
                if number:
                    printer.newPage()
                rows = [row for row in sheet_layout.rows if start - 1e-6 <= row.top < end - 1e-6]
                paint_rows(painter, sheet_layout, PAPER_PALETTE, 0.0, 0.0, rows, y_offset=start)
        finally:
            painter.end()

    def print_sheet(self) -> None:
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        if QPrintDialog(printer, self).exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self.print_to(printer)
        except OSError as error:
            self.last_error = translate("ChordSheet", "Could not print: {error}").format(error=error)
            self.status_label.setText(self.last_error)

    def choose_pdf_file(self) -> None:
        self._export_with(translate("ChordSheet", "Export PDF"), translate("ChordSheet", "PDF (*.pdf)"), ".pdf",
                          self.export_pdf)

    def choose_text_file(self) -> None:
        self._export_with(translate("ChordSheet", "Export text"), translate("ChordSheet", "Text (*.txt)"), ".txt",
                          self.export_text)

    def choose_chordpro_file(self) -> None:
        self._export_with(translate("ChordSheet", "Export ChordPro"), translate("ChordSheet", "ChordPro (*.cho)"),
                          ".cho", self.export_chordpro)

    def _export_with(self, caption: str, name_filter: str, suffix: str, write: Callable[[Path], None]) -> None:
        path = ask_save_file(self, self.settings, FileKind.DOCUMENT, caption,
                             safe_file_stem(self.source.title, "chords") + suffix, name_filter)
        if path is None:
            return
        if not path.suffix:
            path = path.with_suffix(suffix)
        try:
            write(path)
        except OSError as error:
            self.last_error = translate("ChordSheet", "Could not write {file}: {error}").format(file=path.name,
                                                                                               error=error)
            self.status_label.setText(self.last_error)
            return
        self.last_error = ""
        self.status_label.setText(translate("ChordSheet", "Saved {file}").format(file=path.name))
