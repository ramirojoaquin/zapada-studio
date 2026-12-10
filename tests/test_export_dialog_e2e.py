"""Exportar video con clics reales sobre la ventana entera (VID-01, VID-04): el botón del panel Obra y Ctrl+E abren el
diálogo; se eligen orientación, cuadros por segundo, el segundo visor con su parte, el video de fondo y el destino; el
trabajo export-video corre de verdad (libx264) y se ve en el panel de trabajos hasta Hecho. El pentagrama sale
apagado con su motivo, y el diálogo no deja exportar 2 visores iguales ni a la raíz de la carpeta personal.

El reproductor de la mezcla es un doble (tests/mix_player_double.py): nada abre un dispositivo de sonido."""
from __future__ import annotations

import functools
import json
import os
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from mix_player_double import FakeMixPlayer
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QWidget
from video_work import make_video_work

from zapada.app import main_window
from zapada.app.export.video_export import build_arguments
from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus
from zapada.app.ui import theme
from zapada.app.work import work_export, work_loader
from zapada.app.work import work_view as work_view_module
from zapada.app.work.work_view import WorkView
from zapada.works.view_state import VIEW_FILE_NAME, StageSlot, read_view_file

LEFT = Qt.MouseButton.LeftButton
STAGE = [{"viewer": "piano", "part": ""}, {"viewer": "tablature", "part": "bass"}]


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
def window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(main_window, "WorkView",
                        functools.partial(WorkView, mix_player_factory=lambda parent: FakeMixPlayer(parent)))
    # El trabajo corre de verdad, con libx264 y 2 procesos de dibujo: la prueba no toma la GPU compartida.
    monkeypatch.setattr(work_export, "export_arguments",
                        lambda request: build_arguments(replace(request, encoder="libx264", workers=2)))
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    assert QTest.qWaitForWindowActive(window)
    yield window
    for job in list(window.queue.jobs):
        window.queue.cancel(job)
    qtbot.waitUntil(lambda: not window.queue.running_jobs(), timeout=20000)
    window.work_view.shutdown()


def open_work(qtbot, window, root: Path) -> None:
    window.open_work(root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    qtbot.wait(100)


def click(widget: QWidget, position: QPoint | None = None) -> None:
    QApplication.processEvents()
    assert widget.isVisible() and widget.isEnabled(), widget
    QTest.mouseClick(widget, LEFT, Qt.KeyboardModifier.NoModifier, position or widget.rect().center())


def choose_in_combo(qtbot, combo: QComboBox, value: str) -> None:
    """Abre la lista del combo con un clic, baja o sube con las flechas hasta la opción y la elige con Enter (un clic
    recién abierta la lista Qt lo ignora durante el intervalo de doble clic, y esperar cierra la lista en offscreen;
    las flechas saltan las opciones apagadas, como el pentagrama)."""
    click(combo)
    popup = combo.view()
    assert popup.isVisible()
    target = combo.findData(value)
    key = Qt.Key.Key_Down if target > combo.currentIndex() else Qt.Key.Key_Up
    for _ in range(combo.count()):
        if popup.currentIndex().row() == target:
            break
        QTest.keyClick(popup, key)
    QTest.keyClick(popup, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: combo.currentData() == value)


def replace_text(line_edit, text: str) -> None:
    click(line_edit)
    QTest.keyClick(line_edit, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClicks(line_edit, text)


def open_dialog_from_work_panel(qtbot, window):
    view = window.work_view
    view.sidebar.show_page("work")
    click(view.actions_panel.export_video_button)
    qtbot.waitUntil(lambda: view.export_dialog is not None and view.export_dialog.isVisible())
    return view.export_dialog


def probe(path: Path) -> dict:
    output = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                             "stream=codec_type,codec_name,width,height,r_frame_rate", "-show_entries",
                             "format=duration", "-of", "json", str(path)], capture_output=True, text=True,
                            check=True).stdout
    return json.loads(output)


