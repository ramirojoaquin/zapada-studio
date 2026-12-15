"""The spectrogram of the separated tracks (analyze-track and the batch analyze-tracks): where it is stored, when it is
reused and when it stops counting because the track's audio changed."""
from __future__ import annotations

import io
import json
import os

import pytest
from mix_work import make_mix_work, write_tone

from zapada.audio import analyze_track, analyze_tracks
from zapada.audio.track_spectrogram import (
    TrackSpectrogramStatus,
    spectrogram_tracks,
    track_audio_files,
    track_spectrogram_dir,
    track_spectrogram_status,
)
from zapada.errors import CodedError
from zapada.progress import ProgressReporter
from zapada.works.audio_plan import saved_mix
from zapada.works.work import WorkPaths


def silent_reporter() -> ProgressReporter:
    return ProgressReporter(io.StringIO())


def test_a_curated_unit_is_stored_with_a_hyphen(tmp_path):
    paths = WorkPaths(tmp_path)
    assert track_spectrogram_dir(paths, "other/organ") == paths.analysis_dir / "tracks" / "other-organ"
    assert track_spectrogram_dir(paths, "bass") == paths.analysis_dir / "tracks" / "bass"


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


def read_events(output: str) -> list[dict]:
    return [json.loads(line.split(" ", 1)[1]) for line in output.splitlines() if line.startswith("@@zapada-progress ")]


def test_the_batch_computes_every_track_in_parallel_and_reports_them(tmp_path, capsys):
    paths = make_mix_work(tmp_path / "work", seconds=2.0, tones={"vocals": 220.0, "bass": 110.0, "guitar": 330.0})
    assert analyze_tracks.main([str(paths.root), "--workers", "2"]) == 0
    for track in ("vocals", "bass", "guitar"):
        assert track_spectrogram_status(paths, track) == TrackSpectrogramStatus.READY
    events = read_events(capsys.readouterr().out)
    assert {step["group"] for step in events[0]["steps"]} == {"analyze-tracks"}
    updates = [event for event in events if event.get("event") == "progress" and event.get("done") is not None]
    assert updates and updates[-1]["done"] == updates[-1]["total"] == 3


def test_the_batch_does_nothing_when_every_spectrogram_is_current(tmp_path):
    paths = make_mix_work(tmp_path / "work", seconds=1.0)
    assert sorted(analyze_tracks.analyze_tracks(paths, silent_reporter(), workers=1)) == ["bass", "guitar", "vocals"]
    written = {track: (track_spectrogram_dir(paths, track) / "cqt.json").stat().st_mtime_ns
               for track in ("vocals", "bass", "guitar")}
    assert analyze_tracks.analyze_tracks(paths, silent_reporter(), workers=1) == []
    assert {track: (track_spectrogram_dir(paths, track) / "cqt.json").stat().st_mtime_ns
            for track in written} == written


def test_the_batch_computes_only_the_track_whose_audio_changed(tmp_path):
    paths = make_mix_work(tmp_path / "work", seconds=1.0)
    analyze_tracks.analyze_tracks(paths, silent_reporter(), workers=1)
    audio = paths.stems_dir / "bass.wav"
    write_tone(audio, 55.0, 2.0)
    status = audio.stat()
    os.utime(audio, ns=(status.st_atime_ns, status.st_mtime_ns + 1_000_000_000))
    assert analyze_tracks.pending_tracks(paths) == ["bass"]
    assert analyze_tracks.analyze_tracks(paths, silent_reporter(), workers=1) == ["bass"]
    assert analyze_tracks.pending_tracks(paths) == []


def test_pruning_drops_the_spectrograms_of_tracks_that_left_the_work(tmp_path):
    paths = make_mix_work(tmp_path / "work", seconds=1.0)
    analyze_tracks.analyze_tracks(paths, silent_reporter(), workers=1)
    removed = analyze_tracks.prune_track_spectrograms(paths, ["vocals", "bass"])
    assert removed == [track_spectrogram_dir(paths, "guitar")]
    assert not track_spectrogram_dir(paths, "guitar").exists()
    assert track_spectrogram_dir(paths, "bass").is_dir()
    assert analyze_tracks.prune_track_spectrograms(paths, ["vocals", "bass"]) == []


def test_the_batch_prunes_after_a_recuration_discards_a_track(tmp_path):
    paths = make_mix_work(tmp_path / "work", seconds=1.0)
    analyze_tracks.analyze_tracks(paths, silent_reporter(), workers=1)
    (paths.stems_dir / "guitar.wav").unlink()
    assert analyze_tracks.analyze_tracks(paths, silent_reporter(), workers=1) == []
    assert not track_spectrogram_dir(paths, "guitar").exists()
    assert track_spectrogram_status(paths, "bass") == TrackSpectrogramStatus.READY


def test_a_work_without_tracks_skips_the_batch(tmp_path):
    paths = WorkPaths(tmp_path)
    assert analyze_tracks.analyze_tracks(paths, ProgressReporter(io.StringIO()), workers=1) == []


def test_a_failing_track_fails_the_batch_with_its_code_after_the_others_finish(tmp_path, monkeypatch):
    paths = make_mix_work(tmp_path / "work", seconds=1.0)
    (paths.stems_dir / "bass.wav").write_bytes(b"not audio")
    with pytest.raises(CodedError) as failure:
        analyze_tracks.analyze_tracks(paths, silent_reporter(), workers=2)
    assert failure.value.info.code == "track-spectrogram-failed"
    assert failure.value.info.params == {"tracks": "bass"}
    assert track_spectrogram_status(paths, "vocals") == TrackSpectrogramStatus.READY


def test_a_curation_of_an_older_format_counts_as_missing_for_the_tracks_the_work_shows(tmp_path):
    """The work opens showing the tracks of stems.json until Reprocess curates it again: listing them for the
    spectrograms or the audio plan is no error, so no notice besides the Reprocess one is posted."""
    paths = make_mix_work(tmp_path / "work", seconds=1.0, tones={"guitar": 330.0, "bass": 110.0})
    paths.curation_file.write_text(json.dumps({"version": 1, "heads": []}), encoding="utf-8")
    assert [node.id for node in spectrogram_tracks(paths)] == ["bass", "guitar"]
    assert set(track_audio_files(paths)) == {"bass", "guitar"}
    assert saved_mix(paths, ("bass", "guitar", "other")) is None


def test_a_broken_curation_is_still_an_error_for_the_tracks_the_work_shows(tmp_path):
    paths = make_mix_work(tmp_path / "work", seconds=1.0, tones={"bass": 110.0})
    paths.curation_file.write_text("{broken", encoding="utf-8")
    with pytest.raises(CodedError, match="curation-unreadable"):
        spectrogram_tracks(paths)
