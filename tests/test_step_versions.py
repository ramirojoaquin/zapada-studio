"""Versions of the steps: the record each finished step leaves, the state "outdated" of an output made by an older
version or by none, and what the Work panel lists."""
import json
import os
import time
from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from test_pipeline_state import imported_work, write_file

from zapada import cli
from zapada.works import pipeline, step_versions
from zapada.works.media import MediaKind
from zapada.works.pipeline import StageStatus
from zapada.works.step_versions import OUTDATED_STEP_VERSION, STEP_VERSIONS


def write_record(paths, stage, version, engine="Engine"):
    write_file(paths.step_record_file(stage), json.dumps({"version": version, "engine": engine}), 3000)


def chords_work(root):
    paths = imported_work(root)
    write_file(paths.chords_file, "{}", 2000)
    return paths


def report_of(paths, stage):
    return next(report for report in step_versions.report_steps(paths) if report.stage == stage)


def test_every_versioned_step_is_a_pipeline_step_with_an_improvement_line():
    assert set(STEP_VERSIONS) <= set(pipeline.STAGES_BY_ID)
    assert next(stage for stage in pipeline.STAGES if stage.id in STEP_VERSIONS).id == "separate-stems"
    for stage, current in STEP_VERSIONS.items():
        assert current.version >= 1 and current.improvement.endswith("."), stage


def test_an_output_without_a_record_is_outdated_by_version(tmp_path):
    paths = chords_work(tmp_path)
    report = report_of(paths, "chords")
    assert report.status == StageStatus.OUTDATED
    assert report.outdated_reason == OUTDATED_STEP_VERSION
    assert report.is_outdated_by_version
    assert report.engine == ""


def test_a_record_of_the_current_version_leaves_the_step_done_with_its_engine(tmp_path):
    paths = chords_work(tmp_path)
    write_record(paths, "chords", STEP_VERSIONS["chords"].version, "Chordino")
    report = report_of(paths, "chords")
    assert report.status == StageStatus.DONE
    assert report.engine == "Chordino"
    assert report.produced_at is not None


def test_a_record_of_an_older_version_is_outdated(tmp_path, monkeypatch):
    paths = chords_work(tmp_path)
    write_record(paths, "chords", 1)
    monkeypatch.setitem(STEP_VERSIONS, "chords", step_versions.StepVersion(2, "Chordino", "Better chords."))
    report = report_of(paths, "chords")
    assert report.is_outdated_by_version
    assert report.improvement == "Better chords."
    assert report.engine == "Engine"  # the engine of the old run, not the current one


def test_an_unreadable_record_counts_as_no_record(tmp_path):
    paths = chords_work(tmp_path)
    write_file(paths.step_record_file("chords"), "not json", 3000)
    assert step_versions.read_step_record(paths, "chords") is None
    assert report_of(paths, "chords").is_outdated_by_version


def test_a_missing_step_has_no_version_to_check(tmp_path):
    report = report_of(imported_work(tmp_path), "chords")
    assert report.status == StageStatus.MISSING
    assert not report.is_outdated_by_version


def test_a_step_outdated_by_a_newer_input_keeps_its_own_reason(tmp_path):
    paths = chords_work(tmp_path)
    write_record(paths, "chords", STEP_VERSIONS["chords"].version)
    os.utime(paths.audio_file, (5000, 5000))
    report = report_of(paths, "chords")
    assert report.status == StageStatus.OUTDATED
    assert not report.is_outdated_by_version


def test_steps_that_do_not_apply_are_not_listed(tmp_path):
    paths = imported_work(tmp_path)
    listed = [report.stage for report in step_versions.report_steps(paths, MediaKind.VIDEO)]
    assert "chords" in listed and "beats" in listed
    assert "fetch" not in listed and "import-score" not in listed


def test_the_queued_steps_are_left_out_of_the_outdated_ones(tmp_path):
    paths = chords_work(tmp_path)
    reports = step_versions.report_steps(paths)
    assert [report.stage for report in step_versions.outdated_by_version(reports, set())] == ["chords"]
    assert step_versions.outdated_by_version(reports, {"chords"}) == []


