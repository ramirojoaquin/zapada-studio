"""Repeated notes of the same pitch that touch read as 2 in every viewer that draws note bars: the first one stops
2 px before the next (zapada.app.ui.note_gaps). Checked pixel by pixel with the test rasterizer."""
import numpy as np
import pytest
from gpu_raster import rasterize, render_scene
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QIcon, QImage
from PySide6.QtWidgets import QApplication

from zapada.app.mixer.lane_transcription import LaneNotes as TranscriptionState
from zapada.app.mixer.lane_transcription import LaneTranscription
from zapada.app.mixer.multitrack_lanes import LaneContent
from zapada.app.mixer.multitrack_view import MultitrackView
from zapada.app.ui import theme
from zapada.app.ui.gpu import QuadBatch
from zapada.app.ui.note_gaps import REPEAT_GAP_PIXELS, trim_repeated_notes
from zapada.app.viewers.note_index import HandNoteIndex, NoteIndex
from zapada.app.viewers.piano.falling_roll import FallingRollWidget
from zapada.app.viewers.piano.piano_roll import OffscreenPianoRoll, RollLayer
from zapada.app.viewers.roll_lane import FALLING, SCROLL, RollLane, build_roll_lane_notes
from zapada.app.viewers.time_lane import LaneNotes, LaneRow, TimeLane
from zapada.app.viewers.viewer_engine import OffscreenImages
from zapada.app.viewers.voice.voice_viewer import OffscreenVoice, build_voice_notes
from zapada.audio.playback_clock import PlaybackClock
from zapada.audio.track_peaks import TrackPeaks
from zapada.instruments.catalog import load_catalog

BACKGROUND = (0.0, 0.0, 0.0, 1.0)
NOW = 0.2
WINDOW = 4.0


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def test_a_note_touching_the_next_one_of_its_row_stops_two_pixels_before_it():
    leads = np.array([10.0, 50.0, 90.0, 10.0, 200.0])
    trails = np.array([50.0, 95.0, 130.0, 50.0, 220.0])
    rows = np.array([64, 64, 64, 67, 64])
    trimmed = trim_repeated_notes(leads, trails, rows)
    assert trimmed.tolist() == [50.0 - REPEAT_GAP_PIXELS, 90.0 - REPEAT_GAP_PIXELS, 130.0, 50.0, 220.0]
    assert trails.tolist() == [50.0, 95.0, 130.0, 50.0, 220.0]


def test_a_note_never_gets_shorter_than_its_minimum():
    assert trim_repeated_notes(np.array([0.0, 1.0]), np.array([1.0, 5.0]), np.array([60, 60]), 1.5).tolist() == [1.5,
                                                                                                                5.0]
    assert trim_repeated_notes(np.array([3.0]), np.array([9.0]), np.array([60])).tolist() == [9.0]


