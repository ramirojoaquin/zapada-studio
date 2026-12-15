"""Parallel jobs: the queue in automatic mode (simulated machine, read off the UI thread) and the Settings control with
real events."""
from job_queue_double import end_job, enqueue_stage, idle_queue, job_process
from PySide6.QtCore import QSettings, Qt, QThread
from PySide6.QtWidgets import QApplication
from ui_clicks import right_click

from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.settings import AppSettings
from zapada.app.shortcuts import SHORTCUTS_BY_ID
from zapada.app.tasks.jobs import JobQueue, JobStatus
from zapada.runtime import device, observed_costs
from zapada.runtime import resource_budget as budget
from zapada.works.stages import Resource

AUTOMATIC = budget.ParallelSetting(budget.AUTOMATIC)


def automatic_queue(read_machine) -> JobQueue:
    return idle_queue(parallel_setting=lambda: AUTOMATIC, read_machine=read_machine)


def wait_for_the_reading(qtbot, queue: JobQueue) -> None:
    """The machine is read on the background pool; the pass that needed it runs when it arrives."""
    qtbot.waitUntil(lambda: not queue.is_reading_machine, timeout=5000)


def test_automatic_starts_a_second_ai_step_if_the_free_vram_is_enough(qtbot, tmp_path):
    queue = automatic_queue(lambda: budget.Machine(16000, 32000, 12))
    first = enqueue_stage(queue, tmp_path / "a", "transcribe-piano-stem")
    second = enqueue_stage(queue, tmp_path / "b", "separate-others")
    assert first.status == JobStatus.RUNNING
    qtbot.waitUntil(lambda: second.status == JobStatus.RUNNING, timeout=5000)


def test_automatic_waits_if_the_free_vram_is_not_enough_and_starts_when_it_frees(qtbot, tmp_path):
    state = {"machine": budget.Machine(2000, 32000, 12)}
    queue = automatic_queue(lambda: state["machine"])
    first = enqueue_stage(queue, tmp_path / "a", "transcribe-piano-stem")
    second = enqueue_stage(queue, tmp_path / "b", "separate-others")
    wait_for_the_reading(qtbot, queue)
    assert [first.status, second.status] == [JobStatus.RUNNING, JobStatus.QUEUED]
    state["machine"] = budget.Machine(16000, 32000, 12)
    queue.reschedule()
    qtbot.waitUntil(lambda: second.status == JobStatus.RUNNING, timeout=5000)


def test_automatic_respects_the_dependencies_even_with_memory_to_spare(qtbot, tmp_path):
    queue = automatic_queue(lambda: budget.Machine(16000, 32000, 12))
    separation = enqueue_stage(queue, tmp_path / "a", "separate-stems")
    refinement = enqueue_stage(queue, tmp_path / "a", "separate-vocals")
    wait_for_the_reading(qtbot, queue)
    assert [separation.status, refinement.status] == [JobStatus.RUNNING, JobStatus.QUEUED]


def test_manual_ignores_the_free_memory_and_never_reads_the_machine(qtbot, tmp_path):
    readings = []
    queue = idle_queue(parallel_setting=lambda: budget.ParallelSetting(budget.MANUAL),
                       read_machine=lambda: readings.append(1) or budget.Machine(16000, 32000, 12))
    first = enqueue_stage(queue, tmp_path / "a", "transcribe-piano-stem")
    second = enqueue_stage(queue, tmp_path / "b", "separate-others")
    assert [first.status, second.status] == [JobStatus.RUNNING, JobStatus.QUEUED]
    assert not queue.is_reading_machine and readings == []


def test_the_scheduling_pass_never_reads_the_machine_in_the_ui_thread(qtbot, tmp_path):
    reading_threads = []

    def read_machine() -> budget.Machine:
        reading_threads.append(QThread.currentThread())
        return budget.Machine(16000, 32000, 12)

    queue = automatic_queue(read_machine)
    enqueue_stage(queue, tmp_path / "a", "transcribe-piano-stem")
    second = enqueue_stage(queue, tmp_path / "b", "separate-others")
    assert second.status == JobStatus.QUEUED and queue.is_reading_machine
    qtbot.waitUntil(lambda: second.status == JobStatus.RUNNING, timeout=5000)
    assert reading_threads and QApplication.instance().thread() not in reading_threads


