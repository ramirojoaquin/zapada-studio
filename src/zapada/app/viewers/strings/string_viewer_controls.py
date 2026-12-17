"""Options of the string viewers in their bar (Instrument, Tuning, Capo, Position, Fingers/Notes/Intervals,
Strum/Tablature, Pattern and Compact) and who builds their notes.

`StringViewerOptions` is the row of controls of a viewer; each control goes back to its default value with a right
click. `StringViewers` gathers the 4 viewers as `fingering_viewers.FingeringViewers` gathers the fingering ones:
their widgets, their options (`view_state.StringViewerSettings`, saved per work in view.json `stage.viewer_options`)
and, with the part and the notes the work view passes, the notes on the strings of each viewer, rebuilt only when
something that moves them changes (notes, instrument, tuning, capo, position, transposition).
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget

from zapada.app.ui import theme
from zapada.app.ui.bar_help import explain
from zapada.app.ui.bar_layout import Zone
from zapada.app.ui.controls import ChipButton, FittedComboBox, SegmentedControl
from zapada.app.ui.data_names import instrument_name, tuning_name
from zapada.app.ui.live_text import bind_call, bind_text, bind_tooltip, relabel_combo
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.ui.zone_bar import set_zone
from zapada.app.viewers.song_viewer_options import ZoomOptions
from zapada.app.viewers.strings.string_layout import (
    BASS_KIND,
    BOWED_KIND,
    FINGERS,
    GUITAR_KIND,
    INTERVALS,
    NOTE_LANE,
    NOTES,
    UKULELE_KIND,
    position_name,
)
from zapada.app.viewers.strings.string_viewer import StringScene, StringViewerScene, StringViewerWidget
from zapada.app.viewers.viewer_catalog import (
    BASS_VIEWER,
    BOWED_VIEWER,
    GUITAR_VIEWER,
    UKULELE_VIEWER,
    string_viewer_instrument,
    string_viewer_instruments,
)
from zapada.audio.playback_clock import PlaybackClock
from zapada.instruments.bowed import POSITIONS
from zapada.instruments.model import Instrument
from zapada.instruments.string_notes import (
    StringNotes,
    build_bowed_notes,
    build_fretted_notes,
    build_harmony,
    build_strums,
)
from zapada.instruments.tablature import instrument_neck
from zapada.score.harmony import CapoSuggestion, Key, suggest_capo
from zapada.transcription.glides import GlidePaths
from zapada.works.view_state import (
    CAPO_VIEWERS,
    MAX_CAPO_FRET,
    MAX_POSITION,
    STRUM_LANE,
    STRUM_PATTERNS,
    TABLATURE_LANE,
    StringViewerSettings,
    ViewerOptions,
    string_viewer_options,
    string_viewer_settings,
)

STRING_VIEWER_KINDS = {GUITAR_VIEWER: GUITAR_KIND, BASS_VIEWER: BASS_KIND, UKULELE_VIEWER: UKULELE_KIND,
                       BOWED_VIEWER: BOWED_KIND}


def default_lane(kind: str) -> str:
    return STRUM_LANE if kind == UKULELE_KIND else NOTE_LANE if kind == BOWED_KIND else TABLATURE_LANE


def tuning_of(instrument: Instrument, name: str) -> tuple[int, ...]:
    """The strings of the chosen tuning (the first if the instrument does not have it)."""
    return next((tuning.strings for tuning in instrument.tunings if tuning.name == name), instrument.strings)


def position_zone(position: int) -> tuple[int, int] | None:
    """The frets of the zone chosen in Position: from finger 1 to 4 (None is automatic)."""
    return (position, position + 3) if position else None


def label_modes_of(kind: str) -> tuple[str, ...]:
    """What each dot can say: the degree in the chord only on the guitar and the ukulele."""
    return (FINGERS, NOTES, INTERVALS) if kind in (GUITAR_KIND, UKULELE_KIND) else (FINGERS, NOTES)


def build_string_scene(viewer: str, instrument: Instrument, settings: StringViewerSettings, index, harmony,
                       transpose: int) -> StringScene:
    """The notes of the part (`index`, with starts, ends and pitches; None without notes) on the strings of a viewer,
    read with its instrument and its options; `harmony` are the notes of the work that go with the bass. Used by the
    viewer on screen and the video export (`video_frames`)."""
    kind = STRING_VIEWER_KINDS[viewer]
    glides = GlidePaths() if index is None else index.glides.shifted(transpose)
    if kind == BOWED_KIND:
        notes = StringNotes() if index is None else build_bowed_notes(
            index.starts, index.ends, index.pitches, instrument, transpose, settings.position, index.velocities)
        return StringScene(notes, instrument.strings, 0, 0, True, glides=glides)
    capo = settings.capo if kind in (GUITAR_KIND, UKULELE_KIND) else 0
    neck = instrument_neck(instrument, tuning_of(instrument, settings.tuning), capo, position_zone(settings.position))
    notes = StringNotes() if index is None else build_fretted_notes(
        index.starts, index.ends, index.pitches, instrument, transpose, neck, index.velocities)
    scene = StringScene(notes, neck.tuning, neck.capo, neck.frets, not instrument.frets, glides=glides)
    if kind == BASS_KIND and harmony is not None and harmony is not index:
        scene.harmony = build_harmony(harmony.starts, harmony.ends, harmony.pitches, transpose)
    if kind == UKULELE_KIND:
        scene.strums = build_strums(notes, settings.pattern)
    return scene


def show_string_settings(scene: StringViewerScene, viewer: str, settings: StringViewerSettings, color: QColor) -> None:
    """What does not move the notes: what each dot says, the lane, the panel and the lane shown and the part color."""
    kind = STRING_VIEWER_KINDS[viewer]
    scene.set_labels(settings.labels if settings.labels in label_modes_of(kind) else FINGERS)
    scene.set_lane(settings.lane or default_lane(kind))
    scene.set_parts_shown(settings.is_chord_shown, settings.is_lane_shown)
    scene.set_note_color(color)


class StringViewerOptions(QWidget):
    """The options of a string viewer in its bar. Emits `changed` with the new options."""

    changed = Signal(object)
    capo_suggestion_requested = Signal()

    def __init__(self, viewer: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.viewer = viewer
        self.kind = STRING_VIEWER_KINDS[viewer]
        self.settings = StringViewerSettings()
        is_fretted = self.kind != BOWED_KIND
        self.instrument_combo = self._combo(
            lambda: self.tr("Instrument"),
            lambda: self.tr("The instrument this part is read on. Pick the one you play, so the fingering fits it."))
        for instrument in string_viewer_instruments(viewer):
            self.instrument_combo.addItem(instrument.name, instrument.id)
        relabel_combo(self, self.instrument_combo, instrument_name)
        self.instrument_combo.activated.connect(
            lambda index: self._emit(instrument=self.instrument_combo.itemData(index), tuning=""))
        self.tuning_combo = self._combo(
            lambda: self.tr("Tuning"),
            lambda: self.tr("How the strings are tuned. Change it if your instrument is tuned differently, for "
                            "example a lower tuning."))
        self.tuning_combo.activated.connect(lambda index: self._emit(tuning=self.tuning_combo.itemData(index)))
        self.tuning_combo.setVisible(is_fretted)
        relabel_combo(self, self.tuning_combo, tuning_name)
        self.capo_combo = self._combo(
            lambda: self.tr("Capo"),
            lambda: self.tr("The fret where the capo clamps the strings. It moves the whole neck, so the shapes "
                            "get easier or harder."))
        bind_call(self, self._fill_capo)
        self.capo_combo.activated.connect(lambda index: self._emit(capo=index))
        self.capo_combo.setVisible(self.kind in (GUITAR_KIND, UKULELE_KIND))
        self.suggest_capo_button = QPushButton()
        self.suggest_capo_button.setObjectName("SuggestCapo")
        self.suggest_capo_button.setProperty("variant", "ghost")
        self.suggest_capo_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.suggest_capo_button.setCursor(Qt.CursorShape.PointingHandCursor)
        bind_text(self.suggest_capo_button, lambda: self.tr("Suggest capo"))
        self.suggest_capo_hint = ""
        explain(self.suggest_capo_button, lambda: self.tr("Suggest capo"), self._capo_text, is_tooltip=False)
        bind_tooltip(self.suggest_capo_button, self._capo_tooltip)
        self.suggest_capo_button.clicked.connect(self.capo_suggestion_requested)
        self.suggest_capo_button.setVisible(self.kind in (GUITAR_KIND, UKULELE_KIND))
        self.position_combo = self._combo(
            lambda: self.tr("Position"),
            lambda: self.tr("Where on the neck the fingering is built. Leave it on automatic, or pick a position to "
                            "play the part higher up the neck."))
        bind_call(self, self._fill_positions)
        self.position_combo.activated.connect(lambda index: self._emit(position=index))
        self.label_modes = label_modes_of(self.kind)
        self.labels_control = SegmentedControl()
        self.labels_control.add_option(FINGERS, lambda: self.tr("Fingers"),
                                       lambda: self.tr("Writes the finger to use inside each dot"))
        self.labels_control.add_option(NOTES, lambda: self.tr("Notes"),
                                       lambda: self.tr("Writes the name of the note inside each dot"))
        if INTERVALS in self.label_modes:
            self.labels_control.add_option(INTERVALS, lambda: self.tr("Intervals"),
                                           lambda: self.tr("Writes the degree in the chord inside each dot"))
        self.labels_control.selected.connect(lambda key: self._emit(labels=key))
        explain(self.labels_control, lambda: self.tr("Dot labels"),
                lambda: self.tr("What is written inside each dot of the neck: the finger, the note name or, for "
                                "chords, the interval. Use Fingers to learn the shape, Notes to learn the neck."))
        self.pattern_combo = self._combo(
            lambda: self.tr("Strumming pattern"),
            lambda: self.tr("How the chords are strummed. Use the suggested pattern, or keep it simple with down "
                            "strokes only."))
        bind_call(self, self._fill_patterns)
        self.pattern_combo.activated.connect(lambda index: self._emit(pattern=STRUM_PATTERNS[index]))
        self.pattern_combo.setVisible(self.kind == UKULELE_KIND)
        # The panel beside the neck and the lane under it are toggles of Show; both off leaves only the neck. The
        # ukulele's Strum or Tab is part of the notes control of the bar (`notes_modes.OWN_VARIANTS`).
        if self.kind in (GUITAR_KIND, UKULELE_KIND):
            self.chord_button = ChipButton(lambda: self.tr("Chord"), "ph.squares-four",
                                           lambda: self.tr("Show the chord beside the neck"), is_checkable=True)
            explain(self.chord_button, lambda: self.tr("Chord"),
                    lambda: self.tr("Shows the chord that sounds and the next ones beside the neck. Turn it off to "
                                    "give the neck more room."))
        else:
            self.chord_button = ChipButton(lambda: self.tr("Note"), "ph.squares-four",
                                           lambda: self.tr("Show the note beside the neck"), is_checkable=True)
            explain(self.chord_button, lambda: self.tr("Note"),
                    lambda: self.tr("Shows the note that sounds, with its string and finger, beside the neck. Turn it "
                                    "off to give the neck more room."))
        self.lane_button = ChipButton(lambda: self.tr("Lane"), "ph.rows",
                                      lambda: self.tr("Show the lane under the neck"), is_checkable=True)
        explain(self.lane_button, lambda: self.tr("Lane"),
                lambda: self.tr("Shows the notes running under the neck. Turn it and the chord off to see only the "
                                "neck when the viewer is short of room."))
        self.chord_button.clicked.connect(lambda is_checked: self._emit(is_chord_shown=is_checked))
        self.lane_button.clicked.connect(lambda is_checked: self._emit(is_lane_shown=is_checked))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        # The time zoom of the lane, as in every viewer that moves with time (the wheel does the same).
        self.zoom = set_zone(ZoomOptions(), Zone.VIEW)
        for widget in (self.instrument_combo, self.tuning_combo, self.capo_combo, self.suggest_capo_button,
                       self.position_combo, self.labels_control, self.pattern_combo, self.chord_button,
                       self.lane_button, self.zoom):
            layout.addWidget(widget)
        set_zone(self.chord_button, Zone.SHOW)
        set_zone(self.lane_button, Zone.SHOW)
        defaults = StringViewerSettings()
        resets = ((self.instrument_combo, {"instrument": "", "tuning": ""}), (self.tuning_combo, {"tuning": ""}),
                  (self.capo_combo, {"capo": defaults.capo}), (self.suggest_capo_button, {"capo": defaults.capo}),
                  (self.position_combo, {"position": defaults.position}),
                  (self.labels_control, {"labels": defaults.labels}),
                  (self.pattern_combo, {"pattern": defaults.pattern}),
                  (self.chord_button, {"is_chord_shown": defaults.is_chord_shown}),
                  (self.lane_button, {"is_lane_shown": defaults.is_lane_shown}))
        for widget, values in resets:
            enable_reset_on_right_click(widget, lambda values=values: self._emit(**values))

    def _capo_text(self) -> str:
        return self.tr("Suggests the capo fret that leaves the most chords of the song in open shapes. If the chords "
                       "are not read yet, they are read from the audio first.")

    def _capo_tooltip(self) -> str:
        return self.suggest_capo_hint or self._capo_text()

    def show_capo_suggestion(self, suggestion: CapoSuggestion | None) -> None:
        """Leaves in the button tooltip which shapes remain with the suggested capo; without chords, the button asks
        for them."""
        if suggestion is None:
            self.suggest_capo_hint = ""
        else:
            self.suggest_capo_hint = self.tr("Capo {fret}: {shapes} ({open} of %n chords open)", None,
                                             suggestion.total_count).format(
                fret=suggestion.fret, shapes=" ".join(suggestion.shapes[:8]), open=suggestion.open_count)
        self.suggest_capo_button.setToolTip(self._capo_tooltip())

    def _combo(self, name, text) -> FittedComboBox:
        combo = FittedComboBox()
        explain(combo, name, text)
        return combo

    def _fill_capo(self) -> None:
        self.capo_combo.clear()
        self.capo_combo.addItem(self.tr("No capo"))
        for fret in range(1, MAX_CAPO_FRET + 1):
            self.capo_combo.addItem(self.tr("Capo {fret}").format(fret=fret))
        self.capo_combo.setCurrentIndex(self.settings.capo)

    def _fill_positions(self) -> None:
        self.position_combo.clear()
        self.position_combo.addItem(self.tr("Automatic position"))
        if self.kind == BOWED_KIND:
            for position in POSITIONS:
                self.position_combo.addItem(position_name(position))
        else:
            for fret in range(1, MAX_POSITION + 1):
                self.position_combo.addItem(self.tr("Position {fret}").format(fret=fret))
        self.position_combo.setCurrentIndex(min(self.settings.position, self.position_combo.count() - 1))

    def _fill_patterns(self) -> None:
        self.pattern_combo.clear()
        for label in (self.tr("Suggested pattern"), self.tr("Down only"), self.tr("Down and up")):
            self.pattern_combo.addItem(label)
        self.pattern_combo.setCurrentIndex(STRUM_PATTERNS.index(self.settings.pattern))

    def _emit(self, **values) -> None:
        self.changed.emit(replace(self.settings, **values))

    def show_settings(self, settings: StringViewerSettings, instrument: Instrument) -> None:
        """Shows the current options and the instrument it reads with (the one of the part if no other was chosen)."""
        self.settings = settings
        self.instrument_combo.setCurrentIndex(max(0, self.instrument_combo.findData(instrument.id)))
        self.tuning_combo.clear()
        for tuning in instrument.tunings:
            self.tuning_combo.addItem(tuning_name(tuning.name), tuning.name)
        self.tuning_combo.setCurrentIndex(max(0, self.tuning_combo.findData(settings.tuning)))
        self.tuning_combo.setEnabled(len(instrument.tunings) > 1)
        self.capo_combo.setCurrentIndex(settings.capo)
        self.position_combo.setCurrentIndex(min(settings.position, self.position_combo.count() - 1))
        labels = settings.labels if settings.labels in self.label_modes else FINGERS
        self.labels_control.set_current(labels)
        self.pattern_combo.setCurrentIndex(STRUM_PATTERNS.index(settings.pattern))
        self.pattern_combo.setEnabled((settings.lane or default_lane(self.kind)) == STRUM_LANE)
        self.chord_button.setChecked(settings.is_chord_shown)
        self.lane_button.setChecked(settings.is_lane_shown)


class StringViewers(QObject):
    """The 4 string viewers of the stage: widgets, per work options and the notes of each one. `options_changed` says
    an option changed: the work view applies the viewers again and saves."""

    options_changed = Signal()
    # The lane each viewer shows (strum or tablature on the ukulele): the notes control of its bar marks it.
    lane_applied = Signal(str, str)
    chords_requested = Signal()  # suggesting the capo was asked and there are no chords yet: read them from the audio

    def __init__(self, clock: PlaybackClock, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.canvases = {viewer: StringViewerWidget(clock, kind) for viewer, kind in STRING_VIEWER_KINDS.items()}
        self.option_widgets = {viewer: StringViewerOptions(viewer) for viewer in STRING_VIEWER_KINDS}
        self._settings: dict[str, StringViewerSettings] = {}
        self._keys: dict[str, tuple] = {}
        self._shifts: dict[str, int] = {}
        self._capo_suggestion: CapoSuggestion | None = None
        self._is_capo_pending = False  # waiting for the chords to set the suggested capo
        self.capo = 0  # the capo of the work: shared by the guitar, the ukulele and the chord sheet
        for viewer, control in self.option_widgets.items():
            control.changed.connect(lambda settings, name=viewer: self.change(name, settings))
            control.capo_suggestion_requested.connect(lambda name=viewer: self.apply_capo_suggestion(name))
            control.zoom.zoom_in_button.clicked.connect(lambda _=False, name=viewer: self.canvases[name].zoom(1))
            control.zoom.zoom_out_button.clicked.connect(lambda _=False, name=viewer: self.canvases[name].zoom(-1))

    def set_chord_symbols(self, symbols: Sequence[str], key: Key | None) -> None:
        """The chords of the song (each symbol as many times as it sounds) to suggest the capo."""
        self._capo_suggestion = suggest_capo(symbols, key)
        for control in self.option_widgets.values():
            control.show_capo_suggestion(self._capo_suggestion)
        if self._is_capo_pending and self._capo_suggestion is not None:
            self._is_capo_pending = False
            self.set_capo(self._capo_suggestion.fret)

    def apply_capo_suggestion(self, _viewer: str) -> None:
        """Sets the suggested capo; if there are no chords yet, it asks for them and sets it when they arrive."""
        if self._capo_suggestion is not None:
            self.set_capo(self._capo_suggestion.fret)
        else:
            self._is_capo_pending = True
            self.chords_requested.emit()

    def set_chord_style(self, key: Key | None, style: str, is_simplified: bool) -> None:
        for canvas in self.canvases.values():
            canvas.set_chord_style(key, style, is_simplified)

    def settings_of(self, viewer: str) -> StringViewerSettings:
        settings = self._settings.get(viewer, StringViewerSettings())
        return replace(settings, capo=self.capo) if viewer in CAPO_VIEWERS else settings

    def set_capo(self, fret: int) -> None:
        """Changes the capo of the work in all the viewers that use it."""
        fret = max(0, min(MAX_CAPO_FRET, fret))
        if fret != self.capo:
            self.capo = fret
            self.options_changed.emit()

    def options(self) -> ViewerOptions:
        """The chosen options (without the default ones) for view.json `stage.viewer_options`."""
        chosen = {viewer: string_viewer_options(replace(settings, capo=0))
                  for viewer, settings in self._settings.items()}
        return {viewer: values for viewer, values in chosen.items() if values}

    def set_options(self, options: ViewerOptions, capo: int = 0) -> None:
        """The saved options of the work being opened (the missing ones, by default) and its capo; those of a viewer
        that is not a string one are ignored."""
        self.capo = capo
        self._is_capo_pending = False
        self._settings = {viewer: string_viewer_settings(viewer, values) for viewer, values in options.items()
                          if viewer in STRING_VIEWER_KINDS}
        self._keys.clear()
        self._shifts.clear()

    def change(self, viewer: str, settings: StringViewerSettings) -> None:
        """An option changed in the bar."""
        if viewer in CAPO_VIEWERS and settings.capo != self.capo:
            self.capo = settings.capo
        self._settings[viewer] = settings
        self.options_changed.emit()

    def toggle_compact(self, viewers: tuple[str, ...]) -> None:
        """Only the neck in the given string viewers (those of the stage): if any shows its panel or its lane, all
        hide both; otherwise, all show both."""
        if not viewers:
            return
        is_shown = not any(self.settings_of(viewer).is_chord_shown or self.settings_of(viewer).is_lane_shown
                           for viewer in viewers)
        for viewer in viewers:
            self._settings[viewer] = replace(self.settings_of(viewer), is_chord_shown=is_shown, is_lane_shown=is_shown)
        self.options_changed.emit()

    def choose_lane(self, viewer: str, lane: str) -> None:
        """Strum or Tab, from the notes control of the ukulele's bar."""
        self.change(viewer, replace(self.settings_of(viewer), lane=lane))

    def repaint(self, is_shown) -> None:
        """Repaints the viewers on the stage (`is_shown(viewer)`)."""
        for viewer, canvas in self.canvases.items():
            if is_shown(viewer):
                canvas.update()

    def octave_shift(self, viewer: str) -> int:
        return self._shifts.get(viewer, 0)

    def set_status(self, viewer: str, status: str) -> None:
        self.canvases[viewer].set_status(status)

    def apply(self, viewer: str, index, part_instrument: str, transpose: int, color: QColor, harmony) -> None:
        """Puts in the viewer the notes of its part (`index`, with starts, ends and pitches; None without notes) read
        with its instrument and its options; `harmony` are the notes of the work that go with the bass."""
        settings = self.settings_of(viewer)
        instrument = string_viewer_instrument(viewer, part_instrument, settings.instrument)
        widget = self.canvases[viewer]
        key = (id(index), None if index is None else len(index.starts), id(harmony), instrument.id, settings.tuning,
               settings.capo, settings.position, settings.pattern, transpose)
        if key != self._keys.get(viewer):
            self._keys[viewer] = key
            widget.set_string_scene(build_string_scene(viewer, instrument, settings, index, harmony, transpose))
            self._shifts[viewer] = widget.scene.notes.octave_shift()
        show_string_settings(widget, viewer, settings, color)
        self.option_widgets[viewer].show_settings(settings, instrument)
        self.lane_applied.emit(viewer, settings.lane or default_lane(STRING_VIEWER_KINDS[viewer]))
