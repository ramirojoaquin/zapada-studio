"""The Score drawing of the drums and of the percussion, with real clicks: their notes control shows the part as
notation (the work's draft score, written from the notes with its beats and downbeats: a drum set staff for a kit, a
1-line staff per instrument for split Latin percussion) with the cursor in time; Lanes brings the canvas back, Roll
hides it in the drums, and the choice is kept per work. Without a score it offers to create it. The percussion's
control has no Roll or Falling: it has no pitches."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from test_mix_ui_e2e import click
from test_multitrack_e2e import band_work, english, open_band_work, open_percussion_work, percussion_work, window  # noqa: F401
from test_stage_e2e import open_lane_part

from zapada.app.viewers.notes_modes import OWN_PREFIX
from zapada.app.viewers.roll_lane import FALLING, SCROLL
from zapada.app.viewers.score.part_notation import part_row_index, staff_names
from zapada.app.viewers.score.score_loading import PartRow
from zapada.runtime import engines
from zapada.transcription.notes_io import write_notes_file
from zapada.transcription.track_notes import track_notes_file
from zapada.works.view_state import VIEW_FILE_NAME, read_view_file
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool", "english")
needs_engine = pytest.mark.skipif(not engines.ENGINES["omr"].is_available(),
                                  reason="needs the omr extra (uv sync --extra engines)")

# A rock beat at 120 BPM: kick and snare on the beats, closed hi-hat on the eighths.
KIT_NOTES = ([{"pitch": 36 if index % 2 == 0 else 38, "start": 0.5 * index, "end": 0.5 * index + 0.1,
               "velocity": 100, "hand": None} for index in range(32)]
             + [{"pitch": 42, "start": 0.25 * index, "end": 0.25 * index + 0.05, "velocity": 70, "hand": None}
                for index in range(64)])
BEATS = [0.5 * index for index in range(40)]
WAIT_MILLISECONDS = 30000


def write_beats(root: Path) -> None:
    paths = WorkPaths(root)
    paths.beats_file.parent.mkdir(parents=True, exist_ok=True)
    paths.beats_file.write_text(json.dumps({"version": 1, "source": "beat_this", "beats": BEATS,
                                            "downbeats": BEATS[::4]}), encoding="utf-8")


def write_draft_score(root: Path) -> None:
    """What the Create score job does: the draft score of the work's notes (MusicXML, parts.json and tempo map)."""
    invocation = engines.omr_invocation("score_cli", [str(root)])
    subprocess.run(invocation.command, env=invocation.environment, check=True, capture_output=True,
                   stdin=subprocess.DEVNULL, timeout=180)


def kit_work(root: Path) -> Path:
    write_notes_file(track_notes_file(WorkPaths(root), "drums"), "track-drums", KIT_NOTES, [])
    write_beats(root)
    return root


def saved_layout(root: Path, viewer: str) -> str | None:
    return read_view_file(root / "Transcription" / VIEW_FILE_NAME).viewer_options.get(viewer, {}).get("layout")


def is_ready(notation) -> bool:
    return notation.score.state == "ready" and notation.score._current is not None


def test_the_row_of_a_part_is_its_own_track_or_the_set_that_holds_it():
    rows = [PartRow("Piano", (0, 1), "piano"), PartRow("Percussion", (2, 3, 4), "drums")]
    assert part_row_index(rows, "drums") == 1
    assert part_row_index(rows, "drums/congas") == 1
    assert part_row_index(rows, "bass") is None and part_row_index(rows, None) is None


def test_each_staff_is_named_by_its_instrument_or_the_track_that_holds_it():
    row = PartRow("Percussion", (1, 2, 3, 4), "drums", ("drum-set", "congas", "cowbell-agogo", "percussion-2"))
    assert staff_names(row, "Drums", {"cowbell-agogo": "My cowbell"}) == ("Drums", "Congas", "My cowbell",
                                                                          "Percussion 2")
    # A score that does not say which instrument each staff holds names only a part with a single staff.
    assert staff_names(PartRow("Drum kit", (1,), "drums"), "Drums", {}) == ("Drums",)
    assert staff_names(PartRow("Percussion", (1, 2), "drums"), "Drums", {}) == ()
    assert staff_names(None, "Drums", {}) == ()


