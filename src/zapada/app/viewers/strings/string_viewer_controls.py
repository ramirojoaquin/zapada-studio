"""Opciones de los visores de cuerdas en su barra (Instrumento, Afinación, Cejilla, Posición, Dedos/Notas/Intervalos,
Rasgueo/Tablatura, Patrón y Compacto) y quién arma sus notas.

`StringViewerOptions` es la fila de controles de un visor; cada control vuelve a su valor por omisión con clic
derecho. `StringViewers` reúne los 4 visores como `fingering_viewers.FingeringViewers` reúne los de digitación: sus
widgets, sus opciones (`view_state.StringViewerSettings`, guardadas por obra en view.json `stage.viewer_options`) y,
con la parte y las notas que le pasa la vista de obra, las notas en las cuerdas de cada visor, que se rearman solo
cuando cambia algo que las mueve (notas, ficha, afinación, cejilla, posición, transposición).
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget

from zapada.app.ui import theme
from zapada.app.ui.controls import FittedComboBox, IconButton, SegmentedControl
from zapada.app.ui.data_names import instrument_name, relabel_combo, tuning_name
from zapada.app.ui.live_text import bind_call, bind_text, bind_tooltip
from zapada.app.ui.reset_default import enable_reset_on_right_click
from zapada.app.viewers.strings.string_notes import (
    StringNotes,
    build_bowed_notes,
    build_fretted_notes,
    build_harmony,
    build_strums,
)
from zapada.app.viewers.strings.string_viewer import (
    BASS_KIND,
    BOWED_KIND,
    FINGERS,
    GUITAR_KIND,
    INTERVALS,
    NOTE_LANE,
    NOTES,
    UKULELE_KIND,
    StringScene,
    StringViewerScene,
    StringViewerWidget,
    position_name,
)
from zapada.app.viewers.strings.tablature import instrument_neck
from zapada.app.viewers.viewer_catalog import (
    BASS_VIEWER,
    BOWED_VIEWER,
    GUITAR_VIEWER,
    UKULELE_VIEWER,
    string_viewer_instrument,
    string_viewer_instruments,
)
from zapada.app.work.view_state import (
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
from zapada.audio.playback_clock import PlaybackClock
from zapada.instruments.bowed import POSITIONS
from zapada.instruments.model import Instrument
from zapada.score.harmony import CapoSuggestion, Key, suggest_capo

STRING_VIEWER_KINDS = {GUITAR_VIEWER: GUITAR_KIND, BASS_VIEWER: BASS_KIND, UKULELE_VIEWER: UKULELE_KIND,
                       BOWED_VIEWER: BOWED_KIND}


def default_lane(kind: str) -> str:
    return STRUM_LANE if kind == UKULELE_KIND else NOTE_LANE if kind == BOWED_KIND else TABLATURE_LANE


def tuning_of(instrument: Instrument, name: str) -> tuple[int, ...]:
    """Las cuerdas de la afinación elegida (la primera si la ficha no la tiene)."""
    return next((tuning.strings for tuning in instrument.tunings if tuning.name == name), instrument.strings)


def position_zone(position: int) -> tuple[int, int] | None:
    """Los trastes de la zona elegida en Posición: del dedo 1 al 4 (None es automática)."""
    return (position, position + 3) if position else None


def label_modes_of(kind: str) -> tuple[str, ...]:
    """Lo que puede decir cada punto: el grado en el acorde solo en la guitarra y el ukelele."""
    return (FINGERS, NOTES, INTERVALS) if kind in (GUITAR_KIND, UKULELE_KIND) else (FINGERS, NOTES)


def build_string_scene(viewer: str, instrument: Instrument, settings: StringViewerSettings, index, harmony,
                       transpose: int) -> StringScene:
    """Las notas de la parte (`index`, con starts, ends y pitches; None sin notas) en las cuerdas de un visor, leídas
    con su ficha y sus opciones; `harmony` son las notas de la obra que acompañan al bajo. Lo usan el visor en
    pantalla y la exportación de video (`video_frames`)."""
    kind = STRING_VIEWER_KINDS[viewer]
    if kind == BOWED_KIND:
        notes = StringNotes() if index is None else build_bowed_notes(
            index.starts, index.ends, index.pitches, instrument, transpose, settings.position, index.velocities)
        return StringScene(notes, instrument.strings, 0, 0, True)
    capo = settings.capo if kind in (GUITAR_KIND, UKULELE_KIND) else 0
    neck = instrument_neck(instrument, tuning_of(instrument, settings.tuning), capo, position_zone(settings.position))
    notes = StringNotes() if index is None else build_fretted_notes(
        index.starts, index.ends, index.pitches, instrument, transpose, neck, index.velocities)
    scene = StringScene(notes, neck.tuning, neck.capo, neck.frets, not instrument.frets)
    if kind == BASS_KIND and harmony is not None and harmony is not index:
        scene.harmony = build_harmony(harmony.starts, harmony.ends, harmony.pitches, transpose)
    if kind == UKULELE_KIND:
        scene.strums = build_strums(notes, settings.pattern)
    return scene


def show_string_settings(scene: StringViewerScene, viewer: str, settings: StringViewerSettings, color: QColor) -> None:
    """Lo que no mueve las notas: qué dice cada punto, el carril, compacto y el color de la parte."""
    kind = STRING_VIEWER_KINDS[viewer]
    scene.set_labels(settings.labels if settings.labels in label_modes_of(kind) else FINGERS)
    scene.set_lane(settings.lane or default_lane(kind))
    scene.set_compact(settings.is_compact)
    scene.set_note_color(color)


class StringViewerOptions(QWidget):
    """Las opciones de un visor de cuerdas en su barra. Emite `changed` con las opciones nuevas."""

    changed = Signal(object)
    capo_suggestion_requested = Signal()

    def __init__(self, viewer: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.viewer = viewer
        self.kind = STRING_VIEWER_KINDS[viewer]
        self.settings = StringViewerSettings()
        is_fretted = self.kind != BOWED_KIND
        self.instrument_combo = self._combo(lambda: self.tr("Instrument the part is read on"))
        for instrument in string_viewer_instruments(viewer):
            self.instrument_combo.addItem(instrument.name, instrument.id)
        relabel_combo(self, self.instrument_combo, instrument_name)
        self.instrument_combo.activated.connect(
            lambda index: self._emit(instrument=self.instrument_combo.itemData(index), tuning=""))
        self.tuning_combo = self._combo(lambda: self.tr("Tuning"))
        self.tuning_combo.activated.connect(lambda index: self._emit(tuning=self.tuning_combo.itemData(index)))
        self.tuning_combo.setVisible(is_fretted)
        relabel_combo(self, self.tuning_combo, tuning_name)
        self.capo_combo = self._combo(lambda: self.tr("Capo: moves the whole neck"))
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
        bind_tooltip(self.suggest_capo_button, self._capo_tooltip)
        self.suggest_capo_button.clicked.connect(self.capo_suggestion_requested)
        self.suggest_capo_button.setVisible(self.kind in (GUITAR_KIND, UKULELE_KIND))
        self.position_combo = self._combo(lambda: self.tr("Where on the neck the fingering is built"))
        bind_call(self, self._fill_positions)
        self.position_combo.activated.connect(lambda index: self._emit(position=index))
        self.label_modes = label_modes_of(self.kind)
        self.labels_control = SegmentedControl()
        self.labels_control.add_option(FINGERS, lambda: self.tr("Fingers"), lambda: self.tr("Finger in each dot"))
        self.labels_control.add_option(NOTES, lambda: self.tr("Notes"), lambda: self.tr("Note name in each dot"))
        if INTERVALS in self.label_modes:
            self.labels_control.add_option(INTERVALS, lambda: self.tr("Intervals"),
                                           lambda: self.tr("Degree in the chord in each dot"))
        self.labels_control.selected.connect(lambda key: self._emit(labels=key))
        self.lane_control = SegmentedControl()
        self.lane_control.add_option(STRUM_LANE, lambda: self.tr("Strum"), lambda: self.tr("Suggested strumming"))
        self.lane_control.add_option(TABLATURE_LANE, lambda: self.tr("Tablature"), lambda: self.tr("Tablature lane"))
        self.lane_control.selected.connect(lambda key: self._emit(lane=key))
        self.lane_control.setVisible(self.kind == UKULELE_KIND)
        self.pattern_combo = self._combo(lambda: self.tr("Strumming pattern"))
        bind_call(self, self._fill_patterns)
        self.pattern_combo.activated.connect(lambda index: self._emit(pattern=STRUM_PATTERNS[index]))
        self.pattern_combo.setVisible(self.kind == UKULELE_KIND)
        self.compact_button = IconButton("ph.arrows-in", lambda: self.tr("Compact: only the neck"), is_checkable=True,
                                         size=30)
        self.compact_button.clicked.connect(lambda is_checked: self._emit(is_compact=is_checked))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.SPACE_2)
        for widget in (self.instrument_combo, self.tuning_combo, self.capo_combo, self.suggest_capo_button,
                       self.position_combo, self.labels_control, self.lane_control, self.pattern_combo, self.compact_button):
            layout.addWidget(widget)
        defaults = StringViewerSettings()
        resets = ((self.instrument_combo, {"instrument": "", "tuning": ""}), (self.tuning_combo, {"tuning": ""}),
                  (self.capo_combo, {"capo": defaults.capo}), (self.suggest_capo_button, {"capo": defaults.capo}), (self.position_combo, {"position": defaults.position}),
                  (self.labels_control, {"labels": defaults.labels}), (self.lane_control, {"lane": ""}),
                  (self.pattern_combo, {"pattern": defaults.pattern}),
                  (self.compact_button, {"is_compact": defaults.is_compact}))
        for widget, values in resets:
            enable_reset_on_right_click(widget, lambda values=values: self._emit(**values))

    def _capo_tooltip(self) -> str:
        return self.suggest_capo_hint or self.tr(
            "Suggest the capo fret that leaves the most chords of the song in open shapes. "
            "If the chords are not read yet, they are read from the audio first.")

    def show_capo_suggestion(self, suggestion: CapoSuggestion | None) -> None:
        """Deja en la ayuda del botón qué formas quedan con la cejilla sugerida; sin acordes, el botón los pide."""
        if suggestion is None:
            self.suggest_capo_hint = ""
        else:
            self.suggest_capo_hint = self.tr("Capo {fret}: {shapes} ({open} of {total} chords open)").format(
                fret=suggestion.fret, shapes=" ".join(suggestion.shapes[:8]), open=suggestion.open_count,
                total=suggestion.total_count)
        self.suggest_capo_button.setToolTip(self._capo_tooltip())

    def _combo(self, tooltip) -> FittedComboBox:
        combo = FittedComboBox()
        bind_tooltip(combo, tooltip)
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
        """Muestra las opciones vigentes y la ficha con la que se lee (la de la parte si no se eligió otra)."""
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
        self.lane_control.set_current(settings.lane or default_lane(self.kind))
        self.pattern_combo.setCurrentIndex(STRUM_PATTERNS.index(settings.pattern))
        self.pattern_combo.setEnabled((settings.lane or default_lane(self.kind)) == STRUM_LANE)
        self.compact_button.setChecked(settings.is_compact)


class StringViewers(QObject):
    """Los 4 visores de cuerdas del escenario: widgets, opciones por obra y las notas de cada uno. `options_changed`
    avisa que cambió una opción: la vista de obra vuelve a aplicar los visores y guarda."""

    options_changed = Signal()
    chords_requested = Signal()  # se pidió sugerir la cejilla y todavía no hay acordes: que se lean del audio

    def __init__(self, clock: PlaybackClock, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.canvases = {viewer: StringViewerWidget(clock, kind) for viewer, kind in STRING_VIEWER_KINDS.items()}
        self.option_widgets = {viewer: StringViewerOptions(viewer) for viewer in STRING_VIEWER_KINDS}
        self._settings: dict[str, StringViewerSettings] = {}
        self._keys: dict[str, tuple] = {}
        self._shifts: dict[str, int] = {}
        self._capo_suggestion: CapoSuggestion | None = None
        self._is_capo_pending = False  # esperando los acordes para poner la cejilla sugerida
        self.capo = 0  # la cejilla de la obra: la comparten la guitarra, el ukelele y la hoja de acordes
        for viewer, control in self.option_widgets.items():
            control.changed.connect(lambda settings, name=viewer: self.change(name, settings))
            control.capo_suggestion_requested.connect(lambda name=viewer: self.apply_capo_suggestion(name))

    def set_chord_symbols(self, symbols: Sequence[str], key: Key | None) -> None:
        """Los acordes de la canción (cada símbolo tantas veces como suena) para sugerir la cejilla."""
        self._capo_suggestion = suggest_capo(symbols, key)
        for control in self.option_widgets.values():
            control.show_capo_suggestion(self._capo_suggestion)
        if self._is_capo_pending and self._capo_suggestion is not None:
            self._is_capo_pending = False
            self.set_capo(self._capo_suggestion.fret)

    def apply_capo_suggestion(self, _viewer: str) -> None:
        """Pone la cejilla sugerida; si todavía no hay acordes, los pide y la pone cuando llegan."""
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
        """Cambia la cejilla de la obra en todos los visores que la usan."""
        fret = max(0, min(MAX_CAPO_FRET, fret))
        if fret != self.capo:
            self.capo = fret
            self.options_changed.emit()

    def options(self) -> ViewerOptions:
        """Las opciones elegidas (sin las de omisión) para view.json `stage.viewer_options`."""
        chosen = {viewer: string_viewer_options(replace(settings, capo=0))
                  for viewer, settings in self._settings.items()}
        return {viewer: values for viewer, values in chosen.items() if values}

    def set_options(self, options: ViewerOptions, capo: int = 0) -> None:
        """Las opciones guardadas de la obra que se abre (las que faltan, por omisión) y su cejilla; las de un visor
        que no es de cuerdas se ignoran."""
        self.capo = capo
        self._is_capo_pending = False
        self._settings = {viewer: string_viewer_settings(viewer, values) for viewer, values in options.items()
                          if viewer in STRING_VIEWER_KINDS}
        self._keys.clear()
        self._shifts.clear()

    def change(self, viewer: str, settings: StringViewerSettings) -> None:
        """Una opción cambiada en la barra."""
        if viewer in CAPO_VIEWERS and settings.capo != self.capo:
            self.capo = settings.capo
        self._settings[viewer] = settings
        self.options_changed.emit()

    def toggle_compact(self, viewers: tuple[str, ...]) -> None:
        """Compacto en los visores de cuerdas dados (los del escenario): si alguno no lo está, todos pasan a
        compactos; si no, ninguno."""
        if not viewers:
            return
        is_compact = not all(self.settings_of(viewer).is_compact for viewer in viewers)
        for viewer in viewers:
            self._settings[viewer] = replace(self.settings_of(viewer), is_compact=is_compact)
        self.options_changed.emit()

    def repaint(self, is_shown) -> None:
        """Repinta los visores que están en el escenario (`is_shown(viewer)`)."""
        for viewer, canvas in self.canvases.items():
            if is_shown(viewer):
                canvas.update()

    def octave_shift(self, viewer: str) -> int:
        return self._shifts.get(viewer, 0)

    def set_status(self, viewer: str, status: str) -> None:
        self.canvases[viewer].set_status(status)

    def apply(self, viewer: str, index, part_instrument: str, transpose: int, color: QColor, harmony) -> None:
        """Pone en el visor las notas de su parte (`index`, con starts, ends y pitches; None sin notas) leídas con su
        ficha y sus opciones; `harmony` son las notas de la obra que acompañan al bajo."""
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
