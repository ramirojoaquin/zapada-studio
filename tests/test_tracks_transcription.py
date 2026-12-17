"""transcribe-tracks stage: which parts it reads, with which engine, the plan per part, skipping what is already done
and the rule that each part is transcribed as soon as the separation that gives its track is done."""
import io
import json
import os
import threading
from dataclasses import replace
from pathlib import Path

import pytest
from curated_work import write_curation, write_stem_curation
from test_stem_questions import piano_heard_as_bandoneon
from test_track_transcription import FakeEngine, make_work, raw

from zapada.errors import CodedError
from zapada.progress import PREFIX, ProgressReporter
from zapada.separation import recuration, stems
from zapada.transcription import tracks_transcription
from zapada.transcription.track_notes import engine_candidates, read_tracks_manifest
from zapada.transcription.track_transcription import transcribe_track, transcription_profile
from zapada.works import pipeline
from zapada.works.stages import Resource
from zapada.works.work import update_work_document

AUDIBLE = -20.0
BAND_TRACKS = {"piano": AUDIBLE, "bass": AUDIBLE, "lead_vocals": AUDIBLE, "backing_vocals": -70.0, "kick": AUDIBLE,
               "snare": AUDIBLE, "toms": AUDIBLE, "hi_hat": AUDIBLE, "ride": AUDIBLE, "crash": AUDIBLE,
               "other": AUDIBLE, "guitar": AUDIBLE}
NOTE_READING_STAGES = ("transcribe-tracks", "transcribe-piano-stem", "transcribe-track")


def finish_separation(paths, pending: tuple[str, ...] = ()) -> None:
    """Curates the SW tracks of the work (a parent with no track of its own or of its children goes to Discarded) and
    marks every separation after it as done except `pending`: the vocals and the drums as split, "other" as left on
    demand (its whole track is the final one)."""
    manifest = stems.read_manifest(paths.stems_manifest_file)
    names = {entry.name for entry in manifest.stems}
    parents = {stem for stem in stems.STEMS_FROM_MIX
               if stem in names or any(child in names for child in stems.STEM_CHILDREN.get(stem, ()))}
    levels = {stem: 0.0 if stem in parents else -90.0 for stem in stems.STEMS_FROM_MIX}
    levels.update({stem: manifest.entry(stem).rms_dbfs - AUDIBLE for stem in parents if manifest.entry(stem)})
    write_stem_curation(paths, levels, discarded=tuple(stem for stem, level in levels.items() if level < -15.0))
    split = [parent for parent in stems.STEM_CHILDREN if parent in parents
             and f"separate-{'vocals' if parent == stems.VOCALS_STEM else 'drums'}" not in pending]
    stems.write_manifest(paths.stems_manifest_file, replace(manifest, split_sources=split))
    if "separate-others" not in pending:
        update_work_document(paths, lambda document: document.update(is_others_separation_wanted=False))


def make_separated_work(root: Path, tracks: dict[str, float], pending: tuple[str, ...] = ()):
    paths = make_work(root, tracks)
    finish_separation(paths, pending)
    return paths


def events_of(stream: io.StringIO) -> list[dict]:
    return [json.loads(line.removeprefix(PREFIX)) for line in stream.getvalue().splitlines() if line.startswith(PREFIX)]


def transcribed_tracks(engine: FakeEngine) -> set[str]:
    """The tracks the fake engine transcribed (each track runs every candidate engine of its sheet)."""
    return {audio.stem for audio, _ in engine.calls}


@pytest.fixture
def fake_engines(monkeypatch):
    """Fake engines: the family notes one and the piano's Transkun runner (it writes its notes and its MIDI)."""
    engine = FakeEngine([raw(45, 0.0, 0.4)])
    monkeypatch.setattr(tracks_transcription, "transcribe_track",
                        lambda *arguments, note_engine=None, **options: transcribe_track(*arguments, note_engine=engine,
                                                                                    **options))
    piano_runs = []

    def run_fake_piano(work_root, is_solo, reporter):
        piano_runs.append((work_root, is_solo))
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


