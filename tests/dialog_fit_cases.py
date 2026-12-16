"""Every dialog and popup of the app opened with its longest real content, for the fit audit (test_dialog_fit_e2e.py).

Each case builds its window the way the app does, puts it in the state with the most text (a download in flight with
its figures, the longest error message of app/tasks/error_messages.py, a long folder path, a failure with its
fallback buttons) and returns it shown. `find_misfits` then lists every visible text that does not fit its widget
(tests/layout_checks.py) and every widget that lies outside its window. A word wider than a wrapped label is not a
misfit: Qt breaks it anywhere.

The module also runs on its own (`python tests/dialog_fit_cases.py`) so the audit can run in a new process with
another scale factor (QT_SCALE_FACTOR is read when the application starts): it prints the misfits of every case and
language as JSON."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from layout_checks import find_clipped_scroll_contents, find_cut_texts
from PySide6.QtCore import QRect, QSettings
from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QMessageBox, QWidget

GB = 1_000_000_000
LANGUAGES = ("en", "es", "de", "ru")
SCALES = (1.0, 1.25, 1.5)
# A folder path as long as a real one on Windows, with a user name and the app's data folder.
LONG_PATH = (r"C:\Users\Maximiliano Fernandez\AppData\Local\Zapada Studio\logs"
             r"\install-engines-2026-12-14-10-15-00.log")
LONG_DETAIL = ("ERROR: Could not download https://download.pytorch.org/whl/cu128/torch-2.9.0%2Bcu128-cp312-cp312-"
               "win_amd64.whl: connection reset by peer after 1.2 GB")
WORK_TITLE = "Milonga para una orquesta de cuerdas y bandoneón (versión en vivo)"
LONG_GPU = "NVIDIA GeForce RTX 4070 Ti SUPER Laptop GPU"
WHEELS = ["torch-2.9.0-cp312-cp312-win_amd64.whl", "opentelemetry_exporter_otlp_proto_grpc-1.38.0-py3-none-any.whl",
          "onnx_pytorch-0.1.5-py3-none-any.whl", "numpy-2.3.0-cp312-cp312-win_amd64.whl",
          "scipy-1.16.0-cp312-cp312-win_amd64.whl", "librosa-0.11.0-py3-none-any.whl"]


@dataclass
class Scene:
    """What a case needs besides the window: a scratch folder and the objects that must outlive the call."""

    folder: Path
    keep: list = field(default_factory=list)


Case = Callable[[Scene], QWidget]


def show(widget: QWidget) -> QWidget:
    widget.show()
    settle()
    return widget


def settle() -> None:
    for _ in range(5):
        QApplication.processEvents()
        QApplication.sendPostedEvents()


def app_settings(scene: Scene):
    from zapada.app.settings import AppSettings

    return AppSettings(QSettings(str(scene.folder / "settings.ini"), QSettings.Format.IniFormat))


class LongParams(dict):
    """Parameters of an error message: each one a long realistic value."""

    def __missing__(self, key: str) -> str:
        return LONG_PATH if key in {"path", "folder", "file", "name"} else "1234567890"


def longest_error_info():
    """The error whose message is the longest in the current language, with a long raw detail."""
    from zapada.app.tasks.error_messages import MESSAGES, error_message
    from zapada.errors import ErrorInfo

    infos = [ErrorInfo(code, LongParams(), LONG_DETAIL) for code in MESSAGES]
    return max(infos, key=lambda info: len(error_message(info)))


def longest_coded_error():
    from zapada.errors import CodedError

    error = CodedError("unexpected")
    error.info = longest_error_info()
    return error


# The engine setup window.

NVIDIA_PLAN = {"variant": "cuda", "backend": "cuda", "gpu_name": LONG_GPU, "driver": "620.73", "gfx": "",
               "fallback_reason": "", "download_bytes": int(4.7 * GB), "installed_bytes": int(3.2 * GB),
               "disk_bytes": int(7.2 * GB), "free_bytes": 200 * GB, "has_space": True}


def engine_dialog(scene: Scene, plan: dict, state: dict | None = None):
    from job_queue_double import held_queue

    from zapada.app.dialogs.engine_setup_dialog import EngineSetupDialog

    queue = held_queue()
    scene.keep.append(queue)
    dialog = EngineSetupDialog(queue, plan_reader=lambda: dict(plan), state_reader=lambda: state,
                               settings=app_settings(scene), offers_folders=True)
    dialog.show()
    while dialog.plan is None and not dialog.close_button.isVisible():
        QApplication.processEvents()
    settle()
    return dialog


def feed(dialog, *events: dict) -> None:
    from zapada.app.tasks.jobs import JobStatus
    from zapada.progress import PREFIX

    queue, job = dialog.queue, dialog.job
    if job.status != JobStatus.RUNNING:
        job.status, job.started_at = JobStatus.RUNNING, queue.clock()
    queue._consume(job, "".join(PREFIX + json.dumps(event) + "\n" for event in events), is_final=False)
    settle()


def engine_downloading(scene: Scene) -> QWidget:
    dialog = engine_dialog(scene, NVIDIA_PLAN)
    feed(dialog, {"event": "plan", "steps": [{"id": "download-engine", "weight": 0.6},
                                             {"id": "install-engine", "weight": 0.4}]},
         {"event": "start", "step": "download-engine"},
         {"event": "subject", "step": "download-engine", "kind": "downloads", "items": WHEELS},
         {"event": "progress", "step": "download-engine", "done": 1.2 * GB, "total": 3.3 * GB, "unit": "bytes",
          "rate": 4_800_000.0, "remaining": 437.0})
    return dialog


UPDATE_PLAN = {"event": "plan", "steps": [
    {"id": "download-engine", "weight": 0.1}, {"id": "prepare-engine", "weight": 0.3},
    {"id": "install-engine", "weight": 0.3}, {"id": "check-engine", "weight": 0.3}]}


def engine_updating(scene: Scene, *events: dict) -> QWidget:
    """The window in the middle of an update, with the steps before the one in `events` already done."""
    dialog = engine_dialog(scene, {**NVIDIA_PLAN, "mode": "update", "download_bytes": 1_000_000})
    feed(dialog, UPDATE_PLAN, *events)
    return dialog


def engine_linking(scene: Scene) -> QWidget:
    return engine_updating(scene, {"event": "start", "step": "prepare-engine"},
                           {"event": "progress", "step": "prepare-engine", "done": 31_400, "total": 72_340,
                            "unit": "files", "rate": 9_000.0, "remaining": 5.0})


def engine_removing(scene: Scene) -> QWidget:
    return engine_updating(scene, {"event": "start", "step": "prepare-engine"},
                           {"event": "phase", "step": "prepare-engine", "phase": "removing-packages",
                            "detail": {"count": 3, "names": "nvidia-cudnn-cu12, nvidia-cusparselt-cu12, triton"}})


def engine_installing_packages(scene: Scene) -> QWidget:
    return engine_updating(scene, {"event": "start", "step": "install-engine"},
                           {"event": "subject", "step": "install-engine", "kind": "packages",
                            "items": ["pytorch-lightning", "torchaudio", "numpy"]},
                           {"event": "progress", "step": "install-engine", "done": 1, "total": 3, "unit": "packages",
                            "rate": None, "remaining": None})


def engine_compiling(scene: Scene) -> QWidget:
    return engine_updating(scene, {"event": "start", "step": "install-engine"},
                           {"event": "progress", "step": "install-engine", "done": 3, "total": 3, "unit": "packages",
                            "rate": None, "remaining": None},
                           {"event": "phase", "step": "install-engine", "phase": "compiling-packages", "detail": {}})


def engine_swapping(scene: Scene) -> QWidget:
    return engine_updating(scene, {"event": "start", "step": "install-engine"},
                           {"event": "phase", "step": "install-engine", "phase": "swapping-engine", "detail": {}})


def engine_loading_torch(scene: Scene) -> QWidget:
    return engine_updating(scene, {"event": "start", "step": "check-engine"},
                           {"event": "phase", "step": "check-engine", "phase": "loading-torch", "detail": {}})


def engine_testing_card(scene: Scene) -> QWidget:
    return engine_updating(scene, {"event": "start", "step": "check-engine"},
                           {"event": "phase", "step": "check-engine", "phase": "testing-device",
                            "detail": {"device": "gpu"}})


def engine_checking_modules(scene: Scene) -> QWidget:
    return engine_updating(scene, {"event": "start", "step": "check-engine"},
                           {"event": "subject", "step": "check-engine", "kind": "modules",
                            "items": ["pytorch_lightning"]},
                           {"event": "progress", "step": "check-engine", "done": 4, "total": 11, "unit": "modules",
                            "rate": None, "remaining": None})


def engine_falling_back(scene: Scene) -> QWidget:
    return engine_updating(scene, {"event": "start", "step": "check-engine"}, {"event": "fail", "step": "check-engine"},
                           {"event": "ready", "milestone": "cpu-fallback"})


def engine_downloading_models(scene: Scene) -> QWidget:
    dialog = engine_dialog(scene, {"mode": "top-up", "download_bytes": int(5.5 * GB), "installed_bytes": 0,
                                   "disk_bytes": int(5.8 * GB), "free_bytes": 200 * GB, "has_space": True})
    feed(dialog, {"event": "plan", "steps": [{"id": "download-models", "weight": 1}]},
         {"event": "start", "step": "download-models"},
         {"event": "subject", "step": "download-models", "kind": "downloads",
          "items": ["whisper:large-v3", "align:es", "addon:musescore", "addon:audiveris", "sound:piano"]},
         {"event": "progress", "step": "download-models", "done": 0.4 * GB, "total": 5.5 * GB, "unit": "bytes",
          "rate": 12_500_000.0, "remaining": 1200.0})
    return dialog


def engine_on_processor(scene: Scene) -> QWidget:
    dialog = engine_dialog(scene, {**NVIDIA_PLAN, "variant": "cpu", "backend": "cpu", "fallback_reason": "old-driver"})
    feed(dialog, {"event": "plan", "steps": [{"id": "install-engine", "weight": 1}]},
         {"event": "start", "step": "install-engine"})
    return dialog


def engine_offering_sounds(scene: Scene) -> QWidget:
    from zapada.runtime import sound_downloads

    packs = [{"id": pack.id, "size": pack.size} for pack in sound_downloads.load_packs().values()]
    return engine_dialog(scene, {**NVIDIA_PLAN, "sound_packs": packs})


def engine_offering_sounds_without_space(scene: Scene) -> QWidget:
    from zapada.runtime import sound_downloads

    packs = [{"id": pack.id, "size": pack.size} for pack in sound_downloads.load_packs().values()]
    return engine_dialog(scene, {**NVIDIA_PLAN, "sound_packs": packs, "free_bytes": 9 * GB})


def engine_failed(scene: Scene) -> QWidget:
    from zapada.app.tasks.job_log import JobLogFile
    from zapada.app.tasks.jobs import JobStatus

    dialog = engine_dialog(scene, NVIDIA_PLAN)
    feed(dialog, {"event": "plan", "steps": [{"id": "download-engine", "weight": 1}]},
         {"event": "start", "step": "download-engine"})
    job = dialog.job
    job.log_file = JobLogFile(Path(LONG_PATH), dialog.queue.clock)
    job.error = longest_error_info()
    dialog.queue._finish(job, JobStatus.FAILED, exit_code=1)
    settle()
    return dialog


def engine_ready_with_failures(scene: Scene) -> QWidget:
    from zapada.app.dialogs import engine_setup_dialog
    from zapada.app.tasks.jobs import JobStatus

    engine_setup_dialog.engine_environment.activate = lambda: None
    failed = [{"kind": "addon", "name": "musescore"}, {"kind": "addon", "name": "audiveris"},
              {"kind": "align", "name": "es"}, {"kind": "align", "name": "de"}, {"kind": "sound", "name": "piano"}]
    state = {"variant": "cpu", "backend": "cpu", "fallback_reason": "unsupported-gfx", "gpu_name": LONG_GPU,
             "failed_downloads": failed}
    dialog = engine_dialog(scene, NVIDIA_PLAN, state)
    dialog.queue._finish(dialog.job, JobStatus.DONE, exit_code=0)
    settle()
    return dialog


def engine_without_space(scene: Scene) -> QWidget:
    return engine_dialog(scene, {**NVIDIA_PLAN, "free_bytes": int(2.1 * GB), "has_space": False})


# The other dialogs.

def about(scene: Scene) -> QWidget:
    from zapada.app.dialogs.about_dialog import AboutDialog

    return show(AboutDialog())


def keyboard_shortcuts(scene: Scene) -> QWidget:
    from zapada.app.dialogs.help_dialog import HelpDialog

    return show(HelpDialog())


def settings(scene: Scene) -> QWidget:
    from zapada.app.dialogs.settings_dialog import SettingsDialog

    return show(SettingsDialog(app_settings(scene)))


def settings_without_microphones(scene: Scene) -> QWidget:
    """Settings when the list of microphones fails: the longest error in its status line."""
    from fake_audio_input import FakeInputBackend

    from zapada.app.dialogs.settings_dialog import SettingsDialog
    from zapada.audio.audio_input import AudioInput

    class RefusingInput(AudioInput):
        def list_devices(self):
            raise longest_coded_error()

    audio_input = RefusingInput(FakeInputBackend())
    scene.keep.append(audio_input)
    return show(SettingsDialog(app_settings(scene), audio_input=audio_input))


def problem_report_failed(scene: Scene) -> QWidget:
    from zapada.app.dialogs.problem_report_dialog import ProblemReportDialog, error_message

    dialog = show(ProblemReportDialog())
    dialog.show_diagnostics_button.click()
    dialog._show_failure(error_message(""))
    settle()
    return dialog


def update_handoff(scene: Scene) -> QWidget:
    from zapada.app.dialogs.update_dialog import UpdateDialog

    dialog = show(UpdateDialog("0.12.10"))
    dialog.show_handoff()
    settle()
    return dialog


def update_failure(scene: Scene) -> QWidget:
    from zapada.app.dialogs.update_dialog import UpdateDialog

    dialog = show(UpdateDialog("0.12.10"))
    dialog.show_failure()
    settle()
    return dialog


LONG_NOTES = "### Added\n\n" + "\n".join(
    f"- A change of the release with a long explanation number {index} that wraps over several lines in the window."
    for index in range(20))


def update_controller_in(scene: Scene, state_name: str, install_kind: str = "app", notes: str = LONG_NOTES):
    """An update controller put in one state with the longest figures (the state machine is not run)."""
    from zapada.app.ui.toasts import ToastHost
    from zapada.app.update_controller import UpdateController
    from zapada.app.update_state import UpdateState
    from zapada.runtime import updates
    from zapada.runtime.transfer_meter import TransferMeter

    host = QWidget()
    scene.keep.append(host)
    controller = UpdateController(ToastHost(host), app_settings(scene), host)
    controller.update = updates.Update("0.12.10", "https://github.com/ramirojoaquin/zapada-studio/releases/tag/v0.12.10",
                                       "https://example.invalid/z.AppImage", 1, "", True, notes)
    controller.install_kind = install_kind
    controller.state = UpdateState(state_name)
    seconds = iter((0.0, 60.0))
    controller.meter = TransferMeter(clock=lambda: next(seconds))
    controller.meter.update(0, 3 * GB)
    controller.meter.update(2 * GB, 3 * GB)
    scene.keep.append(controller)
    return controller


def update_card(state_name: str, install_kind: str = "app") -> Case:
    def build(scene: Scene) -> QWidget:
        from zapada.app.dialogs.update_panel import UpdateCard

        controller = update_controller_in(scene, state_name, install_kind)
        card = UpdateCard(controller)
        controller.card = card
        return show(card)

    return build


def settings_with_updates(scene: Scene) -> QWidget:
    from zapada.app.dialogs.settings_dialog import SettingsDialog

    controller = update_controller_in(scene, "available", notes="")
    return show(SettingsDialog(app_settings(scene), updater=controller))


def reprocess(scene: Scene) -> QWidget:
    from zapada.app.tasks.step_labels import STEP_IMPROVEMENTS
    from zapada.app.work.reprocess_dialog import ReprocessDialog

    return show(ReprocessDialog(list(STEP_IMPROVEMENTS)[:6]))


def audio_export(scene: Scene) -> QWidget:
    from zapada.app.dialogs.audio_export_dialog import AudioExportContext, AudioExportDialog
    from zapada.audio.track_tree import TrackNode

    tracks = tuple(TrackNode(track) for track in ("lead-vocal", "backing-vocals", "bass", "drums", "piano", "guitar"))
    context = AudioExportContext(work_root=scene.folder, title=WORK_TITLE, tracks=tracks, loop=(12.0, 48.5),
                                 speed_percent=75, transpose=-3, is_coupled=False, gains={"bass": 1.0},
                                 output_folder=scene.folder / "Música" / "Exportaciones de Zapada Studio")
    return show(AudioExportDialog(context))


def video_export(scene: Scene) -> QWidget:
    from zapada.app.dialogs.export_dialog import ExportContext, ExportDialog
    from zapada.works.parts import Part
    from zapada.works.view_state import StageSlot

    parts = tuple(Part(track=track, suggested_instrument=track, instrument=track, notes_source="transcribed",
                       has_notes=True, reason="", stage=f"transcribe-{track}") for track in ("piano", "bass"))
    context = ExportContext(
        work_root=scene.folder, title=WORK_TITLE, parts=parts, slots=(StageSlot("piano"), StageSlot("guitar", "bass")),
        my_track="piano", has_video=True, loop=(12.0, 48.5), speed_percent=75, transpose=-3, is_coupled=False,
        gains={"bass": 1.0}, pans={}, roll_mode="falling", lookahead_seconds=3.0, piano_sizes=None,
        split_sizes=(1, 1), tablature_instrument="guitar",
        output_folder=scene.folder / "Videos" / "Exportaciones de Zapada Studio")
    return show(ExportDialog(context))


def tap_calibration(scene: Scene) -> QWidget:
    from zapada.app.dialogs.tap_calibration_dialog import TapCalibrationDialog

    return show(TapCalibrationDialog())


def tuner(scene: Scene) -> QWidget:
    from fake_audio_input import FakeInputBackend

    from zapada.app.dialogs.tuner_dialog import TunerDialog
    from zapada.audio.audio_input import AudioInput

    audio_input = AudioInput(FakeInputBackend())
    scene.keep.append(audio_input)
    return show(TunerDialog(app_settings(scene), audio_input))


def chord_sheet(scene: Scene) -> QWidget:
    from zapada.app.dialogs.chord_sheet_dialog import ChordSheetDialog

    return show(ChordSheetDialog(app_settings(scene)))


def lrclib_search(scene: Scene) -> QWidget:
    from zapada.app.dialogs.lyrics_source_dialogs import LrclibSearchDialog

    return show(LrclibSearchDialog(WORK_TITLE, "Orquesta típica del barrio", 245.0))


def paste_lyrics(scene: Scene) -> QWidget:
    from zapada.app.dialogs.lyrics_source_dialogs import PasteLyricsDialog

    return show(PasteLyricsDialog())


def karaoke_settings(scene: Scene) -> QWidget:
    from zapada.app.viewers.song_viewer_options import KaraokeSettingsDialog
    from zapada.app.viewers.voice.karaoke_style import KaraokeStyle

    return show(KaraokeSettingsDialog(KaraokeStyle()))


def new_work(scene: Scene) -> QWidget:
    from zapada.app.library.work_dialogs import NewWorkDialog

    return show(NewWorkDialog())


def open_local_file(scene: Scene) -> QWidget:
    from zapada.app.library.work_dialogs import NewWorkDialog

    return show(NewWorkDialog(LONG_PATH, is_url=False))


def edit_work(scene: Scene) -> QWidget:
    from zapada.app.library.work_dialogs import EditWorkDialog

    return show(EditWorkDialog(WORK_TITLE, "Orquesta típica del barrio"))


def task_progress_failed(scene: Scene) -> QWidget:
    """An import whose download failed: the rows, the red row with its error and the status with Retry."""
    from job_queue_double import held_queue

    from zapada.app.tasks.import_session import ImportSession, NewWorkRequest
    from zapada.app.tasks.jobs import JobStatus
    from zapada.app.tasks.pipeline_runner import PipelineRunner
    from zapada.app.tasks.task_progress import TaskProgressDialog
    from zapada.progress import PREFIX

    queue = held_queue()
    scene.keep.append(queue)
    root = scene.folder / "work"
    root.mkdir()
    url = "https://example.com/watch?v=a-very-long-video-identifier-of-the-source"
    job = queue.enqueue(f"Import: {WORK_TITLE}", ["fetch", url, str(root)], root, "fetch", work_title=WORK_TITLE)
    session = ImportSession(queue, PipelineRunner(queue, app_settings(scene)), NewWorkRequest(url, WORK_TITLE, False),
                            WORK_TITLE, root, job)
    dialog = show(TaskProgressDialog(session))
    job.status, job.started_at = JobStatus.RUNNING, queue.clock()
    events = [{"event": "plan", "steps": [{"id": step, "weight": 1} for step in ("metadata", "download-video",
                                                                                   "download-audio", "merge")]},
              {"event": "start", "step": "metadata"}, {"event": "done", "step": "metadata"},
              {"event": "start", "step": "download-video"},
              {"event": "fail", "step": "download-audio", "error": LONG_DETAIL}]
    queue._consume(job, "".join(PREFIX + json.dumps(event) + "\n" for event in events), is_final=False)
    job.error = longest_error_info()
    queue._finish(job, JobStatus.FAILED, exit_code=1)
    settle()
    return dialog


def tap_calibration_failed(scene: Scene) -> QWidget:
    """The calibration whose speaker could not be opened: the longest error in the result line."""
    from zapada.app.dialogs.tap_calibration_dialog import TapCalibrationDialog

    class RefusingOutput:
        def __init__(self, *_args) -> None:
            pass

        def start(self) -> None:
            raise longest_coded_error()

        def stop(self) -> None:
            pass

    dialog = show(TapCalibrationDialog(output_factory=RefusingOutput))
    dialog.start_button.click()
    settle()
    return dialog


def tuner_failed(scene: Scene) -> QWidget:
    """The tuner whose microphone could not be opened: the longest error as its hint."""
    from fake_audio_input import FakeInputBackend

    from zapada.app.dialogs.tuner_dialog import TunerDialog
    from zapada.audio.audio_input import AudioInput

    class RefusingInput(AudioInput):
        def subscribe(self, listener) -> None:
            raise longest_coded_error()

    audio_input = RefusingInput(FakeInputBackend())
    scene.keep.append(audio_input)
    return show(TunerDialog(app_settings(scene), audio_input))


def message_box(scene: Scene, ask: Callable[[], object]) -> QWidget:
    """The box an app function builds and runs with exec(): exec() is replaced to keep it open and return it."""
    shown: list[QMessageBox] = []
    original = QMessageBox.exec

    def keep_open(box: QMessageBox) -> int:
        shown.append(box)
        return 0

    QMessageBox.exec = keep_open
    try:
        ask()
    finally:
        QMessageBox.exec = original
    box = shown[-1]
    scene.keep.append(box)
    return show(box)


def confirm_deletion(scene: Scene) -> QWidget:
    from zapada.app.library.work_dialogs import confirm_work_deletion

    return message_box(scene, lambda: confirm_work_deletion(WORK_TITLE))


def confirm_recreation(scene: Scene) -> QWidget:
    from zapada.app.library.work_dialogs import confirm_work_recreation

    return message_box(scene, lambda: confirm_work_recreation(WORK_TITLE))


def error_box(scene: Scene) -> QWidget:
    """How the main window says a work could not be opened: a warning with the longest error and its detail."""
    from zapada.app.tasks.error_messages import error_text
    from zapada.app.ui.live_text import translate

    text = translate("MainWindow", "Could not open the work:\n{error}").format(error=error_text(longest_error_info()))
    return message_box(scene, lambda: QMessageBox(QMessageBox.Icon.Warning, translate("MainWindow", "Open work"),
                                                  text).exec())


def toast(scene: Scene) -> QWidget:
    from zapada.app.tasks.error_messages import error_text
    from zapada.app.ui.toasts import ToastHost

    window = QWidget()
    window.resize(1280, 800)
    scene.keep.append(window)
    host = ToastHost(window)
    window.show()
    host.show_message(error_text(longest_error_info()), "error", "Retry", lambda: None)
    settle()
    return host


def bar_help(scene: Scene) -> QWidget:
    from gpu_raster import video_stand_in

    from zapada.app.work.stage import Stage
    from zapada.audio.playback_clock import PlaybackClock
    from zapada.works.view_state import StageSlot

    stage = Stage(video_stand_in(), PlaybackClock())
    stage.resize(1400, 800)
    stage.show()
    scene.keep.append(stage)
    stage.set_slots((StageSlot("guitar"),))
    settle()
    bar = stage.panes["guitar"].bar
    bar.help_button.click()
    settle()
    return bar.help_button.popover


CASES: dict[str, Case] = {
    "engine-downloading": engine_downloading,
    "engine-downloading-models": engine_downloading_models,
    "engine-linking": engine_linking,
    "engine-removing": engine_removing,
    "engine-installing-packages": engine_installing_packages,
    "engine-compiling": engine_compiling,
    "engine-swapping": engine_swapping,
    "engine-loading-torch": engine_loading_torch,
    "engine-testing-card": engine_testing_card,
    "engine-checking-modules": engine_checking_modules,
    "engine-falling-back": engine_falling_back,
    "engine-on-processor": engine_on_processor,
    "engine-offering-sounds": engine_offering_sounds,
    "engine-offering-sounds-without-space": engine_offering_sounds_without_space,
    "engine-failed": engine_failed,
    "engine-ready-with-failures": engine_ready_with_failures,
    "engine-without-space": engine_without_space,
    "about": about,
    "keyboard-shortcuts": keyboard_shortcuts,
    "settings": settings,
    "settings-without-microphones": settings_without_microphones,
    "problem-report-failed": problem_report_failed,
    "update-handoff": update_handoff,
    "update-failure": update_failure,
    "update-card-available": update_card("available"),
    "update-card-available-page": update_card("available", "page"),
    "update-card-available-system": update_card("available", "system"),
    "update-card-downloading": update_card("downloading"),
    "update-card-ready": update_card("ready"),
    "update-card-up-to-date": update_card("up-to-date"),
    "update-card-check-failed": update_card("check-failed"),
    "update-card-download-failed": update_card("download-failed"),
    "settings-updates": settings_with_updates,
    "reprocess": reprocess,
    "audio-export": audio_export,
    "video-export": video_export,
    "task-progress-failed": task_progress_failed,
    "tap-calibration": tap_calibration,
    "tap-calibration-failed": tap_calibration_failed,
    "tuner": tuner,
    "tuner-failed": tuner_failed,
    "chord-sheet": chord_sheet,
    "lrclib-search": lrclib_search,
    "paste-lyrics": paste_lyrics,
    "karaoke-settings": karaoke_settings,
    "new-work": new_work,
    "open-local-file": open_local_file,
    "edit-work": edit_work,
    "confirm-deletion": confirm_deletion,
    "confirm-recreation": confirm_recreation,
    "error-box": error_box,
    "toast": toast,
    "bar-help": bar_help,
}


def is_scrolled_content(widget: QWidget, top: QWidget) -> bool:
    """Inside the viewport of a list or scroll area: what is outside the view is reached by scrolling."""
    parent = widget.parentWidget()
    while parent is not None and parent is not top:
        if isinstance(parent.parentWidget(), QAbstractScrollArea) and parent is parent.parentWidget().viewport():
            return True
        parent = parent.parentWidget()
    return False


def find_outside(top: QWidget) -> list[str]:
    """The visible widgets that lie (even partly) outside their window."""
    found = []
    bounds = top.rect()
    for widget in top.findChildren(QWidget):
        if (not widget.isVisibleTo(top) or not widget.isVisible() or widget.isWindow()
                or is_scrolled_content(widget, top)):
            continue
        rect = QRect(widget.mapTo(top, widget.rect().topLeft()), widget.size())
        if not bounds.contains(rect):
            name = widget.objectName() or type(widget).__name__
            found.append(f"{name} at {rect.getRect()} outside {bounds.getRect()}")
    return found


def find_misfits(top: QWidget) -> list[str]:
    settle()
    return ([str(cut) for cut in find_cut_texts(top)] + [str(cut) for cut in find_clipped_scroll_contents(top)]
            + find_outside(top))


def open_case(name: str, scene: Scene) -> QWidget:
    return CASES[name](scene)


def close_case(top: QWidget, scene: Scene) -> None:
    for widget in (top, *scene.keep):
        if isinstance(widget, QWidget):
            widget.close()
            widget.deleteLater()
    scene.keep.clear()
    settle()


def audit(names: list[str], languages: tuple[str, ...]) -> dict[str, dict[str, list[str]]]:
    """The misfits of each case in each language, in this process."""
    from zapada.app.i18n import install_language

    results: dict[str, dict[str, list[str]]] = {}
    for language in languages:
        install_language(language)
        for name in names:
            with tempfile.TemporaryDirectory() as folder:
                scene = Scene(Path(folder))
                top = open_case(name, scene)
                results.setdefault(name, {})[language] = find_misfits(top)
                close_case(top, scene)
    install_language("en")
    return results


def main() -> None:
    """`python tests/dialog_fit_cases.py [case ...]`: the audit with the theme of the app at the scale of the
    environment, as JSON on the last line of the output."""
    from zapada.app.ui import theme

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    application = QApplication(sys.argv[:1])
    theme.apply_theme(theme.DARK, application)
    names = sys.argv[1:] or list(CASES)
    print(json.dumps(audit(names, LANGUAGES)), flush=True)


if __name__ == "__main__":
    main()
