"""Editor de la letra con clics reales (COMP-17): elegir un verso, corregir su texto, arrastrar el verso, un borde y una
palabra en la tira de tiempo, unir y partir versos, pedir alinear uno de nuevo, deshacer (botón y Ctrl+Z), la paleta
y que lo corregido siga ahí al reabrir la obra.

Nada corre el motor: `runner.run_stage` queda anotado. El reproductor de la mezcla es un doble."""
from __future__ import annotations

import functools
import json
from pathlib import Path

import pytest
from mix_player_double import FakeMixPlayer
from mix_work import make_mix_work, write_tone
from PySide6.QtCore import QPoint, QPointF, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.work import work_loader
from zapada.app.work.work_view import WorkView
from zapada.lyrics.document import LyricsHeader, build_lyrics_document, write_lyrics_document
from zapada.lyrics.editing import verse_text
from zapada.works.modes import CHOSEN_BY_USER, MODE_BAND, ModeChoice
from zapada.works.work import WorkPaths

LEFT = Qt.MouseButton.LeftButton
NO_MODIFIER = Qt.KeyboardModifier.NoModifier
SECONDS = 30.0
VERSE_TEXTS = ["Hola mundo cruel de hoy.", "Canta la voz del mar.", "Todo vuelve a empezar."]
VERSE_STARTS = [1.0, 8.0, 15.0]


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
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[str, ...]]] = []

    def run_stage(self, _root, stage, score_file=None, extra_arguments=()):
        self.calls.append((stage, tuple(extra_arguments)))
        return object()


def make_work(root: Path) -> WorkPaths:
    """Obra de banda con una letra de Whisper de 3 versos de 5 palabras, separados por pausas largas."""
    paths = make_mix_work(root, seconds=SECONDS, tones={"lead_vocals": 220.0, "bass": 110.0})
    write_tone(paths.audio_file, 220.0, SECONDS)
    document = json.loads(paths.work_file.read_text(encoding="utf-8"))
    document["mode"] = ModeChoice(MODE_BAND, CHOSEN_BY_USER).to_payload()
    paths.work_file.write_text(json.dumps(document), encoding="utf-8")
    words = []
    for text, start in zip(VERSE_TEXTS, VERSE_STARTS, strict=True):
        for index, word in enumerate(text.split()):
            words.append({"text": word, "start": start + index * 0.6, "end": start + index * 0.6 + 0.5, "score": 0.9,
                          "chars": []})
    header = LyricsHeader("es", "detected", 0.9, "large-v3", "int8_float16", SECONDS)
    write_lyrics_document(paths.lyrics_file, build_lyrics_document(
        words, header, "jonatasgrosman/wav2vec2-large-xlsr-53-spanish"))
    return paths


def click(widget: QWidget, position: QPoint | None = None) -> None:
    QApplication.processEvents()
    assert widget.isVisible() and widget.isEnabled(), widget
    QTest.mouseClick(widget, LEFT, NO_MODIFIER, position or widget.rect().center())


