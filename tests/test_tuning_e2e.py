"""Entrada de audio y afinación con clics reales sobre la ventana entera y un micrófono falso (tests/fake_audio_input.py):
elegir el dispositivo en Settings, ver la nota en el afinador, mover los cents y el La del transporte, el clic derecho que
los reinicia y la calibración de la latencia. Ninguna prueba abre un micrófono ni un parlante reales."""
from __future__ import annotations

import functools
import json
from pathlib import Path

import numpy as np
import pytest
from fake_audio_input import FakeInputBackend
from mix_player_double import FakeMixPlayer
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from test_curation_palette_e2e import run_from_palette

from zapada.app import main_window
from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.work import work_loader
from zapada.app.work import work_view as work_view_module
from zapada.app.work.work_view import WorkView
from zapada.audio.audio_input import AudioInput
from zapada.errors import CodedError
from zapada.transcription.notes_io import write_notes_file

LEFT = Qt.MouseButton.LeftButton
SAMPLE_RATE = 48_000
NOTES = [{"pitch": 60, "start": 1.0, "end": 1.8, "velocity": 80, "hand": "R"}]
CALIBRATION_DELAY_MS = 62.5


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


@pytest.fixture(autouse=True)
def english(monkeypatch):
    install_language("en")
    monkeypatch.setattr(work_view_module, "find_unreliable_reason", lambda kind, original_midi: None)
    yield
    install_language("en")


@pytest.fixture
def backend() -> FakeInputBackend:
    return FakeInputBackend(loopback_delay_ms=CALIBRATION_DELAY_MS)


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch, backend):
    monkeypatch.setattr(main_window, "WorkView",
                        functools.partial(WorkView, mix_player_factory=lambda parent: FakeMixPlayer(parent)))
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings, AudioInput(backend))
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    yield window
    window.work_view.shutdown()
    window.audio_input.close()


def click(widget: QWidget) -> None:
    QApplication.processEvents()
    assert widget.isVisible() and widget.isEnabled(), widget
    QTest.mouseClick(widget, LEFT, Qt.KeyboardModifier.NoModifier, widget.rect().center())


def right_click(widget: QWidget) -> None:
    QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(2, 2), QPoint(2, 2)))


def make_work(root: Path) -> Path:
    transcription = root / "Transcripcion"
    (transcription / "midi").mkdir(parents=True)
    (transcription / "obra.json").write_text(json.dumps({"title": "Piano solo", "duration": 10.0}), encoding="utf-8")
    write_notes_file(transcription / "midi" / "audio.notes.json", "audio", NOTES, [])
    return root


def sine(frequency_hz: float, seconds: float = 0.6) -> np.ndarray:
    time = np.arange(int(SAMPLE_RATE * seconds)) / SAMPLE_RATE
    return (0.3 * np.sin(2 * np.pi * frequency_hz * time)).astype(np.float32)


def open_tuner(qtbot, window, backend):
    window.actions_by_id["show_tuner"].trigger()
    dialog = window.tuner_dialog
    qtbot.waitUntil(lambda: backend.running_streams == 1)
    return dialog


def test_el_afinador_muestra_la_nota_y_los_cents_del_microfono_elegido(qtbot, window, backend):
    window.audio_input.select_device("Otro micrófono falso")
    dialog = open_tuner(qtbot, window, backend)
    assert backend.active_stream.device_name == "Otro micrófono falso"
    backend.active_stream.push(sine(440.0 * 2 ** (12 / 1200)))
    qtbot.waitUntil(lambda: dialog.last_reading is not None, timeout=20000)
    assert dialog.note_label.text() == "A4"
    assert dialog.last_reading.cents == pytest.approx(12.0, abs=2.0)
    assert dialog.cents_label.text() == "+12 ¢"
    assert dialog.meter.cents == pytest.approx(12.0, abs=2.0)
    dialog.close()
    assert backend.running_streams == 0


def test_the_tuner_follows_the_interface_language(qtbot, window, backend):
    dialog = open_tuner(qtbot, window, backend)
    index = dialog.instrument_combo.findData("ukulele")
    assert dialog.instrument_combo.itemText(index) == "Ukulele"
    assert dialog.instrument_combo.itemText(0) == "Chromatic"
    assert install_language("es")
    assert dialog.instrument_combo.itemText(index) == "Ukelele"
    assert dialog.instrument_combo.itemText(0) == "Cromático"
    assert dialog.hint_label.text() == "Tocá una nota cerca del micrófono"


