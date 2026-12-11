"""Takes without an interface: latency alignment with a synthetic signal, recorded tracks with their versions,
storage and recorder."""
from __future__ import annotations

from datetime import datetime
from itertools import count

import numpy as np
import pytest
import soundfile
from fake_audio_input import FakeInputBackend
from take_helpers import save_in_new_track

from zapada.audio.audio_input import BLOCK_FRAMES, AudioInput
from zapada.audio.latency_calibration import SAMPLE_RATE, calibrate_input_latency, make_click, measure_click_delay
from zapada.audio.takes import (
    CapturedTake,
    CapturedVideo,
    RecordedTrack,
    TakeRecorder,
    TakesError,
    align_capture,
    align_video_start,
    create_track,
    delete_take_files,
    estimate_start_seconds,
    new_timestamp_id,
    read_takes,
    read_takes_document,
    remove_take,
    remove_track,
    save_take,
    take_sources,
    take_term,
    take_videos,
    update_track,
    write_takes_document,
)
from zapada.works.work import WorkPaths

WORK_RATE = 44_100
CLICK_WORK_SECONDS = 2.0
RECORD_START_SECONDS = 1.0
TOLERANCE_MS = 10.0
CREATED = datetime(2026, 12, 8, 15, 30, 12)


def delayed_click_capture(latency_ms: float, total_seconds: float = 4.0) -> np.ndarray:
    """What the microphone picks up if the musician plays a click at second CLICK_WORK_SECONDS of the work and the
    recording
    started at RECORD_START_SECONDS: the click arrives with the latency (fractional, through a phase shift in
    frequency)."""
    signal = np.zeros(int(total_seconds * SAMPLE_RATE))
    click = make_click(SAMPLE_RATE)
    start = round((CLICK_WORK_SECONDS - RECORD_START_SECONDS) * SAMPLE_RATE)
    signal[start:start + len(click)] = click
    delay_samples = latency_ms / 1000.0 * SAMPLE_RATE
    frequencies = np.fft.rfftfreq(len(signal))
    shifted = np.fft.irfft(np.fft.rfft(signal) * np.exp(-2j * np.pi * frequencies * delay_samples), n=len(signal))
    noise = np.random.default_rng(3).normal(0.0, 0.002, len(signal))
    return (shifted + noise).astype(np.float32)


def click_work_seconds(path, work_rate: int) -> float:
    """Where the click lands in the work, according to the take file."""
    samples, rate = soundfile.read(str(path), dtype="float32")
    assert rate == work_rate
    click = make_click(rate)
    window_start = int((CLICK_WORK_SECONDS - 0.2) * rate)
    delay = measure_click_delay(samples, click, window_start, rate)
    assert delay is not None
    return (window_start + delay) / rate


@pytest.fixture
def paths(tmp_path) -> WorkPaths:
    return WorkPaths(tmp_path / "work")


def test_align_capture_drops_the_latency_head():
    capture = CapturedTake(np.arange(100, dtype=np.float32), 1000, 3.0)
    samples, start = align_capture(capture, 0.02)
    assert start == 3.0 and len(samples) == 80 and samples[0] == 20.0


def test_align_capture_clamps_a_negative_start():
    capture = CapturedTake(np.arange(100, dtype=np.float32), 1000, -0.01)
    samples, start = align_capture(capture, 0.0)
    assert start == 0.0 and samples[0] == 10.0


def test_estimate_start_seconds_ignores_jitter():
    assert estimate_start_seconds([1.0, 1.0, 1.0, 1.2, 0.8]) == 1.0
    assert estimate_start_seconds([]) == 0.0