def test_the_notes_wait_only_for_the_curation_and_each_part_for_its_own_separation():
    """transcribe-tracks and the piano start once the curation says which tracks stayed; a single track asked by the
    person still waits for the whole separation (the queue cannot tell which separation gives it)."""
    for stage in ("transcribe-tracks", "transcribe-piano-stem"):
        assert pipeline.STAGES_BY_ID[stage].requires == ("curate-stems",)
    assert set(pipeline.SEPARATION_STAGES) <= pipeline.prerequisite_stages("transcribe-track")
    assert pipeline.FOLLOW_UP_TRIGGERS["transcribe-tracks"] == pipeline.PART_SEPARATION_STAGES
    assert pipeline.STAGES_BY_ID["score"].requires == ("transcribe-tracks",)


@pytest.mark.parametrize("track, separation", [
    ("bass", ""), ("guitar", ""), ("piano", ""), ("vocals", "separate-vocals"), ("lead_vocals", "separate-vocals"),
    ("backing_vocals", "separate-vocals"), ("drums", "separate-drums"), ("other", "separate-others"),
    ("other/strings", "separate-others")])
def test_each_part_waits_for_the_separation_that_gives_its_track(track, separation):
    part = tracks_transcription.Part(track=track, suggested_instrument="roll", instrument="roll", notes_source="",
                                     has_notes=False, reason="", stage="")
    assert tracks_transcription.part_separation_stage(part) == separation


def test_after_the_curation_only_the_parts_already_final_are_transcribed(tmp_path, fake_engines):
    engine, piano_runs = fake_engines
    tracks = {"piano": AUDIBLE, "bass": AUDIBLE, "vocals": AUDIBLE, "other": AUDIBLE}
    paths = make_separated_work(tmp_path / "work", tracks, pending=("separate-vocals", "separate-others"))
    assert pipeline.pending_separation_stages(paths) == {"separate-vocals", "separate-others"}
    assert [job.key for job in tracks_transcription.select_ready_jobs(paths)] == ["bass", "piano"]
    assert tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(io.StringIO())) == {}
    assert transcribed_tracks(engine) == {"bass"} and len(piano_runs) == 1
    # The vocals and "other" are still coming: the step is not done and a new run has parts to transcribe later.
    assert pipeline.derive_stage_state(paths, "transcribe-tracks").status == pipeline.StageStatus.MISSING
    assert not tracks_transcription.has_parts_to_transcribe(paths)

    finish_separation(paths, pending=("separate-others",))
    assert tracks_transcription.has_parts_to_transcribe(paths)
    assert tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(io.StringIO())) == {}
    # Only the vocals are new; the bass and the piano keep their notes.
    runs = len(engine.calls)
    assert transcribed_tracks(engine) == {"bass", "vocals"} and len(piano_runs) == 1
    assert pipeline.derive_stage_state(paths, "transcribe-tracks").status == pipeline.StageStatus.MISSING

    finish_separation(paths)
    assert pipeline.needs_follow_up(paths, "transcribe-tracks")
    assert tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(io.StringIO())) == {}
    assert transcribed_tracks(engine) == {"bass", "vocals", "other"} and len(piano_runs) == 1
    assert all(audio.stem == "other" for audio, _ in engine.calls[runs:])
    assert pipeline.derive_stage_state(paths, "transcribe-tracks").status == pipeline.StageStatus.DONE
    assert not pipeline.needs_follow_up(paths, "transcribe-tracks")


def test_a_part_whose_track_is_rewritten_is_outdated_alone(tmp_path, fake_engines):
    engine, _piano_runs = fake_engines
    paths = make_separated_work(tmp_path / "work", {"bass": AUDIBLE, "guitar": AUDIBLE})
    assert tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(io.StringIO())) == {}
    assert pipeline.derive_stage_state(paths, "transcribe-tracks").status == pipeline.StageStatus.DONE
    # A later separation rewriting stems.json or curation.json does not outdate the notes of the other parts.
    later = paths.notes_file("track-bass").stat().st_mtime + 10
    for path in (paths.stems_manifest_file, paths.curation_file):
        os.utime(path, (later, later))
    assert pipeline.derive_stage_state(paths, "transcribe-tracks").status == pipeline.StageStatus.DONE
    os.utime(paths.stems_dir / "guitar.flac", (later, later))
    state = pipeline.derive_stage_state(paths, "transcribe-tracks")
    assert state.status == pipeline.StageStatus.OUTDATED and state.newer_input == paths.stems_dir / "guitar.flac"
    # Without --redo a run transcribes only the outdated part.
    assert pipeline.stage_arguments("transcribe-tracks", paths, {}, is_redo=True) == ["transcribe-tracks",
                                                                                     str(paths.root)]
    calls = len(engine.calls)
    assert tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(io.StringIO())) == {}
    assert [audio.name for audio, _ in engine.calls[calls:]] == ["guitar.flac"]


