"""The first start window with real clicks and a simulated download (the job's progress is fed to the queue, nothing
goes to the network): the card and the sizes, the progress, "Later", "Hide", the fall back to the processor, the
error with "Try again" and the lack of disk space."""
from __future__ import annotations

import json
import time
from datetime import datetime
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest
from job_queue_double import idle_queue
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest

from zapada.app.dialogs import engine_setup_dialog
from zapada.app.dialogs.engine_setup_dialog import EngineSetupDialog, format_size
from zapada.app.tasks.job_log import JobLogFile
from zapada.app.tasks.jobs import JobQueue, JobStatus
from zapada.progress import PREFIX
from zapada.runtime import engine_delta, engine_setup, first_start_downloads, gpu_probe, locations, sound_downloads

GB = 1_000_000_000
NVIDIA_PLAN = {"variant": "cuda", "backend": "cuda", "gpu_name": "NVIDIA GeForce RTX 3070", "driver": "620.73",
               "gfx": "", "fallback_reason": "", "download_bytes": int(4.7 * GB), "installed_bytes": int(3.2 * GB),
               "disk_bytes": int(7.2 * GB), "free_bytes": 200 * GB, "has_space": True}


@pytest.fixture
def queue(monkeypatch):
    job_queue = JobQueue()
    monkeypatch.setattr(job_queue, "_schedule", lambda: None)
    return job_queue


TOP_UP_PLAN = {"mode": "top-up", "download_bytes": int(5.5 * GB), "installed_bytes": int(0.3 * GB),
               "disk_bytes": int(5.8 * GB), "free_bytes": 200 * GB, "has_space": True}


@pytest.fixture(autouse=True)
def isolated_locations(tmp_path, monkeypatch):
    """No test reads or writes the real settings or folders of the machine."""
    monkeypatch.setenv(locations.CONFIG_DIR_VARIABLE, str(tmp_path / "config"))
    for variable in (location.variable for location in locations.LOCATIONS):
        monkeypatch.delenv(variable, raising=False)


def open_dialog(qtbot, queue, plan=NVIDIA_PLAN, state=None, languages=(), **options) -> EngineSetupDialog:
    dialog = EngineSetupDialog(queue, plan_reader=lambda: dict(plan), state_reader=lambda: state, languages=languages,
                               **options)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.plan is not None, timeout=5000)
    return dialog


def feed(queue, job, *events: dict) -> None:
    queue._consume(job, "".join(PREFIX + json.dumps(event) + "\n" for event in events), is_final=False)


def run_download(queue, job, fraction: float) -> None:
    job.status, job.started_at = JobStatus.RUNNING, queue.clock()
    steps = [{"id": "download-engine", "weight": 0.5}, {"id": "install-engine", "weight": 0.5}]
    feed(queue, job, {"event": "plan", "steps": steps}, {"event": "start", "step": "download-engine"},
         {"event": "progress", "step": "download-engine", "done": fraction * 100, "total": 100, "unit": "bytes",
          "rate": None, "remaining": None})


def test_the_window_says_the_card_and_the_sizes_and_starts_on_its_own(qtbot, queue):
    dialog = open_dialog(qtbot, queue)
    assert "NVIDIA GeForce RTX 3070" in dialog.message.text()
    assert format_size(int(4.7 * GB)) in dialog.message.text() and format_size(int(7.2 * GB)) in dialog.message.text()
    assert dialog.job is not None and dialog.job.arguments == ["install-engines", "--variant", "cuda"]
    run_download(queue, dialog.job, 0.5)
    assert dialog.progress.value() == pytest.approx(250, abs=2)


def test_later_stops_the_download_and_closes(qtbot, queue):
    dialog = open_dialog(qtbot, queue)
    job = dialog.job
    QTest.mouseClick(dialog.later_button, Qt.MouseButton.LeftButton)
    assert job.status == JobStatus.CANCELLED
    assert not dialog.isVisible()


def test_hide_keeps_the_download_going_in_the_jobs_panel(qtbot, queue):
    dialog = open_dialog(qtbot, queue)
    QTest.mouseClick(dialog.hide_button, Qt.MouseButton.LeftButton)
    assert not dialog.isVisible() and dialog.job.is_active


def test_the_window_closes_by_itself_when_everything_downloaded(qtbot, queue, monkeypatch):
    activated = []
    monkeypatch.setattr(engine_setup_dialog.engine_environment, "activate", lambda: activated.append(True))
    dialog = open_dialog(qtbot, queue, state={"variant": "cuda", "backend": "cuda", "fallback_reason": "",
                                              "failed_downloads": []})
    run_download(queue, dialog.job, 1.0)
    queue._finish(dialog.job, JobStatus.DONE, exit_code=0)
    assert dialog.progress.value() == dialog.progress.maximum() and activated == [True]
    assert not dialog.isVisible() and dialog.result() == dialog.DialogCode.Accepted


