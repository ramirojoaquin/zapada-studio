"""Cuadros de la exportación de video (VID-03): los visores del escenario dibujados fuera de pantalla con el motor de
visores (`viewer_engine`), cuadro por cuadro, en un proceso propio y sin ventana.

Cada visor del catálogo (`view_state.VIEWERS`) tiene su constructor en `OFFSCREEN_VIEWERS`, que se arma desde el
catálogo (`offscreen_builder`): arma sus escenas fuera de pantalla con las notas de la parte, una sola vez por
proceso. Los de cuerdas y de digitación entran por familia (`view_state.STRING_VIEWERS` y
`fingering_lines.FINGERING_VIEWERS`), con sus opciones de view.json y el mismo armado que en pantalla
(`build_string_scene`, `build_fingering`); el resto (piano, pentagrama, rollo, tablatura, batería, voz y karaoke) tiene
el suyo en `VIEWER_BUILDERS`. Punto de extensión de F9: cada visor de familia nuevo suma acá su constructor, que recibe
las notas de la obra (`WorkNotes`) y la parte y devuelve un `ViewerFrame`; un visor del catálogo sin constructor es un
error al importar este módulo, así que ninguno queda sin exportar.

`run_frame_worker` es el cuerpo de cada proceso de dibujo de `zapada.works.video_export`: arma el escenario una vez y
dibuja los cuadros que le piden en el búfer compartido.
"""
from __future__ import annotations

import logging
import os
import traceback
from collections.abc import Callable
from functools import partial
from pathlib import Path

import numpy as np

from zapada.app.viewers.viewer_catalog import (
    DRUM_VIEWER,
    KARAOKE_VIEWER,
    PIANO_VIEWER,
    ROLL_VIEWER,
    STAFF_VIEWER,
    TABLATURE_VIEWER,
    VOICE_VIEWER,
    find_instrument,
    is_main_part,
    tablature_instrument,
)
from zapada.app.viewers.viewer_engine import QuadFrame, SideBySideFrame, StackedFrame, ViewerFrame
from zapada.app.viewers.winds.fingering_lines import FINGERING_VIEWERS
from zapada.app.work.view_state import (
    STRING_VIEWERS,
    VIEWERS,
    resolve_voice_mode,
    song_viewer_option,
    viewer_notes_mode,
)
from zapada.app.work.work_loader import NoteSourceData, read_note_source
from zapada.errors import CodedError
from zapada.works.parts import Part, available_parts
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

PIANO_PART_ORDER = {"scroll": ("keyboard", "roll"), "falling": ("roll", "keyboard")}


