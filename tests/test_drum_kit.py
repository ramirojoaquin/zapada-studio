"""The drawing of the drum kit next to the lanes: which pieces light up at a given time with their decay and
velocity, the work's toms, the hidden pieces turned off, repainting only when something changes and the same frame
off screen."""
import numpy as np
import pytest
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from zapada.app.ui import theme
from zapada.app.viewers.drums.drum_kit import (
    DECAY_SECONDS,
    HIHAT_OPEN_DECAY_SECONDS,
    KIT_HEIGHT,
    KIT_WIDTH,
    KitState,
    kit_shapes,
    kit_state,
    light_levels,
)
from zapada.app.viewers.drums.drum_viewer import (
    DRUM_LANES,
    LABEL_COLUMN_WIDTH,
    ROW_ICON_GAP,
    ROW_ICON_SIZE,
    OffscreenDrums,
    build_drum_hits,
)
from zapada.app.viewers.viewer_engine import QuadFrame, render_frame

WIDTH, HEIGHT = 1000, 400
COLOR = QColor("#f59e0b")
KICK, SNARE, TOM_HIGH, TOM_MID, TOM_LOW, HIHAT_CLOSED, HIHAT_OPEN, RIDE, CRASH = 36, 38, 50, 47, 45, 42, 46, 51, 49


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def hits_of(rows: list[tuple[float, int, int]]):
    starts, pitches, velocities = zip(*rows, strict=True)
    return build_drum_hits(np.array(starts), np.array(pitches), np.array(velocities))


def state_at(rows, now: float) -> KitState:
    hits = hits_of(rows)
    return kit_state(hits.starts, hits.velocities, hits.lanes, hits.tom_numbers, hits.is_open, now, DRUM_LANES)


def scene_with(rows, hidden=(), is_kit_visible=True) -> OffscreenDrums:
    scene = OffscreenDrums()
    scene.set_hits(hits_of(rows))
    scene.set_note_color(COLOR)
    scene.set_hidden_lanes(hidden)
    scene.set_kit_visible(is_kit_visible)
    scene.place_offscreen(WIDTH, HEIGHT, 1.0, 2.0)
    return scene


def piece_pixel(scene: OffscreenDrums, piece: str) -> tuple[int, int]:
    """A pixel of a piece's head in the frame (at half the radius from the center, where the tom number is not)."""
    width, height = scene.kit_width(), float(scene.height())
    scale = min(width / KIT_WIDTH, height / KIT_HEIGHT)
    shape = next(shape for shape in kit_shapes(3) if shape.piece == piece)
    return (round((width - KIT_WIDTH * scale) / 2 + (shape.x + shape.rx * 0.5) * scale),
            round((height - KIT_HEIGHT * scale) / 2 + (shape.y + (1.0 if shape.lane == "hihat" else 0.0)) * scale))


def is_orange(color: QColor) -> bool:
    """The orange of the hit: the COLOR hue and well saturated (the gray heads and the dull bronze of the cymbals
    at rest, in both themes, are left out)."""
    return abs(color.hue() - COLOR.hue()) < 15 and color.saturation() > 150


def distance_to_background(color: QColor) -> int:
    background = theme.BACKGROUND
    return (abs(color.red() - background.red()) + abs(color.green() - background.green())
            + abs(color.blue() - background.blue()))


def test_only_the_sounding_piece_lights_and_the_brightness_follows_the_velocity():
    state = state_at([(1.0, KICK, 120), (1.0, SNARE, 40), (0.5, RIDE, 120)], 1.02)
    assert set(state.levels) == {"kick", "snare"}
    assert state.level("kick") > state.level("snare") > 0.0
    assert state.level("kick") == pytest.approx((0.25 + 0.75 * 120 / 127) * (1 - 0.02 / DECAY_SECONDS["kick"]))


