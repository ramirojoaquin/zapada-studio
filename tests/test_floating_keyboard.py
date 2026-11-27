"""Teclado flotante en pantalla completa, velocidad en línea y botón de pantalla completa del video."""
import pytest
from PySide6.QtCore import QPointF, QSettings

from piano_lab.app.clock import PlaybackClock
from piano_lab.app.floating_keyboard import (MIN_HEIGHT, MIN_WIDTH, SCREEN_MARGIN, PanelRect, clamp_rect,
                                             default_rect, denormalize_rect, normalize_rect, resize_rect,
                                             snap_rect)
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
    assert rect.x == SCREEN_MARGIN and rect.bottom == pytest.approx(1080 - SCREEN_MARGIN)
    alto = clamp_rect(PanelRect(100, 100, 600, 590), 1920, 1080)
    assert alto.height <= 600 * 0.3


def test_iman_suave_a_bordes_y_centro():
    pegado = snap_rect(PanelRect(25, 300, 400, 80), 1920, 1080)
    assert pegado.x == SCREEN_MARGIN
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
    mas_ancho = resize_rect(rect, "r", QPointF(50, 0))
    assert mas_ancho.width == 650 and mas_ancho.x == 100
    aplastado = resize_rect(rect, "lt", QPointF(10000, 10000))
    assert aplastado.width == MIN_WIDTH and aplastado.height == MIN_HEIGHT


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
    from PySide6.QtWidgets import QWidget
    from piano_lab.app.stage import Stage
    escenario = Stage(QWidget(), PlaybackClock())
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
    from PySide6.QtWidgets import QWidget
    from piano_lab.app.stage import Stage
    escenario = Stage(QWidget(), PlaybackClock())
    qtbot.addWidget(escenario)
    escenario.show()
    qtbot.waitExposed(escenario)
    marco = escenario.video_frame
    marco.show_corner_button()
    assert marco.corner_button.isVisible() and marco.corner_timer.isActive()
    assert marco.corner_timer.interval() == 2500


def test_cabecera_del_panel_flotante_siempre_a_la_vista(qtbot):
    from PySide6.QtWidgets import QWidget
    from piano_lab.app.stage import Stage
    escenario = Stage(QWidget(), PlaybackClock())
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