def test_optional_downloads_that_failed_keep_the_window_open_and_are_named(qtbot, queue, monkeypatch):
    monkeypatch.setattr(engine_setup_dialog.engine_environment, "activate", lambda: None)
    failed = [{"kind": "addon", "name": "musescore", "code": "model-download"},
              {"kind": "align", "name": "es", "code": "model-download"}]
    dialog = open_dialog(qtbot, queue, state={"variant": "cuda", "backend": "cuda", "fallback_reason": "",
                                              "failed_downloads": failed})
    queue._finish(dialog.job, JobStatus.DONE, exit_code=0)
    assert dialog.isVisible() and dialog.message.text() == "The AI engine is ready."
    assert "MuseScore" in dialog.notice.text() and "Español" in dialog.notice.text() and dialog.notice.isVisible()
    QTest.mouseClick(dialog.close_button, Qt.MouseButton.LeftButton)
    assert not dialog.isVisible()


def test_an_installed_engine_only_tops_up_what_is_missing_and_closes_by_itself(qtbot, queue, monkeypatch):
    monkeypatch.setattr(engine_setup_dialog.engine_environment, "activate", lambda: None)
    dialog = open_dialog(qtbot, queue, TOP_UP_PLAN, state={"variant": "cuda", "backend": "cuda", "fallback_reason": "",
                                                           "failed_downloads": []}, languages=["es", "en"])
    assert "still missing" in dialog.message.text() and format_size(int(5.5 * GB)) in dialog.message.text()
    assert format_size(int(5.8 * GB)) in dialog.message.text()
    assert dialog.job.arguments == ["install-engines", "--top-up", "--languages", "es,en"]
    assert dialog.job.label == "Download the missing models"
    queue._finish(dialog.job, JobStatus.DONE, exit_code=0)
    assert not dialog.isVisible()


def test_the_install_passes_the_interface_languages_to_the_step(qtbot, queue):
    dialog = open_dialog(qtbot, queue, languages=["es"])
    assert dialog.job.arguments == ["install-engines", "--variant", "cuda", "--languages", "es"]


def test_the_interface_languages_follow_the_setting_and_the_system(monkeypatch):
    monkeypatch.setattr(engine_setup_dialog.i18n, "system_ui_languages", lambda: ["fr_FR"])
    assert engine_setup_dialog.interface_languages("de") == ["de"]
    assert engine_setup_dialog.interface_languages("system")[-1] == "fr_FR"


def test_a_card_that_does_not_answer_ends_on_the_processor_with_a_notice(qtbot, queue, monkeypatch):
    monkeypatch.setattr(engine_setup_dialog.engine_environment, "activate", lambda: None)
    state = {"variant": "cpu", "backend": "cpu", "gpu_name": "NVIDIA GeForce RTX 3070",
             "fallback_reason": "check-failed"}
    dialog = open_dialog(qtbot, queue, state=state)
    queue._finish(dialog.job, JobStatus.DONE, exit_code=0)
    notice = dialog.slow_notice.text()
    assert "NVIDIA GeForce RTX 3070" in notice and "did not answer" in notice and notice.count("processor") == 1
    assert dialog.slow_notice.isVisible() and not dialog.notice.isVisible()


def test_an_old_driver_is_announced_before_downloading_the_processor_engine(qtbot, queue):
    plan = {**NVIDIA_PLAN, "variant": "cpu", "backend": "cpu", "fallback_reason": "old-driver"}
    dialog = open_dialog(qtbot, queue, plan)
    notice = dialog.slow_notice.text()
    assert "processor" in dialog.message.text() and "driver is too old" in notice and notice.count("processor") == 1
    assert not dialog.notice.isVisible() and dialog.job.arguments[-1] == "cpu"


def test_an_amd_card_on_windows_downloads_its_rocm_engine_without_a_notice(qtbot, queue):
    plan = {**NVIDIA_PLAN, "variant": "rocm", "backend": "rocm", "gpu_name": "AMD Radeon RX 7900 XTX",
            "driver": "32.0.21025.1024", "gfx": "gfx1100", "download_bytes": int(1.9 * GB)}
    dialog = open_dialog(qtbot, queue, plan)
    assert "AMD Radeon RX 7900 XTX" in dialog.message.text() and not dialog.notice.isVisible()
    assert dialog.job.arguments[-1] == "rocm"


@pytest.mark.parametrize("gpu, reason, text", [
    ("Intel(R) UHD Graphics 770", "unsupported-intel", "only Intel Arc"),
    ("AMD Radeon(TM) Vega 8 Graphics", "unsupported-gfx", "no engine for this AMD family"),
])
def test_unsupported_graphics_are_announced_before_downloading_the_processor_engine(qtbot, queue, gpu, reason, text):
    plan = {**NVIDIA_PLAN, "variant": "cpu", "backend": "cpu", "gpu_name": gpu, "fallback_reason": reason}
    dialog = open_dialog(qtbot, queue, plan)
    notice = dialog.slow_notice.text()
    assert gpu in notice and text in notice and notice.count("processor") == 1 and dialog.slow_notice.isVisible()
    assert not dialog.notice.isVisible()
    assert "processor" in dialog.message.text() and dialog.job.arguments[-1] == "cpu"


