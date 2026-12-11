"""Work panel: "Change the mode..." with real clicks. The dialog says what the new mode recomputes and keeps; confirming
a piano solo work as a band records the mode and queues the lyrics, the notes of each track and the score, never the
separation, which every mode already did."""
from __future__ import annotations

import json
import os

import pytest
from curated_work import write_stem_curation
from mix_player_double import FakeMixPlayer
from mix_work import make_mix_work, write_tone
from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QRadioButton, QWidget

from zapada.app.dialogs.mode_change_dialog import ModeChangeDialog, plan_summary
from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobQueue
from zapada.app.work import work_loader
from zapada.separation import stem_curation, stems
from zapada.works import pipeline
from zapada.works.modes import CHOSEN_BY_USER, MODE_BAND, MODE_PIANO_SOLO, ModeChoice, mode_value
from zapada.works.work import WorkPaths

SECONDS = 2.0
LEFT = Qt.MouseButton.LeftButton
NOTES = {"version": 1, "source": "audio", "pedal": [],
         "notes": [{"start": index * 0.25, "end": index * 0.25 + 0.2, "pitch": 50 + index, "velocity": 64,
                    "hand": None} for index in range(6)]}


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


@pytest.fixture(autouse=True)
def english():
    install_language("en")
    yield
    install_language("en")


def make_piano_work(root) -> WorkPaths:
    """A piano solo work already imported: its 6 tracks separated and sorted, and the notes of the whole audio."""
    tones = {name: 110.0 * (index + 1) for index, name in enumerate(stems.STEMS_FROM_MIX)}
    paths = make_mix_work(root, seconds=SECONDS, tones=tones)
    write_tone(paths.audio_file, 440.0, SECONDS)
    document = json.loads(paths.work_file.read_text(encoding="utf-8"))
    document.update(kind="audio", mode=ModeChoice(MODE_PIANO_SOLO, CHOSEN_BY_USER).to_payload())
    paths.work_file.write_text(json.dumps(document), encoding="utf-8")
    write_stem_curation(paths, {name: -5.0 for name in stems.STEMS_FROM_MIX})
    features = paths.stems_dir / stem_curation.FEATURES_FILE_NAME
    features.write_bytes(b"npz")
    later = paths.stems_manifest_file.stat().st_mtime + 1
    for path in (paths.curation_file, features):
        os.utime(path, (later, later))
    notes = paths.notes_file("audio")
    notes.parent.mkdir(parents=True, exist_ok=True)
    notes.write_text(json.dumps(NOTES), encoding="utf-8")
    return paths


@pytest.fixture
def opened(qtbot, tmp_path):
    """The work view with the piano work open, the Work panel in sight and a queue that starts no processes."""
    from zapada.app.work.work_view import WorkView

    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    queue = JobQueue()
    queue._schedule = lambda: None
    view = WorkView(queue, settings, mix_player_factory=lambda parent: FakeMixPlayer(parent))
    qtbot.addWidget(view)
    view.resize(1400, 900)
    view.show()
    requests = []
    view.task_requested.connect(requests.append)
    paths = make_piano_work(tmp_path / "obra")
    view.open_work(paths.root)
    qtbot.waitUntil(lambda: not view.sources_task.is_running, timeout=15000)
    view.sidebar.show_page("work")
    yield view, queue, requests, paths
    view.shutdown()


def click(widget: QWidget) -> None:
    """A click on the control (on a radio button, on its circle: its text does not fill its whole width)."""
    QApplication.processEvents()
    assert widget.isVisible() and widget.isEnabled(), widget
    point = QPoint(8, widget.height() // 2) if isinstance(widget, QRadioButton) else widget.rect().center()
    QTest.mouseClick(widget, LEFT, Qt.KeyboardModifier.NoModifier, point)


def answer_dialog(choose, seen: list) -> None:
    """Runs `choose` on the dialog once it is open (it is modal: the click that opens it does not return before). A
    failed check closes the dialog and is kept in `seen` for the test to raise."""
    def answer() -> None:
        dialog = QApplication.activeModalWidget()
        if not isinstance(dialog, ModeChangeDialog):
            QTimer.singleShot(50, answer)
            return
        seen.append(dialog)
        try:
            choose(dialog)
        except AssertionError as error:
            seen.append(error)
            dialog.reject()

    QTimer.singleShot(50, answer)


def raise_failure(seen: list) -> None:
    assert seen, "the dialog did not open"
    for entry in seen:
        if isinstance(entry, AssertionError):
            raise entry


def test_changing_a_piano_work_to_a_band_queues_only_what_depends_on_the_mode(opened, qtbot):
    view, queue, requests, paths = opened
    panel = view.actions_panel
    assert panel.mode_caption.text() == "Mode: Piano solo"
    seen: list = []
    summaries: list[str] = []

    def choose_band(dialog: ModeChangeDialog) -> None:
        assert dialog.mode_radios[MODE_PIANO_SOLO].isChecked()
        assert dialog.mode_radios[MODE_PIANO_SOLO].text() == "Piano solo (current)"
        assert not dialog.apply_button.isEnabled()
        click(dialog.mode_radios[MODE_BAND])
        summaries.append(dialog.summary_label.text())
        click(dialog.apply_button)

    answer_dialog(choose_band, seen)
    click(panel.mode_button)
    raise_failure(seen)
    assert len(requests) == 1
    summary = summaries[0]
    assert summary.startswith("<b>Recomputed:</b> Transcribe the lyrics, Transcribe the notes, Generate score.")
    assert "they are not separated again" in summary
    assert "<b>Lost:</b> nothing" in summary

    jobs = requests[0].enqueue()
    stages = [job.stage for job in jobs]
    assert stages == ["lyrics", "transcribe-tracks", "score"]
    assert [job.stage for job in queue.jobs] == stages
    assert set(stages).isdisjoint(pipeline.SEPARATION_STAGES)
    document = pipeline.read_work_document(paths)
    assert mode_value(document) == MODE_BAND
    assert document["mode"]["chosen_by"] == CHOSEN_BY_USER
    qtbot.waitUntil(lambda: panel.mode_caption.text() == "Mode: Band")
    qtbot.waitUntil(lambda: not panel.mode_button.isEnabled())
    assert panel.mode_button.toolTip().startswith("Wait until the jobs of this work")


def test_cancelling_the_dialog_changes_nothing(opened, qtbot):
    view, queue, requests, paths = opened
    seen: list = []

    def cancel(dialog: ModeChangeDialog) -> None:
        click(dialog.mode_radios[MODE_BAND])
        click(dialog.buttons.button(dialog.buttons.StandardButton.Cancel))

    answer_dialog(cancel, seen)
    click(view.actions_panel.mode_button)
    raise_failure(seen)
    assert requests == [] and queue.jobs == []
    assert mode_value(pipeline.read_work_document(WorkPaths(paths.root))) == MODE_PIANO_SOLO


def test_the_summary_names_the_corrections_a_mode_change_would_lose(tmp_path):
    paths = make_piano_work(tmp_path / "obra")
    plan = pipeline.ModeChangePlan(
        MODE_BAND, steps=("transcribe-tracks",), kept=(), dropped=("transcribe-audio",),
        replaced_edits=(paths.lyrics_file, paths.hands_file("audio"), paths.hands_file("track-bass")))
    summary = plan_summary(paths, plan)
    assert "<b>Not done in this mode:</b> Transcribe audio." in summary
    assert ("<b>Lost:</b> the lyrics you corrected, your hand corrections of Audio, your hand corrections of Bass no "
            "longer match the new results") in summary
