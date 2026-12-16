"""Mixer output: the callback fills each block from the pipeline, without opening any device."""
import time
from pathlib import Path

import numpy as np
import pytest
import soundfile

from zapada.audio import mix_output
from zapada.audio.audio_output import AUDIO_DEVICE_ENV, NullStream, open_output_stream
from zapada.audio.mix_output import MixOutput
from zapada.audio.mix_pipeline import MixPipeline
from zapada.audio.output_devices import OutputSettings
from zapada.audio.track_mix import StemSource

RATE = 44100
BLOCK = 512


class FakeStatus:
    output_underflow = False


class FakeStream:
    is_device = False

    def __init__(self, callback, **options) -> None:
        self.callback = callback
        self.options = options
        self.started = False
        self.closed = False
        self.latency = 0.0

    def start(self):
        self.started = True

    def stop(self):
        self.started = False

    def close(self):
        self.closed = True

    def pull(self, status: FakeStatus | None = None) -> np.ndarray:
        outdata = np.zeros((BLOCK, 2), dtype=np.float32)
        self.callback(outdata, BLOCK, None, status or FakeStatus())
        return outdata


def make_pipeline(tmp_path: Path) -> MixPipeline:
    t = np.arange(RATE * 2) / RATE
    tone = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    soundfile.write(str(tmp_path / "a.wav"), np.stack([tone, tone], axis=1), RATE, subtype="FLOAT")
    sources = {"a": StemSource("a", tmp_path / "a.wav", RATE)}
    return MixPipeline(sources, RATE, RATE * 2)


def open_output(tmp_path: Path, latency: float = 0.0) -> tuple[MixOutput, FakeStream]:
    created = []

    def factory(callback, **options):
        stream = FakeStream(callback, **options)
        stream.latency = latency
        created.append(stream)
        return stream

    output = MixOutput(make_pipeline(tmp_path), OutputSettings(buffer_frames=BLOCK), stream_factory=factory)
    output.start()
    return output, created[0]


def close_output(output: MixOutput) -> None:
    output.stop()
    output.pipeline.close()


def test_callback_fills_the_block_from_the_pipeline_while_playing(tmp_path):
    output, stream = open_output(tmp_path)
    assert stream.started and stream.options["samplerate"] == RATE and stream.options["blocksize"] == BLOCK
    assert np.all(stream.pull() == 0.0)
    output.set_playing(True)
    for _ in range(8):
        block = stream.pull()
    assert np.max(np.abs(block)) > 0.05
    assert output.blocks == 9
    close_output(output)
    assert stream.closed is True


def test_underflows_are_counted_while_it_sounds(tmp_path):
    output, stream = open_output(tmp_path)
    status = FakeStatus()
    status.output_underflow = True
    stream.pull(status)
    assert output.underflows == 0
    output.set_playing(True)
    stream.pull()
    stream.pull(status)
    assert output.underflows == 1
    close_output(output)


def test_orders_go_through_the_same_lock(tmp_path):
    output, _stream = open_output(tmp_path)
    output.call(lambda mix: mix.set_gains({"a": 0.0}))
    assert output.pipeline.gains == {"a": 0.0}
    output.seek(RATE)
    assert output.media_frame() == float(RATE)
    close_output(output)


