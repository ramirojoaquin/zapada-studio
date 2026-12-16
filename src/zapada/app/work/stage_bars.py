"""The bars of the stage: the note selection one, the one of the piano viewer (RollToolbar), the one of each viewer
(ViewerBar) and the options of the tablature."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMenu, QSlider, QToolButton, QVBoxLayout, QWidget

from zapada.app.player.transport import shortcut_tip as tip
from zapada.app.shortcuts import SHORTCUTS_BY_ID, tooltip_with_keys
from zapada.app.ui import theme
from zapada.app.ui.bar_help import HelpButton, explain
from zapada.app.ui.compact_bar import CompactBar, OverflowMenu
from zapada.app.ui.controls import (
    ChipButton,
    FittedComboBox,
    IconButton,
    PanelCloseButton,
    SegmentedControl,
    ShrinkableComboBox,
)
from zapada.app.ui.data_names import instrument_name
from zapada.app.ui.icons import icon
from zapada.app.ui.live_text import bind_call, bind_text, bind_tooltip, relabel_combo
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.viewers.song_viewer_options import COLLAPSES_LAST_PROPERTY, ZoomOptions
from zapada.instruments.catalog import load_catalog as load_instrument_catalog
from zapada.works.view_state import (
    DEFAULT_FINGERING_VISIBLE,
    DEFAULT_LOOKAHEAD_SECONDS,
    DEFAULT_NOTES_VISIBLE,
    DEFAULT_ROLL_MODE,
    DEFAULT_SPECTROGRAM_OPACITY_PERCENT,
    DEFAULT_STATISTICS_VISIBLE,
    MAX_LOOKAHEAD_SECONDS,
    MIN_LOOKAHEAD_SECONDS,
)


class SelectionBar(QFrame):
    """Summary of the chosen notes and the buttons to change their hand; only shown while there is a selection. It
    floats at the top center of the roll (not in the toolbar, where it forced a window wider than a 1280 px screen)
    and places itself again when the size of the roll changes."""

    left_requested = Signal()
    right_requested = Signal()
    swap_requested = Signal()
    clear_requested = Signal()

    TOP_MARGIN = 26

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("SelectionBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        parent.installEventFilter(self)
        self._count = 0
        self._left = 0
        self._right = 0
        self.summary_label = QLabel()
        self.summary_label.setObjectName("Caption")
        bind_call(self, self._apply_summary)
        self.left_button = ChipButton(lambda: self.tr("Left"), "ph.arrow-fat-left", lambda: tip("hand_left"))
        self.right_button = ChipButton(lambda: self.tr("Right"), "ph.arrow-fat-right", lambda: tip("hand_right"))
        self.swap_button = ChipButton(lambda: self.tr("Swap"), "ph.arrows-left-right", lambda: tip("hand_swap"))
        self.clear_button = IconButton("ph.x", lambda: tip("clear_selection"), size=26)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_3, theme.SPACE_1, theme.SPACE_1, theme.SPACE_1)
        layout.setSpacing(theme.SPACE_2)
        for widget in (self.summary_label, self.left_button, self.right_button, self.swap_button, self.clear_button):
            layout.addWidget(widget)
        self.left_button.clicked.connect(self.left_requested)
        self.right_button.clicked.connect(self.right_requested)
        self.swap_button.clicked.connect(self.swap_requested)
        self.clear_button.clicked.connect(self.clear_requested)
        self.hide()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self._place()
        return super().eventFilter(watched, event)

    def _place(self) -> None:
        parent = self.parentWidget()
        size = self.sizeHint()
        width = min(size.width(), max(0, parent.width() - 2 * theme.SPACE_2))
        self.setGeometry((parent.width() - width) // 2, self.TOP_MARGIN, width, size.height())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._place()
        self.raise_()

    def _apply_summary(self) -> None:
        self.summary_label.setText(self.tr("%n selected ({left} left, {right} right)", None, self._count).format(
            left=self._left, right=self._right))

    def set_selection(self, count: int, left: int, right: int) -> None:
        self._count, self._left, self._right = count, left, right
        self._apply_summary()
        self.setVisible(count > 0)
        if count > 0:
            self._place()

class EmptyPartNotice(QFrame):
    """What a viewer shows over its drawing area while its part has no notes: the reason, a "Transcribe" button and,
    while the job runs, its progress. It is a small card centred in the body of the viewer; the rest of the body keeps
    taking the mouse. It is a child of the pane that holds the body, not of the body: a splitter body (the piano) would
    take a child widget as one more pane and its sizes would stop matching its parts."""

    transcribe_requested = Signal()

    def __init__(self, parent: QWidget, anchor: QWidget) -> None:
        super().__init__(parent)
        self._anchor = anchor
        self.setObjectName("EmptyPartNotice")
        self.text_label = QLabel()
        self.text_label.setObjectName("EmptyPartText")
        self.text_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.text_label.setWordWrap(True)
        self.transcribe_button = ChipButton(lambda: self.tr("Transcribe"), "ph.music-notes",
                                            lambda: self.tr("Transcribe this part (it runs in the Jobs panel)"))
        self.transcribe_button.setObjectName("EmptyPartButton")
        self.transcribe_button.clicked.connect(self.transcribe_requested)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_4, theme.SPACE_3, theme.SPACE_4, theme.SPACE_3)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.text_label)
        layout.addWidget(self.transcribe_button, 0, Qt.AlignmentFlag.AlignHCenter)
        anchor.installEventFilter(self)
        self.hide()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._anchor and event.type() in (QEvent.Type.Resize, QEvent.Type.Move):
            self._place()
        return super().eventFilter(watched, event)

    def show_state(self, text: str, is_button_visible: bool) -> None:
        """Shows `text` with or without the button; an empty `text` hides the card."""
        self.text_label.setText(text)
        self.transcribe_button.setVisible(is_button_visible)
        self.setVisible(bool(text))
        if text:
            self._place()
            self.raise_()

    def _place(self) -> None:
        area = self._anchor.geometry()
        width = min(360, max(0, area.width() - 24))
        self.setFixedWidth(width)
        self.adjustSize()
        self.move(area.x() + (area.width() - self.width()) // 2, area.y() + (area.height() - self.height()) // 2)


class SpectrogramNotice(QLabel):
    """What the spectrogram of the piano notes shows when it is not the mix: the track being computed, or why it could
    not be. It floats at the bottom left of the roll, over the notes, and places itself again when the roll changes
    size."""

    MARGIN = 8

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("SpectrogramNotice")
        self.setWordWrap(True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        parent.installEventFilter(self)
        self.hide()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self._place()
        return super().eventFilter(watched, event)

    def show_text(self, text: str) -> None:
        """Shows `text`, or hides the notice if it is empty."""
        self.setText(text)
        self.setVisible(bool(text))
        if text:
            self._place()
            self.raise_()

    def _place(self) -> None:
        parent = self.parentWidget()
        width = min(self.sizeHint().width(), max(0, parent.width() - 2 * self.MARGIN))
        height = self.heightForWidth(width) if self.hasHeightForWidth() else self.sizeHint().height()
        self.setGeometry(self.MARGIN, parent.height() - height - self.MARGIN, width, height)


# Levels of the piano notes bar: 0 whole; 1 without the labels (Notes, Lookahead); 2 Compare, Notes and Spectrogram
# with their icon only; 3 also Score and Scroll or Falling. After that, the lookahead, the spectrogram opacity and
# audio selector and the Compare selector go to the More menu, in that order.
ROLL_TOOLBAR_LEVELS = 4


class RollToolbar(CompactBar):
    """The bar of the piano notes: source, compare, notes, spectrogram, score, lookahead, Scroll or Falling, zoom and
    the menu. If it does not fit its width it compacts by levels, like the transport."""

    lookahead_requested = Signal(float)
    statistics_toggled = Signal(bool)
    score_view_requested = Signal()
    score_export_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.default_lookahead = DEFAULT_LOOKAHEAD_SECONDS
        self.setObjectName("RollToolbar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.source_combo = ShrinkableComboBox()
        bind_tooltip(self.source_combo, lambda: tip("cycle_source"))
        self.compare_check = ChipButton(lambda: self.tr("Compare"), "ph.git-diff", lambda: tip("toggle_compare"), True)
        self.compare_combo = ShrinkableComboBox()
        self.compare_combo.setEnabled(False)
        self.notes_check = ChipButton(lambda: self.tr("Notes"), "ph.music-notes", lambda: tip("toggle_notes"), True)
        self.notes_check.setChecked(DEFAULT_NOTES_VISIBLE)
        self.is_fingering_blocked = False
        self.fingering_check = ChipButton(lambda: self.tr("Fingers"), "ph.hand", self._fingering_tooltip, True)
        self.fingering_check.setChecked(DEFAULT_FINGERING_VISIBLE)
        self.spectrogram_check = ChipButton(lambda: self.tr("Spectrogram"), "ph.waves",
                                            lambda: tip("toggle_spectrogram"), True)
        self.spectrogram_slider = QSlider(Qt.Orientation.Horizontal)
        self.spectrogram_slider.setRange(10, 100)
        self.spectrogram_slider.setValue(DEFAULT_SPECTROGRAM_OPACITY_PERCENT)
        self.spectrogram_slider.setFixedWidth(80)
        bind_tooltip(self.spectrogram_slider, lambda: self.tr("Spectrogram opacity"))
        self.spectrogram_slider.hide()
        # Which audio the spectrogram shows: the mix (first item) or one separated track, computed when chosen.
        self.spectrogram_track_combo = ShrinkableComboBox()
        self.spectrogram_track_combo.popup_bounds = self._popup_bounds
        bind_tooltip(self.spectrogram_track_combo, lambda: self.tr(
            "Which audio the spectrogram shows: the mix or one separated track (computed the first time you choose "
            "it)"))
        self.spectrogram_track_combo.hide()
        self.has_spectrogram_tracks = False
        self.view_mode = SegmentedControl()
        self.view_mode.add_option("scroll", lambda: self.tr("Scroll"), lambda: tooltip_with_keys(
            self.tr("Notes move sideways, above the keyboard"), SHORTCUTS_BY_ID["toggle_roll_view"]), "painted.roll")
        self.view_mode.add_option("falling", lambda: self.tr("Falling"), lambda: tooltip_with_keys(
            self.tr("Notes fall onto the keyboard"), SHORTCUTS_BY_ID["toggle_roll_view"]), "painted.falling")
        self.lookahead_caption = QLabel()
        bind_text(self.lookahead_caption, lambda: self.tr("Lookahead"))
        self.lookahead_caption.setObjectName("Caption")
        self.lookahead_slider = QSlider(Qt.Orientation.Horizontal)
        self.lookahead_slider.setRange(int(MIN_LOOKAHEAD_SECONDS * 2), int(MAX_LOOKAHEAD_SECONDS * 2))
        self.lookahead_slider.setFixedWidth(110)
        bind_tooltip(self.lookahead_slider, lambda: self.tr("Seconds of upcoming notes  (Ctrl+wheel on the notes)"))
        self.lookahead_label = QLabel(f"{DEFAULT_LOOKAHEAD_SECONDS:.1f} s")
        self.lookahead_label.setFont(theme.tabular_font(theme.FONT_SIZE_SMALL))
        self.lookahead_label.setMinimumWidth(40)
        self.score_button = ChipButton(lambda: self.tr("Score"), "ph.file-pdf",
                                       lambda: self.tr("View or export the score of this work"))
        self.score_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.score_menu = QMenu(self.score_button)
        self.view_score_action = self.score_menu.addAction("")
        bind_text(self.view_score_action, lambda: self.tr("View score"))
        self.view_score_action.triggered.connect(self.score_view_requested)
        self.score_menu.addSeparator()
        self.export_actions: dict[str, QAction] = {}
        for extension, name in (("pdf", "PDF"), ("musicxml", "MusicXML"), ("mid", "MIDI")):
            action = self.score_menu.addAction("")
            bind_text(action, lambda name=name: self.tr("Export {format}...").format(format=name))
            action.triggered.connect(lambda _checked=False, value=extension: self.score_export_requested.emit(value))
            self.export_actions[extension] = action
        self.score_button.setMenu(self.score_menu)
        self.zoom_out_button = IconButton("ph.magnifying-glass-minus", lambda: tip("zoom_out"), size=30)
        self.zoom_in_button = IconButton("ph.magnifying-glass-plus", lambda: tip("zoom_in"), size=30)
        self.menu = QMenu(self)
        self.statistics_action = self.menu.addAction("")
        bind_text(self.statistics_action, lambda: self.tr("Statistics bar"))
        bind_tooltip(self.statistics_action, lambda: self.tr("Notes, hands, range and duration under the notes"))
        self.statistics_action.setCheckable(True)
        self.statistics_action.setChecked(DEFAULT_STATISTICS_VISIBLE)
        self.statistics_action.toggled.connect(self.statistics_toggled)
        self.menu_button = IconButton("ph.dots-three-vertical", lambda: self.tr("Notes options"), size=30)
        self.menu_button.clicked.connect(
            lambda: self.menu.exec(self.menu_button.mapToGlobal(QPoint(0, self.menu_button.height()))))
        self.help_button = HelpButton(self)
        self.overflow_menu = OverflowMenu(self)
        self.more_button = IconButton("ph.dots-three", lambda: self.tr("More options of the notes"), size=30)
        self.more_button.clicked.connect(lambda: self.overflow_menu.show_below(self.more_button))
        self.more_button.hide()
        for widget in (self.source_combo, self.compare_combo, self.spectrogram_track_combo, self.spectrogram_slider,
                       self.lookahead_slider):
            widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.source_caption = QLabel()
        bind_text(self.source_caption, lambda: self.tr("Notes"))
        self.source_caption.setObjectName("Caption")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_3, theme.SPACE_1, theme.SPACE_3, theme.SPACE_1)
        layout.setSpacing(theme.SPACE_2)
        for widget in (self.source_caption, self.source_combo, self.compare_check, self.compare_combo,
                       self.notes_check, self.fingering_check, self.spectrogram_check, self.spectrogram_track_combo,
                       self.spectrogram_slider, self.more_button):
            layout.addWidget(widget)
        layout.addStretch(1)
        layout.addWidget(self.score_button)
        layout.addSpacing(theme.SPACE_2)
        for widget in (self.lookahead_caption, self.lookahead_slider, self.lookahead_label, self.view_mode,
                       self.zoom_out_button, self.zoom_in_button):
            layout.addWidget(widget)
        layout.addSpacing(theme.SPACE_1)
        layout.addWidget(self.menu_button)
        layout.addWidget(self.help_button)
        # The last one registered is the first to go to the menu.
        for control in (self.compare_combo, self.spectrogram_track_combo, self.spectrogram_slider,
                        self.lookahead_label, self.lookahead_slider):
            self.overflow_menu.register(control, layout)
        self._explain_controls()
        self.spectrogram_check.toggled.connect(lambda _checked: self._show_spectrogram_controls())
        self.lookahead_slider.valueChanged.connect(lambda value: self.lookahead_requested.emit(value / 2))
        enable_reset_on_right_click(
            self.notes_check, lambda: self.notes_check.setChecked(DEFAULT_NOTES_VISIBLE), self.tr("shown"))
        self._fingering_reset = enable_reset_on_right_click(
            self.fingering_check, lambda: self.fingering_check.setChecked(DEFAULT_FINGERING_VISIBLE), self.tr("hidden"))
        enable_reset_on_right_click(
            self.menu_button, lambda: self.statistics_action.setChecked(DEFAULT_STATISTICS_VISIBLE),
            lambda: self.tr("Statistics bar shown"))
        enable_reset_on_right_click(
            self.spectrogram_slider, lambda: self.spectrogram_slider.setValue(DEFAULT_SPECTROGRAM_OPACITY_PERCENT),
            f"{DEFAULT_SPECTROGRAM_OPACITY_PERCENT}%")
        enable_reset_on_right_click(
            self.lookahead_slider, lambda: self.lookahead_slider.setValue(round(self.default_lookahead * 2)))
        enable_reset_on_right_click(
            self.view_mode, lambda: self.view_mode.choose(DEFAULT_ROLL_MODE),
            lambda: self.view_mode.button(DEFAULT_ROLL_MODE).text())
        self.set_view_mode(DEFAULT_ROLL_MODE)

    def _explain_controls(self) -> None:
        """What each control of the bar is for: its tooltip and its line in the help of the bar."""
        explain(self.source_combo, lambda: self.tr("Notes source"),
                lambda: self.tr("Which transcription the notes come from. Change it if the notes of one source look "
                                "wrong, or to hear and see another version."), "cycle_source")
        explain(self.compare_check, lambda: self.tr("Compare"),
                lambda: self.tr("Draws a second set of notes over the first. Use it to see where two sources agree "
                                "and where they differ."), "toggle_compare")
        explain(self.compare_combo, lambda: self.tr("Compare with"),
                lambda: self.tr("The second set of notes to compare against. It works while Compare is on."))
        explain(self.notes_check, lambda: self.tr("Notes"),
                lambda: self.tr("Shows or hides the notes. Turn them off to look only at the spectrogram."),
                "toggle_notes")
        explain(self.fingering_check, lambda: self.tr("Fingers"),
                lambda: self.tr("Writes the finger number on each note. It needs each note to have a hand."),
                is_tooltip=False)
        bind_call(self.fingering_check, lambda: self.fingering_check.setToolTip(self._fingering_tooltip()))
        explain(self.spectrogram_check, lambda: self.tr("Spectrogram"),
                lambda: self.tr("Paints the sound behind the notes: brighter is louder. Use it to check the notes "
                                "against what you hear."), "toggle_spectrogram")
        explain(self.spectrogram_slider, lambda: self.tr("Spectrogram opacity"),
                lambda: self.tr("How strong the spectrogram looks over the notes."))
        explain(self.spectrogram_track_combo, lambda: self.tr("Spectrogram audio"),
                lambda: self.tr("Which audio the spectrogram shows: the mix or one separated track. A track is "
                                "computed the first time you choose it."))
        explain(self.more_button, lambda: self.tr("More"),
                lambda: self.tr("Holds the controls that do not fit in the bar. Make the window wider to see them "
                                "all."))
        explain(self.score_button, lambda: self.tr("Score"),
                lambda: self.tr("Opens the score of this work, or exports it as PDF, MusicXML or MIDI."))
        explain(self.view_mode, lambda: self.tr("Scroll or Falling"),
                lambda: self.tr("Scroll moves the notes sideways over a keyboard strip. Falling drops them onto the "
                                "keyboard, like a tutorial video."))
        explain(self.lookahead_slider, lambda: self.tr("Lookahead"),
                lambda: self.tr("How many seconds of upcoming notes Falling shows. More seconds show further ahead "
                                "but make the notes smaller. Ctrl and the wheel on the notes does the same."))
        explain(self.zoom_out_button, lambda: self.tr("Zoom"),
                lambda: self.tr("Makes the notes wider or narrower in time. Zoom in to read a fast passage, zoom "
                                "out to see the whole shape."), "zoom_out")
        explain(self.zoom_in_button, lambda: self.tr("Zoom"),
                lambda: self.tr("Makes the notes wider or narrower in time. Zoom in to read a fast passage, zoom "
                                "out to see the whole shape."), "zoom_in")
        explain(self.menu_button, lambda: self.tr("Notes options"),
                lambda: self.tr("More options of the notes, such as the statistics bar under them."))

    def _fingering_tooltip(self) -> str:
        if self.is_fingering_blocked:
            return self.tr("The notes have no hand assigned, so there are no fingers to show. "
                           "Select notes and press 1 (left) or 2 (right).")
        return tooltip_with_keys(self.tr("Writes the finger number on each note. It needs each note to have a hand."),
                                 SHORTCUTS_BY_ID["toggle_fingering"])

    def set_has_hands(self, has_hands: bool) -> None:
        """The Fingers chip turns off with its reason when no note has a hand: without a hand there are no fingers to
        show."""
        if self.is_fingering_blocked == (not has_hands):
            return
        self.is_fingering_blocked = not has_hands
        self.fingering_check.setEnabled(has_hands)
        self.fingering_check.setToolTip(self._fingering_tooltip())
        self._fingering_reset.refresh_hint()

    def compact_level_count(self) -> int:
        return ROLL_TOOLBAR_LEVELS + len(self.overflow_menu.slots)

    def _popup_bounds(self) -> QRect:
        """The list of the spectrogram audio stays inside the viewer the bar belongs to."""
        viewer = self.parentWidget() or self.window()
        return QRect(viewer.mapToGlobal(QPoint(0, 0)), viewer.size())

    def apply_compact_level(self, level: int) -> None:
        in_menu = self.overflow_menu.overflow(max(0, level - ROLL_TOOLBAR_LEVELS + 1))
        self.more_button.setVisible(bool(in_menu))
        self.source_caption.setVisible(level < 1)
        self.lookahead_caption.setVisible(level < 1 and self.view_mode.current() == "falling")
        for chip in (self.compare_check, self.notes_check, self.fingering_check, self.spectrogram_check):
            chip.set_icon_only(level >= 2)
        self.score_button.set_icon_only(level >= 3)
        self.view_mode.set_icon_only(level >= 3)
        # The selectors elide their text only as the last resort, once everything else was compacted.
        is_last = level >= self.compact_level_count() - 1
        for combo in (self.source_combo, self.compare_combo, self.spectrogram_track_combo):
            combo.is_shrinkable = is_last
            combo.updateGeometry()

    def set_view_mode(self, mode: str) -> None:
        self.view_mode.set_current(mode)
        is_falling = mode == "falling"
        self.lookahead_caption.setVisible(is_falling and self.compact_level < 1)
        for widget in (self.lookahead_slider, self.lookahead_label):
            widget.setVisible(is_falling)
        for widget in (self.zoom_in_button, self.zoom_out_button):
            widget.setVisible(mode == "scroll")
        self._show_spectrogram_controls()

    def set_has_spectrogram_tracks(self, has_tracks: bool) -> None:
        """The work has separated tracks: the spectrogram can show one of them, so its selector appears beside it."""
        self.has_spectrogram_tracks = has_tracks
        self._show_spectrogram_controls()

    def _show_spectrogram_controls(self) -> None:
        """The opacity, and the track selector if there are tracks, only while the spectrogram is shown."""
        is_shown = self.spectrogram_check.isChecked()
        self.spectrogram_slider.setVisible(is_shown)
        self.spectrogram_track_combo.setVisible(is_shown and self.has_spectrogram_tracks)
        self.refresh_soon()

    def set_default_lookahead(self, seconds: float) -> None:
        """Value the slider goes back to on right click: the one of the settings."""
        self.default_lookahead = seconds

    def set_lookahead(self, seconds: float) -> None:
        self.lookahead_slider.blockSignals(True)
        self.lookahead_slider.setValue(round(seconds * 2))
        self.lookahead_slider.blockSignals(False)
        self.lookahead_label.setText(f"{seconds:.1f} s")

# Levels of the bar of a viewer before sending options to the More menu: 0 whole; 1 the notice goes to its own line
# below the controls; 2 without "in" and with "Back to my part" as its icon only; 3 the viewer and the option chips
# with their icon only. After that, one more option to the menu per level (from the last to the first) and, at the
# end, the part with its icon only.
VIEWER_BAR_TEXT_LEVELS = 4


class ViewerBar(CompactBar):
    """The bar of a viewer of the stage: "Part in Viewer", the notice of the viewer (shifted octave, no notes),
    its options, "Back to my part", split and the X. If it does not fit its width it compacts by levels, like the
    transport, and the options that do not fit go to the More menu: no text is cut and the bar never widens the
    window."""

    part_requested = Signal()
    viewer_requested = Signal()
    read_as_requested = Signal()
    back_requested = Signal()
    split_requested = Signal()
    close_requested = Signal()
    all_parts_requested = Signal()
    score_export_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ViewerBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        # Breadcrumb of the part opened from the multitrack: "All parts ›" before the Part chip, which still
        # opens the Part menu.
        self.is_crumbs = False
        self.is_read_as_repeated = False
        self.all_parts_button = ChipButton(lambda: self.tr("All parts"), "ph.stack",
                                           lambda: self.tr("Back to all the parts (Escape)"))
        self.all_parts_button.setObjectName("CrumbLink")
        self.all_parts_button.clicked.connect(self.all_parts_requested)
        self.crumb_separator = QLabel()
        self.crumb_separator.setObjectName("Caption")
        self.crumb_separator.setPixmap(icon("ph.caret-right").pixmap(QSize(12, 12)))
        for widget in (self.all_parts_button, self.crumb_separator):
            widget.hide()
        self.part_button = ChipButton("", "", lambda: tip("choose_part"))
        self.part_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.part_button.setIconSize(QSize(16, 16))
        self.part_button.clicked.connect(self.part_requested)
        self.in_label = QLabel()
        self.in_label.setObjectName("Caption")
        bind_text(self.in_label, lambda: self.tr("in"))
        self.viewer_button = ChipButton("", "", lambda: tip("choose_viewer"))
        self.viewer_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.viewer_button.setIconSize(QSize(16, 16))
        self.viewer_button.clicked.connect(self.viewer_requested)
        self.read_as_button = ChipButton("", "ph.music-notes",
                                         lambda: self.tr("View this part as any instrument (flute, violin, ...)"))
        self.read_as_button.setObjectName("ReadAsButton")
        self.read_as_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.read_as_button.setIconSize(QSize(16, 16))
        self.read_as_button.clicked.connect(self.read_as_requested)
        # The notice reads whole: in the row if it fits, otherwise on its own line below (wrapping).
        self.notice_label = QLabel()
        self.notice_label.setObjectName("ViewerNotice")
        self.notice_label.hide()
        self.options = QWidget()
        self.options_layout = QHBoxLayout(self.options)
        self.options_layout.setContentsMargins(0, 0, 0, 0)
        self.options_layout.setSpacing(theme.SPACE_2)
        self.overflow_menu = OverflowMenu(self)
        self.more_button = IconButton("ph.dots-three", lambda: self.tr("More options of this viewer"), size=30)
        self.more_button.clicked.connect(lambda: self.overflow_menu.show_below(self.more_button))
        self.more_button.hide()
        self.back_button = ChipButton(lambda: self.tr("Back to my part"), "ph.user-focus",
                                      lambda: tip("back_to_my_part"))
        self.back_button.clicked.connect(self.back_requested)
        self.back_button.hide()
        self.score_export_button = IconButton("ph.export", lambda: self.tr("Export the score of this part"),
                                              size=30)
        self.score_export_button.clicked.connect(self.score_export_requested)
        self.split_button = IconButton("ph.rows", lambda: tip("toggle_split"), is_checkable=True, size=30)
        self.split_button.clicked.connect(self.split_requested)
        self.close_button = IconButton("ph.x", size=PanelCloseButton.SIZE)
        self.close_button.setObjectName("PanelCloseButton")
        self.close_button.clicked.connect(self._on_close_clicked)
        self.help_button = HelpButton(self)
        self._explain_controls()
        row = self.controls_row = QHBoxLayout()
        row.setSpacing(theme.SPACE_2)
        for widget in (self.all_parts_button, self.crumb_separator, self.part_button, self.in_label,
                       self.viewer_button, self.read_as_button, self.notice_label):
            row.addWidget(widget)
        row.addStretch(1)
        row.addWidget(self.options)
        row.addWidget(self.more_button)
        row.addWidget(self.back_button)
        row.addWidget(self.help_button)
        row.addWidget(self.score_export_button)
        row.addWidget(self.split_button)
        row.addWidget(self.close_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(theme.SPACE_3, theme.SPACE_1, theme.SPACE_3, theme.SPACE_1)
        layout.setSpacing(0)
        layout.addLayout(row)

    def _explain_controls(self) -> None:
        """What each control of the bar is for: its tooltip and its line in the help of the bar."""
        explain(self.all_parts_button, lambda: self.tr("All parts"),
                lambda: self.tr("Goes back to the list of all the parts. Use it after opening one part from there."))
        explain(self.part_button, lambda: self.tr("Part"),
                lambda: self.tr("The part this viewer shows, for example Lead vocals or Piano. Click to see another "
                                "part of the work."), "choose_part")
        explain(self.viewer_button, lambda: self.tr("Viewer"),
                lambda: self.tr("How the part is drawn: as a piano, a guitar neck, drums, a staff and so on. Click to "
                                "choose another way of seeing it."), "choose_viewer")
        explain(self.read_as_button, lambda: self.tr("View as"),
                lambda: self.tr("Reads this part as another instrument, for example a melody as a flute or a violin, "
                                "so the notes fit what that instrument can play."))
        explain(self.back_button, lambda: self.tr("Back to my part"),
                lambda: self.tr("Returns to the part you play, after looking at another one."), "back_to_my_part")
        explain(self.score_export_button, lambda: self.tr("Export score"),
                lambda: self.tr("Saves the score of this part as PDF or MusicXML, for its own instrument or another "
                                "one: the piano part for guitar, the vocals for flute."))
        explain(self.split_button, lambda: self.tr("Split"),
                lambda: self.tr("Shows 2 viewers at once, one above the other. Use it to follow the same part in "
                                "2 ways, or to watch 2 parts together."), "toggle_split")
        explain(self.more_button, lambda: self.tr("More"),
                lambda: self.tr("Holds the controls that do not fit in the bar. Make the window wider to see them "
                                "all."))
        explain(self.close_button, lambda: self.tr("Close"), self._close_text)

    def _close_text(self) -> str:
        return (self.tr("Closes the part and goes back to all of them (Escape).") if self.is_crumbs
                else self.tr("Closes this viewer. You can open it again from the Viewer menu."))

    def compact_row(self) -> QHBoxLayout:
        return self.controls_row

    def add_options(self, options: QWidget) -> None:
        """The options of the viewer: each control of its row can go to the More menu if the bar does not fit."""
        self.options_layout.addWidget(options)
        row = options.layout()
        # The controls are the widgets of the row in its order; `itemAt` would leave stale QWidgetItem wrappers
        # behind (see compact_bar.invalidate_nested).
        children = options.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
        controls = [control for control in children if row.indexOf(control) >= 0]
        for control in sorted(controls, key=row.indexOf):
            self.overflow_menu.register(control, row)

    def compact_level_count(self) -> int:
        return VIEWER_BAR_TEXT_LEVELS + len(self.overflow_menu.slots) + 1

    def apply_compact_level(self, level: int) -> None:
        last = self.compact_level_count() - 1
        self._place_notice(is_below=level >= 1)
        self.in_label.setVisible(level < 2)
        self.back_button.set_icon_only(level >= 2)
        self.viewer_button.set_icon_only(level >= 3)
        self.read_as_button.set_icon_only(level >= 3 or self.is_read_as_repeated)
        self.part_button.set_icon_only(level >= last)
        self.all_parts_button.set_icon_only(level >= 3)
        in_menu = self.overflow_menu.overflow(max(0, level - VIEWER_BAR_TEXT_LEVELS + 1))
        self.more_button.setVisible(bool(in_menu))
        for slot in self.overflow_menu.slots:
            for control in (slot.control, *slot.control.findChildren(QWidget)):
                if isinstance(control, (ChipButton, SegmentedControl)):
                    collapse_level = 4 if control.property(COLLAPSES_LAST_PROPERTY) else 3
                    control.set_icon_only(level >= collapse_level and slot.control not in in_menu)

    def _place_notice(self, is_below: bool) -> None:
        """In the row, the notice takes one line; below, it takes the whole width of the bar and wraps."""
        if self.notice_label.wordWrap() == is_below:
            return
        is_hidden = self.notice_label.isHidden()
        if is_below:
            self.controls_row.removeWidget(self.notice_label)
            self.layout().addWidget(self.notice_label)
        else:
            self.layout().removeWidget(self.notice_label)
            self.controls_row.insertWidget(self.controls_row.indexOf(self.viewer_button) + 1, self.notice_label)
        self.notice_label.setWordWrap(is_below)
        self.notice_label.setVisible(not is_hidden)

    def set_part(self, label: str, part_icon) -> None:
        self.part_button.setText(label)
        self.part_button.setIcon(part_icon)

    def set_crumbs(self, is_crumbs: bool) -> None:
        """With the breadcrumb, the bar starts with "All parts ›" and the X goes back to every part."""
        if is_crumbs == self.is_crumbs:
            return
        self.is_crumbs = is_crumbs
        for widget in (self.all_parts_button, self.crumb_separator):
            widget.setVisible(is_crumbs)
        self.close_button.setToolTip(self._close_text())
        self.refresh_soon()

    def _on_close_clicked(self) -> None:
        if self.is_crumbs:
            self.all_parts_requested.emit()
        else:
            self.close_requested.emit()

    def set_viewer(self, label: str, viewer_icon) -> None:
        self.viewer_button.setText(label)
        self.viewer_button.setIcon(viewer_icon)

    def set_read_as(self, instrument_name: str, instrument_icon) -> None:
        """The instrument the part is read as, on the "View as" button. When its name repeats the part or the viewer
        ("Piano in Piano" read as Piano) the button keeps only its icon, with the name in its tooltip."""
        self.read_as_button.setText(instrument_name)
        self.read_as_button.setIcon(instrument_icon)
        is_repeated = instrument_name in (self.part_button.text(), self.viewer_button.text())
        if is_repeated != self.is_read_as_repeated:
            self.is_read_as_repeated = is_repeated
            self.read_as_button.set_icon_only(is_repeated or self.compact_level >= 3)
            self.refresh_soon()

    def set_notice(self, text: str) -> None:
        """The notice goes back to the row or below depending on whether it fits: below, its length does not change the
        width of the row."""
        self.notice_label.setText(text)
        self.notice_label.setVisible(bool(text))
        self.refresh_soon()

    def set_back_visible(self, is_visible: bool) -> None:
        self.back_button.setVisible(is_visible)

    def set_split(self, is_split: bool) -> None:
        self.split_button.setChecked(is_split)


class PianoPartsOptions(QWidget):
    """The parts of the piano viewer, one toggle each: the keyboard and the notes. The one that is left alone cannot
    be turned off, so the viewer always shows something."""

    part_clicked = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.chips = {
            "keyboard": ChipButton(lambda: self.tr("Keyboard"), "painted.keyboard", "", True),
            "roll": ChipButton(lambda: self.tr("Note roll"), "painted.roll", "", True),
        }
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        for part, chip in self.chips.items():
            chip.setChecked(True)
            chip.clicked.connect(lambda _checked=False, name=part: self.part_clicked.emit(name))
            layout.addWidget(chip)
        self._texts = {
            "keyboard": lambda: self.tr("Shows or hides the piano keyboard. Use it to see which keys play."),
            "roll": lambda: self.tr("Shows or hides the notes, with their bar of options. Use it to follow the notes "
                                    "as they come."),
        }
        self._only_texts = {
            "keyboard": lambda: self.tr("The keyboard is the only part left, so it stays on. Show the notes to be "
                                        "able to hide it."),
            "roll": lambda: self.tr("The notes are the only part left, so they stay on. Show the keyboard to be able "
                                    "to hide them."),
        }
        names = {"keyboard": lambda: self.tr("Keyboard"), "roll": lambda: self.tr("Note roll")}
        for part, chip in self.chips.items():
            explain(chip, names[part], self._texts[part], is_tooltip=False)
        bind_call(self, self.refresh_tooltips)

    def refresh_tooltips(self) -> None:
        for part, chip in self.chips.items():
            texts = self._texts if chip.isEnabled() else self._only_texts
            chip.setToolTip(tooltip_with_keys(texts[part](), SHORTCUTS_BY_ID[f"toggle_{part}"]))

    def sync(self, visible_parts: dict[str, bool]) -> None:
        """The toggles show which parts are visible; the last one visible is disabled."""
        is_single = sum(visible_parts[part] for part in self.chips) <= 1
        for part, chip in self.chips.items():
            chip.setChecked(visible_parts[part])
            chip.setEnabled(not (is_single and visible_parts[part]))
        self.refresh_tooltips()


class TablatureOptions(QWidget):
    """Options of the tablature: the instrument it is read with (the fretted string profiles) and the zoom."""

    instrument_chosen = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.instrument_combo = FittedComboBox()
        explain(self.instrument_combo, lambda: self.tr("Instrument"),
                lambda: self.tr("The instrument this part is read on. Pick the one you play, so the fingering fits "
                                "it."))
        for instrument in load_instrument_catalog().by_family("fretted"):
            self.instrument_combo.addItem(instrument.name, instrument.id)
        relabel_combo(self, self.instrument_combo, instrument_name)
        self.instrument_combo.activated.connect(
            lambda index: self.instrument_chosen.emit(self.instrument_combo.itemData(index)))
        self.zoom = ZoomOptions()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.instrument_combo)
        layout.addWidget(self.zoom)

    def set_instrument(self, instrument_id: str) -> None:
        index = self.instrument_combo.findData(instrument_id)
        if index >= 0:
            self.instrument_combo.setCurrentIndex(index)
