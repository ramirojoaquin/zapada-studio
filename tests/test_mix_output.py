"""Salida del mezclador: el callback llena cada bloque desde el pipeline, sin abrir ningún dispositivo."""
from pathlib import Path

import numpy as np
import pytest
import soundfile

from zapada.app.mix_output import MixOutput
from zapada.mix_pipeline import MixPipeline
from zapada.track_mix import StemSource

RATE = 44100


class FakeStatus:
    output_underflow = False


class FakeStream:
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


def make_pipeline(tmp_path: Path) -> MixPipeline:
    t = np.arange(RATE * 2) / RATE
    tone = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    soundfile.write(str(tmp_path / "a.wav"), np.stack([tone, tone], axis=1), RATE, subtype="FLOAT")
    sources = {"a": StemSource("a", tmp_path / "a.wav", RATE)}
    return MixPipeline(sources, RATE, RATE * 2)


def test_callback_fills_the_block_from_the_pipeline(tmp_path):
    pipeline = make_pipeline(tmp_path)
    created = []

    def factory(callback, **options):
        stream = FakeStream(callback, **options)
        created.append(stream)
        return stream

    output = MixOutput(pipeline, block_frames=512, stream_factory=factory)
    output.start()
    stream = created[0]
    assert stream.started and stream.options["samplerate"] == RATE and stream.options["blocksize"] == 512
    for _ in range(4):
        outdata = np.zeros((512, 2), dtype=np.float32)
        stream.callback(outdata, 512, None, FakeStatus())
    assert np.max(np.abs(outdata)) > 0.05
    assert output.blocks == 4
    output.stop()
    pipeline.close()
    assert created[0].closed is True


def test_underflows_are_counted(tmp_path):
    pipeline = make_pipeline(tmp_path)
    created = []
    output = MixOutput(pipeline, stream_factory=lambda callback, **options: created.append(FakeStream(callback)) or created[-1])
    output.start()
    status = FakeStatus()
    status.output_underflow = True
    created[0].callback(np.zeros((512, 2), dtype=np.float32), 512, None, status)
    assert output.underflows == 1
    output.stop()
    pipeline.close()


def test_orders_go_through_the_same_lock(tmp_path):
    pipeline = make_pipeline(tmp_path)
    output = MixOutput(pipeline, stream_factory=lambda callback, **options: FakeStream(callback, **options))
    output.call(lambda mix: mix.set_gains({"a": 0.0}))
    assert pipeline.gains == {"a": 0.0}
    output.call(lambda mix: mix.seek(RATE))
    assert output.media_frame() == float(RATE)
    pipeline.close()


def test_media_frame_discounts_the_device_latency(tmp_path):
    pipeline = make_pipeline(tmp_path)
    created = []

    def factory(callback, **options):
        stream = FakeStream(callback, **options)
        stream.latency = 0.02
        created.append(stream)
        return stream

    output = MixOutput(pipeline, stream_factory=factory)
    output.call(lambda mix: mix.seek(RATE))
    output.start()
    assert output.media_frame() == pytest.approx(RATE - 0.02 * RATE, abs=1)
    output.stop()
    pipeline.close()
