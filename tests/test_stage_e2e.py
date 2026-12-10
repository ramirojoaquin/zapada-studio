"""Escenario con clics reales sobre la ventana entera (VIS-03 a VIS-09, VIS-25): el menú Visor, Dividir con su
proporción guardada por obra, el menú Parte con "Transcribe" (encola transcribe-track con un motor simulado y se ve en
el panel de trabajos con su avance y Cancelar), "Back to my part" y los visores guardados por obra.

El reproductor de la mezcla es un doble (tests/mix_player_double.py) y el CLI se reemplaza por un script que habla el
protocolo de progreso y escribe las notas de la pista cuando la prueba lo deja: nada abre un dispositivo de sonido ni
corre un modelo."""
from __future__ import annotations

import functools
import json
import shutil
import stat
import sys
from pathlib import Path

import pytest
from mix_player_double import FakeMixPlayer
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QContextMenuEvent, QIcon
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.tasks import jobs as jobs_module
from zapada.app.tasks.jobs import JobStatus
from zapada.app.work import work_loader
from zapada.app.work import work_view as work_view_module
from zapada.app.work.view_state import VIEW_FILE_NAME, StageSlot, read_view_file
from zapada.app.work.work_view import WorkView
from zapada.instruments.catalog import load_catalog
from zapada.transcription.notes_io import write_notes_file

FIXTURES = Path(__file__).parent / "fixtures"
SOURCE_ROOT = Path(__file__).resolve().parents[1] / "src"
LEFT = Qt.MouseButton.LeftButton
PIANO_NOTES = [{"pitch": 60, "start": 1.0, "end": 1.8, "velocity": 80, "hand": "R"},
               {"pitch": 48, "start": 2.0, "end": 2.8, "velocity": 80, "hand": "L"}]
BASS_NOTES = [{"pitch": pitch, "start": 0.5 + index, "end": 1.3 + index, "velocity": 90, "hand": None}
              for index, pitch in enumerate((28, 33, 38, 40, 43))]
