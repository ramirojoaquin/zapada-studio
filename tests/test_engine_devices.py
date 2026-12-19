"""Which device and arguments the engines receive on each backend (cuda, rocm, xpu, mps and cpu), with a simulated
torch."""
import importlib.util
import io
import sys
import types
from pathlib import Path

import pytest
from fake_torch import FakeTorch

from zapada.errors import CodedError
from zapada.progress import ProgressReporter, parse_line
from zapada.runtime import device

ENGINES = Path(__file__).resolve().parent.parent / "engines"


def load_engine_module(monkeypatch, relative_path: str, name: str):
    path = ENGINES / relative_path
    monkeypatch.syspath_prepend(str(path.parent))
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def lyrics_module(monkeypatch):
    return load_engine_module(monkeypatch, "lyrics/transcribe_lyrics.py", "lyrics_under_test")


@pytest.fixture
def separate_module(monkeypatch):
    module = load_engine_module(monkeypatch, "separation/separate.py", "separate_devices_under_test")
    monkeypatch.delenv(device.DEVICE_ENV, raising=False)
    return module


@pytest.mark.parametrize("backend, expected", [
    ("cuda", ("cuda", "cuda", "int8_float16")),
    ("rocm", ("cuda", "cpu", "int8")),
    ("xpu", ("xpu", "cpu", "int8")),
    ("mps", ("mps", "cpu", "int8")),
    ("cpu", ("cpu", "cpu", "int8")),
])
def test_lyrics_transcribe_on_gpu_only_on_nvidia_and_align_on_whatever_gpu_there_is(
        monkeypatch, lyrics_module, backend, expected):
    monkeypatch.delenv(device.DEVICE_ENV, raising=False)
    assert lyrics_module.plan_devices(FakeTorch(backend)) == expected


def test_lyrics_with_cpu_only_transcribe_and_align_on_cpu_even_if_there_is_a_gpu(monkeypatch, lyrics_module):
    monkeypatch.setenv(device.DEVICE_ENV, "cpu")
    assert lyrics_module.plan_devices(FakeTorch("cuda")) == ("cpu", "cpu", "int8")


def test_lyrics_requested_on_xpu_without_xpu_fall_back_to_cpu(monkeypatch, lyrics_module):
    monkeypatch.setenv(device.DEVICE_ENV, "xpu")
    assert lyrics_module.plan_devices(FakeTorch("cuda")) == ("cpu", "cpu", "int8")


@pytest.mark.parametrize("backend, torch_type",
                         [("cuda", "cuda"), ("rocm", "cuda"), ("xpu", "xpu"), ("mps", "mps"), ("cpu", "cpu")])
def test_the_separator_runs_on_the_zapada_device_and_not_the_one_audio_separator_chose(
        monkeypatch, separate_module, backend, torch_type):
    audio_separator = types.ModuleType("audio_separator")
    separator_package = types.ModuleType("audio_separator.separator")

    class FakeSeparator:
        torch_device = None

        def __init__(self, **kwargs):
            pass

    separator_package.Separator = FakeSeparator
    monkeypatch.setitem(sys.modules, "audio_separator", audio_separator)
    monkeypatch.setitem(sys.modules, "audio_separator.separator", separator_package)
    monkeypatch.setattr(separate_module, "gpu_backend", lambda: backend)
    assert separate_module.build_separator(Path("unused-output")).torch_device.type == torch_type


@pytest.mark.usefixtures("isolated_environment")
def test_separation_without_gpu_hides_nvidia_and_amd_from_torch(monkeypatch, separate_module):
    monkeypatch.setenv(device.DEVICE_ENV, "cpu")
    monkeypatch.setattr(separate_module, "select_device", lambda _torch: "cpu")
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    monkeypatch.delenv("HIP_VISIBLE_DEVICES", raising=False)
    separate_module.prepare_device()
    assert separate_module.os.environ["CUDA_VISIBLE_DEVICES"] == ""
    assert separate_module.os.environ["HIP_VISIBLE_DEVICES"] == ""


@pytest.mark.parametrize("backend", ["cpu", "mps"])
def test_separation_on_cpu_or_apple_does_not_ask_for_vram(monkeypatch, separate_module, backend):
    monkeypatch.setattr(separate_module, "gpu_backend", lambda: backend)
    monkeypatch.setattr(separate_module.resource_budget, "read_free_vram_mb", lambda can_import_torch=False: None)
    separate_module.fit_gpu_memory("separate-stems")
    separate_module.wait_for_free_vram(10_000)


@pytest.mark.parametrize("backend", ["cuda", "rocm", "xpu"])
def test_separation_on_gpu_with_little_vram_fails_with_its_code(monkeypatch, separate_module, backend):
    monkeypatch.setattr(separate_module.resource_budget, "FIT_WAIT_SECONDS", 0.0)
    monkeypatch.setattr(separate_module, "gpu_backend", lambda: backend)
    monkeypatch.setattr(separate_module.resource_budget, "read_free_vram_mb", lambda can_import_torch=False: 1000)
    with pytest.raises(CodedError) as error:
        separate_module.fit_gpu_memory("separate-stems")
    assert error.value.info.code == "separation-low-memory"


def test_separation_on_a_gpu_that_does_not_report_its_memory_fails_with_its_code(monkeypatch, separate_module):
    monkeypatch.setattr(separate_module, "gpu_backend", lambda: "xpu")
    monkeypatch.setattr(separate_module.resource_budget, "read_free_vram_mb", lambda can_import_torch=False: None)
    with pytest.raises(CodedError) as error:
        separate_module.wait_for_free_vram(4000)
    assert error.value.info.code == "separation-no-gpu"


@pytest.mark.parametrize("backend, is_half",
                         [("cuda", True), ("rocm", True), ("xpu", True), ("mps", False), ("cpu", False)])
def test_the_mega_model_uses_half_precision_on_nvidia_amd_and_intel_gpu_and_fp32_on_apple_and_cpu(
        monkeypatch, backend, is_half):
    mega_model = load_engine_module(monkeypatch, "separation/mega_model.py", "mega_model_under_test")
    selected = device.select_device(FakeTorch(backend))
    assert (selected in mega_model.HALF_PRECISION_DEVICES) is is_half


def test_the_separation_announces_the_memory_it_waits_for_and_the_model_it_loads(monkeypatch, separate_module):
    stream = io.StringIO()
    reporter = ProgressReporter(stream)
    monkeypatch.setattr(separate_module.resource_budget, "FIT_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(separate_module.resource_budget, "FIT_POLL_SECONDS", 0.01)
    monkeypatch.setattr(separate_module, "gpu_backend", lambda: "cuda")
    monkeypatch.setattr(separate_module.resource_budget, "read_free_vram_mb", lambda can_import_torch=False: 1000)
    announce = separate_module.announce_memory_wait(reporter, "check-memory")
    with pytest.raises(CodedError):
        separate_module.fit_gpu_memory("separate-stems", announce)
    separate_module.announce_model_load(reporter, "separate-mix", separate_module.MIX_MODEL)
    memory, loading = [parse_line(line) for line in stream.getvalue().splitlines()]
    assert (memory["step"], memory["phase"]) == ("check-memory", "waiting-for-memory")
    assert memory["detail"]["free_mb"] == 1000
    assert memory["detail"]["needed_mb"] > 1000
    assert (loading["step"], loading["phase"], loading["detail"]["model"], loading["detail"]["device"]) == (
        "separate-mix", "loading-model", "model:bs-roformer-sw", "gpu")
    assert loading["detail"]["size_mb"] > 100