@pytest.mark.parametrize("latency_ms", [0.0, 23.4, 87.65, 140.0])
def test_known_latency_aligns_the_click_within_10_ms_after_calibrating(paths, latency_ms):
    backend = FakeInputBackend(loopback_delay_ms=latency_ms)
    calibrated_ms = calibrate_input_latency(AudioInput(backend))
    capture = CapturedTake(delayed_click_capture(latency_ms), SAMPLE_RATE, RECORD_START_SECONDS)
    take = save_in_new_track(paths, "Toma 1", capture, calibrated_ms, WORK_RATE, CREATED)
    found = click_work_seconds(paths.takes_dir / take.file, WORK_RATE)
    assert abs(found - CLICK_WORK_SECONDS) * 1000 < TOLERANCE_MS


def test_without_calibration_the_click_is_late_by_the_latency(paths):
    capture = CapturedTake(delayed_click_capture(80.0), SAMPLE_RATE, RECORD_START_SECONDS)
    take = save_in_new_track(paths, "Sin calibrar", capture, 0.0, WORK_RATE, CREATED)
    found = click_work_seconds(paths.takes_dir / take.file, WORK_RATE)
    assert found - CLICK_WORK_SECONDS == pytest.approx(0.08, abs=0.002)


def test_save_take_writes_leading_silence_and_manifest(paths):
    capture = CapturedTake(np.full(SAMPLE_RATE, 0.25, dtype=np.float32), SAMPLE_RATE, 2.0)
    take = save_in_new_track(paths, "Toma 1", capture, 0.0, WORK_RATE, CREATED)
    samples, rate = soundfile.read(str(paths.takes_dir / take.file), dtype="float32")
    assert rate == WORK_RATE and samples.ndim == 1
    assert len(samples) == pytest.approx(3.0 * WORK_RATE, abs=2)
    assert np.max(np.abs(samples[:2 * WORK_RATE - 10])) < 1e-6 and samples[2 * WORK_RATE + 1000] > 0.2
    assert take.id == "20261208-153012-2" and take.start_seconds == 2.0
    assert take.duration_seconds == pytest.approx(1.0, abs=0.001)
    assert [entry.id for entry in read_takes(paths)] == [take.id]
    assert take_sources(paths, read_takes_document(paths)) == {take_term(take.track): paths.takes_dir / take.file}


def capture_of(seconds: float = 0.1, start: float = 0.0) -> CapturedTake:
    return CapturedTake(np.full(round(seconds * SAMPLE_RATE), 0.1, dtype=np.float32), SAMPLE_RATE, start)


def test_recording_again_into_a_track_adds_a_version_that_sounds(paths):
    track = create_track(paths, "Mi guitarra", "acoustic-guitar", CREATED)
    assert track.term == take_term(track.id) and read_takes_document(paths).tracks == (track,)
    assert take_sources(paths, read_takes_document(paths)) == {}
    first = save_take(paths, track.id, "Take 1", capture_of(start=1.0), 0.0, WORK_RATE, CREATED)
    second = save_take(paths, track.id, "Take 2", capture_of(start=3.0), 0.0, WORK_RATE, CREATED)
    document = read_takes_document(paths)
    assert first.id != second.id and second.id == new_timestamp_id(CREATED, {track.id, first.id})
    assert [take.id for take in document.takes_of(track.id)] == [first.id, second.id]
    assert document.track(track.id).active_take == second.id
    assert take_sources(paths, document) == {track.term: paths.takes_dir / second.file}
    document = update_track(paths, track.id, active_take=first.id, name="Guitarra", instrument="bass-4-string")
    assert document.track(track.id) == RecordedTrack(track.id, "Guitarra", "bass-4-string", first.id)
    assert take_sources(paths, read_takes_document(paths)) == {track.term: paths.takes_dir / first.file}


def test_removing_the_sounding_version_falls_back_to_the_newest_and_the_track_stays_empty(paths):
    track = create_track(paths, "Voz", "tenor", CREATED)
    first = save_take(paths, track.id, "Take 1", capture_of(), 0.0, WORK_RATE, CREATED)
    second = save_take(paths, track.id, "Take 2", capture_of(), 0.0, WORK_RATE, CREATED)
    update_track(paths, track.id, active_take=first.id)
    doomed, document = remove_take(paths, first.id)
    assert doomed == first and document.track(track.id).active_take == second.id
    delete_take_files(paths, doomed)
    assert not (paths.takes_dir / first.file).exists() and (paths.takes_dir / second.file).exists()
    _, document = remove_take(paths, second.id)
    assert document.track(track.id).active_take == "" and document.sounding() == []


