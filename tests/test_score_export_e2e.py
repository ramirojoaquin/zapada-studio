"""Export score with real clicks.

The Export panel button opens the dialog of the whole work: the parts to include (all checked), the full score and/or
one file per part (in a folder or a zip), PDF and/or MusicXML, a folder and a name. The bar of a viewer opens the
dialog of the part it shows, which writes it for its own instrument or another one (with tablature for a fretted one).
The request each dialog hands to ScoreActions has exactly what was chosen, and ScoreActions queues the export-score job
(a transcribed work needs no draft score; a score work makes its score first)."""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QFileDialog, QMessageBox, QPushButton
from test_export_dialog_e2e import choose_in_combo
from test_mix_ui_e2e import click
from test_multitrack_e2e import band_work, open_band_work, window  # noqa: F401
from test_stage_e2e import open_lane_part

from zapada.app.ui.data_names import instrument_name
from zapada.runtime import addons
from zapada.transcription.track_notes import record_track
from zapada.works import score_export
from zapada.works.score_export import (
    CONTAINER_FOLDER,
    CONTAINER_SINGLE,
    CONTAINER_ZIP,
    FORMAT_MIDI,
    FORMAT_MUSICXML,
    FORMAT_MXL,
    FORMAT_PDF,
    LABEL_CREDIT,
    PAPERS,
)
from zapada.works.stages import EXPORT_SCORE_STAGE
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool")

NOTES = ('{"version": 1, "source": "%s", "pedal": [], '
         '"notes": [{"pitch": 60, "start": 0.0, "end": 0.5, "velocity": 90}]}')


@pytest.fixture(autouse=True)
def confirm_quit_with_jobs(monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *arguments, **keywords: QMessageBox.StandardButton.Yes)


@pytest.fixture
def vocals_work(band_work):
    """The band work with notes in the lead and the backing vocals too (3 parts with notes)."""
    paths = WorkPaths(band_work)
    for track in ("lead_vocals", "backing_vocals"):
        notes_file = paths.midi_dir / f"track-{track}.notes.json"
        notes_file.write_text(NOTES % notes_file.stem, encoding="utf-8")
        record_track(paths, track, {"instrument": "voice", "instrument_choice": "suggested"})
    return band_work


@pytest.fixture
def requests(window, monkeypatch):
    """The requests ScoreActions receives from the dialogs."""
    received = []
    monkeypatch.setattr(window.work_view.score_actions, "export_to_folder",
                        lambda root, title, request: received.append(request))
    return received


