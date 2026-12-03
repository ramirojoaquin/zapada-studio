"""Opciones de los visores de cuerdas en su barra (Instrumento, Afinación, Cejilla, Posición, Dedos/Notas/Intervalos,
Rasgueo/Tablatura, Patrón y Compacto) y quién arma sus notas.

`StringViewerOptions` es la fila de controles de un visor; cada control vuelve a su valor por omisión con clic
derecho. `StringViewers` guarda las opciones de los 4 visores (`view_state.StringViewerSettings`, se guardan por obra
en view.json) y, con la parte y las notas que le pasa la vista de obra, arma las notas en las cuerdas de cada visor
solo cuando cambia algo que las mueve (notas, ficha, afinación, cejilla, posición, transposición).
"""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QWidget

from zapada.app import theme
from zapada.app.controls import IconButton, SegmentedControl
from zapada.app.live_text import bind_call, bind_tooltip
from zapada.app.reset_default import enable_reset_on_right_click
from zapada.app.string_notes import StringNotes, build_bowed_notes, build_fretted_notes, build_harmony, build_strums
from zapada.app.string_viewer import (
    BASS_KIND, BOWED_KIND, FINGERS, GUITAR_KIND, INTERVALS, NOTE_LANE, NOTES, UKULELE_KIND, StringScene,
    StringViewerWidget, position_name,
)
from zapada.app.tablature import instrument_neck
from zapada.app.view_state import (
    MAX_CAPO_FRET, MAX_POSITION, STRUM_LANE, STRUM_PATTERNS, TABLATURE_LANE, StringViewerSettings,
)
from zapada.app.viewer_catalog import (
    BASS_VIEWER, BOWED_VIEWER, GUITAR_VIEWER, UKULELE_VIEWER, string_viewer_instrument, string_viewer_instruments,
)
from zapada.instruments.bowed import POSITIONS
from zapada.instruments.model import Instrument

STRING_VIEWER_KINDS = {GUITAR_VIEWER: GUITAR_KIND, BASS_VIEWER: BASS_KIND, UKULELE_VIEWER: UKULELE_KIND,
                       BOWED_VIEWER: BOWED_KIND}
COMBO_WIDTH = 150


def default_lane(kind: str) -> str:
    return STRUM_LANE if kind == UKULELE_KIND else NOTE_LANE if kind == BOWED_KIND else TABLATURE_LANE


def tuning_of(instrument: Instrument, name: str) -> tuple[int, ...]:
    """Las cuerdas de la afinación elegida (la primera si la ficha no la tiene)."""
    return next((tuning.strings for tuning in instrument.tunings if tuning.name == name), instrument.strings)


def position_zone(position: int) -> tuple[int, int] | None:
    """Los trastes de la zona elegida en Posición: del dedo 1 al 4 (None es automática)."""
    return (position, position + 3) if position else None


