"""Changing the mode of a work already imported (IMP-08): which steps depend on the mode, what is queued, what is kept
and which corrections of the user a redone step leaves out of step."""
from __future__ import annotations

import json
import os
from pathlib import Path

from curated_work import write_stem_curation
from work_factory import create_work

from zapada.separation import stem_curation, stems
from zapada.works import pipeline
from zapada.works.modes import CHOSEN_BY_USER, MODE_BAND, MODE_ORCHESTRA, MODE_PIANO_SOLO, ModeChoice
from zapada.works.work import WorkPaths

NOTES = {"version": 1, "notes": [{"start": 0.0, "end": 0.5, "pitch": 60, "velocity": 64, "hand": None}],
         "pedal": []}


def separated_work(root: Path, mode: str) -> WorkPaths:
    """A recorded work in `mode` with its 6 SW tracks separated and curated (all kept, the vocals not split yet)."""
    paths = create_work(root, title="Obra", mode=ModeChoice(mode, CHOSEN_BY_USER).to_payload())
    paths.audio_file.write_bytes(b"wav")
    manifest = stems.StemsManifest(44100, [stems.StemEntry(name, f"{name}.flac", "m", -25.0)
                                           for name in stems.STEMS_FROM_MIX])
    stems.write_manifest(paths.stems_manifest_file, manifest)
    write_stem_curation(paths, {name: -5.0 for name in stems.STEMS_FROM_MIX})
    features = paths.stems_dir / stem_curation.FEATURES_FILE_NAME
    features.write_bytes(b"npz")
    later = paths.stems_manifest_file.stat().st_mtime + 1
    for path in (paths.curation_file, features):
        os.utime(path, (later, later))
    return paths


def write_notes(paths: WorkPaths, source: str) -> Path:
    path = paths.notes_file(source)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(NOTES), encoding="utf-8")
    return path


def test_the_mode_decides_the_notes_the_lyrics_and_the_score_but_never_the_separation():
    stages = pipeline.mode_dependent_stages(MODE_PIANO_SOLO, MODE_BAND)
    assert stages == {"transcribe-audio", "transcribe-tracks", "transcribe-piano-stem", "lyrics", "score"}
    assert stages.isdisjoint(pipeline.SEPARATION_STAGES)
    assert pipeline.mode_dependent_stages(MODE_PIANO_SOLO, MODE_ORCHESTRA) == set()
    assert set(pipeline.SEPARATION_STAGES) <= pipeline.mode_dependent_stages("", MODE_BAND)


def test_piano_solo_to_band_transcribes_the_tracks_and_the_lyrics_and_keeps_the_rest(tmp_path):
    paths = separated_work(tmp_path, MODE_PIANO_SOLO)
    write_notes(paths, "audio")
    plan = pipeline.plan_mode_change(paths, MODE_BAND)
    assert plan.steps == ("lyrics", "transcribe-tracks", "score")
    # The notes of the mix stay: band does not transcribe the mix, but they are still a source to compare with.
    assert plan.kept == ("transcribe-audio",)
    assert plan.replaced_edits == ()
    for stage in pipeline.SEPARATION_STAGES:
        assert stage not in plan.steps


def test_band_to_piano_solo_transcribes_the_mix_and_keeps_the_notes_of_the_tracks_on_disk(tmp_path):
    paths = separated_work(tmp_path, MODE_BAND)
    plan = pipeline.plan_mode_change(paths, MODE_PIANO_SOLO)
    assert plan.steps == ("transcribe-audio", "score")
    assert set(plan.dropped) == {"lyrics", "transcribe-tracks"}


def test_a_transcription_already_done_in_the_new_mode_is_kept(tmp_path):
    paths = separated_work(tmp_path, MODE_BAND)
    write_notes(paths, "audio")
    plan = pipeline.plan_mode_change(paths, MODE_PIANO_SOLO)
    assert "transcribe-audio" in plan.kept
    assert "transcribe-audio" not in plan.steps


def test_piano_solo_and_orchestra_share_everything(tmp_path):
    paths = separated_work(tmp_path, MODE_PIANO_SOLO)
    assert pipeline.plan_mode_change(paths, MODE_ORCHESTRA) == pipeline.ModeChangePlan(MODE_ORCHESTRA)


def test_the_same_mode_or_a_score_work_has_nothing_to_change(tmp_path):
    paths = separated_work(tmp_path, MODE_BAND)
    assert pipeline.plan_mode_change(paths, MODE_BAND).steps == ()
    assert pipeline.plan_mode_change(paths, MODE_PIANO_SOLO, pipeline.MediaKind.SCORE).steps == ()


def test_a_work_from_before_the_modes_also_separates(tmp_path):
    paths = create_work(tmp_path, title="Obra")
    paths.audio_file.write_bytes(b"wav")
    plan = pipeline.plan_mode_change(paths, MODE_BAND)
    assert plan.steps[:2] == ("separate-stems", "curate-stems")


def test_redoing_the_notes_of_a_source_leaves_its_hand_corrections_out_of_step(tmp_path):
    paths = separated_work(tmp_path, MODE_PIANO_SOLO)
    write_notes(paths, "audio")
    assert pipeline.replaced_edits(paths, "transcribe-audio") == []
    paths.hands_file("audio").write_text("{}", encoding="utf-8")
    assert pipeline.replaced_edits(paths, "transcribe-audio") == [paths.hands_file("audio")]


def test_redoing_lyrics_corrected_by_hand_replaces_them(tmp_path):
    paths = separated_work(tmp_path, MODE_BAND)
    paths.lyrics_file.parent.mkdir(parents=True, exist_ok=True)
    paths.lyrics_file.write_text(json.dumps({"version": 1, "is_edited": False, "verses": []}), encoding="utf-8")
    assert pipeline.replaced_edits(paths, "lyrics") == []
    paths.lyrics_file.write_text(json.dumps({"version": 1, "is_edited": True, "verses": []}), encoding="utf-8")
    assert pipeline.replaced_edits(paths, "lyrics") == [paths.lyrics_file]
