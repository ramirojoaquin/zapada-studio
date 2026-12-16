"""Splitting a family into its instruments end to end: the main window with the real player and the mixer in its
process (conftest.py), over a band work whose Woodwinds the user never split (tests/curated_work.py).

With real clicks: Woodwinds starts as one track with the offer to split it, Split into instruments turns it into its
clarinet and saxophone (rows, lanes and the transcription of each one), and the row menu joins them again. The choice
is saved in curation.json and survives reopening the work."""
from __future__ import annotations

import io
from pathlib import Path

import pytest
from curated_work import read_decisions, write_curation
from mix_work import make_mix_work, mark_separation_done
from PySide6.QtCore import QSettings
from test_curated_tracks_e2e import choose_menu_action, controller, panel, rows
from test_mix_integration_e2e import TONES, open_band_work, open_tracks_panel, reopen
from test_mix_ui_e2e import click

from zapada.app import main_window
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import ACTIVE_STATUSES, JobStatus
from zapada.audio.analyze_tracks import analyze_tracks
from zapada.audio.track_spectrogram import (
    TrackSpectrogramStatus,
    spectrogram_tracks,
    track_spectrogram_dir,
    track_spectrogram_status,
)
from zapada.progress import ProgressReporter
from zapada.works.stages import TRACKS_ANALYSIS_STAGE
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool", "english")

WORK_ID = "band-family"
SECONDS = 20.0
MEMBERS = ("other/clarinet", "other/saxophone")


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
    assert "other/woodwind" in rows(window)
    assert not any(track in rows(window) for track in MEMBERS)
    assert section.split_cards["other/woodwind"].isVisible()
    assert controller(window).curated_tracks().unit("other/woodwind").is_family
    qtbot.waitUntil(lambda: "other/woodwind" in headers(window) and not headers(window) & set(MEMBERS), timeout=15000)


def test_a_family_starts_as_one_track_and_the_user_splits_and_joins_it(qtbot, window, joined_work, queued):
    open_band_work(qtbot, window, joined_work)
    open_tracks_panel(window)
    assert_joined(qtbot, window)
    card = panel(window).curation_section.split_cards["other/woodwind"]
    assert card.detail_label.text() == "The separation found 2 instruments in it. It sounds as one track."
    assert card.split_button.text() == "Split into instruments"

    click(card.split_button)
    assert all(rows(window)[track].isVisible() for track in MEMBERS)
    assert "other/woodwind" not in panel(window).curation_section.split_cards
    assert [(item["key"], item["action"]) for item in read_decisions(joined_work)] == [("other/woodwind", "split")]
    assert queued == list(MEMBERS)
    qtbot.waitUntil(lambda: set(MEMBERS) <= headers(window), timeout=15000)
    assert all(track in controller(window).mix_track_ids() for track in MEMBERS)

    reopen(qtbot, window, joined_work)
    open_tracks_panel(window)
    assert all(track in rows(window) for track in MEMBERS)

    choose_menu_action(qtbot, window, "other/woodwind", "Join its instruments into one track")
    assert_joined(qtbot, window)
    assert not any(track in controller(window).mix_track_ids() for track in MEMBERS)
    assert [(item["key"], item["action"]) for item in read_decisions(joined_work)] == [("other/woodwind", "join")]


def test_the_row_menu_and_the_palette_also_split_the_family(qtbot, window, joined_work, queued):
    open_band_work(qtbot, window, joined_work)
    open_tracks_panel(window)
    labels = [command.label for command in window.work_view.mix.palette_commands()]
    assert "Split Woodwinds into instruments" in labels
    choose_menu_action(qtbot, window, "other/woodwind", "Split into instruments")
    assert all(rows(window)[track].isVisible() for track in MEMBERS)
    assert queued == list(MEMBERS)
    join = next(command for command in window.work_view.mix.palette_commands()
                if command.label == "Join the instruments of Woodwinds into one track")
    join.run()
    assert not any(track in rows(window) for track in MEMBERS)


def finish_spectrogram_batch(window, root: Path) -> None:
    """What the queue would run for the spectrograms of the tracks: the step in this process, then the job ends."""
    queue = window.work_view.queue
    [job] = [job for job in queue.jobs if job.stage == TRACKS_ANALYSIS_STAGE and job.status in ACTIVE_STATUSES]
    analyze_tracks(WorkPaths(root), ProgressReporter(io.StringIO()), workers=2)
    queue._finish(job, JobStatus.DONE, exit_code=0)


def test_splitting_a_family_by_hand_computes_the_spectrograms_of_its_instruments(qtbot, window, joined_work, queued):
    paths = WorkPaths(joined_work)
    mark_separation_done(paths)
    window.work_view.queue._schedule = lambda: None
    open_band_work(qtbot, window, joined_work)
    open_tracks_panel(window)
    assert_joined(qtbot, window)
    run_pending = [job for job in window.work_view.queue.jobs if job.stage == TRACKS_ANALYSIS_STAGE]
    for job in run_pending:
        window.work_view.queue._finish(job, JobStatus.DONE, exit_code=0)
    analyze_tracks(paths, ProgressReporter(io.StringIO()), workers=2)
    assert track_spectrogram_status(paths, "other/woodwind") == TrackSpectrogramStatus.READY
    assert not any(track_spectrogram_status(paths, track) == TrackSpectrogramStatus.READY for track in MEMBERS)

    click(panel(window).curation_section.split_cards["other/woodwind"].split_button)
    qtbot.waitUntil(lambda: any(job.stage == TRACKS_ANALYSIS_STAGE and job.status in ACTIVE_STATUSES
                                for job in window.work_view.queue.jobs), timeout=15000)
    finish_spectrogram_batch(window, joined_work)
    assert all(track_spectrogram_status(paths, track) == TrackSpectrogramStatus.READY for track in MEMBERS)
    assert track_spectrogram_dir(paths, "other/clarinet").is_dir()

    choose_menu_action(qtbot, window, "other/woodwind", "Join its instruments into one track")
    assert_joined(qtbot, window)
    assert track_spectrogram_status(paths, "other/woodwind") == TrackSpectrogramStatus.READY
    assert "other/woodwind" in pending_or_ready_tracks(paths)


def pending_or_ready_tracks(paths: WorkPaths) -> list[str]:
    """Every track the work shows, with or without its spectrogram: the family after joining shows its own."""
    return [node.id for node in spectrogram_tracks(paths)]
