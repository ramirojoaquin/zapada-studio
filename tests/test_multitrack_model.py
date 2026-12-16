"""Multitrack view without interface: lanes, drawing by family, 1 instrument rule, chord row, waveform peaks and notes
state of each lane according to the queue."""
import json
import os
from pathlib import Path

import numpy as np
import soundfile
from curated_work import write_curation, write_stem_curation

from zapada.app.mixer.lane_transcription import LaneNotes, read_lane_transcription
from zapada.app.tasks.jobs import Job, JobStatus, StepProgress, StepStatus
from zapada.audio.track_peaks import PEAKS_PER_SECOND, load_track_peaks, peaks_file, read_valid_peaks
from zapada.errors import ErrorInfo
from zapada.score.harmony import find_key
from zapada.separation.stems import StemEntry, StemsManifest, write_manifest
from zapada.works.multitrack import (
    DEFAULT_RANGE,
    DRAWING_DRUMS,
    DRAWING_GROUP,
    DRAWING_KEYS,
    DRAWING_MELODIC,
    DRAWING_PERCUSSION,
    DRAWING_VOICE,
    MIN_VIEW_SECONDS,
    TimeView,
    build_lanes,
    chord_moments,
    fitted_range,
    instrument_drawing,
    is_multitrack,
    lane_rows,
    read_chord_spans,
    read_work_chords,
    snap_to_measure,
)
from zapada.works.parts import Part
from zapada.works.work import WorkPaths

RATE = 8000
BAND = {"vocals": -20.0, "lead_vocals": -22.0, "backing_vocals": -26.0, "drums": -20.0, "kick": -21.0,
        "snare": -36.0, "toms": -32.0, "hi_hat": -38.0, "ride": -51.0, "crash": -59.0, "bass": -16.0,
        "guitar": -29.0, "piano": -34.0, "other": -20.0}


def write_tone(path: Path, seconds: float, amplitude: float = 0.5) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    times = np.arange(int(seconds * RATE)) / RATE
    tone = (amplitude * np.sin(2 * np.pi * 220 * times)).astype(np.float32)
    soundfile.write(str(path), np.stack([tone, tone * 0.5], axis=1), RATE)


def make_work(root: Path, tracks: dict[str, float], seconds: float = 0.2) -> WorkPaths:
    paths = WorkPaths(root)
    paths.stems_dir.mkdir(parents=True)
    for name in tracks:
        write_tone(paths.stems_dir / f"{name}.flac", seconds)
    entries = [StemEntry(name, f"{name}.flac", "test", rms) for name, rms in tracks.items()]
    write_manifest(paths.stems_manifest_file, StemsManifest(sample_rate=RATE, stems=entries))
    return paths


def test_a_band_has_one_lane_per_audible_instrument_in_the_part_menu_order(tmp_path):
    paths = make_work(tmp_path, {**BAND, "piano": -70.0})
    lanes = build_lanes(tmp_path)
    assert [lane.track for lane in lanes] == ["lead_vocals", "backing_vocals", "drums", "bass", "guitar", "other"]
    drawings = {lane.track: lane.drawing for lane in lanes}
    assert drawings == {"lead_vocals": DRAWING_VOICE, "backing_vocals": DRAWING_VOICE, "drums": DRAWING_DRUMS,
                        "bass": DRAWING_MELODIC, "guitar": DRAWING_MELODIC, "other": DRAWING_MELODIC}
    found = {lane.track: lane for lane in lanes}
    assert (found["bass"].range_low, found["bass"].range_high) == (26, 63)
    assert (found["backing_vocals"].range_low, found["backing_vocals"].range_high) == DEFAULT_RANGE
    assert found["drums"].audio_file == paths.stems_dir / "drums.flac"
    assert is_multitrack(lanes)


