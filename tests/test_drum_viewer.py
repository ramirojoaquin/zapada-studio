"""Visor de batería (VIS-16): cada golpe GM en su carril o en su lugar del pentagrama, los toms numerados, el hi-hat
abierto marcado, las ghost notes huecas, la regla "1 y 2 y" y los carriles ocultos; un cuadro fuera de pantalla
depende solo del tiempo."""
import numpy as np
import pytest
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from zapada.app.ui import theme
from zapada.app.viewers.drums.drum_viewer import (
    DRUM_LANES,
    OffscreenDrums,
    build_drum_hits,
    count_marks,
    hit_alpha,
    hit_scale,
    is_ghost,
)
from zapada.app.viewers.time_window import window_bounds
from zapada.app.viewers.viewer_engine import QuadFrame, render_frame

WIDTH, HEIGHT = 1000, 400
NOW = 2.0
COLOR = QColor("#af95df")


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def hits_of(rows: list[tuple[float, int, int]]):
    starts, pitches, velocities = zip(*rows, strict=True)
    return build_drum_hits(np.array(starts), np.array(pitches), np.array(velocities))


def scene_with(rows, layout: str = "lanes", hidden=()) -> OffscreenDrums:
    scene = OffscreenDrums()
    scene.set_hits(hits_of(rows))
    scene.set_note_color(COLOR)
    scene.set_layout(layout)
    scene.set_hidden_lanes(hidden)
    scene.place_offscreen(WIDTH, HEIGHT, 1.0, NOW)
    return scene


def x_of(scene: OffscreenDrums, seconds: float) -> int:
    plot = scene.plot_rect()
    start, end = window_bounds(NOW, scene.window_seconds)
    return round(plot.left() + (seconds - start) / (end - start) * plot.width())


def is_violet(color: QColor) -> bool:
    """El color de las notas, entero o con la opacidad mínima de un golpe suave sobre el fondo del tema: el píxel
    cae sobre la mezcla de BACKGROUND con COLOR, y a más de un cuarto del camino (las rayas de los carriles y las
    líneas de pulso quedan cerca del fondo)."""
    background = theme.BACKGROUND
    channels = [(color.red(), background.red(), COLOR.red()), (color.green(), background.green(), COLOR.green()),
                (color.blue(), background.blue(), COLOR.blue())]
    pixel_value, base, target = max(channels, key=lambda channel: abs(channel[2] - channel[1]))
    share = (pixel_value - base) / (target - base)
    if share < 0.25:
        return False
    return all(abs(value - (start + share * (end - start))) < 12 for value, start, end in channels)


def is_note_colored(image: QImage, x: int, y: int) -> bool:
    return is_violet(image.pixelColor(x, y))


def test_each_gm_note_goes_to_its_piece_and_the_toms_are_numbered_from_the_highest():
    hits = hits_of([(1.0, 36, 100), (1.0, 42, 80), (1.5, 46, 90), (2.0, 50, 100), (2.1, 47, 100),
                    (2.2, 45, 100), (2.3, 38, 30), (2.4, 99, 100)])
    assert len(hits) == 7 and hits.unknown == 1
    assert [DRUM_LANES[lane] for lane in hits.lanes] == ["kick", "hihat", "hihat", "toms", "toms", "toms", "snare"]
    assert hits.tom_numbers.tolist() == [0, 0, 0, 1, 2, 3, 0]
    assert hits.is_open.tolist() == [False, False, True, False, False, False, False]
    assert is_ghost(hits.velocities).tolist() == [False] * 6 + [True]


def test_with_2_toms_the_highest_is_number_1():
    hits = hits_of([(1.0, 45, 100), (1.2, 50, 100)])
    assert hits.tom_numbers.tolist() == [2, 1]


def test_the_strength_is_size_and_opacity():
    velocities = np.array([20, 64, 127, 0])
    scales, alphas = hit_scale(velocities), hit_alpha(velocities)
    assert scales[0] < scales[1] < scales[2] == pytest.approx(1.0)
    assert alphas[0] < alphas[1] < alphas[2] == pytest.approx(1.0)
    assert scales[3] == pytest.approx(hit_scale(np.array([63.5]))[0])


