"""Audio export: each format, the mix equal to what sounds, separated tracks, the loop, the
speed and the explicit errors."""
from __future__ import annotations

import io
import math

import numpy as np
import pytest
import soundfile
from mix_work import RATE, make_mix_work, write_tone

from zapada.audio.equalizer import EqSettings, non_flat
from zapada.audio.mix_state import TrackSettings, TrackSource, load_mix_state, part_term, save_mix_state
from zapada.errors import CodedError
from zapada.progress import ProgressReporter
from zapada.works import audio_export
from zapada.works.audio_export import (
    AUDIO_FORMATS,
    AudioExportRequest,
    build_arguments,
    export_audio,
    exportable_tracks,
    output_path,
    plan_outputs,
    request_from_arguments,
)
from zapada.works.audio_plan import AudioRequest, plan_audio

SECONDS = 3.0
SOURCE_LEVEL = 0.2


def make_work(tmp_path, tones=None):
    return make_mix_work(tmp_path / "work", seconds=SECONDS, tones=tones or {"bass": 110.0, "vocals": 440.0})


def run_export(request: AudioExportRequest) -> list:
    reporter = ProgressReporter(io.StringIO())
    return export_audio(request, reporter)


def rms(audio: np.ndarray) -> float:
    return float(np.sqrt(np.mean(audio ** 2)))


def make_request(paths, tmp_path, **changes) -> AudioExportRequest:
    values = {"work_root": paths.root, "output_dir": tmp_path / "output", "name": "song", "is_mix": True,
              "gains": {"bass": 1.0, "vocals": 1.0}}
    values.update(changes)
    return AudioExportRequest(**values)


@pytest.mark.parametrize("audio_format,subtype,container", [
    ("wav", "PCM_24", "WAV"), ("flac", "PCM_24", "FLAC"), ("mp3", "MPEG_LAYER_III", "MP3")])
def test_each_format_is_written_with_its_container_and_depth(tmp_path, audio_format, subtype, container):
    paths = make_work(tmp_path)
    written = run_export(make_request(paths, tmp_path, audio_format=audio_format))
    assert [path.suffix for path in written] == [AUDIO_FORMATS[audio_format].extension]
    info = soundfile.info(str(written[0]))
    assert (info.format, info.subtype, info.channels, info.samplerate) == (container, subtype, 2, RATE)
    assert info.duration == pytest.approx(SECONDS, abs=0.1)
    audio, _rate = soundfile.read(str(written[0]), dtype="float32")
    # Two sines of amplitude 0.2 sound with an RMS of 0.2 (the sum of their powers).
    assert rms(audio) == pytest.approx(SOURCE_LEVEL, rel=0.1)


def test_the_exported_mix_matches_the_saved_mix_state(tmp_path):
    paths = make_work(tmp_path)
    request = make_request(paths, tmp_path, audio_format="flac", gains={"bass": 1.0, "vocals": 0.0})
    audio, _rate = soundfile.read(str(run_export(request)[0]), dtype="float32")
    assert rms(audio) == pytest.approx(SOURCE_LEVEL / math.sqrt(2), rel=0.05)


def test_the_exported_mix_carries_pan_and_equalizer(tmp_path):
    paths = make_work(tmp_path, {"bass": 1000.0})
    flat = make_request(paths, tmp_path, name="flat", audio_format="flac", gains={"bass": 1.0})
    flat_audio, _rate = soundfile.read(str(run_export(flat)[0]), dtype="float32")
    request = make_request(paths, tmp_path, audio_format="flac", gains={"bass": 1.0}, pans={"bass": -1.0},
                           equalizers={"bass": non_flat(EqSettings(mid_db=-12.0, mid_hz=1000.0))})
    audio, _rate = soundfile.read(str(run_export(request)[0]), dtype="float32")
    assert rms(audio[:, 1]) < 0.02 * rms(flat_audio[:, 0])
    assert rms(audio[:, 0]) == pytest.approx(rms(flat_audio[:, 0]) * 10 ** (-12 / 20), rel=0.15)


def test_tracks_are_written_one_file_each_without_the_mix(tmp_path):
    paths = make_work(tmp_path)
    request = make_request(paths, tmp_path, is_mix=False, tracks=("bass", "vocals"), audio_format="wav",
                           gains={"bass": 0.0, "vocals": 0.0})
    written = run_export(request)
    assert [path.name for path in written] == ["song - bass.wav", "song - vocals.wav"]
    for path in written:
        audio, _rate = soundfile.read(str(path), dtype="float32")
        assert rms(audio) == pytest.approx(SOURCE_LEVEL / math.sqrt(2), rel=0.05)


