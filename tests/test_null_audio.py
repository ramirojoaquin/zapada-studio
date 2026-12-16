"""No test sounds on the sound card: the conftest sets ZAPADA_AUDIO_DEVICE=null for every test and its child processes,
and the mixer, the live outputs (piano, metronome, calibration) and mpv all honour it."""
from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

from zapada.app.player.mpv_video import build_mpv_options
from zapada.audio import audio_output
from zapada.audio.audio_output import (
    AUDIO_DEVICE_ENV,
    NULL_AUDIO_DEVICE,
    NullStream,
    SoundDeviceOutput,
    open_output_stream,
)
from zapada.audio.output_devices import OutputSettings


class NoSoundCard:
    """Stands in for sounddevice: opening anything on it fails the test."""

    def __getattr__(self, name: str):
        pytest.fail(f"a test reached sounddevice.{name}")


def test_every_test_and_its_children_use_the_null_device():
    assert os.environ[AUDIO_DEVICE_ENV] == NULL_AUDIO_DEVICE
    child = subprocess.run([sys.executable, "-c", f"import os; print(os.environ[{AUDIO_DEVICE_ENV!r}])"],
                           capture_output=True, text=True, check=True)
    assert child.stdout.strip() == NULL_AUDIO_DEVICE


def test_the_live_output_renders_without_opening_the_sound_card(monkeypatch):
    monkeypatch.setitem(sys.modules, "sounddevice", NoSoundCard())
    rendered = []
    output = SoundDeviceOutput(lambda block, heard_at: rendered.append(block.shape), audio_output.SAMPLE_RATE,
                               OutputSettings(buffer_frames=256))
    output.start()
    try:
        deadline = time.monotonic() + 5
        while output.blocks < 3 and time.monotonic() < deadline:
            time.sleep(0.01)
    finally:
        output.stop()
    assert output.blocks >= 3 and rendered[0] == (256, audio_output.CHANNELS)


def test_the_mixer_output_is_the_null_stream(monkeypatch):
    monkeypatch.setitem(sys.modules, "sounddevice", NoSoundCard())
    stream = open_output_stream(samplerate=48_000, channels=2, blocksize=256,
                                callback=lambda *arguments: None)
    assert isinstance(stream, NullStream)


def test_mpv_has_no_audio_output_even_with_a_screen():
    assert build_mpv_options(headless=False)["ao"] == "null"


def test_the_null_stream_discards_whole_blocks():
    blocks = []
    stream = NullStream(samplerate=48_000, channels=2, blocksize=128,
                        callback=lambda buffer, frames, timing, status: blocks.append((buffer.shape, timing)))
    stream.start()
    try:
        deadline = time.monotonic() + 5
        while not blocks and time.monotonic() < deadline:
            time.sleep(0.01)
    finally:
        stream.close()
    assert blocks[0] == ((128, 2), None)