def tick(check) -> None:
    click(check, QPoint(6, check.height() // 2))


def open_dialog(qtbot, window, out_folder):
    view = window.work_view
    view.sidebar.show_page("export")
    click(view.export_panel.export_score_button)
    qtbot.waitUntil(lambda: view.score_export_dialog is not None and view.score_export_dialog.isVisible())
    dialog = view.score_export_dialog
    dialog.folder_edit.setText(str(out_folder))
    return dialog


def test_the_full_score_with_every_part_as_pdf_is_the_default(qtbot, window, vocals_work, requests, tmp_path):
    open_band_work(qtbot, window, vocals_work)
    dialog = open_dialog(qtbot, window, tmp_path / "out")
    assert dialog.pdf_check.isChecked() and not dialog.musicxml_check.isChecked()
    assert dialog.full_score_check.isChecked() and not dialog.part_files_check.isChecked()
    assert dialog.checklist.isVisibleTo(dialog) and not dialog.container.isVisibleTo(dialog)
    assert set(dialog.track_checks) == {"piano", "lead_vocals", "backing_vocals"}
    assert all(check.isChecked() for check in dialog.track_checks.values())
    assert dialog.export_button.isEnabled() and not dialog.error_label.text()
    click(dialog.export_button)
    request, = requests
    assert request.formats == (FORMAT_PDF,) and request.tracks == () and request.output_dir == tmp_path / "out"
    assert request.is_full_score and not request.is_part_files
    assert request.name == "Test" and request.work_root == vocals_work
    assert request.paper in PAPERS and request.labels[LABEL_CREDIT]
    assert request.part_names["piano"] == dialog.track_checks["piano"].text()
    assert not dialog.isVisible()


def test_an_unchecked_part_is_left_out_of_the_full_score(qtbot, window, vocals_work, requests, tmp_path):
    open_band_work(qtbot, window, vocals_work)
    dialog = open_dialog(qtbot, window, tmp_path / "out")
    tick(dialog.track_checks["backing_vocals"])
    click(dialog.export_button)
    assert set(requests[0].tracks) == {"piano", "lead_vocals"}


def test_one_musicxml_file_per_part_in_a_zip(qtbot, window, vocals_work, requests, tmp_path):
    open_band_work(qtbot, window, vocals_work)
    dialog = open_dialog(qtbot, window, tmp_path / "out")
    tick(dialog.part_files_check)
    assert dialog.container.isVisibleTo(dialog) and dialog.names_label.isVisibleTo(dialog)
    assert dialog.container.current() == CONTAINER_FOLDER
    tick(dialog.full_score_check)
    click(dialog.container.button(CONTAINER_ZIP))
    click(dialog.pdf_check)
    click(dialog.musicxml_check)
    dialog.name_edit.setText("Chart")
    assert "Chart - " in dialog.names_label.text() and ".zip" in dialog.names_label.text()
    click(dialog.export_button)
    request, = requests
    assert request.formats == (FORMAT_MUSICXML,) and request.tracks == ()
    assert not request.is_full_score and request.is_part_files and request.parts_container == CONTAINER_ZIP
    assert request.name == "Chart"


def test_musicxml_mxl_and_midi_are_picked_with_clicks_and_each_format_says_what_it_is_for(
        qtbot, window, vocals_work, requests, tmp_path):
    open_band_work(qtbot, window, vocals_work)
    dialog = open_dialog(qtbot, window, tmp_path / "out")
    notes = (dialog.pdf_note, dialog.musicxml_note, dialog.mxl_note, dialog.midi_note)
    assert all(note.isVisibleTo(dialog) and note.text() for note in notes)
    assert "Sibelius" in dialog.musicxml_note.text() and "DAW" in dialog.midi_note.text()
    assert "symbols" in dialog.midi_note.text()
    click(dialog.pdf_check)
    assert not dialog.export_button.isEnabled()
    tick(dialog.musicxml_check)
    tick(dialog.mxl_check)
    assert dialog.mxl_check.text() == "MusicXML (compressed)" and "Sibelius" in dialog.mxl_check.toolTip()
    tick(dialog.midi_check)
    assert dialog.export_button.isEnabled()
    click(dialog.export_button)
    assert requests[0].formats == (FORMAT_MUSICXML, FORMAT_MXL, FORMAT_MIDI)


def test_the_three_text_formats_end_up_as_files_on_disk(qtbot, window, vocals_work, tmp_path, monkeypatch):
    """The dialog's request, run by the real export-score engine on the work's notes (a transcribed band)."""
    from zapada.progress import ProgressReporter

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engines" / "omr"))
    export_cli = pytest.importorskip("omr_tools.export_cli")
    received = []
    monkeypatch.setattr(window.work_view.score_actions, "export_to_folder",
                        lambda root, title, request: received.append(request))
    open_band_work(qtbot, window, vocals_work)
    out = tmp_path / "out"
    dialog = open_dialog(qtbot, window, out)
    dialog.name_edit.setText("Chart")
    click(dialog.pdf_check)
    for check in (dialog.musicxml_check, dialog.mxl_check, dialog.midi_check):
        tick(check)
    click(dialog.export_button)
    export_cli.export_transcribed_score(received[0], ProgressReporter())
    assert sorted(path.name for path in out.iterdir()) == ["Chart.mid", "Chart.musicxml", "Chart.mxl"]
    assert "MusicXML 3.0 Partwise" in (out / "Chart.musicxml").read_text(encoding="utf-8")
    assert (out / "Chart.mid").read_bytes().startswith(b"MThd")
    assert zipfile.ZipFile(out / "Chart.mxl").namelist()[0] == "mimetype"


def test_nothing_to_write_or_no_part_blocks_the_export(qtbot, window, vocals_work, requests, tmp_path):
    open_band_work(qtbot, window, vocals_work)
    dialog = open_dialog(qtbot, window, tmp_path / "out")
    tick(dialog.full_score_check)
    assert not dialog.export_button.isEnabled() and dialog.error_label.text()
    tick(dialog.part_files_check)
    assert dialog.export_button.isEnabled()
    for track in ("piano", "lead_vocals", "backing_vocals"):
        tick(dialog.track_checks[track])
    assert not dialog.export_button.isEnabled() and dialog.error_label.text()


def test_no_format_or_no_name_blocks_the_export(qtbot, window, vocals_work, requests, tmp_path):
    open_band_work(qtbot, window, vocals_work)
    dialog = open_dialog(qtbot, window, tmp_path / "out")
    click(dialog.pdf_check)
    assert not dialog.export_button.isEnabled() and dialog.error_label.text()
    click(dialog.pdf_check)
    dialog.name_edit.setText("  ")
    assert not dialog.export_button.isEnabled()
    dialog.name_edit.setText("Band")
    assert dialog.export_button.isEnabled()


def test_both_formats_with_the_folder_from_the_chooser(qtbot, window, vocals_work, requests, tmp_path, monkeypatch):
    open_band_work(qtbot, window, vocals_work)
    dialog = open_dialog(qtbot, window, tmp_path / "other")
    chosen = tmp_path / "chosen"
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *args, **kwargs: str(chosen)))
    click(dialog.files.choose_button)
    assert dialog.folder_edit.text() == str(chosen)
    click(dialog.musicxml_check)
    click(dialog.export_button)
    request = requests[0]
    assert request.formats == (FORMAT_PDF, FORMAT_MUSICXML) and request.output_dir == chosen