def test_the_mix_and_the_tracks_can_go_together(tmp_path):
    paths = make_work(tmp_path)
    written = run_export(make_request(paths, tmp_path, tracks=("bass",)))
    assert sorted(path.name for path in written) == ["song - bass.wav", "song.wav"]


def test_the_loop_exports_only_its_range(tmp_path):
    paths = make_work(tmp_path)
    request = make_request(paths, tmp_path, start_seconds=1.0, end_seconds=2.0)
    assert soundfile.info(str(run_export(request)[0])).duration == pytest.approx(1.0, abs=0.05)


def test_speed_changes_the_length(tmp_path):
    paths = make_work(tmp_path)
    request = make_request(paths, tmp_path, speed=0.5, start_seconds=0.0, end_seconds=1.0)
    assert soundfile.info(str(run_export(request)[0])).duration == pytest.approx(2.0, abs=0.1)


def test_a_work_without_stems_exports_the_original_audio(tmp_path):
    paths = make_work(tmp_path)
    write_tone(paths.audio_file, 330.0, SECONDS)
    outputs = plan_outputs(make_request(paths, tmp_path, is_original_audio=True, gains=None))
    assert list(outputs[0].plan.source_paths) == ["original"]


def test_errors_are_explicit_and_write_nothing(tmp_path):
    paths = make_work(tmp_path)
    with pytest.raises(CodedError) as nothing:
        plan_outputs(make_request(paths, tmp_path, is_mix=False))
    assert nothing.value.info.code == "audio-export-nothing"
    with pytest.raises(CodedError) as missing:
        plan_outputs(make_request(paths, tmp_path, is_mix=False, tracks=("kazoo",)))
    assert missing.value.info.code == "audio-export-track-missing"
    with pytest.raises(CodedError) as unsupported:
        plan_outputs(make_request(paths, tmp_path, audio_format="ogg"))
    assert unsupported.value.info.code == "audio-export-format-unsupported"
    with pytest.raises(CodedError) as empty_range:
        plan_outputs(make_request(paths, tmp_path, start_seconds=2.0, end_seconds=1.0))
    assert empty_range.value.info.code == "export-range-invalid"
    assert not (tmp_path / "output").exists()


def test_a_failed_write_leaves_no_partial_file_and_reports_the_path(tmp_path):
    paths = make_work(tmp_path)
    blocked = tmp_path / "output"
    blocked.write_text("not a folder", encoding="utf-8")
    with pytest.raises(CodedError) as error:
        run_export(make_request(paths, tmp_path))
    assert error.value.info.code == "audio-export-write-failed"
    assert blocked.read_text(encoding="utf-8") == "not a folder"


def test_file_names_are_safe(tmp_path):
    paths = make_work(tmp_path)
    request = make_request(paths, tmp_path, name="../a/b", tracks=("bass",))
    assert output_path(request).parent == tmp_path / "output"
    assert output_path(request, "bass").parent == tmp_path / "output"


def test_a_track_file_takes_the_name_the_app_shows(tmp_path):
    paths = make_work(tmp_path)
    request = make_request(paths, tmp_path, tracks=("bass", "vocals"), track_names={"bass": "Bajo / eléctrico"})
    assert output_path(request, "bass").name == "song - Bajo   eléctrico.wav"
    assert output_path(request, "vocals").name == "song - vocals.wav"


def test_two_tracks_with_the_same_name_keep_apart_by_their_id(tmp_path):
    paths = make_work(tmp_path)
    request = make_request(paths, tmp_path, tracks=("bass", "vocals"), track_names={"bass": "Low", "vocals": "Low"})
    assert [output.path.name for output in plan_outputs(request)] == [
        "song.wav", "song - Low.wav", "song - Low (vocals).wav"]


def test_the_exportable_tracks_are_the_mixer_tree_with_the_files_on_disk(tmp_path):
    """Vocals with its 2 voices, Drums with its pieces and Other: each family once, its children under it. A track
    whose file is missing stays in the tree, without audio."""
    tones = {name: 110.0 + 20.0 * index for index, name in enumerate(
        ("vocals", "lead_vocals", "backing_vocals", "drums", "kick", "snare", "bass", "other"))}
    paths = make_work(tmp_path, tones)
    (paths.stems_dir / "snare.wav").unlink()
    tracks = exportable_tracks(paths)
    assert [(node.id, [child.id for child in node.children]) for node in tracks.tree] == [
        ("vocals", ["lead_vocals", "backing_vocals"]), ("drums", ["kick", "snare"]), ("bass", []), ("other", [])]
    assert tracks.with_audio == frozenset(tones) - {"snare"}