def test_el_la_de_referencia_del_afinador_se_mueve_con_clics_y_se_reinicia_con_clic_derecho(qtbot, window, backend):
    dialog = open_tuner(qtbot, window, backend)
    for _ in range(8):
        click(dialog.reference_stepper.minus_button)
    assert dialog.reference_hz == 432
    assert window.settings.tuner_reference_hz == 432
    backend.active_stream.push(sine(432.0))
    qtbot.waitUntil(lambda: dialog.last_reading is not None, timeout=20000)
    assert dialog.note_label.text() == "A4"
    assert abs(dialog.last_reading.cents) < 2.0
    right_click(dialog.reference_stepper)
    assert dialog.reference_hz == 440
    assert window.settings.tuner_reference_hz == 440


def test_el_afinador_con_un_instrumento_apunta_a_la_cuerda_mas_cercana(qtbot, window, backend):
    dialog = open_tuner(qtbot, window, backend)
    dialog.instrument_combo.setCurrentIndex(dialog.instrument_combo.findData("guitar"))
    assert dialog.target_strings[:3] == (40, 45, 50)
    assert "E2" in dialog.strings_label.text()
    backend.active_stream.push(sine(110.0 * 2 ** (-20 / 1200)))
    qtbot.waitUntil(lambda: dialog.last_reading is not None, timeout=20000)
    assert dialog.note_label.text() == "A2"
    assert dialog.meter.cents == pytest.approx(-20.0, abs=2.0)


