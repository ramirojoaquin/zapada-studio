"""Teclado flotante en pantalla completa, velocidad en línea y botón de pantalla completa del video."""
import pytest
from gpu_raster import video_stand_in
from PySide6.QtCore import QPointF, QSettings

from zapada.app.settings import AppSettings
from zapada.app.viewers.piano.floating_keyboard import (
    MIN_HEIGHT,
    MIN_WIDTH,
    SNAP_DISTANCE,
    PanelRect,
    clamp_rect,
    default_rect,
    denormalize_rect,
    normalize_rect,
    resize_rect,
    snap_rect,
)
from zapada.audio.playback_clock import PlaybackClock


@pytest.fixture(autouse=True)
def ajustes_aislados(tmp_path):
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "config"))


def test_posicion_por_defecto_centrada_arriba_del_teclado_del_video():
    rect = default_rect(2000, 1100, keyboard_top=800)
    assert rect.width == pytest.approx(1200)
    assert rect.x + rect.width / 2 == pytest.approx(1000)
    assert rect.bottom < 800


def test_el_panel_queda_dentro_de_la_pantalla_con_tamano_minimo():
    rect = clamp_rect(PanelRect(-500, 5000, 10, 10), 1920, 1080)
    assert rect.width == MIN_WIDTH and rect.height >= MIN_HEIGHT
    assert rect.x == 0 and rect.bottom == pytest.approx(1080)
    alto = clamp_rect(PanelRect(100, 100, 600, 590), 1920, 1080)
    assert alto.height <= 600 * 0.5


def test_el_panel_llega_de_borde_a_borde_de_la_pantalla():
    completo = clamp_rect(PanelRect(-30, 200, 5000, 150), 1920, 1080)
    assert (completo.x, completo.width, completo.right) == (0, 1920, 1920)
    alto = clamp_rect(PanelRect(0, 0, 1920, 5000), 1920, 1080)
    assert alto.height == pytest.approx(1920 * 0.5) and alto.bottom <= 1080


def test_iman_suave_a_bordes_y_centro():
    pegado = snap_rect(PanelRect(9, 300, 400, 80), 1920, 1080)
    assert pegado.x == 0
    derecha = snap_rect(PanelRect(1920 - 400 - 5, 300, 400, 80), 1920, 1080)
    assert derecha.right == 1920
    centrado = snap_rect(PanelRect((1920 - 400) / 2 + 7, 300, 400, 80), 1920, 1080)
    assert centrado.x == pytest.approx((1920 - 400) / 2)
    libre = snap_rect(PanelRect(300, 300, 400, 80), 1920, 1080)
    assert libre.x == 300 and libre.y == 300


def test_geometria_normalizada_ida_y_vuelta():
    rect = PanelRect(400, 200, 800, 120)
    valores = normalize_rect(rect, 2000, 1000)
    assert valores == pytest.approx((0.2, 0.2, 0.4, 0.12))
    vuelta = denormalize_rect(valores, 2000, 1000)
    assert (vuelta.x, vuelta.y, vuelta.width, vuelta.height) == pytest.approx((400, 200, 800, 120))


def test_redimensionar_no_invierte_el_panel():
    rect = PanelRect(100, 100, 600, 100)
    mas_ancho = resize_rect(rect, "r", QPointF(50, 0), 1920, 1080)
    assert mas_ancho.width == 650 and mas_ancho.x == 100
    aplastado = resize_rect(rect, "lt", QPointF(10000, 10000), 1920, 1080)
    assert aplastado.width == MIN_WIDTH and aplastado.height == MIN_HEIGHT


def test_redimensionar_llega_a_los_bordes_y_se_pega_a_ellos():
    rect = PanelRect(100, 100, 600, 100)
    izquierda = resize_rect(rect, "l", QPointF(-100 + SNAP_DISTANCE - 1, 0), 1920, 1080)
    assert izquierda.x == 0 and izquierda.right == 700
    derecha = resize_rect(rect, "r", QPointF(1220 - SNAP_DISTANCE + 1, 0), 1920, 1080)
    assert derecha.right == 1920
    afuera = resize_rect(rect, "lr", QPointF(-5000, 0), 1920, 1080)
    assert afuera.x == 0 and afuera.width >= MIN_WIDTH
    lleno = resize_rect(PanelRect(0, 100, 600, 100), "r", QPointF(9000, 0), 1920, 1080)
    assert (lleno.x, lleno.width) == (0, 1920)
    abajo = resize_rect(rect, "b", QPointF(0, 9000), 1920, 1080)
    assert abajo.bottom == 1080


