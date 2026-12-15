"""Piano accordion viewer with real clicks on the whole window: an accordion part with a right-hand melody and a
left-hand bass and chord, opened from the viewer menu and from "View as", with the treble keys and the Stradella
buttons of each attack and the lane that seeks.

It uses the window, the synthetic band work and the clicks of test_stage_e2e (double player, no audio or models)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_button_viewers_e2e import click_lane
from test_fingering_viewers_e2e import make_sax_work
from test_read_as_e2e import choose_read_as
from test_stage_e2e import (  # noqa: F401
    bar,
    click,
    click_in_popup,
    click_menu_action,
    english,
    make_band_work,
    open_part_menu,
    open_work_in_part,
    window,
)

from zapada.instruments.notes import parse_note
from zapada.transcription.notes_io import write_notes_file
from zapada.works.view_state import VIEW_FILE_NAME, StageSlot, read_view_file

pytestmark = pytest.mark.usefixtures("process_pool")

VIEWER = "piano-accordion"
# Right hand E4 G4 C5 over a C bass, then a G major chord on the left under a D5.
ACCORDION_NOTES = [{"pitch": parse_note(name), "start": start, "end": start + 0.4, "velocity": 90, "hand": None}
                   for name, start in (("E4", 0.5), ("G4", 1.0), ("C5", 1.5), ("C2", 0.5), ("D5", 2.0),
                                       ("G2", 2.0), ("B2", 2.0), ("D3", 2.0))]


def make_accordion_work(root: Path) -> Path:
    """The synthetic band work with the `other` track transcribed as piano accordion."""
    make_band_work(root)
    midi = root / "Transcription" / "midi"
    (midi / "tracks.json").write_text(json.dumps({"version": 1, "tracks": {"other": {"instrument": VIEWER}}}),
                                      encoding="utf-8")
    write_notes_file(midi / "track-other.notes.json", "track-other", ACCORDION_NOTES, [])
    return root


def test_the_piano_accordion_lights_the_keys_and_the_stradella_buttons_with_real_clicks(qtbot, window, tmp_path):
    root = make_accordion_work(tmp_path / "band")
    open_work_in_part(qtbot, window, root)
    view = window.work_view
    click_in_popup(open_part_menu(qtbot, window, "piano").rows["other"])
    click(bar(window, "piano").viewer_button)
    viewer_menu = view.stage_slots.viewer_menu
    click_menu_action(qtbot, viewer_menu, viewer_menu.action_for(VIEWER))
    qtbot.waitUntil(lambda: len(view.fingering.line(VIEWER)) == 4, timeout=15000)
    assert view.stage.slots == (StageSlot(VIEWER, "other"),)
    canvas = view.fingering.canvases[VIEWER]
    assert canvas.isVisible() and canvas.time_lane is not None
    steps = view.fingering.line(VIEWER).steps
    left = [(note.button.row, note.button.root_name) for step in steps for note in step.notes if note.is_left]
    assert left == [("bass", "C"), ("major", "G")]
    right = [note.shown for step in steps for note in step.notes if not note.is_left]
    assert right == [parse_note(name) for name in ("E4", "G4", "C5", "D5")]
    seeks: list[float] = []
    canvas.seek_requested.connect(seeks.append)
    click_lane(canvas)
    assert len(seeks) == 1 and seeks[0] >= 0.0


def test_view_as_reads_a_track_on_the_piano_accordion(qtbot, window, tmp_path):
    root = make_sax_work(tmp_path / "band")
    open_work_in_part(qtbot, window, root)
    view, stage = window.work_view, window.work_view.stage
    click_in_popup(open_part_menu(qtbot, window, "piano").rows["other"])
    choose_read_as(qtbot, window, "piano", "keyboards", VIEWER)
    assert stage.slots == (StageSlot(VIEWER, "other"),)
    assert bar(window, VIEWER).read_as_button.text() == "Accordion, piano side"
    qtbot.waitUntil(lambda: len(view.fingering.line(VIEWER)) > 0, timeout=15000)
    assert all(not note.is_left for step in view.fingering.line(VIEWER).steps for note in step.notes)
    assert read_view_file(root / "Transcription" / VIEW_FILE_NAME).read_as == {"other": VIEWER}
