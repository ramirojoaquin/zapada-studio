"""The two grouping settings end to end: the main window with the real player and the mixer in its process
(conftest.py), over a band work whose Woodwinds family the rule splits at the default threshold and the user never
decided (tests/curated_work.py).

With real clicks in Settings: a higher split threshold joins the family in the open work's mixer, the mode "Ask once per
work" puts one question in the mixer that a click answers (Yes splits and queues the transcription of its instruments,
No keeps them together and records it), and the choice survives reopening the work."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from curated_work import write_curation
from mix_work import make_mix_work
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialogButtonBox
from test_curated_tracks_e2e import choose_menu_action, controller, panel, rows
from test_mix_integration_e2e import TONES, open_band_work, open_tracks_panel, reopen
from test_mix_ui_e2e import click

from zapada.app import main_window
from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.settings import AppSettings
from zapada.separation import grouping

pytestmark = pytest.mark.usefixtures("process_pool", "english")

SECONDS = 20.0
MEMBERS = ("other/clarinet", "other/saxophone")


@pytest.fixture
def undecided_work(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    monkeypatch.setenv(grouping.SPLIT_THRESHOLD_ENV, "70")
    monkeypatch.setenv(grouping.SPLIT_MODE_ENV, grouping.SPLIT_AUTOMATICALLY)
    paths = make_mix_work(tmp_path / "band", seconds=SECONDS, tones=TONES, work_id="band-grouping")
    write_curation(paths, SECONDS)
    payload = json.loads(paths.curation_file.read_text(encoding="utf-8"))
    payload["user_decisions"] = []
    paths.curation_file.write_text(json.dumps(payload), encoding="utf-8")
    return paths.root


@pytest.fixture
def window(qtbot, tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    yield window
    window.work_view.mix.popover.hide()
    window.work_view.shutdown()


@pytest.fixture
def queued(window, monkeypatch) -> list[str]:
    tracks = []
    monkeypatch.setattr(window.work_view.queue, "enqueue_track_transcription",
                        lambda work_root, track, *_args, **_kwargs: tracks.append(track))
    return tracks


def change_settings(qtbot, window, threshold: int | None = None, mode: str | None = None) -> SettingsDialog:
    dialog = SettingsDialog(window.settings, window)
    qtbot.addWidget(dialog)
    dialog.show()
    if threshold is not None:
        dialog.split_threshold_slider.setValue(threshold)
    if mode is not None:
        QTest.mouseClick(dialog.split_mode_choice.button(mode), Qt.MouseButton.LeftButton)
    save = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save)
    QTest.mouseClick(save, Qt.MouseButton.LeftButton)
    window.apply_settings(dialog.save())
    return dialog


def is_split(window) -> bool:
    return all(track in rows(window) for track in MEMBERS)


def is_joined(window) -> bool:
    return "other/woodwind" in rows(window) and not any(track in rows(window) for track in MEMBERS)


def test_the_dialog_shows_the_defaults_and_saves_both_settings(qtbot, window):
    dialog = SettingsDialog(window.settings, window)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.split_threshold_slider.value() == grouping.DEFAULT_SPLIT_THRESHOLD_PERCENT
    assert dialog.split_mode_choice.current() == grouping.SPLIT_AUTOMATICALLY
    assert [dialog.split_mode_choice.button(mode).text() for mode in grouping.SPLIT_MODES] == [
        "Split automatically", "Ask once per work", "Keep together"]
    change_settings(qtbot, window, threshold=85, mode=grouping.KEEP_TOGETHER)
    assert window.settings.split_threshold_percent == 85
    assert window.settings.split_mode == grouping.KEEP_TOGETHER
    assert window.settings.engine_environment[grouping.SPLIT_THRESHOLD_ENV] == "85"


def test_a_higher_threshold_joins_the_family_of_the_open_work(qtbot, window, undecided_work, queued):
    open_band_work(qtbot, window, undecided_work)
    open_tracks_panel(window)
    qtbot.waitUntil(lambda: is_split(window), timeout=15000)
    change_settings(qtbot, window, threshold=90)
    qtbot.waitUntil(lambda: is_joined(window), timeout=15000)
    change_settings(qtbot, window, threshold=70)
    qtbot.waitUntil(lambda: is_split(window), timeout=15000)


def test_keeping_together_joins_the_family(qtbot, window, undecided_work, queued):
    open_band_work(qtbot, window, undecided_work)
    open_tracks_panel(window)
    change_settings(qtbot, window, mode=grouping.KEEP_TOGETHER)
    qtbot.waitUntil(lambda: is_joined(window), timeout=15000)
    assert controller(window).curated_tracks().split_question() == ()


def is_whole_card_in_view(card) -> bool:
    """The card and its buttons lie inside the visible part of the Tracks panel's list."""
    viewport = panel(card.window()).scroll.viewport()
    top_left = card.mapTo(viewport, card.rect().topLeft())
    return viewport.rect().contains(top_left) and viewport.rect().contains(
        card.mapTo(viewport, card.rect().bottomRight()))


