"""Help of the viewer bars: every selector and toggle says what it does and when to use it, in its tooltip and in the
"?" popover of its bar, which lists the controls the bar has right now with the same explanation."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QFrame, QLabel, QScrollArea, QVBoxLayout, QWidget

from zapada.app.shortcuts import SHORTCUTS_BY_ID, tooltip_with_keys
from zapada.app.ui import theme
from zapada.app.ui.controls import IconButton, SegmentedControl
from zapada.app.ui.live_text import Text, bind_call, resolve_text, translate
from zapada.app.ui.reset_default import ResetOnRightClick

HELP_ENTRY_ATTRIBUTE = "bar_help_entry"
HELP_WIDTH = 380
HELP_MAX_HEIGHT = 420


@dataclass(frozen=True)
class HelpEntry:
    name: Text
    text: Text


def explain(control: QWidget, name: Text, text: Text, action_id: str = "", is_tooltip: bool = True) -> None:
    """Gives `control` its entry in the help of its bar. Its tooltip becomes the explanation (with the keys of
    `action_id`, if it has any); in a group of buttons (SegmentedControl) it is the one of its dropdown, because each
    button has its own. `is_tooltip=False` leaves the tooltip to the caller (one that depends on a state).
    If the control already has its right click reset, the line of it stays in the tooltip."""
    setattr(control, HELP_ENTRY_ATTRIBUTE, HelpEntry(name, text))
    if not is_tooltip:
        return
    spec = SHORTCUTS_BY_ID[action_id] if action_id else None

    target = control.dropdown if isinstance(control, SegmentedControl) else control

    def apply_tooltip() -> None:
        explanation = resolve_text(text)
        target.setToolTip(tooltip_with_keys(explanation, spec) if spec else explanation)
        keep_reset_hint(target)

    bind_call(control, apply_tooltip)


def keep_reset_hint(control: QWidget) -> None:
    """Puts the "Right click: reset" line back on the tooltip of a control that has it, once it was rewritten."""
    widget: QWidget | None = control
    while widget is not None:
        for reset in widget.findChildren(ResetOnRightClick, options=Qt.FindChildOption.FindDirectChildrenOnly):
            if reset.covers(control):
                reset.refresh_hint()
                return
        widget = widget.parentWidget()


def _is_shown_in(control: QWidget, bar: QWidget) -> bool:
    """False if the control, or a container of it up to the bar (or to the More menu), was hidden on purpose."""
    widget: QWidget | None = control
    while widget is not None and widget is not bar and not widget.isWindow():
        if widget.isHidden():
            return False
        widget = widget.parentWidget()
    return True


def collect_entries(bar: QWidget) -> list[HelpEntry]:
    """The entries of the controls the bar has now (also those in its More menu), in the bar's order and without
    repeating a name."""
    controls = [control for control in bar.findChildren(QWidget)
                if hasattr(control, HELP_ENTRY_ATTRIBUTE) and _is_shown_in(control, bar)]

    def position(control: QWidget) -> tuple[int, int, int]:
        if control.window() is not bar.window():
            return (1, 0, 0)
        origin = control.mapTo(bar, QPoint(0, 0))
        return (0, origin.y() // max(1, bar.height() // 2), origin.x())

    entries: list[HelpEntry] = []
    names: set[str] = set()
    for control in sorted(controls, key=position):
        entry: HelpEntry = getattr(control, HELP_ENTRY_ATTRIBUTE)
        name = resolve_text(entry.name)
        if name not in names:
            names.add(name)
            entries.append(entry)
    return entries


class HelpPopover(QFrame):
    """Floating list of the controls of a bar with what each one is for. It is built again each time it opens, so it
    shows the bar as it is then (the controls that are hidden are not listed)."""

    def __init__(self, bar: QWidget) -> None:
        super().__init__(bar, Qt.WindowType.Popup)
        self.bar = bar
        self.setObjectName("Popover")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedWidth(HELP_WIDTH)
        self.body = QWidget()
        self.rows = QVBoxLayout(self.body)
        self.rows.setContentsMargins(theme.SPACE_3, theme.SPACE_3, theme.SPACE_3, theme.SPACE_3)
        self.rows.setSpacing(2)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.body)
        self.scroll.viewport().setAutoFillBackground(False)
        self.body.setAutoFillBackground(False)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.scroll)

    def rebuild(self) -> None:
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        title = QLabel(self.tr("What each control does"))
        title.setObjectName("Title")
        self.rows.addWidget(title)
        for entry in collect_entries(self.bar):
            name = QLabel(resolve_text(entry.name))
            name.setObjectName("HelpName")
            text = QLabel(resolve_text(entry.text))
            text.setObjectName("HelpText")
            text.setWordWrap(True)
            self.rows.addSpacing(theme.SPACE_2)
            self.rows.addWidget(name)
            self.rows.addWidget(text)
        self.rows.addStretch(1)
        self.body.setFixedWidth(HELP_WIDTH - 2)
        self.scroll.setFixedHeight(min(HELP_MAX_HEIGHT, self.rows.totalHeightForWidth(HELP_WIDTH - 2) + 2))

    def show_below(self, anchor: QWidget) -> None:
        self.rebuild()
        self.adjustSize()
        self.move(anchor.mapToGlobal(QPoint(anchor.width() - self.width(), anchor.height())))
        self.show()


class HelpButton(IconButton):
    """The "?" of a bar: opens the list of what its controls do."""

    def __init__(self, bar: QWidget) -> None:
        super().__init__("ph.question", lambda: translate("HelpButton", "What each control of this bar does"), size=30)
        self.setObjectName("HelpButton")
        self.popover = HelpPopover(bar)
        self.clicked.connect(lambda: self.popover.show_below(self))