class WorkNotes:
    """Las notas de la obra que necesitan los visores del video, leídas una vez por proceso y por fuente."""

    def __init__(self, plan) -> None:
        from zapada.app.viewers.note_index import HandNoteIndex

        self.plan = plan
        self.paths = WorkPaths(Path(plan.work_root))
        self.parts = {part.track: part for part in available_parts(self.paths.root)}
        self._index_type = HandNoteIndex
        self._sources: dict[str, tuple[NoteSourceData, object] | None] = {}

    def part(self, track: str) -> Part:
        part = self.parts.get(track)
        if part is None:
            raise CodedError("export-part-missing", part=track)
        return part

    def source(self, name: str) -> tuple[NoteSourceData, object] | None:
        """Una fuente de notas (datos y su índice para dibujar); None si la obra no la tiene."""
        if name not in self._sources:
            notes_path = self.paths.notes_file(name)
            if not notes_path.is_file():
                self._sources[name] = None
            else:
                data = read_note_source(name, notes_path, self.paths.score_dir / f"{name}.tempo.json")
                self._sources[name] = (data, self._index_type.from_arrays(data.arrays))
        return self._sources[name]

    def main_sources(self) -> list[tuple[str, NoteSourceData, object]]:
        """Las fuentes de la parte principal (Fuente y Comparar del piano) que la obra tiene."""
        loaded = [(name, self.source(name)) for name in self.plan.main_sources]
        return [(name, *source) for name, source in loaded if source is not None]

    def part_index(self, part: Part):
        """El índice de notas de la parte (la principal: la primera fuente); None si todavía no tiene notas."""
        if is_main_part(part):
            sources = self.main_sources()
            return sources[0][2] if sources else None
        source = self.source(part.notes_source) if part.has_notes else None
        return None if source is None else source[1]

    def measure_times(self) -> np.ndarray:
        """Los compases para la regla de la batería, como en pantalla: los marcados a mano o, si no hay, los del mapa
        de tempo de la fuente principal."""
        from zapada.app.work.markers_store import read_markers_file

        downbeats = [beat.time for beat in read_markers_file(self.paths.markers_file).downbeats]
        if downbeats:
            return np.array(downbeats, dtype=np.float64)
        sources = self.main_sources()
        return np.asarray(sources[0][1].measure_times, dtype=np.float64) if sources else np.zeros(0)

    def lyric_lines(self) -> list:
        """La letra de la obra (vacía si todavía no se transcribió)."""
        from zapada.app.viewers.voice.lyrics_timeline import read_lyric_lines

        return read_lyric_lines(self.paths.lyrics_file)

    def roll_layers(self, part: Part) -> list:
        """Las capas del rollo: las fuentes de la obra pintadas por manos (la parte principal) o la pista en su color."""
        from zapada.app.ui.data_names import note_source_name
        from zapada.app.ui.track_visuals import source_color
        from zapada.app.viewers.piano.piano_roll import RollLayer
        from zapada.app.viewers.viewer_menus import part_color, part_name

        if is_main_part(part):
            return [RollLayer(note_source_name(name), index, source_color(name, is_second=position == 1),
                              is_hand_colored=position == 0)
                    for position, (name, _data, index) in enumerate(self.main_sources())]
        index = self.part_index(part)
        return [] if index is None else [RollLayer(part_name(part), index, part_color(part),
                                                   is_hand_colored=False)]


def build_piano_frame(notes: WorkNotes, part: Part) -> ViewerFrame:
    """El visor de piano: el teclado y el rollo (Scroll) o la cascada (Falling) en el orden y la proporción del modo."""
    from zapada.app.viewers.piano.falling_roll import OffscreenFallingRoll
    from zapada.app.viewers.piano.keyboard import OffscreenKeyboard
    from zapada.app.viewers.piano.piano_roll import OffscreenPianoRoll
    from zapada.app.work.video_frame import visual_palette

    plan = notes.plan
    if is_main_part(part):
        sources = notes.main_sources()
        first = sources[0][2] if sources else None
        second = sources[1][2] if len(sources) > 1 else None
        pedal = sources[0][1].pedal if sources else []
        measures = (sources[0][1].measure_times, sources[0][1].measure_numbers) if sources else None
    else:
        first, second, pedal, measures = notes.part_index(part), None, [], None
    keyboard = OffscreenKeyboard()
    keyboard.set_palette(visual_palette())
    keyboard.set_notes(first, second)
    keyboard.set_pedal(pedal)
    keyboard.set_transpose(plan.transpose)
    if plan.roll_mode == "falling":
        roll = OffscreenFallingRoll()
        roll.set_palette(visual_palette())
        roll.set_notes(first, second)
        roll.set_lookahead(plan.lookahead_seconds)
        if measures is not None:
            roll.set_measures(*measures)
    else:
        roll = OffscreenPianoRoll()
        roll.set_layers(notes.roll_layers(part))
    roll.set_transpose(plan.transpose)
    scenes = {"keyboard": QuadFrame(keyboard), "roll": QuadFrame(roll)}
    order = PIANO_PART_ORDER[plan.roll_mode]
    return StackedFrame([scenes[name] for name in order], [float(size) for size in plan.piano_sizes])


def show_notes_mode(scene, viewer: str, notes: WorkNotes) -> None:
    """Que la escena dibuje las notas como lo eligió la obra para ese visor: su representación, Scroll o Falling
    (VIS-28)."""
    scene.set_notes_mode(viewer_notes_mode(notes.plan.viewer_options, viewer))


def build_roll_frame(notes: WorkNotes, part: Part) -> ViewerFrame:
    from zapada.app.viewers.piano.piano_roll import OffscreenPianoRoll

    roll = OffscreenPianoRoll()
    roll.set_layers(notes.roll_layers(part))
    roll.set_transpose(notes.plan.transpose)
    show_notes_mode(roll, ROLL_VIEWER, notes)
    return QuadFrame(roll)


