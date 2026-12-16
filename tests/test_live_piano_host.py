"""Live piano process: host commands, ending with the app, the real process with sfizz (without opening the audio
output) and the switch of the audio thread to realtime."""
from __future__ import annotations

import multiprocessing
import os
import sys
import threading
import time

import pytest

from zapada.audio.audio_output import make_thread_realtime
from zapada.audio.host_loop import PARENT_WATCH_SECONDS
from zapada.audio.live_piano_host import PianoHost, serve_piano
from zapada.audio.output_devices import OutputSettings
from zapada.audio.playback_clock import ClockState, PlaybackClock
from zapada.audio.sfizz_library import find_libsfizz
from zapada.audio.soundfont import find_piano_sfz
from zapada.errors import CodedError


class CountingSynth:
    def __init__(self) -> None:
        self.is_closed = False
        self.tuning_hz = 440.0

    def set_tuning_frequency(self, hertz: float) -> None:
        self.tuning_hz = hertz

    def send_note_on(self, _delay: int, _note: int, _velocity: int) -> None:
        pass

    def send_note_off(self, _delay: int, _note: int) -> None:
        pass

    def send_cc(self, _delay: int, _controller: int, _value: int) -> None:
        pass

    def render_block(self, _channels, _frames: int) -> None:
        pass

    def close(self) -> None:
        self.is_closed = True


class QuietOutput:
    opened: list[OutputSettings] = []

    def __init__(self, render, sample_rate: int, settings: OutputSettings) -> None:
        self.render = render
        self.settings = settings
        QuietOutput.opened.append(settings)
        self.latency = 0.0107
        self.scheduling = "SCHED_FIFO 70"
        self.blocks = 12
        self.underflows = 0
        self.is_running = False

    def start(self) -> None:
        self.is_running = True

    def stop(self) -> None:
        self.is_running = False


class BrokenOutput(QuietOutput):
    def start(self) -> None:
        raise CodedError("live-piano-device-failed", "no device")


def test_the_host_adopts_the_clock_and_opens_and_closes_the_output():
    synth = CountingSynth()
    host = PianoHost(synth, QuietOutput)
    state = ClockState(12.0, 100.0, 0.5, True)
    assert host.handle(("clock", state, 300.0)) is None
    assert host.clock.state() is state and host.clock.duration == 300.0
    assert host.handle(("open",)) == ("opened", 0.0107, "SCHED_FIFO 70")
    assert host.output.is_running
    assert host.handle(("open",)) == ("opened", 0.0107, "SCHED_FIFO 70")
    assert host.handle(("close",)) == ("closed", 12, 0)
    assert host.handle(("close",)) == ("closed", 0, 0)
    with pytest.raises(ValueError):
        host.handle(("fly",))
    host.close()
    assert synth.is_closed


def test_the_output_opens_on_the_chosen_device_and_reopens_when_it_changes():
    QuietOutput.opened = []
    host = PianoHost(CountingSynth(), QuietOutput)
    assert host.handle(("output", "JACK Audio Connection Kit", "system", 1024)) is None
    assert host.handle(("open",))[0] == "opened"
    assert host.output.settings == OutputSettings("JACK Audio Connection Kit", "system", 1024)
    assert host.handle(("output", "JACK Audio Connection Kit", "system", 1024)) is None
    assert host.handle(("output", "ALSA", "default", 256)) == ("opened", 0.0107, "SCHED_FIFO 70")
    assert [settings.buffer_frames for settings in QuietOutput.opened] == [1024, 256]
    assert host.output.is_running and host.output.settings == OutputSettings("ALSA", "default", 256)
    host.close()


def test_if_the_output_does_not_open_the_host_answers_the_error():
    host = PianoHost(CountingSynth(), BrokenOutput)
    reply = host.handle(("open",))
    assert reply[0] == "failed" and reply[1].code == "live-piano-device-failed"
    assert host.output is None


def serve_in_thread(parent_pid: int, loader, output=QuietOutput):
    app_end, piano_end = multiprocessing.Pipe()
    thread = threading.Thread(target=serve_piano, args=(piano_end, parent_pid, loader, output), daemon=True)
    thread.start()
    return app_end, thread