def test_ajustes_guardan_la_geometria_del_teclado_flotante(tmp_path):
    ajustes = AppSettings(QSettings(str(tmp_path / "ajustes.ini"), QSettings.Format.IniFormat))
    assert ajustes.floating_keyboard_geometry is None
    assert ajustes.fullscreen_keyboard == "floating"
    ajustes.floating_keyboard_geometry = (0.1, 0.2, 0.6, 0.1)
    assert ajustes.floating_keyboard_geometry == pytest.approx((0.1, 0.2, 0.6, 0.1))
    ajustes.floating_keyboard_geometry = None
    assert ajustes.floating_keyboard_geometry is None
    ajustes.fullscreen_keyboard = "floating"
    assert ajustes.fullscreen_keyboard == "floating"


def test_velocidad_en_linea_vuelve_a_100_y_respeta_los_pasos(qtbot):
    from zapada.app.ui.controls import SpeedControl
    control = SpeedControl()
    qtbot.addWidget(control)
    pedidos = []
    control.speed_requested.connect(pedidos.append)
    control.set_speed(80)
    assert control.value_button.text() == "80%"
    control.value_button.click()
    control.plus_button.click()
    control.minus_button.click()
    control.slider.setValue(72)
    assert pedidos == [100, 85, 75, 70]
    assert control.speed() == 70
    control.set_speed(150)
    assert not control.plus_button.isEnabled() and control.minus_button.isEnabled()


def test_transporte_se_compacta_en_pantallas_angostas(qtbot):
    from zapada.app.player.transport import TransportBar
    barra = TransportBar(PlaybackClock())
    qtbot.addWidget(barra)
    barra.resize(2400, 64)
    barra.show()
    qtbot.waitExposed(barra)
    assert barra.compact_level == 0
    barra.resize(900, 64)
    qtbot.wait(10)
    assert barra.compact_level > 0
    assert barra.controls_row.minimumSize().width() <= 900 or barra.compact_level == 3


def test_transporte_se_compacta_si_un_rotulo_crece_sin_cambiar_el_ancho(qtbot):
    """El texto del loop agranda la fila sin un cambio de tamaño de la barra: igual se compacta y nada se pisa."""
    from zapada.app.player.transport import TransportBar
    barra = TransportBar(PlaybackClock())
    qtbot.addWidget(barra)
    barra.resize(2400, 64)
    barra.show()
    qtbot.waitExposed(barra)
    qtbot.wait(50)
    margenes = barra.layout().contentsMargins()
    barra.resize(barra._row_minimum_width() + margenes.left() + margenes.right() + 20, 64)
    qtbot.waitUntil(lambda: barra.width() < 2400)
    assert barra.compact_level == 0
    barra.set_loop(30.0, 38.0)
    disponible = barra.width() - margenes.left() - margenes.right()
    qtbot.waitUntil(lambda: barra.compact_level > 0, timeout=2000)
    assert barra._row_minimum_width() <= disponible
    assert barra.time_label.geometry().right() < barra.speed_control.geometry().left()


def test_teclado_flotante_solo_en_pantalla_completa_separada(qtbot):
    from zapada.app.work.stage import Stage
    escenario = Stage(video_stand_in(), PlaybackClock())
    qtbot.addWidget(escenario)
    assert escenario.floating_keyboard.isHidden()
    escenario.set_fullscreen(True, "floating")
    assert not escenario.floating_keyboard.isHidden()
    assert escenario.floating_keyboard.keyboard in escenario.note_keyboards()
    escenario.set_fullscreen(True, "overlay")
    assert escenario.floating_keyboard.isHidden()
    escenario.set_fullscreen(False, "floating")
    assert escenario.floating_keyboard.isHidden()


def test_boton_de_pantalla_completa_aparece_al_pasar_el_mouse(qtbot):
    from zapada.app.work.stage import Stage
    escenario = Stage(video_stand_in(), PlaybackClock())
    qtbot.addWidget(escenario)
    escenario.show()
    qtbot.waitExposed(escenario)
    marco = escenario.video_frame
    marco.show_corner_button()
    assert marco.corner_button.isVisible() and marco.corner_timer.isActive()
    assert marco.corner_timer.interval() == 2500


