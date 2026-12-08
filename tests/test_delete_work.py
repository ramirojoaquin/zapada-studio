"""Borrar una obra de la galería: qué se manda a la papelera, limpieza de ajustes, rechazo con trabajos y fallo."""
import json
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QMessageBox

from zapada.works import library
from zapada.app.library import library_view
from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.tasks.jobs import JobQueue
from zapada.app.library.library_view import LibraryView
from zapada.app.settings import AppSettings, work_key


def crear_obra(base: Path, nombre: str, proxy: Path | None = None, extra: str | None = None) -> Path:
    root = base / nombre
    transcripcion = root / "Transcripcion"
    (transcripcion / "midi").mkdir(parents=True)
    (root / "Video").mkdir()
    (root / "Video" / "original.mkv").write_text("video")
    documento = {"version": 1, "title": nombre, "duration": 10.0, "created": "2026-01-01T00:00:00+00:00"}
    if proxy is not None:
        proxy.parent.mkdir(parents=True, exist_ok=True)
        proxy.write_text("proxy")
        documento["proxy"] = str(proxy)
    (transcripcion / "obra.json").write_text(json.dumps(documento))
    if extra:
        (root / extra).write_text("mío")
    return root


class Papelera:
    """Papelera falsa: mueve a una carpeta del tmp; falla para las rutas pedidas."""

    def __init__(self, destino: Path, falla: set[Path] | None = None) -> None:
        self.destino = destino
        self.falla = falla or set()
        self.movidos: list[Path] = []

    def __call__(self, path: Path) -> bool:
        if path in self.falla:
            return False
        self.destino.mkdir(exist_ok=True)
        path.rename(self.destino / f"{len(self.movidos)}-{path.name}")
        self.movidos.append(path)
        return True


@pytest.fixture
def proxies(tmp_path, monkeypatch):
    carpeta = tmp_path / "proxies"
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(carpeta))
    return carpeta


def test_manda_a_la_papelera_la_carpeta_entera_y_el_proxy(tmp_path, proxies):
    root = crear_obra(tmp_path / "quick", "q1", proxy=proxies / "a-720-intra.mp4")
    papelera = Papelera(tmp_path / "trash")
    library.trash_work(root, papelera)
    assert not root.exists()
    assert not (proxies / "a-720-intra.mp4").exists()
    assert papelera.movidos == [root.resolve(), proxies / "a-720-intra.mp4"]


def test_una_carpeta_con_archivos_ajenos_solo_manda_lo_propio(tmp_path, proxies):
    root = crear_obra(tmp_path / "projects", "Mi proyecto", extra="notas-personales.txt")
    papelera = Papelera(tmp_path / "trash")
    library.trash_work(root, papelera)
    assert (root / "notas-personales.txt").read_text() == "mío"
    assert not (root / "Video").exists() and not (root / "Transcripcion").exists()
    assert root.is_dir()


def test_un_proxy_fuera_de_la_carpeta_de_proxies_no_se_toca(tmp_path, proxies):
    ajeno = tmp_path / "otro" / "video.mp4"
    root = crear_obra(tmp_path / "quick", "q1", proxy=ajeno)
    library.trash_work(root, Papelera(tmp_path / "trash"))
    assert ajeno.read_text() == "proxy"


def test_si_la_papelera_falla_no_se_mueve_nada_mas(tmp_path, proxies):
    proxy = proxies / "a-720-intra.mp4"
    root = crear_obra(tmp_path / "quick", "q1", proxy=proxy)
    papelera = Papelera(tmp_path / "trash", falla={root.resolve()})
    with pytest.raises(library.LibraryError):
        library.trash_work(root, papelera)
    assert (root / "Transcripcion" / "obra.json").is_file()
    assert proxy.is_file()
    assert papelera.movidos == []


def test_no_toca_una_carpeta_que_no_es_una_obra(tmp_path):
    carpeta = tmp_path / "cualquiera"
    carpeta.mkdir()
    with pytest.raises(library.LibraryError):
        library.trash_work(carpeta, Papelera(tmp_path / "trash"))
    assert carpeta.is_dir()


def test_olvidar_la_obra_borra_solo_sus_claves(tmp_path):
    ajustes = AppSettings(QSettings(str(tmp_path / "a.ini"), QSettings.Format.IniFormat))
    uno, otro = tmp_path / "uno", tmp_path / "otro"
    uno.mkdir()
    otro.mkdir()
    for root in (uno, otro):
        ajustes.set_work_state(root, 12.0, 80)
    ajustes.forget_work(uno)
    assert not [clave for clave in ajustes.store.allKeys() if work_key(uno) in clave]
    assert ajustes.work_speed(otro) == 80


@pytest.fixture
def ventana(qtbot, tmp_path, monkeypatch, proxies):
    ajustes = AppSettings(QSettings(str(tmp_path / "ajustes.ini"), QSettings.Format.IniFormat))
    monkeypatch.setattr(main_window, "move_path_to_trash", Papelera(tmp_path / "trash"))
    monkeypatch.setattr(library, "find_works", lambda: library.find_works_in(tmp_path / "quick", is_quick=True))
    ventana = main_window.MainWindow(ajustes)
    qtbot.addWidget(ventana)
    return ventana


def refrescar(qtbot, ventana, esperadas: int) -> None:
    ventana.library_view.refresh()
    qtbot.waitUntil(lambda: ventana.library_view.has_scanned
                    and len(ventana.library_view.entries) == esperadas, timeout=5000)


