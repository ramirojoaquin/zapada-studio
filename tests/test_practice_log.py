"""Historial de práctica: tiempo total y semanal, racha de días, resumen por loop y el archivo practice.json."""
import json
from datetime import date, timedelta

import pytest

from zapada.audio.click import ClickSettings
from zapada.works.practice_log import (
    PracticeData,
    PracticeEntry,
    PracticeLogError,
    PracticeSettings,
    day_streak,
    read_practice_file,
    summarize_loops,
    total_seconds,
    week_seconds,
    write_practice_file,
)

HOY = date(2026, 12, 8)


def stretch(days_ago, seconds=60.0, loop=None, **extra):
    return PracticeEntry(HOY - timedelta(days=days_ago), seconds, 100, loop, **extra)


def test_total_and_weekly_time():
    entries = [stretch(0, 100), stretch(6, 50), stretch(7, 1000)]
    assert total_seconds(entries) == 1150
    assert week_seconds(entries, HOY) == 150


def test_streak_counts_consecutive_days_and_breaks_with_a_gap():
    assert day_streak([stretch(0), stretch(1), stretch(2), stretch(4)], HOY) == 3
    assert day_streak([], HOY) == 0


def test_the_streak_stays_alive_if_nothing_was_practiced_yet_today():
    assert day_streak([stretch(1), stretch(2)], HOY) == 2
    assert day_streak([stretch(2), stretch(3)], HOY) == 0


def test_summary_per_loop_joins_stretches_and_computes_the_accuracy():
    entries = [stretch(0, 30, (1.0, 2.0), chords_ok=3, chords_total=4),
                stretch(1, 30, (1.0004, 2.0), chords_ok=1, chords_total=4),
                stretch(1, 10)]
    summary = summarize_loops(entries)
    assert [row.loop for row in summary] == [(1.0, 2.0), None]
    assert summary[0].seconds == 60 and summary[0].chord_accuracy == 50.0
    assert summary[1].chord_accuracy is None


def test_missing_file_is_an_empty_history(tmp_path):
    contents = read_practice_file(tmp_path / "practice.json")
    assert contents.entries == [] and contents.settings.click == ClickSettings()


def test_file_roundtrip(tmp_path):
    path = tmp_path / "Transcripcion" / "practice.json"
    original = PracticeData(PracticeSettings(ClickSettings(True, 55, True, 2, 90.0), 45),
                            [stretch(0, 12.34, (1.5, 3.25), hits=5, wrong=1, chords_ok=4, chords_total=5)])
    write_practice_file(path, original)
    reread = read_practice_file(path)
    assert reread.settings == original.settings
    assert reread.entries == [PracticeEntry(HOY, 12.3, 100, (1.5, 3.25), 5, 1, 4, 5)]
    assert not path.with_name("practice.json.tmp").exists()


def test_broken_or_other_version_file_gives_a_coded_error(tmp_path):
    path = tmp_path / "practice.json"
    path.write_text("{no es json")
    with pytest.raises(PracticeLogError) as error:
        read_practice_file(path)
    assert error.value.info.code == "practice-unreadable"
    path.write_text(json.dumps({"version": 9}))
    with pytest.raises(PracticeLogError) as other:
        read_practice_file(path)
    assert other.value.info.code == "practice-version-unsupported"
