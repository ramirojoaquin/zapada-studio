"""Teclado flotante en pantalla completa, velocidad en línea y botón de pantalla completa del video."""
import pytest
from PySide6.QtCore import QPointF, QSettings

from gpu_raster import video_stand_in
from piano_lab.app.clock import PlaybackClock
from piano_lab.app.floating_keyboard import (MIN_HEIGHT, MIN_WIDTH, SNAP_DISTANCE, PanelRect, aligned_rect,
                                             clamp_rect, default_rect, denormalize_rect, normalize_rect,
                                             resize_rect, snap_rect)
from piano_lab.app.key_geometry import KeyboardCalibration, VideoRect, build_geometry, fit_video_rect
from piano_lab.app.settings import AppSettings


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


def test_rect_alineado_ocupa_todo_el_ancho_y_conserva_altura_y_alto():
    libre = PanelRect(300, 400, 800, 120)
    alineado = aligned_rect(libre, 1920, 1080)
    assert (alineado.x, alineado.width, alineado.y, alineado.height) == (0, 1920, 400, 120)
    sin_lugar = aligned_rect(PanelRect(300, 5000, 800, 120), 1920, 1080)
    assert sin_lugar.bottom == 1080
    por_omision = default_rect(1920, 1080, keyboard_top=800, is_full_width=True)
    assert (por_omision.x, por_omision.width) == (0, 1920) and por_omision.bottom < 800


def test_ajustes_guardan_la_geometria_del_teclado_flotante(tmp_path):
    ajustes = AppSettings(QSettings(str(tmp_path / "ajustes.ini"), QSettings.Format.IniFormat))
    assert ajustes.floating_keyboard_geometry is None
    assert ajustes.fullscreen_keyboard == "floating"
    assert ajustes.floating_keyboard_aligned is False
    ajustes.floating_keyboard_aligned = True
    assert ajustes.floating_keyboard_aligned is True
    ajustes.floating_keyboard_geometry = (0.1, 0.2, 0.6, 0.1)
    assert ajustes.floating_keyboard_geometry == pytest.approx((0.1, 0.2, 0.6, 0.1))
    ajustes.floating_keyboard_geometry = None
    assert ajustes.floating_keyboard_geometry is None
    ajustes.fullscreen_keyboard = "floating"
    assert ajustes.fullscreen_keyboard == "floating"


def test_velocidad_en_linea_vuelve_a_100_y_respeta_los_pasos(qtbot):
    from piano_lab.app.controls import SpeedControl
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
    from piano_lab.app.transport import TransportBar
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


def test_teclado_flotante_solo_en_pantalla_completa_separada(qtbot):
    from piano_lab.app.stage import Stage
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
    from piano_lab.app.stage import Stage
    escenario = Stage(video_stand_in(), PlaybackClock())
    qtbot.addWidget(escenario)
    escenario.show()
    qtbot.waitExposed(escenario)
    marco = escenario.video_frame
    marco.show_corner_button()
    assert marco.corner_button.isVisible() and marco.corner_timer.isActive()
    assert marco.corner_timer.interval() == 2500


def test_cabecera_del_panel_flotante_siempre_a_la_vista(qtbot):
    from piano_lab.app.stage import Stage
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
    from piano_lab.app.transport import COMPACT_LEVELS, TransportBar
    barra = TransportBar(PlaybackClock())
    qtbot.addWidget(barra)
    barra.set_overlay(True)
    barra.set_keyboard_placement("floating")
    assert "Piano" in barra.keyboard_button.text()
    for nivel in range(COMPACT_LEVELS):
        barra._apply_compact_level(nivel)
        assert not barra.keyboard_button.isHidden()


CALIBRACION = KeyboardCalibration(frame_width=1920, frame_height=1080, line_y=490, first_white_pitch=21,
                                  first_white_center_x=3.4, white_key_step=37.35)


def _escenario_pantalla_completa(qtbot, ancho=1920, alto=1080):
    from piano_lab.app.stage import Stage
    escenario = Stage(video_stand_in(), PlaybackClock())
    qtbot.addWidget(escenario)
    escenario.resize(ancho, alto)
    escenario.show()
    qtbot.waitExposed(escenario)
    escenario.set_fullscreen(True, "floating")
    return escenario


def test_alinear_calza_las_teclas_del_panel_con_las_del_video(qtbot):
    escenario = _escenario_pantalla_completa(qtbot)
    marco, panel = escenario.video_frame, escenario.floating_keyboard
    escenario.set_calibration(CALIBRACION, None)
    escenario.set_floating_aligned(True)
    rect = panel.panel_rect()
    assert (rect.x, rect.width) == (0, marco.width())
    assert panel.keyboard.x() == 0 and panel.keyboard.width() == marco.width()
    assert panel.keyboard.geometry_mode() == "aligned" and panel.align_button.isChecked()
    geometria = panel.keyboard.key_geometry()
    rect = fit_video_rect(marco.width(), marco.height(), 1920, 1080)
    video = build_geometry("aligned", marco.width(), CALIBRACION, None, VideoRect(rect.x, 0.0, rect.width, 0.0))
    for pitch in (21, 40, 60, 84, 108):
        tecla, referencia = geometria.key(pitch), video.key(pitch)
        assert tecla.x == pytest.approx(referencia.x) and tecla.width == pytest.approx(referencia.width)