def note_levels(image: QImage) -> np.ndarray:
    """How warm each pixel is (red minus blue): the notes are warm over a black background."""
    converted = image.convertToFormat(QImage.Format.Format_RGB32)
    raw = np.frombuffer(converted.constBits(), dtype=np.uint8, count=converted.bytesPerLine() * converted.height())
    pixels = raw.reshape(converted.height(), converted.bytesPerLine() // 4, 4)[:, :converted.width(), :3]
    return np.maximum(0, pixels[..., 2].astype(int) - pixels[..., 0].astype(int))


def note_mask(image: QImage) -> np.ndarray:
    return note_levels(image) > 40


def held_note() -> list[dict]:
    return [{**repeated()[0], "end": 2.4}]


def note_line(render, is_vertical: bool) -> tuple[int, int, int]:
    """Where a held note from 1.0 to 2.4 s is drawn: the middle line of the widest block of lines it covers whole
    (clear of its label and of any frame around it) and its first and last pixel along time. What the viewer draws
    without notes does not count."""
    held = note_mask(render(held_note())) & ~note_mask(render([]))
    if is_vertical:
        held = held.T
    coverage = held.sum(axis=1)
    assert coverage.max() > 0, "no note was drawn"
    edges = np.flatnonzero(np.diff(np.concatenate(([0], (coverage >= 0.98 * coverage.max()).astype(int), [0]))))
    first, last = max(zip(edges[::2], edges[1::2], strict=True), key=lambda block: block[1] - block[0])
    line = (first + last - 1) // 2
    xs = np.flatnonzero(held[line])
    return line, int(xs.min()), int(xs.max()) + 1


def gap_pixels(render, notes: list[dict], is_vertical: bool) -> float:
    """How many pixels of the held note's line are missing in the drawing of `notes`, away from the note's ends
    (rounded corners): each pixel counts by how much of the note's color it lacks over the background, so a 2 px gap
    that falls between pixels still counts 2."""
    line, first, last = note_line(render, is_vertical)

    def profile(image: QImage) -> np.ndarray:
        levels = note_levels(image)
        return (levels.T if is_vertical else levels)[line, first + 6:last - 6].astype(float)

    note, background, drawn = profile(render(held_note())), profile(render([])), profile(render(notes))
    return float(np.clip(1 - (drawn - background) / (note - background), 0.0, 1.0).sum())


def repeated(pitch: int = 64) -> list[dict]:
    return [{"pitch": pitch, "start": 1.0, "end": 1.6, "velocity": 100, "hand": "R"},
            {"pitch": pitch, "start": 1.6, "end": 2.4, "velocity": 100, "hand": "R"}]


def piano_roll(notes: list[dict]) -> QImage:
    roll = OffscreenPianoRoll()
    roll.place_offscreen(800, 600, 1.0, NOW)
    roll.window_seconds = WINDOW
    roll.set_layers([RollLayer("audio", HandNoteIndex(notes), QColor(240, 80, 80), True)])
    return render_scene(roll, BACKGROUND)


def falling_roll(notes: list[dict]) -> QImage:
    roll = FallingRollWidget()
    roll.resize(800, 400)
    roll.set_geometry_mode("full")
    roll.set_notes(HandNoteIndex(notes))
    roll.set_lookahead(WINDOW)
    roll.set_time(NOW)
    return render_scene(roll, BACKGROUND)


def batch_image(paint, width: float, height: float) -> QImage:
    batch, images = QuadBatch(), OffscreenImages()
    paint(batch, images)
    return rasterize(batch, images.images, width, height, 1.0, BACKGROUND)


def roll_lane(notes: list[dict], mode: str) -> QImage:
    lane = RollLane("gaps")
    lane.set_mode(mode)
    lane.set_notes(build_roll_lane_notes(np.array([note["start"] for note in notes]),
                                         np.array([note["end"] for note in notes]),
                                         np.array([note["pitch"] for note in notes]), np.zeros(len(notes), np.int64),
                                         (QColor(theme.ACCENT),)))
    return batch_image(lambda batch, images: lane.paint(batch, images, QRectF(0, 0, 800, 360), NOW, WINDOW, 1.0),
                       800, 360)


def time_lane(notes: list[dict]) -> QImage:
    lane = TimeLane("gaps")
    lane.set_notes(LaneNotes((LaneRow("Trumpet"),), np.zeros(len(notes), np.int32),
                             np.array([note["start"] for note in notes]), np.array([note["end"] for note in notes]),
                             tuple(str(note["pitch"]) for note in notes), tuple(theme.ACCENT.rgba() for _ in notes)))
    return batch_image(lambda batch, images: lane.paint(batch, images, QRectF(0, 0, 800, 80), NOW, WINDOW, 1.0),
                       800, 80)


def voice(notes: list[dict]) -> QImage:
    scene = OffscreenVoice()
    tenor = next(instrument for instrument in load_catalog().instruments if instrument.id == "tenor")
    scene.set_voice(build_voice_notes(np.array([note["start"] for note in notes]),
                                      np.array([note["end"] for note in notes]),
                                      np.array([note["pitch"] for note in notes]), tenor), None)
    scene.set_note_color(QColor(theme.ACCENT))
    scene.window_seconds = WINDOW
    scene.place_offscreen(800, 360, 1.0, NOW)
    return render_scene(scene, BACKGROUND)


def multitrack(notes: list[dict]) -> QImage:
    view = MultitrackView(PlaybackClock(WINDOW))
    view.resize(1000, 300)
    peaks = TrackPeaks(np.zeros(int(WINDOW * 200), dtype=np.float32), 200, 0.0)
    view.set_lanes([LaneContent("violin", lambda: "Violin", lambda: "Violin", QColor(theme.ACCENT), QIcon(), "melodic",
                                60, 68, peaks=peaks, notes=NoteIndex(notes),
                                transcription=LaneTranscription(TranscriptionState.HAS_NOTES, 0.0))])
    view.set_timeline(WINDOW, np.arange(0.0, WINDOW, 2.0), np.arange(1, 3))
    canvas = view.canvas
    return batch_image(lambda batch, images: canvas.paint_scene(batch, images), canvas.width(), canvas.height())


VIEWERS = {"piano roll": (piano_roll, False), "falling roll": (falling_roll, True),
           "roll lane scroll": (lambda notes: roll_lane(notes, SCROLL), False),
           "roll lane falling": (lambda notes: roll_lane(notes, FALLING), True),
           "time lane": (time_lane, False), "voice": (voice, False), "multitrack": (multitrack, False)}


@pytest.mark.parametrize("viewer", VIEWERS)
def test_two_repeated_notes_show_a_gap_of_two_pixels(viewer):
    render, is_vertical = VIEWERS[viewer]
    assert gap_pixels(render, repeated(), is_vertical) >= REPEAT_GAP_PIXELS - 0.2
    assert gap_pixels(render, held_note(), is_vertical) < 0.2
