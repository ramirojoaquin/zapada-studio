"""Mixer process: commands, position and level reports, proxy and shutdown, with the null output (no sound card)."""
import multiprocessing
import os
import threading
import time

import pytest
from mix_work import RATE, make_mix_work

from zapada.audio.audio_output import NullStream
from zapada.audio.host_loop import PARENT_WATCH_SECONDS
from zapada.audio.mix_host import REPORT_INTERVAL_SECONDS, MixHost, serve_mix
from zapada.audio.output_devices import OutputSettings
from zapada.errors import CodedError
from zapada.separation.stems import read_manifest


def stem_paths_of(paths) -> dict[str, str]:
    manifest = read_manifest(paths.stems_manifest_file)
    return {stem.name: str(paths.stems_dir / stem.file) for stem in manifest.stems}


@pytest.fixture
def host(tmp_path):
    paths = make_mix_work(tmp_path / "work", seconds=4.0)
    host = MixHost()
    reply = host.handle(("load", stem_paths_of(paths), RATE, {"vocals": 1.0, "bass": 0.0, "guitar": 1.0},
                         (1.0, 0, False)))
    assert reply == ("loaded", pytest.approx(4.0))
    yield host
    host.close()


def wait_for_report(host: MixHost, timeout: float = 2.0) -> tuple:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        report = host.report(time.monotonic())
        if report is not None:
            return report
        time.sleep(0.01)
    raise AssertionError("the mixer did not report the position")


