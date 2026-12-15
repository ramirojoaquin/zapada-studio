"""The boundary between the parts a viewer draws itself (the string viewers' fingerboard and lane, the fingering
panel and its lane, the drum kit and its lanes). They are not widgets, so there is no splitter: the viewer says where
its boundary is (`part_spot`) and the stage puts a `ResizeHandle` over it. Dragging changes a share the viewer keeps
(`part_shares`, by the keys below); without a share the viewer lays out its own default. The stage turns each key into
the one of `works.view_state.PART_SHARE_KEYS` (`stage.part_share_key`)."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtWidgets import QWidget

from zapada.app.ui.resize_handle import ResizeHandle
from zapada.works.view_state import MAX_PART_SHARE, MIN_PART_SHARE

# The boundary of a viewer's lane in Scroll, of its roll or kit in Falling and the width of the drum kit in the lanes.
MAIN_PART, FALLING_PART, KIT_WIDTH_PART = "main", "falling", "kit-width"


@dataclass(frozen=True)
class PartSpot:
    """Where a viewer's boundary is now: its key (`MAIN_PART`, `FALLING_PART` or `KIT_WIDTH_PART`), the axis
    the handle crosses (a vertical handle is a horizontal line, moved up and down), its position along that axis in
    the viewer's coordinates, the positions it can take and how to turn a position into the share to remember."""

    key: str
    orientation: Qt.Orientation
    position: float
    minimum: float
    maximum: float
    share_at: Callable[[float], float]


def clamp_share(share: float) -> float:
    return max(MIN_PART_SHARE, min(MAX_PART_SHARE, share))


class PartSplitScene:
    """What a scene with a draggable boundary adds. Not a widget: it uses update() of its surface."""

    part_shares: Mapping[str, float] = {}

    def set_part_shares(self, shares: Mapping[str, float]) -> None:
        """The shares the person chose (only the keys this viewer has; the others are ignored)."""
        self.part_shares = dict(shares)
        self.update()

    def part_spot(self) -> PartSpot | None:
        """The boundary now, or None when the viewer shows a single part (compact, or with nothing to divide)."""
        return None

    def move_part(self, spot: PartSpot, position: float) -> float:
        """Moves the boundary to `position` (clamped) and returns the share that holds now."""
        share = clamp_share(spot.share_at(max(spot.minimum, min(spot.maximum, position))))
        self.part_shares = {**self.part_shares, spot.key: share}
        self.update()
        return share

    def reset_part(self, key: str) -> None:
        self.part_shares = {name: share for name, share in self.part_shares.items() if name != key}
        self.update()


class PartHandle(QObject):
    """The handle over a canvas viewer that divides its parts (see `PartSpot`): it follows the boundary the scene
    reports, moves it while dragged, resets it with a double click and tells `shares_changed` when the person lets go
    or resets (the stage saves them)."""

    shares_changed = Signal()

    def __init__(self, canvas: QWidget) -> None:
        super().__init__(canvas)
        self.canvas = canvas
        self._spot: PartSpot | None = None
        self._handles: dict[Qt.Orientation, ResizeHandle] = {}
        self._active: ResizeHandle | None = None
        canvas.installEventFilter(self)
        frame_painted = getattr(canvas, "frame_painted", None)
        if frame_painted is not None:
            frame_painted.connect(self.sync)

    def handle(self, orientation: Qt.Orientation) -> ResizeHandle:
        if orientation not in self._handles:
            handle = ResizeHandle(orientation, self.canvas)
            handle.position_requested.connect(self._move)
            handle.released.connect(self.shares_changed)
            handle.reset_requested.connect(self._reset)
            handle.hide()
            self._handles[orientation] = handle
        return self._handles[orientation]

    def visible_handle(self) -> ResizeHandle | None:
        """The handle that shows now (None when the viewer has no boundary to move)."""
        return self._active

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.canvas and event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self.sync()
        return False

    def sync(self) -> None:
        """Puts the handle on the boundary now; hides it if the viewer has none."""
        spot = self.canvas.part_spot()
        self._spot = spot
        active = self.handle(spot.orientation) if spot is not None else None
        for handle in self._handles.values():
            if handle is not active:
                handle.hide()
        self._active = active
        if spot is None or active is None or active.is_dragged:
            return
        length = self.canvas.height() if spot.orientation == Qt.Orientation.Horizontal else self.canvas.width()
        if not active.isVisible() or round(active.position()) != round(spot.position):
            active.place(spot.position, length)

    def _move(self, position: float) -> None:
        if self._spot is None or self._active is None:
            return
        self.canvas.move_part(self._spot, position)
        spot = self.canvas.part_spot()
        if spot is not None and spot.key == self._spot.key:
            self._spot = spot
            length = self.canvas.height() if spot.orientation == Qt.Orientation.Horizontal else self.canvas.width()
            self._active.place(spot.position, length)

    def _reset(self) -> None:
        if self._spot is not None:
            self.canvas.reset_part(self._spot.key)
            self.sync()
            self.shares_changed.emit()
