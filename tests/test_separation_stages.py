"""Separation of a work: track manifest, state and requirements of the steps (several tracks, a solo instrument, a
work without separated tracks), choice of the notes source and the complete separation stage with a
fake separator (no models or GPU)."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from curated_work import write_stem_curation
from fake_interpreter import write_fake_interpreter
from work_factory import create_work

from zapada.errors import CodedError
from zapada.progress import parse_line
from zapada.runtime import engines
from zapada.separation import stem_curation, stems
from zapada.separation.percussion_tracks import read_percussion_tracks
from zapada.works import pipeline, step_versions
from zapada.works.media import MediaKind
from zapada.works.pipeline import StageStatus
from zapada.works.work import WorkPaths

TOOL_DIR = Path(__file__).resolve().parent.parent
FAKE_SEPARATOR = TOOL_DIR / "tests" / "fixtures" / "fake_separator.py"


def make_work(root: Path, document: dict | None = None) -> WorkPaths:
    paths = create_work(root, title="Work", **(document or {}))
    paths.audio_file.write_bytes(b"wav")
    return paths


def write_stems(paths: WorkPaths, piano_dbfs: float, kept: tuple[str, ...] = ()) -> None:
    """The 6 SW tracks (the piano at `piano_dbfs`, the others at -30, or silent if `kept` names only some) and their
    curation: a track goes to Discarded if it is more than 15 dB below the mix (at -20 dBFS)."""
    levels = {name: piano_dbfs if name == "piano" else -30.0 if not kept or name in kept else -90.0
              for name in stems.STEMS_FROM_MIX}
    manifest = stems.StemsManifest(44100, [stems.StemEntry(name, f"{name}.flac", "m", level)
                                           for name, level in levels.items()])
    stems.write_manifest(paths.stems_manifest_file, manifest)
    relative = {name: level + 20.0 for name, level in levels.items()}
    write_stem_curation(paths, relative, discarded=tuple(name for name, level in relative.items() if level < -15.0))
    os.utime(paths.curation_file, (paths.stems_manifest_file.stat().st_mtime + 1,) * 2)
    features = paths.stems_dir / stem_curation.FEATURES_FILE_NAME
    features.write_bytes(b"npz")
    os.utime(features, (paths.stems_manifest_file.stat().st_mtime + 1,) * 2)


# Track manifest.

def test_manifest_round_trips(tmp_path):
    manifest = stems.StemsManifest(
        44100, [stems.StemEntry("piano", "piano.flac", "model.ckpt", -28.0)], {"model.ckpt": "piano"},
        {"separate-mix": 51.2}, {"audio-separator": "0.47.1"}, 4107.0)
    path = tmp_path / "stems" / "stems.json"
    stems.write_manifest(path, manifest)
    assert stems.read_manifest(path) == manifest
    assert not path.with_suffix(".json.tmp").exists()


def test_the_split_sources_and_the_skipped_models_round_trip(tmp_path):
    manifest = stems.StemsManifest(44100, [stems.StemEntry("piano", "piano.flac", "m", -28.0)],
                                   skipped_models={"drumsep.ckpt": stem_curation.SKIP_DISCARDED_DRUMS},
                                   split_sources=["drums"])
    path = tmp_path / "stems.json"
    stems.write_manifest(path, manifest)
    assert stems.read_manifest(path) == manifest
    assert stems.read_manifest(path).is_split("drums") and not stems.read_manifest(path).is_split("vocals")
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["version"] == 1
    del payload["split"]
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert not stems.read_manifest(path).is_split("drums")


def test_an_unreadable_manifest_is_reported_with_its_code(tmp_path):
    path = tmp_path / "stems.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(CodedError) as error:
        stems.read_manifest(path)
    assert error.value.info.code == "stems-unreadable"
    assert stems.read_manifest_or_none(path) is None
    assert stems.read_manifest_or_none(tmp_path / "missing.json") is None


@pytest.mark.parametrize("level, is_audible", [(-28.0, True), (-49.0, True), (-51.0, False), (-120.0, False)])
def test_a_child_track_is_audible_above_the_silence_threshold(tmp_path, level, is_audible):
    manifest = stems.StemsManifest(44100, [stems.StemEntry("lead_vocals", "lead_vocals.flac", "m", level)])
    assert stems.is_child_stem_audible(manifest, "lead_vocals") is is_audible
    assert not stems.is_child_stem_audible(manifest, "backing_vocals")


# State and requirements of the steps.

def test_a_recording_is_separated_and_its_notes_wait_for_the_curation(tmp_path):
    paths = make_work(tmp_path)
    states = pipeline.derive_stage_states(paths)
    assert states["separate-stems"].status == StageStatus.MISSING
    assert states["transcribe-tracks"].status == StageStatus.MISSING
    assert pipeline.missing_requirements("transcribe-tracks", states, set()) == ["curate-stems"]


def test_a_work_with_old_notes_of_the_mix_and_no_separation_has_its_separation_pending(tmp_path):
    paths = make_work(tmp_path)
    paths.notes_file("audio").parent.mkdir(parents=True, exist_ok=True)
    paths.notes_file("audio").write_text("{}", encoding="utf-8")
    states = pipeline.derive_stage_states(paths)
    assert states["separate-stems"].status == StageStatus.MISSING
    assert states["transcribe-tracks"].status == StageStatus.MISSING
    assert pipeline.score_source(paths) == ""


def test_separation_is_not_applicable_to_midi_and_score_works(tmp_path):
    paths = make_work(tmp_path)
    for kind in (MediaKind.MIDI, MediaKind.SCORE):
        assert pipeline.derive_stage_states(paths, kind)["separate-stems"].reason == pipeline.REASON_NOT_AUDIO


def test_a_silent_piano_stem_is_not_transcribed(tmp_path):
    paths = make_work(tmp_path)
    write_stems(paths, -70.0)
    state = pipeline.derive_stage_state(paths, "transcribe-piano-stem")
    assert state.status == StageStatus.NOT_APPLICABLE and state.reason == pipeline.REASON_PIANO_DISCARDED
    assert pipeline.steps_after_separation(paths) == ["separate-vocals", "lyrics", "separate-drums",
                                                      "separate-others", "analyze-tracks", "transcribe-tracks",
                                                      "chords", "structure"]


def test_several_tracks_read_their_notes_from_the_tracks_as_they_are_separated(tmp_path):
    paths = make_work(tmp_path)
    write_stems(paths, -28.0)
    assert pipeline.steps_after_separation(paths) == ["separate-vocals", "lyrics", "separate-drums",
                                                      "separate-others", "analyze-tracks", "transcribe-tracks",
                                                      "chords", "structure"]
    # Every separation takes the GPU before the lyrics and the notes; the spectrograms run beside it on the CPU; the
    # chords and the sections come last; the score is made on demand.
    assert pipeline.SEPARATION_STEPS == ("separate-stems", "curate-stems", "separate-vocals", "lyrics",
                                         "separate-drums", "separate-others", "analyze-tracks", "transcribe-tracks",
                                         "chords", "structure")
    assert pipeline.derive_stage_state(paths, "separate-stems").status == StageStatus.DONE
    assert pipeline.derive_stage_state(paths, "curate-stems").status == StageStatus.DONE


def test_a_solo_piano_is_transcribed_from_the_mix_and_not_from_its_track(tmp_path):
    paths = make_work(tmp_path)
    write_stems(paths, -20.0, kept=("piano",))
    # transcribe-tracks reads the mix for it (the piano notes, `--audio mix`).
    assert pipeline.steps_after_separation(paths) == ["transcribe-tracks", "chords", "structure"]
    assert pipeline.stage_files(paths, "transcribe-tracks")[0] == [paths.notes_file("piano-stem")]


# Source of the notes.

def test_the_piano_notes_are_the_preferred_note_source(tmp_path):
    paths = make_work(tmp_path)
    for source in ("midi", "piano-stem"):
        paths.notes_file(source).parent.mkdir(parents=True, exist_ok=True)
        paths.notes_file(source).write_text("{}", encoding="utf-8")
    assert pipeline.score_source(paths) == "piano-stem"
    paths.notes_file("piano-stem").unlink()
    assert pipeline.score_source(paths) == "midi"


def test_the_score_needs_the_transcription_of_the_tracks(tmp_path):
    paths = make_work(tmp_path)
    assert pipeline.missing_requirements("score", pipeline.derive_stage_states(paths), set()) != []
    write_stems(paths, -28.0)
    paths.notes_file("piano-stem").parent.mkdir(parents=True, exist_ok=True)
    paths.notes_file("piano-stem").write_text("{}", encoding="utf-8")
    # The score of a band also waits for the notes of the other tracks.
    assert pipeline.missing_requirements("score", pipeline.derive_stage_states(paths), set()) == ["transcribe-tracks"]


# The complete separation stage, with a fake separator.

@pytest.fixture
def fake_environment(tmp_path):
    wrapper = write_fake_interpreter(tmp_path, FAKE_SEPARATOR)
    environment = {**os.environ, engines.ENGINE_INTERPRETER_VARIABLE: str(wrapper), "PYTHONPATH": str(TOOL_DIR / "src")}
    environment.pop("FAKE_SEPARATOR_FAIL", None)
    return environment


def run_stage(stage: str, paths: WorkPaths, environment: dict) -> subprocess.CompletedProcess:
    return subprocess.run(engines.cli_command(stage, str(paths.root)), env=environment,
                          capture_output=True, text=True, check=False)


def run_separation(paths: WorkPaths, environment: dict) -> subprocess.CompletedProcess:
    """separate-stems and, if it worked, curate-stems (which the next separations need); the result of the first."""
    result = run_stage("separate-stems", paths, environment)
    if result.returncode == 0:
        curated = run_stage("curate-stems", paths, environment)
        assert curated.returncode == 0, curated.stderr
    return result


def events_of(result: subprocess.CompletedProcess) -> list[dict]:
    return [event for event in (parse_line(line) for line in result.stdout.splitlines()) if event is not None]


def test_separate_others_writes_the_curation_and_reports_its_progress(tmp_path, fake_environment):
    paths = make_work(tmp_path / "work")
    assert run_separation(paths, fake_environment).returncode == 0
    result = run_stage("separate-others", paths, fake_environment)
    assert result.returncode == 0, result.stderr
    events = events_of(result)
    assert [step["id"] for step in events[0]["steps"]] == ["download-model", "check-memory", "separate-others",
                                                           "write-curation"]
    assert {step["group"] for step in events[0]["steps"]} == {"separate-others"}
    assert ("done", "write-curation") in [(event["event"], event.get("step")) for event in events]
    assert pipeline.derive_stage_state(paths, "separate-others").status == StageStatus.DONE


def test_separate_others_with_a_silent_other_stem_skips_every_step_and_is_not_applicable(tmp_path, fake_environment):
    paths = make_work(tmp_path / "work")
    assert run_separation(paths, {**fake_environment, "FAKE_SEPARATOR_OTHER_DBFS": "-80"}).returncode == 0
    result = run_stage("separate-others", paths, fake_environment)
    assert result.returncode == 0, result.stderr
    skipped = [event["step"] for event in events_of(result) if event["event"] == "skip"]
    assert skipped == ["download-model", "check-memory", "separate-others", "write-curation"]
    assert "heads" not in json.loads(paths.curation_file.read_text(encoding="utf-8"))
    state = pipeline.derive_stage_state(paths, "separate-others")
    assert state.status == StageStatus.NOT_APPLICABLE
    assert state.reason == pipeline.REASON_OTHER_DISCARDED


def test_the_separation_stage_writes_every_stem_and_the_manifest(tmp_path, fake_environment):
    paths = make_work(tmp_path / "work")
    result = run_separation(paths, fake_environment)
    assert result.returncode == 0, result.stderr
    manifest = stems.read_manifest(paths.stems_manifest_file)
    assert [stem.name for stem in manifest.stems] == list(stems.STEMS_FROM_MIX)
    assert all((paths.stems_dir / stem.file).is_file() for stem in manifest.stems)
    assert not manifest.is_split("vocals") and not manifest.is_split("drums")
    kinds = [(event["event"], event.get("step")) for event in events_of(result)]
    assert ("plan", None) in kinds and ("done", "write-stems") in kinds
    assert any(event["event"] == "progress" and event["unit"] == "blocks" for event in events_of(result))
    assert pipeline.derive_stage_state(paths, "separate-stems").status == StageStatus.DONE
    assert pipeline.derive_stage_state(paths, "transcribe-piano-stem").status == StageStatus.MISSING


def test_the_separation_stage_reports_a_memory_failure_with_its_code(tmp_path, fake_environment):
    paths = make_work(tmp_path / "work")
    result = run_separation(paths, {**fake_environment, "FAKE_SEPARATOR_FAIL": "separation-low-memory"})
    assert result.returncode != 0
    failure = next(event for event in events_of(result) if event["event"] == "fail")
    assert failure["error"]["code"] == "separation-low-memory"
    assert failure["error"]["params"]["needed_mb"] == 5000
    assert not paths.stems_manifest_file.exists()
    assert pipeline.derive_stage_state(paths, "separate-stems").status == StageStatus.MISSING


def test_a_silent_separated_piano_leaves_the_piano_transcription_not_applicable(tmp_path, fake_environment):
    paths = make_work(tmp_path / "work")
    result = run_separation(paths, {**fake_environment, "FAKE_SEPARATOR_PIANO_DBFS": "-75"})
    assert result.returncode == 0, result.stderr
    state = pipeline.derive_stage_state(paths, "transcribe-piano-stem")
    assert state.reason == pipeline.REASON_PIANO_DISCARDED
    assert pipeline.steps_after_separation(paths) == [
        "separate-vocals", "lyrics", "separate-drums", "separate-others", "analyze-tracks", "transcribe-tracks",
        "chords", "structure"]


def test_redoing_the_separation_backs_up_only_the_manifest(tmp_path, fake_environment):
    paths = make_work(tmp_path / "work")
    assert run_separation(paths, fake_environment).returncode == 0
    impact = pipeline.redo_impact(paths, "separate-stems")
    assert paths.stems_manifest_file in impact.backed_up
    assert paths.stems_dir / "piano.flac" in impact.replaced_without_backup


# The stages that separate the voice and the drums into their children, with the fake separator.

SPLIT_STAGES = ("separate-vocals", "separate-drums")


def separated_work(tmp_path, environment: dict, **levels: str) -> WorkPaths:
    paths = make_work(tmp_path / "work")
    result = run_separation(paths, {**environment, **levels})
    assert result.returncode == 0, result.stderr
    return paths


def split_all(paths: WorkPaths, environment: dict) -> None:
    for stage in SPLIT_STAGES:
        result = run_stage(stage, paths, environment)
        assert result.returncode == 0, result.stderr


def test_the_split_stages_come_after_the_separation_and_before_reading_notes():
    order = [stage.id for stage in pipeline.STAGES]
    for stage in SPLIT_STAGES:
        assert order.index("curate-stems") < order.index(stage) < order.index("transcribe-tracks")
        assert pipeline.STAGES_BY_ID[stage].requires == ("curate-stems",)
        assert pipeline.STAGES_BY_ID[stage].resource == pipeline.Resource.GPU
    assert order.index("separate-vocals") < order.index("lyrics") < order.index("separate-drums")
    assert pipeline.STAGES_BY_ID["lyrics"].requires == ("separate-vocals",)


@pytest.mark.parametrize("stage", SPLIT_STAGES)
def test_a_split_stage_needs_the_separation_first(tmp_path, stage):
    paths = make_work(tmp_path)
    states = pipeline.derive_stage_states(paths)
    assert states[stage].status == StageStatus.MISSING
    assert pipeline.missing_requirements(stage, states, set()) == ["curate-stems"]


def test_the_split_stages_apply_to_every_recording(tmp_path):
    states = pipeline.derive_stage_states(make_work(tmp_path))
    assert all(states[stage].status == StageStatus.MISSING for stage in SPLIT_STAGES)


def test_each_split_stage_adds_its_own_stems_to_the_same_manifest(tmp_path, fake_environment):
    paths = separated_work(tmp_path, fake_environment)
    result = run_stage("separate-vocals", paths, fake_environment)
    assert result.returncode == 0, result.stderr
    assert pipeline.derive_stage_state(paths, "separate-vocals").status == StageStatus.DONE
    assert pipeline.derive_stage_state(paths, "separate-drums").status == StageStatus.MISSING
    events = events_of(result)
    assert {step["group"] for step in events[0]["steps"]} == {"separate-vocals"}
    subject = next(event for event in events if event["event"] == "subject")
    assert subject["step"] == "separate-vocals" and subject["items"] == list(stems.STEMS_FROM_VOCALS)
    assert run_stage("separate-drums", paths, fake_environment).returncode == 0
    manifest = stems.read_manifest(paths.stems_manifest_file)
    assert {stem.name for stem in manifest.stems} == set(stems.ALL_STEMS)
    assert all((paths.stem_file(stem.name)).is_file() for stem in manifest.stems)
    assert manifest.skipped_models == {} and manifest.split_sources == ["vocals", "drums"]
    assert all(pipeline.derive_stage_state(paths, stage).status == StageStatus.DONE for stage in SPLIT_STAGES)


@pytest.mark.parametrize("stage, levels, skipped, missing_stems", [
    ("separate-vocals", {"FAKE_SEPARATOR_VOCALS_DBFS": "-80"},
     {stems.SPLIT_MODEL_FILES["vocals"]: stem_curation.SKIP_DISCARDED_VOCALS}, stems.STEMS_FROM_VOCALS),
    ("separate-drums", {"FAKE_SEPARATOR_DRUMS_DBFS": "-80"},
     {stems.SPLIT_MODEL_FILES["drums"]: stem_curation.SKIP_DISCARDED_DRUMS}, stems.STEMS_FROM_DRUMS),
    ("separate-drums", {"FAKE_SEPARATOR_DRUMS_KIND": "doubtful"},
     {stems.SPLIT_MODEL_FILES["drums"]: stem_curation.SKIP_DOUBTFUL_DRUMS}, stems.STEMS_FROM_DRUMS),
], ids=["no-voice", "no-drums", "doubtful-drums"])
def test_a_split_stage_with_a_silent_source_skips_its_model_and_is_done(tmp_path, fake_environment, stage, levels,
                                                                         skipped, missing_stems):
    paths = separated_work(tmp_path, fake_environment, **levels)
    result = run_stage(stage, paths, fake_environment)
    assert result.returncode == 0, result.stderr
    manifest = stems.read_manifest(paths.stems_manifest_file)
    assert manifest.skipped_models == skipped
    assert all(manifest.entry(name) is None and not paths.stem_file(name).exists() for name in missing_stems)
    assert ("skip", stage) in [(event["event"], event.get("step")) for event in events_of(result)]
    assert pipeline.derive_stage_state(paths, stage).status == StageStatus.DONE


def add_decision(paths: WorkPaths, decision: dict) -> None:
    payload = json.loads(paths.curation_file.read_text(encoding="utf-8"))
    payload["user_decisions"].append(decision)
    paths.curation_file.write_text(json.dumps(payload), encoding="utf-8")


@pytest.mark.parametrize("levels, decision", [
    ({"FAKE_SEPARATOR_DRUMS_DBFS": "-80"}, {"action": "recover", "key": "mix/drums"}),
    ({"FAKE_SEPARATOR_DRUMS_KIND": "doubtful"}, {"action": "answer", "key": "mix/drums", "choice": "Drum kit"}),
], ids=["recovered", "answered"])
def test_a_skipped_drum_split_is_missing_again_when_the_user_keeps_a_drum_kit(tmp_path, fake_environment, levels,
                                                                              decision):
    paths = separated_work(tmp_path, fake_environment, **levels)
    assert run_stage("separate-drums", paths, fake_environment).returncode == 0
    assert pipeline.derive_stage_state(paths, "separate-drums").status == StageStatus.DONE
    add_decision(paths, decision)
    assert pipeline.derive_stage_state(paths, "separate-drums").status == StageStatus.MISSING
    assert run_stage("separate-drums", paths, fake_environment).returncode == 0
    manifest = stems.read_manifest(paths.stems_manifest_file)
    assert manifest.skipped_models == {} and manifest.entry("kick") is not None
    assert pipeline.derive_stage_state(paths, "separate-drums").status == StageStatus.DONE


def test_a_doubtful_drum_track_waits_for_its_answer_and_percussion_is_split_then(tmp_path, fake_environment):
    paths = separated_work(tmp_path, fake_environment, FAKE_SEPARATOR_DRUMS_KIND="doubtful")
    state = pipeline.derive_stage_state(paths, "separate-drums")
    assert (state.status, state.reason) == (StageStatus.NOT_APPLICABLE, pipeline.REASON_DRUMS_DOUBTFUL)
    assert pipeline.held_after_separation(paths) == {"separate-drums": pipeline.REASON_DRUMS_DOUBTFUL}
    add_decision(paths, {"action": "answer", "key": "mix/drums", "choice": "Percussion"})
    assert pipeline.derive_stage_state(paths, "separate-drums").status == StageStatus.MISSING
    assert pipeline.held_after_separation(paths) == {}
    assert "separate-drums" in pipeline.steps_after_separation(paths)


def test_percussion_keeps_its_tracks_that_are_not_near_empty_each_named_by_its_sound(tmp_path, fake_environment):
    paths = separated_work(tmp_path, fake_environment, FAKE_SEPARATOR_DRUMS_KIND="latin")
    assert pipeline.held_after_separation(paths) == {}
    assert "separate-drums" in pipeline.steps_after_separation(paths)
    result = run_stage("separate-drums", paths, fake_environment)
    assert result.returncode == 0, result.stderr
    steps = [step["id"] for step in events_of(result)[0]["steps"]]
    assert steps == ["download-model", "check-memory", "separate-percussion", "name-percussion", "write-stems"]
    manifest = stems.read_manifest(paths.stems_manifest_file)
    # kick and crash are 30 and 40 dB under the drums: near empty, they are neither tracks nor files. The snare holds
    # 2 lanes; the ride, only the shakers the hi-hat names.
    assert read_percussion_tracks(paths.percussion_tracks_file) == {
        "toms": ("hand-drums",), "snare": ("claves-wood-block", "cowbell-agogo"), "hi_hat": ("shakers",), "ride": ()}
    assert {stem.name for stem in manifest.stems} >= {"toms", "snare", "hi_hat", "ride"}
    assert manifest.entry("kick") is None and not paths.stem_file("kick").exists()
    assert manifest.skipped_models == {}
    assert pipeline.derive_stage_state(paths, "separate-drums").status == StageStatus.DONE


def test_drums_split_as_a_kit_are_split_again_once_answered_as_percussion(tmp_path, fake_environment):
    paths = separated_work(tmp_path, fake_environment, FAKE_SEPARATOR_DRUMS_KIND="doubtful")
    add_decision(paths, {"action": "answer", "key": "mix/drums", "choice": "Drum kit"})
    assert run_stage("separate-drums", paths, fake_environment).returncode == 0
    manifest = stems.read_manifest(paths.stems_manifest_file)
    assert not paths.percussion_tracks_file.exists() and manifest.entry("kick") is not None
    add_decision(paths, {"action": "answer", "key": "mix/drums", "choice": "Percussion"})
    assert pipeline.derive_stage_state(paths, "separate-drums").status == StageStatus.MISSING
    assert run_stage("separate-drums", paths, fake_environment).returncode == 0
    manifest = stems.read_manifest(paths.stems_manifest_file)
    assert paths.percussion_tracks_file.is_file() and manifest.entry("kick") is None
    assert not paths.stem_file("kick").exists()
    assert pipeline.derive_stage_state(paths, "separate-drums").status == StageStatus.DONE


def test_drums_split_as_percussion_go_back_to_their_pieces_when_answered_as_a_kit(tmp_path, fake_environment):
    paths = separated_work(tmp_path, fake_environment, FAKE_SEPARATOR_DRUMS_KIND="doubtful")
    add_decision(paths, {"action": "answer", "key": "mix/drums", "choice": "Percussion"})
    assert run_stage("separate-drums", paths, fake_environment).returncode == 0
    add_decision(paths, {"action": "answer", "key": "mix/drums", "choice": "Drum kit"})
    assert pipeline.derive_stage_state(paths, "separate-drums").status == StageStatus.MISSING
    assert run_stage("separate-drums", paths, fake_environment).returncode == 0
    assert not paths.percussion_tracks_file.exists()
    assert pipeline.derive_stage_state(paths, "separate-drums").status == StageStatus.DONE


def test_a_percussion_split_of_an_older_format_is_outdated(tmp_path, fake_environment):
    paths = separated_work(tmp_path, fake_environment, FAKE_SEPARATOR_DRUMS_KIND="latin")
    assert run_stage("separate-drums", paths, fake_environment).returncode == 0
    payload = json.loads(paths.percussion_tracks_file.read_text(encoding="utf-8"))
    paths.percussion_tracks_file.write_text(json.dumps({**payload, "version": 0}), encoding="utf-8")
    state = pipeline.derive_stage_state(paths, "separate-drums")
    assert (state.status, state.outdated_reason) == (StageStatus.OUTDATED, pipeline.OUTDATED_FORMAT)


def made_by_0_3_6(paths: WorkPaths, environment: dict, is_percussion: bool) -> None:
    """Runs every separation of the work and records it as done by its current version, as 0.3.6 left it: it did not
    split percussion, but skipped its model with the reason "percussion" (no longer a reason) and kept the drums
    whole."""
    for stage in ("separate-vocals", "separate-drums"):
        assert run_stage(stage, paths, environment).returncode == 0
    if is_percussion:
        manifest = stems.read_manifest(paths.stems_manifest_file)
        manifest.stems = [stem for stem in manifest.stems if stem.name not in stems.STEMS_FROM_DRUMS]
        manifest.skipped_models[stems.SPLIT_MODEL_FILES["drums"]] = "percussion"
        stems.write_manifest(paths.stems_manifest_file, manifest)
        paths.percussion_tracks_file.unlink()
    assert run_stage("separate-others", paths, environment).returncode == 0
    for stage in pipeline.SEPARATION_STAGES:
        step_versions.record_step_run(paths.root, stage, 0.0)


@pytest.mark.parametrize("levels, is_percussion, outdated", [
    ({"FAKE_SEPARATOR_DRUMS_KIND": "drum-kit"}, False, []),
    ({"FAKE_SEPARATOR_DRUMS_DBFS": "-80"}, False, []),
    ({"FAKE_SEPARATOR_DRUMS_KIND": "latin"}, True, ["separate-drums"]),
], ids=["drum-kit", "no-drums", "percussion"])
def test_a_work_of_0_3_6_redoes_only_the_drums_split_and_only_if_it_holds_percussion(tmp_path, fake_environment,
                                                                                       levels, is_percussion, outdated):
    paths = separated_work(tmp_path, fake_environment, **levels)
    made_by_0_3_6(paths, fake_environment, is_percussion)
    reports = step_versions.report_steps(paths)
    assert [report.stage for report in step_versions.outdated_by_version(reports, set())] == outdated
    states = pipeline.derive_stage_states(paths)
    assert all(states[stage].status in (StageStatus.DONE, StageStatus.NOT_APPLICABLE)
               for stage in pipeline.SEPARATION_STAGES if stage not in outdated)
    if is_percussion:
        assert states["separate-drums"].outdated_reason == pipeline.OUTDATED_STEP_VERSION
        assert run_stage("separate-drums", paths, fake_environment).returncode == 0
        assert pipeline.derive_stage_state(paths, "separate-drums").status == StageStatus.DONE
        assert paths.percussion_tracks_file.is_file()


def test_a_drum_kit_is_split_and_holds_nothing(tmp_path, fake_environment):
    paths = separated_work(tmp_path, fake_environment, FAKE_SEPARATOR_DRUMS_KIND="programmed")
    assert "separate-drums" in pipeline.steps_after_separation(paths)
    assert pipeline.held_after_separation(paths) == {}


def test_discarded_drums_are_held_as_skipped_with_their_reason(tmp_path, fake_environment):
    paths = separated_work(tmp_path, fake_environment, FAKE_SEPARATOR_DRUMS_DBFS="-75")
    state = pipeline.derive_stage_state(paths, "separate-drums")
    assert (state.status, state.reason) == (StageStatus.NOT_APPLICABLE, pipeline.REASON_DRUMS_DISCARDED)
    assert pipeline.held_after_separation(paths) == {"separate-drums": pipeline.REASON_DRUMS_DISCARDED}


def test_the_split_stages_run_even_when_the_piano_is_silent(tmp_path, fake_environment):
    paths = separated_work(tmp_path, fake_environment, FAKE_SEPARATOR_PIANO_DBFS="-75")
    assert pipeline.steps_after_separation(paths) == [
        "separate-vocals", "lyrics", "separate-drums", "separate-others", "analyze-tracks", "transcribe-tracks",
        "chords", "structure"]
    split_all(paths, fake_environment)
    assert stems.read_manifest(paths.stems_manifest_file).entry("kick") is not None


def test_a_split_stage_reports_a_memory_failure_and_stays_pending(tmp_path, fake_environment):
    paths = separated_work(tmp_path, fake_environment)
    result = run_stage("separate-drums", paths, {**fake_environment, "FAKE_SEPARATOR_FAIL": "separation-low-memory"})
    assert result.returncode != 0
    assert pipeline.derive_stage_state(paths, "separate-drums").status == StageStatus.MISSING


@pytest.mark.parametrize("stage, child, other_child", [("separate-vocals", "lead_vocals", "kick"),
                                                       ("separate-drums", "kick", "lead_vocals")])
def test_redoing_a_split_replaces_only_its_own_stems(tmp_path, fake_environment, stage, child, other_child):
    paths = separated_work(tmp_path, fake_environment)
    split_all(paths, fake_environment)
    impact = pipeline.redo_impact(paths, stage)
    assert paths.stems_manifest_file in impact.backed_up
    assert paths.stem_file(child) in impact.replaced_without_backup
    assert paths.stem_file(other_child) not in impact.replaced_without_backup
    assert paths.stem_file("piano") not in impact.replaced_without_backup
    assert run_stage(stage, paths, fake_environment).returncode == 0
    assert stems.read_manifest(paths.stems_manifest_file).entry(other_child) is not None
