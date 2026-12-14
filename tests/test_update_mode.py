"""The "Updates" setting: Automatic by default."""
from __future__ import annotations

from PySide6.QtCore import QSettings

from zapada.app.settings import AppSettings
from zapada.runtime import updates


def make_settings(tmp_path, file_name: str = "settings.ini", **stored) -> AppSettings:
    store = QSettings(str(tmp_path / file_name), QSettings.Format.IniFormat)
    for key, value in stored.items():
        store.setValue(key.replace("__", "/"), value)
    return AppSettings(store)


def test_a_fresh_installation_updates_automatically(tmp_path):
    assert make_settings(tmp_path).update_mode == updates.AUTOMATIC == updates.DEFAULT_MODE


def test_the_mode_is_saved_and_an_unknown_value_falls_back_to_the_default(tmp_path):
    settings = make_settings(tmp_path)
    settings.update_mode = updates.NOTIFY
    assert make_settings(tmp_path).update_mode == updates.NOTIFY
    settings.store.setValue("updates/mode", "sometimes")
    assert settings.update_mode == updates.AUTOMATIC
