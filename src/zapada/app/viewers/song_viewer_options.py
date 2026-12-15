"""The options of the drums, voice and karaoke viewers and the staff pitch, in the bar of each viewer, and the karaoke
settings dialog. Each control goes back to its default value with a right click."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QColorDialog,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from zapada.app.player.transport import shortcut_tip as tip
from zapada.app.ui import theme
from zapada.app.ui.bar_help import explain
from zapada.app.ui.controls import ChipButton, IconButton, SegmentedControl, set_property
from zapada.app.ui.live_text import bind_call, bind_text, bind_tooltip, translate
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.viewers.drums.drum_viewer import DRUM_LANES, DRUM_LAYOUT_LANES, DRUM_LAYOUT_STAFF, lane_label
from zapada.app.viewers.voice.karaoke_style import COLOR_FIELDS, LIMITS, KaraokeStyle, style_with
from zapada.works.view_state import VOICE_MODE_AUTOMATIC

STAFF_PITCH_WRITTEN = "written"
STAFF_PITCH_CONCERT = "concert"
SWATCH_SIZE = 18
# Property of an option chip that becomes icon only after the others (see ViewerBar.apply_compact_level).
COLLAPSES_LAST_PROPERTY = "collapses_last"


class ZoomOptions(QWidget):
    """Time zoom (out and in) in the bar of the viewers that move with time (roll, tablature, drums, percussion and
    voice)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.zoom_out_button = IconButton("ph.magnifying-glass-minus", lambda: tip("zoom_out"), size=30)
        self.zoom_in_button = IconButton("ph.magnifying-glass-plus", lambda: tip("zoom_in"), size=30)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_1)
        layout.addWidget(self.zoom_out_button)
        layout.addWidget(self.zoom_in_button)
        zoom_text = lambda: self.tr("Makes the notes wider or narrower in time. Zoom in to read a fast passage, zoom "
                                    "out to see the whole shape.")
        explain(self.zoom_out_button, lambda: self.tr("Zoom"), zoom_text, "zoom_out")
        explain(self.zoom_in_button, lambda: self.tr("Zoom"), zoom_text, "zoom_in")


