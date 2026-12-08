"""Idioma de la letra en el panel Obra con clics reales (decisión 5, LYR-08): sobre una obra de banda con letra
detectada en español, elegir otro idioma lo guarda en obra.json y deja la etapa de letra desactualizada en el panel de
trabajos; volver al idioma detectado la deja hecha, y el clic derecho vuelve a "Detectar automáticamente".

El reproductor de la mezcla es un doble (tests/mix_player_double.py): nada abre un dispositivo de sonido."""
from __future__ import annotations

import functools
import json
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QWidget

from mix_player_double import FakeMixPlayer
from mix_work import make_mix_work, write_tone
from zapada.app import main_window
from zapada.app.work import work_loader
from zapada.app.i18n import install_language
from zapada.app.work.lyrics_language import LANGUAGE_NAMES, has_word_alignment, language_name, ordered_languages
from zapada.app.settings import AppSettings
from zapada.app.work.work_view import WorkView
from zapada.lyrics.align_models import ALIGN_MODELS
from zapada.lyrics.document import LYRICS_LANGUAGE_KEY, LyricsHeader, build_lyrics_document, write_lyrics_document
from zapada.lyrics.language import WHISPER_LANGUAGES
from zapada.works.modes import CHOSEN_BY_USER, MODE_BAND, ModeChoice
from zapada.works.work import WorkPaths

LEFT = Qt.MouseButton.LeftButton
SECONDS = 4.0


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


def make_band_work_with_spanish_lyrics(root: Path) -> WorkPaths:
    """Obra de banda separada, con voz principal y una letra que Whisper detectó en español."""
    paths = make_mix_work(root, seconds=SECONDS, tones={"lead_vocals": 220.0, "bass": 110.0})
    write_tone(paths.audio_file, 220.0, SECONDS)
    document = json.loads(paths.work_file.read_text(encoding="utf-8"))
    document["mode"] = ModeChoice(MODE_BAND, CHOSEN_BY_USER).to_payload()
    paths.work_file.write_text(json.dumps(document), encoding="utf-8")
    header = LyricsHeader("es", "detected", 0.577, "large-v3", "int8_float16", SECONDS)
    word = {"text": "Hola", "start": 1.0, "end": 1.4, "score": 0.9, "chars": []}
    write_lyrics_document(paths.lyrics_file, build_lyrics_document(
        [word], header, "jonatasgrosman/wav2vec2-large-xlsr-53-spanish"))
    return paths


def click(widget: QWidget, position: QPoint | None = None) -> None:
    QApplication.processEvents()
    assert widget.isVisible() and widget.isEnabled(), widget
    QTest.mouseClick(widget, LEFT, Qt.KeyboardModifier.NoModifier, position or widget.rect().center())


def choose_in_combo(qtbot, combo: QComboBox, value: str) -> None:
    """Abre la lista con un clic, se mueve con las flechas (saltan los separadores) y elige con Enter."""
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


def right_click(widget: QWidget) -> None:
    center = widget.rect().center()
    QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, center,
                                                     widget.mapToGlobal(center)))


def fixed_language(paths: WorkPaths) -> str | None:
    return json.loads(paths.work_file.read_text(encoding="utf-8")).get(LYRICS_LANGUAGE_KEY)


def test_elegir_el_idioma_de_la_letra_la_deja_desactualizada_en_trabajos(qtbot, window, tmp_path):
    paths = make_band_work_with_spanish_lyrics(tmp_path / "obra")
    window.open_work(paths.root)
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    view = window.work_view
    view.sidebar.show_page("work")
    section = view.actions_panel.lyrics_language
    assert section.isVisible()
    assert section.combo.currentText() == "Detect automatically"
    assert section.status.text() == f"Current lyrics: {language_name('es')}, detected (58 % sure)"
    assert section.combo.itemText(section.combo.findData("hr")).endswith("(verses only)")
    assert not section.combo.itemText(section.combo.findData("en")).endswith("(verses only)")
    window.jobs_dock.show()
    row = window.jobs_panel.pipeline_view.rows["lyrics"]
    assert row.status.text().startswith("Done ")

    choose_in_combo(qtbot, section.combo, "en")
    assert fixed_language(paths) == "en"
    assert row.status.text() == "Outdated: the lyrics language changed"
    assert "Redo Lyrics in the Jobs panel" in section.status.text()

    # Fijar el mismo idioma que se detectó no obliga a rehacer.
    choose_in_combo(qtbot, section.combo, "es")
    assert fixed_language(paths) == "es"
    assert row.status.text().startswith("Done ")
    assert "Redo" not in section.status.text()

    right_click(section.combo)
    assert section.combo.currentText() == "Detect automatically"
    assert fixed_language(paths) is None
    assert row.status.text().startswith("Done ")


def test_cada_idioma_de_whisper_tiene_nombre_y_los_alineados_van_primero():
    assert set(LANGUAGE_NAMES) == set(WHISPER_LANGUAGES) and len(WHISPER_LANGUAGES) == 100
    ordered = ordered_languages()
    aligned = [code for code in ordered if has_word_alignment(code)]
    assert ordered[:len(aligned)] == aligned and len(aligned) == len(ALIGN_MODELS)
    install_language("es")
    assert language_name("es") == "Español" and language_name("ar") == "Árabe"
    names = [language_name(code) for code in ordered_languages()[:len(aligned)]]
    assert names.index("Alemán") < names.index("Árabe") < names.index("Catalán")
