"""transcribe-tracks stage: which parts it reads, with which engine, the plan per part, skipping what is already done
and the rule
that no step that reads notes starts before all the separation finishes."""
import functools
import io
import json
import threading

import pytest
from curated_work import write_curation
from test_track_transcription import FakeEngine, make_work, raw

from zapada.errors import CodedError
from zapada.progress import PREFIX, ProgressReporter
from zapada.transcription import tracks_transcription
from zapada.transcription.track_transcription import transcribe_track
from zapada.works import pipeline

AUDIBLE = -20.0
BAND_TRACKS = {"piano": AUDIBLE, "bass": AUDIBLE, "lead_vocals": AUDIBLE, "backing_vocals": -70.0, "kick": AUDIBLE,
               "snare": AUDIBLE, "toms": AUDIBLE, "hi_hat": AUDIBLE, "ride": AUDIBLE, "crash": AUDIBLE,
               "other": AUDIBLE, "guitar": AUDIBLE}
NOTE_READING_STAGES = ("transcribe-tracks", "transcribe-piano-stem", "transcribe-track")


def events_of(stream: io.StringIO) -> list[dict]:
    return [json.loads(line.removeprefix(PREFIX)) for line in stream.getvalue().splitlines() if line.startswith(PREFIX)]


@pytest.fixture
def fake_engines(monkeypatch):
    """Fake engines: the family notes one and the piano's Transkun runner (it writes its notes and its MIDI)."""
    engine = FakeEngine([raw(45, 0.0, 0.4)])
    monkeypatch.setattr(tracks_transcription, "transcribe_track", functools.partial(transcribe_track,
                                                                                   note_engine=engine))
    piano_runs = []

    def run_fake_piano(work_root, stage, reporter):
        piano_runs.append(work_root)
        for step, _ in tracks_transcription.PIANO_STEPS:
            reporter.start(step)
            reporter.done(step)
        paths = tracks_transcription.WorkPaths(work_root)
        paths.notes_file("piano-stem").parent.mkdir(parents=True, exist_ok=True)
        paths.notes_file("piano-stem").write_text(json.dumps({"version": 1, "notes": [], "pedal": []}),
                                                  encoding="utf-8")
        paths.midi_file("piano-stem").write_bytes(b"MThd")

    monkeypatch.setattr(tracks_transcription, "run_piano", run_fake_piano)
    return engine, piano_runs


def test_every_note_reading_stage_waits_for_the_whole_separation():
    """The hard rule: reading notes (of all the tracks, of the piano or of a single one) only after separating
    everything,
    curation included. It is guaranteed by the stage graph, which is what the queue looks at to make a job wait."""
    order = [stage.id for stage in pipeline.STAGES]
    for stage in NOTE_READING_STAGES:
        assert set(pipeline.SEPARATION_STAGES) <= pipeline.prerequisite_stages(stage)
    last_separation = max(order.index(stage) for stage in pipeline.SEPARATION_STAGES)
    assert order.index("transcribe-tracks") > last_separation
    assert order.index("transcribe-piano-stem") > last_separation
    assert pipeline.STAGES_BY_ID["score"].requires_any == ("transcribe-audio", "transcribe-tracks")


def test_the_parts_follow_the_part_menu_with_the_engine_of_their_family(tmp_path):
    paths = make_work(tmp_path / "obra", BAND_TRACKS)
    jobs = tracks_transcription.select_jobs(paths.root)
    assert [(job.key, job.engine) for job in jobs] == [
        ("drums", "drum-hits"), ("lead_vocals", "swift-f0"), ("bass", "swift-f0"), ("guitar", "basic-pitch"),
        ("piano", "transkun"), ("other", "basic-pitch")]
    assert [job.is_gpu for job in jobs] == [False, False, False, False, True, False]


def test_the_piano_keeps_its_usual_notes_file_and_the_rest_their_track_files(tmp_path):
    paths = make_work(tmp_path / "obra", {"piano": AUDIBLE, "bass": AUDIBLE})
    assert tracks_transcription.expected_notes_files(paths) == [paths.notes_file("track-bass"),
                                                                paths.notes_file("piano-stem")]
    assert tracks_transcription.expected_midi_files(paths) == [paths.midi_file("track-bass"),
                                                               paths.midi_file("piano-stem")]


def test_curated_units_replace_the_other_track(tmp_path):
    paths = make_work(tmp_path / "obra", {"bass": AUDIBLE, "other": AUDIBLE})
    write_curation(paths, seconds=0.2, with_question=False)
    keys = [job.key for job in tracks_transcription.select_jobs(paths.root)]
    assert "other" not in keys and "bass" in keys
    assert any(key.startswith("other/") for key in keys)


def test_a_work_that_is_not_separated_has_nothing_to_transcribe_here(tmp_path):
    paths = make_work(tmp_path / "obra", {})
    paths.stems_manifest_file.unlink()
    assert tracks_transcription.select_jobs(paths.root) == []


