"""mpv headless: carga el proxy de la obra Chopin (solo lectura), salta, avanza cuadros y lee time-pos."""
import time
from pathlib import Path

import pytest

from piano_lab.app.player import build_mix_filter, build_mpv_options, create_mpv

CHOPIN = Path("~/projects/Chopin - Balada 1/Transcripcion/obra.json")


def test_mpv_no_carga_config_ni_scripts():
    opciones = build_mpv_options(headless=True)
    assert opciones["config"] is False and opciones["load_scripts"] is False
    assert opciones["vo"] == "null" and opciones["ao"] == "null"


def test_filtro_de_mezcla_usa_amix():
    assert "amix" in build_mix_filter(1, 2, 0.5)


@pytest.mark.skipif(not CHOPIN.is_file(), reason="no está la obra de ejemplo")
def test_mpv_headless_carga_salta_y_avanza_cuadros():
    import json

    proxy = json.loads(CHOPIN.read_text())["proxy"]
    if not Path(proxy).is_file():
        pytest.skip("no está el proxy")
    reproductor = create_mpv(headless=True)
    try:
        reproductor.loadfile(proxy)
        reproductor.wait_for_property("duration", bool, timeout=15)
        reproductor.command("seek", 60.0, "absolute+exact")
        time.sleep(0.5)
        inicio = reproductor.time_pos
        assert abs(inicio - 60.0) < 0.1
        reproductor.command("frame-step")
        time.sleep(0.3)
        assert reproductor.time_pos > inicio
        reproductor.command("frame-back-step")
        time.sleep(0.3)
        assert abs(reproductor.time_pos - inicio) < 0.05
        reproductor.speed = 0.5
        reproductor.pitch = 2 ** (3 / 12)
        assert abs(reproductor.speed - 0.5) < 1e-6
    finally:
        reproductor.terminate()


def test_un_salto_que_mpv_rechaza_llega_como_error_a_la_interfaz(qtbot):
    from piano_lab.app.player import PlayerController
    reproductor = create_mpv(headless=True)
    controlador = PlayerController(reproductor)
    try:
        with qtbot.waitSignal(controlador.error_occurred, timeout=5000) as aviso:
            controlador.seek(5.0)
        assert "seek" in aviso.args[0]
        assert controlador.clock.now() == pytest.approx(5.0)
    finally:
        controlador.shutdown()