def build_tablature_frame(notes: WorkNotes, part: Part) -> ViewerFrame:
    """La tablatura de la parte con la ficha elegida (o la de la parte), transpuesta como suena (VIS-06, TRK-13)."""
    from zapada.app.viewers.strings.tablature import OffscreenTablature
    from zapada.instruments.tablature import TabNotes, build_tab_notes

    index = notes.part_index(part)
    instrument = find_instrument(notes.plan.tablature_instrument) or tablature_instrument(part.instrument)
    tab = TabNotes() if index is None else build_tab_notes(index.starts, index.ends, index.pitches, instrument,
                                                           notes.plan.transpose)
    scene = OffscreenTablature()
    scene.set_tab(tab, instrument.strings)
    scene.set_note_color(part_color(part))
    show_notes_mode(scene, TABLATURE_VIEWER, notes)
    return QuadFrame(scene)


def part_color(part: Part):
    """El color de las notas de la parte, como en pantalla: el de acento en la principal, el de su pista si no."""
    from zapada.app.ui import theme
    from zapada.app.viewers.viewer_menus import part_color as track_part_color

    return theme.RIGHT_HAND if is_main_part(part) else track_part_color(part)


def build_string_frame(viewer: str, notes: WorkNotes, part: Part) -> ViewerFrame:
    """Un visor de cuerdas con la ficha y las opciones guardadas; el bajo lee el acorde de la fuente principal."""
    from zapada.app.viewers.strings.string_viewer import OffscreenStringViewer
    from zapada.app.viewers.strings.string_viewer_controls import (
        STRING_VIEWER_KINDS,
        build_string_scene,
        show_string_settings,
    )
    from zapada.app.viewers.viewer_catalog import string_viewer_instrument
    from zapada.app.work.view_state import string_viewer_settings

    settings = string_viewer_settings(viewer, notes.plan.viewer_options.get(viewer, {}))
    instrument = string_viewer_instrument(viewer, part.instrument, settings.instrument)
    sources = notes.main_sources()
    harmony = sources[0][2] if sources else None
    scene = OffscreenStringViewer(STRING_VIEWER_KINDS[viewer])
    scene.set_string_scene(build_string_scene(viewer, instrument, settings, notes.part_index(part), harmony,
                                              notes.plan.transpose))
    show_string_settings(scene, viewer, settings, part_color(part))
    show_notes_mode(scene, viewer, notes)
    return QuadFrame(scene)


def build_fingering_frame(viewer: str, notes: WorkNotes, part: Part) -> ViewerFrame:
    """Un visor de digitación con la ficha y las opciones guardadas."""
    from zapada.app.viewers.winds.fingering_viewers import OffscreenFingering, build_fingering

    built = build_fingering(viewer, notes.part_index(part), part.instrument, notes.plan.viewer_options.get(viewer, {}),
                            notes.plan.transpose, part_color(part))
    scene = OffscreenFingering(viewer)
    scene.set_line(built.line, built.context, built.show_rings)
    show_notes_mode(scene, viewer, notes)
    return QuadFrame(scene)


def build_staff_frame(notes: WorkNotes, part: Part) -> ViewerFrame:
    """El pentagrama fijo (Notes) de la parte con la tonalidad elegida y la altura escrita o real (VIS-18); la parte
    principal lleva el pedal y dice si sus notas son transcriptas, como en pantalla."""
    from zapada.app.viewers.score.staff_frame import OffscreenStaff
    from zapada.app.viewers.song_viewers import staff_pitch_offset
    from zapada.app.viewers.sounding_notes import TRANSCRIBED_SOURCES
    from zapada.score.harmony import find_key

    plan = notes.plan
    frame = OffscreenStaff()
    if is_main_part(part):
        sources = notes.main_sources()
        if sources:
            name, data, index = sources[0]
            frame.set_source(index, name in TRANSCRIBED_SOURCES, data.pedal)
        else:
            frame.set_source(None, True, [])
    else:
        frame.set_source(notes.part_index(part), True, [])
    frame.set_key(find_key(plan.staff_key) if plan.staff_key else None)
    pitch = song_viewer_option(plan.viewer_options, STAFF_VIEWER, "pitch")
    frame.set_transpose(plan.transpose + staff_pitch_offset(part, pitch))
    return frame