def test_the_decay_goes_down_to_off_and_a_future_hit_does_not_light():
    rows = [(1.0, SNARE, 100), (1.5, KICK, 100)]
    during = [state_at(rows, 1.0 + step * 0.03).level("snare") for step in range(6)]
    assert during == sorted(during, reverse=True) and during[0] > during[-1] > 0.0
    assert state_at(rows, 1.0 + DECAY_SECONDS["snare"] + 0.01).level("snare") == 0.0
    assert state_at(rows, 1.2).level("kick") == 0.0


def test_the_cymbals_last_longer_and_the_open_hi_hat_longer_than_the_closed_one():
    assert DECAY_SECONDS["crash"] > DECAY_SECONDS["ride"] > DECAY_SECONDS["snare"]
    assert DECAY_SECONDS["hihat"] < HIHAT_OPEN_DECAY_SECONDS
    later = 0.25
    closed = state_at([(1.0, HIHAT_CLOSED, 100)], 1.0 + later)
    opened = state_at([(1.0, HIHAT_OPEN, 100)], 1.0 + later)
    assert closed.level("hihat") == 0.0 and not closed.is_hihat_open
    assert opened.level("hihat") > 0.0 and opened.is_hihat_open
    assert state_at([(1.0, HIHAT_OPEN, 100)], 1.0).is_hihat_open
    assert not state_at([(1.0, HIHAT_CLOSED, 100)], 1.0).is_hihat_open


def test_the_toms_light_by_their_number_from_the_highest():
    rows = [(1.0, TOM_HIGH, 100), (1.0, TOM_LOW, 100), (3.0, TOM_MID, 100)]
    state = state_at(rows, 1.01)
    assert set(state.levels) == {"tom1", "tom3"}
    assert [shape.piece for shape in kit_shapes(3) if shape.lane == "toms"] == ["tom1", "tom2", "tom3"]


def test_the_kit_has_as_many_toms_as_the_work_and_everything_fits_its_canvas():
    for tom_count in range(0, 7):
        shapes = kit_shapes(tom_count)
        assert sum(shape.lane == "toms" for shape in shapes) == tom_count
        assert {"kick", "snare", "hihat", "ride", "crash"} <= {shape.piece for shape in shapes}
        for shape in shapes:
            assert shape.x - shape.rx >= 0.0 and shape.x + shape.rx <= KIT_WIDTH, shape
            assert shape.y - shape.ry - 1.0 >= 0.0 and shape.y + shape.shell + shape.ry <= KIT_HEIGHT, shape


def test_the_quantized_lights_change_with_the_decay_and_stay_still_without_hits():
    quiet = state_at([(1.0, KICK, 100)], 5.0)
    assert set(light_levels(quiet, 0)) == {0}
    assert light_levels(state_at([(1.0, KICK, 100)], 1.0), 0) != light_levels(state_at([(1.0, KICK, 100)], 1.1), 0)


def test_the_sounding_piece_shows_lit_in_the_frame_and_the_others_do_not():
    scene = scene_with([(2.0, KICK, 120), (2.0, TOM_HIGH, 120), (2.0, TOM_MID, 120), (2.0, TOM_LOW, 120)])
    image = render_frame(QuadFrame(scene), WIDTH, HEIGHT, 2.01)
    assert is_orange(image.pixelColor(*piece_pixel(scene, "kick")))
    assert is_orange(image.pixelColor(*piece_pixel(scene, "tom1")))
    assert not is_orange(image.pixelColor(*piece_pixel(scene, "snare")))
    assert not is_orange(image.pixelColor(*piece_pixel(scene, "crash")))
    later = render_frame(QuadFrame(scene), WIDTH, HEIGHT, 2.5)
    assert not is_orange(later.pixelColor(*piece_pixel(scene, "kick")))