def test_the_fold_of_other_does_not_transcribe_the_part_it_folds_into_again(tmp_path, fake_engines):
    """separate-others sums the heads it folds into the guitar in a track of its own (folded/guitar.flac) and leaves
    guitar.flac as it was, so the guitar keeps its notes and the follow-up run has nothing to do for it."""
    engine, _piano_runs = fake_engines
    paths = make_separated_work(tmp_path / "work", {"bass": AUDIBLE, "guitar": AUDIBLE})
    assert tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(io.StringIO())) == {}
    calls = len(engine.calls)
    later = paths.notes_file("track-guitar").stat().st_mtime + 10
    folded = paths.stems_dir / recuration.FOLDED_DIR_NAME / "guitar.flac"
    folded.parent.mkdir()
    folded.write_bytes((paths.stems_dir / "guitar.flac").read_bytes())
    for path in (folded, paths.stems_manifest_file, paths.curation_file):
        os.utime(path, (later, later))
    assert not tracks_transcription.has_parts_to_transcribe(paths)
    assert not pipeline.needs_follow_up(paths, "transcribe-tracks")
    assert tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(io.StringIO())) == {}
    assert len(engine.calls) == calls


def test_a_solo_work_waits_for_every_separation(tmp_path, fake_engines):
    """A piano 14 dB over a quiet "other" kept by the curation is a solo piano, but "other" split into units could
    change that: nothing is transcribed until it ends."""
    paths = make_separated_work(tmp_path / "work", {"piano": AUDIBLE, "other": AUDIBLE - 14},
                                pending=("separate-others",))
    [job] = tracks_transcription.select_jobs(paths.root)
    assert job.part.is_solo
    assert tracks_transcription.select_ready_jobs(paths) == []
    finish_separation(paths)
    assert [job.key for job in tracks_transcription.select_ready_jobs(paths)] == ["piano"]


def test_the_parts_follow_the_part_menu_with_the_engine_of_their_family(tmp_path):
    paths = make_separated_work(tmp_path / "work", BAND_TRACKS)
    jobs = tracks_transcription.select_jobs(paths.root)
    assert [(job.key, job.engine) for job in jobs] == [
        ("lead_vocals", "swift-f0"), ("drums", "drum-hits"), ("bass", "swift-f0"), ("guitar", "basic-pitch"),
        ("piano", "transkun"), ("other", "basic-pitch")]
    assert [job.is_gpu for job in jobs] == [False, False, False, False, True, False]


def test_the_piano_keeps_its_usual_notes_file_and_the_rest_their_track_files(tmp_path):
    paths = make_separated_work(tmp_path / "work", {"piano": AUDIBLE, "bass": AUDIBLE})
    assert tracks_transcription.expected_notes_files(paths) == [paths.notes_file("track-bass"),
                                                                paths.notes_file("piano-stem")]
    assert tracks_transcription.expected_midi_files(paths) == [paths.midi_file("track-bass"),
                                                               paths.midi_file("piano-stem")]


def answer_piano_as_bandoneon(paths) -> None:
    """The classifier heard a bandoneon in the piano track and the person answered so (feat/bandoneon-naming)."""
    payload = json.loads(paths.curation_file.read_text(encoding="utf-8"))
    payload["mix"]["naming"] = {"model": "fake", "tracks": piano_heard_as_bandoneon()}
    payload["user_decisions"].append({"key": "mix/piano", "action": "answer", "choice": "Bandoneon",
                                      "instrument": "bandoneon", "at": "x"})
    paths.curation_file.write_text(json.dumps(payload), encoding="utf-8")