def make_dialog(qtbot, tmp_path) -> tuple[AppSettings, SettingsDialog]:
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    dialog = SettingsDialog(settings)
    qtbot.addWidget(dialog)
    dialog.show()
    return settings, dialog


def test_settings_start_in_automatic_with_the_slots_off(qtbot, tmp_path):
    settings, dialog = make_dialog(qtbot, tmp_path)
    assert settings.parallel_mode == budget.AUTOMATIC
    assert dialog.parallel_choice.current() == budget.AUTOMATIC
    assert not dialog.manual_gpu_row.isEnabled() and not dialog.manual_cpu_row.isEnabled()


def test_settings_switches_to_manual_with_a_click_moves_the_slider_and_saves(qtbot, tmp_path):
    settings, dialog = make_dialog(qtbot, tmp_path)
    qtbot.mouseClick(dialog.parallel_choice.button(budget.MANUAL), Qt.MouseButton.LeftButton)
    assert dialog.parallel_choice.current() == budget.MANUAL
    assert dialog.manual_cpu_row.isEnabled()
    dialog.manual_cpu_slider.setFocus()
    qtbot.keyClick(dialog.manual_cpu_slider, Qt.Key.Key_Right)
    assert dialog.manual_cpu_slider.value() == budget.DEFAULT_MANUAL_CPU_JOBS + 1
    dialog.save()
    assert settings.parallel_setting == budget.ParallelSetting(
        budget.MANUAL, budget.DEFAULT_MANUAL_GPU_JOBS, budget.DEFAULT_MANUAL_CPU_JOBS + 1)


def test_right_click_restores_the_default_mode_and_slots(qtbot, tmp_path):
    _, dialog = make_dialog(qtbot, tmp_path)
    qtbot.mouseClick(dialog.parallel_choice.button(budget.MANUAL), Qt.MouseButton.LeftButton)
    dialog.manual_gpu_slider.setValue(4)
    dialog.manual_cpu_slider.setValue(9)
    right_click(dialog.manual_gpu_slider)
    right_click(dialog.manual_cpu_slider)
    assert dialog.manual_gpu_slider.value() == budget.DEFAULT_MANUAL_GPU_JOBS
    assert dialog.manual_cpu_slider.value() == budget.DEFAULT_MANUAL_CPU_JOBS
    right_click(dialog.parallel_choice)
    assert dialog.parallel_choice.current() == budget.AUTOMATIC
    assert not dialog.manual_gpu_row.isEnabled()


def test_the_palette_has_the_parallel_jobs_action():
    assert "toggle_automatic_parallelism" in SHORTCUTS_BY_ID


def started_environment(qtbot, queue: JobQueue, root, stage: str) -> dict[str, str]:
    """The environment the queue would launch the step with."""
    job = enqueue_stage(queue, root, stage)
    qtbot.waitUntil(lambda: job.status == JobStatus.RUNNING, timeout=5000)
    environment = job_process(queue, job).processEnvironment()
    return {name: environment.value(name) for name in environment.keys()}  # noqa: SIM118 (not a dict)


def test_the_queue_passes_the_computed_cpu_parts_to_transcribe_tracks(qtbot, tmp_path):
    queue = automatic_queue(lambda: budget.Machine(8000, 32000, 24))
    environment = started_environment(qtbot, queue, tmp_path / "a", "transcribe-tracks")
    assert environment[budget.TRACK_PARTS_ENV] == str(budget.MAX_TRACK_PARTS)


def test_in_manual_the_queue_fixes_the_cpu_parts_and_the_mega_heads(qtbot, tmp_path):
    queue = idle_queue(parallel_setting=lambda: budget.ParallelSetting(budget.MANUAL),
                       read_machine=lambda: budget.Machine(8000, 32000, 24))
    environment = started_environment(qtbot, queue, tmp_path / "a", "transcribe-tracks")
    assert environment[budget.TRACK_PARTS_ENV] == str(budget.MANUAL_TRACK_PARTS)
    assert environment[budget.MEGA_PASS_SIZE_ENV] == str(budget.MANUAL_MEGA_PASS_SIZE)


