"""The Reprocess dialog tells the truth: with 1 outdated step only that one is checked, the done steps that read it wait
under their own heading (unchecked) and are redone only if what they read changed or if the person forces them. Real
clicks on the notice, the dialog and the checks of the main window, the real job queue and fake engines."""
from __future__ import annotations

import shutil
import threading

import pytest
from job_queue_double import IdleProcess
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QDialogButtonBox, QFrame, QLabel, QWidget
from test_reprocess_e2e import FakeWork, run_the_queue
from test_work_actions_e2e import make_piano_work

from zapada.app.main_window import MainWindow
from zapada.app.settings import AppSettings
from zapada.app.ui.toasts import Toast
from zapada.app.work import work_actions
from zapada.app.work.reprocess_dialog import ReprocessDialog
from zapada.runtime import resource_budget
from zapada.works import input_fingerprints, pipeline, step_versions
from zapada.works.pipeline import Resource, StageState, StageStatus
from zapada.works.step_versions import OUTDATED_STEP_VERSION

pytestmark = [pytest.mark.usefixtures("english"),
              pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")]

OUTDATED = StageStatus.OUTDATED
DEPENDENTS = ["separate-vocals", "lyrics", "separate-drums", "separate-others", "analyze-tracks",
              "transcribe-tracks", "chords", "structure"]


class RewrittenWork(FakeWork):
    """A work whose steps leave the steps that read them as they were: what a real run does when it rewrites the same
    content (the fingerprints, not the dates, say so)."""

    def run(self, stage: str) -> str:
        self.states[stage] = StageState(stage, StageStatus.DONE)
        return "gpu" if pipeline.STAGES_BY_ID[stage].resource == Resource.GPU else "cpu"


GATE = threading.Event()
PREPARED_ON: list[threading.Thread] = []


def prepare_in_background(paths, plan) -> None:
    """Stands for the reading of the files: it says on which thread it ran and waits until the test lets it end."""
    PREPARED_ON.append(threading.current_thread())
    assert GATE.wait(timeout=15)


@pytest.fixture
def make_window(qtbot, tmp_path, monkeypatch):
    windows = []
    GATE.set()
    PREPARED_ON.clear()

    def make(changed_stages: set[str], changes: dict | None = None) -> MainWindow:
        work = RewrittenWork(changes or {"curate-stems": (OUTDATED, OUTDATED_STEP_VERSION)})
        monkeypatch.setattr(pipeline, "derive_stage_states", work.derive_states)
        monkeypatch.setattr(pipeline, "derive_stage_state", work.derive_state)
        monkeypatch.setattr(pipeline, "needs_follow_up", work.needs_follow_up)
        monkeypatch.setattr(step_versions, "report_steps", work.report_steps)
        monkeypatch.setattr(work_actions, "report_steps", work.report_steps)
        monkeypatch.setattr(input_fingerprints, "has_changed_inputs", lambda paths, stage: stage in changed_stages)
        monkeypatch.setattr(work_actions, "prepare_reprocess_inputs", prepare_in_background)
        settings = AppSettings(QSettings(str(tmp_path / f"window{len(windows)}.ini"), QSettings.Format.IniFormat))
        window = MainWindow(settings)
        qtbot.addWidget(window)
        queue = window.queue
        queue.create_process = IdleProcess
        queue._read_has_gpu, queue._has_gpu = (lambda: True), None
        queue.parallel_setting = lambda: resource_budget.MANUAL_DEFAULT
        queue.read_parts_resource = lambda _root, _is_redo: Resource.GPU
        window.resize(1400, 900)
        window.show()
        window.fake_work = work
        windows.append(window)
        return window

    yield make
    for window in windows:
        window.queue.cancel_all()


def wait_until_ready(qtbot, dialog: ReprocessDialog) -> None:
    qtbot.waitUntil(lambda: dialog.accept_button.isEnabled(), timeout=5000)


def click(widget, position: QPoint | None = None) -> None:
    point = position or QPoint(widget.width() // 2, widget.height() // 2)
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)


def open_dialog_and(window, qtbot, tmp_path, monkeypatch, on_dialog,
                    toast_text="1 step made by an older version") -> list:
    """Clicks the Reprocess button of the notice; `on_dialog(dialog)` plays the person at the dialog (it must click
    Reprocess or Cancel). Returns the tasks the work asked for."""
    requests = []
    window.work_view.task_requested.connect(requests.append)
    window.open_work(make_piano_work(tmp_path / "work"))
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=15000)
    toast = next(toast for toast in window.toasts.findChildren(Toast)
                 if [button.text() for button in toast.action_buttons] == ["Reprocess"])
    assert toast_text in [label.text() for label in toast.findChildren(QLabel)]

    def exec_dialog(dialog: ReprocessDialog) -> int:
        dialog.show()
        on_dialog(dialog)
        return dialog.result()

    monkeypatch.setattr(ReprocessDialog, "exec", exec_dialog)
    click(toast.action_buttons[0])
    return requests


def checked_stages(dialog: ReprocessDialog) -> list[str]:
    return [check.objectName().removeprefix("ReprocessCheck-") for check in dialog.findChildren(QCheckBox)
            if check.isChecked()]