def open_editor(qtbot, window, paths: WorkPaths, monkeypatch):
    window.open_work(paths.root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    view = window.work_view
    view.sidebar.show_page("work")
    enqueued = Enqueued()
    monkeypatch.setattr(view.runner, "run_stage", enqueued.run_stage)
    view.task_requested.disconnect(window.start_task)
    view.task_requested.connect(lambda request: request.enqueue())
    click(view.actions_panel.lyrics_source.edit_button)
    editor = view.lyrics_editor
    assert editor is not None and editor.isVisible()
    return view, editor, enqueued


def drag(widget: QWidget, start: QPointF, delta_x: float) -> None:
    """Agarra en `start`, se mueve `delta_x` píxeles con el botón apretado y suelta."""
    origin = start.toPoint()
    QTest.mousePress(widget, LEFT, NO_MODIFIER, origin)
    for step in range(1, 5):
        QTest.mouseMove(widget, origin + QPoint(round(delta_x * step / 4), 0))
    QTest.mouseRelease(widget, LEFT, NO_MODIFIER, origin + QPoint(round(delta_x), 0))


def stored_verses(paths: WorkPaths) -> list[dict]:
    return json.loads(paths.lyrics_file.read_text(encoding="utf-8"))["verses"]


def stored_texts(paths: WorkPaths) -> list[str]:
    return [verse_text(verse) for verse in stored_verses(paths)]


def select_row(editor, row: int) -> None:
    rect = editor.verse_list.visualItemRect(editor.verse_list.item(row))
    QTest.mouseClick(editor.verse_list.viewport(), LEFT, NO_MODIFIER, rect.center())
    assert editor.verse_list.currentRow() == row


def type_text(editor, text: str) -> None:
    editor.text_edit.selectAll()
    QTest.keyClicks(editor.text_edit, text)
    QTest.keyClick(editor.text_edit, Qt.Key.Key_Return)


def test_el_editor_muestra_los_versos_y_se_abre_con_el_primero(qtbot, window, tmp_path, monkeypatch):
    paths = make_work(tmp_path / "obra")
    _view, editor, _enqueued = open_editor(qtbot, window, paths, monkeypatch)
    assert editor.verse_list.count() == 3 and editor.verse_list.currentRow() == 0
    assert editor.text_edit.text() == VERSE_TEXTS[0]
    assert not editor.undo_button.isEnabled() and editor.merge_button.isEnabled()
    select_row(editor, 2)
    assert editor.text_edit.text().startswith("Todo") and not editor.merge_button.isEnabled()


def test_corregir_el_texto_lo_guarda_marca_la_letra_corregida_y_se_deshace(qtbot, window, tmp_path, monkeypatch):
    paths = make_work(tmp_path / "obra")
    view, editor, _enqueued = open_editor(qtbot, window, paths, monkeypatch)
    select_row(editor, 1)
    before = stored_texts(paths)[1]
    type_text(editor, "Canta la voz del cielo")
    assert stored_texts(paths)[1] == "Canta la voz del cielo"
    assert json.loads(paths.lyrics_file.read_text(encoding="utf-8"))["is_edited"] is True
    assert "Corrected by hand" in view.actions_panel.lyrics_source.status.text()
    click(editor.undo_button)
    assert stored_texts(paths)[1] == before and not editor.undo_button.isEnabled()


def test_arrastrar_el_verso_un_borde_y_una_palabra_mueve_los_tiempos(qtbot, window, tmp_path, monkeypatch):
    paths = make_work(tmp_path / "obra")
    _view, editor, _enqueued = open_editor(qtbot, window, paths, monkeypatch)
    select_row(editor, 1)
    timeline = editor.timeline
    start, end = editor.session.verse_span(1)

    # El verso entero: se agarra por su fila y se corre a la derecha.
    rect = timeline.verse_rect()
    drag(timeline, QPointF(rect.center().x(), rect.center().y()), 60)
    moved_start, moved_end = editor.session.verse_span(1)
    assert moved_start > start + 0.3 and moved_end - moved_start == pytest.approx(end - start, abs=0.01)
    assert stored_verses(paths)[1]["start"] == pytest.approx(moved_start)

    # El borde derecho: se agarra por su extremo y se achica el verso.
    rect = timeline.verse_rect()
    drag(timeline, QPointF(rect.right() - 1, rect.center().y()), -40)
    resized_start, resized_end = editor.session.verse_span(1)
    assert resized_start == pytest.approx(moved_start, abs=0.01) and resized_end < moved_end - 0.2

    # Una palabra: se agarra en su fila.
    word_before = editor.session.verses[1]["words"][2]["start"]
    rect = timeline.word_rect(2)
    drag(timeline, QPointF(rect.center().x(), rect.center().y()), 25)
    assert editor.session.verses[1]["words"][2]["start"] > word_before + 0.1
    assert stored_verses(paths)[1]["words"][2]["start"] == pytest.approx(
        editor.session.verses[1]["words"][2]["start"])


def test_deshacer_con_boton_y_con_ctrl_z_vuelve_cada_arrastre(qtbot, window, tmp_path, monkeypatch):
    paths = make_work(tmp_path / "obra")
    _view, editor, _enqueued = open_editor(qtbot, window, paths, monkeypatch)
    timeline = editor.timeline
    original = editor.session.verse_span(0)
    rect = timeline.verse_rect()
    drag(timeline, QPointF(rect.center().x(), rect.center().y()), 50)
    rect = timeline.verse_rect()
    drag(timeline, QPointF(rect.center().x(), rect.center().y()), 50)
    twice = editor.session.verse_span(0)
    assert twice[0] > original[0]
    click(editor.undo_button)
    once = editor.session.verse_span(0)
    assert original[0] < once[0] < twice[0]
    editor.activateWindow()
    QTest.keyClick(editor, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert editor.session.verse_span(0) == pytest.approx(original)
    assert stored_verses(paths)[0]["start"] == pytest.approx(original[0])


def test_unir_y_partir_versos(qtbot, window, tmp_path, monkeypatch):
    paths = make_work(tmp_path / "obra")
    _view, editor, _enqueued = open_editor(qtbot, window, paths, monkeypatch)
    click(editor.merge_button)
    assert len(stored_verses(paths)) == 2
    assert stored_texts(paths)[0] == f"{VERSE_TEXTS[0]} {VERSE_TEXTS[1]}"
    assert editor.verse_list.count() == 2

    editor.text_edit.setCursorPosition(len("Hola mundo "))
    click(editor.split_button)
    assert stored_texts(paths)[:2] == ["Hola mundo", "cruel de hoy. Canta la voz del mar."]
    click(editor.undo_button)
    click(editor.undo_button)
    assert stored_texts(paths) == VERSE_TEXTS


def test_alinear_de_nuevo_un_verso_encola_el_motor_con_su_indice(qtbot, window, tmp_path, monkeypatch):
    paths = make_work(tmp_path / "obra")
    _view, editor, enqueued = open_editor(qtbot, window, paths, monkeypatch)
    select_row(editor, 2)
    click(editor.realign_button)
    assert enqueued.calls == [("lyrics", ("--realign-verse", "2"))]


def test_cambiar_el_texto_deja_el_verso_marcado_para_alinear(qtbot, window, tmp_path, monkeypatch):
    paths = make_work(tmp_path / "obra")
    _view, editor, _enqueued = open_editor(qtbot, window, paths, monkeypatch)
    type_text(editor, "Una frase totalmente distinta de siempre")
    assert stored_verses(paths)[0]["needs_realign"] is True
    assert editor.verse_list.item(0).text().endswith("*")
    assert "realign" in editor.status.text()


def test_lo_corregido_sigue_al_cerrar_el_editor_y_reabrir_la_obra(qtbot, window, tmp_path, monkeypatch):
    paths = make_work(tmp_path / "obra")
    view, editor, _enqueued = open_editor(qtbot, window, paths, monkeypatch)
    select_row(editor, 2)
    type_text(editor, "Todo vuelve a nacer")
    click(editor.close_button)
    qtbot.waitUntil(lambda: view.lyrics_editor is None)

    window.open_work(paths.root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    reopened = window.work_view
    reopened.sidebar.show_page("work")
    assert "Corrected by hand" in reopened.actions_panel.lyrics_source.status.text()
    click(reopened.actions_panel.lyrics_source.edit_button)
    assert reopened.lyrics_editor.verse_list.count() == 3
    select_row(reopened.lyrics_editor, 2)
    assert reopened.lyrics_editor.text_edit.text() == "Todo vuelve a nacer"
    assert [verse_text(verse) for verse in reopened.lyrics_editor.session.verses][:2] == VERSE_TEXTS[:2]


def test_la_paleta_ofrece_deshacer_y_alinear_con_el_editor_abierto(qtbot, window, tmp_path, monkeypatch):
    paths = make_work(tmp_path / "obra")
    view, editor, enqueued = open_editor(qtbot, window, paths, monkeypatch)
    commands = {command.command_id: command for command in view.lyrics_palette_commands()}
    assert {"lyrics:search", "lyrics:paste", "lyrics:file", "lyrics:whisper", "lyrics:edit", "lyrics:undo",
            "lyrics:realign"} == set(commands)
    commands["lyrics:realign"].run()
    assert enqueued.calls == [("lyrics", ("--realign-verse", "0"))]
    rect = editor.timeline.verse_rect()
    drag(editor.timeline, QPointF(rect.center().x(), rect.center().y()), 50)
    assert editor.undo_button.isEnabled()
    commands["lyrics:undo"].run()
    assert not editor.undo_button.isEnabled()
    click(editor.close_button)
    qtbot.waitUntil(lambda: view.lyrics_editor is None)
    assert "lyrics:undo" not in {command.command_id for command in view.lyrics_palette_commands()}


def test_the_editor_closes_with_its_work(qtbot, window, tmp_path, monkeypatch):
    first = make_work(tmp_path / "first")
    second = make_work(tmp_path / "second")
    view, editor, enqueued = open_editor(qtbot, window, first, monkeypatch)
    window.open_work(second.root)
    qtbot.waitUntil(lambda: not view.sources_task.is_running, timeout=15000)
    assert view.lyrics_editor is None
    assert not editor.isVisible()
    assert enqueued.calls == []

    view.sidebar.show_page("work")
    click(view.actions_panel.lyrics_source.edit_button)
    assert view.lyrics_editor is not None
    window.show_library()
    assert view.lyrics_editor is None
