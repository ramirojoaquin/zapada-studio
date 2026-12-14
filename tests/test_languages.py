"""Language discovery and the interface direction: the languages on offer are the compiled .qm files, each one named in
itself, right-to-left languages mirror the windows, and the musical canvases stay left to right whatever the
language."""
from __future__ import annotations

import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialogButtonBox, QGraphicsScene, QWidget
from test_multitrack_e2e import band_work, open_band_work, window  # noqa: F401
from ui_clicks import click

from zapada.app import i18n
from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.i18n import SYSTEM_LANGUAGE, available_languages, install_language, resolve_language
from zapada.app.player.timeline import TimelineWidget
from zapada.app.settings import AppSettings
from zapada.app.ui.gpu import RhiCanvas
from zapada.app.ui.layout_direction import RIGHT_TO_LEFT_LANGUAGES, apply_layout_direction, is_right_to_left
from zapada.app.viewers.score.score_view import ScoreGraphicsView
from zapada.app.viewers.score.static_staff import StaticStaff
from zapada.audio.playback_clock import PlaybackClock
from zapada.runtime.installers import linguist_tool, update_translations
from zapada.runtime.translation_languages import TRANSLATION_TARGETS

pytestmark = pytest.mark.usefixtures("process_pool")

LEFT_TO_RIGHT = Qt.LayoutDirection.LeftToRight
RIGHT_TO_LEFT = Qt.LayoutDirection.RightToLeft
NATIVE_NAMES = {
    "en": "English", "es": "Español", "pt_BR": "Português (Brasil)", "pt_PT": "Português (Portugal)",
    "fr": "Français", "de": "Deutsch", "it": "Italiano", "nl": "Nederlands", "pl": "Polski", "ru": "Русский",
    "uk": "Українська", "tr": "Türkçe", "cs": "Čeština", "sv": "Svenska", "da": "Dansk", "nb": "Norsk bokmål",
    "fi": "Suomi", "el": "Ελληνικά", "hu": "Magyar", "ro": "Română", "ca": "Català", "ja": "日本語",
    "zh_CN": "简体中文", "zh_TW": "繁體中文", "ko": "한국어", "vi": "Tiếng Việt", "id": "Bahasa Indonesia",
    "th": "ไทย", "hi": "हिन्दी", "ar": "العربية", "he": "עברית", "fa": "فارسی",
}
ARABIC_TEXTS = {("SettingsDialog", "Language"): "اللغة", ("MainWindow", "Settings saved."): "تم حفظ الإعدادات."}


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path):
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "config"))


@pytest.fixture(autouse=True)
def restore_language(qapp):
    yield
    install_language("en")


@pytest.fixture
def fake_translations(tmp_path, monkeypatch):
    """A translations folder with the compiled files of Spanish, German and Arabic (empty: only their names count)."""
    for code in ("es", "de", "ar"):
        (tmp_path / f"zapada_{code}.qm").write_bytes(b"")
    monkeypatch.setattr(i18n, "TRANSLATIONS_DIR", tmp_path)


def test_the_shipped_languages_are_english_and_every_compiled_file():
    assert (i18n.TRANSLATIONS_DIR / "zapada_es.qm").is_file()
    codes = [code for code, _name in available_languages()]
    assert "en" in codes and set(codes) - {"en"} == set(i18n.compiled_languages())
    assert dict(available_languages())["es"] == "Español"


def test_the_languages_come_from_the_compiled_files_sorted_by_native_name(fake_translations):
    names = [name for _code, name in available_languages()]
    assert names == sorted(names, key=str.casefold)
    assert dict(available_languages()) == {"en": "English", "es": "Español", "de": "Deutsch", "ar": "العربية"}
    assert names[:2] == ["Deutsch", "English"]


def test_system_follows_the_operating_system_language_with_english_as_fallback(fake_translations, monkeypatch):
    monkeypatch.setattr(i18n, "system_ui_languages", lambda: ["fr-FR", "de-AT", "en-US"])
    assert resolve_language(SYSTEM_LANGUAGE) == "de"
    monkeypatch.setattr(i18n, "system_ui_languages", lambda: ["fr-FR", "en-US"])
    assert resolve_language(SYSTEM_LANGUAGE) == "en"
    assert resolve_language("es") == "es"


def test_the_setting_accepts_system_and_every_available_language_only(tmp_path, fake_translations):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    for value in (SYSTEM_LANGUAGE, "de", "en"):
        settings.language = value
        assert settings.language == value
    settings.language = "fr"
    assert settings.language == SYSTEM_LANGUAGE


def test_the_settings_dialog_lists_system_then_each_language_and_saves_the_choice(qtbot, tmp_path, fake_translations):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    dialog = SettingsDialog(settings)
    qtbot.addWidget(dialog)
    combo = dialog.language_combo
    assert [combo.itemData(index) for index in range(combo.count())] == [SYSTEM_LANGUAGE, "de", "en", "es", "ar"]
    assert [combo.itemText(index) for index in range(1, combo.count())] == ["Deutsch", "English", "Español", "العربية"]
    combo.setCurrentIndex(combo.findData("de"))
    assert dialog.save() and settings.language == "de"
    combo.setCurrentIndex(combo.findData(SYSTEM_LANGUAGE))
    assert dialog.save() and settings.language == SYSTEM_LANGUAGE


def test_installing_system_resolves_it_and_keeps_english_when_nothing_matches(qapp, monkeypatch):
    monkeypatch.setattr(i18n, "system_ui_languages", lambda: ["es-AR", "es"])
    assert install_language(SYSTEM_LANGUAGE)
    assert QApplication.translate("Shortcuts", "Undo") != "Undo"
    monkeypatch.setattr(i18n, "system_ui_languages", lambda: ["sw-KE"])
    assert install_language(SYSTEM_LANGUAGE)
    assert QApplication.translate("Shortcuts", "Undo") == "Undo"


