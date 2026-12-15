"""Export score with real clicks: the Export panel button opens the dialog (the whole score or the chosen parts, in PDF,
MusicXML or both, with a folder and a name), the request that accepting hands to ScoreActions has exactly what was
chosen, and ScoreActions makes the score first (with the PDF when it is asked for) and queues the export-score job."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QFileDialog, QMessageBox
from test_mix_ui_e2e import click
from test_multitrack_e2e import band_work, open_band_work, window  # noqa: F401

from zapada.transcription.track_notes import record_track
from zapada.works import score_export
from zapada.works.score_export import FORMAT_MUSICXML, FORMAT_PDF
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
    """The requests ScoreActions receives from the dialog."""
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


def test_the_whole_score_as_pdf_is_the_default(qtbot, window, vocals_work, requests, tmp_path):
    open_band_work(qtbot, window, vocals_work)
    dialog = open_dialog(qtbot, window, tmp_path / "out")
    assert dialog.pdf_check.isChecked() and not dialog.musicxml_check.isChecked()
    assert dialog.scope.current() == "all" and not dialog.checklist.isVisibleTo(dialog)
    assert dialog.export_button.isEnabled() and not dialog.error_label.text()
    click(dialog.export_button)
    assert len(requests) == 1
    request = requests[0]
    assert request.formats == (FORMAT_PDF,) and request.tracks == () and request.output_dir == tmp_path / "out"
    assert request.name == "Test" and request.work_root == vocals_work
    assert not dialog.isVisible()


def test_one_part_as_musicxml(qtbot, window, vocals_work, requests, tmp_path):
    open_band_work(qtbot, window, vocals_work)
    dialog = open_dialog(qtbot, window, tmp_path / "out")
    click(dialog.scope.button("parts"))
    assert dialog.checklist.isVisibleTo(dialog) and dialog.names_label.isVisibleTo(dialog)
    for track in ("vocals", "piano"):
        tick(dialog.track_checks[track])
    assert not dialog.export_button.isEnabled() and dialog.error_label.text()
    tick(dialog.track_checks["piano"])
    click(dialog.pdf_check)
    click(dialog.musicxml_check)
    assert dialog.export_button.isEnabled()
    dialog.name_edit.setText("Chart")
    assert "Chart - " in dialog.names_label.text()
    click(dialog.export_button)
    request = requests[0]
    assert request.formats == (FORMAT_MUSICXML,) and request.tracks == ("piano",)
    assert request.name == "Chart" and request.part_names == {"piano": dialog.track_checks["piano"].text()}


def test_all_parts_as_both_formats_with_the_folder_from_the_chooser(qtbot, window, vocals_work, requests, tmp_path,
                                                                      monkeypatch):
    open_band_work(qtbot, window, vocals_work)
    dialog = open_dialog(qtbot, window, tmp_path / "other")
    chosen = tmp_path / "chosen"
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *args, **kwargs: str(chosen)))
    click(dialog.choose_button)
    assert dialog.folder_edit.text() == str(chosen)
    click(dialog.musicxml_check)
    click(dialog.scope.button("parts"))
    click(dialog.export_button)
    request = requests[0]
    assert request.formats == (FORMAT_PDF, FORMAT_MUSICXML) and request.output_dir == chosen
    assert set(request.tracks) == {"piano", "lead_vocals", "backing_vocals"}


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


def test_a_work_with_one_part_cannot_choose_parts(qtbot, window, band_work, tmp_path):
    open_band_work(qtbot, window, band_work)
    dialog = open_dialog(qtbot, window, tmp_path / "out")
    assert not dialog.scope.button("parts").isEnabled()


@pytest.mark.parametrize("formats, scorer", [((FORMAT_PDF,), "_with_pdf"), ((FORMAT_MUSICXML,), "_with_score"),
                                             ((FORMAT_PDF, FORMAT_MUSICXML), "_with_pdf")])
def test_the_score_is_made_first_and_then_the_job_is_queued(qtbot, window, vocals_work, tmp_path, monkeypatch,
                                                            formats, scorer):
    open_band_work(qtbot, window, vocals_work)
    actions = window.work_view.score_actions
    calls = []

    def make_first(name):
        def stand_in(root, title, action, final_label):
            calls.append(name)
            action(None)
        return stand_in

    monkeypatch.setattr(actions, "_with_pdf", make_first("_with_pdf"))
    monkeypatch.setattr(actions, "_with_score", make_first("_with_score"))
    enqueued = []
    monkeypatch.setattr(actions.runner.queue, "enqueue", lambda *arguments, **keywords: enqueued.append(
        (arguments, keywords)))
    request = score_export.ScoreExportRequest(vocals_work, tmp_path / "out", "Band", formats, ("piano",))
    actions.export_to_folder(vocals_work, "Band", request)
    assert calls == [scorer]
    (arguments, keywords), = enqueued
    assert arguments[1] == score_export.build_arguments(request) and arguments[3] == EXPORT_SCORE_STAGE
    assert keywords == {"work_title": "Band"}