@needs_engine
def test_the_drums_score_shows_the_kit_staff_with_its_cursor_and_lanes_and_roll_bring_the_canvas_back(
        qtbot, window, band_work):
    root = kit_work(band_work)
    write_draft_score(root)
    open_band_work(qtbot, window, root)
    open_lane_part(qtbot, window, "drums")
    stage = window.work_view.stage
    qtbot.waitUntil(lambda: stage.shown_viewers() == ("drum-kit",) and len(stage.drums.hits) > 0, timeout=15000)
    pane, notation, control = stage.panes["drum-kit"], stage.notations["drum-kit"], stage.notes_options["drum-kit"]
    click(control.control.button(OWN_PREFIX + "score"))
    assert pane.is_notation_shown() and not stage.drums.isVisible() and notation.isVisible()
    qtbot.waitUntil(lambda: is_ready(notation), timeout=WAIT_MILLISECONDS)
    rows = notation.score.part_rows
    drums_row = rows[notation.score.part_index]
    assert drums_row.track == "drums" and notation.score._current.engraved.part_indices == drums_row.parts
    assert saved_layout(root, "drum-kit") == "score"
    # The cursor follows the time: later in the song it is further right.
    window.work_view.controller.seek(1.0)
    notation.update_playhead()
    early = notation.score.cursor_rect.center().x()
    window.work_view.controller.seek(9.0)
    notation.update_playhead()
    assert notation.score.cursor_rect.center().x() > early
    # Lanes brings the canvas back; Score again and then Roll shows the roll, not the score.
    click(control.control.button(OWN_PREFIX + "lanes"))
    assert not pane.is_notation_shown() and stage.drums.isVisible()
    click(control.control.button(OWN_PREFIX + "score"))
    assert pane.is_notation_shown()
    click(control.control.button(SCROLL))
    assert not pane.is_notation_shown() and stage.drums.isVisible()
    click(control.control.button(OWN_PREFIX + "score"))
    window.work_view.close_work()
    open_band_work(qtbot, window, root)
    open_lane_part(qtbot, window, "drums")
    qtbot.waitUntil(lambda: stage.shown_viewers() == ("drum-kit",), timeout=15000)
    assert stage.panes["drum-kit"].is_notation_shown()


@needs_engine
def test_in_score_kit_and_pieces_are_disabled_with_their_reason_and_the_zoom_zooms_the_score(
        qtbot, window, band_work):
    root = kit_work(band_work)
    write_draft_score(root)
    open_band_work(qtbot, window, root)
    open_lane_part(qtbot, window, "drums")
    stage = window.work_view.stage
    qtbot.waitUntil(lambda: stage.shown_viewers() == ("drum-kit",) and len(stage.drums.hits) > 0, timeout=15000)
    options, control, notation = stage.drum_options, stage.notes_options["drum-kit"], stage.notations["drum-kit"]
    assert options.kit_button.isEnabled() and options.pieces_button.isEnabled()
    click(control.control.button(OWN_PREFIX + "score"))
    # The score has no kit drawing and writes every piece: both show disabled and say why in their tooltip.
    assert not options.kit_button.isEnabled() and not options.pieces_button.isEnabled()
    assert options.kit_button.toolTip().startswith("The score has no drum kit drawing: choose Lanes or Staff")
    assert options.pieces_button.toolTip().startswith("The score writes every piece of the kit")
    QTest.mouseClick(options.kit_button, Qt.MouseButton.LeftButton)
    assert options.kit_button.isChecked() and stage.drums.is_kit_visible
    # The zoom of the bar zooms the score, not the hidden lanes.
    qtbot.waitUntil(lambda: is_ready(notation), timeout=WAIT_MILLISECONDS)
    score_zoom, window_seconds = notation.score.zoom, stage.drums.window_seconds
    click(options.zoom.zoom_in_button)
    assert notation.score.zoom > score_zoom and stage.drums.window_seconds == window_seconds
    # The kit staff carries the part's name at its left; once the start of the strip scrolls out of view, its short
    # name stays at the left edge over the notes, and it goes away when the start comes back into view.
    assert notation.score.staff_names == ("Drums",) and notation.score.sticky_staff_names == ()
    for _ in range(3):
        click(options.zoom.zoom_in_button)
    window.work_view.controller.seek(14.0)
    notation.update_playhead()
    assert notation.score.view.horizontalScrollBar().value() > 0
    assert notation.score.sticky_staff_names == ("Drums",)
    for _ in range(3):
        click(options.zoom.zoom_out_button)
    window.work_view.controller.seek(0.0)
    notation.update_playhead()
    assert notation.score.sticky_staff_names == ()
    click(control.control.button(OWN_PREFIX + "lanes"))
    assert options.kit_button.isEnabled() and options.pieces_button.isEnabled()
    assert options.kit_button.toolTip().startswith("Shows a drum kit that lights up with each hit")
    click(options.kit_button)
    assert not options.kit_button.isChecked() and not stage.drums.is_kit_visible
    click(options.zoom.zoom_in_button)
    assert stage.drums.window_seconds < window_seconds