def test_removing_a_track_removes_all_its_versions(paths):
    kept = create_track(paths, "Bajo", "", CREATED)
    track = create_track(paths, "Voz", "", CREATED)
    assert kept.id != track.id
    takes = [save_take(paths, track.id, f"Take {number}", capture_of(), 0.0, WORK_RATE, CREATED) for number in (1, 2)]
    doomed, document = remove_track(paths, track.id)
    assert doomed == takes and document.tracks == (kept,) and document.takes == ()
    with pytest.raises(TakesError) as raised:
        update_track(paths, track.id, name="x")
    assert raised.value.info.code == "recorded-track-not-found"


def test_a_version_of_another_track_cannot_be_chosen(paths):
    first, second = create_track(paths, "A", "", CREATED), create_track(paths, "B", "", CREATED)
    take = save_take(paths, first.id, "Take 1", capture_of(), 0.0, WORK_RATE, CREATED)
    with pytest.raises(TakesError) as raised:
        update_track(paths, second.id, active_take=take.id)
    assert raised.value.info.code == "take-not-found"


def test_a_flat_takes_file_reads_as_one_track_per_take_with_the_same_mixer_name(paths):
    paths.takes_file.parent.mkdir(parents=True)
    paths.takes_file.write_text(
        '{"version": 1, "takes": [{"id": "20261208-101500", "name": "Take 1", "file": "20261208-101500.flac", '
        '"created_at": "2026-12-08T10:15:00", "start_seconds": 12.34, "duration_seconds": 8.5, "latency_ms": 40.0, '
        '"sample_rate": 44100}]}', encoding="utf-8")
    document = read_takes_document(paths)
    (track,) = document.tracks
    assert (track.id, track.name, track.instrument, track.active_take) == ("20261208-101500", "Take 1", "",
                                                                           "20261208-101500")
    assert track.term == "take-20261208-101500" and document.takes[0].track == track.id
    write_takes_document(paths, document)
    assert '"version": 2' in paths.takes_file.read_text(encoding="utf-8")
    assert read_takes_document(paths) == document


def test_empty_capture_is_refused(paths):
    track = create_track(paths, "Vacía", "", CREATED)
    with pytest.raises(TakesError) as raised:
        save_take(paths, track.id, "Take 1", CapturedTake(np.zeros(100, dtype=np.float32), SAMPLE_RATE, 0.0), 500.0,
                  WORK_RATE, CREATED)
    assert raised.value.info.code == "take-empty"
    assert read_takes(paths) == []


def test_unreadable_and_future_manifests_are_reported(paths):
    paths.takes_file.parent.mkdir(parents=True)
    paths.takes_file.write_text("{roto", encoding="utf-8")
    with pytest.raises(TakesError) as broken:
        read_takes(paths)
    assert broken.value.info.code == "takes-unreadable"
    paths.takes_file.write_text('{"version": 9, "tracks": [], "takes": []}', encoding="utf-8")
    with pytest.raises(TakesError) as future:
        read_takes(paths)
    assert future.value.info.code == "takes-version-unsupported"


def test_write_takes_round_trip(paths):
    take = save_in_new_track(paths, "Toma 1", capture_of(start=1.5), 12.5, WORK_RATE, CREATED)
    document = read_takes_document(paths)
    write_takes_document(paths, document)
    (reread,) = read_takes(paths)
    assert (reread.id, reread.name, reread.file, reread.latency_ms) == (take.id, take.name, take.file, 12.5)
    assert reread.duration_seconds == pytest.approx(take.duration_seconds, abs=1e-4)