def test_with_curation_other_and_families_with_children_are_not_lanes(tmp_path):
    paths = make_work(tmp_path, {"bass": -16.0, "piano": -30.0, "other": -20.0})
    write_curation(paths, seconds=0.2, with_question=False)
    lanes = build_lanes(tmp_path)
    assert [lane.track for lane in lanes] == ["bass", "piano", "other/clarinet", "other/saxophone", "other/organ"]
    organ = lanes[-1]
    assert (organ.name, organ.drawing) == ("Organ", DRAWING_KEYS)
    assert organ.audio_file is not None and organ.audio_file.is_file()


def test_lane_rows_put_each_family_above_its_children_once(tmp_path):
    make_work(tmp_path, {**BAND, "piano": -70.0})
    rows = lane_rows(tmp_path, build_lanes(tmp_path))
    assert [(row.track, row.depth, row.is_family) for row in rows] == [
        ("vocals", 0, True), ("lead_vocals", 1, False), ("backing_vocals", 1, False), ("drums", 0, False),
        ("kick", 1, True), ("snare", 1, True), ("toms", 1, True), ("hi_hat", 1, True), ("ride", 1, True),
        ("crash", 1, True), ("bass", 0, False), ("guitar", 0, False), ("other", 0, False)]
    assert rows[0].audio_file == WorkPaths(tmp_path).stems_dir / "vocals.flac"


def test_a_curation_of_an_older_format_shows_the_tracks_of_stems_json_as_lanes(tmp_path):
    """A work curated by an older version keeps its multitrack (the lanes of stems.json, as the mixer shows them)
    until Reprocess writes curation.json again."""
    paths = make_work(tmp_path, {**BAND, "piano": -70.0})
    write_curation(paths, seconds=0.2, with_question=False)
    payload = json.loads(paths.curation_file.read_text(encoding="utf-8"))
    paths.curation_file.write_text(json.dumps({**payload, "version": 1}), encoding="utf-8")
    lanes = build_lanes(tmp_path)
    assert [lane.track for lane in lanes] == ["lead_vocals", "backing_vocals", "drums", "bass", "guitar", "other"]
    assert is_multitrack(lanes)
    assert [row.track for row in lane_rows(tmp_path, lanes)][:3] == ["vocals", "lead_vocals", "backing_vocals"]


def test_lane_rows_nest_the_curated_families(tmp_path):
    paths = make_work(tmp_path, {"bass": -16.0, "piano": -30.0, "other": -20.0})
    write_curation(paths, seconds=0.2, with_question=False)
    rows = lane_rows(tmp_path, build_lanes(tmp_path))
    assert [(row.track, row.families, row.is_family) for row in rows] == [
        ("bass", (), False), ("piano", (), False), ("other/woodwind", (), True),
        ("other/clarinet", ("other/woodwind",), False), ("other/saxophone", ("other/woodwind",), False),
        ("other/organ", (), False)]
    assert len({row.track for row in rows}) == len(rows)


def test_without_families_the_lane_rows_are_the_lanes(tmp_path):
    make_work(tmp_path, {"piano": -20.0, "bass": -18.0})
    rows = lane_rows(tmp_path, build_lanes(tmp_path))
    assert all(not row.is_family and row.depth == 0 for row in rows)
    assert [row.track for row in rows] == [lane.track for lane in build_lanes(tmp_path)]
    assert lane_rows(tmp_path / "plain", []) == []


def test_one_instrument_or_no_separation_is_not_multitrack(tmp_path):
    make_work(tmp_path / "solo", {"piano": -20.0, "bass": -80.0})
    assert [lane.track for lane in build_lanes(tmp_path / "solo")] == ["piano"]
    assert not is_multitrack(build_lanes(tmp_path / "solo"))
    WorkPaths(tmp_path / "plain").transcription_dir.mkdir(parents=True)
    assert build_lanes(tmp_path / "plain") == [] and not is_multitrack([])


