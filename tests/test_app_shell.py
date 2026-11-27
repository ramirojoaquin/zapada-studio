"""Interfaz nueva: ajustes, paleta de comandos, idioma, barra lateral, escenario y transporte."""
import pytest
from PySide6.QtCore import QCoreApplication, QSettings

from piano_lab.app.clock import PlaybackClock
from piano_lab.app.command_palette import matches, score
from piano_lab.app.i18n import install_language
from piano_lab.app.settings import AppSettings
from piano_lab.app.shortcuts import SHORTCUTS, SHORTCUTS_BY_ID, tooltip_for


@pytest.fixture(autouse=True)
def ajustes_aislados(tmp_path):
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "config"))


def nuevos_ajustes(tmp_path):
    return AppSettings(QSettings(str(tmp_path / "ajustes.ini"), QSettings.Format.IniFormat))


def test_ajustes_por_defecto_en_ingles(tmp_path):
    ajustes = nuevos_ajustes(tmp_path)
    assert ajustes.language == "en"
    assert ajustes.default_source == "auto"
    assert ajustes.fullscreen_keyboard in ("below", "overlay", "hidden")


def test_ajustes_rechazan_valores_invalidos_y_recuerdan_la_obra(tmp_path):
    ajustes = nuevos_ajustes(tmp_path)
    ajustes.language = "xx"
    ajustes.default_lookahead = 99
    assert ajustes.language == "en"
    assert ajustes.default_lookahead <= 12
    obra = tmp_path / "obra"
    ajustes.set_work_state(obra, 42.5, 80)
    assert ajustes.work_position(obra) == pytest.approx(42.5)
    assert ajustes.work_speed(obra) == 80


def test_reinicio_pedido_vale_una_sola_vez(tmp_path):
    ajustes = nuevos_ajustes(tmp_path)
    assert not ajustes.take_reopen_request()
    ajustes.request_reopen()
    assert ajustes.take_reopen_request()
    assert not ajustes.take_reopen_request()


def test_paleta_busca_por_subsecuencia_y_prioriza_el_comienzo():
    assert matches("tsp", "Toggle spectrogram")
    assert not matches("xyz", "Play / pause")
    assert score("play", "Play / pause") < score("play", "Speed 100% display")


def test_atajos_unicos_y_tooltips_con_tecla():
    teclas = [tecla for spec in SHORTCUTS for tecla in spec.keys]
    assert len(teclas) == len(set(teclas))
    assert tooltip_for(SHORTCUTS_BY_ID["toggle_fullscreen"]).endswith("(F11)")


def test_traduccion_al_espanol_completa(qapp):
    assert install_language("es")
    try:
        assert QCoreApplication.translate("Shortcuts", "Play / pause") == "Reproducir / pausar"
        assert QCoreApplication.translate("Visualization", "Wheel: seek. Ctrl+wheel: change how much of the "
                                          "future is visible. Drag: scrub.").startswith("Rueda")
    finally:
        install_language("en")
    assert QCoreApplication.translate("Shortcuts", "Play / pause") == "Play / pause"


def test_barra_lateral_se_pliega_y_cambia_de_panel(qtbot):
    from PySide6.QtWidgets import QLabel
    from piano_lab.app.sidebar import Sidebar
    barra = Sidebar()
    qtbot.addWidget(barra)
    barra.add_page("markers", "ph.bookmarks", "Markers", QLabel("a"))
    barra.add_page("loops", "ph.repeat", "Loops", QLabel("b"))
    barra.show_page("loops")
    assert barra.current_page() == "loops"
    barra.set_collapsed(True, is_animated=False)
    assert barra.is_collapsed()
    barra.toggle()
    assert not barra.is_collapsed()


def test_escenario_ordena_las_partes_segun_la_vista(qtbot):
    from PySide6.QtWidgets import QWidget
    from piano_lab.app.stage import Stage
    escenario = Stage(QWidget(), PlaybackClock())
    qtbot.addWidget(escenario)
    assert escenario.ordered_parts() == ("video", "keyboard", "roll")
    escenario.set_roll_mode("falling")
    assert escenario.ordered_parts() == ("video", "roll", "keyboard")
    escenario.set_fullscreen(True, "hidden")
    assert not escenario.is_part_shown("roll") and not escenario.is_part_shown("keyboard")
    escenario.set_fullscreen(True, "below")
    assert escenario.is_part_shown("keyboard")


def test_transporte_muestra_transposicion_y_loop(qtbot):
    from piano_lab.app.transport import TransportBar, format_transpose
    barra = TransportBar(PlaybackClock())
    qtbot.addWidget(barra)
    assert format_transpose(2) == "+2" and format_transpose(-3) == "-3" and format_transpose(0) == "0"
    barra.set_loop(1.0, None)
    assert barra.loop_a_button.isChecked() and not barra.loop_b_button.isChecked()
    barra.set_loop(None, None)
    assert not barra.loop_clear_button.isEnabled()


def test_piano_roll_colorea_por_mano_y_si_no_usa_el_color_de_la_capa():
    from piano_lab.app import theme
    from piano_lab.app.keyboard import HAND_LEFT, HAND_RIGHT, HAND_UNKNOWN
    from piano_lab.app.piano_roll import note_color
    from PySide6.QtGui import QColor
    capa = QColor("#a78bfa")
    assert note_color(capa, HAND_RIGHT) == theme.RIGHT_HAND
    assert note_color(capa, HAND_LEFT) == theme.LEFT_HAND
    assert note_color(capa, HAND_UNKNOWN) == capa and note_color(capa, None) == capa


def test_panel_de_marcadores_vacio_muestra_estado_centrado_y_boton_principal(qtbot):
    from PySide6.QtWidgets import QPushButton
    from piano_lab.app.panels import MarkersPanel
    panel = MarkersPanel()
    qtbot.addWidget(panel)
    assert panel.list_area.is_empty_shown()
    agregar = next(boton for boton in panel.findChildren(QPushButton) if boton.text() == "Add here")
    assert agregar.property("variant") == "primary" and not agregar.icon().isNull()


def test_teclado_superpuesto_no_dibuja_teclas_en_reposo(qtbot):
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QImage
    from piano_lab.app.keyboard import KeyboardWidget
    teclado = KeyboardWidget()
    qtbot.addWidget(teclado)
    teclado.resize(QSize(880, 100))
    teclado.set_style("overlay")
    imagen = QImage(880, 100, QImage.Format.Format_ARGB32_Premultiplied)
    imagen.fill(0)
    teclado.render(imagen)
    negra = teclado.key_geometry().key(61)
    assert imagen.pixelColor(int(negra.center), 30).alpha() == 0
    assert imagen.pixelColor(int(teclado.key_geometry().key(60).center), 90).alpha() == 0