class StringViewerOptions(QWidget):
    """Las opciones de un visor de cuerdas en su barra. Emite `changed` con las opciones nuevas."""

    changed = Signal(object)

    def __init__(self, viewer: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.viewer = viewer
        self.kind = STRING_VIEWER_KINDS[viewer]
        self.settings = StringViewerSettings()
        is_fretted = self.kind != BOWED_KIND
        self.instrument_combo = self._combo(lambda: self.tr("Instrument the part is read on"))
        for instrument in string_viewer_instruments(viewer):
            self.instrument_combo.addItem(instrument.name, instrument.id)
        self.instrument_combo.activated.connect(
            lambda index: self._emit(instrument=self.instrument_combo.itemData(index), tuning=""))
        self.tuning_combo = self._combo(lambda: self.tr("Tuning"))
        self.tuning_combo.activated.connect(lambda index: self._emit(tuning=self.tuning_combo.itemData(index)))
        self.tuning_combo.setVisible(is_fretted)
        self.capo_combo = self._combo(lambda: self.tr("Capo: moves the whole neck"))
        bind_call(self, self._fill_capo)
        self.capo_combo.activated.connect(lambda index: self._emit(capo=index))
        self.capo_combo.setVisible(self.kind in (GUITAR_KIND, UKULELE_KIND))
        self.position_combo = self._combo(lambda: self.tr("Where on the neck the fingering is built"))
        bind_call(self, self._fill_positions)
        self.position_combo.activated.connect(lambda index: self._emit(position=index))
        self.label_modes = (FINGERS, NOTES, INTERVALS) if self.kind in (GUITAR_KIND, UKULELE_KIND) else (FINGERS, NOTES)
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
        for widget in (self.instrument_combo, self.tuning_combo, self.capo_combo, self.position_combo,
                       self.labels_control, self.lane_control, self.pattern_combo, self.compact_button):
            layout.addWidget(widget)
        defaults = StringViewerSettings()
        resets = ((self.instrument_combo, {"instrument": "", "tuning": ""}), (self.tuning_combo, {"tuning": ""}),
                  (self.capo_combo, {"capo": defaults.capo}), (self.position_combo, {"position": defaults.position}),
                  (self.labels_control, {"labels": defaults.labels}), (self.lane_control, {"lane": ""}),
                  (self.pattern_combo, {"pattern": defaults.pattern}),
                  (self.compact_button, {"is_compact": defaults.is_compact}))
        for widget, values in resets:
            enable_reset_on_right_click(widget, lambda values=values: self._emit(**values))

    def _combo(self, tooltip) -> QComboBox:
        combo = QComboBox()
        combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        combo.setMaximumWidth(COMBO_WIDTH)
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
            self.tuning_combo.addItem(tuning.name, tuning.name)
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
    """Las opciones y las notas de los 4 visores de cuerdas del escenario."""

    settings_changed = Signal()

    def __init__(self, widgets: dict[str, StringViewerWidget], options: dict[str, StringViewerOptions],
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.widgets = widgets
        self.options = options
        self.settings: dict[str, StringViewerSettings] = {}
        self._inputs: dict[str, tuple] = {}
        self._keys: dict[str, tuple] = {}
        self._shifts: dict[str, int] = {}
        for viewer, control in options.items():
            control.changed.connect(lambda settings, name=viewer: self.change(name, settings))

    def settings_of(self, viewer: str) -> StringViewerSettings:
        return self.settings.get(viewer, StringViewerSettings())

    def set_settings(self, settings: dict[str, StringViewerSettings]) -> None:
        """Las opciones guardadas de la obra que se abre (las que faltan, por omisión)."""
        self.settings = dict(settings)
        self._inputs.clear()
        self._keys.clear()
        self._shifts.clear()

    def change(self, viewer: str, settings: StringViewerSettings) -> None:
        """Una opción cambiada en la barra: se rehace el visor con lo último que recibió y se guarda."""
        self.settings[viewer] = settings
        if viewer in self._inputs:
            self.apply(viewer, *self._inputs[viewer])
        self.settings_changed.emit()

    def toggle_compact(self, viewers: tuple[str, ...]) -> None:
        """Compacto en los visores de cuerdas dados (los del escenario): si alguno no lo está, todos pasan a
        compactos; si no, ninguno."""
        is_compact = not all(self.settings_of(viewer).is_compact for viewer in viewers)
        for viewer in viewers:
            self.change(viewer, replace(self.settings_of(viewer), is_compact=is_compact))

    def octave_shift(self, viewer: str) -> int:
        return self._shifts.get(viewer, 0)

    def apply(self, viewer: str, part_instrument: str, index, harmony, transpose: int, color: QColor) -> None:
        """Pone en el visor las notas de su parte (`index`, con starts, ends y pitches; None sin notas) leídas con su
        ficha y sus opciones; `harmony` son las notas de la obra que acompañan al bajo."""
        self._inputs[viewer] = (part_instrument, index, harmony, transpose, color)
        settings = self.settings_of(viewer)
        instrument = string_viewer_instrument(viewer, part_instrument, settings.instrument)
        widget = self.widgets[viewer]
        kind = STRING_VIEWER_KINDS[viewer]
        key = (id(index), None if index is None else len(index.starts), id(harmony), instrument.id, settings.tuning,
               settings.capo, settings.position, settings.pattern, transpose)
        if key != self._keys.get(viewer):
            self._keys[viewer] = key
            widget.set_string_scene(self._build(kind, instrument, settings, index, harmony, transpose))
            self._shifts[viewer] = widget.scene.notes.octave_shift()
        widget.set_labels(settings.labels if settings.labels in self.options[viewer].label_modes else FINGERS)
        widget.set_lane(settings.lane or default_lane(kind))
        widget.set_compact(settings.is_compact)
        widget.set_note_color(color)
        self.options[viewer].show_settings(settings, instrument)

    @staticmethod
    def _build(kind: str, instrument: Instrument, settings: StringViewerSettings, index, harmony,
               transpose: int) -> StringScene:
        if kind == BOWED_KIND:
            notes = StringNotes() if index is None else build_bowed_notes(
                index.starts, index.ends, index.pitches, instrument, transpose, settings.position)
            return StringScene(notes, instrument.strings, 0, 0, True)
        capo = settings.capo if kind in (GUITAR_KIND, UKULELE_KIND) else 0
        neck = instrument_neck(instrument, tuning_of(instrument, settings.tuning), capo, position_zone(settings.position))
        notes = StringNotes() if index is None else build_fretted_notes(
            index.starts, index.ends, index.pitches, instrument, transpose, neck)
        scene = StringScene(notes, neck.tuning, neck.capo, neck.frets, not instrument.frets)
        if kind == BASS_KIND and harmony is not None and harmony is not index:
            scene.harmony = build_harmony(harmony.starts, harmony.ends, harmony.pitches, transpose)
        if kind == UKULELE_KIND:
            scene.strums = build_strums(notes, settings.pattern)
        return scene