def test_a_piano_track_answered_as_a_bandoneon_is_transcribed_with_the_bandoneons_engines(tmp_path, fake_engines):
    engine, piano_runs = fake_engines
    paths = make_separated_work(tmp_path / "work", {"piano": AUDIBLE, "bass": AUDIBLE})
    answer_piano_as_bandoneon(paths)
    bandoneon_engines = engine_candidates(transcription_profile("bandoneon"))
    jobs = {job.key: job for job in tracks_transcription.select_jobs(paths.root)}
    piano = jobs["piano"]
    assert piano.part.instrument == "bandoneon" and not piano.is_piano and not piano.is_gpu
    assert piano.engine == bandoneon_engines[0] != "transkun"
    assert paths.notes_file("track-piano") in tracks_transcription.expected_notes_files(paths)
    assert tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(io.StringIO())) == {}
    assert piano_runs == []
    asked = [request.engine for request in engine.requests if request.audio.name == "piano.flac"]
    assert asked == list(bandoneon_engines)
    entry = read_tracks_manifest(paths)["tracks"]["piano"]
    assert entry["instrument"] == "bandoneon" and entry["engine"] in bandoneon_engines


def test_curated_units_replace_the_other_track(tmp_path):
    paths = make_separated_work(tmp_path / "work", {"bass": AUDIBLE, "other": AUDIBLE})
    write_curation(paths, seconds=0.2, with_question=False)
    keys = [job.key for job in tracks_transcription.select_jobs(paths.root)]
    assert "other" not in keys and "bass" in keys
    assert any(key.startswith("other/") for key in keys)


def test_a_work_that_is_not_separated_has_nothing_to_transcribe_here(tmp_path):
    paths = make_work(tmp_path / "work", {})
    paths.stems_manifest_file.unlink()
    assert tracks_transcription.select_jobs(paths.root) == []


def test_the_plan_has_one_group_per_part_with_its_steps_prefixed(tmp_path):
    paths = make_separated_work(tmp_path / "work", {"piano": AUDIBLE, "kick": AUDIBLE, "snare": AUDIBLE,
                                                    "toms": AUDIBLE, "hi_hat": AUDIBLE, "ride": AUDIBLE,
                                                    "crash": AUDIBLE})
    plan = tracks_transcription.build_combined_plan(tracks_transcription.select_jobs(paths.root))
    groups = {step.group for step in plan}
    assert groups == {"track:drums", "track:piano"}
    assert [step.id for step in plan if step.group == "track:piano"] == [
        "piano:load-model", "piano:read-audio", "piano:transcribe", "piano:write-notes", "piano:write-midi"]
    assert "drums:detect-hits" in [step.id for step in plan]


def test_all_parts_are_transcribed_and_each_one_says_its_instrument_and_engine(tmp_path, fake_engines):
    engine, piano_runs = fake_engines
    paths = make_separated_work(tmp_path / "work", {"piano": AUDIBLE, "bass": AUDIBLE, "lead_vocals": AUDIBLE,
                                          "other": AUDIBLE})
    stream = io.StringIO()
    errors = tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(stream), cpu_parallel_parts=3)
    assert errors == {}
    assert piano_runs == [(paths.root, False)] and transcribed_tracks(engine) == {"bass", "lead_vocals", "other"}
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
    paths = make_separated_work(tmp_path / "work", {"piano": AUDIBLE, "bass": AUDIBLE})
    assert not tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(io.StringIO()))
    stream = io.StringIO()
    runs = len(engine.calls)
    assert tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(stream)) == {}
    assert len(engine.calls) == runs and transcribed_tracks(engine) == {"bass"} and len(piano_runs) == 1
    skips = [event for event in events_of(stream) if event["event"] == "skip"]
    assert {event["step"] for event in skips} >= {"bass:transcribe", "piano:transcribe"}
    # Up to date, not a skip that does not apply: the interface reads them as done.
    assert all(event["up_to_date"] for event in skips)
    tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(io.StringIO()), is_redo=True)
    assert len(engine.calls) == 2 * runs and len(piano_runs) == 2


def test_a_part_up_to_date_reports_the_seconds_of_its_earlier_run(tmp_path, fake_engines):
    paths = make_separated_work(tmp_path / "work", {"bass": AUDIBLE})
    tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(io.StringIO()))
    manifest = json.loads(paths.tracks_manifest_file.read_text())
    manifest["tracks"]["bass"]["seconds"] = 7.5
    paths.tracks_manifest_file.write_text(json.dumps(manifest))
    stream = io.StringIO()
    tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(stream))
    bass = [event for event in events_of(stream) if event["event"] == "skip" and event["step"].startswith("bass:")]
    assert bass and bass[0]["seconds"] == 7.5
    assert all("seconds" not in event for event in bass[1:])