def test_a_failed_download_shows_the_error_and_try_again_queues_it_again(qtbot, queue):
    dialog = open_dialog(qtbot, queue)
    first = dialog.job
    run_download(queue, first, 0.2)
    feed(queue, first, {"event": "fail", "step": "download-engine", "error": {
        "code": "model-download", "params": {"name": "torch.whl", "url": "https://x"}, "detail": "timeout"}})
    first.error = first.failed_step.error
    queue._finish(first, JobStatus.FAILED, exit_code=1)
    assert "torch.whl" in dialog.message.text()
    assert dialog.retry_button.isVisible()
    QTest.mouseClick(dialog.retry_button, Qt.MouseButton.LeftButton)
    assert dialog.job is not first and dialog.job.status == JobStatus.QUEUED
    assert dialog.later_button.isVisible() and not dialog.retry_button.isVisible()


def test_without_disk_space_it_does_not_start(qtbot, queue):
    plan = {**NVIDIA_PLAN, "free_bytes": 2 * GB, "has_space": False}
    dialog = open_dialog(qtbot, queue, plan)
    assert dialog.job is None and not queue.jobs
    assert format_size(2 * GB) in dialog.notice.text()
    assert dialog.close_button.isVisible() and not dialog.later_button.isVisible()


def test_the_window_says_the_step_the_bytes_the_speed_the_time_left_and_the_file_in_flight_and_logs_the_packages(
        qtbot, queue, tmp_path):
    dialog = open_dialog(qtbot, queue)
    job = dialog.job
    job.log_file = JobLogFile.create(tmp_path / "logs", "install-engines", datetime.now(), queue.clock)
    assert not dialog.detail.isVisible()
    job.status, job.started_at = JobStatus.RUNNING, queue.clock()
    steps = [{"id": "download-engine", "weight": 0.5}, {"id": "install-engine", "weight": 0.5}]
    feed(queue, job, {"event": "plan", "steps": steps}, {"event": "start", "step": "download-engine"},
         {"event": "subject", "step": "download-engine", "kind": "downloads",
          "items": ["torch-2.9.0-cp312-linux_x86_64.whl", "numpy-2.0-cp312-linux_x86_64.whl"]},
         {"event": "progress", "step": "download-engine", "done": 2 * GB, "total": 4 * GB, "unit": "bytes",
          "rate": 50_000_000.0, "remaining": 40.0})
    assert dialog.detail.isVisible()
    assert dialog.detail.text().splitlines() == ["Download the AI engine",
                                                 "Downloading 2.0 of 4.0 GB  ·  50.0 MB/s  ·  0:40 left",
                                                 "torch-2.9.0-cp312-linux_x86_64.whl and 1 more"]
    assert "torch" in job.log_file.path.read_text(encoding="utf-8")
    feed(queue, job, {"event": "done", "step": "download-engine"}, {"event": "start", "step": "install-engine"})
    assert "Install" in dialog.detail.text()


def test_the_window_names_the_largest_file_in_flight_and_how_many_more_as_the_files_change(qtbot, queue):
    dialog = open_dialog(qtbot, queue)
    job = dialog.job
    job.status, job.started_at = JobStatus.RUNNING, queue.clock()
    long_name = "numpy-2.2.6-cp312-cp312-manylinux_2_17_x86_64.manylinux2014_x86_64.whl"
    steps = [{"id": "download-engine", "weight": 1}]
    feed(queue, job, {"event": "plan", "steps": steps}, {"event": "start", "step": "download-engine"},
         {"event": "subject", "step": "download-engine", "kind": "downloads",
          "items": ["model:torch.whl", long_name, "sound:piano.sf2"]},
         {"event": "progress", "step": "download-engine", "done": 1 * GB, "total": 4 * GB, "unit": "bytes",
          "rate": 50_000_000.0, "remaining": 60.0})
    qtbot.waitUntil(lambda: dialog.detail.text().count("\n") == 2)
    assert dialog.detail.text().splitlines()[2] == "torch.whl and 2 more"
    assert_every_line_shows(qtbot, dialog)
    feed(queue, job, {"event": "subject", "step": "download-engine", "kind": "downloads", "items": [long_name]})
    qtbot.waitUntil(lambda: dialog.detail.text().splitlines()[2:] == [long_name])
    assert_every_line_shows(qtbot, dialog)
    feed(queue, job, {"event": "subject", "step": "download-engine", "kind": "downloads", "items": []})
    qtbot.waitUntil(lambda: dialog.detail.text().count("\n") == 1)