def test_the_plan_has_one_group_per_part_with_its_steps_prefixed(tmp_path):
    paths = make_work(tmp_path / "obra", {"piano": AUDIBLE, "kick": AUDIBLE, "snare": AUDIBLE, "toms": AUDIBLE,
                                          "hi_hat": AUDIBLE, "ride": AUDIBLE, "crash": AUDIBLE})
    plan = tracks_transcription.build_combined_plan(tracks_transcription.select_jobs(paths.root))
    groups = {step.group for step in plan}
    assert groups == {"track:drums", "track:piano"}
    assert [step.id for step in plan if step.group == "track:piano"] == [
        "piano:load-model", "piano:read-audio", "piano:transcribe", "piano:write-notes", "piano:write-midi"]
    assert "drums:detect-hits" in [step.id for step in plan]


def test_all_parts_are_transcribed_and_each_one_says_its_instrument_and_engine(tmp_path, fake_engines):
    engine, piano_runs = fake_engines
    paths = make_work(tmp_path / "obra", {"piano": AUDIBLE, "bass": AUDIBLE, "lead_vocals": AUDIBLE,
                                          "other": AUDIBLE})
    stream = io.StringIO()
    errors = tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(stream), cpu_parallel_parts=3)
    assert errors == {}
    assert piano_runs == [paths.root] and len(engine.calls) == 3
    assert all(path.is_file() for path in tracks_transcription.expected_notes_files(paths))
    events = events_of(stream)
    assert events[0]["event"] == "plan"
    subjects = {event["step"]: (event["items"], event["engine"]) for event in events if event["event"] == "subject"}
    assert subjects["bass:check-track"] == (["bass-4-string"], "swift-f0")
    assert subjects["piano:load-model"] == (["piano"], "transkun")
    planned = {step["id"] for step in events[0]["steps"]}
    assert {event["step"] for event in events if "step" in event} <= planned
    assert pipeline.derive_stage_state(paths, "transcribe-tracks").status == pipeline.StageStatus.DONE


def test_parts_that_already_have_notes_are_skipped_unless_redone(tmp_path, fake_engines):
    engine, piano_runs = fake_engines
    paths = make_work(tmp_path / "obra", {"piano": AUDIBLE, "bass": AUDIBLE})
    assert tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(io.StringIO())) == {}
    stream = io.StringIO()
    assert tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(stream)) == {}
    assert len(engine.calls) == 1 and len(piano_runs) == 1
    assert {event["step"] for event in events_of(stream) if event["event"] == "skip"} >= {"bass:transcribe",
                                                                                         "piano:transcribe"}
    tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(io.StringIO()), is_redo=True)
    assert len(engine.calls) == 2 and len(piano_runs) == 2


def test_cpu_parts_run_at_the_same_time(tmp_path, monkeypatch):
    """The CPU parts run side by side: with 3 threads, all 3 reach the barrier together."""
    paths = make_work(tmp_path / "obra", {"bass": AUDIBLE, "lead_vocals": AUDIBLE, "other": AUDIBLE})
    barrier = threading.Barrier(3, timeout=10)

    def wait_for_the_others(work_root, track, instrument, reporter, instrument_choice):
        barrier.wait()
        notes_file = tracks_transcription.track_notes_file(tracks_transcription.WorkPaths(work_root), track)
        notes_file.parent.mkdir(parents=True, exist_ok=True)
        notes_file.write_text("{}", encoding="utf-8")

    monkeypatch.setattr(tracks_transcription, "transcribe_track", wait_for_the_others)
    assert tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(io.StringIO()),
                                                  cpu_parallel_parts=3) == {}


def test_a_failing_part_does_not_stop_the_others_and_fails_the_stage(tmp_path, fake_engines, monkeypatch):
    _engine, _ = fake_engines
    paths = make_work(tmp_path / "obra", {"bass": AUDIBLE, "lead_vocals": AUDIBLE})
    working = tracks_transcription.transcribe_track

    def fail_the_bass(work_root, track, instrument, reporter, instrument_choice):
        if track == "bass":
            raise CodedError("pitch-engine-failed", "engine down")
        return working(work_root, track, instrument, reporter)

    monkeypatch.setattr(tracks_transcription, "transcribe_track", fail_the_bass)
    stream = io.StringIO()
    errors = tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(stream))
    assert list(errors) == ["bass"]
    assert paths.notes_file("track-lead_vocals").is_file()
    assert tracks_transcription.main([str(paths.root)]) == 1


def test_a_solo_piano_is_the_only_job_and_reads_the_mix_with_transkun(tmp_path, fake_engines):
    paths = make_work(tmp_path / "obra", {"piano": AUDIBLE, "bass": -70.0})
    [job] = tracks_transcription.select_jobs(paths.root)
    assert (job.key, job.engine, job.piano_stage, job.piano_source) == ("piano", "transkun", "transcribe-audio",
                                                                        "audio")
    assert tracks_transcription.expected_notes_files(paths) == [paths.notes_file("audio")]
    assert tracks_transcription.expected_midi_files(paths) == [paths.midi_file("audio")]


def test_a_solo_instrument_without_piano_is_the_only_job_with_the_engine_of_its_family(tmp_path):
    paths = make_work(tmp_path / "obra", {"lead_vocals": AUDIBLE, "backing_vocals": -70.0})
    [job] = tracks_transcription.select_jobs(paths.root)
    assert (job.key, job.engine, job.part.is_solo) == ("lead_vocals", "swift-f0", True)
    assert tracks_transcription.expected_notes_files(paths) == [paths.notes_file("track-lead_vocals")]