# Posición de cada botón en el encabezado (VIS-08): video, Visor, Dividir y barra lateral.
HEADER = {"video": 0, "viewer": 1, "split": 2, "sidebar": 3}
FAKE_ENGINE = '''#!{python}
"""motor simulado: anuncia el paso, avanza a la mitad y espera el archivo `release` para escribir las notas."""
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, {source!r})
from zapada.progress import PlannedStep, ProgressReporter

arguments = sys.argv[1:]
root, track = Path(arguments[1]), arguments[arguments.index("--track") + 1]
reporter = ProgressReporter(sys.stdout)
reporter.plan([PlannedStep("transcribe-track")])
reporter.start("transcribe-track")
reporter.update("transcribe-track", 1, 2, "seconds")
sys.stdout.flush()
release = Path({release!r})
while not release.exists():
    time.sleep(0.05)
shutil.copy({notes!r}, root / "Transcripcion" / "midi" / f"track-{{track}}.notes.json")
reporter.done("transcribe-track")
'''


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
def engine(tmp_path, monkeypatch) -> Path:
    """Instala el motor simulado y devuelve el archivo que lo deja terminar."""
    release = tmp_path / "release"
    notes = tmp_path / "bass.notes.json"
    write_notes_file(notes, "track-bass", BASS_NOTES, [])
    script = tmp_path / "fake_engine.py"
    script.write_text(FAKE_ENGINE.format(python=sys.executable, source=str(SOURCE_ROOT), release=str(release),
                                         notes=str(notes)), encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(jobs_module, "RUN_COMMAND", [sys.executable, str(script)])
    return release


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(main_window, "WorkView",
                        functools.partial(WorkView, mix_player_factory=lambda parent: FakeMixPlayer(parent)))
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    assert QTest.qWaitForWindowActive(window)
    yield window
    for job in list(window.queue.jobs):
        window.queue.cancel(job)
    qtbot.waitUntil(lambda: not window.queue.running_jobs(), timeout=10000)
    window.work_view.shutdown()


def make_band_work(root: Path, has_bass_notes: bool = False) -> Path:
    """Una obra separada en pistas (sin los flac): obra.json, stems.json y las notas del piano separado."""
    transcription = root / "Transcripcion"
    (transcription / "midi").mkdir(parents=True)
    (transcription / "stems").mkdir()
    (transcription / "obra.json").write_text(json.dumps({"title": "Banda", "duration": 10.0}), encoding="utf-8")
    shutil.copy(FIXTURES / "band-stems.json", transcription / "stems" / "stems.json")
    write_notes_file(transcription / "midi" / "piano-stem.notes.json", "piano-stem", PIANO_NOTES, [])
    if has_bass_notes:
        write_notes_file(transcription / "midi" / "track-bass.notes.json", "track-bass", BASS_NOTES, [])
    return root


def open_work(qtbot, window, root: Path) -> None:
    window.open_work(root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    qtbot.wait(100)


def open_lane_part(qtbot, window, track: str) -> None:
    """Una obra de banda abre en la multipista (MTK-01): el escenario aparece al tocar Abrir en el carril."""
    view = window.work_view
    qtbot.waitUntil(lambda: track in view.multitrack.view.headers, timeout=15000)
    assert view.multitrack.view.isVisible() and not view.stage.isVisible()
    click(view.multitrack.view.headers[track].open_button)
    assert view.stage.isVisible() and view.open_part_track == track


def open_work_in_part(qtbot, window, root: Path, track: str | None = None) -> None:
    """Abre la obra y llega al escenario como la persona: una obra de banda abre en la multipista y se toca Abrir en
    el carril `track` (por omisión el piano, que abre en el visor de piano como el escenario de antes, o el primer
    carril si no hay piano). Una obra de 1 instrumento o con una parte abierta guardada ya muestra el escenario."""
    open_work(qtbot, window, root)
    view = window.work_view
    if view.multitrack.is_multitrack() and not view.is_part_open():
        qtbot.waitUntil(lambda: bool(view.multitrack.view.headers), timeout=15000)
        headers = view.multitrack.view.headers
        open_lane_part(qtbot, window, track or ("piano" if "piano" in headers else next(iter(headers))))


def click(widget: QWidget, position: QPoint | None = None) -> None:
    QApplication.processEvents()
    assert widget.isVisible() and widget.isEnabled(), widget
    QTest.mouseClick(widget, LEFT, Qt.KeyboardModifier.NoModifier, position or widget.rect().center())


def click_menu_action(qtbot, menu, action) -> None:
    qtbot.waitUntil(menu.isVisible)
    click(menu, menu.actionGeometry(action).center())


def bar(window, viewer: str):
    return window.work_view.stage.panes[viewer].bar


def open_part_menu(qtbot, window, viewer: str):
    click(bar(window, viewer).part_button)
    menu = window.work_view.stage_slots.part_menu
    assert menu.isVisible()
    return menu


def click_in_popup(widget: QWidget) -> None:
    """Clic en el menú Parte apenas se abre, sin pasar antes por el bucle de eventos: en offscreen y sin GPU, el
    primer repintado de la ventana con visores QRhi la vuelve a crear y eso cierra los paneles flotantes (con GPU la
    ventana ya tiene su superficie y no pasa)."""
    assert widget.isVisible() and widget.isEnabled(), widget
    QTest.mouseClick(widget, LEFT, Qt.KeyboardModifier.NoModifier, widget.rect().center())


def test_el_menu_visor_del_encabezado_cambia_el_visor_de_arriba(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "banda"))
    open_lane_part(qtbot, window, "piano")
    view = window.work_view
    assert view.stage.shown_viewers() == ("piano",)
    assert bar(window, "piano").part_button.text() == "Piano"
    assert bar(window, "piano").viewer_button.text() == "Piano"
    click(window.header.part_buttons[HEADER["viewer"]])
    menu = view.stage_slots.viewer_menu
    assert menu.action_for("piano").text() == "Piano (its own viewer)" and menu.action_for("piano").isChecked()
    click_menu_action(qtbot, menu, menu.action_for("roll"))
    assert view.stage.shown_viewers() == ("roll",)
    assert view.stage.panes["roll"].isVisible() and not view.stage.panes["piano"].isVisible()
    assert bar(window, "roll").viewer_button.text() == "Roll"
    assert view.generic_roll.layers and view.generic_roll.layers[0].name == "Separated piano"
    assert window.actions_by_id["toggle_keyboard"].isChecked() is False


def test_la_bateria_va_a_su_visor_y_los_visores_con_altura_salen_apagados(qtbot, window, tmp_path):
    open_work(qtbot, window, make_band_work(tmp_path / "banda"))
    open_lane_part(qtbot, window, "piano")
    view = window.work_view
    menu = open_part_menu(qtbot, window, "piano")
    assert set(menu.rows) >= {"drums", "bass", "guitar", "piano"}
    assert menu.rows["piano"].status_label.text() == "Has notes"
    click_in_popup(menu.rows["drums"])
    assert view.stage.shown_viewers() == ("drum-kit",)
    assert bar(window, "drum-kit").part_button.text() == "Drums"
    assert bar(window, "drum-kit").notice_label.text() == "No notes yet: Transcribe it from the Part menu"
    click(bar(window, "drum-kit").viewer_button)
    viewer_menu = view.stage_slots.viewer_menu
    qtbot.waitUntil(viewer_menu.isVisible)
    assert viewer_menu.action_for("drum-kit").isChecked()
    assert viewer_menu.action_for("roll").isEnabled() and viewer_menu.action_for("karaoke").isEnabled()
    for viewer in ("piano", "staff", "tablature", "voice"):
        action = viewer_menu.action_for(viewer)
        assert not action.isEnabled() and "no pitches" in action.text()
    viewer_menu.close()


def test_dividir_guarda_la_proporcion_por_obra_aunque_se_cierre_un_visor(qtbot, window, tmp_path):
    root = make_band_work(tmp_path / "banda")
    open_work(qtbot, window, root)
    open_lane_part(qtbot, window, "piano")
    view, stage = window.work_view, window.work_view.stage
    click(window.header.part_buttons[HEADER["split"]])
    assert stage.shown_viewers() == ("piano", "staff")
    assert window.actions_by_id["toggle_split"].isChecked()
    assert stage.panes["staff"].isVisible() and bar(window, "staff").split_button.isChecked()
    QApplication.processEvents()
    handle = stage.viewer_splitter.handle(1)
    start = handle.rect().center()
    QTest.mousePress(handle, LEFT, Qt.KeyboardModifier.NoModifier, start)
    QTest.mouseMove(handle, start + QPoint(0, 120))
    QTest.mouseRelease(handle, LEFT, Qt.KeyboardModifier.NoModifier, start + QPoint(0, 120))
    top, bottom = stage.split_sizes()
    assert top > bottom
    view_file = root / "Transcripcion" / VIEW_FILE_NAME
    qtbot.waitUntil(lambda: read_view_file(view_file).split_sizes == (top, bottom), timeout=3000)
    click(bar(window, "staff").close_button)
    assert stage.shown_viewers() == ("piano",)
    assert read_view_file(view_file).split_sizes == (top, bottom)
    view.close_work()
    open_work(qtbot, window, root)
    assert view.open_part_track == "piano" and stage.isVisible()
    assert stage.shown_viewers() == ("piano",)
    click(bar(window, "piano").split_button)
    QApplication.processEvents()
    reopened_top, reopened_bottom = stage.split_sizes()
    assert abs(reopened_top / (reopened_top + reopened_bottom) - top / (top + bottom)) < 0.03


def test_transcribir_una_parte_desde_el_menu_parte_se_ve_en_el_panel_de_trabajos(qtbot, window, tmp_path, engine):
    root = make_band_work(tmp_path / "banda")
    open_work(qtbot, window, root)
    open_lane_part(qtbot, window, "piano")
    view = window.work_view
    menu = open_part_menu(qtbot, window, "piano")
    row = menu.rows["bass"]
    assert row.status_label.text() == "No notes yet" and row.instrument_label.text() == "4-string bass"
    click_in_popup(row.transcribe_button)
    job = window.queue.active_track_job(root, "bass")
    assert job is not None and job.arguments == ["transcribe-track", str(root), "--track", "bass",
                                                 "--instrument", "bass-4-string", "--instrument-choice", "suggested"]
    pipeline_row = window.jobs_panel.pipeline_view.rows["transcribe-track"]
    qtbot.waitUntil(lambda: job.status == JobStatus.RUNNING and pipeline_row.action.text() == "Cancel",
                    timeout=10000)
    assert pipeline_row.isVisibleTo(window.jobs_panel)
    qtbot.waitUntil(lambda: "50%" in pipeline_row.status.text(), timeout=10000)
    menu = open_part_menu(qtbot, window, "piano")
    assert menu.rows["bass"].status_label.text() == "Transcribing..."
    assert not menu.rows["bass"].transcribe_button.isVisible()
    menu.close()
    engine.write_text("", encoding="utf-8")
    qtbot.waitUntil(lambda: job.status == JobStatus.DONE, timeout=15000)
    menu = open_part_menu(qtbot, window, "piano")
    assert menu.rows["bass"].status_label.text() == "Has notes"
    click_in_popup(menu.rows["bass"])
    assert view.stage.slots == (StageSlot("piano", "bass"),)
    assert bar(window, "piano").part_button.text() == "Bass"
    qtbot.waitUntil(lambda: view.roll.layers and view.roll.layers[0].name == "Bass", timeout=15000)
    click(bar(window, "piano").back_button)
    assert view.stage.slots == (StageSlot("piano"),)
    assert not bar(window, "piano").back_button.isVisible()


def test_cancelar_la_transcripcion_desde_el_panel_de_trabajos(qtbot, window, tmp_path, engine):
    root = make_band_work(tmp_path / "banda")
    open_work(qtbot, window, root)
    open_lane_part(qtbot, window, "piano")
    click_in_popup(open_part_menu(qtbot, window, "piano").rows["guitar"].transcribe_button)
    job = window.queue.active_track_job(root, "guitar")
    pipeline_row = window.jobs_panel.pipeline_view.rows["transcribe-track"]
    qtbot.waitUntil(lambda: job.status == JobStatus.RUNNING, timeout=10000)
    window.jobs_dock.show()
    pipeline_row.set_expanded(True)
    click(pipeline_row.action)
    qtbot.waitUntil(lambda: job.status == JobStatus.CANCELLED and not window.queue.running_jobs(), timeout=10000)
    menu = open_part_menu(qtbot, window, "piano")
    assert menu.rows["guitar"].transcribe_button.isVisible()
    menu.close()


def test_la_tablatura_lee_el_bajo_y_los_visores_vuelven_al_reabrir(qtbot, window, tmp_path):
    root = make_band_work(tmp_path / "banda", has_bass_notes=True)
    open_work(qtbot, window, root)
    open_lane_part(qtbot, window, "piano")
    view, stage = window.work_view, window.work_view.stage
    click(window.header.part_buttons[HEADER["split"]])
    click(bar(window, "staff").viewer_button)
    viewer_menu = view.stage_slots.viewer_menu
    click_menu_action(qtbot, viewer_menu, viewer_menu.action_for("tablature"))
    assert stage.shown_viewers() == ("piano", "tablature")
    click_in_popup(open_part_menu(qtbot, window, "tablature").rows["bass"])
    assert stage.slots[1] == StageSlot("tablature", "bass")
    qtbot.waitUntil(lambda: len(view.tablature.tab_notes) == len(BASS_NOTES), timeout=15000)
    assert view.tablature.tuning == (28, 33, 38, 43)
    assert bar(window, "tablature").back_button.isVisible()

    def sounding() -> list[int]:
        tab = view.tablature.tab_notes
        return [view.tablature.tuning[string] + fret - 12 * octaves
                for string, fret, octaves in zip(tab.strings, tab.frets, tab.octaves, strict=True)]

    assert sounding() == [note["pitch"] for note in BASS_NOTES]
    view.controller.set_transpose(2)
    assert sounding() == [note["pitch"] + 2 for note in BASS_NOTES]
    combo = stage.tablature_options.instrument_combo
    assert combo.currentData() == "bass-4-string"
    click(combo)
    popup = combo.view()
    assert popup.isVisible()
    # Con la lista abierta se baja con las flechas hasta el ukelele y Enter lo elige (un clic recién abierta la
    # lista Qt lo ignora durante el intervalo de doble clic, y esperar cierra la lista en offscreen).
    steps = combo.findData("ukulele") - combo.currentIndex()
    key = Qt.Key.Key_Down if steps > 0 else Qt.Key.Key_Up
    for _ in range(abs(steps)):
        QTest.keyClick(popup, key)
    QTest.keyClick(popup, Qt.Key.Key_Return)
    assert view.tablature_instrument_id == "ukulele"
    assert view.tablature.tuning == load_catalog().get("ukulele").strings
    assert "Octave shift +" in bar(window, "tablature").notice_label.text()
    view.close_work()
    open_work(qtbot, window, root)
    assert stage.slots == (StageSlot("piano", "piano"), StageSlot("tablature", "bass"))
    assert view.tablature_instrument_id == "ukulele" and combo.currentData() == "ukulele"
    QApplication.sendEvent(combo, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(2, 2), QPoint(2, 2)))
    assert view.tablature_instrument_id == "" and combo.currentData() == "bass-4-string"
    assert read_view_file(root / "Transcripcion" / VIEW_FILE_NAME).tablature_instrument == ""
    combo.setCurrentIndex(combo.findData("ukulele"))
    combo.activated.emit(combo.currentIndex())
    view.close_work()
    open_work(qtbot, window, root)
    assert view.tablature_instrument_id == "ukulele" and combo.currentData() == "ukulele"
    assert stage.panes["tablature"].isVisible() and view.tablature.tuning == load_catalog().get("ukulele").strings


