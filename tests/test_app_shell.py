"""Interfaz nueva: ajustes, paleta de comandos, idioma, barra lateral, escenario y transporte."""
import pytest
from gpu_raster import video_stand_in
from PySide6.QtCore import QCoreApplication, QSettings

from zapada.app.dialogs.command_palette import matches, score
from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.shortcuts import SHORTCUTS, SHORTCUTS_BY_ID, tooltip_for
from zapada.audio.playback_clock import PlaybackClock


@pytest.fixture(autouse=True)
def ajustes_aislados(tmp_path):
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "config"))


def nuevos_ajustes(tmp_path):
    return AppSettings(QSettings(str(tmp_path / "ajustes.ini"), QSettings.Format.IniFormat))


def test_ajustes_por_defecto_en_ingles(tmp_path):
    ajustes = nuevos_ajustes(tmp_path)
    assert ajustes.language == "en"
    assert ajustes.default_source == "auto"
    assert ajustes.fullscreen_keyboard == "floating"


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
        help_text = QCoreApplication.translate("Visualization", "Wheel: seek. Ctrl+wheel: change how much of the "
                                               "future is visible. Drag: scrub. Click: select a note. Shift+click: "
                                               "add or remove. Ctrl+drag: select a box. Right click: change hand.")
        assert help_text.startswith("Rueda")
    finally:
        install_language("en")
    assert QCoreApplication.translate("Shortcuts", "Play / pause") == "Play / pause"


def test_barra_lateral_se_pliega_y_cambia_de_panel(qtbot):
    from PySide6.QtWidgets import QLabel

    from zapada.app.work.sidebar import Sidebar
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
    from zapada.app.work.stage import Stage
    escenario = Stage(video_stand_in(), PlaybackClock())
    qtbot.addWidget(escenario)
    pieces = escenario._piano_widgets
    splitter = escenario.piano_splitter
    assert [splitter.indexOf(pieces[name]) for name in ("keyboard", "roll")] == [0, 1]
    escenario.set_roll_mode("falling")
    assert [splitter.indexOf(pieces[name]) for name in ("keyboard", "roll")] == [1, 0]
    assert escenario.shown_viewers() == ("piano",) and not escenario.is_viewer_shown("staff")
    assert escenario.roll_toolbar.view_mode.button("scroll") is not None
    escenario.set_fullscreen(True, "hidden")
    assert not escenario.is_part_shown("roll") and not escenario.is_part_shown("keyboard")
    escenario.set_fullscreen(True, "below")
    assert escenario.is_part_shown("keyboard")


def test_transporte_muestra_transposicion_y_loop(qtbot):
    from zapada.app.player.transport import TransportBar, format_transpose
    barra = TransportBar(PlaybackClock())
    qtbot.addWidget(barra)
    assert format_transpose(2) == "+2" and format_transpose(-3) == "-3" and format_transpose(0) == "0"
    barra.set_loop(1.0, None)
    assert barra.loop_a_button.isChecked() and not barra.loop_b_button.isChecked()
    barra.set_loop(None, None)
    assert not barra.loop_clear_button.isEnabled()


def test_piano_roll_colorea_por_mano_y_si_no_usa_el_color_de_la_capa():
    import numpy as np
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor

    from zapada.app.ui import theme
    from zapada.app.viewers.note_index import HAND_LEFT, HAND_RIGHT, HAND_UNKNOWN, VisibleNotes
    from zapada.app.viewers.roll_lane import UNKNOWN_VELOCITY_ALPHA, build_roll_notes
    capa = QColor("#af95df")
    visibles = VisibleNotes(np.array([1.0, 1.0, 1.0, 2.0]), np.array([2.0, 2.0, 2.0, 2.5]), np.array([60, 62, 64, 65]),
                            np.array([127, 127, 127, 0]))
    manos = np.array([HAND_RIGHT, HAND_LEFT, HAND_UNKNOWN, HAND_UNKNOWN])
    plot = QRectF(62, 18, 800, 440)
    rects, colores = build_roll_notes(visibles, manos, capa, plot, 0.0, 100.0, 5.0)
    rgb = lambda color: [color.redF(), color.greenF(), color.blueF()]
    assert np.allclose(colores[0, :3], rgb(theme.RIGHT_HAND)) and np.allclose(colores[1, :3], rgb(theme.LEFT_HAND))
    assert np.allclose(colores[2, :3], rgb(capa)) and colores[2, 3] == 1.0
    assert np.isclose(colores[3, 3], UNKNOWN_VELOCITY_ALPHA / 255)
    assert np.allclose(rects[0], [62 + 100, 18 + (108 - 60) * 5 + 0.5, 99, 4])
    sin_manos, _ = build_roll_notes(visibles, None, capa, plot, 0.0, 100.0, 5.0)
    assert np.allclose(sin_manos, rects)