def test_seek_while_sounding_fades_out_before_jumping(tmp_path):
    output, stream = open_output(tmp_path)
    output.set_playing(True)
    for _ in range(8):
        stream.pull()
    output.seek(RATE // 2)
    block = stream.pull()
    fade = int(0.005 * RATE)
    assert np.max(np.abs(np.diff(block[:fade + 2, 0]))) < 0.05
    assert output.media_frame() >= RATE // 2
    close_output(output)


def test_holding_keeps_the_output_silent_until_released(tmp_path):
    output, stream = open_output(tmp_path)
    output.set_playing(True)
    output.seek(RATE // 2, is_holding=True)
    for _ in range(4):
        assert np.all(stream.pull() == 0.0)
    assert not output.is_sounding()
    output.set_holding(False)
    for _ in range(8):
        block = stream.pull()
    assert np.max(np.abs(block)) > 0.05
    close_output(output)


def test_heard_position_waits_for_the_device_latency(tmp_path, monkeypatch):
    output, stream = open_output(tmp_path, latency=0.05)
    output.seek(RATE)
    output.set_playing(True)
    # A still clock: the instant the callback reads must be the one the test measures from (Windows' monotonic clock
    # advances in 15.6 ms ticks, and one could fall between the two readings).
    now = time.monotonic()
    monkeypatch.setattr(mix_output.time, "monotonic", lambda: now)
    stream.pull()
    assert output.media_frame(now) == pytest.approx(RATE, abs=1)
    assert output.media_frame(now + 0.15) == pytest.approx(RATE + 0.1 * RATE, abs=0.01 * RATE)
    close_output(output)


def test_heard_position_extrapolated_past_the_loop_end_folds_back_to_its_start(tmp_path, monkeypatch):
    output, stream = open_output(tmp_path, latency=0.05)
    output.call(lambda pipeline: pipeline.set_loop(RATE // 2, RATE))
    output.seek(RATE * 9 // 10)
    output.set_playing(True)
    now = time.monotonic()
    monkeypatch.setattr(mix_output.time, "monotonic", lambda: now)
    stream.pull()
    # No block comes for 0.25 s (a loaded machine): what is heard went back to A at B, it never goes past B.
    assert output.media_frame(now + 0.25) == pytest.approx(RATE // 2 + 0.1 * RATE, abs=0.01 * RATE)
    close_output(output)


def test_a_new_pipeline_retires_the_old_one(tmp_path):
    output, _stream = open_output(tmp_path)
    old = output.pipeline
    other = make_pipeline(tmp_path)
    output.set_pipeline(other)
    assert output.pipeline is other
    assert output.collect_retired() == [old]
    assert output.collect_retired() == []
    old.close()
    close_output(output)


def test_null_device_never_opens_the_sound_card(monkeypatch):
    monkeypatch.setenv(AUDIO_DEVICE_ENV, "null")
    calls = []
    stream = open_output_stream(samplerate=RATE, channels=2, blocksize=BLOCK, dtype="float32", latency="low",
                                callback=lambda outdata, frames, time_info, status: calls.append(frames))
    assert isinstance(stream, NullStream)
    started = time.monotonic()
    stream.start()
    time.sleep(0.1)
    stream.close()
    # Paced by the clock: at most one block per period actually elapsed (a loaded machine oversleeps), plus the first.
    elapsed_blocks = (time.monotonic() - started) * RATE / BLOCK
    assert 4 <= len(calls) <= elapsed_blocks + 1


class ThreadedDeviceStream:
    """Like a PortAudio stream: each start runs the callback on a new thread (with another native id)."""

    is_device = True
    latency = 0.0
    thread_ids: list[int] = []

    def __init__(self, callback, **_options) -> None:
        self.callback = callback
        self._thread = None
        self._stop = False

    def start(self):
        import threading
        self._stop = False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        import threading
        outdata = np.zeros((BLOCK, 2), dtype=np.float32)
        self.thread_ids.append(threading.get_native_id())
        while not self._stop:
            self.callback(outdata, BLOCK, None, FakeStatus())
            time.sleep(0.002)

    def stop(self):
        self._stop = True
        if self._thread is not None:
            self._thread.join()

    def close(self):
        self.stop()


def test_every_start_raises_the_priority_of_the_current_callback_thread(tmp_path, monkeypatch):
    """Repeated pause and play (closing and reopening the output): each start moves the callback thread of that stream
    to realtime, not that of the previous one, which no longer exists."""
    import zapada.audio.mix_output as mix_output

    requested: list[int] = []

    def fake_make_realtime(thread_id: int) -> str:
        requested.append(thread_id)
        return "SCHED_FIFO 70"

    monkeypatch.setattr(mix_output, "make_thread_realtime", fake_make_realtime)
    ThreadedDeviceStream.thread_ids = []
    output = MixOutput(make_pipeline(tmp_path), OutputSettings(buffer_frames=BLOCK),
                       stream_factory=ThreadedDeviceStream)
    for _ in range(4):
        output.start()
        output.stop()
    output.pipeline.close()
    assert requested == ThreadedDeviceStream.thread_ids and len(requested) == 4


def test_a_thread_that_is_gone_does_not_kill_the_process(monkeypatch, caplog):
    import os

    from zapada.audio.audio_output import NORMAL_SCHEDULING, make_thread_realtime

    def gone(*_arguments):
        raise ProcessLookupError(3, "No such process")

    # The scheduler calls exist only on Linux; stand-ins check the same path on every system.
    monkeypatch.setattr(os, "sched_setscheduler", gone, raising=False)
    monkeypatch.setattr(os, "SCHED_FIFO", 1, raising=False)
    monkeypatch.setattr(os, "sched_param", lambda priority: priority, raising=False)
    with caplog.at_level("WARNING"):
        assert make_thread_realtime(999999) == NORMAL_SCHEDULING
    assert "no longer exists" in caplog.text


def test_reconfiguring_reopens_the_stream_with_the_new_buffer_and_keeps_the_playhead(tmp_path):
    created: list[FakeStream] = []

    def factory(callback, **options):
        if options["settings"].device == "Broken output":
            raise mix_output.CodedError("mix-device-failed", "Device unavailable")
        stream = FakeStream(callback, **options)
        created.append(stream)
        return stream

    output = MixOutput(make_pipeline(tmp_path), OutputSettings(), stream_factory=factory)
    output.start()
    output.set_playing(True)
    for _ in range(20):
        created[-1].pull()
    before = output.pipeline.media_frame()
    assert before > 0
    output.reconfigure(OutputSettings("ALSA", "", 2048))
    first, second = created
    assert first.closed and second.started
    assert second.options["blocksize"] == 2048
    assert second.options["latency"] == pytest.approx(2 * 2048 / RATE)
    assert output.latency == pytest.approx(2 * 2048 / RATE)
    assert output.pipeline.media_frame() == pytest.approx(before)
    second.pull()
    assert output.pipeline.media_frame() > before
    with pytest.raises(mix_output.CodedError):
        output.reconfigure(OutputSettings("ALSA", "Broken output", 256))
    assert output.settings == OutputSettings("ALSA", "", 2048)
    assert output.is_open and created[-1].options["blocksize"] == 2048 and created[-1].started
    close_output(output)


def test_a_driver_that_reports_no_latency_is_compensated_with_the_requested_one(tmp_path):
    output, _stream = open_output(tmp_path, latency=0.0)
    assert output.latency == pytest.approx(2 * BLOCK / RATE)
    close_output(output)


def test_a_callback_longer_than_its_block_counts_once_even_if_the_driver_flags_it(tmp_path, monkeypatch):
    output, stream = open_output(tmp_path)
    output.set_playing(True)
    stream.pull()
    clock = iter([0.0, 1.0, 2.0, 2.0])
    monkeypatch.setattr(mix_output.time, "perf_counter", lambda: next(clock))
    stream.pull()
    assert output.underflows == 1
    status = FakeStatus()
    status.output_underflow = True
    stream.pull(status)
    assert output.underflows == 1
    close_output(output)
