"""Processor of the engines: preference, CPU threads and choice between GPU and CPU."""
import io
import json
import os

import pytest
from fake_torch import FakeTorch
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest

from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.settings import AppSettings
from zapada.progress import PREFIX, ProgressReporter, ProtocolError, parse_line
from zapada.runtime import device


def test_an_invalid_or_missing_preference_is_auto():
    assert device.read_preference({}) == "auto"
    assert device.read_preference({device.DEVICE_ENV: "cpu"}) == "cpu"
    assert device.read_preference({device.DEVICE_ENV: "tpu"}) == "auto"


@pytest.mark.parametrize("cores, expected", [(1, 1), (2, 2), (4, 4), (6, 6), (8, 8), (12, 8), (64, 8)])
def test_cpu_threads_are_all_the_physical_cores_with_a_cap(cores, expected):
    assert device.cpu_thread_count(cores) == expected


def test_physical_cores_come_from_psutil_without_exceeding_the_available_cpus(monkeypatch):
    monkeypatch.setattr(device, "available_cpus", lambda: [0, 1, 2, 3])
    monkeypatch.setattr(device.psutil, "cpu_count", lambda logical: 2)
    assert device.physical_core_count() == 2
    monkeypatch.setattr(device, "available_cpus", lambda: [0])
    assert device.physical_core_count() == 1


def test_without_physical_core_data_the_available_cpus_are_counted(monkeypatch):
    monkeypatch.setattr(device, "available_cpus", lambda: [0, 1, 2])
    monkeypatch.setattr(device.psutil, "cpu_count", lambda logical: None)
    assert device.physical_core_count() == 3


def test_without_cpu_affinity_all_the_logical_ones_are_used(monkeypatch):
    class WithoutAffinity:
        def cpu_affinity(self):
            raise AttributeError("macOS does not report the affinity")

    monkeypatch.setattr(device.psutil, "Process", WithoutAffinity)
    monkeypatch.setattr(os, "cpu_count", lambda: 4)
    assert device.available_cpus() == [0, 1, 2, 3]


def test_the_nvidia_driver_is_decided_only_by_nvidia_smi(monkeypatch):
    monkeypatch.setattr(device.shutil, "which", lambda name: "/usr/bin/nvidia-smi")
    assert device.has_nvidia_driver()
    monkeypatch.setattr(device.shutil, "which", lambda name: None)
    assert not device.has_nvidia_driver()


class FakeProcess:
    def __init__(self) -> None:
        self.priorities: list[int] = []
        self.current = 0

    def nice(self, value: int | None = None) -> int:
        if value is None:
            return self.current
        self.priorities.append(value)
        return value


def test_lowering_the_priority_on_posix_adds_the_nice(monkeypatch):
    process = FakeProcess()
    monkeypatch.setattr(device.sys, "platform", "linux")
    monkeypatch.setattr(device.psutil, "Process", lambda: process)
    device.lower_priority()
    assert process.priorities == [device.CPU_NICENESS]


def test_a_step_lowers_its_priority_only_when_the_queue_asks(monkeypatch):
    lowered = []
    monkeypatch.setattr(device, "lower_priority", lambda: lowered.append(True))
    device.lower_priority_from_environment({})
    device.lower_priority_from_environment({device.LOW_PRIORITY_ENV: "0"})
    assert lowered == []
    device.lower_priority_from_environment({device.LOW_PRIORITY_ENV: "1"})
    assert lowered == [True]


def test_lowering_the_priority_on_windows_uses_the_below_normal_class(monkeypatch):
    process = FakeProcess()
    monkeypatch.setattr(device.sys, "platform", "win32")
    monkeypatch.setattr(device.psutil, "Process", lambda: process)
    monkeypatch.setattr(device.psutil, "BELOW_NORMAL_PRIORITY_CLASS", 16384, raising=False)
    device.lower_priority()
    assert process.priorities == [16384]


def test_resolves_to_cpu_if_requested_or_there_is_no_gpu():
    assert device.resolves_to_cpu("cpu", True)
    assert device.resolves_to_cpu("auto", False)
    assert not device.resolves_to_cpu("auto", True)


def test_select_device_uses_the_gpu_if_there_is_one_and_cpu_was_not_requested(monkeypatch):
    monkeypatch.delenv(device.DEVICE_ENV, raising=False)
    torch = FakeTorch("cuda")
    assert device.select_device(torch) == "cuda"
    assert torch.threads == 0


def test_select_device_on_cpu_sets_the_threads_and_lowers_the_priority(monkeypatch):
    monkeypatch.setenv(device.DEVICE_ENV, "cpu")
    monkeypatch.setattr(device, "physical_core_count", lambda: 6)
    niceness = []
    monkeypatch.setattr(device, "lower_priority", lambda: niceness.append(device.CPU_NICENESS))
    torch = FakeTorch("cuda")
    assert device.select_device(torch) == "cpu"
    assert torch.threads == 6
    assert niceness == [device.CPU_NICENESS]


