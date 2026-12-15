"""The caret that opens and closes a family of tracks in a selector (Play along, Export audio): right when closed,
down when open."""
from __future__ import annotations

from PySide6.QtWidgets import QWidget

from zapada.app.ui import theme
from zapada.app.ui.controls import IconButton
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import Text

CARET_SIZE = 20


class ExpandCaret(IconButton):
    """Checkable caret: checked is open."""

    def __init__(self, tooltip: Text, is_open: bool = False, parent: QWidget | None = None) -> None:
        super().__init__("", tooltip, is_checkable=True, size=CARET_SIZE, parent=parent)
        self.setObjectName("ExpandButton")
        self.setChecked(is_open)
        self.toggled.connect(lambda _checked: self._refresh_icon())
        self._refresh_icon()

    def _refresh_icon(self) -> None:
        name = "ph.caret-down" if self.isChecked() else "ph.caret-right"
        self.setIcon(icon(name, theme.TEXT_MUTED, theme.TEXT, theme.TEXT))