def test_borrar_desde_la_galeria_quita_la_tarjeta_y_los_ajustes(qtbot, ventana, tmp_path, monkeypatch):
    root = crear_obra(tmp_path / "quick", "q1")
    refrescar(qtbot, ventana, 1)
    ventana.settings.set_work_state(root, 5.0, 90)
    monkeypatch.setattr(main_window, "confirm_work_deletion", lambda title, parent: True)
    ventana.library_view.delete_requested.emit(root)
    qtbot.waitUntil(lambda: not ventana.library_view.entries, timeout=5000)
    assert not root.exists()
    assert not [clave for clave in ventana.settings.store.allKeys() if work_key(root) in clave]


def test_cancelar_la_confirmacion_no_toca_nada(qtbot, ventana, tmp_path, monkeypatch):
    root = crear_obra(tmp_path / "quick", "q1")
    refrescar(qtbot, ventana, 1)
    monkeypatch.setattr(main_window, "confirm_work_deletion", lambda title, parent: False)
    ventana.delete_work(root)
    assert (root / "Transcripcion" / "obra.json").is_file()


def test_se_niega_mientras_corre_un_trabajo_de_esa_obra(qtbot, ventana, tmp_path, monkeypatch):
    root = crear_obra(tmp_path / "quick", "q1")
    refrescar(qtbot, ventana, 1)
    monkeypatch.setattr(JobQueue, "has_active_jobs", lambda self, work_root=None: work_root == root)
    avisos = []
    monkeypatch.setattr(QMessageBox, "information", lambda *args: avisos.append(args[2]))
    monkeypatch.setattr(main_window, "confirm_work_deletion",
                        lambda title, parent: pytest.fail("no debe pedir confirmación"))
    ventana.delete_work(root)
    assert len(avisos) == 1 and "jobs in progress" in avisos[0]
    assert root.is_dir()


def test_si_la_papelera_falla_avisa_con_un_toast_y_deja_todo(qtbot, ventana, tmp_path, monkeypatch):
    root = crear_obra(tmp_path / "quick", "q1")
    refrescar(qtbot, ventana, 1)
    ventana.settings.set_work_state(root, 5.0, 90)
    monkeypatch.setattr(main_window, "move_path_to_trash", lambda path: False)
    monkeypatch.setattr(main_window, "confirm_work_deletion", lambda title, parent: True)
    ventana.delete_work(root)
    assert (root / "Transcripcion" / "obra.json").is_file()
    assert ventana.settings.work_speed(root) == 90
    assert len(ventana.toasts.toasts()) == 1


def test_la_tecla_suprimir_y_el_menu_piden_borrar(qtbot, tmp_path):
    root = crear_obra(tmp_path / "quick", "q1")
    vista = LibraryView()
    qtbot.addWidget(vista)
    vista.resize(900, 600)
    vista.show()
    vista._on_works_found(library.find_works(tmp_path / "projects", tmp_path / "quick"))
    vista.grid.setFocus()
    with qtbot.waitSignal(vista.delete_requested) as senal:
        QTest.keyClick(vista.grid, Qt.Key.Key_Delete)
    assert senal.args == [root]
    with qtbot.waitSignal(vista.delete_requested) as senal:
        vista._request_delete(vista.model.index(0))
    assert senal.args == [root]


def test_la_confirmacion_nombra_la_obra_y_usa_el_boton_de_peligro(qtbot, monkeypatch):
    capturado = {}

    def ejecutar(caja):
        capturado["texto"] = caja.text() + caja.informativeText()
        capturado["peligro"] = [boton for boton in caja.buttons() if boton.property("variant") == "danger-solid"]
        capturado["cancelar"] = caja.defaultButton().text()

    monkeypatch.setattr(QMessageBox, "exec", ejecutar)
    assert library_view.confirm_work_deletion("Nocturno 9") is False
    assert "Nocturno 9" in capturado["texto"] and "trash" in capturado["texto"]
    assert len(capturado["peligro"]) == 1
    assert capturado["cancelar"].replace("&", "") == "Cancel"


def test_el_toast_de_un_error_de_biblioteca_sigue_el_idioma(qtbot, ventana, tmp_path, monkeypatch):
    root = crear_obra(tmp_path / "quick", "q1")
    refrescar(qtbot, ventana, 1)
    monkeypatch.setattr(main_window, "move_path_to_trash", lambda path: False)
    monkeypatch.setattr(main_window, "confirm_work_deletion", lambda title, parent: True)
    ventana.delete_work(root)
    etiqueta = ventana.toasts.toasts()[0].findChildren(QLabel)[1]
    assert etiqueta.text().startswith("Could not move \"q1\" to the trash: Could not move ")
    assert install_language("es")
    try:
        assert etiqueta.text().startswith("No se pudo mover \"q1\" a la papelera: No se pudo mandar ")
    finally:
        install_language("en")


def test_manda_a_la_papelera_los_proxies_de_optimizar_de_la_obra(tmp_path, proxies, monkeypatch):
    from zapada.works import work

    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(proxies))
    root = crear_obra(tmp_path / "quick", "q1")
    documento = json.loads((root / "Transcripcion" / "obra.json").read_text())
    (root / "Transcripcion" / "obra.json").write_text(json.dumps({**documento, "id": "abc"}))
    proxies.mkdir()
    propios = [work.mix_proxy_path(root, "abc", "111111111111"), work.mix_proxy_path(root, "abc", "222222222222")]
    viejo = proxies / "abc-mix-333333333333.flac"
    ajenos = [proxies / "otra-mix-444444444444.flac", work.mix_proxy_path(tmp_path / "otra" / "q1", "abc", "555555555555")]
    for path in [*propios, viejo, *ajenos]:
        path.write_text("mezcla")
    papelera = Papelera(tmp_path / "trash")
    library.trash_work(root, papelera)
    assert papelera.movidos == [root.resolve(), *sorted(propios), viejo]
    assert all(path.is_file() for path in ajenos)
