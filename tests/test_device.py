"""Procesador de los motores: preferencia, hilos de CPU y elección entre GPU y CPU."""
import io
import os

import pytest
from PySide6.QtCore import QSettings

from zapada.app.settings import AppSettings, SettingsDialog
from zapada.progress import PREFIX, ProgressReporter, ProtocolError, parse_line
from zapada.runtime import device


class FakeCuda:
    def __init__(self, is_available: bool) -> None:
        self._is_available = is_available

    def is_available(self) -> bool:
        return self._is_available


class FakeTorch:
    def __init__(self, is_cuda: bool) -> None:
        self.cuda = FakeCuda(is_cuda)
        self.threads = 0

    def set_num_threads(self, count: int) -> None:
        self.threads = count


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
    torch = FakeTorch(is_cuda=True)
    assert device.select_device(torch) == "cuda"
    assert torch.threads == 0


def test_select_device_en_cpu_fija_los_hilos_y_baja_la_prioridad(monkeypatch):
    monkeypatch.setenv(device.DEVICE_ENV, "cpu")
    monkeypatch.setattr(device, "physical_core_count", lambda: 6)
    niceness = []
    monkeypatch.setattr(device, "lower_priority", lambda: niceness.append(device.CPU_NICENESS))
    torch = FakeTorch(is_cuda=True)
    assert device.select_device(torch) == "cpu"
    assert torch.threads == 5
    assert niceness == [device.CPU_NICENESS]


def test_sin_gpu_la_preferencia_auto_cae_en_cpu(monkeypatch):
    monkeypatch.setenv(device.DEVICE_ENV, "auto")
    monkeypatch.setattr(os, "nice", lambda increment: 0)
    assert device.select_device(FakeTorch(is_cuda=False)) == "cpu"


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