def build_drum_frame(notes: WorkNotes, part: Part) -> ViewerFrame:
    """La batería con los golpes de la parte, la regla de los compases y sus opciones guardadas (VIS-16)."""
    from zapada.app.viewers.drums.drum_viewer import OffscreenDrums
    from zapada.app.viewers.song_viewers import build_part_drum_hits

    options = notes.plan.viewer_options
    scene = OffscreenDrums()
    scene.set_hits(build_part_drum_hits(notes.part_index(part)))
    scene.set_measure_times(notes.measure_times())
    scene.set_layout(song_viewer_option(options, DRUM_VIEWER, "layout"))
    scene.set_hidden_lanes(song_viewer_option(options, DRUM_VIEWER, "hidden_lanes"))
    scene.set_kit_visible(song_viewer_option(options, DRUM_VIEWER, "kit"))
    scene.set_note_color(part_color(part))
    show_notes_mode(scene, DRUM_VIEWER, notes)
    return QuadFrame(scene)


def build_voice_frame(notes: WorkNotes, part: Part) -> ViewerFrame:
    """La voz de la parte (transpuesta como suena), su curva original, la letra y sus opciones guardadas (VIS-17): el
    rollo con su teclado, el karaoke o los dos al costado, según el modo elegido (o el de omisión de la obra)."""
    from zapada.app.viewers.song_viewers import build_part_voice_notes, voice_instrument
    from zapada.app.viewers.voice.voice_viewer import VOICE_BOTH_WEIGHTS, OffscreenVoice, read_pitch_curve

    plan = notes.plan
    curve = None
    if not is_main_part(part) and part.has_notes:
        curve = read_pitch_curve(notes.paths.notes_file(part.notes_source))
    scene = OffscreenVoice()
    scene.set_voice(build_part_voice_notes(notes.part_index(part), voice_instrument(part), plan.transpose), curve)
    lines = notes.lyric_lines()
    scene.set_lyrics(lines)
    scene.set_lyrics_visible(song_viewer_option(plan.viewer_options, VOICE_VIEWER, "lyrics"))
    scene.set_curve_visible(song_viewer_option(plan.viewer_options, VOICE_VIEWER, "original_curve"))
    scene.set_note_color(part_color(part))
    show_notes_mode(scene, VOICE_VIEWER, notes)
    mode = resolve_voice_mode(song_viewer_option(plan.viewer_options, VOICE_VIEWER, "mode"), bool(lines))
    if mode == "roll":
        return QuadFrame(scene)
    karaoke = QuadFrame(build_karaoke_scene(notes, lines))
    if mode == "karaoke":
        return karaoke
    return SideBySideFrame([QuadFrame(scene), karaoke], list(VOICE_BOTH_WEIGHTS))


def build_karaoke_scene(notes: WorkNotes, lines: list):
    """La escena del karaoke con la letra y el aspecto de los ajustes de la app (LYR-06, LYR-07)."""
    from zapada.app.viewers.voice.karaoke import OffscreenKaraoke
    from zapada.app.viewers.voice.karaoke_style import KaraokeStyle, style_with

    style = KaraokeStyle()
    for name, value in notes.plan.karaoke_style.items():
        style = style_with(style, name, value)
    scene = OffscreenKaraoke()
    scene.set_style(style)
    scene.set_lines(lines)
    return scene


def build_karaoke_frame(notes: WorkNotes, part: Part) -> ViewerFrame:
    """La letra de la obra con el aspecto del karaoke de la app; no depende de la parte."""
    return QuadFrame(build_karaoke_scene(notes, notes.lyric_lines()))


OffscreenViewerBuilder = Callable[[WorkNotes, Part], ViewerFrame]
VIEWER_BUILDERS: dict[str, OffscreenViewerBuilder] = {
    PIANO_VIEWER: build_piano_frame,
    STAFF_VIEWER: build_staff_frame,
    ROLL_VIEWER: build_roll_frame,
    TABLATURE_VIEWER: build_tablature_frame,
    DRUM_VIEWER: build_drum_frame,
    VOICE_VIEWER: build_voice_frame,
    KARAOKE_VIEWER: build_karaoke_frame,
}


