"""The viewer bar standard: the same 6 zones (`bar_layout.Zone`) in every viewer and the multitrack, placed in one
of the 3 layouts (`bar_layout.BarLayout`).

A `ZoneBox` holds the controls of one zone: in a row of the bar they go side by side; in a panel, one below the other
under the zone heading. A zone the layout folds goes into a `ZonePanel` opened by a `FoldChip` that says what it
holds and its state ("Show: Keyboard, Notes"). Nothing is cut and there is no generic More menu: when the bar does not
fit, it first drops the captions, then texts become icons, and in two rows the zones fold one by one, each into a chip
with its name."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import (
    QAbstractButton,
    QBoxLayout,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from zapada.app.ui import theme
from zapada.app.ui.bar_help import explain
from zapada.app.ui.bar_layout import (
    BAR_LAYOUTS,
    DEFAULT_BAR_LAYOUT,
    DEFAULT_THRESHOLDS,
    FOLDABLE_ZONES,
    ZONES,
    BarLayout,
    LayoutThresholds,
    Zone,
    resolve_layout,
)
from zapada.app.ui.compact_bar import CompactBar
from zapada.app.ui.controls import ChipButton, IconButton, SegmentedControl
from zapada.app.ui.live_text import Text, bind_call, bind_text, translate

ZONE_HEADINGS: dict[Zone, Callable[[], str]] = {
    Zone.TRANSCRIPTION: lambda: translate("ZoneBar", "Transcription"),
    Zone.SHOW: lambda: translate("ZoneBar", "Show"),
    Zone.VIEW: lambda: translate("ZoneBar", "View"),
    Zone.SETTINGS: lambda: translate("ZoneBar", "Settings"),
}
ZONE_ICONS = {Zone.TRANSCRIPTION: "ph.music-notes", Zone.SHOW: "ph.eye", Zone.SETTINGS: "ph.sliders-horizontal"}
LAYOUT_LABELS: dict[BarLayout, Callable[[], str]] = {
    BarLayout.AUTOMATIC: lambda: translate("ZoneBar", "Automatic (by the size of the viewer)"),
    BarLayout.TWO_ROWS: lambda: translate("ZoneBar", "Two rows"),
    BarLayout.CHIPS: lambda: translate("ZoneBar", "One row of chips"),
    BarLayout.MINIMAL: lambda: translate("ZoneBar", "Minimal with a settings panel"),
}
# The zone of each control of an options widget (`set_zone`); without it, the zone the widget is added to.
ZONE_PROPERTY = "zone"
# How many of the zone's states a fold chip names before it stops ("Show: Keyboard, Notes, Fingers").
SUMMARY_ITEMS = 3
# The levels every zone bar goes through when it does not fit (see `ZoneBar.apply_compact_level`).
ZONE_BAR_LEVELS = 8
# The deepest level at which a layout still reads whole: without the row captions and with the secondary texts of the
# part shortened, but every chip and choice with its text.
WHOLE_LEVEL = 2


def set_zone[W: QWidget](control: W, zone: Zone) -> W:
    """Marks the zone a control of an options widget goes to in its viewer bar."""
    control.setProperty(ZONE_PROPERTY, zone.value)
    return control


def bar_layout_label(layout: BarLayout | str) -> str:
    return LAYOUT_LABELS[BarLayout(layout)]()


def control_states(control: QWidget) -> list[str]:
    """What a control says it is set to, for the summary of its folded zone: the checked toggles by name, the chosen
    option of a selector and the current entry of a list. Hidden controls say nothing."""
    if control.isHidden():
        return []
    if isinstance(control, SegmentedControl):
        current = control.current()
        return [control.button(current).text()] if current else []
    if isinstance(control, QComboBox):
        return [control.currentText()] if control.currentText() else []
    if isinstance(control, QAbstractButton):
        return [control.text()] if control.isCheckable() and control.isChecked() and control.text() else []
    states: list[str] = []
    for child in control.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly):
        states.extend(control_states(child))
    return states


class ZoneBox(QWidget):
    """The controls of one zone. It hides itself while none of them is shown, and tells (`contents_changed`) when one
    appears or disappears, so the bar refits, and (`state_changed`) when one changes its state, so its fold chip
    updates its summary."""

    contents_changed = Signal()
    state_changed = Signal()

    def __init__(self, zone: Zone, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.zone = zone
        self.setObjectName(f"Zone-{zone.value}")
        self.heading = QLabel()
        self.heading.setObjectName("ZoneHeading")
        if zone in ZONE_HEADINGS:
            bind_text(self.heading, ZONE_HEADINGS[zone])
        self.heading.hide()
        self.box = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(theme.SPACE_2)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(theme.SPACE_1)
        outer.addWidget(self.heading)
        outer.addLayout(self.box)
        self._controls: list[QWidget] = []
        self._told_shown: tuple[bool, ...] = ()
        self.is_vertical = False
        self.hide()

    def add(self, control: QWidget) -> None:
        """A control at the end of the zone; its state changes update the summary of the zone."""
        self.box.addWidget(control)
        self._controls.append(control)
        control.installEventFilter(self)
        self._watch_states(control)
        self._told_shown = self._shown_states()
        self.refresh()

    def _watch_states(self, control: QWidget) -> None:
        for widget in (control, *control.findChildren(QWidget)):
            if isinstance(widget, SegmentedControl):
                widget.selected.connect(self.state_changed)
            elif isinstance(widget, QComboBox):
                widget.currentIndexChanged.connect(self.state_changed)
            elif isinstance(widget, QAbstractButton) and widget.isCheckable():
                widget.toggled.connect(self.state_changed)

    def controls(self) -> list[QWidget]:
        return list(self._controls)

    def has_shown_controls(self) -> bool:
        return any(self._shown_states())

    def _shown_states(self) -> tuple[bool, ...]:
        return tuple(not control.isHidden() for control in self._controls)

    def summary(self) -> str:
        states = [state for control in self._controls for state in control_states(control)]
        return ", ".join(states[:SUMMARY_ITEMS]) + (", ..." if len(states) > SUMMARY_ITEMS else "")

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        # Only a real change is told: Qt may deliver a hide and its show after the bar already put the control back
        # (measuring a level), and telling them would make the bar measure again, endlessly.
        if (event.type() in (QEvent.Type.ShowToParent, QEvent.Type.HideToParent) and watched in self._controls
                and self._shown_states() != self._told_shown):
            self._told_shown = self._shown_states()
            self.refresh()
            self.contents_changed.emit()
        return False

    def refresh(self) -> None:
        """Shown only while it has something to show."""
        is_shown = self.has_shown_controls()
        if self.isHidden() == is_shown:
            self.setVisible(is_shown)

    def set_vertical(self, is_vertical: bool) -> None:
        """In a panel: one control below the other, under the zone heading."""
        self.is_vertical = is_vertical
        self.box.setDirection(QBoxLayout.Direction.TopToBottom if is_vertical else QBoxLayout.Direction.LeftToRight)
        self.box.setAlignment(Qt.AlignmentFlag.AlignLeft if is_vertical else Qt.AlignmentFlag(0))
        self.heading.setVisible(is_vertical and self.zone in ZONE_HEADINGS)


class ZonePanel(QFrame):
    """A floating panel with one or more folded zones, each under its heading."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("Popover")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(theme.SPACE_3, theme.SPACE_2, theme.SPACE_3, theme.SPACE_3)
        self.column.setSpacing(theme.SPACE_3)

    def take(self, box: ZoneBox) -> None:
        box.set_vertical(True)
        self.column.addWidget(box)
        box.refresh()

    def show_below(self, anchor: QWidget) -> None:
        """Opens below the chip, kept inside its bar (and its screen): a panel wider than the room to the right of the
        chip slides left instead of hanging out of the viewer."""
        self.adjustSize()
        width = self.sizeHint().width()
        position = anchor.mapToGlobal(QPoint(0, anchor.height()))
        bar = anchor.parentWidget()
        while bar is not None and not isinstance(bar, ZoneBar):
            bar = bar.parentWidget()
        if bar is not None:
            left = bar.mapToGlobal(QPoint(0, 0)).x()
            position.setX(max(left, min(position.x(), left + bar.width() - width)))
        screen = anchor.screen().availableGeometry() if anchor.screen() is not None else None
        if screen is not None and position.x() + width > screen.right():
            position.setX(max(screen.left(), screen.right() - width))
        self.move(position)
        self.show()