def test_the_ruler_counts_beats_and_eighths_between_measures():
    marks = count_marks(np.array([0.0, 2.0, 4.0]), 0.0, 2.0)
    assert [mark.time for mark in marks] == pytest.approx([0.0, 0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0])
    assert [mark.beat for mark in marks] == [1, 0, 2, 0, 3, 0, 4, 0, 1]
    assert [mark.is_downbeat for mark in marks] == [True] + [False] * 7 + [True]
    after = count_marks(np.array([0.0, 2.0, 4.0]), 5.9, 6.1)
    assert [(mark.time, mark.beat, mark.is_downbeat) for mark in after] == [(6.0, 1, True)]
    assert count_marks(np.array([3.0]), 0.0, 10.0) == []


def test_each_hit_falls_in_its_lane():
    scene = scene_with([(1.6, 36, 120), (2.4, 38, 120), (2.8, 42, 120), (3.2, 49, 120)])
    image = render_frame(QuadFrame(scene), WIDTH, HEIGHT, NOW)
    for seconds, lane in ((1.6, "kick"), (2.4, "snare"), (2.8, "hihat"), (3.2, "crash")):
        x = x_of(scene, seconds)
        assert is_note_colored(image, x, round(scene.lane_rect(lane).center().y())), lane
        for other in DRUM_LANES:
            if other != lane:
                assert not is_note_colored(image, x, round(scene.lane_rect(other).center().y())), (lane, other)


def test_the_ghost_note_is_hollow_and_the_open_hi_hat_carries_its_circle():
    scene = scene_with([(2.5, 38, 30), (3.0, 46, 120)])
    image = render_frame(QuadFrame(scene), WIDTH, HEIGHT, NOW)
    snare = scene.lane_rect("snare")
    ghost_x = x_of(scene, 2.5)
    assert not is_note_colored(image, ghost_x, round(snare.center().y()))
    assert any(is_note_colored(image, ghost_x + offset, round(snare.center().y())) for offset in range(4, 16))
    hihat = scene.lane_rect("hihat")
    open_x = x_of(scene, 3.0)
    hit_top = hihat.center().y() - hihat.height() * 0.66 / 2
    assert any(is_note_colored(image, open_x, round(hit_top) - offset) for offset in range(2, 14))


def test_a_hidden_lane_is_not_drawn_and_the_others_take_its_room():
    scene = scene_with([(2.4, 38, 120)], hidden=("kick", "crash"))
    assert scene.shown_lanes() == ("ride", "hihat", "toms", "snare")
    assert scene.lane_rect("kick") is None
    image = render_frame(QuadFrame(scene), WIDTH, HEIGHT, NOW)
    assert is_note_colored(image, x_of(scene, 2.4), round(scene.lane_rect("snare").center().y()))
    hidden = scene_with([(2.4, 38, 120)], hidden=("snare",))
    image = render_frame(QuadFrame(hidden), WIDTH, HEIGHT, NOW)
    column = [image.pixelColor(x_of(hidden, 2.4), y) for y in range(HEIGHT)]
    assert not any(is_violet(color) for color in column)


def test_on_the_staff_each_piece_goes_to_its_height():
    scene = scene_with([(1.6, 36, 120), (2.4, 38, 120)], layout="staff")
    image = render_frame(QuadFrame(scene), WIDTH, HEIGHT, NOW)
    kick_y, snare_y = scene.staff_y(1), scene.staff_y(4)
    assert kick_y > snare_y
    assert is_note_colored(image, x_of(scene, 1.6), round(kick_y))
    assert is_note_colored(image, x_of(scene, 2.4), round(snare_y))
    assert not is_note_colored(image, x_of(scene, 2.4), round(kick_y))


def test_the_frame_depends_only_on_time():
    rows = [(1.0, 36, 100), (2.2, 38, 100), (3.0, 42, 70)]
    first = render_frame(QuadFrame(scene_with(rows)), WIDTH, HEIGHT, NOW)
    assert render_frame(QuadFrame(scene_with(rows)), WIDTH, HEIGHT, NOW) == first
    assert render_frame(QuadFrame(scene_with(rows)), WIDTH, HEIGHT, NOW + 0.5) != first
    assert first.pixelColor(2, 2) == theme.SURFACE