def offscreen_builder(viewer: str) -> OffscreenViewerBuilder:
    """El constructor de cuadro de un visor del catálogo: por familia los de cuerdas y de digitación, el suyo los
    demás."""
    if viewer in STRING_VIEWERS:
        return partial(build_string_frame, viewer)
    if viewer in FINGERING_VIEWERS:
        return partial(build_fingering_frame, viewer)
    return VIEWER_BUILDERS[viewer]


OFFSCREEN_VIEWERS: dict[str, OffscreenViewerBuilder] = {viewer: offscreen_builder(viewer) for viewer in VIEWERS}


class StageFrames:
    """El escenario del video: los visores apilados con la proporción del divisor, debajo de la franja del video
    original (que pone ffmpeg) si la hay. Arma las escenas una vez; cada cuadro solo cambia el tiempo."""

    def __init__(self, plan) -> None:
        from zapada.app.ui import theme

        self.plan = plan
        self.background = theme.BACKGROUND
        notes = WorkNotes(plan)
        self.frames = [OFFSCREEN_VIEWERS[slot.viewer](notes, notes.part(slot.part)) for slot in plan.slots]
        self.weights = [float(size) for size in plan.split_sizes[:len(self.frames)]] or [1.0]
        if sum(self.weights) <= 0:
            self.weights = [1.0] * len(self.frames)

    def render(self, frame_index: int):
        """El cuadro `frame_index` como QImage BGRA del tamaño del video."""
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QPainter

        from zapada.app.viewers.viewer_engine import new_frame_image

        plan = self.plan
        image = new_frame_image(plan.width, plan.height, 1.0, self.background)
        top = plan.stage_top()
        if self.frames and top < plan.height:
            painter = QPainter(image)
            StackedFrame(self.frames, self.weights).paint_frame(
                painter, QRectF(0, top, plan.width, plan.height - top), plan.media_seconds(frame_index))
            painter.end()
        return image


def image_bytes(image) -> np.ndarray:
    """Los píxeles BGRA de un QImage ARGB32 (el orden en memoria de un procesador little endian), sin relleno. Es una
    vista sobre la memoria de la imagen: no sirve después de que la imagen se libera."""
    width, height = image.width(), image.height()
    raw = np.frombuffer(image.constBits(), dtype=np.uint8, count=image.bytesPerLine() * height)
    return raw.reshape(height, image.bytesPerLine())[:, :width * 4]


def start_offscreen_application():
    """Una aplicación Qt sin ventana para dibujar (fuentes, QPainter y widgets ocultos)."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    # QApplication y no QGuiApplication: el pentagrama se dibuja con una vista de widgets (`staff_frame`).
    return QApplication.instance() or QApplication(["zapada-video"])


def run_frame_worker(plan, buffer, tasks, results) -> None:
    """Proceso de dibujo: arma el escenario una vez y dibuja los cuadros que llegan por `tasks` (índice y lugar del
    búfer); avisa cada uno por `results`. Un error se avisa con su traza y termina el proceso."""
    from zapada.app.work.work_loader import _exit_with_parent

    _exit_with_parent(os.getppid())
    application = start_offscreen_application()
    if plan.language:
        from zapada.app.i18n import install_language

        install_language(plan.language)
    memory = np.frombuffer(buffer, dtype=np.uint8)
    size = plan.frame_bytes
    try:
        stage = StageFrames(plan)
        while (task := tasks.get()) is not None:
            frame_index, slot = task
            # La vista de los píxeles vale mientras viva la imagen: se guarda en una variable hasta copiarla.
            image = stage.render(frame_index)
            memory[slot * size:(slot + 1) * size].reshape(plan.height, plan.width * 4)[:] = image_bytes(image)
            results.put((frame_index, slot, ""))
    except (CodedError, OSError, ValueError, KeyError, RuntimeError) as error:
        logger.error("El proceso de dibujo del video falló: %s", error)
        results.put((-1, -1, "".join(traceback.format_exception(error))))
    finally:
        application.quit()