def test_panel_de_marcadores_vacio_muestra_estado_centrado_y_boton_principal(qtbot):
    from PySide6.QtWidgets import QPushButton

    from zapada.app.work.panels import MarkersPanel
    panel = MarkersPanel()
    qtbot.addWidget(panel)
    agregar = next(boton for boton in panel.findChildren(QPushButton) if boton.text() == "Add here")
    assert agregar.property("variant") == "primary" and not agregar.icon().isNull()


def test_teclado_superpuesto_no_dibuja_teclas_en_reposo(qtbot):
    from gpu_raster import render_scene
    from PySide6.QtCore import QSize

    from zapada.app.viewers.piano.keyboard import KeyboardWidget
    teclado = KeyboardWidget()
    qtbot.addWidget(teclado)
    teclado.resize(QSize(880, 100))
    teclado.set_style("overlay")
    imagen = render_scene(teclado)
    negra = teclado.key_geometry().key(61)
    assert imagen.pixelColor(int(negra.center), 30).alpha() == 0
    assert imagen.pixelColor(int(teclado.key_geometry().key(60).center), 90).alpha() == 0


def test_la_linea_de_tiempo_repinta_solo_si_el_cabezal_cambia_de_pixel(qtbot, monkeypatch):
    from zapada.app.player.timeline import TimelineWidget
    from zapada.audio.playback_clock import PlaybackClock

    clock = PlaybackClock(duration=1000.0)
    timeline = TimelineWidget(clock)
    qtbot.addWidget(timeline)
    timeline.resize(500, 40)
    timeline.grab()
    updates: list[int] = []
    monkeypatch.setattr(timeline, "update", lambda: updates.append(1))
    clock.jump(0.01)
    timeline.refresh_playhead()
    assert updates == []
    clock.jump(500.0)
    timeline.refresh_playhead()
    assert updates == [1]


def test_cada_parte_del_escenario_se_cierra_con_su_boton(qtbot):
    from zapada.app.work.stage import Stage
    escenario = Stage(video_stand_in(), PlaybackClock())
    qtbot.addWidget(escenario)
    escenario.show()
    botones = {"video": escenario.video_frame.close_button, "keyboard": escenario.keyboard_strip.close_button,
               "roll": escenario.roll_toolbar.close_button}
    for parte, boton in botones.items():
        with qtbot.waitSignal(escenario.close_requested) as senal:
            boton.click()
        assert senal.args == [parte]
    escenario.set_fullscreen(True, "below")
    assert not escenario.video_frame.close_button.isVisible()
    assert not escenario.keyboard_strip.close_button.isVisible()


def test_los_botones_de_cerrar_ocultan_el_panel_y_sincronizan_el_atajo(qtbot):
    from zapada.app.main_window import MainWindow
    ventana = MainWindow()
    qtbot.addWidget(ventana)
    ventana.show()
    vista = ventana.work_view
    for parte in ("video", "keyboard", "roll"):
        assert vista.checked_state(f"toggle_{parte}") is True
        with qtbot.waitSignal(vista.state_changed):
            vista.stage.close_requested.emit(parte)
        assert not vista.stage.visible_parts[parte]
        assert vista.checked_state(f"toggle_{parte}") is False
        assert not ventana.actions_by_id[f"toggle_{parte}"].isChecked()

    barra = vista.sidebar
    assert not barra.is_collapsed()
    barra.close_button.click()
    assert barra.is_collapsed()
    assert vista.checked_state("toggle_sidebar") is False

    ventana.jobs_dock.show()
    assert ventana.actions_by_id["toggle_jobs"].isChecked()
    ventana.jobs_dock.titleBarWidget().findChild(type(barra.close_button)).click()
    assert ventana.jobs_dock.isHidden()
    assert not ventana.actions_by_id["toggle_jobs"].isChecked()