class DrumOptions(QWidget):
    """Lanes or Staff, Kit (the drum drawing), Show pieces (a menu with a checkbox per lane) and the zoom."""

    layout_chosen = Signal(str)
    hidden_lanes_changed = Signal(tuple)
    kit_toggled = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.layout_control = SegmentedControl()
        self.layout_control.add_option(DRUM_LAYOUT_LANES, lambda: self.tr("Lanes"),
                                       lambda: self.tr("One lane per piece of the kit"), "ph.rows")
        self.layout_control.add_option(DRUM_LAYOUT_STAFF, lambda: self.tr("Staff"),
                                       lambda: self.tr("The hits on a drum staff"), "ph.music-notes")
        self.layout_control.set_current(DRUM_LAYOUT_LANES)
        self.layout_control.selected.connect(self.layout_chosen)
        explain(self.layout_control, lambda: self.tr("Lanes or Staff"),
                lambda: self.tr("Lanes draws one row per piece of the kit, easy to follow. Staff writes the hits on a "
                                "drum staff, to read them as sheet music."))
        enable_reset_on_right_click(self.layout_control, lambda: self._reset_layout(), lambda: self.tr("Lanes"))
        self.kit_button = ChipButton(lambda: self.tr("Kit"), "ph.disc",
                                     lambda: self.tr("Show the drum kit lighting up with each hit"), is_checkable=True)
        self.kit_button.setChecked(True)
        self.kit_button.toggled.connect(self.kit_toggled)
        explain(self.kit_button, lambda: self.tr("Kit"),
                lambda: self.tr("Shows a drum kit that lights up with each hit. Use it to learn which piece to hit."))
        enable_reset_on_right_click(self.kit_button, lambda: self.kit_button.setChecked(True), lambda: self.tr("On"))
        self.pieces_menu = QMenu(self)
        self.lane_actions: dict[str, QAction] = {}
        for lane in DRUM_LANES:
            action = self.pieces_menu.addAction("")
            action.setCheckable(True)
            action.setChecked(True)
            bind_text(action, lambda name=lane: lane_label(name))
            action.toggled.connect(lambda _checked: self.hidden_lanes_changed.emit(self.hidden_lanes()))
            self.lane_actions[lane] = action
        self.pieces_button = ChipButton(lambda: self.tr("Pieces"), "ph.eye",
                                        lambda: self.tr("Choose which pieces to show"))
        self.pieces_button.setMenu(self.pieces_menu)
        self.pieces_button.setPopupMode(ChipButton.ToolButtonPopupMode.InstantPopup)
        explain(self.pieces_button, lambda: self.tr("Pieces"),
                lambda: self.tr("Chooses which pieces of the kit are drawn. Hide the ones you do not need to read "
                                "a simpler pattern."))
        enable_reset_on_right_click(self.pieces_button, lambda: self._reset_pieces(), lambda: self.tr("All pieces"))
        self.zoom = ZoomOptions()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        layout.addWidget(self.layout_control)
        layout.addWidget(self.kit_button)
        layout.addWidget(self.pieces_button)
        layout.addWidget(self.zoom)

    def hidden_lanes(self) -> tuple[str, ...]:
        return tuple(lane for lane, action in self.lane_actions.items() if not action.isChecked())

    def set_options(self, layout_name: str, hidden_lanes: tuple[str, ...], is_kit_visible: bool) -> None:
        """Shows the saved options without notifying."""
        self.layout_control.set_current(layout_name)
        self.kit_button.blockSignals(True)
        self.kit_button.setChecked(is_kit_visible)
        self.kit_button.blockSignals(False)
        for lane, action in self.lane_actions.items():
            action.blockSignals(True)
            action.setChecked(lane not in hidden_lanes)
            action.blockSignals(False)

    def _reset_layout(self) -> None:
        self.layout_control.choose(DRUM_LAYOUT_LANES)

    def _reset_pieces(self) -> None:
        for action in self.lane_actions.values():
            action.blockSignals(True)
            action.setChecked(True)
            action.blockSignals(False)
        self.hidden_lanes_changed.emit(())


