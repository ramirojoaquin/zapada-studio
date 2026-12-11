"""Language discovery and the interface direction: the languages on offer are the compiled .qm files, right-to-left
languages mirror the windows, and the musical canvases stay left to right whatever the language."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QGraphicsScene, QWidget
from test_multitrack_e2e import band_work, open_band_work, window  # noqa: F401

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
from zapada.runtime.installers import update_translations
from zapada.runtime.translation_languages import TRANSLATION_TARGETS

pytestmark = pytest.mark.usefixtures("process_pool")

LEFT_TO_RIGHT = Qt.LayoutDirection.LeftToRight
RIGHT_TO_LEFT = Qt.LayoutDirection.RightToLeft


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
    assert settings.language == "en"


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
    monkeypatch.setattr(i18n, "system_ui_languages", lambda: ["ja-JP"])
    assert install_language(SYSTEM_LANGUAGE)
    assert QApplication.translate("Shortcuts", "Undo") == "Undo"


def test_the_right_to_left_languages_are_the_expected_ones():
    assert {"ar", "he", "fa", "ur"} == RIGHT_TO_LEFT_LANGUAGES
    assert all(is_right_to_left(code) for code in ("ar", "he", "fa", "ur", "ar_EG", "he-IL"))
    assert not any(is_right_to_left(code) for code in ("en", "es", "pt_BR", "zh_CN", "de"))


def test_a_language_without_translation_never_mirrors_the_windows(qapp):
    assert not install_language("ar")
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


def test_update_translations_writes_and_compiles_one_file_per_listed_language(tmp_path):
    assert TRANSLATION_TARGETS["es"] == "es_ES"
    assert update_translations(tmp_path, {"de": "de_DE", "ar": "ar"}) == 0
    for code in ("de", "ar"):
        assert (tmp_path / f"zapada_{code}.ts").stat().st_size > 0
        assert (tmp_path / f"zapada_{code}.qm").is_file()