def test_a_scheduling_pass_reads_the_observed_peaks_once(qtbot, tmp_path, monkeypatch):
    reads = []
    monkeypatch.setattr(observed_costs, "read_observed_peaks", lambda: reads.append(1) or {})
    queue = idle_queue(parallel_setting=lambda: AUTOMATIC, read_machine=lambda: budget.Machine(48000, 64000, 16),
                       has_gpu=lambda: True)
    jobs = [enqueue_stage(queue, tmp_path / name, "transcribe-piano-stem") for name in "abc"]
    qtbot.waitUntil(lambda: all(job.status == JobStatus.RUNNING for job in jobs), timeout=5000)
    reads.clear()
    queue.reschedule()
    assert len(reads) == 1


def test_notes_of_cpu_parts_start_beside_a_separation_that_fills_the_gpu(qtbot, tmp_path):
    """The drum kit or the units of "other" (CPU engines) are transcribed at low priority while the Mega holds the
    VRAM; a run with a GPU part (the piano with Transkun) waits for the VRAM."""
    resources = {"cpu": Resource.CPU, "gpu": Resource.GPU}
    queue = idle_queue(parallel_setting=lambda: AUTOMATIC, read_machine=lambda: budget.Machine(2000, 32000, 12),
                       read_parts_resource=lambda root, _is_redo: resources[root.name])
    mega = enqueue_stage(queue, tmp_path / "gpu", "separate-others")
    with_piano = enqueue_stage(queue, tmp_path / "gpu", "transcribe-tracks")
    cpu_parts = enqueue_stage(queue, tmp_path / "cpu", "transcribe-tracks")
    qtbot.waitUntil(lambda: cpu_parts.status == JobStatus.RUNNING, timeout=5000)
    assert [mega.status, with_piano.status] == [JobStatus.RUNNING, JobStatus.QUEUED]
    environment = job_process(queue, cpu_parts).processEnvironment()
    assert environment.value(device.LOW_PRIORITY_ENV) == "1"
    assert cpu_parts.parts_resource == Resource.CPU and with_piano.parts_resource == Resource.GPU


def test_the_parts_are_read_again_while_the_notes_wait_and_kept_once_they_start(qtbot, tmp_path):
    reads = []

    def read_parts_resource(root, is_redo):
        reads.append((root, is_redo))
        return Resource.CPU

    queue = idle_queue(parallel_setting=lambda: budget.ParallelSetting(budget.MANUAL, 1, 1),
                       read_parts_resource=read_parts_resource)
    blocker = enqueue_stage(queue, tmp_path / "a", "fetch")
    notes = queue.enqueue("Notes", ["transcribe-tracks", str(tmp_path / "b"), "--redo"], tmp_path / "b",
                          "transcribe-tracks")
    assert notes.status == JobStatus.QUEUED and reads[-1] == (tmp_path / "b", True)
    queue.reschedule()
    assert len(reads) >= 2
    end_job(queue, blocker)
    qtbot.waitUntil(lambda: notes.status == JobStatus.RUNNING, timeout=5000)
    count = len(reads)
    queue.reschedule()
    assert len(reads) == count and notes.parts_resource == Resource.CPU


def test_an_engine_install_waits_for_every_running_step_and_holds_the_ones_behind_it(qtbot, tmp_path):
    """An engine update swaps the engine folder, which Windows refuses while a step (or the engine workers it
    started) holds one of its files: it starts only once nothing else runs, and nothing starts beside it."""
    queue = automatic_queue(lambda: budget.Machine(16000, 32000, 12))
    running = enqueue_stage(queue, tmp_path / "a", "transcribe-tracks")
    install = queue.enqueue("Update the AI engine", ["install-engines", "--variant", "cuda"], stage="install-engines")
    behind = enqueue_stage(queue, tmp_path / "b", "separate-stems")
    wait_for_the_reading(qtbot, queue)
    assert [running.status, install.status, behind.status] == [JobStatus.RUNNING, JobStatus.QUEUED, JobStatus.QUEUED]
    end_job(queue, running)
    qtbot.waitUntil(lambda: install.status == JobStatus.RUNNING, timeout=5000)
    assert behind.status == JobStatus.QUEUED
    end_job(queue, install)
    qtbot.waitUntil(lambda: behind.status == JobStatus.RUNNING, timeout=5000)
