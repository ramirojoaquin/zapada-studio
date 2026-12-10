"""Menú de la tarjeta de una obra: botón de tres puntos, clic derecho y cada acción (sin abrir nada de verdad)."""
import json
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QSettings, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QMessageBox

from zapada.app import main_window
from zapada.app.library.library_view import EditWorkDialog, LibraryView, menu_button_rect
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobStatus
from zapada.works import library
from zapada.works.work import WorkPaths


def crear_obra(base: Path, nombre: str, source_url: str = "https://example.com/v", kind: str = "video",
               con_midi: bool = True) -> Path:
    root = base / nombre
    transcripcion = root / "Transcripcion"
    (transcripcion / "midi").mkdir(parents=True)
    (root / "Video").mkdir()
    (root / "Video" / "original.mkv").write_text("video")
    documento = {"version": 1, "title": nombre, "duration": 10.0, "created": "2026-01-01T00:00:00+00:00",
                 "source_url": source_url, "kind": kind}
    (transcripcion / "obra.json").write_text(json.dumps(documento))
    if con_midi:
        (transcripcion / "midi" / "audio.notes.json").write_text("{}")
        (transcripcion / "midi" / "audio.mid").write_bytes(b"MThd-audio")
        (transcripcion / "midi" / "omr.notes.json").write_text("{}")
        (transcripcion / "midi" / "omr.mid").write_bytes(b"MThd-omr")
    return root


@pytest.fixture
def ventana(qtbot, tmp_path, monkeypatch):
    ajustes = AppSettings(QSettings(str(tmp_path / "ajustes.ini"), QSettings.Format.IniFormat))
    monkeypatch.setattr(library, "find_works", lambda: library.find_works_in(tmp_path / "quick", is_quick=True))
    ventana = main_window.MainWindow(ajustes)
    qtbot.addWidget(ventana)
    monkeypatch.setattr(ventana.queue, "_schedule", lambda: None)
    abiertos = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: abiertos.append(url) or True)
    ventana.abiertos = abiertos
    monkeypatch.setattr(QMessageBox, "question", lambda *argumentos, **opciones: QMessageBox.StandardButton.Yes)
    return ventana


def refrescar(qtbot, ventana, esperadas: int) -> None:
    ventana.library_view.refresh()
    qtbot.waitUntil(lambda: ventana.library_view.has_scanned
                    and len(ventana.library_view.entries) == esperadas, timeout=5000)


def mostrar(qtbot, ventana) -> None:
    ventana.resize(1200, 800)
    ventana.show()
    qtbot.waitExposed(ventana)


def menu_de(ventana, fila: int = 0) -> QMenu:
    return ventana.library_view.build_card_menu(ventana.library_view.model.index(fila))


def accion(menu: QMenu, texto: str):
    return next(action for action in menu.actions() if action.text() == texto)


def test_el_menu_trae_las_entradas_en_orden(qtbot, ventana, tmp_path):
    crear_obra(tmp_path / "quick", "q1")
    refrescar(qtbot, ventana, 1)
    textos = [action.text() for action in menu_de(ventana).actions() if not action.isSeparator()]
    assert textos == ["Open", "Show steps", "Edit...", "Recreate...", "Show in folder", "Export score...",
                      "Copy source link", "Delete..."]


def test_el_boton_de_tres_puntos_abre_el_menu(qtbot, ventana, tmp_path, monkeypatch):
    crear_obra(tmp_path / "quick", "q1")
    refrescar(qtbot, ventana, 1)
    mostrar(qtbot, ventana)
    abiertos = []
    monkeypatch.setattr(LibraryView, "exec_card_menu", staticmethod(lambda menu, position: abiertos.append(menu)))
    vista = ventana.library_view.grid
    boton = menu_button_rect(vista.visualRect(ventana.library_view.model.index(0)))
    QTest.mouseClick(vista.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, boton.center())
    assert len(abiertos) == 1
    assert "Edit..." in [action.text() for action in abiertos[0].actions()]


def test_un_clic_fuera_del_boton_no_abre_el_menu(qtbot, ventana, tmp_path, monkeypatch):
    crear_obra(tmp_path / "quick", "q1")
    refrescar(qtbot, ventana, 1)
    mostrar(qtbot, ventana)
    monkeypatch.setattr(LibraryView, "exec_card_menu", staticmethod(lambda menu, position: pytest.fail("no debe abrir el menú")))
    vista = ventana.library_view.grid
    rect = vista.visualRect(ventana.library_view.model.index(0))
    QTest.mouseClick(vista.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(rect.left() + 30, rect.top() + 30))


def test_clic_derecho_abre_el_mismo_menu(qtbot, ventana, tmp_path, monkeypatch):
    crear_obra(tmp_path / "quick", "q1")
    refrescar(qtbot, ventana, 1)
    mostrar(qtbot, ventana)
    abiertos = []
    monkeypatch.setattr(LibraryView, "exec_card_menu", staticmethod(lambda menu, position: abiertos.append(menu)))
    vista = ventana.library_view.grid
    rect = vista.visualRect(ventana.library_view.model.index(0))
    ventana.library_view._show_card_menu(rect.center())
    assert len(abiertos) == 1