def test_a_solo_instrument_with_a_faint_leak_is_not_multitrack(tmp_path):
    paths = make_work(tmp_path, {name: -80.0 for name in ("vocals", "drums", "piano", "other")}
                      | {"guitar": -20.3, "bass": -34.0})
    write_stem_curation(paths, {"guitar": -0.3, "bass": -14.0, "vocals": -60.0, "drums": -60.0, "piano": -60.0,
                                "other": -60.0}, discarded=("vocals", "drums", "piano", "other"))
    lanes = build_lanes(tmp_path)
    assert [(lane.track, lane.is_solo) for lane in lanes] == [("bass", False), ("guitar", True)]
    assert not is_multitrack(lanes)


def test_unknown_instruments_draw_as_a_roll():
    assert instrument_drawing("missing") == DRAWING_MELODIC
    assert instrument_drawing("piano") == DRAWING_KEYS and instrument_drawing("tenor") == DRAWING_VOICE


def test_the_chord_row_reads_each_half_measure_and_joins_repeats():
    starts = np.array([0.0, 0.0, 0.0, 2.0, 2.0, 2.0, 4.0])
    ends = np.array([2.0, 2.0, 2.0, 4.0, 4.0, 4.0, 6.0])
    pitches = np.array([60, 64, 67, 57, 60, 64, 60])
    moments = chord_moments([0.0, 2.0, 4.0], 6.0)
    assert moments == [0.0, 1.0, 2.0, 3.0, 4.0, 6.0]
    spans = read_chord_spans(starts, ends, pitches, moments, find_key("C major"))
    assert [(span.start, span.end, span.symbol) for span in spans] == [(0.0, 2.0, "C"), (2.0, 4.0, "Am")]


def test_the_work_chords_join_the_harmonic_lanes_and_estimate_the_key():
    piano = (np.array([0.0, 0.0, 2.0, 2.0]), np.array([2.0, 2.0, 4.0, 4.0]), np.array([64, 67, 60, 64]))
    bass = (np.array([0.0, 2.0]), np.array([2.0, 4.0]), np.array([48, 45]))
    spans, key = read_work_chords([piano, bass], [0.0, 2.0], 4.0)
    assert [(span.start, span.end, span.symbol) for span in spans] == [(0.0, 2.0, "C"), (2.0, 4.0, "Am")]
    assert key is not None and key.sharps == 0
    assert read_work_chords([], [0.0, 2.0], 4.0) == ([], None)


def test_without_measures_the_chord_row_reads_every_half_second():
    assert chord_moments([], 1.2) == [0.0, 0.5, 1.0, 1.2]


def test_peaks_are_computed_once_cached_and_invalidated_when_the_stem_changes(tmp_path):
    paths = make_work(tmp_path, {"bass": -16.0}, seconds=12.5)
    audio = paths.stems_dir / "bass.flac"
    peaks = load_track_peaks(paths, "bass", audio)
    assert len(peaks.peaks) == int(12.5 * PEAKS_PER_SECOND)
    assert peaks.peaks.max() == 1.0 and abs(peaks.peak_level - 0.5) < 0.01
    cached = peaks_file(paths, "bass")
    assert cached.name == "bass.npz" and cached.parent == paths.analysis_dir / "peaks"
    stamp = cached.stat().st_mtime_ns
    assert np.allclose(load_track_peaks(paths, "bass", audio).peaks, peaks.peaks, atol=1 / 255)
    assert cached.stat().st_mtime_ns == stamp
    write_tone(audio, 3.0, amplitude=0.25)
    os.utime(audio, ns=(stamp + 10**9, stamp + 10**9))
    assert len(load_track_peaks(paths, "bass", audio).peaks) == 3 * PEAKS_PER_SECOND
    assert abs(read_valid_peaks(cached, {}).peak_level - 0.25) < 0.01


def test_a_broken_peaks_file_is_recomputed(tmp_path):
    paths = make_work(tmp_path, {"guitar": -16.0})
    assert peaks_file(paths, "other/saxophone").name == "other-saxophone.npz"
    peaks_file(paths, "guitar").parent.mkdir(parents=True)
    peaks_file(paths, "guitar").write_bytes(b"broken")
    assert len(load_track_peaks(paths, "guitar", paths.stems_dir / "guitar.flac").peaks) == 40