def test_the_window_grows_with_its_lines_and_shrinks_back(qtbot, queue):
    """The detail and the Advanced folders make the window taller with every line shown whole; when they go, it is as
    short as before."""
    dialog = open_dialog(qtbot, queue, offers_folders=True)
    start_height = dialog.height()
    job = dialog.job
    job.status, job.started_at = JobStatus.RUNNING, queue.clock()
    feed(queue, job, {"event": "plan", "steps": [{"id": "download-engine", "weight": 1}]},
         {"event": "start", "step": "download-engine"},
         {"event": "progress", "step": "download-engine", "done": 1.2 * GB, "total": 3.3 * GB, "unit": "bytes",
          "rate": 4_800_000.0, "remaining": 437.0})
    qtbot.waitUntil(lambda: dialog.height() > start_height)
    assert_every_line_shows(qtbot, dialog)
    with_detail = dialog.height()
    QTest.mouseClick(dialog.advanced_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.height() > with_detail)
    assert dialog.advanced_panel.isVisible()
    assert_every_line_shows(qtbot, dialog)
    QTest.mouseClick(dialog.advanced_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.height() == with_detail)
    dialog.resize(dialog.minimumWidth() + 400, dialog.height())
    qtbot.waitUntil(lambda: dialog.height() < with_detail)
    assert_every_line_shows(qtbot, dialog)


def assert_every_line_shows(qtbot, dialog) -> None:
    """The window fits itself on the layout request a new text posts, so it is awaited, not read right away."""
    qtbot.waitUntil(lambda: all(label.heightForWidth(label.width()) <= label.height()
                                for label in (dialog.message, dialog.detail)), timeout=2000)
    assert dialog.rect().contains(dialog.later_button.geometry())


def test_a_failed_job_shows_where_its_log_was_saved(qtbot, queue, tmp_path):
    dialog = open_dialog(qtbot, queue)
    job = dialog.job
    job.log_file = JobLogFile.create(tmp_path / "logs", "install-engines", datetime.now(), queue.clock)
    run_download(queue, job, 0.2)
    feed(queue, job, {"event": "fail", "step": "download-engine", "error": {
        "code": "model-download", "params": {"name": "torch.whl", "url": "https://x"}, "detail": "timeout"}})
    job.error = job.failed_step.error
    queue._finish(job, JobStatus.FAILED, exit_code=1)
    assert str(job.log_file.path) in dialog.notice.text() and dialog.notice.isVisible()
    assert not dialog.detail.isVisible()
    assert "failed" in job.log_file.path.read_text(encoding="utf-8")


def test_the_install_job_keeps_its_log_on_disk_from_start_to_end_and_so_does_every_other_job(tmp_path):
    created = idle_queue(logs_dir=lambda: tmp_path / "logs")
    install = created.enqueue("Install", ["install-engines", "--variant", "cpu"], None, "install-engines")
    other = created.enqueue("Other", ["fetch"], None, "fetch")
    created._schedule()
    assert other.log_file is None and install.log_file is not None
    assert install.log_file.path.parent == tmp_path / "logs"
    process = created._processes[install.id]
    process.print_text("plain output\n" + PREFIX + json.dumps({"event": "plan", "steps": [
        {"id": "download-engine", "weight": 1}]}) + "\n")
    process.end(0)
    text = install.log_file.path.read_text(encoding="utf-8")
    assert "install-engines --variant cpu" in text and "plain output" in text and "done (exit code 0)" in text
    assert other.log_file is not None and other.log_file.path.name.startswith("fetch-")


def test_advanced_hides_the_folders_until_clicked_and_saves_the_chosen_ones(qtbot, queue, tmp_path):
    asked = []
    chosen = {"Choose the projects folder": tmp_path / "songs", "Choose the temporary files folder": tmp_path / "temp"}

    def pick(parent, caption, start):
        asked.append(caption)
        return chosen[caption]

    dialog = open_dialog(qtbot, queue, folder_picker=pick)
    assert dialog.advanced_button.isVisible() and not dialog.advanced_panel.isVisible()
    assert dialog.job is not None, "the default path starts the download without touching Advanced"
    QTest.mouseClick(dialog.advanced_button, Qt.MouseButton.LeftButton)
    assert dialog.advanced_panel.isVisible()
    changed = []
    dialog.folders_changed.connect(lambda: changed.append(True))
    QTest.mouseClick(dialog.library_button, Qt.MouseButton.LeftButton)
    QTest.mouseClick(dialog.cache_button, Qt.MouseButton.LeftButton)
    assert asked == list(chosen) and len(changed) == 2
    assert locations.library_dir() == tmp_path / "songs" and locations.resolve(locations.CACHE) == tmp_path / "temp"
    assert dialog.library_edit.text() == str(tmp_path / "songs") and dialog.cache_edit.text() == str(tmp_path / "temp")
    QTest.mouseClick(dialog.advanced_button, Qt.MouseButton.LeftButton)
    assert not dialog.advanced_panel.isVisible()


def test_a_cancelled_folder_picker_changes_nothing(qtbot, queue):
    dialog = open_dialog(qtbot, queue, folder_picker=lambda parent, caption, start: None)
    QTest.mouseClick(dialog.advanced_button, Qt.MouseButton.LeftButton)
    QTest.mouseClick(dialog.library_button, Qt.MouseButton.LeftButton)
    assert not locations.config_file().exists()


def test_advanced_is_not_offered_when_the_folders_were_already_chosen(qtbot, queue, tmp_path):
    locations.update_configured_paths({locations.LIBRARY: tmp_path / "songs"})
    dialog = open_dialog(qtbot, queue)
    assert not dialog.advanced_button.isVisible()


