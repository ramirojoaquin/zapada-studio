"""Fuentes de notas de la vista de obra: cuáles se ven, su lectura en segundo plano cuando cambian los archivos y
las capas, tablaturas y visores de familia que se arman con ellas."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from zapada.app.player.listening import ListeningMode
from zapada.app.tasks.error_messages import error_text
from zapada.app.ui import theme
from zapada.app.ui.data_names import note_source_name
from zapada.app.ui.live_text import Text, translate
from zapada.app.ui.track_visuals import source_color
from zapada.app.viewers.note_index import HandNoteIndex
from zapada.app.viewers.piano.piano_roll import RollLayer
from zapada.app.viewers.piano.spectrogram import SpectrogramTiles
from zapada.app.viewers.sounding_notes import TRANSCRIBED_SOURCES
from zapada.app.viewers.strings.string_viewer import FAILED_STATUS, LOADING_STATUS, NO_NOTES_STATUS
from zapada.app.viewers.viewer_catalog import (
    DRUM_VIEWER,
    PIANO_VIEWER,
    ROLL_VIEWER,
    STAFF_VIEWER,
    TABLATURE_VIEWER,
    VOICE_VIEWER,
    find_instrument,
    is_main_part,
    tablature_instrument,
)
from zapada.app.viewers.viewer_menus import part_color, part_name
from zapada.app.viewers.winds.fingering_lines import FINGERING_VIEWERS
from zapada.app.work.notes_statistics import compute_statistics
from zapada.app.work.work_loader import WorkSources, load_work_sources
from zapada.audio.live_piano import build_piano_events
from zapada.instruments.tablature import TabNotes, build_tab_notes
from zapada.score.score_reliability import REASON_TRANSCRIBED_AUDIO
from zapada.transcription.hand_overrides import HandOverrideSet
from zapada.works import library
from zapada.works.parts import Part, section_line_parts
from zapada.works.view_state import STRING_VIEWERS

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LoadedSource:
    """Fuente de notas lista para dibujar, con la fecha del archivo del que salió."""

    modified_ns: int
    index: HandNoteIndex
    pedal: list[dict]
    measure_times: np.ndarray
    measure_numbers: np.ndarray
    overrides: HandOverrideSet | None = None


class NoteSourcesMixin:
    """Las fuentes de notas de WorkView y lo que se dibuja con ellas."""

    def _update_measures(self) -> None:
        """Líneas de compás en las notas que caen y regla de la batería: los compases marcados a mano o, si no hay,
        el mapa de tempo."""
        downbeats = [] if self.markers is None else [beat.time for beat in self.markers.data.downbeats]
        if downbeats or self.paths is None:
            self.falling.set_measures(downbeats)
            self.stage.drums.set_measure_times(np.array(downbeats, dtype=np.float64))
            self.multitrack.set_measures(downbeats)
            return
        loaded = self._note_cache.get(self.chosen_source())
        if loaded is None:
            self.falling.set_measures([])
            self.stage.drums.set_measure_times(np.zeros(0))
            self.multitrack.set_measures([])
            return
        self.falling.set_measures(loaded.measure_times, loaded.measure_numbers)
        self.stage.drums.set_measure_times(loaded.measure_times)
        self.multitrack.set_measures(loaded.measure_times, loaded.measure_numbers)

    def _source_path_state(self) -> tuple:
        if self.paths is None:
            return ()
        files = [self.paths.analysis_dir / "cqt.json"] + [self.paths.notes_file(name) for name in library.NOTE_SOURCES]
        files += [self.paths.notes_file(part.notes_source) for part in self._shown_track_parts()]
        state = []
        for path in files:
            try:
                state.append((path.name, path.stat().st_mtime_ns))
            except FileNotFoundError:
                continue
        return tuple(state)

    def _poll_files(self) -> None:
        if self._source_path_state() != self._signature:
            self.stage_slots.refresh_parts()
            self.stage_slots.refresh_bars()
            self.reload_sources()

    def reload_sources(self, force: bool = False) -> None:
        """Relee las fuentes de notas y el espectrograma si cambiaron en disco."""
        if self.paths is None:
            return
        state = self._source_path_state()
        if state == self._signature and not force:
            return
        self._signature = state
        self.available_sources = library.list_available_sources(self.paths)
        default = library.pick_default_source(self.available_sources, self.settings.default_source)
        saved = self._saved_source_choice
        current = (saved[0] if saved else self.source_combo.currentData()) or default
        compare = saved[1] if saved else self.compare_combo.currentData()
        self._fill_source_combos()
        if current in self.available_sources:
            self._select_source(self.source_combo, current)
        elif self.available_sources:
            self._select_source(self.source_combo, default)
        others = [name for name in self.available_sources if name != self.source_combo.currentData()]
        if compare in self.available_sources and compare != self.source_combo.currentData():
            self._select_source(self.compare_combo, compare)
        elif others:
            self._select_source(self.compare_combo, others[0])
        self.compare_check.setEnabled(len(self.available_sources) > 1)
        if len(self.available_sources) < 2:
            self.compare_check.setChecked(False)
        if saved:
            self._saved_source_choice = (self.source_combo.currentData(), self.compare_combo.currentData())
            self._show_part_in_source_combos(self.stage_slots.part_of(PIANO_VIEWER))
        tiles = SpectrogramTiles.load(self.paths.analysis_dir)
        self.roll.set_spectrogram(tiles)
        self.falling.set_spectrogram(tiles)
        self.spectrogram_check.setEnabled(self.roll.spectrogram is not None)
        self._rebuild_layers()

    def _shown_sources(self) -> list[str]:
        """Las fuentes de la obra elegidas en el visor de piano (Fuente y, si está encendido, Comparar)."""
        names = [self.chosen_source()]
        if self.compare_check.isChecked():
            names.append(self.chosen_compare())
        return [name for name in names if name]

    def _shown_track_parts(self) -> list[Part]:
        """Las partes de los visores del escenario que se leen de su transcripción por pista (no el piano ni la
        mezcla), una vez cada una."""
        parts: list[Part] = []
        for viewer in self.stage.shown_viewers():
            part = self.stage_slots.part_of(viewer)
            if is_main_part(part):
                continue
            for shown in [part, *section_line_parts(self.stage_slots.parts, part)]:
                if shown not in parts:
                    parts.append(shown)
        return parts

    def _wanted_sources(self) -> list[str]:
        names = self._shown_sources()
        names += [part.notes_source for part in self._shown_track_parts()
                  if part.has_notes and part.notes_source not in names]
        return names

    def _is_source_current(self, name: str) -> bool:
        """Ya leída (o ya fallida) y sin cambios en disco desde entonces."""
        try:
            modified_ns = self.paths.notes_file(name).stat().st_mtime_ns
        except OSError:
            return name in self._failed_sources
        cached = self._note_cache.get(name)
        return (cached is not None and cached.modified_ns == modified_ns) or self._failed_sources.get(name) == modified_ns

    def chosen_source(self) -> str:
        """La fuente de notas elegida en Fuente, aunque el combo muestre el nombre de la parte abierta."""
        return self._saved_source_choice[0] if self._saved_source_choice else self.source_combo.currentData()

    def chosen_compare(self) -> str:
        return self._saved_source_choice[1] if self._saved_source_choice else self.compare_combo.currentData()

    def _sync_source_combos(self) -> None:
        """Con una parte que no es la de piano en el visor de piano, el rollo dibuja las notas de esa parte: Fuente
        muestra su nombre y Fuente, Comparar y su casilla quedan quietos; al volver al piano recuperan lo elegido."""
        part = self.stage_slots.part_of(PIANO_VIEWER)
        if is_main_part(part):
            if self._saved_source_choice is None:
                return
            source, compare = self._saved_source_choice
            self._saved_source_choice = None
            self._fill_source_combos()
            self._select_source(self.source_combo, source)
            self._select_source(self.compare_combo, compare)
            self.compare_check.setEnabled(len(self.available_sources) > 1)
            self.compare_combo.setEnabled(self.compare_check.isChecked())
            self.source_combo.setEnabled(True)
            return
        if self._saved_source_choice is None:
            self._saved_source_choice = (self.source_combo.currentData(), self.compare_combo.currentData())
        self._show_part_in_source_combos(part)

    def _fill_source_combos(self) -> None:
        """Las fuentes con su nombre en el idioma vigente; el identificador queda como dato de cada opción."""
        for combo in (self.source_combo, self.compare_combo):
            combo.blockSignals(True)
            combo.clear()
            for source in self.available_sources:
                combo.addItem(note_source_name(source), source)
            combo.blockSignals(False)

    @staticmethod
    def _select_source(combo, source: str) -> None:
        position = combo.findData(source)
        if position >= 0:
            combo.setCurrentIndex(position)

    def _show_part_in_source_combos(self, part: Part) -> None:
        for combo in (self.source_combo, self.compare_combo):
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(part_name(part))
            combo.blockSignals(False)
            combo.setEnabled(False)
        self.compare_check.setEnabled(False)

    def _rebuild_layers(self) -> None:
        """Las fuentes que faltan se leen en segundo plano; mientras, la barra del piano roll dice que se cargan."""
        if self.paths is None:
            return
        self._sync_source_combos()
        missing = [name for name in self._wanted_sources() if not self._is_source_current(name)]
        if not missing:
            self._apply_layers()
            return
        requests = [(name, self.paths.notes_file(name), self.paths.score_dir / f"{name}.tempo.json")
                    for name in missing]
        self._set_roll_status(lambda: translate("WorkView", "Loading notes..."))
        self._is_sources_load_failed = False
        self.sources_task.start(load_work_sources, requests)
        # Mientras se leen, los visores de familia ya mostrados toman lo que hay en memoria (o dicen que cargan):
        # ninguno queda con la escena vacía hasta que termine la lectura.
        self._apply_family_viewers()

    def _set_roll_status(self, text: Text, tone: str = "") -> None:
        """El estado de las notas, en la barra de estadísticas; una función lo rearma al cambiar el idioma."""
        self.statistics_bar.set_message(text, tone)

    def refresh_statistics(self) -> None:
        """Recalcula la barra de estadísticas con las notas que hoy hay en memoria de las fuentes que se ven. Es el
        único lugar que la actualiza: lo llaman el cambio de fuente o de capas y, más adelante, la corrección de
        manos."""
        statistics = []
        piano_part = self.stage_slots.part_of(PIANO_VIEWER)
        if is_main_part(piano_part):
            shown = [(name, note_source_name(name), source_color(name, is_second=position == 1))
                     for position, name in enumerate(self._shown_sources())]
        else:
            shown = [(piano_part.notes_source, part_name(piano_part), part_color(piano_part))]
        for name, display_name, color in shown:
            loaded = self._note_cache.get(name)
            if loaded is None:
                continue
            index = loaded.index
            statistics.append(compute_statistics(display_name, color, index.starts, index.ends, index.pitches, index.hands,
                                                 self.controller.transpose_semitones))
        if statistics:
            self.statistics_bar.set_statistics(statistics)
        else:
            self._set_roll_status(lambda: translate("WorkView", "No notes yet: run the steps from the Jobs panel."))

    def _on_sources_loaded(self, loaded: WorkSources) -> None:
        for data in loaded.sources:
            self._note_cache[data.name] = LoadedSource(data.modified_ns, HandNoteIndex.from_arrays(data.arrays),
                                                       data.pedal, data.measure_times, data.measure_numbers,
                                                       data.overrides)
            self._failed_sources.pop(data.name, None)
            if data.measures_error:
                logger.error("Obra %s: %s", self.paths.root, data.measures_error)
        for failure in loaded.failures:
            self._failed_sources[failure.name] = failure.modified_ns
            self.message_posted.emit(translate("WorkView", "Could not read the notes of {source}: {error}").format(
                source=note_source_name(failure.name), error=error_text(failure.error)))
        self._rebuild_layers()

    def _on_sources_failed(self, error: str) -> None:
        self._is_sources_load_failed = True
        self._apply_family_viewers()
        self._set_roll_status(lambda: translate("WorkView", "Could not load the notes."), "danger")
        self.message_posted.emit(translate("WorkView", "Could not load the notes: {error}").format(error=error))

    def _apply_layers(self) -> None:
        """Las notas de cada visor: el piano con las fuentes de la obra (Fuente y Comparar) o con la parte elegida en
        su menú Parte; el pentagrama, el rollo y la tablatura con la parte de su lugar (TRK-13: todos transponen)."""
        layers: list[RollLayer] = []
        indexes: list[HandNoteIndex] = []
        first_name = ""
        pedal: list[dict] = []
        editable: tuple[HandNoteIndex, HandOverrideSet | None, Path] | None = None
        for position, name in enumerate(self._shown_sources()):
            loaded = self._note_cache.get(name)
            if loaded is None:
                continue
            if position == 0:
                pedal = loaded.pedal
                editable = (loaded.index, loaded.overrides, self.paths.notes_file(name))
            if not indexes:
                first_name = name
            indexes.append(loaded.index)
            layers.append(RollLayer(note_source_name(name), loaded.index, source_color(name, is_second=position == 1),
                                    is_hand_colored=position == 0))
        first = indexes[0] if indexes else None
        second = indexes[1] if len(indexes) > 1 else None
        self._first_index = first
        piano_part = self.stage_slots.part_of(PIANO_VIEWER)
        if is_main_part(piano_part):
            if editable:
                self.hand_editor.bind(*editable)
            else:
                self.hand_editor.bind(None, None, None)
            self.roll.set_layers(layers)
            piano_notes, piano_second, piano_pedal = first, second, pedal
        else:
            # Las manos se corrigen solo en las fuentes de la obra; la parte de una pista se ve tal cual.
            self.hand_editor.bind(None, None, None)
            self.roll.set_layers(self._track_layers(piano_part))
            piano_notes, piano_second, piano_pedal = self._track_index(piano_part), None, []
        for widget in self.stage.visual_widgets():
            widget.set_notes(piano_notes, piano_second)
        self.stage.floating_keyboard.keyboard.set_notes(piano_notes, piano_second)
        for widget in self.stage.note_keyboards():
            widget.set_pedal(piano_pedal)
        staff_part = self.stage_slots.part_of(STAFF_VIEWER)
        if is_main_part(staff_part):
            self.score_view.set_unreliable_reason(self._score_unreliable_reason)
            self.score_view.set_layout(self.view_settings.score_layout)
            self.score_view.set_notes_source(first, first_name in TRANSCRIBED_SOURCES, pedal)
        else:
            # La parte de una pista sale de transcribir audio: sin compases fiables, solo el pentagrama fijo.
            self.score_view.set_unreliable_reason(REASON_TRANSCRIBED_AUDIO)
            self.score_view.set_notes_source(self._track_index(staff_part), True, [])
        roll_part = self.stage_slots.part_of(ROLL_VIEWER)
        self.generic_roll.set_layers(layers if is_main_part(roll_part) else self._track_layers(roll_part))
        if self.song_viewers.set_staff_part(staff_part):
            self._apply_staff_transpose()
        self._apply_tablature()
        self._apply_family_viewers()
        self._update_live_notes()
        self.wait_session.set_notes(first)
        self.refresh_statistics()
        self._update_measures()

    def _track_index(self, part: Part) -> HandNoteIndex | None:
        loaded = self._note_cache.get(part.notes_source) if part.has_notes else None
        return None if loaded is None else loaded.index

    def _track_layers(self, part: Part) -> list[RollLayer]:
        index = self._track_index(part)
        if index is None:
            return []
        return [RollLayer(part_name(part), index, part_color(part), is_hand_colored=False)]

    def _apply_tablature(self) -> None:
        """La tablatura de su parte con la ficha elegida (o la de la parte), transpuesta como suena. Se arma solo
        con la tablatura en el escenario y cuando cambian las notas, la ficha o la transposición."""
        if TABLATURE_VIEWER not in self.stage.shown_viewers():
            self._update_notices()
            return
        part = self.stage_slots.part_of(TABLATURE_VIEWER)
        index = self._first_index if is_main_part(part) else self._track_index(part)
        instrument = find_instrument(self.tablature_instrument_id) or tablature_instrument(
            part.instrument if part is not None else "piano")
        transpose = self.controller.transpose_semitones
        key = (id(index), None if index is None else len(index.starts), instrument.id, transpose)
        if key != self._tab_key:
            self._tab_key = key
            tab = TabNotes() if index is None else build_tab_notes(index.starts, index.ends, index.pitches,
                                                                   instrument, transpose)
            self.tablature.set_tab(tab, instrument.strings)
            self._tab_shift = tab.octave_shift()
        self.tablature.set_note_color(theme.RIGHT_HAND if is_main_part(part) else part_color(part))
        self.stage.tablature_options.set_instrument(instrument.id)
        self._update_notices()

    def _shown_string_viewers(self) -> tuple[str, ...]:
        return tuple(viewer for viewer in STRING_VIEWERS if self.stage.is_viewer_shown(viewer))

    def _apply_staff_transpose(self) -> None:
        """El pentagrama se corre como el audio y, con altura escrita, lo que pide la ficha de su parte (VIS-18)."""
        self.score_view.set_transpose(self.controller.transpose_semitones + self.song_viewers.staff_offset())

    def _apply_family_viewers(self) -> None:
        """Los visores de cuerdas (VIS-10, VIS-13, VIS-19, VIS-21, VIS-24), de digitación (llaves, pistones, vara,
        armónica y bandoneón), batería, voz y karaoke del escenario con las notas de su parte, la ficha y las opciones
        elegidas y la transposición de la app; cada uno se rearma solo si algo cambió. El bajo lee el acorde de la
        fuente principal de la obra; la parte del piano o la mezcla se lee de la fuente elegida."""
        transpose = self.controller.transpose_semitones
        for viewer in self.stage.shown_viewers():
            if viewer not in STRING_VIEWERS and viewer not in FINGERING_VIEWERS:
                continue
            part = self.stage_slots.part_of(viewer)
            index = self._first_index if is_main_part(part) else self._track_index(part)
            color = theme.RIGHT_HAND if is_main_part(part) else part_color(part)
            instrument_id = part.instrument if part is not None else "piano"
            if viewer in STRING_VIEWERS:
                self.strings.apply(viewer, index, instrument_id, transpose, color, self._first_index)
                self.strings.set_status(viewer, self._notes_status(part, index))
            else:
                lines = tuple((part_name(line), self._track_index(line))
                              for line in section_line_parts(self.stage_slots.parts, part))
                self.fingering.apply(viewer, index, instrument_id, transpose, color, lines)
        song_parts = {viewer: self.stage_slots.part_of(viewer) for viewer in (DRUM_VIEWER, VOICE_VIEWER)}
        song_indexes = {viewer: self._first_index if is_main_part(part) else self._track_index(part)
                        for viewer, part in song_parts.items()}
        voice_lines = tuple(self._track_index(line)
                            for line in section_line_parts(self.stage_slots.parts, song_parts[VOICE_VIEWER]))
        self.song_viewers.apply(self.paths, song_parts, song_indexes, transpose, voice_lines)
        self._update_notices()

    def _notes_status(self, part: Part | None, index: HandNoteIndex | None) -> str:
        """Por qué un visor de cuerdas no tiene notas: la parte no tiene, se están leyendo o no se pudieron leer."""
        if part is not None and not is_main_part(part) and not part.has_notes:
            return NO_NOTES_STATUS
        if index is not None:
            return ""
        if self.sources_task.is_running:
            return LOADING_STATUS
        if self._is_sources_load_failed or (part is not None and part.notes_source in self._failed_sources):
            return FAILED_STATUS
        return NO_NOTES_STATUS

    def _on_viewer_options_changed(self) -> None:
        self._apply_family_viewers()
        self._save_view_settings()

    def _update_notices(self) -> None:
        """El aviso de cada visor en su barra: la octava corrida de la tablatura (VIS-06) o una parte sin notas."""
        for viewer in self.stage.shown_viewers():
            part = self.stage_slots.part_of(viewer)
            text = ""
            if part is not None and not is_main_part(part) and not part.has_notes:
                text = translate("WorkView", "No notes yet: Transcribe it from the Part menu")
            elif viewer == TABLATURE_VIEWER and self._tab_shift:
                text = translate("WorkView", "Octave shift {octaves:+d}: some notes do not fit this instrument").format(
                    octaves=self._tab_shift)
            elif viewer in STRING_VIEWERS and self.strings.octave_shift(viewer):
                text = translate("WorkView", "Octave shift {octaves:+d}: some notes do not fit this instrument").format(
                    octaves=self.strings.octave_shift(viewer))
            elif viewer in FINGERING_VIEWERS:
                text = self.fingering.notice(viewer)
            else:
                text = self.song_viewers.notice(viewer)
            self.stage.panes[viewer].bar.set_notice(text)

    def _update_live_notes(self) -> None:
        """El piano en vivo toca la fuente principal; sus eventos se arman una vez por lectura de la fuente."""
        loaded = self._note_cache.get(self.chosen_source())
        if loaded is None:
            self._live_events = None
            self.live_piano.set_events(None)
            return
        if self._live_events is None or self._live_events[0] is not loaded:
            index = loaded.index
            events = build_piano_events(index.starts, index.ends, index.pitches, index.velocities, loaded.pedal)
            self._live_events = (loaded, events)
        self.live_piano.set_events(self._live_events[1])

    def _on_source_choice_changed(self) -> None:
        self._rebuild_layers()
        if self._pending_mode is None and self.controller.listening_mode != ListeningMode.ORIGINAL:
            self._pending_mode = self.controller.listening_mode
        if self._pending_mode is not None:
            self._start_render()

    def _on_compare_toggled(self, is_checked: bool) -> None:
        self.compare_combo.setEnabled(is_checked)
        self._rebuild_layers()
        self.state_changed.emit()

    def _on_statistics_toggled(self, is_checked: bool) -> None:
        self.statistics_bar.setVisible(is_checked)
        self._save_view_settings()
        self.state_changed.emit()

    def _on_notes_toggled(self, is_checked: bool) -> None:
        self.roll.set_notes_visible(is_checked)
        self.falling.set_notes_visible(is_checked)
        self._save_view_settings()
        self.state_changed.emit()

    def _on_fingering_toggled(self, is_checked: bool) -> None:
        self._apply_fingering_visible(is_checked)
        self._save_view_settings()
        self.state_changed.emit()

    def _apply_fingering_visible(self, is_visible: bool) -> None:
        """El dedo sugerido en las notas que caen, en el rollo y en todos los teclados (COMP-10)."""
        self.roll.set_fingering_visible(is_visible)
        self.falling.set_fingering_visible(is_visible)
        for widget in self.stage.note_keyboards():
            widget.set_fingering_visible(is_visible)

    def _on_spectrogram_toggled(self, is_checked: bool) -> None:
        self.roll.set_spectrogram_visible(is_checked)
        self.falling.set_spectrogram_visible(is_checked)
        self.state_changed.emit()

    def _on_spectrogram_opacity_changed(self, value: int) -> None:
        self.roll.spectrogram_opacity = self.falling.spectrogram_opacity = value / 100
        self.roll.update()
        self.falling.update()

    def cycle_source(self) -> None:
        sources = list(self.available_sources)
        if len(sources) < 2 or self._saved_source_choice is not None:
            return
        current = self.source_combo.currentData()
        position = sources.index(current) if current in sources else -1
        self._select_source(self.source_combo, sources[(position + 1) % len(sources)])
        self._on_source_choice_changed()
        self.message_posted.emit(translate("WorkView", "Notes: {source}").format(source=self.source_combo.currentText()))