def test_the_host_ends_by_itself_if_the_app_is_no_longer_its_parent():
    synth = CountingSynth()
    app_end, thread = serve_in_thread(os.getppid() + 999_999, lambda: synth)
    assert app_end.recv()[0] == "ready"
    thread.join(PARENT_WATCH_SECONDS * 4)
    assert not thread.is_alive()
    assert synth.is_closed


def test_the_host_reports_if_the_piano_does_not_load():
    def missing():
        raise CodedError("live-piano-sfz-missing")

    app_end, thread = serve_in_thread(os.getppid(), missing)
    reply = app_end.recv()
    assert reply[0] == "failed" and reply[1].code == "live-piano-sfz-missing"
    thread.join(2)
    assert not thread.is_alive()


def test_the_host_answers_even_when_the_loader_fails_without_a_code():
    def broken():
        raise RuntimeError("sfizz exploded")

    app_end, thread = serve_in_thread(os.getppid(), broken)
    reply = app_end.recv()
    assert reply[0] == "failed" and reply[1].code == "live-piano-start-failed" and "exploded" in reply[1].detail
    thread.join(2)
    assert not thread.is_alive()


def test_the_host_serves_commands_until_shutdown():
    synth = CountingSynth()
    app_end, thread = serve_in_thread(os.getppid(), lambda: synth)
    assert app_end.recv()[0] == "ready"
    app_end.send(("gain", 0.5))
    app_end.send(("open",))
    assert app_end.recv() == ("opened", 0.0107, "SCHED_FIFO 70")
    app_end.send(("shutdown",))
    thread.join(2)
    assert not thread.is_alive() and synth.is_closed


def test_the_host_moves_the_a_of_the_piano_with_the_fine_tuning():
    synth = CountingSynth()
    host = PianoHost(synth, QuietOutput)
    host.handle(("tuning", 0.5))
    host.engine._apply_commands()
    assert synth.tuning_hz == pytest.approx(440.0 * 2 ** (0.5 / 12))


def test_the_clock_reports_each_new_state_and_the_duration():
    clock = PlaybackClock()
    received: list[tuple[ClockState, float]] = []
    clock.listener = lambda state, duration: received.append((state, duration))
    clock.duration = 90.0
    clock.set_speed(0.5)
    clock.jump(10.0)
    clock.set_playing(True)
    clock.observe(10.1)
    assert len(received) == 5
    assert received[-1][0] is clock.state() and received[-1][1] == 90.0
    assert received[1][0].speed == 0.5


@pytest.mark.skipif(find_libsfizz() is None or find_piano_sfz() is None, reason="needs libsfizz and the piano")
def test_the_real_process_loads_the_piano_and_ends_with_shutdown():
    from zapada.app.player.live_piano import start_piano_process

    connection, finish = start_piano_process()
    try:
        assert connection.poll(30)
        name, seconds, _resident = connection.recv()
        assert name == "ready" and seconds > 0
        connection.send(("transpose", 2))
        connection.send(("shutdown",))
        began = time.monotonic()
        finish(5.0)
        assert time.monotonic() - began < 5.0
        with pytest.raises(EOFError):
            connection.recv()
    finally:
        connection.close()


def has_realtime_priority() -> bool:
    """Only Linux allows SCHED_FIFO with the user's RLIMIT_RTPRIO limit (audio group)."""
    if sys.platform != "linux":
        return False
    import resource

    return resource.getrlimit(resource.RLIMIT_RTPRIO)[0] >= 70


@pytest.mark.skipif(not has_realtime_priority(), reason="the user has no RLIMIT_RTPRIO")
def test_a_thread_switches_to_realtime():
    thread_id: list[int] = []
    release = threading.Event()

    def wait() -> None:
        thread_id.append(threading.get_native_id())
        release.wait(5)

    thread = threading.Thread(target=wait)
    thread.start()
    while not thread_id:
        time.sleep(0.01)
    try:
        assert make_thread_realtime(thread_id[0]) == "SCHED_FIFO 70"
        assert os.sched_getscheduler(thread_id[0]) == os.SCHED_FIFO
    finally:
        release.set()
        thread.join()