class VoiceOptions(QWidget):
    """Roll, Karaoke or Both; Lyrics, Original curve, My voice (the microphone pitch, off on opening) and the zoom.
    With only the karaoke, the roll options are disabled."""

    lyrics_toggled = Signal(bool)
    curve_toggled = Signal(bool)
    my_voice_toggled = Signal(bool)
    my_voice_bars_requested = Signal()
    mode_chosen = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.mode_control = SegmentedControl()
        self.mode_control.add_option("roll", lambda: self.tr("Roll"),
                                     lambda: self.tr("The notes on a pitch grid with the keyboard"),
                                     "ph.keyboard")
        self.mode_control.add_option("karaoke", lambda: self.tr("Karaoke"),
                                     lambda: self.tr("The lyrics, karaoke style"),
                                     "ph.text-aa")
        self.mode_control.add_option("both", lambda: self.tr("Both"),
                                     lambda: self.tr("The roll with the karaoke beside it"),
                                     "ph.columns")
        self.mode_control.set_current("both")
        self.mode_control.selected.connect(self.mode_chosen)
        explain(self.mode_control, lambda: self.tr("Roll, Karaoke or Both"),
                lambda: self.tr("Roll shows the pitch of the voice on a keyboard grid. Karaoke shows the lyrics line "
                                "by line. Both shows them side by side."))
        enable_reset_on_right_click(self.mode_control, lambda: self.mode_chosen.emit(VOICE_MODE_AUTOMATIC),
                                    lambda: self.tr("Both with lyrics, Roll without"))
        self.lyrics_button = ChipButton(lambda: self.tr("Lyrics"), "ph.quotes",
                                        lambda: self.tr("Show the lyrics on the bars"), is_checkable=True)
        self.lyrics_button.setChecked(True)
        self.lyrics_button.toggled.connect(self.lyrics_toggled)
        explain(self.lyrics_button, lambda: self.tr("Lyrics"),
                lambda: self.tr("Writes the words on the bars of the roll, so you know what to sing on each note."))
        enable_reset_on_right_click(self.lyrics_button, lambda: self.lyrics_button.setChecked(True),
                                    lambda: self.tr("On"))
        self.curve_button = ChipButton(lambda: self.tr("Original curve"), "ph.activity",
                                       lambda: self.tr("Show the pitch of the original voice"), is_checkable=True)
        self.curve_button.setChecked(True)
        self.curve_button.toggled.connect(self.curve_toggled)
        explain(self.curve_button, lambda: self.tr("Original curve"),
                lambda: self.tr("Draws the exact pitch of the original singer over the bars. Use it to hear the "
                                "slides and vibrato you want to copy."))
        enable_reset_on_right_click(self.curve_button, lambda: self.curve_button.setChecked(True),
                                    lambda: self.tr("On"))
        self.is_my_voice_blocked = False
        self.is_karaoke_only = False
        self.my_voice_button = ChipButton(lambda: self.tr("My voice"), "ph.microphone", self._my_voice_tooltip,
                                          is_checkable=True)
        self.my_voice_button.setProperty(COLLAPSES_LAST_PROPERTY, True)
        self.my_voice_button.toggled.connect(self.my_voice_toggled)
        self.my_voice_button.clicked.connect(self._on_my_voice_clicked)
        explain(self.my_voice_button, lambda: self.tr("My voice"),
                lambda: self.tr("Listens to your microphone and draws your pitch over the bars. Use it to check "
                                "if you are in tune."), is_tooltip=False)
        self._my_voice_reset = enable_reset_on_right_click(
            self.my_voice_button, lambda: self.my_voice_button.setChecked(False), lambda: self.tr("Off"))
        self.zoom = ZoomOptions()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        for widget in (self.mode_control, self.lyrics_button, self.curve_button, self.my_voice_button, self.zoom):
            layout.addWidget(widget)

    def set_mode(self, mode: str) -> None:
        """Marks the mode shown (without notifying) and disables the roll options if it is not shown."""
        self.mode_control.set_current(mode)
        is_roll_visible = mode != "karaoke"
        for widget in (self.lyrics_button, self.curve_button, self.my_voice_button, self.zoom):
            widget.setEnabled(is_roll_visible)
        self.is_karaoke_only = not is_roll_visible
        self._refresh_my_voice_tooltip()

    def set_notes_mode(self, notes_mode: str) -> None:
        """My voice is only drawn over the bars: in Scroll or Falling the chip shows disabled, says why and touching
        it takes the viewer back to Bars and turns My voice on. When blocked it turns off, to release the microphone."""
        is_blocked = bool(notes_mode)
        if is_blocked == self.is_my_voice_blocked:
            return
        self.is_my_voice_blocked = is_blocked
        if is_blocked:
            self.my_voice_button.setChecked(False)
        self.my_voice_button.setCheckable(not is_blocked)
        set_property(self.my_voice_button, "blocked", is_blocked)
        self._refresh_my_voice_tooltip()

    def _on_my_voice_clicked(self) -> None:
        if self.is_my_voice_blocked:
            self.my_voice_bars_requested.emit()

    def _my_voice_tooltip(self) -> str:
        if self.is_my_voice_blocked:
            return self.tr("My voice is drawn over the bars, not over the piano roll. Click to go back to Bars "
                           "and turn it on.")
        if self.is_karaoke_only:
            return self.tr("My voice needs the roll: choose Roll or Both.")
        return self.tr("Listens to your microphone and draws your pitch over the bars. Use it to check if you are "
                       "in tune.")

    def _refresh_my_voice_tooltip(self) -> None:
        self.my_voice_button.setToolTip(self._my_voice_tooltip())
        self._my_voice_reset.refresh_hint()

    def set_options(self, is_lyrics_visible: bool, is_curve_visible: bool) -> None:
        for button, is_checked in ((self.lyrics_button, is_lyrics_visible), (self.curve_button, is_curve_visible)):
            button.blockSignals(True)
            button.setChecked(is_checked)
            button.blockSignals(False)