def test_a_hidden_piece_never_lights_and_shows_dimmed():
    rows = [(2.0, KICK, 120), (2.0, TOM_MID, 120), (2.0, TOM_HIGH, 120), (2.0, TOM_LOW, 120)]
    shown = scene_with(rows)
    hidden = scene_with(rows, hidden=("kick",))
    image = render_frame(QuadFrame(hidden), WIDTH, HEIGHT, 2.01)
    assert not is_orange(image.pixelColor(*piece_pixel(hidden, "kick")))
    assert is_orange(image.pixelColor(*piece_pixel(hidden, "tom1")))
    baseline = render_frame(QuadFrame(shown), WIDTH, HEIGHT, 5.0)
    dimmed = render_frame(QuadFrame(hidden), WIDTH, HEIGHT, 5.0)
    kick_x, kick_y = piece_pixel(shown, "kick")
    assert (distance_to_background(dimmed.pixelColor(kick_x, kick_y))
            < distance_to_background(baseline.pixelColor(kick_x, kick_y)))


def test_the_kit_takes_the_left_and_hiding_it_gives_the_room_back_to_the_lanes():
    with_kit = scene_with([(2.0, KICK, 100)])
    without = scene_with([(2.0, KICK, 100)], is_kit_visible=False)
    assert with_kit.kit_width() > 0.0 and without.kit_width() == 0.0
    assert with_kit.plot_rect().left() == with_kit.kit_width() + LABEL_COLUMN_WIDTH
    assert without.plot_rect().left() == LABEL_COLUMN_WIDTH
    assert with_kit.kit_width() <= WIDTH * 0.4
    narrow = OffscreenDrums()
    narrow.place_offscreen(300, 400, 1.0, 0.0)
    assert narrow.kit_width() == pytest.approx(120.0)


def test_the_kit_is_repainted_only_when_something_changes():
    scene = scene_with([(2.0, KICK, 100)])
    frame = QuadFrame(scene)
    render_frame(frame, WIDTH, HEIGHT, 5.0)
    quiet_image = scene._kit_image
    render_frame(frame, WIDTH, HEIGHT, 5.5)
    assert scene._kit_image is quiet_image
    render_frame(frame, WIDTH, HEIGHT, 2.0)
    assert scene._kit_image is not quiet_image
    lit_image = scene._kit_image
    render_frame(frame, WIDTH, HEIGHT, 2.0)
    assert scene._kit_image is lit_image
    scene.set_hidden_lanes(("snare",))
    render_frame(frame, WIDTH, HEIGHT, 2.0)
    assert scene._kit_image is not lit_image


def test_the_offscreen_frame_depends_only_on_time_and_without_kit_only_the_row_icons_light():
    rows = [(2.0, KICK, 120), (2.0, CRASH, 90)]
    first = render_frame(QuadFrame(scene_with(rows)), WIDTH, HEIGHT, 2.02)
    second = render_frame(QuadFrame(scene_with(rows)), WIDTH, HEIGHT, 2.02)
    assert first == second
    other = render_frame(QuadFrame(scene_with(rows)), WIDTH, HEIGHT, 3.0)
    assert first != other
    hidden = scene_with(rows, is_kit_visible=False)
    image: QImage = render_frame(QuadFrame(hidden), WIDTH, HEIGHT, 2.02)
    assert hidden._kit_image is None
    # Without the kit, what lights on the left is only the drawing of the struck pieces beside their lane names.
    icons_end = round(ROW_ICON_GAP + ROW_ICON_SIZE + 2)
    assert any(is_orange(image.pixelColor(x, y)) for x in range(0, icons_end, 2) for y in range(0, HEIGHT, 2))
    assert not any(is_orange(image.pixelColor(x, y)) for x in range(icons_end, 80, 4) for y in range(0, HEIGHT, 4))
    quiet = render_frame(QuadFrame(hidden), WIDTH, HEIGHT, 3.0)
    assert not any(is_orange(quiet.pixelColor(x, y)) for x in range(0, 80, 4) for y in range(0, HEIGHT, 4))