# The update from 0.3.1 to 0.3.3 on Windows with an NVIDIA card: of 2.88 GB of wheels only ncls and sox changed.
UPDATE_PLAN = {**NVIDIA_PLAN, "is_update": True, "download_bytes": 973_210 + 40_164,
               "installed_bytes": int((973_210 + 40_164) * 1.9), "disk_bytes": int((973_210 + 40_164) * 1.9)}


def test_an_update_says_it_downloads_only_the_wheels_that_changed_in_mb(qtbot, queue, monkeypatch):
    monkeypatch.setattr(engine_setup_dialog.engine_environment, "activate", lambda: None)
    dialog = open_dialog(qtbot, queue, UPDATE_PLAN, state={"variant": "cuda", "backend": "cuda",
                                                           "fallback_reason": "", "failed_downloads": []})
    assert dialog.message.text() == "Zapada Studio updates its AI engine for this version: 1 MB to download."
    assert "GB" not in dialog.message.text() and not dialog.notice.isVisible()
    assert dialog.job.label == "Update the AI engine"
    assert dialog.job.arguments == ["install-engines", "--variant", "cuda"]
    QTest.mouseClick(dialog.hide_button, Qt.MouseButton.LeftButton)
    assert not dialog.isVisible() and dialog.job.is_active


def test_an_update_with_nothing_to_download_says_so_and_closes_by_itself(qtbot, queue, monkeypatch):
    monkeypatch.setattr(engine_setup_dialog.engine_environment, "activate", lambda: None)
    plan = {**UPDATE_PLAN, "variant": "cpu", "backend": "cpu", "download_bytes": 0}
    dialog = open_dialog(qtbot, queue, plan, state={"variant": "cpu", "backend": "cpu", "fallback_reason": "",
                                                    "failed_downloads": []})
    assert dialog.message.text() == "Zapada Studio updates its AI engine for this version, with nothing to download."
    assert not dialog.slow_notice.isVisible()
    queue._finish(dialog.job, JobStatus.DONE, exit_code=0)
    assert not dialog.isVisible() and dialog.result() == dialog.DialogCode.Accepted



def write_old_engine(tmp_path: Path, monkeypatch) -> None:
    """An engine installed by 0.3.3 (a state without `wheels`) and a new manifest where 1 of its 3 wheels changed."""
    site_packages = tmp_path / "engines" / "site-packages"
    wheels = []
    for name, sha256 in (("alpha", "a"), ("beta", "b"), ("gamma", "c")):
        filename = f"{name}-1.0-py3-none-any.whl"
        dist_info = site_packages / f"{name}-1.0.dist-info"
        dist_info.mkdir(parents=True)
        (site_packages / f"{name}.py").write_bytes(b"VALUE = 1\n")  # 10 bytes, as its RECORD says, on Windows too
        (dist_info / "direct_url.json").write_text(json.dumps({"url": f"file:///w/{filename}"}), encoding="utf-8")
        (dist_info / "RECORD").write_text(f"{name}.py,,10\n", encoding="utf-8")
        wheels.append({"name": name, "version": "1.0", "filename": filename, "sha256": sha256, "size": 3_000_000,
                       "url": f"https://files.pythonhosted.org/packages/{filename}"})
    wheels[2]["filename"] = "gamma-1.1-py3-none-any.whl"
    manifests = tmp_path / "manifests"
    manifests.mkdir()
    (manifests / f"{engine_setup.platform_key()}-cpu.json").write_text(json.dumps(
        {"format": 1, "platform": engine_setup.platform_key(), "variant": "cpu", "wheels": wheels}), encoding="utf-8")
    monkeypatch.setenv(engine_setup.MANIFEST_VARIABLE, str(manifests))
    monkeypatch.setenv("ZAPADA_ENGINES_DIR", str(tmp_path / "engines"))
    engine_setup.write_state({"status": "installed", "variant": "cpu", "backend": "cpu", "gfx": "", "python": "3.12",
                              "manifest_sha256": "sha of the 0.3.3 manifest", "failed_downloads": []})
    monkeypatch.setattr(first_start_downloads, "pending_downloads", lambda *arguments, **keywords: [])
    monkeypatch.setattr(engine_setup, "make_plan", partial(engine_setup.make_plan,
                                                           probe=lambda **keywords: gpu_probe.Selection("cpu")))