class StaffPitchOptions(QWidget):
    """Written or concert pitch on the staff: it only changes something for a transposing instrument."""

    pitch_chosen = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._is_transposing = False
        self.pitch_control = SegmentedControl()
        self.pitch_control.add_option(STAFF_PITCH_WRITTEN, lambda: self.tr("Written"), self._written_tooltip)
        self.pitch_control.add_option(STAFF_PITCH_CONCERT, lambda: self.tr("Concert"), self._concert_tooltip)
        self.pitch_control.set_current(STAFF_PITCH_WRITTEN)
        self.pitch_control.selected.connect(self.pitch_chosen)
        explain(self.pitch_control, lambda: self.tr("Written or Concert"),
                lambda: self.tr("For instruments that sound higher or lower than they are written, such as the "
                                "clarinet. Written shows what the player reads; Concert shows the sounding notes."))
        enable_reset_on_right_click(self.pitch_control, lambda: self.pitch_control.choose(STAFF_PITCH_WRITTEN),
                                    lambda: self.tr("Written"))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.pitch_control)

    def _written_tooltip(self) -> str:
        if not self._is_transposing:
            return self.tr("This instrument sounds as written, so Written and Concert look the same.")
        return self.tr("Written: the notes as the player of this instrument reads them.")

    def _concert_tooltip(self) -> str:
        if not self._is_transposing:
            return self.tr("This instrument sounds as written, so Written and Concert look the same.")
        return self.tr("Concert: the notes as they sound, in concert pitch.")

    def set_state(self, pitch: str, is_transposing: bool) -> None:
        self._is_transposing = is_transposing
        self.pitch_control.set_current(pitch)
        for key in (STAFF_PITCH_WRITTEN, STAFF_PITCH_CONCERT):
            button = self.pitch_control.button(key)
            button.setEnabled(is_transposing)
        self.pitch_control.button(STAFF_PITCH_WRITTEN).setToolTip(self._written_tooltip())
        self.pitch_control.button(STAFF_PITCH_CONCERT).setToolTip(self._concert_tooltip())


