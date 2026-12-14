"""Fixtures of the end-to-end tests that drive the whole window with a work open: the interface in English and a
window with a fake microphone (tests/fake_audio_input.py), so no test opens a real microphone."""
from __future__ import annotations

import pytest
from fake_audio_input import FakeInputBackend
from PySide6.QtCore import QSettings
from PySide6.QtTest import QTest

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.settings import AppSettings
from zapada.app.work import work_view as work_view_module
from zapada.audio.audio_input import AudioInput

SECONDS = 5.0
INPUT_RATE = 48_000
LATENCY_MS = 40.0


@pytest.fixture(autouse=True)
def english(monkeypatch):
    install_language("en")
    monkeypatch.setattr(work_view_module, "find_unreliable_reason", lambda kind, original_midi: None)
    yield
    install_language("en")


@pytest.fixture
def backend() -> FakeInputBackend:
    return FakeInputBackend(sample_rate=INPUT_RATE)


@pytest.fixture
def window(qtbot, tmp_path, backend):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    settings.input_latency_ms = LATENCY_MS
    window = main_window.MainWindow(settings, AudioInput(backend))
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    assert QTest.qWaitForWindowActive(window)
    yield window
    for job in list(window.queue.jobs):
        window.queue.cancel(job)
    qtbot.waitUntil(lambda: not window.queue.running_jobs(), timeout=20000)
    window.work_view.shutdown()
    window.audio_input.close()