def test_cpu_parts_run_at_the_same_time(tmp_path, monkeypatch):
    """The CPU parts run side by side: with 3 threads, all 3 reach the barrier together."""
    paths = make_separated_work(tmp_path / "work", {"bass": AUDIBLE, "lead_vocals": AUDIBLE, "other": AUDIBLE})
    barrier = threading.Barrier(3, timeout=10)

    def wait_for_the_others(work_root, track, instrument, reporter, note_engine, instrument_choice):
        barrier.wait()
        notes_file = tracks_transcription.track_notes_file(tracks_transcription.WorkPaths(work_root), track)
        notes_file.parent.mkdir(parents=True, exist_ok=True)
        notes_file.write_text("{}", encoding="utf-8")

    monkeypatch.setattr(tracks_transcription, "transcribe_track", wait_for_the_others)
    assert tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(io.StringIO()),
                                                  cpu_parallel_parts=3) == {}


def test_a_failing_part_does_not_stop_the_others_and_fails_the_stage(tmp_path, fake_engines, monkeypatch):
    _engine, _ = fake_engines
    paths = make_separated_work(tmp_path / "work", {"bass": AUDIBLE, "lead_vocals": AUDIBLE})
    working = tracks_transcription.transcribe_track

    def fail_the_bass(work_root, track, instrument, reporter, note_engine, instrument_choice):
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
    paths = make_separated_work(tmp_path / "work", {"piano": AUDIBLE, "bass": -70.0})
    [job] = tracks_transcription.select_jobs(paths.root)
    assert (job.key, job.engine, job.part.is_solo) == ("piano", "transkun", True)
    assert tracks_transcription.expected_notes_files(paths) == [paths.notes_file("piano-stem")]
    assert tracks_transcription.expected_midi_files(paths) == [paths.midi_file("piano-stem")]
    assert not tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(io.StringIO()))
    assert fake_engines[1] == [(paths.root, True)]


def test_the_piano_runner_asks_transkun_for_the_mix_only_for_a_solo_piano(tmp_path, monkeypatch):
    commands = []

    class FakeProcess:
        returncode = 0

        def __init__(self, command, **_options):
            commands.append(command)
            self.stdout = io.StringIO("")

        def __enter__(self):
            return self

        def __exit__(self, *_exception):
            return False

    monkeypatch.setattr(tracks_transcription.subprocess, "Popen", FakeProcess)
    reporter = ProgressReporter(io.StringIO())
    tracks_transcription.run_piano(tmp_path, True, reporter)
    tracks_transcription.run_piano(tmp_path, False, reporter)
    assert [command[-2:] for command in commands] == [["--audio", "mix"], ["--audio", "stem"]]


def test_a_solo_instrument_without_piano_is_the_only_job_with_the_engine_of_its_family(tmp_path):
    paths = make_separated_work(tmp_path / "work", {"lead_vocals": AUDIBLE, "backing_vocals": -70.0})
    [job] = tracks_transcription.select_jobs(paths.root)
    assert (job.key, job.engine, job.part.is_solo) == ("lead_vocals", "swift-f0", True)
    assert tracks_transcription.expected_notes_files(paths) == [paths.notes_file("track-lead_vocals")]


def test_a_run_with_only_cpu_parts_competes_for_the_cpu(tmp_path, fake_engines):
    """With the piano (Transkun) pending the step asks for the GPU; once only CPU parts are left (the vocals after
    separate-vocals) it runs as a CPU step. With nothing to do it keeps the stage's own resource."""
    tracks = {"piano": AUDIBLE, "bass": AUDIBLE, "vocals": AUDIBLE}
    paths = make_separated_work(tmp_path / "work", tracks, pending=("separate-vocals",))
    assert tracks_transcription.parts_resource(paths) == Resource.GPU
    assert tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(io.StringIO())) == {}
    assert tracks_transcription.parts_resource(paths) == Resource.GPU
    finish_separation(paths)
    assert [job.key for job in tracks_transcription.select_pending_jobs(paths)] == ["vocals"]
    assert tracks_transcription.parts_resource(paths) == Resource.CPU
    # A redo transcribes the piano again.
    assert tracks_transcription.parts_resource(paths, is_redo=True) == Resource.GPU


def test_unreadable_parts_keep_the_stage_resource(tmp_path):
    paths = make_separated_work(tmp_path / "work", {"bass": AUDIBLE})
    paths.curation_file.write_text("{", encoding="utf-8")
    assert tracks_transcription.parts_resource(paths) == Resource.GPU