class KaraokeOptions(QWidget):
    """The karaoke settings button."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.settings_button = IconButton("ph.sliders-horizontal", lambda: tip("karaoke_settings"), size=30)
        explain(self.settings_button, lambda: self.tr("Karaoke settings"),
                lambda: self.tr("Changes the colors and size of the lyrics. Use it if the karaoke is hard to read."),
                "karaoke_settings")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.settings_button)


def color_label(name: str) -> str:
    labels = {
        "fill_color": lambda: translate("KaraokeSettingsDialog", "Sung part of the line"),
        "unsung_color": lambda: translate("KaraokeSettingsDialog", "Not sung yet"),
        "past_color": lambda: translate("KaraokeSettingsDialog", "Lines already sung"),
        "upcoming_color": lambda: translate("KaraokeSettingsDialog", "Next lines"),
        "background_color": lambda: translate("KaraokeSettingsDialog", "Background"),
    }
    return labels[name]()


class ColorButton(QPushButton):
    """A color: the swatch and its code. A click opens the color picker (not native, so it looks the same on every
    system)."""

    color_chosen = Signal(str)

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title = title
        self.color = "#000000"
        self.dialog: QColorDialog | None = None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.clicked.connect(self.open_dialog)

    def set_color(self, color: str) -> None:
        self.color = color
        self.setText(color)
        self.setIcon(self._swatch(color))

    @staticmethod
    def _swatch(color: str) -> QIcon:
        pixmap = QPixmap(SWATCH_SIZE, SWATCH_SIZE)
        pixmap.fill(QColor(color))
        return QIcon(pixmap)

    def open_dialog(self) -> None:
        self.dialog = QColorDialog(QColor(self.color), self)
        self.dialog.setOption(QColorDialog.ColorDialogOption.DontUseNativeDialog)
        self.dialog.setWindowTitle(self.title)
        self.dialog.colorSelected.connect(lambda color: self.color_chosen.emit(color.name()))
        self.dialog.open()


class KaraokeSettingsDialog(QDialog):
    """Karaoke settings: lines before and after, sizes and colors. Each change is applied and saved at once;
    Reset takes everything back to factory and a right click, a single value."""

    style_changed = Signal(object)

    def __init__(self, style: KaraokeStyle, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("KaraokeSettings")
        self.style = style
        bind_call(self, lambda: self.setWindowTitle(self.tr("Karaoke settings")))
        self.spins: dict[str, QSpinBox] = {}
        form = QFormLayout()
        form.setSpacing(theme.SPACE_3)
        number_labels = {
            "lines_before": lambda: self.tr("Lines before the current one"),
            "lines_after": lambda: self.tr("Lines after the current one"),
            "current_size": lambda: self.tr("Size of the current line"),
            "other_size": lambda: self.tr("Size of the other lines"),
        }
        defaults = KaraokeStyle()
        for name, label_text in number_labels.items():
            spin = QSpinBox()
            spin.setRange(*LIMITS[name])
            if name.endswith("_size"):
                spin.setSuffix(" px")
            spin.valueChanged.connect(lambda value, field=name: self._change(field, value))
            default_value = getattr(defaults, name)
            enable_reset_on_right_click(spin, lambda field=name, value=default_value: self._change(field, value),
                                        f"{default_value}{' px' if name.endswith('_size') else ''}")
            self.spins[name] = spin
            label = QLabel()
            bind_text(label, label_text)
            form.addRow(label, spin)
        self.color_buttons: dict[str, ColorButton] = {}
        for name in COLOR_FIELDS:
            button = ColorButton(color_label(name))
            button.color_chosen.connect(lambda color, field=name: self._change(field, color))
            default_color = getattr(defaults, name)
            enable_reset_on_right_click(button, lambda field=name, value=default_color: self._change(field, value),
                                        default_color)
            self.color_buttons[name] = button
            label = QLabel()
            bind_text(label, lambda field=name: color_label(field))
            form.addRow(label, button)
        self.reset_button = QPushButton()
        bind_text(self.reset_button, lambda: self.tr("Reset"))
        bind_tooltip(self.reset_button, lambda: self.tr("Back to the factory values"))
        self.reset_button.clicked.connect(self.reset)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.addButton(self.reset_button, QDialogButtonBox.ButtonRole.ResetRole)
        buttons.rejected.connect(self.close)
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.SPACE_4)
        layout.addLayout(form)
        layout.addWidget(buttons)
        self.show_style(style)

    def show_style(self, style: KaraokeStyle) -> None:
        """Puts the values in the controls without notifying."""
        self.style = style
        for name, spin in self.spins.items():
            spin.blockSignals(True)
            spin.setValue(getattr(style, name))
            spin.blockSignals(False)
        for name, button in self.color_buttons.items():
            button.set_color(getattr(style, name))

    def _change(self, name: str, value) -> None:
        style = style_with(self.style, name, value)
        if style == self.style:
            return
        self.show_style(style)
        self.style_changed.emit(style)

    def reset(self) -> None:
        self.show_style(KaraokeStyle())
        self.style_changed.emit(self.style)

