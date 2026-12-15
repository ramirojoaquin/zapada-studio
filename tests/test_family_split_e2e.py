"""Splitting a family into its instruments end to end: the main window with the real player and the mixer in its
process (conftest.py), over a band work whose Winds the user never split (tests/curated_work.py).

With real clicks: Winds starts as one track with the offer to split it, Split into instruments turns it into its
trumpet and saxophone (rows, lanes and the transcription of each one), and the row menu joins them again. The choice
is saved in curation.json and survives reopening the work."""
from __future__ import annotations

from pathlib import Path

import pytest
from curated_work import read_decisions, write_curation
from mix_work import make_mix_work
from PySide6.QtCore import QSettings
from test_curated_tracks_e2e import choose_menu_action, controller, panel, rows
from test_mix_integration_e2e import TONES, open_band_work, open_tracks_panel, reopen
from test_mix_ui_e2e import click

from zapada.app import main_window
from zapada.app.settings import AppSettings

pytestmark = pytest.mark.usefixtures("process_pool", "english")

WORK_ID = "band-family"
SECONDS = 20.0
MEMBERS = ("other/trumpet", "other/saxophone")


@pytest.fixture
def joined_work(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    paths = make_mix_work(tmp_path / "band", seconds=SECONDS, tones=TONES, work_id=WORK_ID)
    write_curation(paths, SECONDS, is_winds_split=False)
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
    """The tracks whose transcription the work queues (the job itself is not run)."""
    tracks = []
    monkeypatch.setattr(window.work_view.queue, "enqueue_track_transcription",
                        lambda work_root, track, *_args, **_kwargs: tracks.append(track))
    return tracks


def headers(window) -> set[str]:
    return set(window.work_view.multitrack.view.headers)


def assert_joined(qtbot, window) -> None:
    section = panel(window).curation_section
    assert "other/wind" in rows(window)
    assert not any(track in rows(window) for track in MEMBERS)
    assert section.split_cards["other/wind"].isVisible()
    assert controller(window).curated_tracks().unit("other/wind").is_family
    qtbot.waitUntil(lambda: "other/wind" in headers(window) and not headers(window) & set(MEMBERS), timeout=15000)


def test_a_family_starts_as_one_track_and_the_user_splits_and_joins_it(qtbot, window, joined_work, queued):
    open_band_work(qtbot, window, joined_work)
    open_tracks_panel(window)
    click(rows(window)["other"].expand_button)
    assert_joined(qtbot, window)
    card = panel(window).curation_section.split_cards["other/wind"]
    assert card.detail_label.text() == "The separation found 2 instruments in it. It sounds as one track."
    assert card.split_button.text() == "Split into instruments"

    click(card.split_button)
    assert all(rows(window)[track].isVisible() for track in MEMBERS)
    assert "other/wind" not in panel(window).curation_section.split_cards
    assert [(item["key"], item["action"]) for item in read_decisions(joined_work)] == [("other/wind", "split")]
    assert queued == list(MEMBERS)
    qtbot.waitUntil(lambda: set(MEMBERS) <= headers(window), timeout=15000)
    assert all(track in controller(window).mix_track_ids() for track in MEMBERS)

    reopen(qtbot, window, joined_work)
    open_tracks_panel(window)
    assert all(track in rows(window) for track in MEMBERS)

    choose_menu_action(qtbot, window, "other/wind", "Join its instruments into one track")
    assert_joined(qtbot, window)
    assert not any(track in controller(window).mix_track_ids() for track in MEMBERS)
    assert [(item["key"], item["action"]) for item in read_decisions(joined_work)] == [("other/wind", "join")]


def test_the_row_menu_and_the_palette_also_split_the_family(qtbot, window, joined_work, queued):
    open_band_work(qtbot, window, joined_work)
    open_tracks_panel(window)
    click(rows(window)["other"].expand_button)
    labels = [command.label for command in window.work_view.mix.palette_commands()]
    assert "Split Winds into instruments" in labels
    choose_menu_action(qtbot, window, "other/wind", "Split into instruments")
    assert all(rows(window)[track].isVisible() for track in MEMBERS)
    assert queued == list(MEMBERS)
    join = next(command for command in window.work_view.mix.palette_commands()
                if command.label == "Join the instruments of Winds into one track")
    join.run()
    assert not any(track in rows(window) for track in MEMBERS)