def test_exportar_un_video_desde_el_panel_obra_hasta_hecho_en_el_panel_de_trabajos(qtbot, window, tmp_path):
    work = make_video_work(tmp_path / "obra", 3.0, with_video=True, stage=STAGE)
    open_work(qtbot, window, work.root)
    # Abrir una obra con otra anticipación de la cascada no pisa los visores guardados en view.json.
    assert window.work_view.stage.slots == (StageSlot("piano"), StageSlot("tablature", "bass"))
    assert read_view_file(work.transcription_dir / VIEW_FILE_NAME).stage_slots == window.work_view.stage.slots
    dialog = open_dialog_from_work_panel(qtbot, window)
    assert dialog.top_viewer.viewer() == "piano" and dialog.top_viewer.track() == "piano"
    assert dialog.bottom_viewer.viewer() == "tablature" and dialog.bottom_viewer.track() == "bass"
    # Todos los visores del catálogo se pueden exportar, el pentagrama y los de F9c incluidos.
    combo = dialog.top_viewer.viewer_combo
    for viewer in ("staff", "drum-kit", "voice", "karaoke"):
        item = combo.model().item(combo.findData(viewer))
        assert item.isEnabled() and item.text() and not item.toolTip(), viewer
    assert not dialog.video_check.isChecked() and dialog.video_check.isEnabled()
    assert not dialog.range.button("loop").isEnabled()
    assert dialog.output_edit.text() == str(Path.home() / "videos" / "Prueba.mp4")
    click(dialog.orientation.button("portrait"))
    click(dialog.fps.button("60"))
    choose_in_combo(qtbot, dialog.bottom_viewer.viewer_combo, "roll")
    choose_in_combo(qtbot, dialog.bottom_viewer.part_combo, "bass")
    click(dialog.video_check)
    output = tmp_path / "videos" / "karaoke.mp4"
    replace_text(dialog.output_edit, str(output))
    assert dialog.export_button.isEnabled() and not dialog.error_label.isVisible()
    click(dialog.export_button)
    qtbot.waitUntil(lambda: not dialog.isVisible())
    job = window.queue.last_job(work.root, "export-video")
    assert job is not None and job.label == "Export video: Prueba"
    arguments = job.arguments
    for flag, value in (("--orientation", "portrait"), ("--fps", "60"), ("--output", str(output)),
                        ("--speed", "1.0"), ("--encoder", "libx264")):
        assert arguments[arguments.index(flag) + 1] == value
    assert [arguments[index + 1] for index, item in enumerate(arguments) if item == "--viewer"] == [
        "piano:piano", "roll:bass"]
    assert "--background-video" in arguments and "--original-audio" in arguments
    # El karaoke sale con el aspecto de los ajustes de la app (aquí, el de fábrica).
    assert "current_size=28" in arguments and "fill_color=#ffd166" in arguments
    window.jobs_dock.show()
    row = window.jobs_panel.pipeline_view.rows["export-video"]
    qtbot.waitUntil(lambda: row.isVisibleTo(window.jobs_panel), timeout=10000)
    qtbot.waitUntil(lambda: job.status != JobStatus.QUEUED, timeout=10000)
    qtbot.waitUntil(lambda: job.status in (JobStatus.DONE, JobStatus.FAILED), timeout=180000)
    assert job.status == JobStatus.DONE, job.log[-2000:]
    qtbot.waitUntil(lambda: row.status.text().startswith("Done"), timeout=5000)
    streams = {stream["codec_type"]: stream for stream in probe(output)["streams"]}
    assert (streams["video"]["width"], streams["video"]["height"], streams["video"]["r_frame_rate"]) == (
        1080, 1920, "60/1")
    assert streams["audio"]["codec_name"] == "aac"
    assert float(probe(output)["format"]["duration"]) == pytest.approx(3.0, abs=0.05)


def test_ctrl_e_abre_el_dialogo_que_valida_visores_y_destino_y_vuelve_a_lo_de_omision(qtbot, window, tmp_path):
    work = make_video_work(tmp_path / "obra", 3.0, stage=STAGE)
    open_work(qtbot, window, work.root)
    view = window.work_view
    QTest.keyClick(window, Qt.Key.Key_E, Qt.KeyboardModifier.ControlModifier)
    qtbot.waitUntil(lambda: view.export_dialog is not None and view.export_dialog.isVisible())
    dialog = view.export_dialog
    assert not dialog.video_check.isEnabled() and "no video" in dialog.video_check.toolTip()
    assert "the original recording" in dialog.audio_label.text() and "100% speed" in dialog.audio_label.text()
    choose_in_combo(qtbot, dialog.bottom_viewer.viewer_combo, "piano")
    assert dialog.error_label.text() == "Choose 2 different viewers" and not dialog.export_button.isEnabled()
    choose_in_combo(qtbot, dialog.bottom_viewer.viewer_combo, "")
    assert not dialog.bottom_viewer.part_combo.isEnabled() and dialog.export_button.isEnabled()
    for text in ("/", "videos/karaoke.mp4", str(Path.home() / "videos") + "/"):
        replace_text(dialog.output_edit, text)
        assert dialog.error_label.text() == "Choose where to save the video" and not dialog.export_button.isEnabled()
    replace_text(dialog.output_edit, str(Path.home() / "video.mp4"))
    assert "not the home folder itself" in dialog.error_label.text() and not dialog.export_button.isEnabled()
    click(dialog.orientation.button("portrait"))
    for widget in (dialog.orientation, dialog.bottom_viewer.viewer_combo, dialog.output_edit):
        QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(2, 2), QPoint(2, 2)))
    assert dialog.orientation.current() == "landscape"
    assert dialog.bottom_viewer.viewer() == "tablature" and dialog.bottom_viewer.track() == "bass"
    assert dialog.output_edit.text() == str(Path.home() / "videos" / "Prueba.mp4") and dialog.export_button.isEnabled()
    click(dialog.buttons.button(dialog.buttons.StandardButton.Cancel))
    assert window.queue.last_job(work.root, "export-video") is None


@pytest.fixture
def dark_theme():
    """El tema de la app (Fusion, paleta oscura y hoja de estilo) mientras dura la prueba, como en main_window.run."""
    application = QApplication.instance()
    style_name, palette, font, style_sheet = (application.style().name(), application.palette(), application.font(),
                                              application.styleSheet())
    theme.apply_theme(theme.DARK, application)
    yield
    application.setStyle(style_name)
    application.setPalette(palette)
    application.setFont(font)
    application.setStyleSheet(style_sheet)


def test_captura_del_dialogo_en_tema_oscuro_y_en_castellano(qtbot, dark_theme, window, tmp_path):
    """Con ZAPADA_PNG_DIR guarda la captura del diálogo con el tema de la app (oscuro), en castellano."""
    work = make_video_work(tmp_path / "obra", 3.0, with_video=True, stage=STAGE)
    open_work(qtbot, window, work.root)
    install_language("es")
    dialog = open_dialog_from_work_panel(qtbot, window)
    assert dialog.windowTitle() == "Exportar video"
    assert dialog.export_button.text() == "Exportar"
    folder = os.environ.get("ZAPADA_PNG_DIR")
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        dialog.adjustSize()
        qtbot.wait(50)
        dialog.grab().save(str(Path(folder) / "export-dialog.png"))
        click(dialog.video_check)
        qtbot.wait(50)
        dialog.grab().save(str(Path(folder) / "export-dialog-video.png"))
    dialog.reject()
