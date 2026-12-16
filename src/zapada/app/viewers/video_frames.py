"""Frames of the video export: the stage viewers drawn offscreen with the viewer engine (`viewer_engine`), frame by
frame, in a process of their own and without a window.

Each viewer of the catalog (`view_state.VIEWERS`) has its builder in `OFFSCREEN_VIEWERS`, made from the catalog
(`offscreen_builder`): it builds its offscreen scenes with the notes of the part, once per process. The strings and
fingering viewers come in by family (`view_state.STRING_VIEWERS` and `fingering_lines.FINGERING_VIEWERS`), with their
view.json options and the same assembly as on screen (`build_string_scene`, `build_fingering`); the rest (piano,
staff, roll, tablature, drums, voice and karaoke) have their own in `VIEWER_BUILDERS`. A new family viewer adds its
builder here: it gets the notes of the work (`WorkNotes`) and the part and returns a `ViewerFrame`; a catalog viewer
without a builder is an error when this module is imported, so none is left out of the export.

`run_frame_worker` is the body of each drawing process of `zapada.app.export.video_export`: it builds the stage once and
draws the frames it is asked for into the shared buffer. The process draws every viewer, so this module imports them
all at the top.
"""
from __future__ import annotations

import logging
import os
import traceback
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from zapada.app.i18n import install_language
from zapada.app.ui import theme
from zapada.app.ui.data_names import note_source_name
from zapada.app.ui.track_visuals import node_color, source_color, track_label
from zapada.app.viewers.drums.drum_viewer import OffscreenDrums
from zapada.app.viewers.node_notes import NodeNotes, is_node_part, read_node_notes
from zapada.app.viewers.note_index import HandNoteIndex
from zapada.app.viewers.note_sources import NoteSourceData, read_note_source
from zapada.app.viewers.percussion.percussion_viewer import OffscreenPercussion
from zapada.app.viewers.piano.falling_roll import OffscreenFallingRoll
from zapada.app.viewers.piano.keyboard import OffscreenKeyboard, visual_palette
from zapada.app.viewers.piano.piano_roll import OffscreenPianoRoll, RollLayer
from zapada.app.viewers.score.notation_frame import OffscreenNotation
from zapada.app.viewers.score.part_notation import PartNames
from zapada.app.viewers.score.score_loading import work_score_sources
from zapada.app.viewers.score.staff_frame import OffscreenStaff
from zapada.app.viewers.song_viewers import (
    build_part_drum_hits,
    build_part_percussion_hits,
    build_part_voice_notes,
    percussion_mode,
    percussion_row_tracks,
    staff_pitch_offset,
    voice_instrument,
)
from zapada.app.viewers.sounding_notes import TRANSCRIBED_SOURCES
from zapada.app.viewers.strings.string_viewer import OffscreenStringViewer
from zapada.app.viewers.strings.string_viewer_controls import (
    STRING_VIEWER_KINDS,
    build_string_scene,
    show_string_settings,
)
from zapada.app.viewers.strings.tablature import OffscreenTablature
from zapada.app.viewers.viewer_catalog import (
    DRUM_VIEWER,
    KARAOKE_VIEWER,
    PERCUSSION_VIEWER,
    PIANO_VIEWER,
    ROLL_VIEWER,
    STAFF_VIEWER,
    TABLATURE_VIEWER,
    VOICE_VIEWER,
    find_instrument,
    is_main_part,
    string_viewer_instrument,
    tablature_instrument,
    viewer_instrument,
)
from zapada.app.viewers.viewer_engine import QuadFrame, SplitFrame, ViewerFrame, new_frame_image
from zapada.app.viewers.viewer_menus import part_color, part_notes_color
from zapada.app.viewers.voice.karaoke import OffscreenKaraoke
from zapada.app.viewers.voice.karaoke_style import KaraokeStyle, style_with
from zapada.app.viewers.voice.voice_panel import VOICE_KARAOKE, VOICE_ROLL
from zapada.app.viewers.voice.voice_viewer import VOICE_BOTH_WEIGHTS, OffscreenVoice, read_pitch_curve
from zapada.app.viewers.winds.fingering_lines import FINGERING_VIEWERS, WOODWIND_VIEWER
from zapada.app.viewers.winds.fingering_viewers import OffscreenFingering, build_fingering
from zapada.audio.track_spectrogram import track_audio_files
from zapada.errors import CodedError
from zapada.instruments.tablature import TabNotes, build_tab_notes
from zapada.lyrics.timeline import LyricLine, read_lyric_lines
from zapada.runtime.processes import exit_with_parent
from zapada.score.beat_map import read_work_beat_map
from zapada.score.harmony import find_key
from zapada.works.markers import read_markers_file
from zapada.works.parts import Part, available_parts
from zapada.works.view_state import (
    STRING_VIEWERS,
    VIEWERS,
    is_score_notation,
    resolve_voice_mode,
    song_viewer_option,
    string_viewer_settings,
    viewer_notes_mode,
)
from zapada.works.work import WorkPaths