def test_the_dialog_checks_only_the_outdated_step_and_a_redone_step_with_the_same_result_redoes_nothing(
        make_window, qtbot, tmp_path, monkeypatch):
    window = make_window(changed_stages=set())
    seen = {}

    def play(dialog: ReprocessDialog) -> None:
        wait_until_ready(qtbot, dialog)
        seen["checked"] = checked_stages(dialog)
        seen["conditional"] = list(dialog.conditional_stages)
        seen["heading"] = dialog.conditional_header.text()
        seen["unchecked"] = all(not dialog.checks[stage].isChecked() for stage in dialog.conditional_stages)
        click(dialog.accept_button)

    requests = open_dialog_and(window, qtbot, tmp_path, monkeypatch, play)
    assert seen["checked"] == ["curate-stems"]
    assert seen["conditional"] == DEPENDENTS and seen["unchecked"]
    assert seen["heading"] == "Redone only if what comes before changes"
    assert len(requests) == 1
    assert run_the_queue(window, qtbot) == ["curate-stems"]


def test_a_dependent_forced_in_the_dialog_is_redone_and_one_whose_input_changed_follows_by_itself(
        make_window, qtbot, tmp_path, monkeypatch):
    window = make_window(changed_stages={"separate-drums"})

    def play(dialog: ReprocessDialog) -> None:
        wait_until_ready(qtbot, dialog)
        chords = dialog.checks["chords"]
        assert not chords.isChecked()
        click(chords, QPoint(8, chords.height() // 2))
        assert checked_stages(dialog) == ["curate-stems", "chords"]
        assert dialog.forced_stages() == ["chords"] and dialog.declined_stages() == []
        click(dialog.accept_button)

    requests = open_dialog_and(window, qtbot, tmp_path, monkeypatch, play)
    assert len(requests) == 1
    ran = run_the_queue(window, qtbot)
    assert ran[0] == "curate-stems"
    assert sorted(ran) == ["chords", "curate-stems", "separate-drums"]


def test_the_dialog_opens_while_the_files_are_read_off_the_interface_thread(make_window, qtbot, tmp_path, monkeypatch):
    window = make_window(changed_stages=set())
    GATE.clear()
    seen = {}

    def play(dialog: ReprocessDialog) -> None:
        seen["is_waiting"] = dialog.checking_label.isVisible() and not dialog.accept_button.isEnabled()
        qtbot.waitUntil(lambda: bool(PREPARED_ON), timeout=5000)
        seen["is_off_the_interface_thread"] = PREPARED_ON[0] is not threading.main_thread()
        GATE.set()
        qtbot.waitUntil(lambda: dialog.accept_button.isEnabled(), timeout=5000)
        seen["is_label_hidden"] = not dialog.checking_label.isVisible()
        click(dialog.accept_button)

    requests = open_dialog_and(window, qtbot, tmp_path, monkeypatch, play)
    assert seen == {"is_waiting": True, "is_off_the_interface_thread": True, "is_label_hidden": True}
    assert len(requests) == 1


def test_the_conditional_steps_come_under_the_stage_groups_in_pipeline_order(
        make_window, qtbot, tmp_path, monkeypatch):
    window = make_window(changed_stages=set())
    seen = {}

    def play(dialog: ReprocessDialog) -> None:
        names = [widget.objectName() for widget in dialog.findChildren(QWidget)
                 if widget.objectName().startswith("ReprocessCheck-")]
        seen["titles"] = [widget.text() for widget in dialog.findChildren(QLabel)
                          if widget.objectName() in ("SectionTitle", "SubTitle")]
        seen["order"] = [name.removeprefix("ReprocessCheck-") for name in names]
        seen["is_section_apart"] = dialog.findChild(QFrame, "SectionSeparator") is not None
        seen["is_group_indented"] = all(
            label.contentsMargins().left() > 0 for label in dialog.findChildren(QLabel)
            if label.objectName() == "SectionTitle" and label.text() in ("Listen", "Transcribe"))
        click(dialog.buttons.button(QDialogButtonBox.StandardButton.Cancel))

    open_dialog_and(window, qtbot, tmp_path, monkeypatch, play)
    assert seen["titles"] == ["Separate", "Redone only if what comes before changes", "Separate", "Listen",
                              "Transcribe"]
    assert seen["is_section_apart"] and seen["is_group_indented"]
    assert seen["order"] == ["curate-stems", "separate-vocals", "separate-drums", "separate-others",
                             "analyze-tracks", "chords", "structure", "lyrics", "transcribe-tracks"]


@pytest.mark.parametrize(("changes", "toast_text", "required"), [
    ({"curate-stems": (OUTDATED, OUTDATED_STEP_VERSION), "chords": (StageStatus.MISSING, "")},
     "2 steps made by an older version or missing", ["curate-stems", "chords"]),
    ({"chords": (StageStatus.MISSING, "")}, "1 step out of date or missing", ["chords"]),
])
def test_the_notice_counts_the_steps_the_dialog_checks_and_names_the_missing_ones(
        make_window, qtbot, tmp_path, monkeypatch, changes, toast_text, required):
    window = make_window(changed_stages=set(), changes=changes)
    seen = {}

    def play(dialog: ReprocessDialog) -> None:
        seen["checked"] = checked_stages(dialog)
        click(dialog.buttons.button(QDialogButtonBox.StandardButton.Cancel))

    open_dialog_and(window, qtbot, tmp_path, monkeypatch, play, toast_text)
    assert seen["checked"] == required


def test_cancel_queues_nothing(make_window, qtbot, tmp_path, monkeypatch):
    window = make_window(changed_stages=set(DEPENDENTS))
    cancel = QDialogButtonBox.StandardButton.Cancel
    requests = open_dialog_and(window, qtbot, tmp_path, monkeypatch,
                               lambda dialog: click(dialog.buttons.button(cancel)))
    assert requests == []