def test_cabecera_del_panel_flotante_siempre_a_la_vista(qtbot):
    from zapada.app.work.stage import Stage
    escenario = Stage(video_stand_in(), PlaybackClock())
    qtbot.addWidget(escenario)
    escenario.resize(1200, 700)
    escenario.show()
    qtbot.waitExposed(escenario)
    escenario.set_fullscreen(True, "floating")
    panel = escenario.floating_keyboard
    assert not panel.is_hovered
    assert panel.reset_button.isVisible() and panel.close_button.isVisible()


def test_control_del_teclado_en_la_barra_tiene_rotulo_y_no_se_compacta(qtbot):
    from zapada.app.player.transport import COMPACT_LEVELS, TransportBar
    barra = TransportBar(PlaybackClock())
    qtbot.addWidget(barra)
    barra.set_overlay(True)
    barra.set_keyboard_placement("floating")
    assert "Piano" in barra.keyboard_button.text()
    for nivel in range(COMPACT_LEVELS):
        barra.apply_compact_level(nivel)
        assert not barra.keyboard_button.isHidden()


def _escenario_pantalla_completa(qtbot, ancho=1920, alto=1080):
    from zapada.app.work.stage import Stage
    escenario = Stage(video_stand_in(), PlaybackClock())
    qtbot.addWidget(escenario)
    escenario.resize(ancho, alto)
    escenario.show()
    qtbot.waitExposed(escenario)
    escenario.set_fullscreen(True, "floating")
    return escenario


def test_las_teclas_del_panel_llegan_de_borde_a_borde_y_hasta_abajo(qtbot):
    escenario = _escenario_pantalla_completa(qtbot)
    panel = escenario.floating_keyboard
    panel.set_panel_rect(PanelRect(0.0, 100.0, float(escenario.video_frame.width()), 140.0))
    teclado = panel.keyboard.geometry()
    assert teclado.x() == 0 and teclado.width() == panel.width()
    assert teclado.bottom() == panel.height() - 1


def test_transporte_a_1920_en_pantalla_completa_muestra_velocidad_completa_y_chip(qtbot):
    from zapada.app.player.transport import TransportBar
    barra = TransportBar(PlaybackClock())
    qtbot.addWidget(barra)
    barra.set_keyboard_placement("floating")
    barra.set_overlay(True)
    barra.resize(1888, 90)
    barra.show()
    qtbot.waitExposed(barra)
    # Con los rótulos de las herramientas de tocar, a 1888 px solo el de grabar y el del afinador pasan a ícono.
    assert barra.compact_level <= 1
    assert barra.speed_control.slider.isVisible() and barra.speed_control.minus_button.isVisible()
    assert barra.speed_control.plus_button.isVisible() and barra.keyboard_button.isVisible()
    assert barra.keyboard_button.width() >= barra.keyboard_button.sizeHint().width()


def test_transporte_en_pantalla_completa_nunca_oculta_el_deslizador_de_velocidad(qtbot):
    from zapada.app.player.transport import COMPACT_LEVELS, TransportBar
    barra = TransportBar(PlaybackClock())
    qtbot.addWidget(barra)
    barra.set_overlay(True)
    for nivel in range(COMPACT_LEVELS):
        barra.apply_compact_level(nivel)
        assert not barra.speed_control.slider.isHidden()
    barra.set_overlay(False)
    barra.apply_compact_level(COMPACT_LEVELS - 1)
    assert barra.speed_control.slider.isHidden()


def test_transporte_recalcula_la_compactacion_al_cambiar_el_rotulo_del_chip(qtbot):
    from zapada.app.player.transport import TransportBar
    barra = TransportBar(PlaybackClock())
    qtbot.addWidget(barra)
    barra.set_overlay(True)
    barra.set_keyboard_placement("hidden")
    barra.show()
    barra.resize(1240, 90)
    qtbot.waitExposed(barra)
    barra.set_keyboard_placement("overlay")
    assert barra.controls_row.minimumSize().width() <= 1240 - 2 * 4 or barra.compact_level == 5
    nivel = barra.compact_level
    barra.compact_level_for(barra.width())
    assert barra.compact_level == nivel