def open_part_dialog(qtbot, window, viewer: str, out_folder):
    """Opens the piano lane on the stage (Open on its lane) and clicks the export button of the viewer's bar."""
    view = window.work_view
    open_lane_part(qtbot, window, "piano")
    click(view.stage.panes[viewer].bar.score_export_button)
    qtbot.waitUntil(lambda: view.part_score_export_dialog is not None and view.part_score_export_dialog.isVisible())
    dialog = view.part_score_export_dialog
    dialog.files.folder_edit.setText(str(out_folder))
    return dialog


def piano_viewer(window) -> str:
    view = window.work_view
    return next(slot.viewer for slot in view.stage_slots.slots
                if (part := view.stage_slots.part_of(slot.viewer)) is not None and part.track == "piano")


def test_the_viewer_bar_exports_its_part_for_another_instrument_with_tablature(qtbot, window, vocals_work, requests,
                                                                             tmp_path):
    open_band_work(qtbot, window, vocals_work)
    dialog = open_part_dialog(qtbot, window, piano_viewer(window), tmp_path / "out")
    assert dialog.target_combo.currentIndex() == 0 and dialog.target_combo.currentData() == dialog.context.instrument
    assert not dialog.tablature_check.isVisibleTo(dialog)
    choose_in_combo(qtbot, dialog.target_combo, "guitar")
    assert dialog.tablature_check.isVisibleTo(dialog)
    assert dialog.name_edit.text().endswith(instrument_name("guitar"))
    tick(dialog.tablature_check)
    click(dialog.musicxml_check)
    click(dialog.export_button)
    request, = requests
    assert request.tracks == ("piano",) and request.targets == {"piano": "guitar"}
    assert request.tablature == ("piano",) and request.parts_container == CONTAINER_SINGLE
    assert not request.is_full_score and request.is_part_files
    assert request.formats == (FORMAT_PDF, FORMAT_MUSICXML)
    assert request.part_names == {"piano": instrument_name("guitar")}


def test_the_part_as_transcribed_needs_no_target(qtbot, window, vocals_work, requests, tmp_path):
    open_band_work(qtbot, window, vocals_work)
    dialog = open_part_dialog(qtbot, window, piano_viewer(window), tmp_path / "out")
    click(dialog.export_button)
    request, = requests
    assert request.targets is None and request.tablature == () and request.formats == (FORMAT_PDF,)


def test_the_score_chip_of_the_staff_viewer_offers_musicxml_of_its_part(qtbot, window, vocals_work, requests,
                                                                       tmp_path):
    from test_score_menu import click_on_action

    open_band_work(qtbot, window, vocals_work)
    view = window.work_view
    open_lane_part(qtbot, window, "piano")
    view.stage_slots.show_viewer("staff")
    qtbot.waitUntil(lambda: view.stage.is_viewer_shown("staff"), timeout=5000)
    score_button = view.stage.score_button
    click_on_action(score_button.score_menu, score_button.export_actions["musicxml"])
    qtbot.waitUntil(lambda: view.part_score_export_dialog is not None and view.part_score_export_dialog.isVisible())
    dialog = view.part_score_export_dialog
    assert dialog.musicxml_check.isChecked() and not dialog.pdf_check.isChecked()
    dialog.files.folder_edit.setText(str(tmp_path / "out"))
    click(dialog.export_button)
    assert requests[0].formats == (FORMAT_MUSICXML,)


def test_a_transcribed_work_queues_the_export_without_a_draft_score(qtbot, window, vocals_work, tmp_path,
                                                                    monkeypatch):
    open_band_work(qtbot, window, vocals_work)
    actions = window.work_view.score_actions
    made = []
    monkeypatch.setattr(actions, "_with_pdf", lambda *arguments: made.append("pdf"))
    monkeypatch.setattr(actions, "_with_score", lambda *arguments: made.append("score"))
    monkeypatch.setattr(addons, "is_musescore_available", lambda: True)
    enqueued = []
    monkeypatch.setattr(actions.runner.queue, "enqueue", lambda *arguments, **keywords: enqueued.append(
        (arguments, keywords)))
    request = score_export.ScoreExportRequest(vocals_work, tmp_path / "out", "Band", (FORMAT_PDF,), ("piano",))
    actions.export_to_folder(vocals_work, "Band", request)
    assert made == []
    (arguments, keywords), = enqueued
    assert arguments[1] == score_export.build_arguments(request) and arguments[3] == EXPORT_SCORE_STAGE
    assert keywords == {"work_title": "Band"}


def test_a_pdf_without_musescore_offers_the_addon(qtbot, window, vocals_work, tmp_path, monkeypatch):
    open_band_work(qtbot, window, vocals_work)
    monkeypatch.setattr(addons, "is_musescore_available", lambda: False)
    dialog = open_part_dialog(qtbot, window, piano_viewer(window), tmp_path / "out")
    click(dialog.export_button)
    qtbot.waitUntil(lambda: any(button.text() == "Install MuseScore" for toast in window.toasts.toasts()
                                for button in toast.findChildren(QPushButton)))
    assert not window.queue.jobs