def test_los_cents_y_el_la_del_transporte_se_mueven_con_clics_y_se_reinician_con_clic_derecho(
        qtbot, window, tmp_path):
    root = make_work(tmp_path / "obra")
    window.open_work(root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    control = window.work_view.transport.tuning_control
    controller = window.work_view.controller
    click(control.chip)
    assert control.popup.isVisible()
    for _ in range(12):
        click(control.popup.cents_stepper.plus_button)
    for _ in range(8):
        click(control.popup.reference_stepper.minus_button)
    assert (controller.fine_cents, controller.reference_hz) == (12, 432)
    assert control.chip.text().startswith("+12¢")  # en los niveles más compactos solo los cents
    assert window.settings.work_fine_cents(root) == 12
    assert window.settings.work_reference_hz(root) == 432
    assert controller.transpose_semitones == 0
    right_click(control.popup.cents_stepper)
    assert (controller.fine_cents, controller.reference_hz) == (0, 432)
    right_click(control.popup.reference_stepper)
    assert (controller.fine_cents, controller.reference_hz) == (0, 440)
    assert control.chip.text() == ""
    click(control.popup.cents_stepper.minus_button)
    right_click(control.chip)
    assert (controller.fine_cents, controller.reference_hz) == (0, 440)


def test_la_afinacion_fina_mueve_el_audio_pero_no_los_semitonos_de_los_visores(qtbot, window, tmp_path):
    root = make_work(tmp_path / "obra")
    window.open_work(root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    controller = window.work_view.controller
    controller.set_fine_tuning(50, 440)
    assert controller.transpose_semitones == 0
    assert controller.pitch_shift_semitones == pytest.approx(0.5)
    controller.set_fine_tuning(0, 432)
    assert controller.pitch_shift_semitones == pytest.approx(12 * np.log2(432 / 440))
    window.actions_by_id["fine_tuning_reset"].trigger()
    assert controller.pitch_shift_semitones == 0


def test_la_afinacion_de_cada_obra_se_recuerda_al_reabrirla(qtbot, window, tmp_path):
    root = make_work(tmp_path / "obra")
    window.open_work(root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    window.work_view.controller.set_fine_tuning(-20, 415)
    window.show_library()
    window.open_work(root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    assert (window.work_view.controller.fine_cents, window.work_view.controller.reference_hz) == (-20, 415)
    assert window.work_view.transport.tuning_control.chip.text().startswith("-20¢")


def test_settings_elige_el_dispositivo_y_calibra_la_latencia_con_un_clic(qtbot, window, backend):
    dialog = SettingsDialog(window.settings, window, window.audio_input)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.latency_label.text() == "Not calibrated"
    names = [dialog.input_device_combo.itemText(index) for index in range(dialog.input_device_combo.count())]
    assert names == ["System default", "Micrófono falso", "Otro micrófono falso"]
    dialog.input_device_combo.setCurrentIndex(2)
    click(dialog.calibrate_button)
    assert not dialog.calibrate_button.isEnabled()
    qtbot.waitUntil(lambda: dialog.calibrate_button.isEnabled(), timeout=20000)
    assert dialog.input_latency_ms == pytest.approx(CALIBRATION_DELAY_MS, abs=2.0)
    assert dialog.latency_label.text() == f"{dialog.input_latency_ms:.1f} ms"
    dialog.save()
    assert window.settings.input_device == "Otro micrófono falso"
    assert window.settings.input_latency_ms == pytest.approx(CALIBRATION_DELAY_MS, abs=2.0)
    right_click(dialog.latency_row)
    assert dialog.latency_label.text() == "Not calibrated"


def test_calibrar_sin_oir_los_clics_avisa_en_vez_de_guardar_cero(qtbot, window, backend, monkeypatch):
    monkeypatch.setattr(backend, "record_loopback",
                        lambda device_name, signal, sample_rate: np.zeros(len(signal), dtype=np.float32))
    dialog = SettingsDialog(window.settings, window, window.audio_input)
    qtbot.addWidget(dialog)
    dialog.show()
    click(dialog.calibrate_button)
    qtbot.waitUntil(lambda: dialog.calibrate_button.isEnabled(), timeout=20000)
    assert dialog.input_latency_ms == 0.0
    assert "did not pick up" in dialog.status_label.text()


def test_el_afinador_esta_en_la_paleta(qtbot, window, backend):
    shown = run_from_palette(window, "tuner", "Tuner")
    assert "Tuner" in shown
    qtbot.waitUntil(lambda: backend.running_streams == 1)
    assert window.tuner_dialog.isVisible()
    window.tuner_dialog.close()


@pytest.mark.parametrize("width", [1280, 1500])
@pytest.mark.parametrize("is_sidebar_open", [True, False])
def test_las_cuatro_herramientas_de_tocar_siguen_a_la_vista_con_todo_activo(qtbot, window, tmp_path, width,
                                                                            is_sidebar_open):
    root = make_work(tmp_path / "obra")
    window.open_work(root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    window.work_view.controller.set_fine_tuning(12, 432)
    window.work_view.sidebar.set_collapsed(not is_sidebar_open, False)
    window.show()
    window.resize(width, 900)
    tools = window.work_view.transport.practice_tools
    qtbot.waitUntil(lambda: window.work_view.transport.width() > 0, timeout=3000)
    for control in (tools.metronome_group, tools.count_in_chip, tools.tuner_button):
        assert control.isVisibleTo(window.work_view.transport)
    assert window.work_view.transport.tuning_control.isVisibleTo(window.work_view.transport)


def test_cancelling_the_settings_puts_the_previous_microphone_back(qtbot, window, backend):
    previous = window.audio_input.device_name
    dialog = SettingsDialog(window.settings, window, window.audio_input)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.input_device_combo.setCurrentIndex(2)
    click(dialog.calibrate_button)
    qtbot.waitUntil(lambda: dialog.calibrate_button.isEnabled(), timeout=20000)
    assert window.audio_input.device_name == "Otro micrófono falso"
    dialog.reject()
    assert window.audio_input.device_name == previous


def test_a_microphone_that_cannot_be_selected_is_reported_in_the_settings(qtbot, window, monkeypatch):
    def refuse(device_name: str) -> None:
        raise CodedError("audio_input_unavailable", "no such device")

    dialog = SettingsDialog(window.settings, window, window.audio_input)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.input_device_combo.setCurrentIndex(2)
    monkeypatch.setattr(window.audio_input, "select_device", refuse)
    click(dialog.calibrate_button)
    assert dialog.status_label.text()
    assert dialog.calibrate_button.isEnabled()
