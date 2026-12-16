"""Library card and work header count the same tracks: the lanes of the multitrack (what the header shows), with
the notes-file count only for a work without stems.json."""
from __future__ import annotations

import json

from curated_work import write_curation
from test_multitrack_model import BAND, make_work

from zapada.works.library import count_work_tracks, read_work_entry
from zapada.works.multitrack import build_lanes
from zapada.works.work import WorkPaths


def write_stale_notes(paths: WorkPaths, names: tuple[str, ...]) -> None:
    """Notes files left by an earlier transcription, for tracks that are no longer lanes (or no longer transcribed)."""
    paths.midi_dir.mkdir(parents=True, exist_ok=True)
    for name in names:
        paths.notes_file(name).write_text("{}", encoding="utf-8")


def test_a_curated_other_does_not_count_its_old_family_notes_on_the_card(tmp_path):
    # Other was transcribed whole before the curation split it: track-other is a stale file, not a lane any more.
    paths = make_work(tmp_path, {"bass": -16.0, "piano": -30.0, "other": -20.0})
    write_curation(paths, seconds=0.2, with_question=False)
    write_stale_notes(paths, ("track-bass", "track-other", "track-other-clarinet"))
    lanes = build_lanes(tmp_path)
    count = count_work_tracks(paths)
    assert count.total == len(lanes) == 5
    assert count.transcribed == 2
    assert count.separated
    assert read_work_entry(tmp_path, is_quick=False).track_count == 5


def test_a_silent_track_with_old_notes_is_not_counted_on_the_card(tmp_path):
    # The silent piano keeps its notes file from before it went silent; the header lists 6 lanes and the card must too.
    paths = make_work(tmp_path, {**BAND, "piano": -70.0})
    write_stale_notes(paths, ("track-piano", "track-bass"))
    count = count_work_tracks(paths)
    assert count.total == len(build_lanes(tmp_path)) == 6
    assert count.transcribed == 1


def test_a_separated_work_with_no_notes_yet_has_lanes_but_none_transcribed(tmp_path):
    paths = make_work(tmp_path, BAND)
    count = count_work_tracks(paths)
    assert (count.total, count.transcribed, count.separated) == (7, 0, True)
    entry = read_work_entry(tmp_path, is_quick=False)
    assert entry.track_count == 7
    assert entry.transcribed_track_count == 0


def test_a_work_without_stems_counts_its_track_notes(tmp_path):
    paths = WorkPaths(tmp_path)
    paths.midi_dir.mkdir(parents=True)
    paths.work_file.write_text(json.dumps({"version": 1, "title": "Band", "kind": "audio"}), encoding="utf-8")
    write_stale_notes(paths, ("track-bass", "track-drums", "track-other-clarinet", "track-other-clarinet~1"))
    count = count_work_tracks(paths)
    assert (count.total, count.transcribed, count.separated) == (3, 3, False)
