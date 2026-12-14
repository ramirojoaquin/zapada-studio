"""The spectrogram of one separated track (analyze-track): where it is stored, when it is reused and when it stops
counting because the track's audio changed."""
from __future__ import annotations

import io
import json
import os

import pytest
from mix_work import make_mix_work, write_tone

from zapada.audio import analyze_track
from zapada.audio.track_spectrogram import (
    TrackSpectrogramStatus,
    build_arguments,
    spectrogram_tracks,
    track_spectrogram_dir,
    track_spectrogram_status,
)
from zapada.errors import CodedError
from zapada.progress import ProgressReporter
from zapada.works.work import WorkPaths


def silent_reporter() -> ProgressReporter:
    return ProgressReporter(io.StringIO())


def test_a_curated_unit_is_stored_with_a_hyphen(tmp_path):
    paths = WorkPaths(tmp_path)
    assert track_spectrogram_dir(paths, "other/organ") == paths.analysis_dir / "tracks" / "other-organ"
    assert track_spectrogram_dir(paths, "bass") == paths.analysis_dir / "tracks" / "bass"


def test_the_arguments_name_the_step_and_the_track(tmp_path):
    assert build_arguments(tmp_path, "bass") == ["analyze-track", str(tmp_path), "--track", "bass"]


def test_a_work_without_separation_has_no_track_to_analyze(tmp_path):
    paths = WorkPaths(tmp_path)
    assert spectrogram_tracks(paths) == ()
    assert track_spectrogram_status(paths, "bass") == TrackSpectrogramStatus.NO_AUDIO


def test_the_tracks_follow_the_order_of_the_tracks_panel(tmp_path):
    paths = make_mix_work(tmp_path / "work", seconds=1.0, tones={"guitar": 330.0, "bass": 110.0, "vocals": 220.0})
    assert [node.id for node in spectrogram_tracks(paths)] == ["vocals", "bass", "guitar"]


def test_it_is_computed_once_and_reused_while_the_audio_does_not_change(tmp_path):
    paths = make_mix_work(tmp_path / "work", seconds=2.0)
    assert track_spectrogram_status(paths, "bass") == TrackSpectrogramStatus.MISSING
    assert analyze_track.analyze_track(paths, "bass", silent_reporter()) is True
    directory = track_spectrogram_dir(paths, "bass")
    index = json.loads((directory / "cqt.json").read_text(encoding="utf-8"))
    assert index["tiles"] == ["cqt-000.png"] and (directory / "cqt-000.png").is_file()
    assert index["source"] == "stems/bass.wav"
    assert index["source_size"] == (paths.stems_dir / "bass.wav").stat().st_size
    assert track_spectrogram_status(paths, "bass") == TrackSpectrogramStatus.READY
    written = (directory / "cqt.json").stat().st_mtime_ns
    assert analyze_track.analyze_track(paths, "bass", silent_reporter()) is False
    assert (directory / "cqt.json").stat().st_mtime_ns == written
    assert track_spectrogram_status(paths, "vocals") == TrackSpectrogramStatus.MISSING


def test_separating_again_makes_the_old_spectrogram_outdated(tmp_path):
    paths = make_mix_work(tmp_path / "work", seconds=2.0)
    analyze_track.analyze_track(paths, "bass", silent_reporter())
    audio = paths.stems_dir / "bass.wav"
    write_tone(audio, 55.0, 3.0)
    status = audio.stat()
    os.utime(audio, ns=(status.st_atime_ns, status.st_mtime_ns + 1_000_000_000))
    assert track_spectrogram_status(paths, "bass") == TrackSpectrogramStatus.OUTDATED
    assert analyze_track.analyze_track(paths, "bass", silent_reporter()) is True
    assert track_spectrogram_status(paths, "bass") == TrackSpectrogramStatus.READY


def test_force_computes_it_again(tmp_path):
    paths = make_mix_work(tmp_path / "work", seconds=2.0)
    analyze_track.analyze_track(paths, "bass", silent_reporter())
    assert analyze_track.analyze_track(paths, "bass", silent_reporter(), is_forced=True) is True


def test_a_track_the_work_does_not_have_fails_with_its_code(tmp_path):
    paths = make_mix_work(tmp_path / "work", seconds=1.0)
    with pytest.raises(CodedError) as failure:
        analyze_track.analyze_track(paths, "piano", silent_reporter())
    assert failure.value.info.code == "track-audio-missing"
    assert failure.value.info.params == {"track": "piano"}


def test_the_cli_reports_the_steps_of_its_own_group(tmp_path, capsys):
    paths = make_mix_work(tmp_path / "work", seconds=1.0)
    assert analyze_track.main([str(paths.root), "--track", "guitar"]) == 0
    events = [json.loads(line.split(" ", 1)[1]) for line in capsys.readouterr().out.splitlines()
              if line.startswith("@@zapada-progress ")]
    assert {step["group"] for step in events[0]["steps"]} == {"analyze-track"}
    assert track_spectrogram_status(paths, "guitar") == TrackSpectrogramStatus.READY
