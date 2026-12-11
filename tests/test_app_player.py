"""Headless mpv: loads a generated video proxy, seeks, steps frames and reads time-pos."""
from types import SimpleNamespace

import mpv
import pytest
from mix_work import make_video
from PySide6.QtWidgets import QApplication

from zapada.app.player.listening import build_mix_filter
from zapada.app.player.mpv_video import build_mpv_options, create_mpv

MPV_WAIT_SECONDS = 5


def test_mpv_loads_no_config_or_scripts():
    options = build_mpv_options(headless=True)
    assert options["config"] is False and options["load_scripts"] is False
    assert options["vo"] == "null" and options["ao"] == "null"


def test_the_mix_filter_uses_amix():
    assert "amix" in build_mix_filter(1, 2, 0.5)


def test_headless_mpv_loads_seeks_and_steps_frames(tmp_path):
    proxy = tmp_path / "proxy.mkv"
    make_video(proxy, 70.0)
    player = create_mpv(headless=True)
    try:
        player.loadfile(str(proxy))
        player.wait_for_property("duration", bool, timeout=15)
        # Each command is sent inside the wait so its effect cannot arrive before the wait is listening.
        with player.prepare_and_wait_for_event("playback_restart", timeout=MPV_WAIT_SECONDS):
            player.command("seek", 60.0, "absolute+exact")
        start = player.time_pos
        assert abs(start - 60.0) < 0.1
        with player.prepare_and_wait_for_property("time-pos", lambda position: position is not None and
                                                       position > start, timeout=MPV_WAIT_SECONDS):
            player.command("frame-step")
        with player.prepare_and_wait_for_property("time-pos", lambda position: position is not None and
                                                       abs(position - start) < 0.05, timeout=MPV_WAIT_SECONDS):
            player.command("frame-back-step")
        player.speed = 0.5
        player.pitch = 2 ** (3 / 12)
        assert abs(player.speed - 0.5) < 1e-6
    finally:
        player.terminate()


def test_a_seek_mpv_rejects_reaches_the_interface_as_an_error(qtbot):
    from zapada.app.player.controller import PlayerController
    player = create_mpv(headless=True)
    controller = PlayerController(player)
    try:
        with qtbot.waitSignal(controller.error_occurred, timeout=5000) as notice:
            controller.seek(5.0)
        assert "seek" in notice.args[0]
        assert controller.clock.now() == pytest.approx(5.0)
    finally:
        controller.shutdown()


class QueuedMpv:
    """mpv that keeps the observers and the async command replies, so a test delivers mpv's events in mpv's order."""

    def __init__(self) -> None:
        self.observers: dict[str, object] = {}
        self.event_callback = None
        self.replies: list = []

    def observe_property(self, name: str, callback) -> None:
        self.observers[name] = callback

    def register_event_callback(self, callback) -> None:
        self.event_callback = callback

    def command_async(self, *_command, callback=None) -> None:
        self.replies.append(callback)

    def reply(self, index: int, error: Exception | None = None) -> None:
        self.replies[index](error, None)

    def report_time(self, seconds: float) -> None:
        self.observers["time-pos"]("time-pos", seconds)

    def restart_playback(self) -> None:
        """As python-mpv does, the event is mpv's own memory: once the callback returns, mpv reuses it."""
        event = SimpleNamespace(event_id=SimpleNamespace(value=mpv.MpvEventID.PLAYBACK_RESTART))
        self.event_callback(event)
        event.event_id.value = mpv.MpvEventID.NONE


def delivered(controller, steps) -> list[float]:
    """The clock after each mpv event, once it reached the interface thread."""
    positions = []
    for step in steps:
        step()
        QApplication.processEvents()
        positions.append(round(controller.clock.now(), 3))
    return positions


def test_a_paused_seek_ignores_the_positions_mpv_reports_before_it_lands(qapp):
    """Two seeks in a row while paused: until mpv replies to the last one and restarts there, the time-pos it reports
    is where it was (or the first target), and the clock stays at the target instead of going back."""
    from zapada.app.player.controller import PlayerController
    player = QueuedMpv()
    controller = PlayerController(player)
    controller.seek(0.0)
    controller.seek(3.0)
    assert delivered(controller, [lambda: player.reply(0), lambda: player.report_time(0.0), player.restart_playback,
                                  lambda: player.report_time(0.0), lambda: player.reply(1),
                                  lambda: player.report_time(0.0), player.restart_playback,
                                  lambda: player.report_time(3.0), lambda: player.report_time(3.04)]) == [
        3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.04]


def test_after_a_failed_seek_the_clock_follows_mpv_again(qapp):
    from zapada.app.player.controller import PlayerController
    player = QueuedMpv()
    controller = PlayerController(player)
    controller.seek(5.0)
    assert delivered(controller, [lambda: player.report_time(1.0),
                                  lambda: player.reply(0, RuntimeError("seek failed")),
                                  lambda: player.report_time(1.0)]) == [5.0, 5.0, 1.0]
