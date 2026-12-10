"""Fuente de la letra en el panel Obra con clics reales (COMP-16): buscar en LRCLIB (servidor falso por
`ZAPADA_LRCLIB_URL`), pegar un texto, abrir un `.lrc`, volver a Whisper y no pisar lo corregido sin preguntar.

Nada corre el motor: `runner.run_stage` queda anotado y devuelve un trabajo falso. El reproductor de la mezcla es un
doble (tests/mix_player_double.py)."""
from __future__ import annotations

import functools
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from mix_player_double import FakeMixPlayer
from mix_work import make_mix_work, write_tone
from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog, QWidget

from zapada.app import main_window
from zapada.app.dialogs.command_palette import CommandPalette
from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.tasks.task_session import TaskSession
from zapada.app.work import work_loader
from zapada.app.work.work_view import WorkView
from zapada.lyrics.document import LyricsHeader, build_lyrics_document, write_lyrics_document
from zapada.lyrics.sources import SOURCE_LRC, SOURCE_LRCLIB, SOURCE_PASTED, read_provided
from zapada.works.modes import CHOSEN_BY_USER, MODE_BAND, ModeChoice
from zapada.works.work import WorkPaths

LEFT = Qt.MouseButton.LeftButton
SECONDS = 4.0
RECORDED_SEARCH = [
    {"id": 7, "trackName": "Canción", "artistName": "Ana", "albumName": "Uno", "duration": 4.0,
     "instrumental": False, "plainLyrics": "hola\nmundo", "syncedLyrics": "[00:01.00] hola\n[00:02.50] mundo"},
    {"id": 3, "trackName": "Canción", "artistName": "Ana", "albumName": "Dos", "duration": 90.0,
     "instrumental": True, "plainLyrics": "", "syncedLyrics": ""},
]


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


@pytest.fixture(autouse=True)
def english():
    install_language("en")
    yield
    install_language("en")


@pytest.fixture
def lrclib_server(monkeypatch):
    """Un servidor HTTP local que contesta `/api/search` con la respuesta grabada y anota lo que le pidieron."""
    requests: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            url = urlparse(self.path)
            requests.append({"path": url.path, "query": parse_qs(url.query), "agent": self.headers["User-Agent"]})
            body = json.dumps(RECORDED_SEARCH).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_arguments) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("ZAPADA_LRCLIB_URL", f"http://127.0.0.1:{server.server_port}")
    yield requests
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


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
    window.work_view.shutdown()