@pytest.mark.parametrize("is_aligned", [False, True])
def test_las_teclas_del_panel_llegan_de_borde_a_borde_y_hasta_abajo(qtbot, is_aligned):
    escenario = _escenario_pantalla_completa(qtbot)
    panel = escenario.floating_keyboard
    escenario.set_calibration(CALIBRACION, None)
    escenario.set_floating_aligned(is_aligned)
    panel.set_panel_rect(PanelRect(0.0, 100.0, float(escenario.video_frame.width()), 140.0))
    teclado = panel.keyboard.geometry()
    assert panel.is_aligned is is_aligned
    assert teclado.x() == 0 and teclado.width() == panel.width()
    assert teclado.bottom() == panel.height() - 1


def test_teclas_que_se_salen_del_cuadro_quedan_cortadas_en_el_panel_alineado():
    geometria = build_geometry("aligned", 1920, CALIBRACION, None, VideoRect(0.0, 0.0, 1920.0, 0.0))
    # El paso de 37.35 px hace que las 88 teclas midan más que el cuadro: Do8 termina pasada la pantalla.
    assert geometria.key(21).x < 0 or geometria.key(21).width < CALIBRACION.white_key_step
    assert geometria.key(108).right >= 1920 - 1
    assert geometria.key(60).width == pytest.approx(CALIBRACION.white_key_step)


def test_alinear_solo_permite_mover_en_vertical_y_desalinear_vuelve_al_lugar_libre(qtbot):
    escenario = _escenario_pantalla_completa(qtbot)
    panel = escenario.floating_keyboard
    escenario.set_calibration(CALIBRACION, None)
    escenario.set_floating_geometry((0.2, 0.3, 0.5, 0.1))
    libre = panel.panel_rect()
    escenario.set_floating_aligned(True)
    assert panel.edges_at(panel.rect().topLeft()) == "t" and panel.edges_at(panel.rect().center()) == "move"
    assert "l" not in panel.edges_at(panel.rect().bottomLeft())
    confirmados = []
    escenario.floating_geometry_changed.connect(confirmados.append)
    panel.geometry_committed.emit((0.0, 0.5, 1.0, 0.12))
    x, y, ancho, alto = confirmados[-1]
    assert (x, ancho) == pytest.approx((0.2, 0.5)) and (y, alto) == pytest.approx((0.5, 0.12))
    escenario.set_floating_aligned(False)
    desalineado = panel.panel_rect()
    assert desalineado.x == libre.x and desalineado.width == libre.width
    assert panel.keyboard.geometry_mode() == "full" and not panel.align_button.isChecked()


def test_alinear_sin_calibracion_queda_apagado_y_explica_por_que(qtbot):
    escenario = _escenario_pantalla_completa(qtbot)
    panel = escenario.floating_keyboard
    escenario.set_calibration(None, (1920, 1080))
    assert not panel.align_button.isEnabled() and not panel.align_action.isEnabled()
    assert "calibration" in panel.align_button.toolTip()
    escenario.set_floating_aligned(True)
    assert not panel.is_aligned and panel.keyboard.geometry_mode() == "full"
    escenario.set_calibration(CALIBRACION, None)
    assert panel.align_button.isEnabled() and panel.is_aligned


def test_el_menu_y_el_boton_alinean_y_avisan_para_guardar(qtbot):
    escenario = _escenario_pantalla_completa(qtbot)
    panel = escenario.floating_keyboard
    escenario.set_calibration(CALIBRACION, None)
    avisos = []
    escenario.floating_aligned_changed.connect(avisos.append)
    panel.align_button.click()
    panel.align_action.trigger()
    assert avisos == [True, False]
    assert not panel.is_aligned


def test_transporte_a_1920_en_pantalla_completa_muestra_velocidad_completa_y_chip(qtbot):
    from piano_lab.app.transport import TransportBar
    barra = TransportBar(PlaybackClock())
    qtbot.addWidget(barra)
    barra.set_keyboard_placement("floating")
    barra.set_overlay(True)
    barra.resize(1888, 90)
    barra.show()
    qtbot.waitExposed(barra)
    assert barra.compact_level == 0
    assert barra.speed_control.slider.isVisible() and barra.speed_control.minus_button.isVisible()
    assert barra.speed_control.plus_button.isVisible() and barra.keyboard_button.isVisible()
    assert barra.keyboard_button.width() >= barra.keyboard_button.sizeHint().width()


def test_transporte_en_pantalla_completa_nunca_oculta_el_deslizador_de_velocidad(qtbot):
    from piano_lab.app.transport import COMPACT_LEVELS, TransportBar
    barra = TransportBar(PlaybackClock())
    qtbot.addWidget(barra)
    barra.set_overlay(True)
    for nivel in range(COMPACT_LEVELS):
        barra._apply_compact_level(nivel)
        assert not barra.speed_control.slider.isHidden()
    barra.set_overlay(False)
    barra._apply_compact_level(COMPACT_LEVELS - 1)
    assert barra.speed_control.slider.isHidden()


def test_transporte_recalcula_la_compactacion_al_cambiar_el_rotulo_del_chip(qtbot):
    from piano_lab.app.transport import TransportBar
    barra = TransportBar(PlaybackClock())
    qtbot.addWidget(barra)
    barra.set_overlay(True)
    barra.set_keyboard_placement("hidden")
    barra.show()
    barra.resize(1200, 90)
    qtbot.waitExposed(barra)
    barra.set_keyboard_placement("overlay")
    assert barra.controls_row.minimumSize().width() <= 1200 - 2 * 4 or barra.compact_level == 5
    nivel = barra.compact_level
    barra.compact_level_for(barra.width())
    assert barra.compact_level == nivel