class FoldChip(ChipButton):
    """The chip of a folded zone: its name and, while there is room, its state; a click opens its panel."""

    def __init__(self, name: Text, icon_name: str, panel: ZonePanel, parent: QWidget | None = None) -> None:
        super().__init__("", icon_name, "", parent=parent)
        self.setObjectName("FoldChip")
        self.panel = panel
        self._name = name
        self._summary: Callable[[], str] = lambda: ""
        self.is_summary_shown = True
        self.clicked.connect(lambda: self.panel.show_below(self))
        bind_call(self, self.refresh_text)

    def set_summary(self, summary: Callable[[], str]) -> None:
        self._summary = summary
        self.refresh_text()

    def show_summary(self, is_shown: bool) -> None:
        if is_shown != self.is_summary_shown:
            self.is_summary_shown = is_shown
            self.refresh_text()

    def name(self) -> str:
        return self._name() if callable(self._name) else self._name

    def refresh_text(self) -> None:
        summary = self._summary() if self.is_summary_shown else ""
        text = translate("ZoneBar", "{zone}: {state}").format(zone=self.name(), state=summary) if summary \
            else self.name()
        self.setText(f"{text} ▾")
        self.setToolTip(translate("ZoneBar", "{zone}: {state}").format(zone=self.name(), state=self._summary())
                        if self._summary() else self.name())


