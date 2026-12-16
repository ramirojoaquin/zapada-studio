"""The row headers of a viewer with one row per instrument (the lanes of the drum kit and of the percussion): over the
label column the canvas draws (each row's icon and name), the person drags a row's name up or down to move the row,
and each row whose instrument has a track of its own carries its M and S, the same mixer state as the Tracks panel
(the work view connects `mute_toggled` and `solo_toggled` to the mixer and shows its state with `set_track_states`).

The order is a list of row ids saved per work (`row_order` of the viewer in view.json); `ordered_rows` applies it to
the rows a part has, so a row the list does not name keeps its usual place after the named ones.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QObject, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter
from PySide6.QtWidgets import QToolButton, QWidget

from zapada.app.ui import theme
from zapada.app.ui.live_text import bind_call, bind_text, translate

BUTTON_SIZE = QSize(22, 22)
BUTTON_GAP = 2
EDGE_MARGIN = 4
# The width the M and S of a row take at the right of the label column.
BUTTONS_WIDTH = 2 * BUTTON_SIZE.width() + BUTTON_GAP + 2 * EDGE_MARGIN
DRAG_THRESHOLD = 4.0
DROP_LINE_THICKNESS = 2.0


def ordered_rows(rows: Sequence[str], saved: Sequence[str]) -> tuple[str, ...]:
    """The rows of a part in the saved order: the named ones first, as saved; the rest after them, in their usual
    order."""
    present = set(rows)
    named = [row for row in dict.fromkeys(saved) if row in present]
    return (*named, *(row for row in rows if row not in set(named)))


def moved_order(rows: Sequence[str], row: str, target: int) -> tuple[str, ...]:
    """The rows with `row` moved to the gap `target` (0 is before the first row, len(rows) after the last)."""
    if row not in rows:
        return tuple(rows)
    origin = rows.index(row)
    rest = [each for each in rows if each != row]
    rest.insert(target - (1 if target > origin else 0), row)
    return tuple(rest)


def merged_order(saved: Sequence[str], shown: Sequence[str]) -> tuple[str, ...]:
    """The new saved order after moving rows among those shown: the shown ones in their new order and, after them, the
    ones the list named that this part does not have, so the order of another part is not lost."""
    return (*shown, *(row for row in saved if row not in set(shown)))


@dataclass(frozen=True)
class HeaderRow:
    """A row of the viewer: its id, its rectangle in the canvas and the track of its instrument ("" without one)."""

    id: str
    rect: QRectF
    track: str = ""


def make_letter_button(letter, object_name: str, tooltip) -> QToolButton:
    """The M or S of a row, as in the Tracks panel (same names, so the style and the translations are shared)."""
    button = QToolButton()
    button.setObjectName(object_name)
    button.setCheckable(True)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setFixedSize(BUTTON_SIZE)
    bind_text(button, letter)
    bind_call(button, lambda: button.setToolTip(tooltip()))
    return button


class RowHeaders(QWidget):
    """The layer over a canvas's label column: drag a row's name to move it; M and S of its track. It follows the canvas
    size by itself and the rows with `set_rows`."""

    order_changed = Signal(tuple)
    mute_toggled = Signal(str, bool)
    solo_toggled = Signal(str, bool)

    def __init__(self, canvas: QWidget) -> None:
        super().__init__(canvas)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.rows: tuple[HeaderRow, ...] = ()
        self.buttons: dict[str, tuple[QToolButton, QToolButton]] = {}
        self.track_states: dict[str, tuple[bool, bool]] = {}
        self.available_tracks: frozenset[str] = frozenset()
        self.lock_reasons: dict[str, str] = {}
        self._column = QRectF()
        self._pressed: tuple[str, float] | None = None
        self._drop_gap: int | None = None
        self.hide()

    # Rows.

    def set_rows(self, rows: Sequence[HeaderRow], column: QRectF) -> None:
        """The rows the canvas draws now (empty hides the layer) and its label column, in canvas coordinates."""
        self.rows = tuple(rows)
        self._column = QRectF(column)
        if not self.rows or column.width() <= 0:
            self.hide()
            return
        self.setGeometry(column.toAlignedRect())
        tracks = {row.track for row in self.rows if row.track}
        for track in [track for track in self.buttons if track not in tracks]:
            for button in self.buttons.pop(track):
                button.deleteLater()
        for row in self.rows:
            if row.track and row.track not in self.buttons:
                self.buttons[row.track] = self._make_buttons(row.track)
        self._place_buttons()
        self.show()
        self.raise_()

    def _make_buttons(self, track: str) -> tuple[QToolButton, QToolButton]:
        mute = make_letter_button(lambda: translate("TracksPanel", "M", "mute"), "MuteButton",
                                  lambda: self._mute_tooltip(track))
        solo = make_letter_button(lambda: translate("TracksPanel", "S", "solo"), "SoloButton",
                                  lambda: self._solo_tooltip(track))
        for button in (mute, solo):
            button.setParent(self)
        mute.clicked.connect(lambda is_checked, name=track: self.mute_toggled.emit(name, is_checked))
        solo.clicked.connect(lambda is_checked, name=track: self.solo_toggled.emit(name, is_checked))
        self._show_state(track, mute, solo)
        return mute, solo

    def _place_buttons(self) -> None:
        left = self.width() - BUTTONS_WIDTH + EDGE_MARGIN
        for row in self.rows:
            if not row.track:
                continue
            mute, solo = self.buttons[row.track]
            top = round(row.rect.center().y() - BUTTON_SIZE.height() / 2 - self._column.top())
            fits = row.rect.height() >= BUTTON_SIZE.height()
            mute.move(left, top)
            solo.move(left + BUTTON_SIZE.width() + BUTTON_GAP, top)
            mute.setVisible(fits)
            solo.setVisible(fits)

    def mute_button(self, track: str) -> QToolButton:
        return self.buttons[track][0]

    def solo_button(self, track: str) -> QToolButton:
        return self.buttons[track][1]

    # Mixer state.

    def set_track_states(self, states: dict[str, tuple[bool, bool]], available: frozenset[str],
                         lock_reasons: dict[str, str] | None = None) -> None:
        """M and S of each track (muted, soloed) as the mixer has them; a track the mixer does not have is disabled,
        and so is the M of a track whose sound is inside its group's file (`lock_reasons`, why), as in the Tracks
        panel: its S plays it as MIDI."""
        self.track_states = dict(states)
        self.available_tracks = frozenset(available)
        self.lock_reasons = dict(lock_reasons or {})
        for track, (mute, solo) in self.buttons.items():
            self._show_state(track, mute, solo)

    def _show_state(self, track: str, mute: QToolButton, solo: QToolButton) -> None:
        is_muted, is_soloed = self.track_states.get(track, (False, False))
        for button, is_checked in ((mute, is_muted), (solo, is_soloed)):
            button.blockSignals(True)
            button.setChecked(is_checked)
            button.blockSignals(False)
            is_locked = button is mute and track in self.lock_reasons
            button.setEnabled(track in self.available_tracks and not is_locked)
        mute.setToolTip(self._mute_tooltip(track))
        solo.setToolTip(self._solo_tooltip(track))

    def _mute_tooltip(self, track: str) -> str:
        return self.lock_reasons.get(track) or translate("TracksPanel", "Mute this track")

    def _solo_tooltip(self, track: str) -> str:
        if track in self.lock_reasons:
            return translate("TracksPanel", "Solo: plays this track as MIDI, because its sound is inside its group's")
        return translate("TracksPanel", "Solo: hear only the soloed tracks")

    # Dragging a row.

    def row_at(self, y: float) -> HeaderRow | None:
        canvas_y = y + self._column.top()
        return next((row for row in self.rows if row.rect.top() <= canvas_y < row.rect.bottom()), None)

    def _gap_at(self, y: float) -> int:
        canvas_y = y + self._column.top()
        return sum(1 for row in self.rows if row.rect.center().y() < canvas_y)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        row = self.row_at(event.position().y())
        if event.button() != Qt.MouseButton.LeftButton or row is None:
            super().mousePressEvent(event)
            return
        self._pressed = (row.id, event.position().y())
        self._drop_gap = None

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        y = event.position().y()
        if self._pressed is None:
            self.setCursor(Qt.CursorShape.OpenHandCursor if self.row_at(y) else Qt.CursorShape.ArrowCursor)
            return
        if self._drop_gap is None and abs(y - self._pressed[1]) < DRAG_THRESHOLD:
            return
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        self._drop_gap = self._gap_at(y)
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        pressed, gap = self._pressed, self._drop_gap
        self._pressed, self._drop_gap = None, None
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.update()
        if pressed is None or gap is None:
            return
        shown = tuple(row.id for row in self.rows)
        order = moved_order(shown, pressed[0], gap)
        if order != shown:
            self.order_changed.emit(order)

    def is_dragging(self) -> bool:
        return self._drop_gap is not None

    def paintEvent(self, event) -> None:
        """While a row is dragged, a line marks where it will go."""
        if self._drop_gap is None or not self.rows:
            return
        rows = self.rows
        edge = rows[0].rect.top() if self._drop_gap == 0 else rows[min(self._drop_gap, len(rows)) - 1].rect.bottom()
        painter = QPainter(self)
        painter.fillRect(QRectF(0.0, edge - self._column.top() - DROP_LINE_THICKNESS / 2, self.width(),
                                DROP_LINE_THICKNESS), QColor(theme.ACCENT))
        painter.end()


class RowHeadersFollower(QObject):
    """Asks the canvas for its rows again when its size changes (`refresh` is the canvas's own method)."""

    def __init__(self, canvas: QWidget, refresh) -> None:
        super().__init__(canvas)
        self._refresh = refresh
        canvas.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Resize:
            self._refresh()
        return False
