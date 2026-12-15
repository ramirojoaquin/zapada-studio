"""The bar of full screen: over the transport, the controls of what goes over the video (the viewers, their part,
their viewer and "View as", and the floating keyboard). It appears and hides with the transport."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from zapada.app.player.transport import shortcut_tip as tip
from zapada.app.ui import theme
from zapada.app.ui.controls import ChipButton


class FullscreenBar(QWidget):
    """Chips of full screen: the viewers over the video (on or off), Part, Viewer, View as and the floating
    keyboard."""

    viewer_overlay_toggled = Signal(bool)
    part_requested = Signal()
    viewer_requested = Signal()
    read_as_requested = Signal()
    floating_keyboard_toggled = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("FullscreenBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.overlay_button = ChipButton(lambda: self.tr("Viewer"), "ph.stack",
                                         lambda: self.tr("Show the viewer over the video"), is_checkable=True)
        self.overlay_button.toggled.connect(self.viewer_overlay_toggled)
        self.part_button = ChipButton(lambda: self.tr("Part"), "ph.music-notes", lambda: tip("choose_part"))
        self.part_button.clicked.connect(self.part_requested)
        self.viewer_button = ChipButton(lambda: self.tr("Choose viewer"), "ph.squares-four",
                                        lambda: tip("choose_viewer"))
        self.viewer_button.clicked.connect(self.viewer_requested)
        self.read_as_button = ChipButton(lambda: self.tr("View as"), "ph.swap",
                                         lambda: self.tr("View this part as any instrument (flute, violin, ...)"))
        self.read_as_button.clicked.connect(self.read_as_requested)
        self.floating_button = ChipButton(lambda: self.tr("Floating keyboard"), "ph.picture-in-picture",
                                          lambda: tip("keyboard_placement_floating"), is_checkable=True)
        self.floating_button.toggled.connect(self.floating_keyboard_toggled)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_2, theme.SPACE_1, theme.SPACE_2, theme.SPACE_1)
        layout.setSpacing(theme.SPACE_2)
        for button in (self.overlay_button, self.part_button, self.viewer_button, self.read_as_button,
                       self.floating_button):
            layout.addWidget(button)

    def set_state(self, is_viewer_overlay: bool, is_read_as_available: bool, is_floating_keyboard: bool) -> None:
        """What the chips show, without emitting their signals."""
        for button, is_checked in ((self.overlay_button, is_viewer_overlay),
                                   (self.floating_button, is_floating_keyboard)):
            button.blockSignals(True)
            button.setChecked(is_checked)
            button.blockSignals(False)
        self.read_as_button.setVisible(is_read_as_available)
        self.adjustSize()


class FullscreenControls(QWidget):
    """What floats at the bottom of the video in full screen: the full screen bar and, below it, the transport. The
    work view moves the transport in and out."""

    def __init__(self, bar: FullscreenBar, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("FullscreenControls")
        self.bar = bar
        self.controls_layout = QVBoxLayout(self)
        self.controls_layout.setContentsMargins(0, 0, 0, 0)
        self.controls_layout.setSpacing(theme.SPACE_2)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(bar)
        row.addStretch(1)
        self.controls_layout.addLayout(row)

    def set_transport(self, transport: QWidget | None) -> None:
        """Takes the transport below the bar, or lets it go (None) so the work view puts it back in its place."""
        item = self.controls_layout.itemAt(1)
        if item is not None and item.widget() is not None:
            self.controls_layout.removeWidget(item.widget())
        if transport is not None:
            self.controls_layout.addWidget(transport)
