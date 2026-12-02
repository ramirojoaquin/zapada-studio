"""Salida del mezclador: el callback llena cada bloque desde el pipeline, sin abrir ningún dispositivo."""
import time
from pathlib import Path

import numpy as np
import pytest
import soundfile

from zapada.app.mix_output import AUDIO_DEVICE_ENV, MixOutput, NullStream, open_output_stream
from zapada.mix_pipeline import MixPipeline
from zapada.track_mix import StemSource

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

    output = MixOutput(make_pipeline(tmp_path), block_frames=BLOCK, stream_factory=factory)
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


def test_underflows_are_counted(tmp_path):
    output, stream = open_output(tmp_path)
    status = FakeStatus()
    status.output_underflow = True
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


def test_heard_position_waits_for_the_device_latency(tmp_path):
    output, stream = open_output(tmp_path, latency=0.05)
    output.seek(RATE)
    output.set_playing(True)
    stream.pull()
    now = time.monotonic()
    assert output.media_frame(now) == pytest.approx(RATE, abs=1)
    assert output.media_frame(now + 0.15) == pytest.approx(RATE + 0.1 * RATE, abs=0.01 * RATE)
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
    stream.start()
    time.sleep(0.1)
    stream.close()
    assert 4 <= len(calls) <= 12