@needs_engine
def test_the_percussion_score_has_a_staff_per_instrument_and_its_control_no_roll(qtbot, window, percussion_work):
    write_beats(percussion_work)
    write_draft_score(percussion_work)
    open_percussion_work(qtbot, window, percussion_work)
    open_lane_part(qtbot, window, "drums")
    stage = window.work_view.stage
    qtbot.waitUntil(lambda: stage.shown_viewers() == ("percussion",) and len(stage.percussion.hits) > 0,
                    timeout=15000)
    control = stage.percussion_notes.control
    assert control.button(OWN_PREFIX + "lanes").isChecked()
    assert SCROLL not in control._buttons and FALLING not in control._buttons
    notation = stage.notations["percussion"]
    click(control.button(OWN_PREFIX + "score"))
    assert stage.panes["percussion"].is_notation_shown() and not stage.percussion.isVisible()
    qtbot.waitUntil(lambda: is_ready(notation), timeout=WAIT_MILLISECONDS)
    row = notation.score.part_rows[notation.score.part_index]
    assert row.track == "drums" and len(row.parts) >= 2
    # Each 1-line staff carries the name of its instrument, as the percussion viewer names its rows.
    lanes = {lane.id: lane for lane in stage.percussion.hits.lane_list}
    assert notation.score.staff_names == tuple(stage.percussion.full_row_name(lanes[lane]) for lane in row.lanes)
    # The cursor follows the time on the staves of the set too.
    window.work_view.controller.seek(1.0)
    notation.update_playhead()
    early = notation.score.cursor_rect.center().x()
    window.work_view.controller.seek(3.5)
    notation.update_playhead()
    assert notation.score.cursor_rect.center().x() > early > 0
    assert saved_layout(percussion_work, "percussion") == "score"
    click(control.button(OWN_PREFIX + "lanes"))
    assert stage.percussion.isVisible() and saved_layout(percussion_work, "percussion") is None


def test_without_a_score_the_drums_score_offers_to_create_it(qtbot, window, band_work, monkeypatch):
    root = kit_work(band_work)
    created = []
    monkeypatch.setattr(window.work_view.score_actions, "show_in_view",
                        lambda folder, title, on_ready: created.append(folder))
    open_band_work(qtbot, window, root)
    open_lane_part(qtbot, window, "drums")
    stage = window.work_view.stage
    qtbot.waitUntil(lambda: stage.shown_viewers() == ("drum-kit",), timeout=15000)
    click(stage.notes_options["drum-kit"].control.button(OWN_PREFIX + "score"))
    notation = stage.notations["drum-kit"]
    assert notation.score.state == "empty" and notation.score.generate_button.isVisible()
    click(notation.score.generate_button)
    assert created == [root]
