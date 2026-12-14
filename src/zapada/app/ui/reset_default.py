"""Right click on a control with a value: returns it to its default through the same path as a user change (signals,
saving and updating playback or the view)."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QWidget

from zapada.app.ui.live_text import Text, on_language_change


def reset_hint(default_text: str = "") -> str:
    """Line appended to the tooltip; with the default value if known."""
    if default_text:
        return QCoreApplication.translate("Reset", "Right click: reset to {value}").format(value=default_text)
    return QCoreApplication.translate("Reset", "Right click: reset")


class ResetOnRightClick(QObject):
    """Event filter that replaces the context menu of the control and all its children with the reset.

    It also maintains the tooltip hint: when the language changes it removes the old one and appends the new one,
    always after each control has rebuilt its own tooltip."""

    def __init__(self, target: QWidget, reset: Callable[[], None], default_text: Text = "") -> None:
        super().__init__(target)
        self._reset = reset
        self._default_text = default_text
        self._hint = ""
        self._widgets = (target, *target.findChildren(QWidget))
        for widget in self._widgets:
            widget.installEventFilter(self)
        self.refresh_hint()
        on_language_change(self, self.refresh_hint)

    def covers(self, widget: QWidget) -> bool:
        """Whether the hint is kept on the tooltip of `widget`."""
        return widget in self._widgets

    def refresh_hint(self) -> None:
        """Puts the hint back at the end of the tooltip; it also works when the control changed its tooltip on its
        own."""
        default_text = self._default_text() if callable(self._default_text) else self._default_text
        hint = reset_hint(default_text)
        for index, widget in enumerate(self._widgets):
            tooltip = widget.toolTip()
            if self._hint and tooltip.endswith(self._hint):
                tooltip = tooltip[:-len(self._hint)].rstrip("\n")
            if index == 0 or tooltip:
                widget.setToolTip(f"{tooltip}\n{hint}" if tooltip else hint)
        self._hint = hint

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ContextMenu and event.reason() == QContextMenuEvent.Reason.Mouse:
            self._reset()
            return True
        return super().eventFilter(watched, event)


def set_tooltip_keeping_reset_hint(widget: QWidget, text: str) -> None:
    """Rewrites the tooltip of a control with right-click reset: `text` replaces the first line and the reset line
    that `enable_reset_on_right_click` added below it stays."""
    hint_lines = widget.toolTip().split("\n")[1:]
    widget.setToolTip("\n".join([text, *hint_lines]))


def enable_reset_on_right_click(target: QWidget, reset: Callable[[], None],
                                default_text: Text = "") -> ResetOnRightClick:
    """Enables the right-click reset and appends the hint to the tooltip of the control and of the children that
    already have one.

    Call it when the control already has its children and its tooltips."""
    return ResetOnRightClick(target, reset, default_text)