if TYPE_CHECKING:
    # The plan comes from the export, which depends on this module: only its type is needed here.
    from zapada.app.export.video_export import FramePlan

logger = logging.getLogger(__name__)

PIANO_PART_ORDER = {"scroll": ("keyboard", "roll"), "falling": ("roll", "keyboard")}


class WorkNotes:
    """The notes of the work the video viewers need, read once per process and per source."""

    def __init__(self, plan: FramePlan) -> None:
        self.plan = plan
        self.paths = WorkPaths(Path(plan.work_root))
        self.parts = {part.track: part for part in available_parts(self.paths.root, with_groups=True)}
        self._sources: dict[str, tuple[NoteSourceData, HandNoteIndex] | None] = {}

    def part(self, track: str) -> Part:
        part = self.parts.get(track)
        if part is None:
            raise CodedError("export-part-missing", part=track)
        return part

    def source(self, name: str) -> tuple[NoteSourceData, HandNoteIndex] | None:
        """A note source (data and its index to draw); None if the work does not have it."""
        if name not in self._sources:
            notes_path = self.paths.notes_file(name)
            if not notes_path.is_file():
                self._sources[name] = None
            else:
                data = read_note_source(name, notes_path, self.paths.tempo_file(name))
                self._sources[name] = (data, HandNoteIndex.from_arrays(data.arrays))
        return self._sources[name]

    def main_sources(self) -> list[tuple[str, NoteSourceData, HandNoteIndex]]:
        """The sources of the main part (Source and Compare of the piano) that the work has."""
        loaded = [(name, self.source(name)) for name in self.plan.main_sources]
        return [(name, *source) for name, source in loaded if source is not None]

    def part_index(self, part: Part) -> HandNoteIndex | None:
        """The note index of the part (the main one: its first source); None if it has no notes yet."""
        if is_main_part(part):
            sources = self.main_sources()
            return sources[0][2] if sources else None
        if is_node_part(part):
            return self.node_notes(part).whole
        source = self.source(part.notes_source) if part.has_notes else None
        return None if source is None else source[1]

    def node_notes(self, part: Part) -> NodeNotes:
        """The notes of a group or of a leaf derived from the drums, from the sources of the work."""
        return read_node_notes(part, lambda name: None if self.source(name) is None else self.source(name)[1])

    def part_audio_file(self, part: Part) -> Path | None:
        """The audio file of the track of the part (None for the main part or a track without audio); the export stops
        with the CodedError of a broken track manifest like the rest of the work."""
        return None if is_main_part(part) else track_audio_files(self.paths).get(part.track)

    def measure_times(self) -> np.ndarray:
        """The measures for the drums ruler, as on screen: those of the beat map (the detected beats with the bars
        marked by hand); without detected beats, the ones marked by hand or those of the tempo map of the main
        source."""
        downbeats = [beat.time for beat in read_markers_file(self.paths.markers_file).downbeats]
        beat_map = read_work_beat_map(self.paths.beats_file, self.paths.structure_file, downbeats)
        if beat_map is not None and beat_map.downbeats:
            return np.array(beat_map.downbeats, dtype=np.float64)
        if downbeats:
            return np.array(downbeats, dtype=np.float64)
        sources = self.main_sources()
        return np.asarray(sources[0][1].measure_times, dtype=np.float64) if sources else np.zeros(0)

    def lyric_lines(self) -> list[LyricLine]:
        """The lyrics of the work (empty if they were not transcribed yet)."""
        return read_lyric_lines(self.paths.lyrics_file)

    def roll_layers(self, part: Part) -> list[RollLayer]:
        """The roll layers: the work sources painted by hands (the main part) or the track in its color."""
        if is_main_part(part):
            return [RollLayer(note_source_name(name), index, source_color(name, is_second=position == 1),
                              is_hand_colored=position == 0)
                    for position, (name, _data, index) in enumerate(self.main_sources())]
        if is_node_part(part) and part.node.children:
            return [RollLayer(track_label(leaf), index, node_color(leaf), is_hand_colored=False)
                    for leaf, index in self.node_notes(part).leaves if index is not None]
        index = self.part_index(part)
        return [] if index is None else [RollLayer(track_label(part), index, part_color(part),
                                                   is_hand_colored=False)]