def test_un_aviso_largo_pasa_a_su_linea_entero_sin_ensanchar_la_barra(qtbot):
    """El aviso de un visor (el saxo sugerido, la octava corrida) no puede pedir más ancho: antes una barra de Keys con
    su aviso pedía 1549 px y la ventana con la barra lateral abierta no bajaba de 1918 px. Después se recortaba con
    elipsis; ahora va en la fila si entra y, si no, en su propia línea debajo de los controles, entero."""
    from layout_checks import find_cut_texts

    from zapada.app.work.stage import ViewerPane
    pane = ViewerPane("roll", QWidget())
    qtbot.addWidget(pane)
    bar = pane.bar
    bar.set_part("Saxo", QIcon())
    bar.set_viewer("Keys", QIcon())
    pane.resize(500, 300)
    pane.show()
    qtbot.waitExposed(pane)
    width_without_notice = bar.minimumWidth()
    notice = "Suggested: alto saxophone (calculated, may have errors) · Octave shift +1: the part does not fit " * 3
    bar.set_notice(notice)
    qtbot.waitUntil(lambda: bar.notice_label.wordWrap(), timeout=2000)
    QApplication.processEvents()
    assert bar.notice_label.isVisible() and bar.notice_label.text() == notice
    assert bar.minimumWidth() <= width_without_notice + 60
    assert bar.notice_label.geometry().top() >= bar.part_button.geometry().bottom()
    assert not find_cut_texts(pane)
    bar.set_notice("Octave shift +1")
    qtbot.waitUntil(lambda: not bar.notice_label.wordWrap(), timeout=2000)
    assert bar.notice_label.geometry().left() > bar.viewer_button.geometry().right()
    bar.set_notice("")
    assert not bar.notice_label.isVisible()