def test_the_curated_units_of_other_are_exportable_tracks_in_its_place(tmp_path):
    from curated_work import write_curation

    paths = make_work(tmp_path, {"bass": 110.0, "other": 330.0})
    write_curation(paths, SECONDS)
    tracks = exportable_tracks(paths)
    assert [node.id for node in tracks.tree] == ["bass", "other/woodwind", "other/organ", "other/accordion"]
    assert [child.id for child in tracks.tree[1].children] == ["other/clarinet", "other/saxophone"]
    assert {"other/woodwind", "other/clarinet", "other/saxophone"} <= tracks.with_audio


def test_a_work_without_separation_has_no_exportable_tracks(tmp_path):
    paths = make_work(tmp_path)
    paths.stems_manifest_file.unlink()
    assert exportable_tracks(paths).tree == ()


def test_the_arguments_round_trip(tmp_path):
    paths = make_work(tmp_path)
    request = make_request(paths, tmp_path, audio_format="mp3", tracks=("bass", "vocals"), start_seconds=1.0,
                           track_names={"bass": "Bajo = grave", "vocals": "Voces"},
                           end_seconds=2.5, speed=0.8, pitch_semitones=-2, is_coupled=True,
                           gains={"bass": 0.5}, pans={"bass": -0.25},
                           equalizers={"bass": non_flat(EqSettings(high_db=4.0))})
    arguments = build_arguments(request)
    assert arguments[:2] == ["export-audio", str(paths.root)]
    assert request_from_arguments(arguments[1:]) == request


def test_main_writes_the_files_and_reports_progress(tmp_path, capsys):
    paths = make_work(tmp_path)
    arguments = build_arguments(make_request(paths, tmp_path, audio_format="flac"))[1:]
    assert audio_export.main(arguments) == 0
    assert (tmp_path / "output" / "song.flac").is_file()
    assert '"write-audio"' in capsys.readouterr().out


def test_main_reports_a_coded_error_and_fails(tmp_path, capsys):
    paths = make_work(tmp_path)
    arguments = build_arguments(make_request(paths, tmp_path, is_mix=False))[1:]
    assert audio_export.main(arguments) == 1
    assert "audio-export-nothing" in capsys.readouterr().out


def make_midi_work(tmp_path, monkeypatch):
    """A work whose bass has a MIDI render (a 880 Hz tone) on disk, as `current_renders` finds it."""
    paths = make_work(tmp_path)
    render = tmp_path / "bass.midi.wav"
    write_tone(render, 880.0, SECONDS)
    monkeypatch.setattr("zapada.audio.part_audio.current_renders", lambda _root: {"bass": render})
    return paths, render


def test_the_export_mixes_the_midi_render_of_a_track_given_a_midi_gain(tmp_path, monkeypatch):
    paths, render = make_midi_work(tmp_path, monkeypatch)
    plan = plan_audio(AudioRequest(gains={"bass": 0.0, "vocals": 1.0, part_term("bass"): 1.0}), paths)
    assert plan.source_paths[part_term("bass")] == str(render)
    request = make_request(paths, tmp_path, audio_format="flac",
                           gains={"bass": 0.0, "vocals": 1.0, part_term("bass"): 1.0})
    audio, _rate = soundfile.read(str(run_export(request)[0]), dtype="float32")
    assert rms(audio) == pytest.approx(SOURCE_LEVEL, rel=0.1)


def test_the_saved_mix_exports_each_track_with_its_source(tmp_path, monkeypatch):
    paths, render = make_midi_work(tmp_path, monkeypatch)
    state = load_mix_state(paths)
    state.tracks["bass"] = TrackSettings(source=TrackSource.MIDI)
    save_mix_state(paths, state)
    plan = plan_audio(AudioRequest(), paths)
    assert plan.source_paths[part_term("bass")] == str(render)
    assert plan.gains["bass"] == 0.0 and plan.gains[part_term("bass")] == 1.0 and plan.gains["vocals"] == 1.0
    state.tracks["bass"] = TrackSettings()
    save_mix_state(paths, state)
    assert part_term("bass") not in plan_audio(AudioRequest(), paths).source_paths
