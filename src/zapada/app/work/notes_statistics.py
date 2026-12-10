"""Statistics bar at the foot of the notes panel: source, number of notes, split by hand, pitch range and duration of
the chosen source (and, when comparing, the same in compact form for the second one). The status messages of the notes
(loading, no notes, error) live in the same place, on the left."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QPointF, QSize, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget

from zapada.app.ui import theme
from zapada.app.ui.controls import ElidedLabel
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import Text, on_language_change
from zapada.app.viewers.note_index import HAND_LEFT, HAND_RIGHT, HAND_UNKNOWN

NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
DOT_SIZE = 8
BAR_HEIGHT = 28
ICON_SIZE = 14


def pitch_name(pitch: int) -> str:
    """Name of a MIDI pitch with the scientific octave: 60 is C4, 21 is A0."""
    return f"{NOTE_NAMES[pitch % 12]}{pitch // 12 - 1}"


def format_duration(seconds: float) -> str:
    total = round(seconds)
    minutes, remainder = divmod(total, 60)
    return f"{minutes}:{remainder:02d}"


@dataclass(frozen=True)
class SourceStatistics:
    """What the bar shows of a note source."""

    name: str
    color: QColor
    total: int
    left: int
    right: int
    unassigned: int
    lowest_pitch: int | None
    highest_pitch: int | None
    duration: float


def compute_statistics(name: str, color: QColor, starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray,
                       hands: np.ndarray, transpose: int = 0) -> SourceStatistics:
    """Counts, splits by hand and measures the range (already transposed `transpose` semitones, as it sounds) and the
    duration (from the first start to the last end)."""
    total = len(starts)
    if total == 0:
        return SourceStatistics(name, color, 0, 0, 0, 0, None, None, 0.0)
    return SourceStatistics(
        name=name, color=color, total=total,
        left=int(np.count_nonzero(hands == HAND_LEFT)), right=int(np.count_nonzero(hands == HAND_RIGHT)),
        unassigned=int(np.count_nonzero(hands == HAND_UNKNOWN)),
        lowest_pitch=int(pitches.min()) + transpose, highest_pitch=int(pitches.max()) + transpose,
        duration=float(ends.max() - starts.min()),
    )


class ColorDot(QWidget):
    """Color dot: the source or the hand the number next to it belongs to."""

    def __init__(self, color: QColor, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = color
        self.setFixedSize(DOT_SIZE, DOT_SIZE)

    def set_color(self, color: QColor) -> None:
        self._color = color
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._color)
        painter.drawEllipse(QPointF(DOT_SIZE / 2, DOT_SIZE / 2), DOT_SIZE / 2, DOT_SIZE / 2)
        painter.end()


class Separator(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StatisticsSeparator")
        self.setFixedSize(1, 12)


def make_statistics_caption(parent: QWidget | None = None) -> QLabel:
    label = QLabel(parent)
    label.setObjectName("Caption")
    return label


class IconCaption(QWidget):
    """Small icon followed by a Caption text."""

    def __init__(self, icon_name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_1)
        self._icon = QLabel()
        self._icon.setPixmap(icon(icon_name).pixmap(QSize(ICON_SIZE, ICON_SIZE)))
        self.label = make_statistics_caption()
        layout.addWidget(self._icon)
        layout.addWidget(self.label)

    def setText(self, text: str) -> None:
        self.label.setText(text)


class DotCaption(QWidget):
    """Color dot followed by a Caption text."""

    def __init__(self, color: QColor, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_1 + 2)
        self.dot = ColorDot(color)
        self.label = make_statistics_caption()
        layout.addWidget(self.dot)
        layout.addWidget(self.label)

    def setText(self, text: str) -> None:
        self.label.setText(text)


class SourceStatisticsRow(QWidget):
    """The statistics of a source in a row. The main one carries everything; the second one (compare), only name and
    count."""

    def __init__(self, is_compact: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._is_compact = is_compact
        self._statistics: SourceStatistics | None = None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_3)
        self.source = DotCaption(theme.ACCENT)
        self.total = IconCaption("ph.music-notes")
        self.left = DotCaption(theme.LEFT_HAND)
        self.right = DotCaption(theme.RIGHT_HAND)
        self.unassigned = DotCaption(theme.TEXT_FAINT)
        self.range = IconCaption("ph.arrows-out-line-vertical")
        self.duration = IconCaption("ph.clock")
        self.separators = [Separator() for _ in range(3)]
        layout.addWidget(self.source)
        if is_compact:
            layout.addWidget(self.total)
        else:
            layout.addWidget(self.separators[0])
            layout.addWidget(self.total)
            for widget in (self.left, self.right, self.unassigned):
                layout.addWidget(widget)
            layout.addWidget(self.separators[1])
            layout.addWidget(self.range)
            layout.addWidget(self.separators[2])
            layout.addWidget(self.duration)
        on_language_change(self, self._render)

    def set_statistics(self, statistics: SourceStatistics) -> None:
        self._statistics = statistics
        self._render()

    def _render(self) -> None:
        statistics = self._statistics
        if statistics is None:
            return
        self.source.dot.set_color(statistics.color)
        self.source.setText(statistics.name)
        self.total.setText(self.tr("{count} note").format(count=statistics.total) if statistics.total == 1
                           else self.tr("{count} notes").format(count=statistics.total))
        self.total.setToolTip(self.tr("Notes in {source}").format(source=statistics.name))
        if self._is_compact:
            return
        has_hands = statistics.left + statistics.right > 0
        for widget in (self.left, self.right, self.separators[1]):
            widget.setVisible(has_hands)
        self.unassigned.setVisible(has_hands and statistics.unassigned > 0)
        self.left.setText(self.tr("Left {count}").format(count=statistics.left))
        self.left.setToolTip(self.tr("Notes played by the left hand"))
        self.right.setText(self.tr("Right {count}").format(count=statistics.right))
        self.right.setToolTip(self.tr("Notes played by the right hand"))
        self.unassigned.setText(self.tr("No hand {count}").format(count=statistics.unassigned))
        self.unassigned.setToolTip(self.tr("Notes without an assigned hand"))
        has_notes = statistics.total > 0
        for widget in (self.range, self.duration, self.separators[2]):
            widget.setVisible(has_notes)
        if has_notes:
            self.range.setText(self.tr("{lowest} to {highest}").format(
                lowest=pitch_name(statistics.lowest_pitch), highest=pitch_name(statistics.highest_pitch)))
            self.range.setToolTip(self.tr("Lowest and highest note"))
            self.duration.setText(format_duration(statistics.duration))
            self.duration.setToolTip(self.tr("Duration of the notes"))


class NotesStatisticsBar(QFrame):
    """Thin bar under the piano roll. It shows either a status message or the statistics of the sources."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("NotesStatistics")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self._message: Text = ""
        self._is_message = True
        self.message_label = ElidedLabel()
        self.message_label.setObjectName("StatisticsMessage")
        self.message_label.setMinimumWidth(0)
        self.primary = SourceStatisticsRow(is_compact=False)
        self.secondary = SourceStatisticsRow(is_compact=True)
        self.secondary_separator = Separator()
        self.statistics_area = QWidget()
        area_layout = QHBoxLayout(self.statistics_area)
        area_layout.setContentsMargins(0, 0, 0, 0)
        area_layout.setSpacing(theme.SPACE_3)
        area_layout.addWidget(self.primary)
        area_layout.addWidget(self.secondary_separator)
        area_layout.addWidget(self.secondary)
        area_layout.addStretch(1)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_3, 0, theme.SPACE_3, 0)
        layout.setSpacing(0)
        layout.addWidget(self.message_label, 1)
        layout.addWidget(self.statistics_area, 1)
        self.setFixedHeight(BAR_HEIGHT)
        self.set_message("")
        on_language_change(self, self._apply_message)

    def set_message(self, text: Text, tone: str = "") -> None:
        """Status of the notes instead of the statistics; tone "danger" for an error. A function rebuilds the text in the
        current language when it changes."""
        self._message = text
        self.message_label.setProperty("tone", tone)
        self.message_label.style().unpolish(self.message_label)
        self.message_label.style().polish(self.message_label)
        self._apply_message()
        self._show_message(True)
        self.secondary.setVisible(False)
        self.secondary_separator.setVisible(False)

    def _apply_message(self) -> None:
        self.message_label.setText(self._message() if callable(self._message) else self._message)

    def set_statistics(self, statistics: list[SourceStatistics]) -> None:
        """The ones of the main source and, if there is one, of the second."""
        if not statistics:
            return
        self._show_message(False)
        self.primary.set_statistics(statistics[0])
        has_second = len(statistics) > 1
        if has_second:
            self.secondary.set_statistics(statistics[1])
        self.secondary.setVisible(has_second)
        self.secondary_separator.setVisible(has_second)

    def _show_message(self, is_message: bool) -> None:
        self._is_message = is_message
        self.message_label.setVisible(is_message)
        self.statistics_area.setVisible(not is_message)

    def shows_message(self) -> bool:
        return self._is_message
