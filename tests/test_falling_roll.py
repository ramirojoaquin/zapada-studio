"""FallingRollWidget: lookahead, geometría compartida con el teclado, compases, interacción y tiempo de pintado."""
import json
import statistics
import time

import numpy as np
import pytest
from gpu_raster import render_scene
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QImage, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from zapada.app.ui.gpu import QuadBatch
from zapada.app.viewers.note_index import HandNoteIndex
from zapada.app.viewers.note_sources import load_measure_times
from zapada.app.viewers.piano.falling_roll import FallingRollWidget
from zapada.app.viewers.piano.keyboard import KeyboardWidget, VisualPalette
from zapada.app.viewers.viewer_engine import OffscreenImages
from zapada.audio.playback_clock import PlaybackClock
from zapada.errors import CodedError
from zapada.instruments.keyboard_geometry import ManualAlignment

# Teclado de un video de 1920 px: centro de La0 en 3,4 px y paso de 37,35 px por tecla blanca.
MANUAL = ManualAlignment(-15.275 / 1920, (-15.275 + 52 * 37.35) / 1920)
FRAME_BUDGET_MS = 1000 / 60


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def make_roll(notes, width=1040, height=400):
    roll = FallingRollWidget()
    roll.resize(width, height)
    roll.set_geometry_mode("full")
    roll.set_notes(HandNoteIndex(notes))
    return roll


def render(widget) -> QImage:
    return render_scene(widget)


def wheel(widget, delta, modifiers=Qt.KeyboardModifier.NoModifier):
    event = QWheelEvent(QPointF(10, 10), QPointF(10, 10), QPoint(0, 0), QPoint(0, delta),
                        Qt.MouseButton.NoButton, modifiers, Qt.ScrollPhase.NoScrollPhase, False)
    widget.wheelEvent(event)


def test_lookahead_is_bounded_from_1_to_12_and_signals_only_on_change():
    roll = make_roll([])
    values = []
    roll.lookahead_changed.connect(values.append)
    roll.set_lookahead(30)
    roll.set_lookahead(0.2)
    roll.set_lookahead(0.2)
    assert values == [12.0, 1.0] and roll.lookahead() == 1.0


def test_time_to_y_puts_the_current_instant_at_the_bottom_and_the_future_on_top():
    roll = make_roll([], height=400)
    roll.set_lookahead(4)
    assert roll.time_to_y(10, 10) == 400
    assert roll.time_to_y(12, 10) == pytest.approx(200)
    assert roll.time_to_y(14, 10) == pytest.approx(0)


def test_the_note_falls_in_the_exact_column_of_its_key():
    notes = [{"pitch": 60, "start": 2.0, "end": 3.0, "velocity": 100, "hand": "R"},
             {"pitch": 61, "start": 2.0, "end": 3.0, "velocity": 100, "hand": "L"}]
    roll = make_roll(notes)
    roll.set_lookahead(4)
    roll.set_time(0.0)
    keyboard = KeyboardWidget()
    keyboard.resize(1040, 100)
    keyboard.set_geometry_mode("full")
    geometry = keyboard.key_geometry()
    assert roll.key_geometry().keys() == geometry.keys()
    image = render(roll)
    y = int(roll.time_to_y(2.5, 0.0))
    white, black = geometry.key(60), geometry.key(61)
    palette = VisualPalette()
    assert image.pixelColor(int(white.x) + 2, y).red() > 200
    assert image.pixelColor(int(white.x) + 4, y).red() > 200
    assert image.pixelColor(int(white.x) - 3, y).red() < 40
    assert image.pixelColor(int(black.center), y).blue() > image.pixelColor(int(black.center), y).red()
    assert abs(image.pixelColor(int(white.center), y).hue() - palette.right_hand.hue()) < 10


def test_manual_columns_follow_the_video_references():
    notes = [{"pitch": 69, "start": 1.0, "end": 2.0, "velocity": 90, "hand": "R"}]
    roll = make_roll(notes, width=1920)
    roll.set_manual_alignment(MANUAL)
    roll.set_geometry_mode("manual")
    roll.set_time(0.0)
    roll.set_lookahead(4)
    y = int(roll.time_to_y(1.5, 0.0))
    center = 3.4 + 28 * 37.35
    image = render(roll)
    assert image.pixelColor(int(center), y).red() > 200
    assert image.pixelColor(int(center + 37.35), y).red() < 40


def test_future_notes_outside_the_window_are_not_drawn():
    notes = [{"pitch": 60, "start": 9.0, "end": 10.0, "velocity": 100, "hand": "R"}]
    roll = make_roll(notes)
    roll.set_lookahead(4)
    roll.set_time(0.0)
    x = int(roll.key_geometry().key(60).center)
    image = render(roll)
    assert all(image.pixelColor(x, y).red() < 60 for y in range(60, 400, 20))


def test_an_active_note_is_highlighted_at_the_bottom_edge():
    notes = [{"pitch": 60, "start": 0.0, "end": 5.0, "velocity": 100, "hand": "R"}]
    roll = make_roll(notes)
    roll.set_lookahead(4)
    roll.set_time(1.0)
    image = render(roll)
    x = int(roll.key_geometry().key(60).center)
    assert image.pixelColor(x, 398).red() > 200


