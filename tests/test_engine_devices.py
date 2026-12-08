"""Qué dispositivo y qué argumentos reciben los motores en cada backend (cuda, rocm, xpu, mps y cpu), con un torch simulado."""
import importlib.util
import sys
import types
from pathlib import Path

import pytest
from fake_torch import FakeTorch

from zapada.errors import CodedError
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
def test_la_letra_transcribe_en_gpu_solo_en_nvidia_y_alinea_en_la_gpu_que_haya(monkeypatch, lyrics_module, backend, expected):
    monkeypatch.delenv(device.DEVICE_ENV, raising=False)
    assert lyrics_module.plan_devices(FakeTorch(backend)) == expected


def test_la_letra_con_solo_cpu_transcribe_y_alinea_en_cpu_aunque_haya_gpu(monkeypatch, lyrics_module):
    monkeypatch.setenv(device.DEVICE_ENV, "cpu")
    assert lyrics_module.plan_devices(FakeTorch("cuda")) == ("cpu", "cpu", "int8")


def test_la_letra_pedida_en_xpu_sin_xpu_cae_a_cpu(monkeypatch, lyrics_module):
    monkeypatch.setenv(device.DEVICE_ENV, "xpu")
    assert lyrics_module.plan_devices(FakeTorch("cuda")) == ("cpu", "cpu", "int8")


@pytest.mark.parametrize("backend, torch_type", [("cuda", "cuda"), ("rocm", "cuda"), ("xpu", "xpu"), ("mps", "mps"), ("cpu", "cpu")])
def test_el_separador_corre_en_el_dispositivo_de_zapada_y_no_en_el_que_eligio_audio_separator(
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


def test_la_separacion_sin_gpu_esconde_nvidia_y_amd_a_torch(monkeypatch, separate_module):
    monkeypatch.setenv(device.DEVICE_ENV, "cpu")
    monkeypatch.setattr(separate_module, "select_device", lambda _torch: "cpu")
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    monkeypatch.delenv("HIP_VISIBLE_DEVICES", raising=False)
    separate_module.prepare_device()
    assert separate_module.os.environ["CUDA_VISIBLE_DEVICES"] == ""
    assert separate_module.os.environ["HIP_VISIBLE_DEVICES"] == ""


@pytest.mark.parametrize("backend", ["cpu", "mps"])
def test_la_separacion_en_cpu_o_apple_no_pide_vram(monkeypatch, separate_module, backend):
    monkeypatch.setattr(separate_module, "gpu_backend", lambda: backend)
    monkeypatch.setattr(separate_module.resource_budget, "read_free_vram_mb", lambda can_import_torch=False: None)
    separate_module.require_gpu_memory(10_000)
    separate_module.wait_for_free_vram(10_000)


@pytest.mark.parametrize("backend", ["cuda", "rocm", "xpu"])
def test_la_separacion_en_gpu_con_poca_vram_falla_con_su_codigo(monkeypatch, separate_module, backend):
    monkeypatch.setattr(separate_module, "gpu_backend", lambda: backend)
    monkeypatch.setattr(separate_module.resource_budget, "read_free_vram_mb", lambda can_import_torch=False: 1000)
    with pytest.raises(CodedError) as error:
        separate_module.require_gpu_memory(4000)
    assert error.value.info.code == "separation-low-memory"


def test_la_separacion_en_una_gpu_que_no_informa_su_memoria_falla_con_su_codigo(monkeypatch, separate_module):
    monkeypatch.setattr(separate_module, "gpu_backend", lambda: "xpu")
    monkeypatch.setattr(separate_module.resource_budget, "read_free_vram_mb", lambda can_import_torch=False: None)
    with pytest.raises(CodedError) as error:
        separate_module.wait_for_free_vram(4000)
    assert error.value.info.code == "separation-no-gpu"


@pytest.mark.parametrize("backend, is_half", [("cuda", True), ("rocm", True), ("xpu", True), ("mps", False), ("cpu", False)])
def test_el_modelo_mega_usa_media_precision_en_gpu_nvidia_amd_e_intel_y_fp32_en_apple_y_cpu(monkeypatch, backend, is_half):
    mega_model = load_engine_module(monkeypatch, "separation/mega_model.py", "mega_model_under_test")
    selected = device.select_device(FakeTorch(backend))
    assert (selected in mega_model.HALF_PRECISION_DEVICES) is is_half
