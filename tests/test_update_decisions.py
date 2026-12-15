"""The update settings (checking on by default, installing off) and the decision of what to do with a release found."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QSettings

from zapada.app.settings import AppSettings
from zapada.runtime import updates

UPDATE = updates.Update("0.5.0", "https://example.invalid/page", "https://example.invalid/z.AppImage", 1)


def make_settings(tmp_path, **stored) -> AppSettings:
    store = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    for key, value in stored.items():
        store.setValue(key.replace("__", "/"), value)
    return AppSettings(store)


def decide(skipped: str = "", is_manual: bool = False, is_install_automatic: bool = False, can_install: bool = True):
    return updates.decide(UPDATE, skipped, is_manual, is_install_automatic, can_install)


def test_a_fresh_installation_checks_automatically_and_never_installs_by_itself(tmp_path):
    settings = make_settings(tmp_path)
    assert settings.is_update_check_automatic and not settings.is_update_install_automatic
    assert settings.skipped_version == ""


def test_the_update_settings_are_saved(tmp_path):
    settings = make_settings(tmp_path)
    settings.is_update_check_automatic = False
    settings.is_update_install_automatic = True
    settings.skipped_version = "0.5.0"
    again = make_settings(tmp_path)
    assert not again.is_update_check_automatic and again.is_update_install_automatic
    assert again.skipped_version == "0.5.0"


@pytest.mark.parametrize("old_mode, is_automatic", [("off", False), ("notify", True), ("automatic", True)])
def test_the_old_three_way_setting_keeps_only_its_off(tmp_path, old_mode, is_automatic):
    assert make_settings(tmp_path, updates__mode=old_mode).is_update_check_automatic is is_automatic


def test_a_new_release_is_announced_and_never_installed_unless_the_person_chose_so():
    assert decide() == updates.ANNOUNCE


def test_a_skipped_version_is_ignored_and_a_newer_one_asks_again():
    assert decide(skipped="0.5.0") == updates.IGNORE
    assert decide(skipped="0.6.0") == updates.IGNORE
    assert decide(skipped="0.4.9") == updates.ANNOUNCE


def test_later_is_not_remembered_so_the_next_start_asks_again():
    assert decide(skipped="") == updates.ANNOUNCE


def test_a_manual_check_always_says_what_it_found_even_for_a_skipped_version():
    assert decide(skipped="0.5.0", is_manual=True) == updates.ANNOUNCE
    assert decide(skipped="0.5.0", is_manual=True, is_install_automatic=True) == updates.ANNOUNCE


def test_installing_automatically_installs_a_release_the_app_can_replace_itself_with():
    assert decide(is_install_automatic=True) == updates.INSTALL


def test_installing_automatically_still_respects_a_skipped_version_until_a_newer_one_appears():
    assert decide(skipped="0.5.0", is_install_automatic=True) == updates.IGNORE
    assert decide(skipped="0.4.0", is_install_automatic=True) == updates.INSTALL


def test_an_installation_that_cannot_replace_itself_is_only_announced_even_when_installing_automatically():
    assert decide(is_install_automatic=True, can_install=False) == updates.ANNOUNCE
