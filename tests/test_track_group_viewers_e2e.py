"""Each group of the track tree and one child of each open in their viewer with real clicks (the Part menu of the
stage): voices in the voice viewer with the lead and the backing together and the karaoke, a voice on its own; the drum
kit in the drums viewer and a piece of it in the percussion viewer, in strokes mode; the percussion set in the
percussion viewer drawing its instruments and each of them in strokes mode; a family in the roll with a legend and each
child in its native viewer; a track of no known instrument in the roll named "Notes".

Without a GPU (offscreen) the QRhi widgets do not paint: what a viewer shows is checked by drawing its scene with the
same batch it would send to the GPU (`scene_image`)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from curated_work import curation_payload, write_stem_curation
from test_song_viewers_e2e import bar, choose_part, choose_viewer, is_tinted_near, scene_image, window, x_at  # noqa: F401
from test_stage_e2e import make_band_work, open_work_in_part

from zapada.app.viewers.approach_cues import UPCOMING, CueMode
from zapada.app.viewers.percussion.percussion_viewer import SET_MODE, STROKES_MODE
from zapada.app.viewers.viewer_catalog import native_viewer
from zapada.transcription.notes_io import write_notes_file
from zapada.transcription.track_notes import record_track, track_notes_file
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool", "english")

LEAD_NOTES = [{"pitch": 64, "start": 1.0, "end": 1.8, "velocity": 90, "hand": None},
              {"pitch": 67, "start": 2.0, "end": 2.8, "velocity": 90, "hand": None}]
BACKING_NOTES = [{"pitch": 55, "start": 1.0, "end": 1.8, "velocity": 70, "hand": None},
                 {"pitch": 59, "start": 3.0, "end": 3.8, "velocity": 70, "hand": None}]
KIT_NOTES = [{"pitch": 36, "start": 1.0, "end": 1.1, "velocity": 100, "hand": None},
             {"pitch": 38, "start": 1.5, "end": 1.6, "velocity": 100, "hand": None},
             {"pitch": 42, "start": 2.0, "end": 2.1, "velocity": 80, "hand": None},
             {"pitch": 46, "start": 2.5, "end": 2.6, "velocity": 80, "hand": None}]
# Congas (63 open on drum 1, 62 muted), a cowbell and a shaker.
SET_NOTES = [{"pitch": 63, "start": 1.0, "end": 1.1, "velocity": 110, "hand": None},
             {"pitch": 62, "start": 1.5, "end": 1.6, "velocity": 70, "hand": None},
             {"pitch": 56, "start": 2.0, "end": 2.1, "velocity": 100, "hand": None},
             {"pitch": 70, "start": 2.5, "end": 2.6, "velocity": 90, "hand": None}]
WIND_NOTES = [{"pitch": 72, "start": 1.0, "end": 1.8, "velocity": 90, "hand": None}]
SAX_NOTES = [{"pitch": 60, "start": 2.0, "end": 2.8, "velocity": 90, "hand": None}]
OTHER_NOTES = [{"pitch": 65, "start": 1.0, "end": 1.8, "velocity": 90, "hand": None}]
LEVELS = {name: -6.0 for name in ("vocals", "drums", "bass", "guitar", "piano", "other")}


def write_track(root: Path, track: str, notes: list[dict]) -> None:
    write_notes_file(root / "Transcription" / "midi" / f"track-{track}.notes.json", f"track-{track}", notes, [])


def make_groups_work(root: Path, drums: str) -> Path:
    """A band work with its voices (lead and backing), its drums as a `kit` or a percussion `set`, a woodwinds family
    (trumpet and saxophone) and the rest of Other as a track of no known instrument."""
    make_band_work(root)
    write_track(root, "lead_vocals", LEAD_NOTES)
    write_track(root, "backing_vocals", BACKING_NOTES)
    write_track(root, "other-clarinet", WIND_NOTES)
    write_track(root, "other-saxophone", SAX_NOTES)
    paths = WorkPaths(root)
    payload = curation_payload(with_question=False)
    paths.curation_file.write_text(json.dumps(payload), encoding="utf-8")
    write_stem_curation(paths, LEVELS, drums_kind="percussion" if drums == "set" else "drum-kit")
    paths.midi_dir.mkdir(parents=True, exist_ok=True)
    write_notes_file(track_notes_file(paths, "drums"), "track-drums", KIT_NOTES if drums == "kit" else SET_NOTES, [])
    if drums == "set":
        record_track(paths, "drums", {"instrument": "percussion", "lanes": {"congas": 10, "cowbell": 9, "shaker": 8}})
    return root


def make_notes_work(root: Path) -> Path:
    """A band work whose Other is one track of no known instrument."""
    make_band_work(root)
    write_track(root, "other", OTHER_NOTES)
    return root


def open_group_part(qtbot, window, root: Path, track: str) -> None:
    open_work_in_part(qtbot, window, root)
    choose_part(qtbot, window, "piano", track)


def region_differs(first, second, rect) -> bool:
    """Whether the pixels inside `rect` are not the same in the two images (an instrument of the set lit or not)."""
    area = rect.toRect()
    return first.copy(area) != second.copy(area)


def wait_for(qtbot, condition) -> None:
    qtbot.waitUntil(condition, timeout=15000)


def test_the_voices_group_opens_the_voice_viewer_with_lead_and_backing_together_and_a_voice_on_its_own(
        qtbot, window, tmp_path):
    root = make_groups_work(tmp_path / "work", "kit")
    open_group_part(qtbot, window, root, "vocals")
    stage = window.work_view.stage
    assert stage.shown_viewers() == ("voice",)
    wait_for(qtbot, lambda: len(stage.voice.voice_notes) == len(LEAD_NOTES) + len(BACKING_NOTES))
    assert len(set(stage.voice.voice_notes.lines.tolist())) == 2
    assert stage.voice_karaoke is not None
    choose_part(qtbot, window, "voice", "backing_vocals")
    assert stage.shown_viewers() == ("voice",)
    wait_for(qtbot, lambda: len(stage.voice.voice_notes) == len(BACKING_NOTES))
    assert len(set(stage.voice.voice_notes.lines.tolist())) == 1


def test_the_drum_kit_group_opens_the_drums_and_a_piece_of_it_the_percussion_in_strokes_mode(qtbot, window, tmp_path):
    root = make_groups_work(tmp_path / "work", "kit")
    open_group_part(qtbot, window, root, "drums")
    stage = window.work_view.stage
    assert stage.shown_viewers() == ("drum-kit",)
    wait_for(qtbot, lambda: len(stage.drums.hits) == len(KIT_NOTES))
    choose_part(qtbot, window, "drum-kit", "hi_hat")
    assert stage.shown_viewers() == ("percussion",)
    wait_for(qtbot, lambda: len(stage.percussion.hits) == 2)
    hits = stage.percussion.hits
    assert hits.mode == STROKES_MODE
    assert hits.lane_ids == ("hihat-closed", "hihat-open")


def test_the_percussion_set_draws_its_instruments_and_lights_a_lane_on_a_hit(qtbot, window, tmp_path):
    root = make_groups_work(tmp_path / "work", "set")
    open_group_part(qtbot, window, root, "drums")
    stage = window.work_view.stage
    assert stage.shown_viewers() == ("percussion",)
    wait_for(qtbot, lambda: len(stage.percussion.hits) == len(SET_NOTES))
    percussion = stage.percussion
    assert percussion.hits.mode == SET_MODE
    assert set(percussion.hits.lane_ids) == {"shaker", "cowbell", "congas"}
    assert percussion.label_column_width > 156 + 150
    rects = percussion.set_instrument_rects()
    assert set(rects) == {"shaker", "cowbell", "congas"}
    assert all(rect.left() > 0 and rect.right() < percussion.set_panel_width() for rect in rects.values())
    window.work_view.controller.seek(1.0)
    assert percussion.lane_levels_at(1.02).get("congas", 0.0) > 0.5
    assert percussion.lane_levels_at(1.02).get("cowbell", 0.0) == 0.0
    window.work_view.controller.seek(2.0)
    assert percussion.lane_levels_at(2.02).get("cowbell", 0.0) > 0.5
    assert percussion.lane_levels_at(2.02).get("congas", 0.0) == 0.0
    # Without the anticipation cue, which rings the cowbell before its hit at 2 s (test_song_viewers_e2e covers it).
    UPCOMING.cue = CueMode.OFF
    window.work_view.controller.seek(1.02)
    lit = scene_image(percussion)
    window.work_view.controller.seek(1.9)
    off = scene_image(percussion)
    assert region_differs(lit, off, rects["congas"]) and not region_differs(lit, off, rects["cowbell"])
    choose_part(qtbot, window, "percussion", "drums/congas")
    wait_for(qtbot, lambda: percussion.hits.mode == STROKES_MODE and len(percussion.hits) == 2)
    assert set(percussion.hits.lane_ids) == {"conga-open", "conga-muted"}
    window.work_view.controller.seek(1.5)
    assert percussion.struck_lanes(1.52) == {"conga-muted"}


def test_a_family_opens_the_roll_with_a_legend_of_its_children_and_a_child_its_own_viewer(qtbot, window, tmp_path):
    root = make_groups_work(tmp_path / "work", "kit")
    open_group_part(qtbot, window, root, "other/woodwind")
    stage = window.work_view.stage
    assert stage.shown_viewers() == ("roll",)
    wait_for(qtbot, lambda: len(stage.generic_roll.layers) == 2)
    assert [layer.name for layer in stage.generic_roll.layers] == ["Clarinet", "Saxophone"]
    assert stage.generic_roll.roll_lane.notes.titles == ("Clarinet", "Saxophone")
    choose_part(qtbot, window, "roll", "other/clarinet")
    assert stage.shown_viewers() == (native_viewer("clarinet-bb"),)


def test_a_track_of_no_known_instrument_opens_the_roll_named_notes_and_can_be_viewed_as_any_sheet(
        qtbot, window, tmp_path):
    root = make_notes_work(tmp_path / "work")
    open_group_part(qtbot, window, root, "other")
    stage = window.work_view.stage
    assert stage.shown_viewers() == ("roll",)
    assert bar(window, "roll").viewer_button.text() == "Notes"
    wait_for(qtbot, lambda: len(stage.generic_roll.layers) == 1)
    assert window.work_view.stage_slots.can_read_as("roll")