def test_the_first_update_from_an_old_engine_is_checked_without_freezing_the_window(qtbot, queue, tmp_path,
                                                                                       monkeypatch):
    """Reading every package of an old engine runs in the background: the window says it is checking, the
    interface keeps answering (a timer keeps firing during a slowed read) and then it shows the real update."""
    write_old_engine(tmp_path, monkeypatch)
    assert engine_setup.needs_engine_scan()
    read_dist_info = engine_delta.wheel_from_dist_info

    def slow_read(site_packages, dist_info):
        time.sleep(0.3)
        return read_dist_info(site_packages, dist_info)

    monkeypatch.setattr(engine_delta, "wheel_from_dist_info", slow_read)
    ticks = []
    timer = QTimer()
    timer.timeout.connect(lambda: ticks.append(True))
    timer.start(20)
    dialog = EngineSetupDialog(queue, is_checking=True)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.message.text() == "Checking the installed AI engine..."
    qtbot.waitUntil(lambda: dialog.plan is not None, timeout=10000)
    timer.stop()
    assert len(ticks) >= 15
    assert dialog.message.text() == "Zapada Studio updates its AI engine for this version: 3 MB to download."
    QTest.mouseClick(dialog.hide_button, Qt.MouseButton.LeftButton)
    assert dialog.job.label == "Update the AI engine" and dialog.job.is_active and not dialog.isVisible()


def test_a_check_that_finds_nothing_to_do_closes_the_window_by_itself(qtbot, queue):
    dialog = EngineSetupDialog(queue, plan_reader=lambda: None, is_checking=True)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: not dialog.isVisible(), timeout=5000)
    assert dialog.job is None and not queue.jobs


def test_an_update_on_a_card_the_install_already_told_about_closes_by_itself(qtbot, queue, monkeypatch):
    monkeypatch.setattr(engine_setup_dialog.engine_environment, "activate", lambda: None)
    plan = {**UPDATE_PLAN, "variant": "cpu", "backend": "cpu", "fallback_reason": "old-driver"}
    dialog = open_dialog(qtbot, queue, plan, state={"variant": "cpu", "backend": "cpu", "fallback_reason": "old-driver",
                                                    "gpu_name": "NVIDIA GeForce GTX 760", "failed_downloads": []})
    assert not dialog.slow_notice.isVisible() and not dialog.notice.isVisible()
    queue._finish(dialog.job, JobStatus.DONE, exit_code=0)
    assert not dialog.isVisible() and dialog.result() == dialog.DialogCode.Accepted


def offered_sound_plan(plan=NVIDIA_PLAN) -> dict:
    """The plan of a first install that offers every sound pack of the manifest (sizes as the manifest says)."""
    return {**plan, "sound_packs": [{"id": pack.id, "size": pack.size}
                                    for pack in sound_downloads.load_packs().values()]}


def test_the_sounds_are_offered_checked_with_their_size_and_the_total_and_wait_for_the_person(qtbot, queue):
    plan = offered_sound_plan()
    dialog = open_dialog(qtbot, queue, plan)
    packs = sound_downloads.load_packs()
    assert dialog.job is None and dialog.sounds_panel.isVisibleTo(dialog)
    assert set(dialog.sound_boxes) == set(packs) and all(box.isChecked() for box in dialog.sound_boxes.values())
    woodwinds = dialog.sound_boxes["woodwinds"]
    assert woodwinds.text() == f"Woodwinds ({format_size(packs['woodwinds'].size)})"
    assert dialog.sounds_total.text() == f"{format_size(sum(pack.size for pack in packs.values()))} selected"
    assert "Real recorded instruments" in dialog.findChild(type(dialog.sounds_total),
                                                           "EngineSetupSoundsExplanation").text()
    assert not dialog.progress.isVisibleTo(dialog) and not dialog.later_button.isVisibleTo(dialog)


def test_the_selection_and_its_total_follow_the_checkboxes(qtbot, queue):
    dialog = open_dialog(qtbot, queue, offered_sound_plan())
    packs = sound_downloads.load_packs()
    for pack_id in ("guitar", "synth"):
        dialog.sound_boxes[pack_id].setChecked(False)
    assert dialog.selected_sound_packs() == [pack_id for pack_id in packs if pack_id not in ("guitar", "synth")]
    assert dialog.selected_sounds_bytes() == sum(pack.size for pack_id, pack in packs.items()
                                                 if pack_id not in ("guitar", "synth"))
    for box in dialog.sound_boxes.values():
        box.setChecked(False)
    assert dialog.selected_sound_packs() == [] and dialog.sounds_total.text() == "Nothing selected"


def test_install_downloads_the_engine_and_exactly_the_checked_packs_in_one_job(qtbot, queue):
    dialog = open_dialog(qtbot, queue, offered_sound_plan(), languages=["es"])
    for pack_id in ("brass", "double-bass"):
        QTest.mouseClick(dialog.sound_boxes[pack_id], Qt.MouseButton.LeftButton, pos=dialog.sound_boxes[pack_id].rect()
                         .topLeft() + QPoint(6, 6))
    assert not dialog.sound_boxes["brass"].isChecked() and "9" not in dialog.sounds_total.text()
    QTest.mouseClick(dialog.install_button, Qt.MouseButton.LeftButton)
    expected = [pack_id for pack_id in sound_downloads.load_packs() if pack_id not in ("brass", "double-bass")]
    assert len(expected) == 7
    assert dialog.job.arguments == ["install-engines", "--variant", "cuda", "--languages", "es",
                                    "--sounds", ",".join(expected)]
    assert dialog.job.stage == "install-engines" and not dialog.sounds_panel.isVisible()
    assert dialog.progress.isVisible() and dialog.later_button.isVisible() and dialog.hide_button.isVisible()
    assert not dialog.install_button.isVisible() and not dialog.install_without_sounds_button.isVisible()


