"""Exportación de audio (COMP-19): cada formato, la mezcla igual a la que suena, pistas separadas, el loop, la
velocidad y los errores explícitos."""
from __future__ import annotations

import io
import math

import numpy as np
import pytest
import soundfile
from mix_work import RATE, make_mix_work, write_tone

from zapada.audio.equalizer import EqSettings, non_flat
from zapada.errors import CodedError
from zapada.progress import ProgressReporter
from zapada.works import audio_export
from zapada.works.audio_export import (
    AUDIO_FORMATS,
    AudioExportRequest,
    build_arguments,
    export_audio,
    output_path,
    plan_outputs,
    request_from_arguments,
)

SECONDS = 3.0
SOURCE_LEVEL = 0.2


def make_work(tmp_path, tones=None):
    return make_mix_work(tmp_path / "obra", seconds=SECONDS, tones=tones or {"bass": 110.0, "vocals": 440.0})


def run_export(request: AudioExportRequest) -> list:
    reporter = ProgressReporter(io.StringIO())
    return export_audio(request, reporter)


def rms(audio: np.ndarray) -> float:
    return float(np.sqrt(np.mean(audio ** 2)))


def make_request(paths, tmp_path, **changes) -> AudioExportRequest:
    values = {"work_root": paths.root, "output_dir": tmp_path / "salida", "name": "tema", "is_mix": True,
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
    # Dos senoidales de amplitud 0,2 suenan con un RMS de 0,2 (la suma de sus potencias).
    assert rms(audio) == pytest.approx(SOURCE_LEVEL, rel=0.1)


def test_the_exported_mix_matches_the_saved_mix_state(tmp_path):
    paths = make_work(tmp_path)
    request = make_request(paths, tmp_path, audio_format="flac", gains={"bass": 1.0, "vocals": 0.0})
    audio, _rate = soundfile.read(str(run_export(request)[0]), dtype="float32")
    assert rms(audio) == pytest.approx(SOURCE_LEVEL / math.sqrt(2), rel=0.05)


def test_the_exported_mix_carries_pan_and_equalizer(tmp_path):
    paths = make_work(tmp_path, {"bass": 1000.0})
    flat = make_request(paths, tmp_path, name="plano", audio_format="flac", gains={"bass": 1.0})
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
    assert [path.name for path in written] == ["tema - bass.wav", "tema - vocals.wav"]
    for path in written:
        audio, _rate = soundfile.read(str(path), dtype="float32")
        assert rms(audio) == pytest.approx(SOURCE_LEVEL / math.sqrt(2), rel=0.05)


def test_the_mix_and_the_tracks_can_go_together(tmp_path):
    paths = make_work(tmp_path)
    written = run_export(make_request(paths, tmp_path, tracks=("bass",)))
    assert sorted(path.name for path in written) == ["tema - bass.wav", "tema.wav"]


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
    assert not (tmp_path / "salida").exists()


def test_a_failed_write_leaves_no_partial_file_and_reports_the_path(tmp_path):
    paths = make_work(tmp_path)
    blocked = tmp_path / "salida"
    blocked.write_text("no es una carpeta", encoding="utf-8")
    with pytest.raises(CodedError) as error:
        run_export(make_request(paths, tmp_path))
    assert error.value.info.code == "audio-export-write-failed"
    assert blocked.read_text(encoding="utf-8") == "no es una carpeta"


def test_file_names_are_safe(tmp_path):
    paths = make_work(tmp_path)
    request = make_request(paths, tmp_path, name="../a/b", tracks=("bass",))
    assert output_path(request).parent == tmp_path / "salida"
    assert output_path(request, "bass").parent == tmp_path / "salida"


def test_the_arguments_round_trip(tmp_path):
    paths = make_work(tmp_path)
    request = make_request(paths, tmp_path, audio_format="mp3", tracks=("bass", "vocals"), start_seconds=1.0,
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
    assert (tmp_path / "salida" / "tema.flac").is_file()
    assert '"write-audio"' in capsys.readouterr().out


def test_main_reports_a_coded_error_and_fails(tmp_path, capsys):
    paths = make_work(tmp_path)
    arguments = build_arguments(make_request(paths, tmp_path, is_mix=False))[1:]
    assert audio_export.main(arguments) == 1
    assert "audio-export-nothing" in capsys.readouterr().out
