"""Headless mpv: loads a generated video proxy, seeks, steps frames and reads time-pos."""
import pytest
from mix_work import make_video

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