class LayoutButton(IconButton):
    """The bar's own setting of its layout: Automatic or one of the 3 fixed ones (the same as in Settings)."""

    layout_chosen = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("ph.layout", lambda: translate("ZoneBar", "Layout of the viewer bars"), size=30,
                         parent=parent)
        self.setObjectName("LayoutButton")
        self.menu = QMenu(self)
        self.menu.setObjectName("BarLayoutMenu")
        group = QActionGroup(self.menu)
        group.setExclusive(True)
        self.actions_by_layout: dict[BarLayout, QAction] = {}
        for layout in BAR_LAYOUTS:
            action = self.menu.addAction("")
            bind_text(action, LAYOUT_LABELS[layout])
            action.setCheckable(True)
            action.setData(layout.value)
            group.addAction(action)
            action.triggered.connect(lambda _checked=False, layout=layout: self.layout_chosen.emit(layout.value))
            self.actions_by_layout[layout] = action
            if layout == BarLayout.AUTOMATIC:
                self.menu.addSeparator()
        self.clicked.connect(lambda: self.menu.popup(self.mapToGlobal(QPoint(0, self.height()))))
        explain(self, lambda: translate("ZoneBar", "Bar layout"),
                lambda: translate("ZoneBar", "How the bars of the viewers are laid out: in 2 rows, in one row of "
                                             "chips, or minimal with a settings panel. Automatic picks by the size of "
                                             "each viewer. It is also in Settings."))

    def set_setting(self, setting: BarLayout) -> None:
        self.actions_by_layout[setting].setChecked(True)


def expanding_spacer() -> QWidget:
    spacer = QWidget()
    spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    spacer.setMinimumWidth(0)
    return spacer