def test_a_second_source_is_drawn_in_its_color_and_half_a_column():
    notes = [{"pitch": 60, "start": 1.0, "end": 2.0, "velocity": 100, "hand": "R"}]
    roll = make_roll(notes)
    roll.set_notes(HandNoteIndex(notes), HandNoteIndex(notes))
    roll.set_lookahead(4)
    roll.set_time(0.0)
    key = roll.key_geometry().key(60)
    y = int(roll.time_to_y(1.5, 0.0))
    image = render(roll)
    left = image.pixelColor(int(key.x + key.width * 0.25), y)
    right = image.pixelColor(int(key.x + key.width * 0.75), y)
    assert left.red() > left.blue() and right.blue() > right.green()


def test_compases_desde_tempo_json(tmp_path):
    path = tmp_path / "audio.tempo.json"
    path.write_text(json.dumps({"measures": [{"number": 2, "time": 4.0, "start_beat": 4, "beats": 4},
                                             {"number": 1, "time": 2.0, "start_beat": 0, "beats": 4}]}),
                    encoding="utf-8")
    times, numbers = load_measure_times(path)
    assert times.tolist() == [2.0, 4.0] and numbers.tolist() == [1, 2]
    assert len(load_measure_times(tmp_path / "no-existe.json")[0]) == 0
    path.write_text("{}", encoding="utf-8")
    with pytest.raises(CodedError) as caught:
        load_measure_times(path)
    assert caught.value.info.code == "tempo-map-unreadable"


def test_measure_lines_are_drawn_at_their_height():
    roll = make_roll([], height=400)
    roll.set_lookahead(4)
    roll.set_time(0.0)
    before = render(roll).pixelColor(900, 200)
    roll.set_measures([2.0, 4.0])
    after = render(roll).pixelColor(900, 200)
    assert after != before and after.red() > before.red()


def test_the_wheel_changes_the_lookahead_with_ctrl_and_seeks_without_it():
    roll = make_roll([])
    seeks = []
    roll.seek_requested.connect(seeks.append)
    roll.set_lookahead(4)
    roll.set_time(10.0)
    wheel(roll, 120, Qt.KeyboardModifier.ControlModifier)
    assert roll.lookahead() < 4
    wheel(roll, -120, Qt.KeyboardModifier.ControlModifier)
    assert roll.lookahead() == pytest.approx(4)
    assert seeks == []
    wheel(roll, 120)
    assert seeks and seeks[-1] > 10.0
    wheel(roll, -120)
    assert seeks[-1] < 10.0


def test_dragging_seeks_and_never_goes_below_zero():
    roll = make_roll([], height=400)
    seeks = []
    roll.seek_requested.connect(seeks.append)
    roll.set_lookahead(4)
    roll.set_time(5.0)
    QTest.mousePress(roll, Qt.MouseButton.LeftButton, pos=QPoint(100, 100))
    QTest.mouseMove(roll, QPoint(100, 200))
    assert seeks[-1] == pytest.approx(6.0)
    QTest.mouseMove(roll, QPoint(100, 0))
    assert seeks[-1] == pytest.approx(4.0)
    QTest.mouseMove(roll, QPoint(100, -4000))
    assert seeks[-1] == 0.0
    QTest.mouseRelease(roll, Qt.MouseButton.LeftButton, pos=QPoint(100, 0))


def build_ballade_like_notes(count=5000, duration=586.0):
    rng = np.random.default_rng(7)
    starts = np.sort(rng.uniform(0, duration, count))
    lengths = rng.choice([0.1, 0.25, 0.5, 1.0, 2.5], count, p=[0.3, 0.3, 0.2, 0.15, 0.05])
    pitches = rng.integers(28, 98, count)
    return [{"pitch": int(p), "start": float(s), "end": float(s + l), "velocity": int(v),
             "hand": "R" if p >= 58 else "L"}
            for s, l, p, v in zip(starts, lengths, pitches, rng.integers(30, 120, count), strict=True)]


def test_gpu_frame_at_60_fps_at_1080p_width_with_5000_notes():
    clock = PlaybackClock(duration=586)
    roll = FallingRollWidget(clock)
    roll.resize(1920, 700)
    roll.set_manual_alignment(MANUAL)
    roll.set_geometry_mode("manual")
    roll.set_notes(HandNoteIndex(build_ballade_like_notes()))
    roll.set_measures(np.arange(2.0, 580.0, 2.1))
    roll.set_lookahead(6)
    renderer = OffscreenImages()
    timings = []
    for frame in range(240):
        clock.jump(100.0 + frame / 60)
        started = time.perf_counter()
        batch = QuadBatch()
        roll.paint_scene(batch, renderer)
        batch.instances()
        timings.append((time.perf_counter() - started) * 1000)
    median = statistics.median(timings[10:])
    p95 = sorted(timings[10:])[int(len(timings[10:]) * 0.95)]
    print(f"\nfalling roll 1920x700, 6 s, 5000 notas, armado del cuadro: mediana {median:.2f} ms, p95 {p95:.2f} ms")
    assert median < FRAME_BUDGET_MS / 2
