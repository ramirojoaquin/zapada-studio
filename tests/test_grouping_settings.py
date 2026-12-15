"""The grouping settings: stored in QSettings, clamped and validated, published to the readers and the engines."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QSettings

from zapada.app.settings import AppSettings
from zapada.separation import grouping


@pytest.fixture
def settings(tmp_path) -> AppSettings:
    return AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))


def test_defaults(settings):
    assert settings.split_threshold_percent == grouping.DEFAULT_SPLIT_THRESHOLD_PERCENT == 70
    assert settings.split_mode == grouping.SPLIT_AUTOMATICALLY


def test_values_persist_and_reach_the_engines(settings, tmp_path):
    settings.split_threshold_percent = 55
    settings.split_mode = grouping.ASK_ONCE
    again = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    assert (again.split_threshold_percent, again.split_mode) == (55, grouping.ASK_ONCE)
    assert again.engine_environment[grouping.SPLIT_THRESHOLD_ENV] == "55"
    assert again.engine_environment[grouping.SPLIT_MODE_ENV] == grouping.ASK_ONCE


def test_out_of_range_and_unknown_values_fall_back(settings):
    settings.split_threshold_percent = 250
    assert settings.split_threshold_percent == grouping.MAX_SPLIT_THRESHOLD_PERCENT
    settings.store.setValue("tracks/split_mode", "bogus")
    assert settings.split_mode == grouping.DEFAULT_SPLIT_MODE


def test_publishing_sets_what_the_readers_follow(settings, monkeypatch):
    monkeypatch.delenv(grouping.SPLIT_THRESHOLD_ENV, raising=False)
    monkeypatch.delenv(grouping.SPLIT_MODE_ENV, raising=False)
    settings.split_threshold_percent = 40
    settings.split_mode = grouping.KEEP_TOGETHER
    settings.publish_grouping()
    assert grouping.read_grouping_settings() == grouping.GroupingSettings(40, grouping.KEEP_TOGETHER)
