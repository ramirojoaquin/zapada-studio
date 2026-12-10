"""Barra lateral (Práctica, Obra y Anotaciones) con clics reales sobre la ventana de 1500x900: el orden por frecuencia
de la práctica, el metrónomo y el modo de espera a la vista sin desplazar, un solo estilo de interruptor, las etiquetas
vacías ocultas, la sección ARMONÍA y las exportaciones juntas, y los bloqueos con su arreglo."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QTimer
from PySide6.QtWidgets import QApplication, QLabel, QWidget
from test_practice_e2e import right_click
from test_stage_e2e import click, make_band_work, open_work, process_pool, window  # noqa: F401

from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.ui.controls import ToggleSwitch
from zapada.app.ui.panel_widgets import SwitchRow
from zapada.app.work.annotations_panel import AnnotationDialog, AnnotationsPanel
from zapada.app.work.lyrics_source import LyricsSourceSection
from zapada.lyrics.sources import SOURCE_LRCLIB, SOURCE_WHISPER
from zapada.works.annotations import Annotation

WINDOW_WIDTH, WINDOW_HEIGHT = 1500, 900


def open_page(qtbot, window, tmp_path, page: str):
    window.resize(WINDOW_WIDTH, WINDOW_HEIGHT)
    open_work(qtbot, window, make_band_work(tmp_path / "obra"))
    view = window.work_view
    click(view.sidebar._buttons[page])
    assert view.sidebar.current_page() == page
    QApplication.processEvents()
    return view


def is_inside_window(window, widget: QWidget) -> bool:
    """El widget cabe entero en la ventana y en la parte visible de su área de desplazamiento."""
    top = widget.mapTo(window, QPoint(0, 0)).y()
    return top >= 0 and top + widget.height() <= window.height()


def section_top(window, widget: QWidget) -> int:
    return widget.mapTo(window, QPoint(0, 0)).y()


def test_el_metronomo_y_el_modo_de_espera_se_ven_sin_desplazar_a_900_px(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "practice")
    scroll = view.practice_panel.scroll
    for widget in (view.click_panel.click_check.switch, view.practice_panel.toggle_button,
                   view.wait_panel.toggle_button):
        assert widget.isVisible()
        assert is_inside_window(window, widget), widget
        assert widget.mapTo(scroll.viewport(), QPoint(0, 0)).y() + widget.height() <= scroll.viewport().height()
    assert scroll.verticalScrollBar().value() == 0


def test_la_practica_va_ordenada_por_frecuencia(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "practice")
    order = [view.click_panel, view.practice_panel.progressive, view.wait_panel, view.wait_panel.lights_panel,
             view.click_panel.history_panel]
    tops = [section_top(window, widget) for widget in order]
    assert tops == sorted(tops) and len(set(tops)) == len(tops)


def test_el_interruptor_prende_el_clic_y_el_rotulo_tambien(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "practice")
    row = view.click_panel.click_check
    assert isinstance(row.switch, ToggleSwitch) and not view.controller.click_settings().is_enabled
    click(row.switch)
    assert view.controller.click_settings().is_enabled and row.isChecked()
    click(row.label)
    assert not view.controller.click_settings().is_enabled and not row.isChecked()


def test_la_cuenta_previa_se_elige_con_un_clic_y_el_clic_derecho_la_apaga(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "practice")
    control = view.click_panel.count_in_control
    click(control.button("2"))
    assert view.controller.click_settings().count_in_bars == 2
    click(control.button("1"))
    assert view.controller.click_settings().count_in_bars == 1
    right_click(control)
    assert control.current() == "0" and view.controller.click_settings().count_in_bars == 0


def test_sin_pistas_el_metronomo_dice_por_que_y_trae_el_boton_que_lo_arregla(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "practice")
    panel = view.click_panel
    assert not view.controller.can_click() and not view.controller.is_mix_loaded()
    assert panel.status_label.isVisible() and "separated tracks" in panel.status_label.text()
    assert panel.separate_button.isVisible()
    panel.separate_requested.disconnect()
    with qtbot.waitSignal(panel.separate_requested):
        click(panel.separate_button)


def test_sin_salida_midi_el_boton_abre_los_ajustes(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "practice")
    lights = view.wait_panel.lights_panel
    view.midi.configure("", "")
    view.wait_session.state_changed.emit()
    assert lights.output_button.isVisible()
    seen_settings: list[SettingsDialog] = []
    click_finished: list[bool] = []

    # El clic abre SettingsDialog con exec(), que bloquea hasta cerrarse: un temporizador busca el diálogo modal, lo
    # registra y lo cierra. Si todavía no está abierto, reintenta hasta que el clic termine.
    def close_settings_when_open() -> None:
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, SettingsDialog):
            seen_settings.append(dialog)
            dialog.reject()
        elif not click_finished:
            QTimer.singleShot(20, close_settings_when_open)

    QTimer.singleShot(0, close_settings_when_open)
    with qtbot.waitSignal(view.settings_requested):
        click(lights.output_button)
    click_finished.append(True)
    assert len(seen_settings) == 1


def test_el_interruptor_de_luces_prende_las_luces_y_el_clic_derecho_las_apaga(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "practice")
    lights = view.wait_panel.lights_panel
    click(lights.switch_row.switch)
    assert view.wait_session.is_lighting and lights.status_label.isVisible()
    right_click(lights.switch_row.switch)
    assert not view.wait_session.is_lighting and not lights.status_label.isVisible()


def test_ninguna_etiqueta_vacia_deja_un_hueco(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "practice")
    labels = [view.wait_panel.stats_label, view.wait_panel.summary_label, view.wait_panel.error_label,
              view.wait_panel.lights_panel.status_label, view.click_panel.status_label]
    for label in labels:
        assert label.text() or not label.isVisible(), label
    assert not view.wait_panel.reset_button.isVisible()
    click(view.wait_panel.toggle_button)
    assert view.wait_panel.reset_button.isVisible()
    for label in labels:
        assert label.text() or not label.isVisible(), label
    click(view.wait_panel.toggle_button)
    assert not view.wait_panel.reset_button.isVisible()


def test_el_historial_se_borra_con_el_icono_del_titulo(qtbot, window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    view = open_page(qtbot, window, tmp_path, "practice")
    asked = []
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *_args: asked.append(1) or QMessageBox.StandardButton.No)
    history = view.click_panel.history_panel
    click(history.clear_button)
    assert asked == [1] and history.clear_button.isVisible()


def test_en_obra_los_tres_botones_de_armonia_piden_lo_que_dicen(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "work")
    panel = view.actions_panel
    requested = []
    view.task_requested.disconnect()
    view.task_requested.connect(requested.append)
    for button, signal in ((panel.analyze_chords_button, panel.analyze_chords_requested),
                           (panel.find_sections_button, panel.find_sections_requested)):
        with qtbot.waitSignal(signal):
            click(button)
    assert len(requested) == 2
    with qtbot.waitSignal(panel.chord_sheet_requested):
        click(panel.chord_sheet_button)
    assert view.chord_sheet_dialog is not None and view.chord_sheet_dialog.isVisible()
    view.close_chord_sheet()


def test_con_acordes_el_boton_ofrece_leerlos_de_nuevo(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "work")
    panel = view.actions_panel
    assert panel.analyze_chords_button.text() == "Read the chords from the audio"
    panel.set_has_chords(True)
    assert panel.analyze_chords_button.text() == "Read the chords again"


def test_las_exportaciones_van_en_dos_columnas_y_el_interruptor_debajo_del_paquete(qtbot, window, tmp_path):
    view = open_page(qtbot, window, tmp_path, "work")
    panel = view.actions_panel
    order = [panel.export_video_button, panel.export_audio_button, panel.export_midi_button,
             panel.export_musicxml_button, panel.export_daw_button, panel.export_package_button]
    cells = [panel.export_grid.getItemPosition(panel.export_grid.indexOf(widget))[:2] for widget in order]
    assert cells == [(0, 0), (0, 1), (1, 0), (1, 1), (2, 0), (2, 1)]
    layout = panel.layout()
    assert layout.indexOf(panel.export_grid) + 1 == layout.indexOf(panel.include_audio_check)
    assert isinstance(panel.include_audio_check, SwitchRow) and panel.is_audio_included()
    assert layout.indexOf(panel.clean_audio_button) > layout.indexOf(panel.include_audio_check)
    assert panel.include_audio_check.label.text() == "Include the audio"


def test_el_menu_otra_fuente_lista_las_fuentes_y_apaga_whisper_con_su_motivo(qtbot):
    section = LyricsSourceSection()
    qtbot.addWidget(section)
    section.show()
    section.show_source(SOURCE_WHISPER, False, True)
    click(section.more_button)
    qtbot.waitUntil(section.menu.isVisible)
    assert [action.text() for action in section.menu.actions() if action.text()] == [
        "Search lyrics on LRCLIB...", "Paste lyrics...", "Open .lrc file...", "Back to Whisper lyrics"]
    assert not section.whisper_action.isEnabled() and "already" in section.whisper_action.toolTip()
    section.menu.hide()


def test_volver_a_whisper_esta_apagado_con_motivo_si_ya_es_la_letra_o_no_hay(qtbot):
    section = LyricsSourceSection()
    qtbot.addWidget(section)
    section.show_source(SOURCE_WHISPER, False, True)
    assert not section.whisper_action.isEnabled() and "already" in section.whisper_action.toolTip()
    section.show_source(None, False, False)
    assert not section.whisper_action.isEnabled() and "no lyrics" in section.whisper_action.toolTip()
    assert not section.edit_button.isEnabled() and "first" in section.edit_button.toolTip()
    section.show_source(SOURCE_LRCLIB, False, True)
    assert section.whisper_action.isEnabled() and section.edit_button.isEnabled()
    assert section.menu.toolTipsVisible()


def test_el_cuadro_de_anotacion_lleva_su_titulo_y_agregar_dice_su_atajo(qtbot):
    dialog = AnnotationDialog(Annotation("", 12.0, 12.0, ""), [], "")
    qtbot.addWidget(dialog)
    headings = [label.text() for label in dialog.findChildren(QLabel) if label.objectName() == "SectionTitle"]
    assert headings and headings[0].startswith("Annotation at ")
    panel = AnnotationsPanel()
    qtbot.addWidget(panel)
    assert panel.add_button.toolTip().startswith("Note at the current position")