class Enqueued:
    """Lo que la vista pidió al motor: (etapa, argumentos extra) de cada trabajo de letra encolado, y las veces que la
    ventana preguntó si se reemplaza la letra corregida (`answer` es lo que contesta el usuario)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[str, ...]]] = []
        self.questions = 0
        self.answer = True

    def ask_lyrics_replacement(self) -> bool:
        self.questions += 1
        return self.answer

    def run_stage(self, _root, stage, score_file=None, extra_arguments=()):
        self.calls.append((stage, tuple(extra_arguments)))
        return object()


def make_work(root: Path, is_edited: bool = False) -> WorkPaths:
    """Obra de banda separada con una letra de Whisper en español (corregida a mano si `is_edited`)."""
    paths = make_mix_work(root, seconds=SECONDS, tones={"lead_vocals": 220.0, "bass": 110.0})
    write_tone(paths.audio_file, 220.0, SECONDS)
    document = json.loads(paths.work_file.read_text(encoding="utf-8"))
    document["mode"] = ModeChoice(MODE_BAND, CHOSEN_BY_USER).to_payload()
    paths.work_file.write_text(json.dumps(document), encoding="utf-8")
    header = LyricsHeader("es", "detected", 0.9, "large-v3", "int8_float16", SECONDS)
    word = {"text": "Hola", "start": 1.0, "end": 1.4, "score": 0.9, "chars": []}
    lyrics = build_lyrics_document([word], header, "jonatasgrosman/wav2vec2-large-xlsr-53-spanish")
    lyrics["is_edited"] = is_edited
    write_lyrics_document(paths.lyrics_file, lyrics)
    return paths


@pytest.fixture
def opened(qtbot, window, tmp_path, monkeypatch):
    """La obra abierta, con la cola cortada: lo que se encola queda en `enqueued.calls`."""
    def open_work(is_edited: bool = False):
        paths = make_work(tmp_path / "obra", is_edited)
        window.open_work(paths.root)
        qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
        view = window.work_view
        view.sidebar.show_page("work")
        enqueued = Enqueued()
        monkeypatch.setattr(view.runner, "run_stage", enqueued.run_stage)
        monkeypatch.setattr(window.tasks, "ask_lyrics_replacement", enqueued.ask_lyrics_replacement)
        monkeypatch.setattr(window.tasks, "_show_task_dialog", lambda _session: None)
        monkeypatch.setattr(TaskSession, "from_request", lambda *_arguments: object())
        return view, paths, enqueued
    return open_work


def click(widget: QWidget, position: QPoint | None = None) -> None:
    QApplication.processEvents()
    assert widget.isVisible() and widget.isEnabled(), widget
    QTest.mouseClick(widget, LEFT, Qt.KeyboardModifier.NoModifier, position or widget.rect().center())


def right_click(widget: QWidget) -> None:
    center = widget.rect().center()
    QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, center,
                                                     widget.mapToGlobal(center)))


def choose_source(qtbot, section, name: str) -> None:
    """Abre el menú "Otra fuente" con un clic y elige su acción con otro."""
    click(section.more_button)
    qtbot.waitUntil(section.menu.isVisible)
    action = getattr(section, f"{name}_action")
    assert action.isEnabled(), name
    QTest.mouseClick(section.menu, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     section.menu.actionGeometry(action).center())


def test_el_panel_dice_la_fuente_y_si_se_corrigio(qtbot, opened):
    view, _paths, _enqueued = opened()
    section = view.actions_panel.lyrics_source
    assert section.isVisible()
    assert section.status.text() == "Current lyrics: Whisper (transcribed from the voice)"
    assert section.edit_button.isEnabled() and not section.whisper_action.isEnabled()
    assert not section.credit.isVisible()


def test_buscar_en_lrclib_elige_un_resultado_y_encola_la_alineacion(qtbot, opened, lrclib_server):
    view, paths, enqueued = opened()
    section = view.actions_panel.lyrics_source
    choose_source(qtbot, section, "search")
    dialog = view.search_dialog
    assert dialog.isVisible() and dialog.title_edit.text() == "Prueba"
    assert lrclib_server == [], "nada sale a la red hasta que se aprieta Buscar"
    dialog.title_edit.setText("Canción")
    dialog.artist_edit.setText("Ana")
    click(dialog.search_button)
    qtbot.waitUntil(lambda: dialog.results.count() == 2, timeout=10000)
    assert lrclib_server[0]["path"] == "/api/search"
    assert lrclib_server[0]["query"]["track_name"] == ["Canción"] and lrclib_server[0]["query"]["artist_name"] == ["Ana"]
    assert lrclib_server[0]["agent"].startswith("Zapada Studio/") and "zapada.com.ar" in lrclib_server[0]["agent"]
    assert "with times" in dialog.results.item(0).text() and "instrumental" in dialog.results.item(1).text()
    assert not dialog.results.item(1).flags() & Qt.ItemFlag.ItemIsEnabled
    assert dialog.use_button.isEnabled()
    click(dialog.use_button)
    qtbot.waitUntil(lambda: view.search_dialog is None)
    assert enqueued.calls == [("lyrics", ("--provided",))]
    provided = read_provided(paths.lyrics_file.parent / "provided.json")
    assert provided.source == SOURCE_LRCLIB and provided.lrclib_id == 7
    assert [(line.text, line.start) for line in provided.lines] == [("hola", 1.0), ("mundo", 2.5)]


def test_cancelar_la_busqueda_no_encola_nada(qtbot, opened, lrclib_server):
    view, _paths, enqueued = opened()
    choose_source(qtbot, view.actions_panel.lyrics_source, "search")
    dialog = view.search_dialog
    assert not dialog.use_button.isEnabled()
    dialog.buttons.button(dialog.buttons.StandardButton.Cancel).click()
    qtbot.waitUntil(lambda: view.search_dialog is None)
    assert enqueued.calls == [] and lrclib_server == []


def test_pegar_un_texto_lo_encola_como_texto_pegado(qtbot, opened):
    view, paths, enqueued = opened()
    choose_source(qtbot, view.actions_panel.lyrics_source, "paste")
    dialog = view.paste_dialog
    assert not dialog.use_button.isEnabled()
    QTest.keyClicks(dialog.editor, "uno dos")
    QTest.keyClick(dialog.editor, Qt.Key.Key_Return)
    QTest.keyClicks(dialog.editor, "tres")
    click(dialog.use_button)
    qtbot.waitUntil(lambda: view.paste_dialog is None)
    assert enqueued.calls == [("lyrics", ("--provided",))]
    provided = read_provided(paths.lyrics_file.parent / "provided.json")
    assert provided.source == SOURCE_PASTED and [line.text for line in provided.lines] == ["uno dos", "tres"]


def test_abrir_un_lrc_lo_encola_con_sus_tiempos(qtbot, opened, tmp_path, monkeypatch):
    view, paths, enqueued = opened()
    lrc = tmp_path / "cancion.lrc"
    lrc.write_text("[00:01.00]hola\n[00:02.00]mundo\n", encoding="utf-8")
    monkeypatch.setattr("zapada.app.work.work_lyrics.QFileDialog.getOpenFileName",
                        lambda *_arguments: (str(lrc), ""))
    choose_source(qtbot, view.actions_panel.lyrics_source, "file")
    assert enqueued.calls == [("lyrics", ("--provided",))]
    provided = read_provided(paths.lyrics_file.parent / "provided.json")
    assert provided.source == SOURCE_LRC and provided.lines[1].start == 2.0


def test_un_archivo_sin_letra_avisa_y_no_encola(qtbot, opened, tmp_path, monkeypatch):
    view, _paths, enqueued = opened()
    empty = tmp_path / "vacio.lrc"
    empty.write_text("\n\n", encoding="utf-8")
    monkeypatch.setattr("zapada.app.work.work_lyrics.QFileDialog.getOpenFileName", lambda *_arguments: (str(empty), ""))
    with qtbot.waitSignal(view.message_posted, timeout=3000) as message:
        choose_source(qtbot, view.actions_panel.lyrics_source, "file")
    assert message.args[0].startswith("Lyrics: ") and enqueued.calls == []


def test_sin_idioma_conocido_lo_pregunta_y_si_se_cancela_no_encola(qtbot, opened, monkeypatch):
    view, paths, enqueued = opened()
    paths.lyrics_file.unlink()
    view.refresh_lyrics_source()
    asked: list[str] = []
    monkeypatch.setattr(QInputDialog, "getItem", lambda *arguments, **_keywords: (asked.append(arguments[1]), ("", False))[1])
    choose_source(qtbot, view.actions_panel.lyrics_source, "paste")
    QTest.keyClicks(view.paste_dialog.editor, "uno")
    click(view.paste_dialog.use_button)
    qtbot.waitUntil(lambda: view.paste_dialog is None)
    assert asked == ["Language of the lyrics"] and enqueued.calls == []


def test_volver_a_whisper_encola_la_letra_sin_argumentos(qtbot, opened):
    view, _paths, enqueued = opened(is_edited=True)
    section = view.actions_panel.lyrics_source
    assert "Corrected by hand" in section.status.text() and section.whisper_action.isEnabled()
    choose_source(qtbot, section, "whisper")
    assert enqueued.questions == 1 and enqueued.calls == [("lyrics", ())]


def test_lo_corregido_no_se_pisa_sin_preguntar(qtbot, opened):
    view, paths, enqueued = opened(is_edited=True)
    section = view.actions_panel.lyrics_source
    before = paths.lyrics_file.read_bytes()
    enqueued.answer = False
    choose_source(qtbot, section, "whisper")
    assert enqueued.questions == 1 and enqueued.calls == []
    enqueued.answer = True
    choose_source(qtbot, section, "whisper")
    assert enqueued.calls == [("lyrics", ())]
    # Rehacer la letra desde la lista de pasos también pregunta.
    enqueued.answer = False
    view.run_step("lyrics")
    assert enqueued.questions == 3 and len(enqueued.calls) == 1
    assert paths.lyrics_file.read_bytes() == before


def test_elegir_otra_fuente_con_lo_corregido_pregunta_y_si_se_niega_no_encola(qtbot, opened):
    view, _paths, enqueued = opened(is_edited=True)
    enqueued.answer = False
    choose_source(qtbot, view.actions_panel.lyrics_source, "paste")
    QTest.keyClicks(view.paste_dialog.editor, "uno")
    click(view.paste_dialog.use_button)
    qtbot.waitUntil(lambda: view.paste_dialog is None)
    assert enqueued.questions == 1 and enqueued.calls == []


def test_sin_correcciones_rehacer_la_letra_no_pregunta(qtbot, opened):
    view, _paths, enqueued = opened(is_edited=False)
    view.run_step("lyrics")
    assert enqueued.questions == 0 and enqueued.calls == [("lyrics", ())]


def test_hacer_todo_pregunta_si_la_letra_corregida_esta_entre_los_pasos(qtbot, opened, monkeypatch):
    view, _paths, enqueued = opened(is_edited=True)
    monkeypatch.setattr(view.runner, "remaining_plan", lambda _root: type("Plan", (), {"steps": ["lyrics"]})())
    enqueued.answer = False
    view.run_pipeline()
    assert enqueued.questions == 1 and enqueued.calls == []


def test_rehacer_la_letra_en_el_panel_de_trabajos_pide_confirmacion_y_al_cancelar_queda_intacta(qtbot, opened, window):
    _view, paths, enqueued = opened(is_edited=True)
    before = paths.lyrics_file.read_bytes()
    window.jobs_dock.show()
    panel = window.jobs_panel.pipeline_view
    panel.refresh()
    row = panel.rows["lyrics"]
    qtbot.waitUntil(row.isVisible)
    assert row.action.text() == "Redo"
    enqueued.answer = False
    click(row.action)
    assert row.confirm_box.isVisible() and enqueued.questions == 0
    click(row.confirm_button)
    assert enqueued.questions == 1, "Redo debe pedir confirmación de la letra corregida"
    assert enqueued.calls == [] and paths.lyrics_file.read_bytes() == before
    enqueued.answer = True
    click(row.action)
    click(row.confirm_button)
    assert enqueued.questions == 2 and enqueued.calls == [("lyrics", ())]


def test_rehacer_la_letra_sin_correcciones_en_el_panel_de_trabajos_no_pregunta(qtbot, opened, window):
    _view, _paths, enqueued = opened(is_edited=False)
    window.jobs_dock.show()
    panel = window.jobs_panel.pipeline_view
    panel.refresh()
    row = panel.rows["lyrics"]
    qtbot.waitUntil(row.isVisible)
    click(row.action)
    click(row.confirm_button)
    assert enqueued.questions == 0 and enqueued.calls == [("lyrics", ())]


def test_clic_derecho_en_el_estado_vuelve_a_whisper(qtbot, opened):
    view, _paths, enqueued = opened(is_edited=True)
    right_click(view.actions_panel.lyrics_source.status)
    assert enqueued.calls == [("lyrics", ())]


def test_el_credito_de_lrclib_solo_sale_con_esa_fuente(qtbot, opened):
    view, paths, _enqueued = opened()
    section = view.actions_panel.lyrics_source
    document = json.loads(paths.lyrics_file.read_text(encoding="utf-8"))
    document["source"] = SOURCE_LRCLIB
    paths.lyrics_file.write_text(json.dumps(document), encoding="utf-8")
    view.refresh_lyrics_source()
    assert section.credit.isVisible() and "LRCLIB" in section.credit.text()
    assert section.status.text().startswith("Current lyrics: LRCLIB, aligned with the voice")


def with_open_palette(window, act) -> None:
    """Ctrl+K y, ya abierta la paleta, `act(palette)`; si `act` falla la paleta se cierra igual."""
    errors: list[BaseException] = []
    opened_flag: list[bool] = []

    def run_when_open() -> None:
        palette = next((widget for widget in window.findChildren(CommandPalette) if widget.isVisible()), None)
        if palette is None:
            if not opened_flag:
                QTimer.singleShot(10, run_when_open)
            return
        opened_flag.append(True)
        try:
            act(palette)
        except BaseException as error:
            errors.append(error)
        if palette.isVisible():
            palette.reject()

    window.activateWindow()
    assert QTest.qWaitForWindowActive(window)
    QTimer.singleShot(0, run_when_open)
    QTest.keyClick(window, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
    assert opened_flag, "Ctrl+K no abrió la paleta"
    if errors:
        raise errors[0]


def test_la_paleta_ofrece_las_acciones_de_la_letra(qtbot, window, opened, lrclib_server):
    view, _paths, _enqueued = opened()
    shown: list[str] = []

    def choose(palette) -> None:
        QTest.keyClicks(palette.input, "lyrics")
        entries = [entry.label for entry in palette.model.entries]
        shown.extend(entries)
        row = entries.index("Search lyrics on LRCLIB...")
        rect = palette.list_view.visualRect(palette.model.index(row))
        QTest.mouseClick(palette.list_view.viewport(), LEFT, Qt.KeyboardModifier.NoModifier, rect.center())

    with_open_palette(window, choose)
    assert {"Search lyrics on LRCLIB...", "Paste lyrics...", "Open .lrc file...", "Back to Whisper lyrics",
            "Edit lyrics..."} <= set(shown)
    assert "Undo lyrics correction" not in shown, "sin el editor abierto no hay nada que deshacer"
    qtbot.waitUntil(lambda: view.search_dialog is not None and view.search_dialog.isVisible())
    view.search_dialog.reject()
    qtbot.waitUntil(lambda: view.search_dialog is None)
