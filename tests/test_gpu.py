"""The GPU drawing primitives on their own: runs of the quad batch, clipping and snapping of rectangles, and the text
atlas, whose texture coordinates must match the image it hands to the renderer even when it grows or empties in the
middle of a frame (VIS-03)."""
from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage

from zapada.app.ui import theme
from zapada.app.ui.gpu import (
    ATLAS_MAX_HEIGHT,
    ATLAS_PADDING,
    ATLAS_START_HEIGHT,
    ATLAS_WIDTH,
    CORNER_RADIUS,
    GRADIENT_BOTTOM,
    GRADIENT_TOP,
    IMAGE_OPACITY,
    UV,
    QuadBatch,
    TextAtlas,
    clip_rects,
    snap_rects,
)
from zapada.app.viewers.viewer_engine import OffscreenImages


@pytest.fixture(scope="module", autouse=True)
def application(qapp):
    return qapp


def text_rows(batch: QuadBatch) -> np.ndarray:
    return batch.instances()


def covered_alpha(image: QImage, uv: np.ndarray) -> float:
    """The largest alpha inside the part of the atlas image that `uv` points at."""
    u0, v0, u1, v1 = uv
    left, top = int(u0 * image.width()), int(v0 * image.height())
    right, bottom = int(np.ceil(u1 * image.width())), int(np.ceil(v1 * image.height()))
    return max(image.pixelColor(x, y).alpha() for x in range(left, right) for y in range(top, bottom))


def assert_rows_match_entries(atlas: TextAtlas, rows: np.ndarray, texts: list[str], image: QImage) -> None:
    for row, text in zip(rows, texts, strict=True):
        found = atlas.entry(text, theme.TEXT, 1.0)
        expected = (found.x / image.width(), found.y / image.height(), (found.x + found.width) / image.width(),
                    (found.y + found.height) / image.height())
        assert row[UV] == pytest.approx(expected, abs=1e-6), text
        assert covered_alpha(image, row[UV]) > 0, text


def test_texts_added_before_the_atlas_grows_point_at_their_place_in_the_grown_image():
    atlas = TextAtlas(QFont(), "labels")
    batch = QuadBatch()
    renderer = OffscreenImages()
    texts = [f"{second // 60}:{second % 60:02d}" for second in range(200)]
    for index, text in enumerate(texts):
        atlas.add_text(batch, text, 10.0 * index, 20.0, theme.TEXT, 1.0)
    atlas.register(renderer)
    image = renderer.images["labels"]
    assert image.height() > ATLAS_START_HEIGHT
    assert_rows_match_entries(atlas, text_rows(batch), texts, image)


def test_texts_wiped_when_the_atlas_empties_mid_frame_are_placed_again():
    font = QFont()
    font.setPixelSize(40)
    atlas = TextAtlas(font, "titles")
    renderer = OffscreenImages()
    row_height = int(np.ceil(QFontMetricsF(font).height())) + 2 * ATLAS_PADDING
    wide = "W" * 30
    assert QFontMetricsF(font).horizontalAdvance(wide) > ATLAS_WIDTH / 2
    for row in range(ATLAS_MAX_HEIGHT // row_height - 1):
        atlas.entry(f"{row:03d} {wide}", theme.TEXT, 1.0)
    atlas.register(renderer)
    batch = QuadBatch()
    frame = ["first of the frame", *(f"new {row} {wide}" for row in range(3))]
    for text in frame:
        atlas.add_text(batch, text, 0.0, 50.0, theme.TEXT, 1.0)
    atlas.register(renderer)
    image = renderer.images["titles"]
    assert image.height() < ATLAS_MAX_HEIGHT
    assert_rows_match_entries(atlas, text_rows(batch), frame, image)


def test_an_empty_atlas_registers_nothing():
    renderer = OffscreenImages()
    TextAtlas(QFont(), "unused").register(renderer)
    assert renderer.images == {}


def test_shapes_without_texture_join_the_next_textured_run():
    batch = QuadBatch()
    batch.add_rect(0, 0, 10, 10, QColor(255, 0, 0))
    batch.add_image("a", 0, 0, 10, 10)
    batch.add_rect(0, 0, 10, 10, QColor(0, 255, 0))
    batch.add_image("a", 0, 0, 10, 10)
    batch.add_image("b", 0, 0, 10, 10)
    batch.add_rect(0, 0, 10, 10, QColor(0, 0, 255))
    assert batch.runs() == [("a", 0, 4), ("b", 4, 2)]


def test_shape_and_image_columns_hold_their_values():
    batch = QuadBatch()
    batch.add_rect(2, 4, 10, 6, QColor(255, 255, 255), radius=3.0)
    batch.add_image("a", 0, 0, 10, 10, opacity=0.25)
    batch.translate(1.0, 5.0)
    shape, image = batch.instances()
    assert (shape[GRADIENT_TOP], shape[GRADIENT_BOTTOM], shape[CORNER_RADIUS]) == (9.0, 15.0, 3.0)
    assert image[IMAGE_OPACITY] == 0.25


def test_clipping_moves_the_texture_coordinates_in_proportion():
    rects = np.array([[0.0, 0.0, 100.0, 50.0], [200.0, 0.0, 10.0, 10.0]])
    uvs = np.array([[0.0, 0.0, 1.0, 1.0], [0.0, 0.0, 1.0, 1.0]])
    clipped, clipped_uvs, keep = clip_rects(rects, uvs, QRectF(25.0, 10.0, 100.0, 100.0))
    assert keep.tolist() == [True, False]
    assert clipped.tolist() == [[25.0, 10.0, 75.0, 40.0]]
    assert clipped_uvs.tolist() == [[0.25, 0.2, 1.0, 1.0]]


def test_snapping_rounds_edges_to_the_physical_pixel_and_keeps_one_pixel():
    snapped = snap_rects(np.array([[0.3, 0.6, 0.1, 2.2]]), 2.0)
    assert snapped.tolist() == [[0.5, 0.5, 0.5, 2.5]]