def build_piano_frame(notes: WorkNotes, part: Part) -> ViewerFrame:
    """The piano viewer: the keyboard and the roll (Scroll) or the falling roll, in the order and share of the mode."""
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
    return SplitFrame([scenes[name] for name in order], [float(size) for size in plan.piano_sizes],
                      is_vertical=True)


def show_notes_mode(scene, viewer: str, notes: WorkNotes) -> None:
    """Makes the scene draw the notes as the work chose for that viewer: its own representation, Scroll or Falling,
    with the bar grid of the work in the roll."""
    scene.set_notes_mode(viewer_notes_mode(notes.plan.viewer_options, viewer))
    scene.set_measure_times(notes.measure_times())


def build_roll_frame(notes: WorkNotes, part: Part) -> ViewerFrame:
    roll = OffscreenPianoRoll()
    roll.set_layers(notes.roll_layers(part))
    roll.set_transpose(notes.plan.transpose)
    show_notes_mode(roll, ROLL_VIEWER, notes)
    return QuadFrame(roll)


def build_tablature_frame(notes: WorkNotes, part: Part) -> ViewerFrame:
    """The tablature of the part with the chosen instrument (or the part's), transposed as it sounds."""
    index = notes.part_index(part)
    instrument = find_instrument(notes.plan.tablature_instrument) or tablature_instrument(viewer_instrument(part))
    tab = TabNotes() if index is None else build_tab_notes(index.starts, index.ends, index.pitches, instrument,
                                                           notes.plan.transpose)
    scene = OffscreenTablature()
    scene.set_tab(tab, instrument.strings)
    scene.set_note_color(part_notes_color(part))
    show_notes_mode(scene, TABLATURE_VIEWER, notes)
    return QuadFrame(scene)


def build_string_frame(viewer: str, notes: WorkNotes, part: Part) -> ViewerFrame:
    """A strings viewer with the saved instrument and options; the bass reads the chord of the main source."""
    settings = string_viewer_settings(viewer, notes.plan.viewer_options.get(viewer, {}))
    instrument = string_viewer_instrument(viewer, viewer_instrument(part), settings.instrument)
    sources = notes.main_sources()
    harmony = sources[0][2] if sources else None
    scene = OffscreenStringViewer(STRING_VIEWER_KINDS[viewer])
    scene.set_string_scene(build_string_scene(viewer, instrument, settings, notes.part_index(part), harmony,
                                              notes.plan.transpose))
    show_string_settings(scene, viewer, settings, part_notes_color(part))
    show_notes_mode(scene, viewer, notes)
    return QuadFrame(scene)


def build_fingering_frame(viewer: str, notes: WorkNotes, part: Part) -> ViewerFrame:
    """A fingering viewer with the saved instrument and options."""
    audio_file = notes.part_audio_file(part) if viewer == WOODWIND_VIEWER else None
    built = build_fingering(viewer, notes.part_index(part), viewer_instrument(part),
                            notes.plan.viewer_options.get(viewer, {}), notes.plan.transpose, part_notes_color(part),
                            audio_file)
    scene = OffscreenFingering(viewer)
    scene.set_line(built.line, built.context, built.show_harmonics)
    show_notes_mode(scene, viewer, notes)
    return QuadFrame(scene)


def build_staff_frame(notes: WorkNotes, part: Part) -> ViewerFrame:
    """The fixed staff (Notes) of the part with the chosen key and the written or sounding pitch; the main part carries
    the pedal and says whether its notes are transcribed, as on screen."""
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


def build_notation_frame(notes: WorkNotes, part: Part, viewer: str, names: PartNames) -> ViewerFrame | None:
    """The Score of the drums or the percussion when the viewer shows it (`is_score_notation`), as on screen; None
    when it shows its own drawing, or when the work has no score yet (the viewer offers to create it, the video draws
    the hits)."""
    if not is_score_notation(notes.plan.viewer_options, viewer):
        return None
    sources = work_score_sources(notes.paths)
    if sources is None:
        logger.info("The %s viewer is in Score but the work has no score yet: the video draws its hits", viewer)
        return None
    frame = OffscreenNotation(sources, part.track, names)
    if not frame.load():
        logger.warning("The score of %s could not be engraved: the %s viewer of the video draws its hits",
                       sources.musicxml, viewer)
        return None
    return frame


