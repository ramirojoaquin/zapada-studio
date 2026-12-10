"""mpv headless: carga un proxy de video generado, salta, avanza cuadros y lee time-pos."""
import pytest
from mix_work import make_video

from zapada.app.player.listening import build_mix_filter
from zapada.app.player.mpv_video import build_mpv_options, create_mpv

MPV_WAIT_SECONDS = 5


def test_mpv_no_carga_config_ni_scripts():
    opciones = build_mpv_options(headless=True)
    assert opciones["config"] is False and opciones["load_scripts"] is False
    assert opciones["vo"] == "null" and opciones["ao"] == "null"


def test_filtro_de_mezcla_usa_amix():
    assert "amix" in build_mix_filter(1, 2, 0.5)


def test_mpv_headless_carga_salta_y_avanza_cuadros(tmp_path):
    proxy = tmp_path / "proxy.mkv"
    make_video(proxy, 70.0)
    reproductor = create_mpv(headless=True)
    try:
        reproductor.loadfile(str(proxy))
        reproductor.wait_for_property("duration", bool, timeout=15)
        # Each command is sent inside the wait so its effect cannot arrive before the wait is listening.
        with reproductor.prepare_and_wait_for_event("playback_restart", timeout=MPV_WAIT_SECONDS):
            reproductor.command("seek", 60.0, "absolute+exact")
        inicio = reproductor.time_pos
        assert abs(inicio - 60.0) < 0.1
        with reproductor.prepare_and_wait_for_property("time-pos", lambda position: position is not None and
                                                       position > inicio, timeout=MPV_WAIT_SECONDS):
            reproductor.command("frame-step")
        with reproductor.prepare_and_wait_for_property("time-pos", lambda position: position is not None and
                                                       abs(position - inicio) < 0.05, timeout=MPV_WAIT_SECONDS):
            reproductor.command("frame-back-step")
        reproductor.speed = 0.5
        reproductor.pitch = 2 ** (3 / 12)
        assert abs(reproductor.speed - 0.5) < 1e-6
    finally:
        reproductor.terminate()


def test_un_salto_que_mpv_rechaza_llega_como_error_a_la_interfaz(qtbot):
    from zapada.app.player.controller import PlayerController
    reproductor = create_mpv(headless=True)
    controlador = PlayerController(reproductor)
    try:
        with qtbot.waitSignal(controlador.error_occurred, timeout=5000) as aviso:
            controlador.seek(5.0)
        assert "seek" in aviso.args[0]
        assert controlador.clock.now() == pytest.approx(5.0)
    finally:
        controlador.shutdown()
