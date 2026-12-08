"""Clic, cuenta previa, tolerancia por loop y puntaje con clics reales sobre la ventana entera (COMP-01, COMP-06 y
COMP-07). El reproductor de la mezcla es un doble (tests/mix_player_double.py) y el teclado MIDI no se abre: nada toca un
dispositivo de sonido."""
from __future__ import annotations

import json

from PySide6.QtCore import QPoint
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication, QMessageBox
from test_stage_e2e import click, make_band_work, open_work, process_pool, window  # noqa: F401


def right_click(widget) -> None:
    """Clic derecho como lo entrega Qt: un evento de menú contextual por el ratón, que el control convierte en reinicio."""
    QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(2, 2), QPoint(2, 2)))


def set_loop(view, start: float, end: float) -> None:
    """Pone el loop A-B en el controlador sin mpv (en las pruebas no hay archivo cargado)."""
    view.controller.loop_start, view.controller.loop_end = start, end
    view.controller.loop_changed.emit(start, end)


def open_practice(qtbot, window, tmp_path):
    make_band_work(tmp_path / "obra")
    open_work(qtbot, window, tmp_path / "obra")
    view = window.work_view
    click(view.sidebar._buttons["practice"])
    assert view.sidebar.current_page() == "practice"
    return view


def test_la_tira_clic_se_prende_con_un_clic_y_pide_el_clic_al_mezclador(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "obra"))
    strip = window.work_view.mix.click_strip
    player = window.work_view.mix.player
    click(strip.power_button)
    assert ("set_click_enabled", True) in player.calls
    assert player.click_settings().is_enabled and strip.power_button.isChecked()
    click(strip.power_button)
    assert not player.click_settings().is_enabled


def test_el_volumen_de_la_tira_pide_el_volumen_y_el_clic_derecho_vuelve_a_80(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "obra"))
    strip = window.work_view.mix.click_strip
    player = window.work_view.mix.player
    strip.volume.slider.setValue(35)
    assert ("set_click_volume", 35) in player.calls
    right_click(strip.volume.slider)
    assert strip.volume.slider.value() == 80
    assert player.click_settings().volume_percent == 80


def test_la_tira_silencia_el_clic_con_la_m(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "obra"))
    strip = window.work_view.mix.click_strip
    click(strip.mute_button)
    assert ("set_click_muted", True) in window.work_view.mix.player.calls
    right_click(strip.mute_button)
    assert not strip.mute_button.isChecked()


def test_la_tira_queda_apagada_si_no_hay_pulso(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "obra"))
    view = window.work_view
    view.mix.player.is_click_possible = False
    view.mix.player.click_changed.emit()
    assert not view.mix.click_strip.power_button.isEnabled()
    assert "tempo" in view.mix.click_strip.toolTip()


def test_el_panel_practica_prende_el_clic_y_se_guarda_en_practice_json(qtbot, window, tmp_path):
    view = open_practice(qtbot, window, tmp_path)
    panel = view.click_panel
    click(panel.click_check, QPoint(8, panel.click_check.height() // 2))
    assert view.controller.click_settings().is_enabled
    view.practice_journal.close()
    saved = json.loads((tmp_path / "obra" / "Transcripcion" / "practice.json").read_text(encoding="utf-8"))
    assert saved["settings"]["click"]["is_enabled"] is True


def test_la_cuenta_previa_se_elige_y_el_clic_derecho_la_apaga(qtbot, window, tmp_path):
    view = open_practice(qtbot, window, tmp_path)
    combo = view.click_panel.count_in_combo
    combo.setCurrentIndex(2)
    assert view.controller.click_settings().count_in_bars == 2
    right_click(combo)
    assert combo.currentIndex() == 0 and view.controller.click_settings().count_in_bars == 0


def test_el_tempo_fijo_se_pide_y_el_clic_derecho_vuelve_a_auto(qtbot, window, tmp_path):
    view = open_practice(qtbot, window, tmp_path)
    spin = view.click_panel.bpm_spin
    spin.setValue(90)
    assert view.controller.click_settings().bpm == 90.0
    right_click(spin)
    assert spin.value() == 0 and view.controller.click_settings().bpm is None


def test_la_tolerancia_de_un_loop_se_guarda_en_el_loop_y_el_clic_derecho_vuelve_a_30(qtbot, window, tmp_path):
    view = open_practice(qtbot, window, tmp_path)
    view.markers.add_loop(1.0, 3.0, "Pasaje")
    set_loop(view, 1.0, 3.0)
    spin = view.wait_panel.tolerance_spin
    spin.setValue(80)
    assert view.markers.find_loop(1.0, 3.0).tolerance_ms == 80
    markers = json.loads((tmp_path / "obra" / "Transcripcion" / "markers.json").read_text(encoding="utf-8"))
    assert markers["loops"][0]["tolerance_ms"] == 80
    right_click(spin)
    assert spin.value() == 30
    assert view.markers.find_loop(1.0, 3.0).tolerance_ms is None
    markers = json.loads((tmp_path / "obra" / "Transcripcion" / "markers.json").read_text(encoding="utf-8"))
    assert "tolerance_ms" not in markers["loops"][0]


def test_la_tolerancia_sin_loop_se_guarda_en_la_obra(qtbot, window, tmp_path):
    view = open_practice(qtbot, window, tmp_path)
    view.wait_panel.tolerance_spin.setValue(60)
    assert view.practice_journal.settings().tolerance_ms == 60
    right_click(view.wait_panel.tolerance_spin)
    assert view.wait_panel.tolerance_spin.value() == 30 and view.practice_journal.settings().tolerance_ms is None


def test_el_puntaje_por_acorde_y_la_racha_se_ven_en_el_panel(qtbot, window, tmp_path):
    view = open_practice(qtbot, window, tmp_path)
    session = view.wait_session
    session.set_enabled(True)
    tracker = session.tracker
    tracker.stats.record_chord(1, True)
    tracker.stats.record_chord(1, True)
    tracker.stats.record_chord(1, False)
    tracker.streak, tracker.best_streak = 0, 2
    view.wait_panel.refresh()
    text = view.wait_panel.stats_label.text()
    assert "2 of 3" in text and "67 %" in text and "best 2" in text
    session.set_enabled(False)


def test_el_historial_muestra_el_tiempo_la_racha_y_el_borrado_pide_confirmacion(qtbot, window, tmp_path, monkeypatch):
    from zapada.app.work.practice_log import PracticeEntry

    view = open_practice(qtbot, window, tmp_path)
    journal = view.practice_journal
    today = journal._today()
    journal.data.entries = [PracticeEntry(today, 600.0, 75, (1.0, 3.0), 10, 2, 8, 10)]
    journal.changed.emit()
    panel = view.click_panel
    assert "10 min" in panel.total_label.text() and "streak: 1 days" in panel.total_label.text()
    assert "up to 75 %" in panel.loops_label.text() and "chords 80 %" in panel.loops_label.text()
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.No)
    click(panel.clear_button)
    assert journal.data.entries
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    click(panel.clear_button)
    assert not journal.data.entries and "Nothing practiced yet." in panel.loops_label.text()
