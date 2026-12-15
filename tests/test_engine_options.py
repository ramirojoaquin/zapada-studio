"""Separation quality and CPU thread limit: what the engines read from the environment, what Settings stores and what
the queue puts in the environment of an engine process."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QSettings

from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobQueue, LaunchSizes
from zapada.runtime import device, engine_options
from zapada.separation.grouping import grouping_environment


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    monkeypatch.delenv(engine_options.QUALITY_ENV, raising=False)
    monkeypatch.delenv(engine_options.CPU_THREADS_ENV, raising=False)


def make_settings(tmp_path) -> AppSettings:
    return AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))


@pytest.mark.parametrize("quality, model_passes, expected", [
    ("maximum", None, None), ("maximum", 4, 4), ("balanced", None, 2), ("balanced", 4, 2), ("balanced", 1, 1),
    ("fast", None, 1), ("fast", 4, 1), ("fast", 8, 1),
])
def test_the_quality_caps_the_passes_of_a_model(quality, model_passes, expected):
    assert engine_options.limit_passes(model_passes, {engine_options.QUALITY_ENV: quality}) == expected


@pytest.mark.parametrize("value", [None, "", "turbo", "FAST"])
def test_a_missing_or_invalid_quality_is_the_maximum(value):
    environ = {} if value is None else {engine_options.QUALITY_ENV: value}
    assert engine_options.read_quality(environ) == engine_options.MAXIMUM
    assert engine_options.limit_passes(4, environ) == 4


def test_the_default_quality_is_fast_without_a_gpu_and_maximum_with_one():
    assert engine_options.default_quality(is_on_cpu=True) == engine_options.FAST
    assert engine_options.default_quality(is_on_cpu=False) == engine_options.MAXIMUM


@pytest.mark.parametrize("value, expected", [("4", 4), ("1", 1), ("0", None), ("-2", None), ("many", None), ("", None)])
def test_the_thread_limit_is_a_whole_number_from_one(value, expected):
    assert engine_options.read_thread_limit({engine_options.CPU_THREADS_ENV: value}) == expected
    assert engine_options.read_thread_limit({}) is None


def test_the_environment_of_an_engine_carries_the_quality_and_only_a_set_limit():
    assert engine_options.build_environment("fast", None) == {engine_options.QUALITY_ENV: "fast"}
    assert engine_options.build_environment("balanced", 3) == {engine_options.QUALITY_ENV: "balanced",
                                                               engine_options.CPU_THREADS_ENV: "3"}


def test_the_cpu_threads_follow_the_limit_up_to_the_available_cpus(monkeypatch):
    monkeypatch.setattr(device, "available_cpus", lambda: [0, 1, 2, 3])
    monkeypatch.setenv(engine_options.CPU_THREADS_ENV, "2")
    assert device.cpu_thread_count(12) == 2
    monkeypatch.setenv(engine_options.CPU_THREADS_ENV, "16")
    assert device.cpu_thread_count(12) == 4
    assert device.limit_threads(4) == 4
    monkeypatch.setenv(engine_options.CPU_THREADS_ENV, "1")
    assert device.limit_threads(4) == 1
    monkeypatch.delenv(engine_options.CPU_THREADS_ENV)
    assert device.cpu_thread_count(12) == device.MAX_CPU_THREADS
    assert device.limit_threads(4) == 4


class FakeTorch:
    def __init__(self) -> None:
        self.threads = 0
        self.cuda = type("Cuda", (), {"is_available": staticmethod(lambda: True)})
        self.version = type("Version", (), {"hip": None})

    def set_num_threads(self, count: int) -> None:
        self.threads = count


def test_a_limit_also_applies_to_the_cpu_work_of_an_engine_on_the_gpu(monkeypatch):
    monkeypatch.delenv(device.DEVICE_ENV, raising=False)
    torch = FakeTorch()
    assert device.select_device(torch) == "cuda" and torch.threads == 0
    monkeypatch.setattr(device, "available_cpus", lambda: [0, 1, 2, 3])
    monkeypatch.setenv(engine_options.CPU_THREADS_ENV, "2")
    assert device.select_device(torch) == "cuda" and torch.threads == 2


def test_settings_default_to_fast_on_the_processor_and_maximum_with_a_gpu(tmp_path, monkeypatch):
    settings = make_settings(tmp_path)
    monkeypatch.setattr(device, "has_gpu_driver", lambda version=None: False)
    assert settings.separation_quality == "fast"
    monkeypatch.setattr(device, "has_gpu_driver", lambda version=None: True)
    assert settings.separation_quality == "maximum"
    settings.transcription_device = "cpu"
    assert settings.separation_quality == "fast"


def test_a_chosen_quality_wins_over_the_default_and_an_invalid_one_goes_back(tmp_path, monkeypatch):
    monkeypatch.setattr(device, "has_gpu_driver", lambda version=None: False)
    settings = make_settings(tmp_path)
    settings.separation_quality = "maximum"
    assert settings.separation_quality == "maximum"
    settings.separation_quality = "turbo"
    assert settings.separation_quality == "fast"


def test_the_thread_limit_is_stored_and_clamped(tmp_path, monkeypatch):
    monkeypatch.setattr(device, "available_cpus", lambda: [0, 1, 2, 3])
    settings = make_settings(tmp_path)
    assert settings.cpu_thread_limit == 0
    settings.cpu_thread_limit = 3
    assert settings.cpu_thread_limit == 3
    settings.cpu_thread_limit = 99
    assert settings.cpu_thread_limit == 4
    settings.cpu_thread_limit = -1
    assert settings.cpu_thread_limit == 0


def test_the_settings_build_the_engine_environment(tmp_path, monkeypatch):
    monkeypatch.setattr(device, "has_gpu_driver", lambda version=None: True)
    monkeypatch.setattr(device, "available_cpus", lambda: [0, 1, 2, 3])
    settings = make_settings(tmp_path)
    grouping = grouping_environment(settings.grouping)
    assert settings.engine_environment == {engine_options.QUALITY_ENV: "maximum", **grouping}
    settings.separation_quality = "balanced"
    settings.cpu_thread_limit = 2
    assert settings.engine_environment == {engine_options.QUALITY_ENV: "balanced", engine_options.CPU_THREADS_ENV: "2",
                                           **grouping}


class RecordingProcess:
    def __init__(self, parent=None) -> None:
        self.environment = None

    def setObjectName(self, name): ...
    def objectName(self): return "process"
    def setProcessChannelMode(self, mode): ...
    def setProcessEnvironment(self, environment): self.environment = environment
    def start(self, program, arguments): ...

    class Signal:
        def connect(self, slot): ...

    readyReadStandardOutput = finished = errorOccurred = Signal()


def test_the_queue_puts_the_options_in_the_environment_of_the_engine_process(qapp, tmp_path, monkeypatch):
    processes = []

    def create_process(parent):
        processes.append(RecordingProcess())
        return processes[-1]

    queue = JobQueue(engine_environment=lambda: {engine_options.QUALITY_ENV: "fast",
                                                 engine_options.CPU_THREADS_ENV: "3"},
                     create_process=create_process)
    monkeypatch.setattr(queue, "_schedule", lambda: None)
    job = queue.enqueue("Separate", ["separate-stems", str(tmp_path)], tmp_path, "separate-stems")
    queue._start(job, LaunchSizes({}))
    environment = processes[0].environment
    assert environment.value(engine_options.QUALITY_ENV) == "fast"
    assert environment.value(engine_options.CPU_THREADS_ENV) == "3"
    assert environment.value(device.DEVICE_ENV) == "auto"
