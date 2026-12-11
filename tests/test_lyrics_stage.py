"""The lyrics stage in the pipeline: its place in the order, when it does not apply and for what reason, and its state
on disk."""
import json

from zapada.separation.stems import StemEntry, StemsManifest, write_manifest
from zapada.works import pipeline
from zapada.works.media import MediaKind
from zapada.works.modes import CHOSEN_BY_USER, MODE_BAND, MODE_PIANO_SOLO, ModeChoice
from zapada.works.pipeline import StageStatus
from zapada.works.work import WorkPaths


def make_band_work(tmp_path, lead_vocals_dbfs=-20.0, with_lead_vocals=True, mode=MODE_BAND):
    paths = WorkPaths(tmp_path / "work")
    paths.work_file.parent.mkdir(parents=True)
    mode_payload = ModeChoice(mode, CHOSEN_BY_USER).to_payload()
    paths.work_file.write_text(json.dumps({"mode": mode_payload}), encoding="utf-8")
    paths.audio_file.parent.mkdir(parents=True, exist_ok=True)
    paths.audio_file.write_bytes(b"audio")
    stems = [StemEntry("piano", "piano.flac", "BS-Roformer-SW.ckpt", -28.0)]
    if with_lead_vocals:
        stems.append(StemEntry("lead_vocals", "lead_vocals.flac", "karaoke.ckpt", lead_vocals_dbfs))
    manifest = StemsManifest(44100, stems, is_refined_marked=True)
    paths.stems_dir.mkdir(parents=True, exist_ok=True)
    write_manifest(paths.stems_manifest_file, manifest)
    if with_lead_vocals:
        paths.stem_file("lead_vocals").write_bytes(b"voice")
    return paths


def test_lyrics_runs_as_soon_as_the_lead_vocals_exist_on_the_gpu():
    order = [stage.id for stage in pipeline.STAGES]
    assert order.index("lyrics") == order.index("separate-vocals") + 1
    assert pipeline.STAGES_BY_ID["lyrics"].requires == ("separate-vocals",)
    assert pipeline.STAGES_BY_ID["lyrics"].resource == pipeline.Resource.GPU


def test_after_the_separation_lyrics_goes_right_after_the_vocals(tmp_path):
    paths = make_band_work(tmp_path)
    assert pipeline.steps_after_separation(paths)[:3] == ["separate-vocals", "lyrics", "separate-drums"]
    assert pipeline.SEPARATION_STEPS[2:5] == ("separate-vocals", "lyrics", "separate-drums")


def test_lyrics_is_missing_with_an_audible_lead_vocals_track(tmp_path):
    paths = make_band_work(tmp_path)
    state = pipeline.derive_stage_state(paths, "lyrics", MediaKind.VIDEO)
    assert state.status == StageStatus.MISSING
    assert pipeline.stage_files(paths, "lyrics") == ([paths.lyrics_file], [paths.stem_file("lead_vocals")])


def test_lyrics_is_not_applicable_when_lead_vocals_is_silent(tmp_path):
    paths = make_band_work(tmp_path, lead_vocals_dbfs=-80.0)
    state = pipeline.derive_stage_state(paths, "lyrics")
    assert state.status == StageStatus.NOT_APPLICABLE
    assert state.reason == pipeline.REASON_LEAD_VOCALS_SILENT


def test_lyrics_is_not_applicable_when_there_is_no_lead_vocals_track(tmp_path):
    paths = make_band_work(tmp_path, with_lead_vocals=False)
    state = pipeline.derive_stage_state(paths, "lyrics")
    assert state.status == StageStatus.NOT_APPLICABLE
    assert state.reason == pipeline.REASON_NO_LEAD_VOCALS


def test_lyrics_is_not_applicable_in_piano_solo(tmp_path):
    paths = WorkPaths(tmp_path / "work")
    paths.work_file.parent.mkdir(parents=True)
    paths.work_file.write_text(json.dumps({"mode": ModeChoice(MODE_PIANO_SOLO, CHOSEN_BY_USER).to_payload()}),
                               encoding="utf-8")
    assert pipeline.derive_stage_state(paths, "lyrics").reason == pipeline.REASON_MODE_NO_LYRICS


def test_lyrics_waits_for_the_vocals_split_in_the_plan(tmp_path):
    paths = make_band_work(tmp_path)
    states = pipeline.derive_stage_states(paths)
    assert pipeline.missing_requirements("lyrics", states, set()) == []
    unrefined = make_band_work(tmp_path / "again", with_lead_vocals=False)
    write_manifest(unrefined.stems_manifest_file, StemsManifest(44100, [StemEntry("piano", "piano.flac", "m", -28.0)]))
    states = pipeline.derive_stage_states(unrefined)
    assert pipeline.missing_requirements("lyrics", states, set()) == ["separate-vocals"]


def test_lyrics_output_is_backed_up_when_redone(tmp_path):
    paths = make_band_work(tmp_path)
    impact = pipeline.redo_impact(paths, "lyrics")
    assert impact.replaced_without_backup == ()
    assert impact.backed_up == ()