def test_the_right_to_left_languages_are_the_expected_ones():
    assert {"ar", "he", "fa", "ur"} == RIGHT_TO_LEFT_LANGUAGES
    assert all(is_right_to_left(code) for code in ("ar", "he", "fa", "ur", "ar_EG", "he-IL"))
    assert not any(is_right_to_left(code) for code in ("en", "es", "pt_BR", "zh_CN", "de"))


def test_a_language_without_translation_never_mirrors_the_windows(qapp):
    assert not install_language("ur")
    assert QGuiApplication.layoutDirection() == LEFT_TO_RIGHT


def test_each_musical_canvas_is_left_to_right_under_a_right_to_left_language(qtbot):
    apply_layout_direction("ar")
    try:
        clock = PlaybackClock()
        parent = QWidget()
        qtbot.addWidget(parent)
        canvases = [RhiCanvas(parent), TimelineWidget(clock, parent), StaticStaff(parent),
                    ScoreGraphicsView(QGraphicsScene(), parent)]
        assert parent.layoutDirection() == RIGHT_TO_LEFT
        assert [canvas.layoutDirection() for canvas in canvases] == [LEFT_TO_RIGHT] * len(canvases)
    finally:
        apply_layout_direction("en")


def test_the_whole_window_mirrors_but_every_canvas_in_it_stays_left_to_right(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    canvases = [*window.findChildren(RhiCanvas), *window.findChildren(TimelineWidget),
                *window.findChildren(ScoreGraphicsView), *window.findChildren(StaticStaff)]
    assert len(canvases) > 3
    apply_layout_direction("he")
    try:
        QApplication.processEvents()
        assert window.layoutDirection() == RIGHT_TO_LEFT
        assert window.header.layoutDirection() == RIGHT_TO_LEFT
        assert all(canvas.layoutDirection() == LEFT_TO_RIGHT for canvas in canvases)
    finally:
        apply_layout_direction("en")
    assert window.layoutDirection() == LEFT_TO_RIGHT


def test_update_translations_writes_every_catalog_but_compiles_none_left_unfinished(tmp_path):
    assert TRANSLATION_TARGETS["es"] == "es_ES"
    stale = tmp_path / "zapada_de.qm"
    stale.write_bytes(b"an older, finished build")
    assert update_translations(tmp_path, {"de": "de_DE", "ar": "ar"}) == 0
    for code in ("de", "ar"):
        assert (tmp_path / f"zapada_{code}.ts").stat().st_size > 0
        assert not (tmp_path / f"zapada_{code}.qm").exists()


def test_the_settings_dialog_names_every_language_of_the_list_in_itself(qtbot, tmp_path, monkeypatch):
    for code in TRANSLATION_TARGETS:
        (tmp_path / f"zapada_{code}.qm").write_bytes(b"")
    monkeypatch.setattr(i18n, "TRANSLATIONS_DIR", tmp_path)
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    dialog = SettingsDialog(settings)
    qtbot.addWidget(dialog)
    combo = dialog.language_combo
    shown = {combo.itemData(index): combo.itemText(index) for index in range(1, combo.count())}
    assert shown == NATIVE_NAMES
    assert len(set(shown.values())) == len(shown)


@pytest.fixture
def arabic_translation(tmp_path, monkeypatch) -> Path:
    """A translations folder with only Arabic, compiled from a catalog of a few texts (the rest stays English)."""
    root = ET.Element("TS", version="2.1", language="ar")
    for (context_name, source), translation in ARABIC_TEXTS.items():
        context = ET.SubElement(root, "context")
        ET.SubElement(context, "name").text = context_name
        message = ET.SubElement(context, "message")
        ET.SubElement(message, "source").text = source
        ET.SubElement(message, "translation").text = translation
    directory = tmp_path / "i18n"
    directory.mkdir()
    catalog = directory / "zapada_ar.ts"
    ET.ElementTree(root).write(catalog, encoding="utf-8", xml_declaration=True)
    subprocess.run([linguist_tool("pyside6-lrelease"), "-silent", str(catalog), "-qm",
                    str(catalog.with_suffix(".qm"))], check=True, capture_output=True)
    monkeypatch.setattr(i18n, "TRANSLATIONS_DIR", directory)
    return directory


def choose_in_combo(qtbot, combo: QComboBox, value: str) -> None:
    """Opens the list with a click and walks to the option with the arrows and Enter, as a person does."""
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


def test_choosing_arabic_in_the_settings_mirrors_the_window_and_keeps_the_canvases(
        qtbot, window, band_work, arabic_translation):
    open_band_work(qtbot, window, band_work)
    dialog = SettingsDialog(window.settings, window)
    qtbot.addWidget(dialog)
    dialog.show()
    choose_in_combo(qtbot, dialog.language_combo, "ar")
    click(dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save))
    assert dialog.result() == SettingsDialog.DialogCode.Accepted
    window.apply_settings(dialog.save())  # what MainWindow.show_settings does once the dialog returns
    QApplication.processEvents()
    assert window.settings.language == "ar"
    assert QApplication.translate("MainWindow", "Settings saved.") == ARABIC_TEXTS[("MainWindow", "Settings saved.")]
    assert window.layoutDirection() == RIGHT_TO_LEFT
    assert window.header.layoutDirection() == RIGHT_TO_LEFT
    canvases = [*window.findChildren(RhiCanvas), *window.findChildren(TimelineWidget),
                *window.findChildren(ScoreGraphicsView), *window.findChildren(StaticStaff)]
    assert len(canvases) > 3
    assert all(canvas.layoutDirection() == LEFT_TO_RIGHT for canvas in canvases)