class ZoneBar(CompactBar):
    """A bar with the 6 zones in one of the 3 layouts. Subclasses put their controls in `zones` (with `add_control`)
    and say how their own texts compact (`apply_text_level`); the bar places the zones, folds them and fits."""

    layout_setting_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.zones = {zone: ZoneBox(zone) for zone in ZONES}
        self.panels = {zone: ZonePanel(self) for zone in FOLDABLE_ZONES}
        self.fold_chips = {zone: FoldChip(ZONE_HEADINGS[zone], ZONE_ICONS[zone], self.panels[zone])
                           for zone in FOLDABLE_ZONES}
        self.settings_panel = ZonePanel(self)
        self.settings_chip = FoldChip(lambda: translate("ZoneBar", "Viewer settings"), "ph.sliders-horizontal",
                                      self.settings_panel)
        self.settings_chip.setObjectName("ViewerSettingsChip")
        for zone, chip in self.fold_chips.items():
            chip.set_summary(self.zones[zone].summary)
            chip.setObjectName(f"FoldChip-{zone.value}")
        self.settings_chip.set_summary(lambda: "")
        explain(self.settings_chip, lambda: translate("ZoneBar", "Viewer settings"),
                lambda: translate("ZoneBar", "Opens the transcription, what is shown and the settings of this "
                                             "viewer, one below the other."))
        for zone in FOLDABLE_ZONES:
            explain(self.fold_chips[zone], ZONE_HEADINGS[zone],
                    lambda zone=zone: translate("ZoneBar", "Opens the controls of {zone} of this viewer.").format(
                        zone=ZONE_HEADINGS[zone]().lower()))
        self.layout_button = LayoutButton()
        self.layout_button.layout_chosen.connect(self.layout_setting_requested)
        self.top_caption = QLabel()
        self.top_caption.setObjectName("RowCaption")
        bind_text(self.top_caption, lambda: translate("ZoneBar", "What you see"))
        self.bottom_caption = QLabel()
        self.bottom_caption.setObjectName("RowCaption")
        bind_text(self.bottom_caption, lambda: translate("ZoneBar", "How it looks"))
        self.top_spacer = expanding_spacer()
        self.bottom_spacer = expanding_spacer()
        self.top_row = QHBoxLayout()
        self.top_row.setSpacing(theme.SPACE_2)
        self.second_row = QWidget()
        self.second_row.setObjectName("SecondRow")
        self.bottom_row = QHBoxLayout(self.second_row)
        self.bottom_row.setContentsMargins(0, 0, 0, 0)
        self.bottom_row.setSpacing(theme.SPACE_2)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(theme.SPACE_1)
        self.rows.addLayout(self.top_row)
        self.rows.addWidget(self.second_row)
        self.layout_setting = DEFAULT_BAR_LAYOUT
        self.bar_layout = BarLayout.TWO_ROWS
        # Automatic: the last size of the viewer and the widths this bar needs (measured on its own controls, again
        # whenever they change).
        self._viewer_size: tuple[int, int] | None = None
        self._thresholds: LayoutThresholds | None = None
        self._is_choosing = False
        self.folded: frozenset[Zone] = frozenset()
        self.are_captions_shown = True
        for box in self.zones.values():
            box.contents_changed.connect(self._on_zone_changed)
            box.state_changed.connect(self._on_state_changed)
        # Everything the layouts move around belongs to the bar, placed or not, so it lives as long as the bar.
        for widget in (*self.zones.values(), *self.fold_chips.values(), self.settings_chip, self.top_caption,
                       self.bottom_caption, self.top_spacer, self.bottom_spacer):
            widget.setParent(self)
            widget.hide()
        self.layout_button.set_setting(self.layout_setting)

    # Building.

    def add_control(self, zone: Zone, control: QWidget) -> None:
        self.zones[zone].add(control)

    def finish_zones(self) -> None:
        """Places the zones in the current layout once the subclass filled them."""
        self._arrange(self.bar_layout, frozenset())

    def compact_row(self) -> QVBoxLayout:
        return self.rows

    # Layout.

    def set_layout_setting(self, setting: BarLayout | str) -> None:
        """Automatic or a fixed layout; Automatic needs `fit_viewer` with the viewer size to choose."""
        self.layout_setting = BarLayout(setting) if setting in BAR_LAYOUTS else DEFAULT_BAR_LAYOUT
        self.layout_button.set_setting(self.layout_setting)
        if self.layout_setting != BarLayout.AUTOMATIC:
            self.set_bar_layout(self.layout_setting)

    def fit_viewer(self, width: int, height: int) -> None:
        """The viewer of the bar changed its size: Automatic picks the layout for it."""
        self._viewer_size = (width, height)
        if self.layout_setting == BarLayout.AUTOMATIC:
            self.set_bar_layout(self._chosen_layout())

    def layout_thresholds(self) -> LayoutThresholds:
        """The widths from which this bar reads whole (`WHOLE_LEVEL`) in Two rows and in Chips, measured on its own
        controls; the height of Two rows is the fixed one. Measuring moves the bar through both layouts without
        returning to the event loop (nothing is painted meanwhile) and puts it back as it was."""
        if self._thresholds is None:
            current, level = self.bar_layout, self.compact_level
            widths = {}
            with self.keeping_outer_size():
                for layout in (BarLayout.TWO_ROWS, BarLayout.CHIPS):
                    self.bar_layout = layout
                    widths[layout] = self.width_at_level(WHOLE_LEVEL)
                self.bar_layout = current
                self._is_fitting = True
                try:
                    self._apply_level(level)
                finally:
                    self._is_fitting = False
            self._thresholds = LayoutThresholds(widths[BarLayout.TWO_ROWS], DEFAULT_THRESHOLDS.two_rows_height,
                                                widths[BarLayout.CHIPS])
        return self._thresholds

    def _chosen_layout(self) -> BarLayout:
        """The layout Automatic gives the last viewer size, with the hysteresis of the layout the bar has now."""
        width, height = self._viewer_size or (self.width(), self.height())
        return resolve_layout(self.layout_setting, width, height, self.bar_layout, self.layout_thresholds())

    def set_bar_layout(self, layout: BarLayout) -> None:
        if layout == self.bar_layout:
            return
        self.bar_layout = layout
        with self.keeping_outer_size():
            self._arrange(layout, frozenset())
            self.refresh_compact_minimum()

    def refresh_compact_minimum(self) -> None:
        """What the bar holds changed (a control, a text, the language): the widths of Automatic are measured again
        and, if the viewer now calls for another layout, the bar takes it before fitting its level."""
        self._thresholds = None
        with self.keeping_outer_size():
            if self.layout_setting == BarLayout.AUTOMATIC and self._viewer_size is not None and not self._is_choosing:
                self._is_choosing = True
                try:
                    layout = self._chosen_layout()
                    if layout != self.bar_layout:
                        self.bar_layout = layout
                        self._arrange(layout, frozenset())
                finally:
                    self._is_choosing = False
            super().refresh_compact_minimum()

    def _row_widgets(self, layout: BarLayout, folded: frozenset[Zone]) -> tuple[list[QWidget], list[QWidget]]:
        """What goes in the top row and in the second row of a layout, in order."""
        zones, chips = self.zones, self.fold_chips

        def zone_or_chip(zone: Zone) -> QWidget:
            return chips[zone] if zone in folded else zones[zone]

        if layout == BarLayout.TWO_ROWS:
            top = [self.top_caption, zones[Zone.PART], zone_or_chip(Zone.TRANSCRIPTION), self.top_spacer,
                   zones[Zone.WINDOW]]
            bottom = [self.bottom_caption, zone_or_chip(Zone.SHOW), zones[Zone.VIEW], self.bottom_spacer,
                      zone_or_chip(Zone.SETTINGS)]
            return top, bottom
        if layout == BarLayout.CHIPS:
            return [zones[Zone.PART], chips[Zone.TRANSCRIPTION], chips[Zone.SHOW], zones[Zone.VIEW],
                    chips[Zone.SETTINGS], self.top_spacer, zones[Zone.WINDOW]], []
        return [zones[Zone.PART], zones[Zone.VIEW], self.top_spacer, self.settings_chip, zones[Zone.WINDOW]], []

    def _arrange(self, layout: BarLayout, folded: frozenset[Zone]) -> None:
        """Puts every zone in its row or its panel and every chip where the layout says."""
        if layout != BarLayout.TWO_ROWS:
            folded = frozenset(FOLDABLE_ZONES)
        self.folded = folded
        top, bottom = self._row_widgets(layout, folded)
        placed = {id(widget) for widget in (*top, *bottom)}
        loose = (self.top_caption, self.bottom_caption, self.top_spacer, self.bottom_spacer, self.settings_chip,
                 *self.fold_chips.values())
        for widget in (*loose, *self.zones.values()):
            self.top_row.removeWidget(widget)
            self.bottom_row.removeWidget(widget)
        for widget in loose:
            if id(widget) not in placed:
                widget.hide()
        for index, widget in enumerate(top):
            self.top_row.insertWidget(index, widget)
        for index, widget in enumerate(bottom):
            self.bottom_row.insertWidget(index, widget)
        for zone in FOLDABLE_ZONES:
            box = self.zones[zone]
            if zone in folded:
                panel = self.settings_panel if layout == BarLayout.MINIMAL else self.panels[zone]
                panel.take(box)
            else:
                box.set_vertical(False)
                box.refresh()
        for zone in (Zone.PART, Zone.VIEW, Zone.WINDOW):
            self.zones[zone].set_vertical(False)
            self.zones[zone].refresh()
        self.second_row.setVisible(layout == BarLayout.TWO_ROWS)
        self.top_caption.setVisible(layout == BarLayout.TWO_ROWS and self.are_captions_shown)
        self.bottom_caption.setVisible(layout == BarLayout.TWO_ROWS and self.are_captions_shown)
        self.top_spacer.show()
        self.bottom_spacer.setVisible(layout == BarLayout.TWO_ROWS)
        self._sync_chips()

    def _sync_chips(self) -> None:
        """A fold chip is shown while its zone is folded and has something to show."""
        for zone, chip in self.fold_chips.items():
            is_shown = zone in self.folded and self.bar_layout != BarLayout.MINIMAL
            chip.setVisible(is_shown and self.zones[zone].has_shown_controls())
            chip.refresh_text()
        self.settings_chip.setVisible(self.bar_layout == BarLayout.MINIMAL and any(
            self.zones[zone].has_shown_controls() for zone in FOLDABLE_ZONES))

    def _on_zone_changed(self) -> None:
        """A control appeared, disappeared or changed its state. While the bar fits or measures itself it moves its
        own controls: that asks for no other fit (it would measure again, move them again, and so on forever)."""
        self._sync_chips()
        if not self._is_fitting:
            self.refresh_soon()

    def _on_state_changed(self) -> None:
        """A control changed its state without appearing or disappearing: only the summaries of the folded zones
        say it, so a bar with every zone in the open has nothing to measure again (a state that widens its own
        control is told by the layout itself)."""
        self._sync_chips()
        if self.folded and not self._is_fitting:
            self.refresh_soon()

    # Compaction.

    def compact_level_count(self) -> int:
        return ZONE_BAR_LEVELS

    def apply_text_level(self, level: int) -> None:
        """The subclass's own texts at a compaction level (0 to `ZONE_BAR_LEVELS` - 1)."""

    def apply_compact_level(self, level: int) -> None:
        """0 everything; 1 without the row captions; 2 the subclass drops its secondary texts; 3 the view in icons
        and the chips without their state; 4 to 6, in two rows, settings, show and transcription fold one after the
        other (in one row, the chips go to icons); 7 the bar's own texts at their shortest."""
        self.are_captions_shown = level < 1
        folded: set[Zone] = set()
        if self.bar_layout == BarLayout.TWO_ROWS:
            folded.update(zone for zone, from_level in ((Zone.SETTINGS, 4), (Zone.SHOW, 5),
                                                         (Zone.TRANSCRIPTION, 6)) if level >= from_level)
        self._arrange(self.bar_layout, frozenset(folded))
        for chip in (*self.fold_chips.values(), self.settings_chip):
            chip.show_summary(level < 3)
            chip.set_icon_only(level >= (4 if self.bar_layout == BarLayout.CHIPS else 7))
        for zone in (Zone.TRANSCRIPTION, Zone.SHOW, Zone.VIEW, Zone.SETTINGS):
            is_icon_only = level >= 3 and zone not in self.folded
            for control in self.zones[zone].findChildren(QWidget):
                if isinstance(control, (ChipButton, SegmentedControl)) and control.objectName() != "FoldChip":
                    control.set_icon_only(is_icon_only)
        self.apply_text_level(level)