def make_part(track="bass", has_notes=False) -> Part:
    return Part(track=track, suggested_instrument="bass-4-string", instrument="bass-4-string",
                notes_source=f"track-{track}", has_notes=has_notes, reason="", stage="transcribe-track")


def make_tracks_job(job_id, status, step_statuses, done=None) -> Job:
    job = Job(job_id, "transcribe-tracks", [], status=status, stage="transcribe-tracks")
    job.steps = [StepProgress(f"bass:{name}", 1.0, "track:bass", step_status)
                 for name, step_status in zip(("read-audio", "transcribe", "write-notes"), step_statuses, strict=True)]
    job.steps.append(StepProgress("guitar:transcribe", 1.0, "track:guitar", StepStatus.RUNNING))
    if done is not None:
        job.steps[1].done, job.steps[1].total = done, 100
    return job


def test_lane_states_follow_the_tracks_transcription_job():
    pending = (StepStatus.PENDING,) * 3
    assert read_lane_transcription(make_part(), None, None).state == LaneNotes.MISSING
    assert read_lane_transcription(make_part(has_notes=True), None, None).state == LaneNotes.HAS_NOTES
    queued = read_lane_transcription(make_part(), None, make_tracks_job(1, JobStatus.RUNNING, pending))
    assert queued.state == LaneNotes.QUEUED
    waiting = read_lane_transcription(make_part(), None, make_tracks_job(1, JobStatus.QUEUED, pending))
    assert waiting.state == LaneNotes.QUEUED
    running = read_lane_transcription(make_part(), None, make_tracks_job(1, JobStatus.RUNNING, (
        StepStatus.DONE, StepStatus.RUNNING, StepStatus.PENDING), done=50))
    assert running.state == LaneNotes.RUNNING and abs(running.fraction - 0.5) < 1e-9
    failed_job = make_tracks_job(1, JobStatus.RUNNING, (StepStatus.DONE, StepStatus.FAILED, StepStatus.PENDING))
    failed_job.steps[1].error = ErrorInfo("model-failed")
    failed = read_lane_transcription(make_part(), None, failed_job)
    assert failed.state == LaneNotes.FAILED and failed.error.code == "model-failed"
    other_part = read_lane_transcription(make_part("piano"), None, make_tracks_job(1, JobStatus.RUNNING, pending))
    assert other_part.state == LaneNotes.MISSING


def test_a_retry_of_the_part_wins_over_the_older_failed_import():
    failed = make_tracks_job(1, JobStatus.FAILED, (StepStatus.DONE, StepStatus.FAILED, StepStatus.PENDING))
    retry = Job(2, "transcribe-track", [], stage="transcribe-track", status=JobStatus.QUEUED)
    assert read_lane_transcription(make_part(), retry, failed).state == LaneNotes.QUEUED
    retry.status = JobStatus.DONE
    assert read_lane_transcription(make_part(has_notes=True), retry, failed).state == LaneNotes.HAS_NOTES
    retry.status = JobStatus.FAILED
    assert read_lane_transcription(make_part(), retry, failed).state == LaneNotes.FAILED


def test_a_melodic_range_is_the_instrument_range_clipped_to_the_notes_present(tmp_path):
    assert fitted_range((26, 63), np.array([40, 52, 47])) == (38, 54)
    assert fitted_range((26, 63), np.array([30, 30])) == (24, 36)
    assert fitted_range((40, 60), np.array([20, 21])) == (15, 27)
    assert fitted_range((26, 63), np.array([])) == (26, 63)


def test_a_range_never_spans_fewer_than_12_semitones_nor_leaves_the_scale():
    low, high = fitted_range((0, 127), np.array([60]))
    assert high - low == 12 and low < 60 < high
    assert fitted_range((0, 127), np.array([1])) == (0, 12)
    assert fitted_range((0, 127), np.array([127])) == (115, 127)