def test_editar_escribe_el_titulo(qtbot, ventana, tmp_path, monkeypatch):
    root = crear_obra(tmp_path / "quick", "q1")
    refrescar(qtbot, ventana, 1)

    def ejecutar(dialogo):
        dialogo.title_edit.setText("Nuevo título")
        return EditWorkDialog.DialogCode.Accepted

    monkeypatch.setattr(EditWorkDialog, "exec", ejecutar)
    accion(menu_de(ventana), "Edit...").trigger()
    qtbot.waitUntil(lambda: ventana.library_view.model.visible[0].title == "Nuevo título", timeout=5000)
    assert json.loads(WorkPaths(root).work_file.read_text())["title"] == "Nuevo título"


def test_editar_con_trabajos_en_marcha_queda_deshabilitado_con_motivo(qtbot, ventana, tmp_path):
    root = crear_obra(tmp_path / "quick", "q1")
    refrescar(qtbot, ventana, 1)
    ventana.library_view.set_activity({root: 0.5}, {})
    menu = menu_de(ventana)
    for texto in ("Edit...", "Recreate..."):
        assert not accion(menu, texto).isEnabled()
        assert "job is running" in accion(menu, texto).toolTip()


def test_recrear_encola_fetch_con_copia_y_el_pipeline_sigue(qtbot, ventana, tmp_path, monkeypatch):
    origen = tmp_path / "fuente.mp4"
    origen.write_text("video")
    root = crear_obra(tmp_path / "quick", "q1", source_url=origen.resolve().as_uri())
    refrescar(qtbot, ventana, 1)
    monkeypatch.setattr(main_window, "confirm_work_recreation", lambda title, parent: True)
    ventana.recreate_work(root)
    trabajo = ventana.queue.jobs[0]
    assert trabajo.stage == "fetch"
    assert trabajo.arguments == ["fetch", str(origen.resolve()), str(root), "--title", "q1", "--force"]
    assert trabajo.before_start is not None
    assert len(ventana.tasks.sessions) == 1 and ventana.tasks.sessions[0].fetch_job is trabajo
    ventana.tasks.sessions[0].start_pipeline(root)
    assert [job.stage for job in ventana.queue.jobs] == ["fetch", "detect-mode", "analyze"]


def test_recrear_sin_la_fuente_explica_y_no_hace_nada(qtbot, ventana, tmp_path, monkeypatch):
    root = crear_obra(tmp_path / "quick", "q1", source_url=(tmp_path / "borrado.mp4").as_uri())
    refrescar(qtbot, ventana, 1)
    avisos = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: avisos.append(args[2]))
    monkeypatch.setattr(main_window, "confirm_work_recreation",
                        lambda title, parent: pytest.fail("no debe pedir confirmación"))
    ventana.recreate_work(root)
    assert len(avisos) == 1 and "not available" in avisos[0]
    assert not ventana.queue.jobs and not ventana.tasks.sessions


def test_recrear_cancelado_no_encola(qtbot, ventana, tmp_path, monkeypatch):
    root = crear_obra(tmp_path / "quick", "q1")
    refrescar(qtbot, ventana, 1)
    monkeypatch.setattr(main_window, "confirm_work_recreation", lambda title, parent: False)
    ventana.recreate_work(root)
    assert not ventana.queue.jobs


def exportar(menu: QMenu, formato: str) -> None:
    submenu = accion(menu, "Export score...").menu()
    next(action for action in submenu.actions() if action.text() == formato).trigger()


def test_exportar_midi_copia_la_mejor_fuente(qtbot, ventana, tmp_path, monkeypatch):
    crear_obra(tmp_path / "quick", "q1")
    refrescar(qtbot, ventana, 1)
    destino = tmp_path / "salida.mid"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(destino), ""))
    exportar(menu_de(ventana), "MIDI")
    assert destino.read_bytes() == b"MThd-audio"
    assert not ventana.queue.jobs
    ventana.settings.default_source = "omr"
    exportar(menu_de(ventana), "MIDI")
    assert destino.read_bytes() == b"MThd-omr"


def test_exportar_midi_cancelado_no_escribe(qtbot, ventana, tmp_path, monkeypatch):
    crear_obra(tmp_path / "quick", "q1")
    refrescar(qtbot, ventana, 1)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: ("", ""))
    exportar(menu_de(ventana), "MIDI")
    assert not list(tmp_path.glob("*.mid"))


def test_sin_notas_exportar_midi_avisa_y_no_pregunta_donde_guardar(qtbot, ventana, tmp_path, monkeypatch):
    crear_obra(tmp_path / "quick", "q1", con_midi=False)
    refrescar(qtbot, ventana, 1)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: pytest.fail("no debe preguntar"))
    exportar(menu_de(ventana), "MIDI")


