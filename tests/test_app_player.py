"""mpv headless: carga el proxy de una obra real (solo lectura), salta, avanza cuadros y lee time-pos. La carpeta con
obras reales sale de ZAPADA_TEST_WORKS; sin ella la prueba se omite."""
import json
import os
import time
from pathlib import Path

import pytest

from zapada.app.player.listening import build_mix_filter
from zapada.app.player.mpv_video import build_mpv_options, create_mpv

TEST_WORKS_VARIABLE = "ZAPADA_TEST_WORKS"


def find_real_proxy() -> Path | None:
    """El proxy de la primera obra de ZAPADA_TEST_WORKS que lo tenga en disco."""
    folder = os.environ.get(TEST_WORKS_VARIABLE)
    if not folder:
        return None
    for work_file in sorted(Path(folder).glob("*/Transcripcion/obra.json")):
        proxy = json.loads(work_file.read_text(encoding="utf-8")).get("proxy")
        if proxy and Path(proxy).is_file():
            return Path(proxy)
    return None


def test_mpv_no_carga_config_ni_scripts():
    opciones = build_mpv_options(headless=True)
    assert opciones["config"] is False and opciones["load_scripts"] is False
    assert opciones["vo"] == "null" and opciones["ao"] == "null"


def test_filtro_de_mezcla_usa_amix():
    assert "amix" in build_mix_filter(1, 2, 0.5)


@pytest.mark.skipif(find_real_proxy() is None, reason="ZAPADA_TEST_WORKS no apunta a una carpeta con obras que tengan proxy")
def test_mpv_headless_carga_salta_y_avanza_cuadros():
    proxy = str(find_real_proxy())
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