def test_the_guitar_is_a_roll_like_the_other_instruments(tmp_path):
    make_work(tmp_path, {"guitar": -20.0, "bass": -18.0})
    assert {lane.track: lane.drawing for lane in build_lanes(tmp_path)} == {"guitar": DRAWING_MELODIC,
                                                                            "bass": DRAWING_MELODIC}


def test_the_vocals_group_is_drawn_with_its_children_and_each_lane_has_its_row(tmp_path):
    make_work(tmp_path, {**BAND, "piano": -70.0})
    rows = {row.track: row for row in lane_rows(tmp_path, build_lanes(tmp_path))}
    assert rows["vocals"].drawing == DRAWING_GROUP and rows["vocals"].children == ("lead_vocals", "backing_vocals")
    assert rows["vocals"].is_group and rows["vocals"].is_family
    assert rows["lead_vocals"].drawing == DRAWING_VOICE and not rows["lead_vocals"].is_group
    assert rows["guitar"].lane is not None and rows["guitar"].lane.drawing == DRAWING_MELODIC
    assert rows["kick"].drawing == DRAWING_PERCUSSION and rows["kick"].lane is None


def test_the_time_view_zooms_around_the_mouse_and_follows_the_playhead():
    view = TimeView(duration=300.0)
    assert view.shown_seconds() == 300.0 and view.x_of(150.0, 1000) == 500.0
    view.zoom_at(10.0, 500.0, 1000)
    assert view.shown_seconds() == 30.0 and abs(view.time_at(500.0, 1000) - 150.0) < 1e-9
    view.zoom_at(100.0, 0.0, 1000)
    assert view.shown_seconds() == MIN_VIEW_SECONDS
    view.set_seconds(40.0)
    view.start = 0.0
    assert not view.follow(30.0)
    assert view.follow(37.0) and abs(view.start - (37.0 - 40.0 * 0.12)) < 1e-9
    view.follow(299.0)
    assert view.start == 260.0
    view.set_seconds(500.0)
    assert view.seconds == 0.0 and view.start == 0.0


def test_loop_ends_snap_to_a_close_measure():
    measures = np.array([0.0, 2.0, 4.0])
    assert snap_to_measure(2.1, measures) == 2.0
    assert snap_to_measure(2.5, measures) == 2.5
    assert snap_to_measure(1.0, np.zeros(0)) == 1.0


def test_a_broken_curve_or_lyrics_file_only_costs_that_lane_its_layer(tmp_path, caplog):
    from zapada.app.mixer.multitrack_section import load_lanes_notes
    from zapada.transcription.notes_io import write_notes_file

    paths = make_work(tmp_path, BAND)
    notes = [{"pitch": 60, "start": 0.0, "end": 0.5, "velocity": 80, "hand": None}]
    for track in ("lead_vocals", "backing_vocals", "bass"):
        write_notes_file(paths.notes_file(f"track-{track}"), f"track-{track}", notes, [])
    document = json.loads(paths.notes_file("track-lead_vocals").read_text(encoding="utf-8"))
    document["pitch_curve"] = {"times": "bad", "pitches": 3}
    paths.notes_file("track-lead_vocals").write_text(json.dumps(document), encoding="utf-8")
    paths.lyrics_file.parent.mkdir(parents=True, exist_ok=True)
    paths.lyrics_file.write_text("[1, 2]", encoding="utf-8")
    lanes = [lane for lane in build_lanes(tmp_path) if lane.track in ("lead_vocals", "backing_vocals", "bass")]
    with caplog.at_level("ERROR"):
        rows = [row for row in lane_rows(tmp_path, build_lanes(tmp_path)) if row.lane in lanes]
    loaded = load_lanes_notes(paths, rows, ())
    assert set(loaded) == {"lead_vocals", "backing_vocals", "bass"}
    assert loaded["lead_vocals"].notes is not None and loaded["lead_vocals"].pitch_curve is None
    assert loaded["backing_vocals"].notes is not None and loaded["bass"].notes is not None
    assert loaded["lead_vocals"].syllables == []
    assert "the lyrics" in caplog.text and "the pitch curve" in caplog.text