def wait_for_position(host: MixHost, timeout: float = 2.0) -> tuple:
    """The next position report: on a slow runner the output may also report underflows in between, which this
    skips."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        report = wait_for_report(host, max(deadline - time.monotonic(), 0.01))
        if report[0] == "position":
            return report
    raise AssertionError("the mixer did not report a position")


def test_orders_before_loading_are_ignored():
    assert MixHost().handle(("play", True)) is None


def test_unknown_order_is_an_error(host):
    with pytest.raises(ValueError):
        host.handle(("dance",))


def test_a_jump_with_nothing_loaded_still_counts_as_received():
    host = MixHost()
    assert host.handle(("seek", 1.0, False)) is None
    assert host.seeks_received == 1


def test_loading_an_unreadable_track_fails_with_its_code(tmp_path):
    reply = MixHost().handle(("load", {"vocals": str(tmp_path / "missing.wav")}, RATE, {}, (1.0, 0, False)))
    assert reply[0] == "failed" and reply[1].code == "mix-stem-unreadable"


def test_playing_reports_the_heard_position_and_the_levels(host):
    assert host.handle(("open",))[0] == "opened"
    host.handle(("seek", 1.0, False))
    started = time.monotonic()
    host.handle(("play", True))
    time.sleep(0.3)  # let it sound for a while, so the levels have something to measure
    name, seconds, stamp, levels, master, seeks_received = wait_for_position(host)
    assert name == "position" and seeks_received == 1
    assert seconds == pytest.approx(1.0 + (stamp - started), abs=0.15)
    assert max(levels["vocals"]) > 0.05 and levels["bass"] == (0.0, 0.0)
    assert max(master) > 0.05
    assert host.handle(("close",))[0] == "closed"


def test_no_report_while_paused_or_holding(host):
    host.handle(("open",))
    host.handle(("seek", 1.0, True))
    host.handle(("play", True))
    time.sleep(0.1)
    assert host.report(time.monotonic()) is None
    host.handle(("hold", False))
    assert wait_for_report(host)[0] == "position"
    host.handle(("play", False))
    time.sleep(0.05)
    assert host.report(time.monotonic() + 1.0) is None


def test_only_one_stretcher_is_open_at_a_time(host, tmp_path, open_stretcher_count):
    host.handle(("open",))
    host.handle(("play", True))
    for speed in (0.8, 0.6, 1.2):
        host.handle(("audio", speed, 0, False))
    host.handle(("proxy", None, 1.0))
    time.sleep(0.1)
    host.report(time.monotonic())
    assert open_stretcher_count() == 1


def test_switching_to_a_proxy_keeps_the_position(host, tmp_path, open_stretcher_count):
    from mix_work import write_tone

    proxy = tmp_path / "proxy.wav"
    write_tone(proxy, 440.0, 4.0 / 0.8)
    host.handle(("open",))
    host.handle(("audio", 0.8, 0, False))
    host.handle(("seek", 2.0, False))
    reply = host.handle(("proxy", str(proxy), 0.8))
    assert reply is None
    assert host.output.media_frame() == pytest.approx(2.0 * RATE, abs=2)
    host.handle(("play", True))
    time.sleep(0.2)
    _name, seconds, _stamp, levels, _master, _seeks = wait_for_position(host)
    assert seconds > 2.0 and not any(any(pair) for pair in levels.values())
    host.handle(("proxy", None, 1.0))
    host.report(time.monotonic())
    assert open_stretcher_count() == 1


def test_serve_answers_through_the_pipe_and_ends_on_shutdown(tmp_path, open_stretcher_count):
    paths = make_mix_work(tmp_path / "work", seconds=2.0)
    app_end, mixer_end = multiprocessing.Pipe()
    thread = threading.Thread(target=serve_mix, args=(mixer_end, os.getppid(), MixHost()), daemon=True)
    thread.start()
    app_end.send(("load", stem_paths_of(paths), RATE, {"vocals": 1.0}, (1.0, 0, False)))
    assert app_end.poll(5) and app_end.recv()[0] == "loaded"
    app_end.send(("open",))
    assert app_end.poll(5) and app_end.recv()[0] == "opened"
    app_end.send(("play", True))
    assert app_end.poll(5) and app_end.recv()[0] == "position"
    app_end.send(("shutdown",))
    thread.join(5)
    assert not thread.is_alive()
    assert open_stretcher_count() == 0


def test_a_panned_track_sounds_on_one_channel_in_the_levels(host):
    host.handle(("gains", {"vocals": 1.0, "bass": 0.0, "guitar": 0.0}, {}, {"vocals": -1.0}))
    host.handle(("open",))
    host.handle(("play", True))
    time.sleep(0.3)
    wait_for_position(host)
    time.sleep(0.2)
    _name, _seconds, _stamp, levels, master, _seeks = wait_for_position(host)
    left, right = levels["vocals"]
    assert left > 0.05 and right == pytest.approx(0.0, abs=1e-6)
    assert master[0] > 0.05 and master[1] == pytest.approx(0.0, abs=1e-6)
    host.handle(("close",))


def test_count_in_plays_the_clicks_and_then_reports_counted_in(host):
    host.handle(("open",))
    host.handle(("click_grid", [0.0, 0.1, 0.2, 0.3], [True, False, False, False]))
    host.handle(("click", True, 0.8))
    host.handle(("seek", 0.0, False))
    host.handle(("count_in", 1))
    deadline = time.monotonic() + 3.0
    report = None
    while time.monotonic() < deadline and report != ("counted_in",):
        report = host.report(time.monotonic())
        time.sleep(0.01)
    assert report == ("counted_in",)


def test_count_in_without_a_grid_starts_playing_at_once(host):
    host.handle(("open",))
    host.handle(("seek", 0.0, False))
    host.handle(("count_in", 2))
    assert wait_for_report(host)[0] in ("counted_in", "position")


def test_the_click_settings_survive_loading_another_work(host, tmp_path):
    host.handle(("click", True, 0.6))
    other = make_mix_work(tmp_path / "other", seconds=2.0)
    assert host.handle(("load", stem_paths_of(other), RATE, {"vocals": 1.0}, (1.0, 0, False)))[0] == "loaded"
    assert host.output.click.is_enabled and host.output.click.gain == pytest.approx(0.6)


def test_the_service_loop_waits_long_while_no_output_is_open(host):
    assert host.poll_seconds() == PARENT_WATCH_SECONDS
    host.handle(("open",))
    assert host.poll_seconds() == pytest.approx(REPORT_INTERVAL_SECONDS / 2)
    host.handle(("close",))
    assert host.poll_seconds() == PARENT_WATCH_SECONDS
    assert MixHost().poll_seconds() == PARENT_WATCH_SECONDS


def test_the_output_settings_are_tried_before_loading_and_kept_for_the_next_output(tmp_path):
    opened: list[dict] = []

    def factory(settings=None, **options):
        opened.append({"settings": settings, **options})
        return NullStream(**options)

    host = MixHost(stream_factory=factory)
    reply = host.handle(("output", "ALSA", "", 1024))
    assert reply == ("output", pytest.approx(2 * 1024 / 48_000), 1024, "")
    assert opened[-1]["blocksize"] == 1024 and opened[-1]["settings"] == OutputSettings("ALSA", "", 1024)
    paths = make_mix_work(tmp_path / "work", seconds=2.0)
    host.handle(("load", stem_paths_of(paths), RATE, {"vocals": 1.0}, (1.0, 0, False)))
    assert host.handle(("open",))[0] == "opened"
    assert opened[-1]["blocksize"] == 1024 and opened[-1]["latency"] == pytest.approx(2 * 1024 / RATE)
    host.close()


def test_an_output_that_does_not_open_keeps_the_previous_one_and_says_so(host):
    def refusing(settings=None, **options):
        if settings.device == "Gone":
            raise CodedError("mix-device-failed", "Invalid device")
        return NullStream(**options)

    host._stream_factory = refusing
    host.output._stream_factory = refusing
    host.handle(("open",))
    reply = host.handle(("output", "ALSA", "Gone", 256))
    assert reply[0] == "output_failed" and reply[1].code == "audio-output-failed"
    assert reply[1].detail == "Invalid device" and reply[2] == ("", "", 0)
    assert host.output.is_open and host.output.settings == OutputSettings()


def test_new_underflows_are_reported_while_it_sounds(host):
    host.handle(("play", True))
    host.handle(("open",))
    host.output.underflows += 3
    assert wait_for_report(host) == ("underflows", 3)
    assert wait_for_report(host)[0] == "position"