def build_drum_frame(notes: WorkNotes, part: Part) -> ViewerFrame:
    """The drums with the hits of the part, the measure ruler and their saved options; the Score if it shows."""
    notation = build_notation_frame(notes, part, DRUM_VIEWER, lambda: (track_label(part), {}))
    if notation is not None:
        return notation
    options = notes.plan.viewer_options
    scene = OffscreenDrums()
    scene.set_hits(build_part_drum_hits(notes.part_index(part)))
    scene.set_measure_times(notes.measure_times())
    scene.set_layout(song_viewer_option(options, DRUM_VIEWER, "layout"))
    scene.set_hidden_lanes(song_viewer_option(options, DRUM_VIEWER, "hidden_lanes"))
    scene.set_kit_visible(song_viewer_option(options, DRUM_VIEWER, "kit"))
    scene.set_note_color(part_notes_color(part))
    show_notes_mode(scene, DRUM_VIEWER, notes)
    return QuadFrame(scene)


def build_percussion_frame(notes: WorkNotes, part: Part) -> ViewerFrame:
    """The percussion with the hits of the part in their lanes and the measure ruler; the Score if it shows."""
    notation = build_notation_frame(notes, part, PERCUSSION_VIEWER,
                                    lambda: (track_label(part), percussion_row_tracks(part)[1]))
    if notation is not None:
        return notation
    scene = OffscreenPercussion()
    scene.set_hits(build_part_percussion_hits(notes.part_index(part), percussion_mode(part)))
    scene.set_measure_times(notes.measure_times())
    scene.set_note_color(part_notes_color(part))
    return QuadFrame(scene)


def build_voice_frame(notes: WorkNotes, part: Part) -> ViewerFrame:
    """The voice of the part (transposed as it sounds), its original curve, the lyrics and its saved options: the roll
    with its keyboard, the karaoke or both side by side, by the chosen mode (or the work's default)."""
    plan = notes.plan
    curve = None
    if not is_main_part(part) and part.has_notes and part.notes_source:
        curve = read_pitch_curve(notes.paths.notes_file(part.notes_source))
    scene = OffscreenVoice()
    scene.set_voice(build_part_voice_notes(notes.part_index(part), voice_instrument(part), plan.transpose,
                                           voice_line_indexes(notes, part)), curve)
    lines = notes.lyric_lines()
    scene.set_lyrics(lines)
    scene.set_lyrics_visible(song_viewer_option(plan.viewer_options, VOICE_VIEWER, "lyrics"))
    scene.set_curve_visible(song_viewer_option(plan.viewer_options, VOICE_VIEWER, "original_curve"))
    scene.set_note_color(part_notes_color(part))
    show_notes_mode(scene, VOICE_VIEWER, notes)
    mode = resolve_voice_mode(song_viewer_option(plan.viewer_options, VOICE_VIEWER, "mode"), bool(lines))
    if mode == VOICE_ROLL:
        return QuadFrame(scene)
    karaoke = QuadFrame(build_karaoke_scene(notes, lines))
    if mode == VOICE_KARAOKE:
        return karaoke
    return SplitFrame([QuadFrame(scene), karaoke], list(VOICE_BOTH_WEIGHTS), is_vertical=False)


def voice_line_indexes(notes: WorkNotes, part: Part) -> tuple[HandNoteIndex | None, ...]:
    """The notes of each voice of a voices group (the lead and the backing), each its own line of the viewer."""
    if is_node_part(part) and part.node.children:
        return tuple(index for _, index in notes.node_notes(part).leaves)
    return ()


def build_karaoke_scene(notes: WorkNotes, lines: list[LyricLine]) -> OffscreenKaraoke:
    """The karaoke scene with the lyrics and the look of the app settings."""
    style = KaraokeStyle()
    for name, value in notes.plan.karaoke_style.items():
        style = style_with(style, name, value)
    scene = OffscreenKaraoke()
    scene.set_style(style)
    scene.set_lines(lines)
    return scene


def build_karaoke_frame(notes: WorkNotes, part: Part) -> ViewerFrame:
    """The lyrics of the work with the look of the app karaoke; it does not depend on the part."""
    return QuadFrame(build_karaoke_scene(notes, notes.lyric_lines()))


