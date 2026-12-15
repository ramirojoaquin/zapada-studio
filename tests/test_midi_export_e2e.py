"""Export MIDI with real clicks: the Work panel button opens the track list (the mixer's tree, with the tracks with
notes checked); a family check toggles its children, unchecking everything blocks the export, and on accept the job
gets exactly the checked tracks."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox
from test_mix_ui_e2e import click
from test_multitrack_e2e import band_work, english, open_band_work, window  # noqa: F401

from zapada.transcription.track_notes import record_track
from zapada.works.midi_export import midi_tracks
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool")

NOTES = ('{"version": 1, "source": "%s", "pedal": [], '
         '"notes": [{"pitch": 60, "start": 0.0, "end": 0.5, "velocity": 90}]}')


@pytest.fixture(autouse=True)
def confirm_quit_with_jobs(monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *arguments, **keywords: QMessageBox.StandardButton.Yes)


@pytest.fixture
def vocals_work(band_work):
    """The band work with notes in the lead and the backing vocals too (the Vocals family with 2 children)."""
    paths = WorkPaths(band_work)
    for track in ("lead_vocals", "backing_vocals"):
        notes_file = paths.midi_dir / f"track-{track}.notes.json"
        notes_file.write_text(NOTES % notes_file.stem, encoding="utf-8")
        record_track(paths, track, {"instrument": "voice", "instrument_choice": "suggested"})
    return band_work


def tick(check) -> None:
    click(check, QPoint(6, check.height() // 2))


def open_dialog(qtbot, window):
    view = window.work_view
    view.sidebar.show_page("export")
    click(view.export_panel.export_midi_button)
    qtbot.waitUntil(lambda: view.midi_export_dialog is not None and view.midi_export_dialog.isVisible())
    return view.midi_export_dialog


def test_the_dialog_lists_the_tree_with_the_tracks_with_notes_checked(qtbot, window, vocals_work):
    open_band_work(qtbot, window, vocals_work)
    dialog = open_dialog(qtbot, window)
    tracks = midi_tracks(vocals_work)
    assert {"piano", "lead_vocals", "backing_vocals"} <= tracks.with_notes
    checks = dialog.track_checks
    assert all(checks[track].isChecked() for track in tracks.with_notes if track in checks and not
               checks[track].isTristate())
    assert not checks["bass"].isChecked() and not checks["bass"].isEnabled()
    assert checks["vocals"].checkState() == Qt.CheckState.Checked
    assert not checks["lead_vocals"].isVisibleTo(dialog)
    click(dialog.track_carets["vocals"])
    assert checks["lead_vocals"].isVisibleTo(dialog) and checks["backing_vocals"].isVisibleTo(dialog)
    assert checks["lead_vocals"].parentWidget().layout().contentsMargins().left() > \
        checks["vocals"].parentWidget().layout().contentsMargins().left()


def test_a_family_check_toggles_its_children_and_shows_a_dash_when_only_some_are_checked(qtbot, window, vocals_work):
    open_band_work(qtbot, window, vocals_work)
    dialog = open_dialog(qtbot, window)
    click(dialog.track_carets["vocals"])
    checks = dialog.track_checks
    tick(checks["vocals"])
    assert not checks["lead_vocals"].isChecked() and not checks["backing_vocals"].isChecked()
    assert checks["vocals"].checkState() == Qt.CheckState.Unchecked
    tick(checks["lead_vocals"])
    assert checks["vocals"].checkState() == Qt.CheckState.PartiallyChecked
    tick(checks["vocals"])
    assert checks["lead_vocals"].isChecked() and checks["backing_vocals"].isChecked()
    assert checks["vocals"].checkState() == Qt.CheckState.Checked


def test_unchecking_every_track_blocks_the_export(qtbot, window, vocals_work):
    open_band_work(qtbot, window, vocals_work)
    dialog = open_dialog(qtbot, window)
    for track in ("vocals", "piano"):
        tick(dialog.track_checks[track])
    assert not dialog.selected_tracks() and not dialog.export_button.isEnabled() and dialog.error_label.text()
    tick(dialog.track_checks["piano"])
    assert dialog.export_button.isEnabled() and dialog.selected_tracks() == ("piano",)


def test_the_job_gets_the_checked_tracks(qtbot, window, vocals_work, tmp_path, monkeypatch):
    open_band_work(qtbot, window, vocals_work)
    view = window.work_view
    queued: list[list[str]] = []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *arguments, **keywords:
                                                                    (str(tmp_path / "parts.mid"), "")))
    monkeypatch.setattr(view.queue, "enqueue", lambda title, arguments, *rest, **keywords: queued.append(arguments))
    dialog = open_dialog(qtbot, window)
    click(dialog.track_carets["vocals"])
    tick(dialog.track_checks["lead_vocals"])
    tick(dialog.track_checks["piano"])
    click(dialog.export_button)
    assert len(queued) == 1
    arguments = queued[0]
    tracks = [arguments[index + 1] for index, argument in enumerate(arguments) if argument == "--track"]
    assert tracks == ["backing_vocals"]


def test_cancelling_the_dialog_asks_for_no_file_and_queues_nothing(qtbot, window, vocals_work, monkeypatch):
    open_band_work(qtbot, window, vocals_work)
    view = window.work_view
    asked: list[object] = []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *arguments, **keywords: asked.append(1)))
    dialog = open_dialog(qtbot, window)
    click(dialog.buttons.button(dialog.buttons.StandardButton.Cancel))
    assert not asked and not view.queue.jobs
