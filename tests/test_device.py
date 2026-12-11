"""Procesador de los motores: preferencia, hilos de CPU y elección entre GPU y CPU."""
import io
import json
import os

import pytest
from fake_torch import FakeTorch
from PySide6.QtCore import QSettings

from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.settings import AppSettings
from zapada.progress import PREFIX, ProgressReporter, ProtocolError, parse_line
from zapada.runtime import device


def test_la_preferencia_invalida_o_ausente_es_auto():
    assert device.read_preference({}) == "auto"
    assert device.read_preference({device.DEVICE_ENV: "cpu"}) == "cpu"
    assert device.read_preference({device.DEVICE_ENV: "tpu"}) == "auto"


@pytest.mark.parametrize("cores, expected", [(1, 1), (2, 1), (4, 3), (6, 5), (8, 7), (12, 8), (64, 8)])
def test_hilos_de_cpu_son_los_nucleos_fisicos_menos_uno_con_tope(cores, expected):
    assert device.cpu_thread_count(cores) == expected


def test_nucleos_fisicos_son_los_de_psutil_sin_pasar_de_los_cpu_disponibles(monkeypatch):
    monkeypatch.setattr(device, "available_cpus", lambda: [0, 1, 2, 3])
    monkeypatch.setattr(device.psutil, "cpu_count", lambda logical: 2)
    assert device.physical_core_count() == 2
    monkeypatch.setattr(device, "available_cpus", lambda: [0])
    assert device.physical_core_count() == 1


def test_sin_dato_de_nucleos_fisicos_se_cuentan_los_cpu_disponibles(monkeypatch):
    monkeypatch.setattr(device, "available_cpus", lambda: [0, 1, 2])
    monkeypatch.setattr(device.psutil, "cpu_count", lambda logical: None)
    assert device.physical_core_count() == 3


def test_sin_afinidad_de_cpu_se_usan_todos_los_logicos(monkeypatch):
    class WithoutAffinity:
        def cpu_affinity(self):
            raise AttributeError("macOS no informa la afinidad")

    monkeypatch.setattr(device.psutil, "Process", WithoutAffinity)
    monkeypatch.setattr(os, "cpu_count", lambda: 4)
    assert device.available_cpus() == [0, 1, 2, 3]


def test_el_controlador_de_nvidia_se_decide_solo_por_nvidia_smi(monkeypatch):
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


def test_bajar_la_prioridad_en_posix_suma_el_nice(monkeypatch):
    process = FakeProcess()
    monkeypatch.setattr(device.sys, "platform", "linux")
    monkeypatch.setattr(device.psutil, "Process", lambda: process)
    device.lower_priority()
    assert process.priorities == [device.CPU_NICENESS]


def test_bajar_la_prioridad_en_windows_usa_la_clase_below_normal(monkeypatch):
    process = FakeProcess()
    monkeypatch.setattr(device.sys, "platform", "win32")
    monkeypatch.setattr(device.psutil, "Process", lambda: process)
    monkeypatch.setattr(device.psutil, "BELOW_NORMAL_PRIORITY_CLASS", 16384, raising=False)
    device.lower_priority()
    assert process.priorities == [16384]


def test_resuelve_a_cpu_si_se_pide_o_no_hay_gpu():
    assert device.resolves_to_cpu("cpu", True)
    assert device.resolves_to_cpu("auto", False)
    assert not device.resolves_to_cpu("auto", True)


def test_select_device_usa_la_gpu_si_hay_y_no_se_pidio_cpu(monkeypatch):
    monkeypatch.delenv(device.DEVICE_ENV, raising=False)
    torch = FakeTorch("cuda")
    assert device.select_device(torch) == "cuda"
    assert torch.threads == 0


def test_select_device_en_cpu_fija_los_hilos_y_baja_la_prioridad(monkeypatch):
    monkeypatch.setenv(device.DEVICE_ENV, "cpu")
    monkeypatch.setattr(device, "physical_core_count", lambda: 6)
    niceness = []
    monkeypatch.setattr(device, "lower_priority", lambda: niceness.append(device.CPU_NICENESS))
    torch = FakeTorch("cuda")
    assert device.select_device(torch) == "cpu"
    assert torch.threads == 5
    assert niceness == [device.CPU_NICENESS]


def test_sin_gpu_la_preferencia_auto_cae_en_cpu(monkeypatch):
    monkeypatch.setenv(device.DEVICE_ENV, "auto")
    monkeypatch.setattr(os, "nice", lambda increment: 0)
    assert device.select_device(FakeTorch("cpu")) == "cpu"


def test_el_reporter_emite_el_procesador_y_rechaza_uno_desconocido():
    stream = io.StringIO()
    reporter = ProgressReporter(stream)
    reporter.device("transcribe", "cpu")
    assert stream.getvalue().startswith(PREFIX)
    assert parse_line(stream.getvalue().strip()) == {"event": "device", "step": "transcribe", "device": "cpu"}
    with pytest.raises(ProtocolError):
        reporter.device("transcribe", "tpu")
    with pytest.raises(ProtocolError):
        parse_line(PREFIX + '{"event": "device", "step": "transcribe", "device": "tpu"}')