def test_recording_a_run_writes_the_current_version_only_if_the_step_wrote_something(tmp_path):
    paths = chords_work(tmp_path)
    old = time.time() - 100
    os.utime(paths.chords_file, (old, old))
    assert not step_versions.record_step_run(paths.root, "chords", time.time())
    assert step_versions.read_step_record(paths, "chords") is None
    assert step_versions.record_step_run(paths.root, "chords", old)
    record = step_versions.read_step_record(paths, "chords")
    assert (record.version, record.engine) == (STEP_VERSIONS["chords"].version, STEP_VERSIONS["chords"].engine)
    assert report_of(paths, "chords").status == StageStatus.DONE


def test_a_step_that_is_not_versioned_leaves_no_record(tmp_path):
    paths = imported_work(tmp_path)
    assert not step_versions.record_step_run(paths.root, "fetch", 0)
    assert not paths.steps_dir.exists()


@pytest.mark.parametrize(("exit_code", "is_recorded"), [(0, True), (3, False)])
def test_the_command_line_records_a_step_that_finished_well(tmp_path, monkeypatch, exit_code, is_recorded):
    paths = imported_work(tmp_path)

    def fake_run(arguments):
        write_file(paths.chords_file, "{}")
        return exit_code

    monkeypatch.setitem(cli.COMMANDS, "chords", cli.Command("chords <work-folder>", "", fake_run))
    assert cli.run_command("chords", [str(paths.root)]) == exit_code
    assert paths.step_record_file("chords").is_file() == is_recorded


def test_the_track_spectrograms_are_a_versioned_step():
    assert STEP_VERSIONS["analyze-tracks"].improvement == "Draws the spectrogram of each separated track."


def test_an_on_demand_step_is_never_offered_for_reprocessing(tmp_path):
    paths = chords_work(tmp_path)
    states = pipeline.derive_stage_states(paths)
    done_without_record = replace(states["score"], status=StageStatus.DONE)
    score = step_versions.report_step(paths, done_without_record)
    assert score.is_on_demand and score.is_outdated_by_version
    chords = step_versions.report_step(paths, states["chords"])
    assert not chords.is_on_demand
    assert [report.stage for report in step_versions.outdated_by_version([score, chords], set())] == ["chords"]


def test_the_record_keeps_the_devices_its_run_reported(tmp_path):
    paths = chords_work(tmp_path)
    started = datetime.now() - timedelta(seconds=10)
    assert step_versions.record_step_run(paths.root, "chords", 0)
    assert step_versions.record_step_devices(paths.root, "chords", {"cpu", "gpu", "unknown"}, started)
    record = step_versions.read_step_record(paths, "chords")
    assert record.devices == ("cpu", "gpu")
    assert record.engine == STEP_VERSIONS["chords"].engine
    assert report_of(paths, "chords").devices == ("cpu", "gpu")


def test_a_run_that_did_not_write_the_record_leaves_its_devices_out(tmp_path):
    paths = chords_work(tmp_path)
    assert step_versions.record_step_run(paths.root, "chords", 0)
    later = datetime.now() + timedelta(minutes=5)
    assert not step_versions.record_step_devices(paths.root, "chords", {"gpu"}, later)
    assert not step_versions.record_step_devices(paths.root, "chords", set(), datetime.now())
    assert step_versions.read_step_record(paths, "chords").devices == ()


def test_a_record_without_devices_or_date_still_reads(tmp_path):
    paths = chords_work(tmp_path)
    write_record(paths, "chords", STEP_VERSIONS["chords"].version, "Chordino")
    record = step_versions.read_step_record(paths, "chords")
    assert (record.finished_at, record.devices) == (None, ())
    assert not step_versions.record_step_devices(paths.root, "chords", {"cpu"}, datetime.now())


def test_a_step_that_rewrote_only_some_parts_shows_the_date_of_its_last_run(tmp_path):
    paths = chords_work(tmp_path)
    old_output = time.time() - 86400
    os.utime(paths.chords_file, (old_output, old_output))
    assert report_of(paths, "chords").produced_at == datetime.fromtimestamp(old_output)
    finished = datetime.now().replace(microsecond=0)
    paths.step_record_file("chords").parent.mkdir(parents=True, exist_ok=True)
    paths.step_record_file("chords").write_text(json.dumps({
        "version": STEP_VERSIONS["chords"].version, "engine": "Chordino", "finished_at": finished.isoformat()}))
    assert report_of(paths, "chords").produced_at == finished
