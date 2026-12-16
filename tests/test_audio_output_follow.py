"""Every sound of the app follows Settings > Audio: the live piano, the live voices and mpv open on the driver, device
and buffer the mixer took, and reopen where they are when they change."""
from __future__ import annotations

import multiprocessing
import os
import threading
from pathlib import Path

import pytest
from test_coupled_pitch_speed import FakeMpv
from test_live_piano_e2e import NullOutput, SilentSynth
from test_live_voices import QuietOutput, StubSynth, notes_of

from zapada.app.player.controller import PlayerController
from zapada.app.player.live_piano import LivePiano
from zapada.app.player.live_voices import LiveTrack, LiveVoices
from zapada.audio.audio_output import AUDIO_DEVICE_ENV
from zapada.audio.instrument_sounds import InstrumentSound, ResolvedSound
from zapada.audio.live_piano_host import serve_piano
from zapada.audio.live_voices_host import serve_voices
from zapada.audio.output_devices import OutputSettings
from zapada.audio.playback_clock import PlaybackClock

INTERFACE = OutputSettings("ALSA", "HDMI", 1024)
SMALL_BUFFER = OutputSettings("ALSA", "HDMI", 256)
MPV_DEVICES = [{"name": "auto", "description": "Autoselect device"},
               {"name": "pulse/interface_sink", "description": "Interface"}]


def thread_host(serve, *arguments):
    """The host of an audio process as a thread of the test, started the way the app starts the process."""

    def start():
        app_end, host_end = multiprocessing.Pipe()
        thread = threading.Thread(target=serve, args=(host_end, os.getppid(), *arguments), daemon=True)
        thread.start()
        return app_end, thread.join

    return start


class RecordingVoicesOutput(QuietOutput):
    instances: list[RecordingVoicesOutput] = []

    def __init__(self, render, sample_rate: int, settings: OutputSettings) -> None:
        super().__init__(render, sample_rate, settings)
        self.is_running = False
        RecordingVoicesOutput.instances.append(self)

    def start(self) -> None:
        self.is_running = True

    def stop(self) -> None:
        self.is_running = False


def running_settings(instances) -> list[OutputSettings]:
    return [output.settings for output in instances if output.is_running]


def test_the_live_piano_opens_on_the_chosen_output_and_reopens_on_a_change(qtbot):
    NullOutput.instances.clear()
    piano = LivePiano(PlaybackClock(), None, thread_host(serve_piano, SilentSynth, NullOutput))
    try:
        piano.set_output(INTERFACE)
        piano.start_loading()
        qtbot.waitUntil(piano.is_ready, timeout=5000)
        piano.set_active(True)
        qtbot.waitUntil(lambda: running_settings(NullOutput.instances) == [INTERFACE], timeout=5000)
        assert NullOutput.instances[-1].block_frames == 1024
        piano.set_output(SMALL_BUFFER)
        qtbot.waitUntil(lambda: running_settings(NullOutput.instances) == [SMALL_BUFFER], timeout=5000)
        assert [output.settings for output in NullOutput.instances] == [INTERFACE, SMALL_BUFFER]
    finally:
        piano.shutdown()


def test_the_live_voices_open_on_the_chosen_output_and_reopen_on_a_change(qtbot):
    RecordingVoicesOutput.instances.clear()
    voices = LiveVoices(PlaybackClock(), None,
                        thread_host(serve_voices, lambda _spec, _scratch: StubSynth(), RecordingVoicesOutput),
                        lambda: True)
    try:
        voices.enable()
        voices.set_output(INTERFACE)
        sound = ResolvedSound(InstrumentSound(0, sampled="x.sfz"), Path("x.sfz"))
        voices.set_tracks({"bass": LiveTrack(sound, notes_of([40, 43]))})
        voices.set_active(True)
        qtbot.waitUntil(lambda: running_settings(RecordingVoicesOutput.instances) == [INTERFACE], timeout=5000)
        voices.set_output(SMALL_BUFFER)
        qtbot.waitUntil(lambda: running_settings(RecordingVoicesOutput.instances) == [SMALL_BUFFER], timeout=5000)
    finally:
        voices.shutdown()


class RecordingLiveOutput:
    def __init__(self) -> None:
        self.outputs: list[OutputSettings] = []

    def set_output(self, settings: OutputSettings) -> None:
        self.outputs.append(settings)


class AudioMpv(FakeMpv):
    def __init__(self) -> None:
        super().__init__()
        object.__setattr__(self, "audio_device_list", MPV_DEVICES)


def test_the_saved_output_and_each_change_reach_the_live_outputs_and_mpv(monkeypatch):
    monkeypatch.delenv(AUDIO_DEVICE_ENV)
    player = AudioMpv()
    controller = PlayerController(player)
    piano, voices = RecordingLiveOutput(), RecordingLiveOutput()
    controller.live_piano, controller.live_voices = piano, voices
    saved = OutputSettings("PulseAudio", "interface_sink", 512)
    controller.set_audio_output(saved)
    assert controller.track_mixer.output_settings == saved
    assert piano.outputs == voices.outputs == [saved]
    assert ("audio_device", "pulse/interface_sink") in player.assigned
    # Settings > Audio tried another output on the mixer and it opened: everything else follows.
    controller.track_mixer.output_settings = OutputSettings("JACK Audio Connection Kit", "system", 2048)
    controller.track_mixer.output_changed.emit(0.085, 2048)
    assert piano.outputs[-1] == voices.outputs[-1] == controller.track_mixer.output_settings
    assert player.assigned[-2:] == [("jack_port", "^system:"), ("audio_device", "jack")]
    # Another JACK client keeps mpv's "jack" device: its output is reloaded to connect to the new ports.
    controller.track_mixer.output_settings = OutputSettings("JACK Audio Connection Kit", "EVO8", 2048)
    controller.track_mixer.output_changed.emit(0.085, 2048)
    assert player.assigned[-2:] == [("jack_port", "^EVO8:"), ("audio_device", "jack")]
    assert player.commands[-1] == ("ao-reload",)
    controller.track_mixer.output_settings = OutputSettings()
    controller.track_mixer.output_changed.emit(0.021, 512)
    assert player.assigned[-1] == ("audio_device", "auto")


def test_the_tests_mpv_keeps_no_audio_output():
    player = AudioMpv()
    controller = PlayerController(player)
    controller.set_audio_output(INTERFACE)
    assert not [name for name, _value in player.assigned if name in ("audio_device", "jack_port")]


@pytest.mark.parametrize(("settings", "device", "port"), [
    (OutputSettings(), "auto", ""),
    (OutputSettings("ALSA", "pipewire", 0), "alsa/pipewire", ""),
    (OutputSettings("ALSA", "", 0), "alsa", ""),
    (OutputSettings("JACK Audio Connection Kit", "", 0), "jack", ""),
    (OutputSettings("JACK Audio Connection Kit", "Meters (2.1)", 0), "jack", r"^Meters \(2\.1\):"),
    (OutputSettings("PulseAudio", "interface_sink", 0), "pulse/interface_sink", ""),
    (OutputSettings("Windows WASAPI", "Interface", 0), "pulse/interface_sink", ""),
    (OutputSettings("MME", "Interf", 0), "pulse/interface_sink", ""),
    (OutputSettings("PulseAudio", "Default Sink", 0), "auto", ""),
])
def test_mpv_finds_the_same_output(settings, device, port):
    from zapada.audio.output_devices import mpv_audio_output

    wanted = mpv_audio_output(settings, MPV_DEVICES)
    assert (wanted.device, wanted.jack_port) == (device, port)