def test_install_without_sounds_installs_only_the_engine(qtbot, queue):
    dialog = open_dialog(qtbot, queue, offered_sound_plan())
    QTest.mouseClick(dialog.install_without_sounds_button, Qt.MouseButton.LeftButton)
    assert dialog.job.arguments == ["install-engines", "--variant", "cuda"]
    assert dialog.selected_sound_packs() == [] and dialog.progress.isVisible()


def test_install_with_every_box_unchecked_does_the_same_as_install_without_sounds(qtbot, queue):
    dialog = open_dialog(qtbot, queue, offered_sound_plan())
    for box in dialog.sound_boxes.values():
        box.setChecked(False)
    QTest.mouseClick(dialog.install_button, Qt.MouseButton.LeftButton)
    assert dialog.job.arguments == ["install-engines", "--variant", "cuda"]


def test_the_disk_check_counts_the_checked_packs_and_the_total_says_so(qtbot, queue):
    packs = sound_downloads.load_packs()
    everything = sum(pack.size for pack in packs.values())
    engine_needed = (NVIDIA_PLAN["download_bytes"] + NVIDIA_PLAN["installed_bytes"]
                     + engine_setup.FREE_SPACE_MARGIN_BYTES)
    plan = offered_sound_plan({**NVIDIA_PLAN, "free_bytes": engine_needed + everything - 1})
    dialog = open_dialog(qtbot, queue, plan)
    assert not dialog.has_space_for_selection() and not dialog.install_button.isEnabled()
    assert dialog.sounds_total.text().startswith("There is not enough free disk space for these sounds")
    assert format_size(engine_needed + everything) in dialog.sounds_total.text()
    dialog.sound_boxes["drums"].setChecked(False)
    assert dialog.has_space_for_selection() and dialog.install_button.isEnabled()
    assert dialog.sounds_total.text().endswith("selected")
    dialog.sound_boxes["drums"].setChecked(True)
    QTest.mouseClick(dialog.install_without_sounds_button, Qt.MouseButton.LeftButton)
    assert dialog.job.arguments == ["install-engines", "--variant", "cuda"]


def test_a_sound_pack_that_failed_is_named_and_points_to_settings(qtbot, queue, monkeypatch):
    monkeypatch.setattr(engine_setup_dialog.engine_environment, "activate", lambda: None)
    failed = [{"kind": "sound", "name": "drums", "code": "model-download"},
              {"kind": "addon", "name": "musescore", "code": "model-download"}]
    dialog = open_dialog(qtbot, queue, offered_sound_plan(), state={"variant": "cuda", "backend": "cuda",
                                                                    "fallback_reason": "", "failed_downloads": failed})
    QTest.mouseClick(dialog.install_button, Qt.MouseButton.LeftButton)
    queue._finish(dialog.job, JobStatus.DONE, exit_code=0)
    lines = dialog.notice.text().splitlines()
    assert len(lines) == 2 and "MuseScore" in lines[0] and "Drums and percussion" in lines[1]
    assert "Settings" in lines[1] and dialog.isVisible()


def test_the_retry_after_a_failure_keeps_the_chosen_packs(qtbot, queue):
    dialog = open_dialog(qtbot, queue, offered_sound_plan())
    dialog.sound_boxes["synth"].setChecked(False)
    QTest.mouseClick(dialog.install_button, Qt.MouseButton.LeftButton)
    first = dialog.job.arguments
    queue._finish(dialog.job, JobStatus.FAILED, exit_code=1)
    QTest.mouseClick(dialog.retry_button, Qt.MouseButton.LeftButton)
    assert dialog.job.arguments == first and "synth" not in first[-1]


def test_an_update_or_a_top_up_does_not_offer_the_sounds(qtbot, queue):
    dialog = open_dialog(qtbot, queue, TOP_UP_PLAN)
    assert dialog.job is not None and not dialog.sounds_panel.isVisibleTo(dialog)
    assert "--sounds" not in dialog.job.arguments


def test_the_plan_offers_the_packs_still_missing_of_a_first_install_only(monkeypatch, tmp_path):
    monkeypatch.setenv("ZAPADA_SOUNDS_DIR", str(tmp_path / "sounds"))
    monkeypatch.setattr(engine_setup, "setup_mode", lambda languages=(): engine_setup.INSTALL_MODE)
    install = {**NVIDIA_PLAN, "is_update": False}
    monkeypatch.setattr(engine_setup, "make_plan",
                        lambda languages=(): SimpleNamespace(to_payload=lambda: dict(install)))
    plan = engine_setup_dialog.read_plan()
    assert [pack["id"] for pack in plan["sound_packs"]] == list(sound_downloads.load_packs())
    assert all(pack["size"] > 0 for pack in plan["sound_packs"])
    install["is_update"] = True
    assert "sound_packs" not in engine_setup_dialog.read_plan()