def test_ask_once_asks_one_question_and_yes_splits_and_queues_the_instruments(qtbot, window, undecided_work, queued):
    # A small screen: the rows fill the list and the question, below them, starts out of view.
    window.resize(1366, 768)
    open_band_work(qtbot, window, undecided_work)
    open_tracks_panel(window)
    change_settings(qtbot, window, mode=grouping.ASK_ONCE)
    section = panel(window).curation_section
    qtbot.waitUntil(lambda: section.split_question_card is not None, timeout=15000)
    card = section.split_question_card
    qtbot.waitUntil(lambda: is_whole_card_in_view(card), timeout=3000)
    assert card.title_label.text() == "Split the groups into their instruments?"
    assert is_joined(window)
    queued.clear()
    click(card.yes_button)
    qtbot.waitUntil(lambda: is_split(window), timeout=15000)
    assert section.split_question_card is None
    assert set(queued) <= set(MEMBERS)
    decisions = json.loads(controller(window)._mix_paths.curation_file.read_text(encoding="utf-8"))["user_decisions"]
    assert [(entry["key"], entry["action"]) for entry in decisions] == [("other/woodwind", "split")]
    reopen(qtbot, window, undecided_work)
    open_tracks_panel(window)
    assert is_split(window)
    assert panel(window).curation_section.split_question_card is None


def test_ask_once_no_keeps_the_family_together_and_never_asks_again(qtbot, window, undecided_work, queued):
    open_band_work(qtbot, window, undecided_work)
    open_tracks_panel(window)
    change_settings(qtbot, window, mode=grouping.ASK_ONCE)
    section = panel(window).curation_section
    qtbot.waitUntil(lambda: section.split_question_card is not None, timeout=15000)
    queued.clear()
    click(section.split_question_card.no_button)
    qtbot.waitUntil(lambda: section.split_question_card is None, timeout=15000)
    assert is_joined(window)
    assert queued == []
    reopen(qtbot, window, undecided_work)
    open_tracks_panel(window)
    assert panel(window).curation_section.split_question_card is None
    assert is_joined(window)


def test_a_member_removed_from_a_family_that_stays_a_track_sounds_inside_it(qtbot, window, undecided_work, queued):
    """Woodwinds is split by the rule, not by the person: without the saxophone it is one track again and keeps its
    sound, which the menu and the Discarded row both name."""
    open_band_work(qtbot, window, undecided_work)
    open_tracks_panel(window)
    qtbot.waitUntil(lambda: is_split(window), timeout=15000)
    choose_menu_action(qtbot, window, "other/saxophone", "Remove: leave it inside Woodwinds")
    section = panel(window).curation_section
    qtbot.waitUntil(lambda: "other/saxophone" in section.discarded_rows, timeout=15000)
    assert section.discarded_rows["other/saxophone"].detail_label.text() == "You removed it: it sounds in Woodwinds"
    assert "other/woodwind" in rows(window) and "other/saxophone" not in rows(window)
