"""Modos de obra y separación: regla de detección, manifiesto de pistas, estado y requisitos de los pasos, elección
de la fuente de notas y la etapa de separación completa con un separador de mentira (sin modelos ni GPU)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from curated_work import write_stem_curation
from work_factory import create_work

from zapada.errors import CodedError
from zapada.progress import ProgressReporter, parse_line
from zapada.runtime import engines
from zapada.separation import stem_curation, stems
from zapada.works import detect_mode, modes, pipeline
from zapada.works.media import MediaKind
from zapada.works.modes import (
    CHOSEN_BY_DETECTION,
    CHOSEN_BY_USER,
    MODE_BAND,
    MODE_ORCHESTRA,
    MODE_PIANO_SOLO,
    ModeChoice,
    decide_mode,
)
from zapada.works.pipeline import StageStatus
from zapada.works.work import WorkPaths

TOOL_DIR = Path(__file__).resolve().parent.parent
FAKE_SEPARATOR = TOOL_DIR / "tests" / "fixtures" / "fake_separator.py"
PIANO_ONLY_SHARES = {"piano": 0.8, "vocals": 0.05, "bass": 0.03, "drums": 0.02, "guitar": 0.0, "other": 0.1}


def make_work(root: Path, mode: ModeChoice | None = None) -> WorkPaths:
    paths = create_work(root, title="Obra", **({"mode": mode.to_payload()} if mode is not None else {}))
    paths.audio_file.write_bytes(b"wav")
    return paths


def write_stems(paths: WorkPaths, piano_dbfs: float) -> None:
    """Las 6 pistas de SW (el piano en `piano_dbfs`, las demás en -30) y su curación: el piano va a Descartadas si
    está más de 15 dB abajo de la mezcla (en -20 dBFS)."""
    levels = {name: piano_dbfs if name == "piano" else -30.0 for name in stems.STEMS_FROM_MIX}
    manifest = stems.StemsManifest(44100, [stems.StemEntry(name, f"{name}.flac", "m", level)
                                           for name, level in levels.items()])
    stems.write_manifest(paths.stems_manifest_file, manifest)
    relative = {name: level + 20.0 for name, level in levels.items()}
    write_stem_curation(paths, relative, discarded=("piano",) if relative["piano"] < -15.0 else ())
    os.utime(paths.curation_file, (paths.stems_manifest_file.stat().st_mtime + 1,) * 2)
    features = paths.stems_dir / stem_curation.FEATURES_FILE_NAME
    features.write_bytes(b"npz")
    os.utime(features, (paths.stems_manifest_file.stat().st_mtime + 1,) * 2)


# Regla de detección.

def test_piano_solo_needs_clap_and_the_stem_check():
    clap = {"piano": 0.9, "orchestra": 0.05, "many": 0.05}
    assert decide_mode(clap, PIANO_ONLY_SHARES).value == MODE_PIANO_SOLO


def test_a_piano_clap_without_the_stem_check_is_not_piano_solo():
    assert decide_mode({"piano": 0.9, "orchestra": 0.0, "many": 0.8}, None).value == MODE_BAND


def test_a_piano_clap_with_other_instruments_in_the_stems_is_not_piano_solo():
    shares = {"piano": 0.6, "vocals": 0.3, "bass": 0.05, "drums": 0.05, "guitar": 0.0}
    choice = decide_mode({"piano": 0.8, "orchestra": 0.0, "many": 0.9}, shares)
    assert choice.value == MODE_BAND


def test_a_low_piano_clap_is_never_piano_solo():
    assert decide_mode({"piano": 0.59, "orchestra": 0.0, "many": 0.9}, PIANO_ONLY_SHARES).value == MODE_BAND


def test_orchestra_wins_clearly_and_band_wins_clearly():
    assert decide_mode({"piano": 0.0, "orchestra": 0.8, "many": 0.1}, None).value == MODE_ORCHESTRA
    assert decide_mode({"piano": 0.0, "orchestra": 0.1, "many": 0.8}, None).value == MODE_BAND


def test_band_against_orchestra_within_the_margin_is_doubtful_and_falls_back_to_band():
    choice = decide_mode({"piano": 0.0, "orchestra": 0.5, "many": 0.4}, None)
    assert choice.value == MODE_BAND and choice.doubtful
    assert not decide_mode({"piano": 0.0, "orchestra": 0.9, "many": 0.4}, None).doubtful


def test_detected_modes_keep_their_scores_and_user_modes_do_not():
    detected = decide_mode({"piano": 0.0, "orchestra": 0.1, "many": 0.8}, None).to_payload()
    assert detected["chosen_by"] == CHOSEN_BY_DETECTION and detected["scores"]["clap"]["many"] == 0.8
    assert ModeChoice(MODE_BAND, CHOSEN_BY_USER).to_payload() == {"value": MODE_BAND, "chosen_by": CHOSEN_BY_USER}


def test_stem_shares_add_up_and_tolerate_silence():
    shares = modes.stem_shares({"piano": 3.0, "vocals": 1.0})
    assert shares == {"piano": 0.75, "vocals": 0.25}
    assert modes.stem_shares({"piano": 0.0}) == {"piano": 0.0}


def test_a_document_without_a_valid_mode_has_none():
    assert modes.read_mode({}) is None
    assert modes.mode_value({"mode": {"value": "jazz"}}) == ""
    assert modes.mode_value({"mode": {"value": MODE_BAND, "chosen_by": CHOSEN_BY_USER}}) == MODE_BAND


# Detección con un motor de mentira.

def fake_engine(clap: dict, energy: dict | None):
    calls: list[str] = []

    def run(invocation: engines.Invocation) -> None:
        command = invocation.command
        step = "clap" if Path(command[1]).name == "clap_scores.py" else command[2]
        calls.append(step)
        if step == "clap":
            Path(command[-1]).write_text(json.dumps({"scores": clap}), encoding="utf-8")
        else:
            Path(command[-1]).write_text(json.dumps({"energy": energy}), encoding="utf-8")

    run.calls = calls
    return run


@pytest.fixture
def silent_audio(tmp_path):
    import numpy
    import soundfile

    paths = make_work(tmp_path / "work")
    soundfile.write(str(paths.audio_file), numpy.zeros(48000), 48000)
    return paths


def test_detection_checks_the_stems_only_when_clap_sees_a_piano(silent_audio):
    engine = fake_engine({"piano": 0.9, "orchestra": 0.0, "many": 0.1},
                         {"piano": 9.0, "vocals": 0.5, "bass": 0.2, "drums": 0.1, "guitar": 0.0, "other": 0.2})
    choice = detect_mode.detect_mode(silent_audio, ProgressReporter(), engine)
    assert engine.calls == ["clap", "excerpt"]
    assert choice.value == MODE_PIANO_SOLO
    assert modes.mode_value(pipeline.read_work_document(silent_audio)) == MODE_PIANO_SOLO


def test_detection_skips_the_excerpt_for_a_band(silent_audio):
    engine = fake_engine({"piano": 0.0, "orchestra": 0.1, "many": 0.9}, None)
    choice = detect_mode.detect_mode(silent_audio, ProgressReporter(), engine)
    assert engine.calls == ["clap"]
    assert choice.value == MODE_BAND
    assert pipeline.read_work_document(silent_audio)["mode"]["chosen_by"] == CHOSEN_BY_DETECTION


def test_a_failing_engine_stops_the_detection_with_its_code(silent_audio):
    def failing(command: list[str]) -> None:
        raise CodedError("separation-low-memory", "poca", free_mb=1, needed_mb=2)

    with pytest.raises(CodedError) as error:
        detect_mode.detect_mode(silent_audio, ProgressReporter(), failing)
    assert error.value.info.code == "separation-low-memory"
    assert "mode" not in pipeline.read_work_document(silent_audio)


# Manifiesto de pistas.

def test_manifest_round_trips(tmp_path):
    manifest = stems.StemsManifest(
        44100, [stems.StemEntry("piano", "piano.flac", "model.ckpt", -28.0)], {"model.ckpt": "piano"},
        {"separate-mix": 51.2}, {"audio-separator": "0.47.1"}, 4107.0)
    path = tmp_path / "stems" / "stems.json"
    stems.write_manifest(path, manifest)
    assert stems.read_manifest(path) == manifest
    assert not path.with_suffix(".json.tmp").exists()


def test_the_refine_marker_the_split_sources_and_the_skipped_models_round_trip(tmp_path):
    manifest = stems.StemsManifest(44100, [stems.StemEntry("piano", "piano.flac", "m", -28.0)], is_refined_marked=True,
                                   skipped_models={"drumsep.ckpt": stem_curation.SKIP_DISCARDED_DRUMS},
                                   split_sources=["drums"])
    path = tmp_path / "stems.json"
    stems.write_manifest(path, manifest)
    assert stems.read_manifest(path) == manifest
    assert stems.read_manifest(path).is_split("vocals")
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["version"] == 1 and payload["refined"] is True
    del payload["refined"], payload["skipped_models"]
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert stems.read_manifest(path).is_split("drums") and not stems.read_manifest(path).is_split("vocals")
    del payload["split"]
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert not stems.read_manifest(path).is_split("drums")


def test_an_unreadable_manifest_is_reported_with_its_code(tmp_path):
    path = tmp_path / "stems.json"
    path.write_text("{no es json", encoding="utf-8")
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


# Estado y requisitos de los pasos.

def test_a_band_work_uses_the_separated_piano_and_not_the_mix(tmp_path):
    paths = make_work(tmp_path, ModeChoice(MODE_BAND, CHOSEN_BY_USER))
    states = pipeline.derive_stage_states(paths)
    assert states["transcribe-audio"].status == StageStatus.NOT_APPLICABLE
    assert states["transcribe-audio"].reason == pipeline.REASON_BAND_USES_STEM
    assert states["separate-stems"].status == StageStatus.MISSING
    assert states["transcribe-piano-stem"].status == StageStatus.MISSING
    assert pipeline.missing_requirements("transcribe-piano-stem", pipeline.derive_stage_states(paths), set()) == [
        "separate-stems", "curate-stems", "separate-vocals", "separate-drums", "separate-others"]


@pytest.mark.parametrize("mode", [MODE_PIANO_SOLO, MODE_ORCHESTRA])
def test_piano_solo_and_orchestra_separate_but_transcribe_the_mix(tmp_path, mode):
    states = pipeline.derive_stage_states(make_work(tmp_path, ModeChoice(mode, CHOSEN_BY_USER)))
    for stage in pipeline.SEPARATION_STAGES:
        assert states[stage].status == StageStatus.MISSING, stage
    for stage in ("transcribe-piano-stem", "transcribe-tracks"):
        assert states[stage].status == StageStatus.NOT_APPLICABLE
        assert states[stage].reason == pipeline.REASON_MODE_USES_MIX
    assert states["transcribe-audio"].status == StageStatus.MISSING


def test_a_work_without_a_mode_waits_for_the_user_to_ask_for_the_separation(tmp_path):
    states = pipeline.derive_stage_states(make_work(tmp_path))
    assert states["separate-stems"].reason == pipeline.REASON_NO_MODE
    assert states["transcribe-audio"].status == StageStatus.MISSING


def test_separation_is_not_applicable_to_midi_and_score_works(tmp_path):
    paths = make_work(tmp_path)
    for kind in (MediaKind.MIDI, MediaKind.SCORE):
        assert pipeline.derive_stage_states(paths, kind)["separate-stems"].reason == pipeline.REASON_NOT_AUDIO


def test_a_silent_piano_stem_is_not_transcribed(tmp_path):
    paths = make_work(tmp_path, ModeChoice(MODE_BAND, CHOSEN_BY_USER))
    write_stems(paths, -70.0)
    state = pipeline.derive_stage_state(paths, "transcribe-piano-stem")
    assert state.status == StageStatus.NOT_APPLICABLE and state.reason == pipeline.REASON_PIANO_DISCARDED
    assert pipeline.steps_after_separation(paths) == ["separate-vocals", "lyrics", "separate-drums", "separate-others",
                                                      "transcribe-tracks"]


def test_an_audible_piano_stem_is_read_with_every_track_after_all_the_separation_and_the_score_is_last(tmp_path):
    paths = make_work(tmp_path, ModeChoice(MODE_BAND, CHOSEN_BY_USER))
    write_stems(paths, -28.0)
    assert pipeline.steps_after_separation(paths) == ["separate-vocals", "lyrics", "separate-drums", "separate-others",
                                                      "transcribe-tracks", "score"]
    assert pipeline.SEPARATION_STEPS == ("separate-stems", "curate-stems", "separate-vocals", "lyrics",
                                         "separate-drums", "separate-others", "transcribe-tracks", "score")
    assert pipeline.derive_stage_state(paths, "separate-stems").status == StageStatus.DONE
    assert pipeline.derive_stage_state(paths, "curate-stems").status == StageStatus.DONE


def test_the_import_steps_follow_the_mode_and_every_mode_separates():
    separation = ["separate-stems", "curate-stems"]
    assert pipeline.import_steps(MediaKind.VIDEO, "detect") == ["detect-mode", "analyze"]
    assert pipeline.import_steps(MediaKind.VIDEO, MODE_BAND) == [*separation, "analyze"]
    for mode in (MODE_PIANO_SOLO, MODE_ORCHESTRA):
        assert pipeline.import_steps(MediaKind.VIDEO, mode) == [*pipeline.pipeline_steps(MediaKind.VIDEO), *separation]
        assert pipeline.steps_after_detection(mode) == ["transcribe-audio", "score", *separation]
    assert pipeline.import_steps(MediaKind.MIDI, "detect") == pipeline.pipeline_steps(MediaKind.MIDI)
    assert pipeline.steps_after_detection(MODE_BAND) == separation
    assert pipeline.steps_after_detection("") == ["transcribe-audio", "score"]


# Fuente de las notas.

def test_the_separated_piano_is_the_preferred_note_source(tmp_path):
    paths = make_work(tmp_path)
    for source in ("audio", "piano-stem"):
        paths.notes_file(source).parent.mkdir(parents=True, exist_ok=True)
        paths.notes_file(source).write_text("{}", encoding="utf-8")
    assert pipeline.score_source(paths) == "piano-stem"
    paths.notes_file("piano-stem").unlink()
    assert pipeline.score_source(paths) == "audio"


def test_the_score_needs_one_of_the_two_transcriptions(tmp_path):
    paths = make_work(tmp_path, ModeChoice(MODE_BAND, CHOSEN_BY_USER))
    assert pipeline.missing_requirements("score", pipeline.derive_stage_states(paths), set()) != []
    write_stems(paths, -28.0)
    paths.notes_file("piano-stem").parent.mkdir(parents=True, exist_ok=True)
    paths.notes_file("piano-stem").write_text("{}", encoding="utf-8")
    # The score of a band also waits for the notes of the other tracks.
    assert pipeline.missing_requirements("score", pipeline.derive_stage_states(paths), set()) == ["transcribe-tracks"]


# La etapa de separación completa, con un separador de mentira.

@pytest.fixture
def fake_environment(tmp_path):
    wrapper = tmp_path / "fake-python"
    wrapper.write_text(f"#!/usr/bin/env bash\nshift\nexec {sys.executable} {FAKE_SEPARATOR} \"$@\"\n",
                       encoding="utf-8")
    wrapper.chmod(0o755)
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
    paths = make_work(tmp_path / "work", ModeChoice(MODE_BAND, CHOSEN_BY_USER))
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
    paths = make_work(tmp_path / "work", ModeChoice(MODE_BAND, CHOSEN_BY_USER))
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
    paths = make_work(tmp_path / "work", ModeChoice(MODE_BAND, CHOSEN_BY_USER))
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
    paths = make_work(tmp_path / "work", ModeChoice(MODE_BAND, CHOSEN_BY_USER))
    result = run_separation(paths, {**fake_environment, "FAKE_SEPARATOR_FAIL": "separation-low-memory"})
    assert result.returncode != 0
    failure = next(event for event in events_of(result) if event["event"] == "fail")
    assert failure["error"]["code"] == "separation-low-memory"
    assert failure["error"]["params"]["needed_mb"] == 5000
    assert not paths.stems_manifest_file.exists()
    assert pipeline.derive_stage_state(paths, "separate-stems").status == StageStatus.MISSING


def test_a_silent_separated_piano_leaves_the_piano_transcription_not_applicable(tmp_path, fake_environment):
    paths = make_work(tmp_path / "work", ModeChoice(MODE_BAND, CHOSEN_BY_USER))
    result = run_separation(paths, {**fake_environment, "FAKE_SEPARATOR_PIANO_DBFS": "-75"})
    assert result.returncode == 0, result.stderr
    state = pipeline.derive_stage_state(paths, "transcribe-piano-stem")
    assert state.reason == pipeline.REASON_PIANO_DISCARDED
    assert pipeline.steps_after_separation(paths) == [
        "separate-vocals", "lyrics", "separate-drums", "separate-others", "transcribe-tracks"]


def test_redoing_the_separation_backs_up_only_the_manifest(tmp_path, fake_environment):
    paths = make_work(tmp_path / "work", ModeChoice(MODE_BAND, CHOSEN_BY_USER))
    assert run_separation(paths, fake_environment).returncode == 0
    impact = pipeline.redo_impact(paths, "separate-stems")
    assert paths.stems_manifest_file in impact.backed_up
    assert paths.stems_dir / "piano.flac" in impact.replaced_without_backup


# Las etapas que separan la voz y la batería en sus hijas, con el separador de mentira.

SPLIT_STAGES = ("separate-vocals", "separate-drums")


def separated_work(tmp_path, environment: dict, **levels: str) -> WorkPaths:
    paths = make_work(tmp_path / "work", ModeChoice(MODE_BAND, CHOSEN_BY_USER))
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
    paths = make_work(tmp_path, ModeChoice(MODE_BAND, CHOSEN_BY_USER))
    states = pipeline.derive_stage_states(paths)
    assert states[stage].status == StageStatus.MISSING
    assert pipeline.missing_requirements(stage, states, set()) == ["curate-stems"]


@pytest.mark.parametrize("mode", [MODE_PIANO_SOLO, MODE_ORCHESTRA])
def test_the_split_stages_apply_in_every_mode(tmp_path, mode):
    states = pipeline.derive_stage_states(make_work(tmp_path, ModeChoice(mode, CHOSEN_BY_USER)))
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
    ("separate-drums", {"FAKE_SEPARATOR_DRUMS_KIND": "percussion"},
     {stems.SPLIT_MODEL_FILES["drums"]: stem_curation.SKIP_PERCUSSION}, stems.STEMS_FROM_DRUMS),
    ("separate-drums", {"FAKE_SEPARATOR_DRUMS_KIND": "doubtful"},
     {stems.SPLIT_MODEL_FILES["drums"]: stem_curation.SKIP_DOUBTFUL_DRUMS}, stems.STEMS_FROM_DRUMS),
], ids=["sin-voz", "sin-bateria", "percusion", "bateria-dudosa"])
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
    ({"FAKE_SEPARATOR_DRUMS_KIND": "doubtful"}, {"action": "answer", "key": "mix/drums", "choice": "Batería"}),
], ids=["recuperada", "respondida"])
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


def test_percussion_is_not_split_and_answering_percussion_keeps_it_whole(tmp_path, fake_environment):
    paths = separated_work(tmp_path, fake_environment, FAKE_SEPARATOR_DRUMS_KIND="doubtful")
    state = pipeline.derive_stage_state(paths, "separate-drums")
    assert (state.status, state.reason) == (StageStatus.NOT_APPLICABLE, pipeline.REASON_DRUMS_NOT_SPLIT)
    add_decision(paths, {"action": "answer", "key": "mix/drums", "choice": "Percusión"})
    assert pipeline.derive_stage_state(paths, "separate-drums").reason == pipeline.REASON_DRUMS_NOT_SPLIT
    assert "separate-drums" not in pipeline.steps_after_separation(paths)


def test_the_split_stages_run_even_when_the_piano_is_silent(tmp_path, fake_environment):
    paths = separated_work(tmp_path, fake_environment, FAKE_SEPARATOR_PIANO_DBFS="-75")
    assert pipeline.steps_after_separation(paths) == [
        "separate-vocals", "lyrics", "separate-drums", "separate-others", "transcribe-tracks"]
    split_all(paths, fake_environment)
    assert stems.read_manifest(paths.stems_manifest_file).entry("kick") is not None


def test_a_split_stage_reports_a_memory_failure_and_stays_pending(tmp_path, fake_environment):
    paths = separated_work(tmp_path, fake_environment)
    result = run_stage("separate-drums", paths, {**fake_environment, "FAKE_SEPARATOR_FAIL": "separation-low-memory"})
    assert result.returncode != 0
    assert pipeline.derive_stage_state(paths, "separate-drums").status == StageStatus.MISSING


def test_a_work_refined_before_the_split_counts_as_done_in_both_stages(tmp_path):
    """Obras de la etapa única refine-stems: su marca, o las hijas ya presentes, valen por las dos etapas."""
    paths = make_work(tmp_path, ModeChoice(MODE_BAND, CHOSEN_BY_USER))
    write_stems(paths, -28.0)
    old_manifest = stems.read_manifest(paths.stems_manifest_file)
    old_manifest.stems += [stems.StemEntry("lead_vocals", "lead_vocals.flac", "karaoke.ckpt", -30.0),
                           stems.StemEntry("kick", "kick.flac", "drumsep.ckpt", -30.0)]
    stems.write_manifest(paths.stems_manifest_file, old_manifest)
    assert not old_manifest.is_refined_marked and old_manifest.split_sources == []
    assert all(pipeline.derive_stage_state(paths, stage).status == StageStatus.DONE for stage in SPLIT_STAGES)
    plan = pipeline.plan_remaining(pipeline.derive_stage_states(paths), set())
    assert not set(SPLIT_STAGES) & set(plan.steps)


def test_the_old_refine_marker_counts_for_both_stages_and_a_new_separation_clears_it(tmp_path):
    paths = make_work(tmp_path, ModeChoice(MODE_BAND, CHOSEN_BY_USER))
    write_stems(paths, -28.0)
    assert all(pipeline.derive_stage_state(paths, stage).status == StageStatus.MISSING for stage in SPLIT_STAGES)
    manifest = stems.read_manifest(paths.stems_manifest_file)
    manifest.is_refined_marked = True
    stems.write_manifest(paths.stems_manifest_file, manifest)
    assert all(pipeline.derive_stage_state(paths, stage).status == StageStatus.DONE for stage in SPLIT_STAGES)
    write_stems(paths, -28.0)
    assert all(pipeline.derive_stage_state(paths, stage).status == StageStatus.MISSING for stage in SPLIT_STAGES)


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