UPDATE_STEPS = [{"id": "download-engine", "weight": 0.1}, {"id": "prepare-engine", "weight": 0.3},
                {"id": "install-engine", "weight": 0.3}, {"id": "check-engine", "weight": 0.3}]


def progress_event(step: str, done: int, total: int, unit: str) -> dict:
    return {"event": "progress", "step": step, "done": done, "total": total, "unit": unit, "rate": None,
            "remaining": None}


def test_an_update_says_what_each_phase_does_and_keeps_the_bar_moving(qtbot, queue):
    now = [1000.0]
    queue.clock = lambda: now[0]
    dialog = open_dialog(qtbot, queue)
    job = dialog.job
    job.status, job.started_at = JobStatus.RUNNING, queue.clock()
    feed(queue, job, {"event": "plan", "steps": UPDATE_STEPS}, {"event": "start", "step": "prepare-engine"})
    assert dialog.step_track.isVisible() and dialog.step_track.target is None
    assert dialog.detail.text().splitlines() == ["Prepare the new AI engine", "0:00 elapsed"]

    feed(queue, job, progress_event("prepare-engine", 31_400, 72_340, "files"))
    assert dialog.step_track.target == pytest.approx(31_400 / 72_340)
    assert dialog.detail.text().splitlines()[1].startswith("File 31400 of 72340  ·  0:00 elapsed")

    feed(queue, job, {"event": "phase", "step": "prepare-engine", "phase": "removing-packages",
                      "detail": {"count": 2, "names": "ncls, sox"}})
    assert dialog.detail.text().splitlines()[2] == "Removing the packages the new version replaces, such as ncls, sox."

    feed(queue, job, {"event": "done", "step": "prepare-engine"}, {"event": "start", "step": "install-engine"},
         {"event": "subject", "step": "install-engine", "kind": "packages", "items": ["torchaudio", "numpy"]},
         progress_event("install-engine", 1, 2, "packages"))
    assert dialog.detail.text().splitlines()[1].startswith("Package 1 of 2")
    assert dialog.detail.text().splitlines()[2] == "torchaudio and 1 more"

    feed(queue, job, {"event": "phase", "step": "install-engine", "phase": "compiling-packages", "detail": {}})
    assert "every later start is quick" in dialog.detail.text().splitlines()[2]
    feed(queue, job, {"event": "phase", "step": "install-engine", "phase": "swapping-engine", "detail": {}})
    assert "new engine in place" in dialog.detail.text().splitlines()[2]

    feed(queue, job, {"event": "done", "step": "install-engine"}, {"event": "start", "step": "check-engine"})
    assert dialog.step_track.target is None
    feed(queue, job, {"event": "phase", "step": "check-engine", "phase": "loading-torch", "detail": {}})
    assert "Loading PyTorch" in dialog.detail.text().splitlines()[2]
    feed(queue, job, {"event": "phase", "step": "check-engine", "phase": "testing-device",
                      "detail": {"device": "gpu"}})
    assert "Testing the graphics card" in dialog.detail.text().splitlines()[2]
    feed(queue, job, {"event": "subject", "step": "check-engine", "kind": "modules", "items": ["pytorch_lightning"]},
         progress_event("check-engine", 4, 11, "modules"))
    assert dialog.detail.text().splitlines()[1].startswith("Module 4 of 11")
    assert dialog.detail.text().splitlines()[2] == "Loading pytorch_lightning"
    assert dialog.step_track.target == pytest.approx(4 / 11)
    qtbot.waitUntil(lambda: dialog.detail.heightForWidth(dialog.detail.width()) <= dialog.detail.height())
    assert_every_line_shows(qtbot, dialog)


def test_a_step_that_sends_nothing_keeps_its_elapsed_time_running(qtbot, queue):
    now = [1000.0]
    queue.clock = lambda: now[0]
    dialog = open_dialog(qtbot, queue)
    job = dialog.job
    job.status, job.started_at = JobStatus.RUNNING, queue.clock()
    feed(queue, job, {"event": "plan", "steps": UPDATE_STEPS}, {"event": "start", "step": "check-engine"},
         progress_event("check-engine", 0, 11, "modules"))
    assert "0:00 elapsed" in dialog.detail.text()
    now[0] += 65
    dialog._tick()
    assert "1:05 elapsed" in dialog.detail.text()
    assert dialog.elapsed_timer.isActive()


def test_a_card_that_fails_the_check_is_told_before_the_processor_engine_downloads(qtbot, queue):
    dialog = open_dialog(qtbot, queue)
    job = dialog.job
    job.status, job.started_at = JobStatus.RUNNING, queue.clock()
    feed(queue, job, {"event": "plan", "steps": UPDATE_STEPS}, {"event": "start", "step": "check-engine"})
    assert "did not answer the check" not in dialog.message.text()
    feed(queue, job, {"event": "ready", "milestone": engine_setup.CPU_FALLBACK_MILESTONE})
    assert "did not answer the check" in dialog.message.text()
    assert "processor" in dialog.message.text()