OffscreenViewerBuilder = Callable[[WorkNotes, Part], ViewerFrame]
VIEWER_BUILDERS: dict[str, OffscreenViewerBuilder] = {
    PIANO_VIEWER: build_piano_frame,
    STAFF_VIEWER: build_staff_frame,
    ROLL_VIEWER: build_roll_frame,
    TABLATURE_VIEWER: build_tablature_frame,
    DRUM_VIEWER: build_drum_frame,
    PERCUSSION_VIEWER: build_percussion_frame,
    VOICE_VIEWER: build_voice_frame,
    KARAOKE_VIEWER: build_karaoke_frame,
}


def offscreen_builder(viewer: str) -> OffscreenViewerBuilder:
    """The frame builder of a catalog viewer: by family for the strings and fingering viewers, its own for the rest."""
    if viewer in STRING_VIEWERS:
        return partial(build_string_frame, viewer)
    if viewer in FINGERING_VIEWERS:
        return partial(build_fingering_frame, viewer)
    return VIEWER_BUILDERS[viewer]


OFFSCREEN_VIEWERS: dict[str, OffscreenViewerBuilder] = {viewer: offscreen_builder(viewer) for viewer in VIEWERS}


class StageFrames:
    """The viewers of the video stacked with the share of the splitter, filling the image of the plan (the whole video
    or the band ffmpeg lays over the original video). It builds the scenes once; each frame only changes the time."""

    def __init__(self, plan: FramePlan) -> None:
        self.plan = plan
        self.background = theme.BACKGROUND
        notes = WorkNotes(plan)
        self.frames = [OFFSCREEN_VIEWERS[slot.viewer](notes, notes.part(slot.part)) for slot in plan.slots]
        self.weights = [float(size) for size in plan.split_sizes[:len(self.frames)]] or [1.0]
        if sum(self.weights) <= 0:
            self.weights = [1.0] * len(self.frames)

    def render(self, frame_index: int) -> QImage:
        """Frame `frame_index` as a BGRA QImage of the video size."""
        plan = self.plan
        image = new_frame_image(plan.width, plan.height, 1.0, self.background)
        if self.frames:
            painter = QPainter(image)
            SplitFrame(self.frames, self.weights, is_vertical=True).paint_frame(
                painter, QRectF(0, 0, plan.width, plan.height), plan.media_seconds(frame_index))
            painter.end()
        return image


def image_bytes(image: QImage) -> np.ndarray:
    """The BGRA pixels of an ARGB32 QImage (the memory order on a little endian processor), without padding. It is a
    view of the image memory: it is no good after the image is freed."""
    width, height = image.width(), image.height()
    raw = np.frombuffer(image.constBits(), dtype=np.uint8, count=image.bytesPerLine() * height)
    return raw.reshape(height, image.bytesPerLine())[:, :width * 4]


def start_offscreen_application() -> QApplication:
    """A Qt application without a window to draw (fonts, QPainter and hidden widgets)."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    # QApplication and not QGuiApplication: the staff is drawn with a widget view (`staff_frame`).
    return QApplication.instance() or QApplication(["zapada-video"])


def run_frame_worker(plan: FramePlan, buffer, tasks, results) -> None:
    """Drawing process: builds the stage once and draws the frames that arrive through `tasks` (index and buffer slot);
    reports each one through `results`. An error is reported with its traceback and ends the process."""
    exit_with_parent(os.getppid())
    application = start_offscreen_application()
    if plan.language:
        install_language(plan.language)
    theme.apply_palette(plan.palette)
    theme.apply_high_contrast(plan.is_high_contrast)
    memory = np.frombuffer(buffer, dtype=np.uint8)
    size = plan.frame_bytes
    try:
        stage = StageFrames(plan)
        while (task := tasks.get()) is not None:
            frame_index, slot = task
            # The pixel view is valid while the image lives: it is kept in a variable until it is copied.
            image = stage.render(frame_index)
            memory[slot * size:(slot + 1) * size].reshape(plan.height, plan.width * 4)[:] = image_bytes(image)
            results.put((frame_index, slot, ""))
    except (CodedError, OSError, ValueError, KeyError, RuntimeError) as error:
        logger.error("The video drawing process failed: %s", error)
        results.put((-1, -1, "".join(traceback.format_exception(error))))
    finally:
        application.quit()