def test_without_a_gpu_the_auto_preference_falls_back_to_cpu(monkeypatch):
    monkeypatch.setenv(device.DEVICE_ENV, "auto")
    # os.nice exists only on POSIX; where it is missing the CPU fallback does not lower the priority.
    monkeypatch.setattr(os, "nice", lambda increment: 0, raising=False)
    assert device.select_device(FakeTorch("cpu")) == "cpu"


def test_the_reporter_emits_the_processor_and_rejects_an_unknown_one():
    stream = io.StringIO()
    reporter = ProgressReporter(stream)
    reporter.device("transcribe", "cpu")
    assert stream.getvalue().startswith(PREFIX)
    assert parse_line(stream.getvalue().strip()) == {"event": "device", "step": "transcribe", "device": "cpu"}
    with pytest.raises(ProtocolError):
        reporter.device("transcribe", "tpu")
    with pytest.raises(ProtocolError):
        parse_line(PREFIX + '{"event": "device", "step": "transcribe", "device": "tpu"}')


def test_the_preference_is_saved_and_an_invalid_value_goes_back_to_auto(tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    assert settings.transcription_device == "auto"
    settings.transcription_device = "cpu"
    assert settings.transcription_device == "cpu"
    settings.transcription_device = "other"
    assert settings.transcription_device == "auto"


def test_the_dialog_saves_the_processor(qapp, qtbot, tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    dialog = SettingsDialog(settings)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.device_choice.current() == "auto"
    assert dialog.device_choice.button("cpu").text() == "CPU only"
    QTest.mouseClick(dialog.device_choice.button("cpu"), Qt.MouseButton.LeftButton)
    dialog.save()
    assert settings.transcription_device == "cpu"


@pytest.mark.parametrize("backend, expected_backend, expected_device", [
    ("cuda", "cuda", "cuda"), ("rocm", "rocm", "cuda"), ("xpu", "xpu", "xpu"), ("mps", "mps", "mps"),
    ("cpu", "cpu", "cpu")])
def test_detects_the_backend_of_each_torch_and_picks_its_device(monkeypatch, backend, expected_backend,
                                                                 expected_device):
    monkeypatch.delenv(device.DEVICE_ENV, raising=False)
    monkeypatch.setattr(device, "physical_core_count", lambda: 4)
    monkeypatch.setattr(device, "lower_priority", lambda: None)
    torch = FakeTorch(backend)
    assert device.detect_backend(torch) == expected_backend
    assert device.select_device(torch) == expected_device
    assert (torch.threads == 4) == (backend == "cpu")


@pytest.mark.parametrize("preference, backend, expected", [
    ("auto", "xpu", "xpu"), ("cpu", "xpu", "cpu"), ("xpu", "xpu", "xpu"), ("xpu", "cuda", "cpu"),
    ("cuda", "rocm", "rocm"), ("rocm", "cuda", "cuda"), ("mps", "cpu", "cpu"), ("auto", "cpu", "cpu")])
def test_a_backend_set_by_hand_counts_if_torch_sees_it_and_otherwise_falls_back_to_cpu(preference, backend, expected):
    assert device.resolve_backend(preference, FakeTorch(backend)) == expected


def test_the_environment_variable_accepts_the_backends_and_ignores_the_rest():
    for value in ("auto", "cpu", "cuda", "rocm", "xpu", "mps"):
        assert device.read_preference({device.DEVICE_ENV: value}) == value
    assert device.read_preference({device.DEVICE_ENV: "directml"}) == "auto"


def test_settings_offer_auto_and_cpu_and_the_environment_pins_a_backend_only_if_settings_is_auto():
    assert device.SETTING_CHOICES == ("auto", "cpu")
    assert device.merge_preference("auto", {device.DEVICE_ENV: "xpu"}) == "xpu"
    assert device.merge_preference("cpu", {device.DEVICE_ENV: "xpu"}) == "cpu"
    assert device.merge_preference("auto", {}) == "auto"


@pytest.mark.parametrize("version, expected", [
    ("2.14.1+cu126", "cuda"), ("2.14.1+rocm7.14", "rocm"), ("2.14.0+rocm10.2.0", "rocm"), ("2.14.1+xpu", "xpu"),
    ("2.14.1+cpu", "cpu"), ("2.14.1", None), (None, None)])
def test_the_backend_of_an_installed_torch_comes_from_its_version_suffix(version, expected):
    assert device.backend_of_build(version) == expected


def test_the_app_detects_the_gpu_without_torch_from_the_installed_torch_and_the_machine(monkeypatch):
    monkeypatch.setattr(device, "has_nvidia_driver", lambda: True)
    monkeypatch.setattr(device, "has_amd_gpu", lambda: False)
    monkeypatch.setattr(device, "has_intel_gpu", lambda: True)
    assert device.has_gpu_driver("2.14.1+cu126")
    assert not device.has_gpu_driver("2.14.1+rocm7.14")
    assert device.has_gpu_driver("2.14.1+xpu")
    assert not device.has_gpu_driver("2.14.1+cpu")
    monkeypatch.setattr(device, "is_apple_silicon", lambda: True)
    assert device.installed_backend("2.14.1") == "mps"
    assert device.has_gpu_driver("2.14.1")


def test_without_a_suffix_on_linux_the_nvidia_gpu_decides(monkeypatch):
    monkeypatch.setattr(device, "is_apple_silicon", lambda: False)
    monkeypatch.setattr(device, "has_nvidia_driver", lambda: False)
    assert device.installed_backend("2.14.1") is None
    assert not device.has_gpu_driver("2.14.1")
    monkeypatch.setattr(device, "has_nvidia_driver", lambda: True)
    assert device.installed_backend("2.14.1") == "cuda"


def tool_output(outputs: dict[str, str | None]):
    return lambda command: outputs.get(command[0])


def test_the_gpu_name_of_each_brand_comes_from_its_tool(monkeypatch):
    nvidia = "NVIDIA GeForce GPU NVIDIA de 8 GB, 595.71\n"
    amd = json.dumps({"card0": {"Card Series": "AMD Radeon RX 7900 XTX"}, "system": {"Driver version": "6.12"}})
    intel = json.dumps({"device_list": [{"device_name": "Intel(R) Arc(TM) A770", "driver_version": "1.3"}]})
    monkeypatch.setattr(device, "run_tool", tool_output({"nvidia-smi": nvidia, "rocm-smi": amd, "xpu-smi": intel,
                                                         "sysctl": "Apple M2\n"}))
    monkeypatch.setattr(device.sys, "platform", "linux")  # rocm-smi: Windows asks the video controller
    assert device.read_gpu("2.14.1+cu126") == {"backend": "cuda", "name": "NVIDIA GeForce GPU NVIDIA de 8 GB",
                                               "driver": "595.71"}
    assert device.read_gpu("2.14.1+rocm7.14") == {"backend": "rocm", "name": "AMD Radeon RX 7900 XTX", "driver": "6.12"}
    assert device.read_gpu("2.14.1+xpu") == {"backend": "xpu", "name": "Intel(R) Arc(TM) A770", "driver": "1.3"}
    monkeypatch.setattr(device, "is_apple_silicon", lambda: True)
    assert device.read_gpu("2.14.1") == {"backend": "mps", "name": "Apple M2", "driver": ""}
    assert device.read_gpu("2.14.1+cpu") is None


def test_without_an_amd_or_intel_tool_the_backend_is_reported_without_a_name_if_there_is_a_gpu(monkeypatch):
    monkeypatch.setattr(device, "run_tool", lambda command: None)
    monkeypatch.setattr(device, "has_amd_gpu", lambda: True)
    monkeypatch.setattr(device, "has_intel_gpu", lambda: False)
    monkeypatch.setattr(device.sys, "platform", "linux")
    assert device.read_gpu("2.14.1+rocm7.14") == {"backend": "rocm", "name": "", "driver": ""}
    assert device.read_gpu("2.14.1+xpu") is None


def test_on_windows_the_amd_gpu_is_the_video_controller_of_amd(monkeypatch):
    queries = []

    def run_tool(command):
        queries.append(command[-1])
        return json.dumps({"Name": "AMD Radeon RX 9070 XT", "DriverVersion": "32.0.21025.1024"})

    monkeypatch.setattr(device, "run_tool", run_tool)
    monkeypatch.setattr(device.sys, "platform", "win32")
    assert device.has_amd_gpu()
    assert device.has_gpu_driver("2.14.0+rocm10.2.0")
    assert device.read_gpu("2.14.0+rocm10.2.0") == {"backend": "rocm", "name": "AMD Radeon RX 9070 XT",
                                                    "driver": "32.0.21025.1024"}
    assert "'Advanced Micro Devices*'" in queries[0]
    monkeypatch.setattr(device, "run_tool", lambda command: None)
    assert device.read_gpu("2.14.0+rocm10.2.0") == {"backend": "rocm", "name": "", "driver": ""}


def test_the_peak_and_the_memory_box_come_from_the_torch_module_of_each_device():
    torch = FakeTorch("xpu")
    assert device.peak_memory_mb(torch, "xpu") == 3.0
    assert device.peak_memory_mb(torch, "cpu") == 0.0
    assert device.read_torch_memory_mb(torch, "xpu") == (10240, 16384)
    assert device.read_torch_memory_mb(torch, "cpu") is None
    device.empty_cache(torch, "xpu")
    assert torch.xpu.is_cache_emptied
    assert not torch.cuda.is_cache_emptied


def test_the_progress_protocol_names_the_processor_of_a_torch_device():
    from zapada.progress import DEVICES

    assert [device.progress_device(name) for name in ("cuda", "xpu", "mps", "cpu")] == ["gpu", "gpu", "gpu", "cpu"]
    assert {device.progress_device("cuda"), device.progress_device("cpu")} == set(DEVICES)
