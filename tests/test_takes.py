"""Takes (COMP-04) without an interface: latency alignment with a synthetic signal, storage and recorder."""
from __future__ import annotations

from datetime import datetime
from itertools import count

import numpy as np
import pytest
import soundfile
from fake_audio_input import FakeInputBackend

from zapada.audio.audio_input import BLOCK_FRAMES, AudioInput
from zapada.audio.latency_calibration import SAMPLE_RATE, calibrate_input_latency, make_click, measure_click_delay
from zapada.audio.takes import (
    CapturedTake,
    CapturedVideo,
    TakeRecorder,
    TakesError,
    align_capture,
    align_video_start,
    delete_take,
    estimate_start_seconds,
    new_take_id,
    read_takes,
    rename_take,
    save_take,
    take_sources,
    take_term,
    take_videos,
    write_takes,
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
    take = save_take(paths, "Toma 1", capture, calibrated_ms, WORK_RATE, CREATED)
    found = click_work_seconds(paths.takes_dir / take.file, WORK_RATE)
    assert abs(found - CLICK_WORK_SECONDS) * 1000 < TOLERANCE_MS


def test_without_calibration_the_click_is_late_by_the_latency(paths):
    capture = CapturedTake(delayed_click_capture(80.0), SAMPLE_RATE, RECORD_START_SECONDS)
    take = save_take(paths, "Sin calibrar", capture, 0.0, WORK_RATE, CREATED)
    found = click_work_seconds(paths.takes_dir / take.file, WORK_RATE)
    assert found - CLICK_WORK_SECONDS == pytest.approx(0.08, abs=0.002)


def test_save_take_writes_leading_silence_and_manifest(paths):
    capture = CapturedTake(np.full(SAMPLE_RATE, 0.25, dtype=np.float32), SAMPLE_RATE, 2.0)
    take = save_take(paths, "Toma 1", capture, 0.0, WORK_RATE, CREATED)
    samples, rate = soundfile.read(str(paths.takes_dir / take.file), dtype="float32")
    assert rate == WORK_RATE and samples.ndim == 1
    assert len(samples) == pytest.approx(3.0 * WORK_RATE, abs=2)
    assert np.max(np.abs(samples[:2 * WORK_RATE - 10])) < 1e-6 and samples[2 * WORK_RATE + 1000] > 0.2
    assert take.id == "20261208-153012" and take.start_seconds == 2.0
    assert take.duration_seconds == pytest.approx(1.0, abs=0.001)
    assert [entry.id for entry in read_takes(paths)] == [take.id]
    assert take_sources(paths, [take]) == {take_term(take.id): paths.takes_dir / take.file}


def test_same_second_takes_get_distinct_ids(paths):
    capture = CapturedTake(np.full(4800, 0.1, dtype=np.float32), SAMPLE_RATE, 0.0)
    first = save_take(paths, "A", capture, 0.0, WORK_RATE, CREATED)
    second = save_take(paths, "B", capture, 0.0, WORK_RATE, CREATED)
    assert first.id != second.id and second.id == new_take_id(CREATED, [first]) == "20261208-153012-2"
    assert [take.name for take in read_takes(paths)] == ["A", "B"]


def test_empty_capture_is_refused(paths):
    capture = CapturedTake(np.zeros(100, dtype=np.float32), SAMPLE_RATE, 0.0)
    with pytest.raises(TakesError) as raised:
        save_take(paths, "Vacía", capture, 500.0, WORK_RATE, CREATED)
    assert raised.value.info.code == "take-empty"
    assert read_takes(paths) == []


def test_rename_and_delete_take(paths):
    capture = CapturedTake(np.full(4800, 0.1, dtype=np.float32), SAMPLE_RATE, 0.0)
    take = save_take(paths, "Toma 1", capture, 0.0, WORK_RATE, CREATED)
    assert [entry.name for entry in rename_take(paths, take.id, "Mejor toma")] == ["Mejor toma"]
    assert read_takes(paths)[0].name == "Mejor toma"
    assert delete_take(paths, take.id) == []
    assert not (paths.takes_dir / take.file).exists() and read_takes(paths) == []
    with pytest.raises(TakesError) as raised:
        rename_take(paths, take.id, "x")
    assert raised.value.info.code == "take-not-found"


def test_unreadable_and_future_manifests_are_reported(paths):
    paths.takes_file.parent.mkdir(parents=True)
    paths.takes_file.write_text("{roto", encoding="utf-8")
    with pytest.raises(TakesError) as broken:
        read_takes(paths)
    assert broken.value.info.code == "takes-unreadable"
    paths.takes_file.write_text('{"version": 9, "takes": []}', encoding="utf-8")
    with pytest.raises(TakesError) as future:
        read_takes(paths)
    assert future.value.info.code == "takes-version-unsupported"


def test_write_takes_round_trip(paths):
    capture = CapturedTake(np.full(4800, 0.1, dtype=np.float32), SAMPLE_RATE, 1.5)
    take = save_take(paths, "Toma 1", capture, 12.5, WORK_RATE, CREATED)
    write_takes(paths, [take])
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
    take = save_take(paths, "Toma 1", recorder.stop(), calibrated_ms, WORK_RATE, CREATED)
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
    take = save_take(paths, "Toma 1", capture, 40.0, WORK_RATE, CREATED, CapturedVideo(pending, 2.0))
    assert take.video_file == f"{take.id}.mp4" and take.video_start_seconds == pytest.approx(1.96)
    assert not pending.exists() and (paths.takes_dir / take.video_file).read_bytes() == b"video"
    assert read_takes(paths)[0] == take
    assert take_videos(paths, [take]) == {take_term(take.id): paths.takes_dir / take.video_file}
    delete_take(paths, take.id)
    assert not (paths.takes_dir / take.video_file).exists() and not (paths.takes_dir / take.file).exists()


def test_a_take_without_video_writes_no_video_fields(paths):
    capture = CapturedTake(np.full(4800, 0.1, dtype=np.float32), SAMPLE_RATE, 0.0)
    take = save_take(paths, "Toma 1", capture, 0.0, WORK_RATE, CREATED)
    assert "video" not in paths.takes_file.read_text(encoding="utf-8")
    assert not take.has_video and take_videos(paths, [take]) == {}
