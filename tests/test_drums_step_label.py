"""The fine separation of the drums is named after what the drums are: a drum kit or percussion. The verdict comes
from the engine's plan while the step runs and from the work's curation before it, and what the step found is shown
only once it ends, never as the candidate pieces."""
from __future__ import annotations

import json

from curated_work import write_stem_curation

from zapada.app.tasks.jobs import Job, JobStatus, StepStatus, apply_event
from zapada.app.tasks.step_groups import job_drums_kind, job_groups
from zapada.app.tasks.step_labels import (
    DRUMS_STAGE,
    active_job_name,
    format_drums_found,
    group_label,
    stage_description,
    stage_label,
    stage_row_label,
    work_stage_label,
)
from zapada.audio.track_tree import named_percussion_tracks
from zapada.progress import PlannedStep, parse_line
from zapada.separation.percussion_tracks import (
    NAME_PERCUSSION_STEP,
    PERCUSSION_STEP,
    found_items,
    tracks_of_found_items,
)
from zapada.separation.stem_curation import DRUM_KIT, PERCUSSION, read_confirmed_drums_kind
from zapada.works.work import WorkPaths

KIT_PLAN = [PlannedStep("download-model", 2, DRUMS_STAGE), PlannedStep("separate-drums", 5, DRUMS_STAGE)]
PERCUSSION_PLAN = [PlannedStep("download-model", 2, DRUMS_STAGE), PlannedStep(PERCUSSION_STEP, 5, DRUMS_STAGE),
                   PlannedStep(NAME_PERCUSSION_STEP, 2, DRUMS_STAGE)]


def planned_job(tmp_path, steps) -> Job:
    job = Job(1, "Fine separation", ["separate"], tmp_path, DRUMS_STAGE)
    job.status = JobStatus.RUNNING
    line = "@@zapada-progress " + json.dumps(
        {"event": "plan", "steps": [{"id": step.id, "weight": step.weight, "group": step.group} for step in steps]})
    apply_event(job, parse_line(line), 0.0)
    return job


def test_the_title_and_the_description_follow_the_verdict():
    assert stage_label(DRUMS_STAGE, PERCUSSION) == "Fine separation: percussion"
    assert stage_label(DRUMS_STAGE, DRUM_KIT) == "Fine separation: drum kit"
    assert stage_label(DRUMS_STAGE) == "Fine separation: drums"
    assert stage_description(DRUMS_STAGE, PERCUSSION) == "Each percussion instrument in its own track"
    assert stage_description(DRUMS_STAGE, DRUM_KIT) == "Each piece of the kit in its own track"
    assert "kit" in stage_description(DRUMS_STAGE) and "percussion" in stage_description(DRUMS_STAGE)


def test_the_kind_changes_no_other_step():
    assert stage_label("separate-vocals", PERCUSSION) == stage_label("separate-vocals")
    assert stage_description("separate-vocals", PERCUSSION) == stage_description("separate-vocals")


def test_every_place_that_names_the_step_follows_the_verdict():
    assert active_job_name(DRUMS_STAGE, [], "", PERCUSSION) == "Fine separation of the percussion"
    assert active_job_name(DRUMS_STAGE, [], "", DRUM_KIT) == "Fine separation of the drum kit"
    assert group_label(DRUMS_STAGE, None, PERCUSSION) == "Fine separation: percussion"
    assert stage_row_label(DRUMS_STAGE, PERCUSSION) == "Fine separation: percussion"
    assert stage_row_label(DRUMS_STAGE, DRUM_KIT) == "Fine separation: drum kit"


def test_the_plan_of_the_run_gives_the_kind(tmp_path):
    percussion = planned_job(tmp_path, PERCUSSION_PLAN)
    kit = planned_job(tmp_path, KIT_PLAN)
    assert job_drums_kind(percussion) == PERCUSSION and job_drums_kind(kit) == DRUM_KIT
    assert job_groups(percussion)[0].label == "Fine separation: percussion"
    assert job_groups(kit)[0].label == "Fine separation: drum kit"


def test_a_run_that_skipped_the_split_says_neither(tmp_path):
    job = planned_job(tmp_path, KIT_PLAN)
    for step in job.steps:
        step.status = StepStatus.SKIPPED
    assert job_groups(job)[0].drums_kind == ""


def test_before_the_plan_the_curation_gives_the_kind(tmp_path):
    for kind, expected in (("percussion", PERCUSSION), ("drum-kit", DRUM_KIT), (None, "")):
        paths = WorkPaths(tmp_path / (kind or "none"))
        write_stem_curation(paths, {"drums": -10.0}, drums_kind=kind)
        assert read_confirmed_drums_kind(paths.curation_file) == expected
        assert work_stage_label(paths, DRUMS_STAGE) == stage_label(DRUMS_STAGE, expected)
    assert read_confirmed_drums_kind(tmp_path / "missing.json") == ""
    job = Job(2, "Fine separation", ["separate"], tmp_path / "percussion", DRUMS_STAGE)
    assert job_drums_kind(job) == PERCUSSION


def test_a_discarded_drums_track_has_no_kind(tmp_path):
    paths = WorkPaths(tmp_path)
    write_stem_curation(paths, {"drums": -10.0}, discarded=("drums",), drums_kind="percussion")
    assert read_confirmed_drums_kind(paths.curation_file) == ""


def test_the_found_percussion_is_named_as_the_mixer_names_it():
    items = found_items({"1": ("congas",), "2": ("claves", "cowbell"), "3": ()})
    assert items == ["congas", "claves+cowbell", "unidentified"]
    assert tracks_of_found_items(items) == {"1": ("congas",), "2": ("claves", "cowbell"), "3": ()}
    names = [track for track, _lanes, _name in named_percussion_tracks(tracks_of_found_items(items))]
    assert names == ["2", "1", "3"]
    text = format_drums_found({"items": items}, PERCUSSION)
    assert text.startswith("Found: ") and "Congas" in text and "Claves and Cowbell" in text


def test_the_found_kit_lists_the_pieces_in_the_order_of_the_kit():
    assert format_drums_found({"items": ["snare", "kick", "hi_hat"]}, DRUM_KIT) == "Found: Kick, Snare, Hi-hat"


def test_nothing_is_said_until_the_step_reports_and_percussion_without_tracks_says_so():
    assert format_drums_found({}, PERCUSSION) == "" and format_drums_found({}, DRUM_KIT) == ""
    assert format_drums_found({"items": []}, PERCUSSION) == "No percussion instruments found"