def test_la_preferencia_se_guarda_y_un_valor_invalido_vuelve_a_auto(tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    assert settings.transcription_device == "auto"
    settings.transcription_device = "cpu"
    assert settings.transcription_device == "cpu"
    settings.transcription_device = "otro"
    assert settings.transcription_device == "auto"


def test_el_dialogo_guarda_el_procesador(qapp, tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    dialog = SettingsDialog(settings)
    assert dialog.device_combo.currentData() == "auto"
    assert dialog.device_combo.itemText(1) == "CPU only"
    dialog.device_combo.setCurrentIndex(dialog.device_combo.findData("cpu"))
    dialog.save()
    assert settings.transcription_device == "cpu"


@pytest.mark.parametrize("backend, expected_backend, expected_device", [
    ("cuda", "cuda", "cuda"), ("rocm", "rocm", "cuda"), ("xpu", "xpu", "xpu"), ("mps", "mps", "mps"),
    ("cpu", "cpu", "cpu")])
def test_detecta_el_backend_de_cada_torch_y_elige_su_dispositivo(monkeypatch, backend, expected_backend,
                                                                 expected_device):
    monkeypatch.delenv(device.DEVICE_ENV, raising=False)
    monkeypatch.setattr(device, "physical_core_count", lambda: 4)
    monkeypatch.setattr(device, "lower_priority", lambda: None)
    torch = FakeTorch(backend)
    assert device.detect_backend(torch) == expected_backend
    assert device.select_device(torch) == expected_device
    assert (torch.threads == 3) == (backend == "cpu")


@pytest.mark.parametrize("preference, backend, expected", [
    ("auto", "xpu", "xpu"), ("cpu", "xpu", "cpu"), ("xpu", "xpu", "xpu"), ("xpu", "cuda", "cpu"),
    ("cuda", "rocm", "rocm"), ("rocm", "cuda", "cuda"), ("mps", "cpu", "cpu"), ("auto", "cpu", "cpu")])
def test_un_backend_fijado_a_mano_vale_si_torch_lo_ve_y_si_no_cae_en_cpu(preference, backend, expected):
    assert device.resolve_backend(preference, FakeTorch(backend)) == expected


def test_la_variable_de_entorno_acepta_los_backends_y_ignora_lo_demas():
    for value in ("auto", "cpu", "cuda", "rocm", "xpu", "mps"):
        assert device.read_preference({device.DEVICE_ENV: value}) == value
    assert device.read_preference({device.DEVICE_ENV: "directml"}) == "auto"


def test_ajustes_ofrece_auto_y_cpu_y_el_entorno_fija_un_backend_solo_si_ajustes_esta_en_auto():
    assert device.SETTING_CHOICES == ("auto", "cpu")
    assert device.merge_preference("auto", {device.DEVICE_ENV: "xpu"}) == "xpu"
    assert device.merge_preference("cpu", {device.DEVICE_ENV: "xpu"}) == "cpu"
    assert device.merge_preference("auto", {}) == "auto"


@pytest.mark.parametrize("version, expected", [
    ("2.14.1+cu126", "cuda"), ("2.14.1+rocm7.14", "rocm"), ("2.14.1+xpu", "xpu"), ("2.14.1+cpu", "cpu"),
    ("2.14.1", None), (None, None)])
def test_el_backend_de_un_torch_instalado_sale_del_sufijo_de_su_version(version, expected):
    assert device.backend_of_build(version) == expected


def test_la_app_detecta_la_gpu_sin_torch_segun_el_torch_instalado_y_la_maquina(monkeypatch):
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


def test_sin_sufijo_en_linux_la_gpu_de_nvidia_decide(monkeypatch):
    monkeypatch.setattr(device, "is_apple_silicon", lambda: False)
    monkeypatch.setattr(device, "has_nvidia_driver", lambda: False)
    assert device.installed_backend("2.14.1") is None
    assert not device.has_gpu_driver("2.14.1")
    monkeypatch.setattr(device, "has_nvidia_driver", lambda: True)
    assert device.installed_backend("2.14.1") == "cuda"


def tool_output(outputs: dict[str, str | None]):
    return lambda command: outputs.get(command[0])


def test_el_nombre_de_la_gpu_de_cada_marca_sale_de_su_herramienta(monkeypatch):
    nvidia = "NVIDIA GeForce GPU NVIDIA de 8 GB, 595.71\n"
    amd = json.dumps({"card0": {"Card Series": "AMD Radeon RX 7900 XTX"}, "system": {"Driver version": "6.12"}})
    intel = json.dumps({"device_list": [{"device_name": "Intel(R) Arc(TM) A770", "driver_version": "1.3"}]})
    monkeypatch.setattr(device, "run_tool", tool_output({"nvidia-smi": nvidia, "rocm-smi": amd, "xpu-smi": intel,
                                                         "sysctl": "Apple M2\n"}))
    assert device.read_gpu("2.14.1+cu126") == {"backend": "cuda", "name": "NVIDIA GeForce GPU NVIDIA de 8 GB",
                                               "driver": "595.71"}
    assert device.read_gpu("2.14.1+rocm7.14") == {"backend": "rocm", "name": "AMD Radeon RX 7900 XTX", "driver": "6.12"}
    assert device.read_gpu("2.14.1+xpu") == {"backend": "xpu", "name": "Intel(R) Arc(TM) A770", "driver": "1.3"}
    monkeypatch.setattr(device, "is_apple_silicon", lambda: True)
    assert device.read_gpu("2.14.1") == {"backend": "mps", "name": "Apple M2", "driver": ""}
    assert device.read_gpu("2.14.1+cpu") is None


def test_sin_herramienta_de_amd_o_intel_se_informa_el_backend_sin_nombre_si_hay_gpu(monkeypatch):
    monkeypatch.setattr(device, "run_tool", lambda command: None)
    monkeypatch.setattr(device, "has_amd_gpu", lambda: True)
    monkeypatch.setattr(device, "has_intel_gpu", lambda: False)
    monkeypatch.setattr(device.sys, "platform", "linux")
    assert device.read_gpu("2.14.1+rocm7.14") == {"backend": "rocm", "name": "", "driver": ""}
    assert device.read_gpu("2.14.1+xpu") is None


def test_el_pico_y_la_caja_de_memoria_salen_del_modulo_de_torch_de_cada_dispositivo():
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
