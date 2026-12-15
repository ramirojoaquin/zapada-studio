"""The separation quality and the thread limit in Settings, and the notice that the engines run on the processor
(first start window and main window), driven with real clicks and key presses; nothing runs an engine."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialogButtonBox, QLabel, QPushButton

from zapada.app import main_window
from zapada.app.dialogs.engine_setup_dialog import EngineSetupDialog
from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobQueue
from zapada.runtime import device, engine_options


@pytest.fixture
def settings(tmp_path, monkeypatch) -> AppSettings:
    monkeypatch.setattr(device, "available_cpus", lambda: list(range(8)))
    return AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))


def set_gpu(monkeypatch, has_gpu: bool) -> None:
    monkeypatch.setattr(device, "has_gpu_driver", lambda version=None: has_gpu)


def press_save(qtbot, dialog: SettingsDialog) -> None:
    save = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save)
    QTest.mouseClick(save, Qt.MouseButton.LeftButton)
    assert dialog.result() == SettingsDialog.DialogCode.Accepted
    dialog.save()


def test_settings_offer_the_quality_per_machine_and_save_what_is_chosen(qtbot, settings, monkeypatch):
    set_gpu(monkeypatch, False)
    dialog = SettingsDialog(settings)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.quality_choice.current() == "fast"
    assert [dialog.quality_choice.button(code).text() for code in ("fast", "balanced", "maximum")] == [
        "Fast", "Balanced", "Maximum"]
    QTest.mouseClick(dialog.quality_choice.button("balanced"), Qt.MouseButton.LeftButton)
    assert dialog.quality_choice.current() == "balanced"
    press_save(qtbot, dialog)
    assert settings.separation_quality == "balanced"


def test_the_thread_limit_is_set_with_the_slider_saved_and_all_means_no_limit(qtbot, settings, monkeypatch):
    set_gpu(monkeypatch, True)
    dialog = SettingsDialog(settings)
    qtbot.addWidget(dialog)
    dialog.show()
    value_label = dialog.threads_row.findChild(QLabel)
    slider = dialog.threads_slider
    assert slider.value() == slider.maximum() and value_label.text() == "All"
    slider.setFocus()
    QTest.keyClick(slider, Qt.Key.Key_Home)
    assert slider.value() == 1
    for _ in range(2):
        QTest.keyClick(slider, Qt.Key.Key_Right)
    assert value_label.text() == "3"
    press_save(qtbot, dialog)
    assert settings.cpu_thread_limit == 3
    assert settings.engine_environment[engine_options.CPU_THREADS_ENV] == "3"
    again = SettingsDialog(settings)
    qtbot.addWidget(again)
    assert again.threads_slider.value() == 3
    again.threads_slider.setFocus()
    QTest.keyClick(again.threads_slider, Qt.Key.Key_End)
    assert again.threads_slider.value() == again.threads_slider.maximum()
    press_save(qtbot, again)
    assert settings.cpu_thread_limit == 0
    assert engine_options.CPU_THREADS_ENV not in settings.engine_environment


CPU_PLAN = {"variant": "cpu", "backend": "cpu", "gpu_name": "", "fallback_reason": "", "download_bytes": 480_000_000,
            "installed_bytes": 900_000_000, "disk_bytes": 1_380_000_000, "free_bytes": 10**11, "has_space": True}


def open_setup(qtbot, settings, plan) -> EngineSetupDialog:
    queue = JobQueue()
    queue._schedule = lambda: None
    dialog = EngineSetupDialog(queue, plan_reader=lambda: dict(plan), state_reader=lambda: None, settings=settings)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.plan is not None, timeout=5000)
    return dialog


def test_the_first_start_window_says_it_is_slow_and_the_button_sets_fast(qtbot, settings, monkeypatch):
    set_gpu(monkeypatch, False)
    settings.separation_quality = "maximum"
    dialog = open_setup(qtbot, settings, CPU_PLAN)
    assert dialog.slow_notice.isVisibleTo(dialog) and "processor" in dialog.slow_notice.text()
    assert settings.is_no_gpu_notice_seen
    assert dialog.fast_button.isVisibleTo(dialog)
    QTest.mouseClick(dialog.fast_button, Qt.MouseButton.LeftButton)
    assert settings.separation_quality == "fast"
    assert not dialog.fast_button.isVisibleTo(dialog)


def test_a_card_that_is_not_used_is_named_once_with_the_slow_notice_and_stays_after_fast(qtbot, settings, monkeypatch):
    set_gpu(monkeypatch, False)
    settings.separation_quality = "maximum"
    plan = dict(CPU_PLAN, gpu_name="Intel(R) UHD Graphics 770", fallback_reason="unsupported-intel")
    dialog = open_setup(qtbot, settings, plan)
    assert "Intel(R) UHD Graphics 770" in dialog.slow_notice.text() and "only Intel Arc" in dialog.slow_notice.text()
    assert dialog.slow_notice.text().count("processor") == 1 and not dialog.notice.isVisibleTo(dialog)
    QTest.mouseClick(dialog.fast_button, Qt.MouseButton.LeftButton)
    assert "Intel(R) UHD Graphics 770" in dialog.slow_notice.text() and "now Fast" in dialog.slow_notice.text()


def test_the_first_start_window_with_a_gpu_says_nothing_about_the_processor(qtbot, settings, monkeypatch):
    set_gpu(monkeypatch, True)
    plan = dict(CPU_PLAN, variant="cuda", backend="cuda", gpu_name="A graphics card")
    dialog = open_setup(qtbot, settings, plan)
    assert not dialog.slow_notice.isVisibleTo(dialog) and not dialog.fast_button.isVisibleTo(dialog)
    assert not settings.is_no_gpu_notice_seen


def test_the_fast_button_is_not_offered_when_fast_is_already_chosen(qtbot, settings, monkeypatch):
    set_gpu(monkeypatch, False)
    dialog = open_setup(qtbot, settings, CPU_PLAN)
    assert settings.separation_quality == "fast"
    assert dialog.slow_notice.isVisibleTo(dialog) and not dialog.fast_button.isVisibleTo(dialog)


def make_window(qtbot, settings, monkeypatch) -> main_window.MainWindow:
    monkeypatch.setattr(main_window.MainWindow, "_restore_jobs_height", lambda self: None)
    window = main_window.MainWindow(settings)
    monkeypatch.setattr(window.queue, "_schedule", lambda: None)
    window.show()
    qtbot.addWidget(window)
    return window


def toast_texts(window) -> list[str]:
    return [label.text() for toast in window.toasts.toasts() for label in toast.findChildren(QLabel)]


def toast_button(window, text: str) -> QPushButton | None:
    buttons = [button for toast in window.toasts.toasts() for button in toast.findChildren(QPushButton)
               if button.text() == text]
    return buttons[0] if buttons else None


def test_the_main_window_tells_once_and_the_button_sets_the_fast_quality(qtbot, settings, monkeypatch):
    set_gpu(monkeypatch, False)
    settings.separation_quality = "maximum"
    window = make_window(qtbot, settings, monkeypatch)
    assert window.show_no_gpu_notice() is not None
    assert any("much slower" in text for text in toast_texts(window))
    button = toast_button(window, "Use Fast separation quality")
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert settings.separation_quality == "fast"
    assert any("now Fast" in text for text in toast_texts(window))
    assert window.show_no_gpu_notice() is None


def test_the_main_window_notice_can_be_dismissed_and_does_not_come_back(qtbot, settings, monkeypatch):
    set_gpu(monkeypatch, False)
    window = make_window(qtbot, settings, monkeypatch)
    toast = window.show_no_gpu_notice()
    assert toast is not None and toast_button(window, "Use Fast separation quality") is None
    toast.dismiss()
    qtbot.waitUntil(lambda: not window.toasts.toasts(), timeout=5000)
    assert window.show_no_gpu_notice() is None


def test_no_notice_with_a_gpu_or_when_the_first_start_window_is_open(qtbot, settings, monkeypatch):
    set_gpu(monkeypatch, True)
    window = make_window(qtbot, settings, monkeypatch)
    assert window.show_no_gpu_notice() is None
    set_gpu(monkeypatch, False)
    dialog = EngineSetupDialog(window.queue, window, plan_reader=lambda: dict(CPU_PLAN), state_reader=lambda: None,
                               settings=settings)
    qtbot.addWidget(dialog)
    assert window.show_no_gpu_notice() is None
    assert not settings.is_no_gpu_notice_seen


@pytest.mark.parametrize("total_mb, expected", [(6144, "fast"), (8192, "maximum"), (12288, "maximum")])
def test_the_first_start_picks_the_quality_from_the_total_vram_unless_the_person_chose(
        qtbot, settings, monkeypatch, total_mb, expected):
    set_gpu(monkeypatch, True)
    monkeypatch.setattr("zapada.app.settings.resource_budget.read_vram_mb",
                        lambda *arguments: (total_mb - 1000, total_mb))
    assert settings.separation_quality == expected
    dialog = SettingsDialog(settings)
    qtbot.addWidget(dialog)
    assert dialog.quality_choice.current() == expected
    settings.separation_quality = "balanced"
    assert settings.separation_quality == "balanced"