def test_recorder_estimates_the_start_from_the_playback_position_despite_jitter():
    backend = FakeInputBackend()
    audio_input = AudioInput(backend)
    ticks = count(1)
    jitter = [0.004, -0.003, 0.002, -0.004, 0.0]

    def work_position() -> float:
        block = next(ticks)
        return RECORD_START_SECONDS + block * BLOCK_FRAMES / SAMPLE_RATE + jitter[block % len(jitter)]

    recorder = TakeRecorder(audio_input, work_position)
    recorder.start()
    assert recorder.is_recording and backend.running_streams == 1
    backend.active_stream.push(np.full(BLOCK_FRAMES * 20, 0.3, dtype=np.float32))
    capture = recorder.stop()
    assert not recorder.is_recording and backend.running_streams == 0
    assert len(capture.samples) == BLOCK_FRAMES * 20 and capture.sample_rate == SAMPLE_RATE
    assert capture.start_seconds == pytest.approx(RECORD_START_SECONDS, abs=0.004)


def test_recorder_end_to_end_with_calibrated_latency(paths):
    latency_ms = 61.3
    backend = FakeInputBackend(loopback_delay_ms=latency_ms)
    audio_input = AudioInput(backend)
    calibrated_ms = calibrate_input_latency(audio_input)
    signal = delayed_click_capture(latency_ms)
    blocks = len(signal) // BLOCK_FRAMES
    ticks = count(1)
    recorder = TakeRecorder(
        audio_input, lambda: RECORD_START_SECONDS + next(ticks) * BLOCK_FRAMES / SAMPLE_RATE)
    recorder.start()
    backend.active_stream.push(signal[:blocks * BLOCK_FRAMES])
    take = save_in_new_track(paths, "Toma 1", recorder.stop(), calibrated_ms, WORK_RATE, CREATED)
    found = click_work_seconds(paths.takes_dir / take.file, WORK_RATE)
    assert abs(found - CLICK_WORK_SECONDS) * 1000 < TOLERANCE_MS


@pytest.mark.parametrize(("position", "latency_ms", "expected"),
                         [(2.0, 40.0, 1.96), (0.0, 40.0, -0.04), (3.5, 0.0, 3.5),
                                                                  (1.0, -20.0, 1.0)])
def test_the_camera_start_is_moved_earlier_by_the_calibrated_latency(position, latency_ms, expected):
    assert align_video_start(position, latency_ms / 1000) == pytest.approx(expected)


def test_a_take_with_video_keeps_it_next_to_the_audio_and_deleting_it_removes_both(paths):
    capture = CapturedTake(np.full(4800, 0.1, dtype=np.float32), SAMPLE_RATE, 2.0)
    paths.takes_dir.mkdir(parents=True, exist_ok=True)
    pending = paths.takes_dir / ".recording-video.mp4"
    pending.write_bytes(b"video")
    take = save_in_new_track(paths, "Toma 1", capture, 40.0, WORK_RATE, CREATED, CapturedVideo(pending, 2.0))
    assert take.video_file == f"{take.id}.mp4" and take.video_start_seconds == pytest.approx(1.96)
    assert not pending.exists() and (paths.takes_dir / take.video_file).read_bytes() == b"video"
    assert read_takes(paths)[0] == take
    assert take_videos(paths, read_takes_document(paths)) == {take_term(take.track): paths.takes_dir / take.video_file}
    doomed, _ = remove_take(paths, take.id)
    delete_take_files(paths, doomed)
    assert not (paths.takes_dir / take.video_file).exists() and not (paths.takes_dir / take.file).exists()


def test_a_take_without_video_writes_no_video_fields(paths):
    capture = CapturedTake(np.full(4800, 0.1, dtype=np.float32), SAMPLE_RATE, 0.0)
    take = save_in_new_track(paths, "Toma 1", capture, 0.0, WORK_RATE, CREATED)
    assert "video" not in paths.takes_file.read_text(encoding="utf-8")
    assert not take.has_video and take_videos(paths, read_takes_document(paths)) == {}
