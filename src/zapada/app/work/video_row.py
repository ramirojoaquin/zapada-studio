"""The top row of the work area: the multitrack and the video side by side in a horizontal splitter. The video takes the
width of its aspect ratio at the height of the row (at most half of the row) until the person moves the handle; then
it keeps that share of the row's width. Below `STACK_WIDTH` the row does not fit both and the video stacks above the
multitrack, with the width of the row and at most half of its height; that arrangement is never remembered."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QWidget

from zapada.app.ui.resize_handle import ThemedSplitter, resize_cursor

# The maximum height of a widget in Qt (QWIDGETSIZE_MAX, which PySide6 does not export).
QWIDGET_MAX_SIZE = (1 << 24) - 1
# The multitrack keeps at least this width beside the video (its lane headers and a stretch of the timeline).
MIN_LEAD_WIDTH = 640
MIN_VIDEO_WIDTH = 220
# Under this width of the row (the two minimums and the handle) the video goes above the multitrack.
STACK_WIDTH = MIN_LEAD_WIDTH + MIN_VIDEO_WIDTH + 12
# The most the video takes of the row's width, or of its height when stacked, while the person has not moved it.
MAX_DEFAULT_VIDEO_SHARE = 0.5
DEFAULT_ASPECT_RATIO = 16 / 9


class VideoRow(ThemedSplitter):
    """The video and, before it, the multitrack (`set_lead`). `width_share_changed` says the person moved the handle
    or reset it (a double click), side by side only."""

    width_share_changed = Signal()

    def __init__(self, video: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.video = video
        self.lead: QWidget | None = None
        self.aspect_ratio = DEFAULT_ASPECT_RATIO
        self.width_share: float | None = None
        self._is_fitting = False
        self.addWidget(video)
        self.splitterMoved.connect(self._on_moved)
        self.handle_reset_requested.connect(self._reset)

    def set_lead(self, lead: QWidget) -> None:
        self.lead = lead
        self.insertWidget(0, lead)

    def is_stacked(self) -> bool:
        return self.orientation() == Qt.Orientation.Vertical

    def set_aspect_ratio(self, width: int, height: int) -> None:
        self.aspect_ratio = width / height if width > 0 and height > 0 else DEFAULT_ASPECT_RATIO
        self.fit_sizes()

    def set_width_share(self, share: float | None) -> None:
        self.width_share = share
        self.fit_sizes()

    def is_beside(self) -> bool:
        """Both the multitrack and the video are in the row and side by side."""
        return self._has_both() and not self.is_stacked()

    def fit_sizes(self) -> None:
        """Orientation and sizes of the 2 widgets: by the remembered share or, without one, by the video's aspect
        ratio. With only one of them shown, the splitter gives it everything."""
        if not self._has_both():
            return
        self._update_orientation()
        handle = self.handleWidth()
        if self.is_stacked():
            total = self.height() - handle
            video_size = min(round(self.width() / self.aspect_ratio), round(total * MAX_DEFAULT_VIDEO_SHARE))
        else:
            total = self.width() - handle
            if self.width_share is None:
                video_size = min(round(self.height() * self.aspect_ratio), round(total * MAX_DEFAULT_VIDEO_SHARE))
            else:
                video_size = round(total * self.width_share)
            video_size = max(MIN_VIDEO_WIDTH, min(video_size, total - MIN_LEAD_WIDTH))
        self._set_sizes(video_size, total)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.fit_sizes()

    def _has_both(self) -> bool:
        return self.lead is not None and not self.lead.isHidden() and not self.video.isHidden()

    def _update_orientation(self) -> None:
        orientation = Qt.Orientation.Vertical if self.width() < STACK_WIDTH else Qt.Orientation.Horizontal
        if orientation == self.orientation():
            return
        self.setOrientation(orientation)
        self.insertWidget(0, self.video if orientation == Qt.Orientation.Vertical else self.lead)
        for index in range(1, self.count()):
            self.handle(index).setCursor(resize_cursor(orientation))

    def _set_sizes(self, video_size: int, total: int) -> None:
        sizes = [video_size, total - video_size] if self.is_stacked() else [total - video_size, video_size]
        self._is_fitting = True
        try:
            self.setSizes(sizes)
        finally:
            self._is_fitting = False

    def _on_moved(self) -> None:
        if self._is_fitting or not self.is_beside():
            return
        video_size = self.sizes()[1]
        total = max(1, sum(self.sizes()))
        self.width_share = max(MIN_VIDEO_WIDTH, min(video_size, total - MIN_LEAD_WIDTH)) / total
        self.fit_sizes()
        self.width_share_changed.emit()

    def _reset(self, _index: int) -> None:
        if not self.is_beside():
            return
        self.width_share = None
        self.fit_sizes()
        self.width_share_changed.emit()