def test_exportar_el_pdf_sin_partitura_la_genera_y_despues_pregunta_donde_guardar(qtbot, ventana, tmp_path,
                                                                                  monkeypatch):
    root = crear_obra(tmp_path / "quick", "q1")
    refrescar(qtbot, ventana, 1)
    destino = tmp_path / "partitura.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(destino), ""))
    exportar(menu_de(ventana), "PDF")
    assert [job.stage for job in ventana.queue.jobs] == ["score"]
    sesion = ventana.tasks.sessions[-1]
    dialogo = ventana.tasks.dialogs[sesion]
    assert dialogo.isVisible() and dialogo.title_label.text() == "Generating score"
    assert dialogo.final_button.text() == "Export PDF..."
    assert not destino.exists()
    paths = WorkPaths(root)
    paths.score_dir.mkdir(parents=True, exist_ok=True)
    for sufijo in ("musicxml", "tempo.json"):
        (paths.score_dir / f"audio.{sufijo}").write_text("{}")
    (paths.score_dir / "audio.pdf").write_bytes(b"%PDF-score")
    ventana.queue._finish(ventana.queue.jobs[0], JobStatus.DONE, exit_code=0)
    assert destino.read_bytes() == b"%PDF-score"
    assert not dialogo.isVisible()


def test_exportar_el_pdf_con_la_partitura_lista_no_encola_nada(qtbot, ventana, tmp_path, monkeypatch):
    root = crear_obra(tmp_path / "quick", "q1")
    paths = WorkPaths(root)
    paths.score_dir.mkdir(parents=True, exist_ok=True)
    for sufijo in ("musicxml", "tempo.json"):
        (paths.score_dir / f"audio.{sufijo}").write_text("{}")
    (paths.score_dir / "audio.pdf").write_bytes(b"%PDF-score")
    refrescar(qtbot, ventana, 1)
    destino = tmp_path / "partitura.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(destino), ""))
    exportar(menu_de(ventana), "PDF")
    assert destino.read_bytes() == b"%PDF-score"
    assert not ventana.queue.jobs


def test_copiar_el_enlace_pone_la_url_en_el_portapapeles(qtbot, ventana, tmp_path):
    crear_obra(tmp_path / "quick", "q1", source_url="https://example.com/watch?v=1")
    refrescar(qtbot, ventana, 1)
    QApplication.clipboard().clear()
    accion(menu_de(ventana), "Copy source link").trigger()
    assert QApplication.clipboard().text() == "https://example.com/watch?v=1"


def test_una_obra_de_archivo_local_no_ofrece_copiar_el_enlace(qtbot, ventana, tmp_path):
    crear_obra(tmp_path / "quick", "q1", source_url=(tmp_path / "x.mp4").as_uri())
    refrescar(qtbot, ventana, 1)
    assert "Copy source link" not in [action.text() for action in menu_de(ventana).actions()]


def test_mostrar_en_la_carpeta_llama_al_abridor(qtbot, ventana, tmp_path):
    root = crear_obra(tmp_path / "quick", "q1")
    refrescar(qtbot, ventana, 1)
    accion(menu_de(ventana), "Show in folder").trigger()
    assert ventana.abiertos == [QUrl.fromLocalFile(str(root))]


def test_borrar_sigue_pidiendo_la_obra(qtbot, ventana, tmp_path, monkeypatch):
    monkeypatch.setattr(main_window, "confirm_work_deletion", lambda title, parent: False)
    root = crear_obra(tmp_path / "quick", "q1")
    refrescar(qtbot, ventana, 1)
    pedidos = []
    ventana.library_view.delete_requested.connect(pedidos.append)
    accion(menu_de(ventana), "Delete...").trigger()
    assert pedidos == [root]


def test_importando_queda_mostrar_progreso_y_lo_demas_deshabilitado(qtbot, ventana, tmp_path):
    ventana.library_view.set_activity({tmp_path / "nueva": 0.2}, {tmp_path / "nueva": "Nueva"})
    menu = menu_de(ventana)
    assert accion(menu, "Show import progress").isEnabled()
    for texto in ("Open", "Edit...", "Recreate..."):
        assert not accion(menu, texto).isEnabled()


def test_doble_clic_en_una_tarjeta_abre_la_obra_una_sola_vez(qtbot, ventana, tmp_path):
    crear_obra(tmp_path / "quick", "Una")
    refrescar(qtbot, ventana, 1)
    mostrar(qtbot, ventana)
    aperturas = []
    ventana.library_view.open_requested.connect(aperturas.append)
    grid = ventana.library_view.grid
    centro = grid.visualRect(ventana.library_view.model.index(0)).center()
    QTest.mouseClick(grid.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, centro)
    QTest.mouseDClick(grid.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, centro)
    assert len(aperturas) == 1
