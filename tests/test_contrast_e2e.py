"""Colorblind palette and high contrast on the live viewers: switching either one changes, without reopening
anything, the colors that each visible viewer of the stage draws, and the high contrast variant adds the outline
behind the notes."""
from __future__ import annotations

import numpy as np
import pytest
from test_stage_e2e import open_work_in_part, window  # noqa: F401 (window fixtures)
from test_string_viewers_e2e import choose_viewer, make_strings_work
from test_viewers_sweep_e2e import SAMPLE_TIMES, pick_part

from zapada.app.ui import color_palettes, theme
from zapada.app.ui.gpu import COLOR0, QuadBatch, RhiCanvas

pytestmark = pytest.mark.usefixtures("english", "process_pool")


@pytest.fixture(autouse=True)
def restore_defaults():
    """Every test starts and ends with the Standard palette and no high contrast."""
    yield
    if theme.is_high_contrast():
        theme.apply_high_contrast(False)
    if theme.active_palette() != color_palettes.STANDARD:
        theme.apply_palette(color_palettes.STANDARD)


def drawn_colors(window) -> dict[str, set[tuple[float, ...]]]:
    """The colors that each visible canvas of the stage puts in its frame, across a few moments of the song."""
    colors: dict[str, set[tuple[float, ...]]] = {}
    for canvas in window.work_view.stage.findChildren(RhiCanvas):
        if not canvas.isVisible():
            continue
        found = colors.setdefault(type(canvas).__name__, set())
        for moment in SAMPLE_TIMES:
            clock = getattr(canvas, "clock", None)
            if clock is not None:
                clock.jump(moment)
            batch = QuadBatch()
            assert canvas.paint_guarded(batch)
            rows = batch.instances()
            found.update(tuple(np.round(color, 3)) for color in np.unique(rows[:, COLOR0], axis=0).tolist())
    return colors


def changed_canvases(before: dict, after: dict) -> set[str]:
    return {name for name in before if before[name] != after.get(name)}


def open_viewer(qtbot, window, track: str, viewer: str) -> None:
    pick_part(qtbot, window, track)
    current = window.work_view.stage.shown_viewers()[0]
    if current != viewer:
        choose_viewer(qtbot, window, viewer, current)
        qtbot.wait(30)


@pytest.mark.parametrize(("track", "viewer"), [("piano", "piano"), ("bass", "tablature"), ("guitar", "guitar")])
def test_each_viewer_follows_the_colorblind_palette_and_high_contrast_live(qtbot, window, tmp_path, track, viewer):
    make_strings_work(tmp_path / "work")
    open_work_in_part(qtbot, window, tmp_path / "work")
    open_viewer(qtbot, window, track, viewer)
    standard = drawn_colors(window)
    theme.apply_palette(color_palettes.COLORBLIND)
    colorblind = drawn_colors(window)
    assert changed_canvases(standard, colorblind), (track, viewer, "the notes ignore the palette")
    theme.apply_high_contrast(True)
    both = drawn_colors(window)
    assert changed_canvases(colorblind, both), (track, viewer, "the notes ignore high contrast")
    theme.apply_high_contrast(False)
    theme.apply_palette(color_palettes.STANDARD)
    assert drawn_colors(window) == standard


def test_high_contrast_outlines_the_notes_of_the_roll(qtbot, window, tmp_path):
    make_strings_work(tmp_path / "work")
    open_work_in_part(qtbot, window, tmp_path / "work")
    open_viewer(qtbot, window, "bass", "tablature")
    canvas = next(canvas for canvas in window.work_view.stage.findChildren(RhiCanvas) if canvas.isVisible()
                  and hasattr(canvas, "clock"))

    def shapes_at(moment: float) -> int:
        canvas.clock.jump(moment)
        batch = QuadBatch()
        assert canvas.paint_guarded(batch)
        return len(batch.instances())

    plain = max(shapes_at(moment) for moment in SAMPLE_TIMES)
    theme.apply_high_contrast(True)
    outlined = max(shapes_at(moment) for moment in SAMPLE_TIMES)
    assert outlined > plain
