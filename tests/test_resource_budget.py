"""Presupuesto de recursos: qué entra a la vez según la VRAM, la RAM y los núcleos libres (simulados)."""
import json
import sys
from collections.abc import Callable

import pytest
from fake_torch import FakeTorch

from zapada.runtime import resource_budget as budget
from zapada.runtime.resource_budget import (
    AUTOMATIC,
    MANUAL,
    Machine,
    ParallelSetting,
    RunningStep,
    has_room,
    read_available_ram_mb,
)

AUTO = ParallelSetting(AUTOMATIC)


def machine(**changes) -> Callable[[], Machine]:
    values = {"free_vram_mb": 16000, "free_ram_mb": 32000, "physical_cores": 12, **changes}
    return lambda: Machine(**values)


def gpu_step(name: str, age: float = 100.0) -> RunningStep:
    return RunningStep(budget.step_cost(name, True, False), True, age)


def test_el_primer_paso_de_su_recurso_siempre_arranca_aunque_no_haya_memoria():
    cost = budget.step_cost("separate-vocals", True, False)
    assert has_room(cost, True, [], machine(free_vram_mb=100, free_ram_mb=100), AUTO, False)


def test_dos_pasos_de_ia_entran_si_la_vram_libre_alcanza():
    cost = budget.step_cost("transcribe-audio", True, False)
    assert has_room(cost, True, [gpu_step("separate-stems")], machine(), AUTO, False)


def test_no_entra_si_la_vram_libre_no_alcanza_con_el_margen():
    cost = budget.step_cost("transcribe-audio", True, False)
    free = cost.vram_mb + budget.VRAM_MARGIN_MB - 1
    assert not has_room(cost, True, [gpu_step("separate-stems")], machine(free_vram_mb=free), AUTO, False)
    assert has_room(cost, True, [gpu_step("separate-stems")], machine(free_vram_mb=free + 1), AUTO, False)


def test_un_paso_recien_arrancado_reserva_su_vram_y_uno_viejo_ya_esta_en_la_lectura():
    cost = budget.step_cost("transcribe-audio", True, False)
    free = cost.vram_mb + budget.VRAM_MARGIN_MB + 100
    young = [gpu_step("separate-stems", age=1.0)]
    old = [gpu_step("separate-stems", age=budget.RAMP_SECONDS + 1)]
    assert not has_room(cost, True, young, machine(free_vram_mb=free), AUTO, False)
    assert has_room(cost, True, old, machine(free_vram_mb=free), AUTO, False)


def test_sin_lectura_de_vram_no_se_suma_un_segundo_paso_de_ia():
    cost = budget.step_cost("transcribe-audio", True, False)
    assert not has_room(cost, True, [gpu_step("separate-stems")], machine(free_vram_mb=None), AUTO, False)


def test_la_ram_libre_tambien_limita():
    cost = budget.step_cost("lyrics", True, False)
    free_ram = cost.ram_mb + budget.RAM_MARGIN_MB - 1
    assert not has_room(cost, True, [gpu_step("separate-stems")], machine(free_ram_mb=free_ram), AUTO, False)


def test_los_pasos_de_cpu_se_limitan_por_nucleos_fisicos():
    cost = budget.step_cost("analyze", False, False)
    running = [RunningStep(cost, False, 100.0)] * 2
    assert has_room(cost, False, running, machine(physical_cores=12), AUTO, False)
    assert not has_room(cost, False, running, machine(physical_cores=11), AUTO, False)


def test_un_paso_de_ia_en_cpu_pide_hilos_y_ram_no_vram():
    cost = budget.step_cost("transcribe-audio", True, True)
    assert cost.vram_mb == 0
    assert cost.cores >= 1
    assert cost.ram_mb > 0


def test_manual_usa_cupos_fijos_y_ni_mira_la_maquina():
    setting = ParallelSetting(MANUAL, gpu_jobs=2, cpu_jobs=3)
    cost = budget.step_cost("transcribe-audio", True, False)
    nothing = machine(free_vram_mb=0, free_ram_mb=0)
    assert has_room(cost, True, [gpu_step("separate-stems")], nothing, setting, False)
    assert not has_room(cost, True, [gpu_step("separate-stems")] * 2, nothing, setting, False)
    cpu = budget.step_cost("analyze", False, False)
    assert has_room(cpu, False, [RunningStep(cpu, False, 1.0)] * 2, nothing, setting, False)
    assert not has_room(cpu, False, [RunningStep(cpu, False, 1.0)] * 3, nothing, setting, False)


def test_manual_baja_a_1_de_cpu_con_una_transcripcion_en_cpu():
    setting = ParallelSetting(MANUAL, gpu_jobs=1, cpu_jobs=3)
    cpu = budget.step_cost("analyze", False, False)
    assert not has_room(cpu, False, [RunningStep(cpu, False, 1.0)], machine(), setting, True)


def test_lee_la_ram_disponible_de_psutil(monkeypatch):
    class Memory:
        available = 2048 << 20

    monkeypatch.setattr(budget.psutil, "virtual_memory", lambda: Memory())
    assert read_available_ram_mb() == 2048


def test_el_arbol_de_procesos_incluye_los_descendientes(monkeypatch):
    class Child:
        def __init__(self, pid: int) -> None:
            self.pid = pid

    class Parent:
        def __init__(self, pid: int) -> None:
            assert pid == 10

        def children(self, recursive: bool) -> list[Child]:
            assert recursive
            return [Child(11), Child(12)]

    monkeypatch.setattr(budget.psutil, "Process", Parent)
    assert budget.read_process_tree(10) == {10, 11, 12}


def test_un_proceso_que_ya_no_existe_no_suma_memoria_ni_hijos(monkeypatch):
    def gone(pid: int):
        raise budget.psutil.NoSuchProcess(pid)

    monkeypatch.setattr(budget.psutil, "Process", gone)
    assert budget.read_process_tree(10) == {10}
    assert budget.read_resident_mb(10) == 0


@pytest.mark.parametrize("platform, peak_wset, max_rss, expected", [
    ("win32", 300 << 20, None, 300),
    ("linux", None, 2048, 2),
    ("darwin", None, 5 << 20, 5),
])
def test_el_pico_de_ram_se_lee_segun_la_plataforma(monkeypatch, platform, peak_wset, max_rss, expected):
    class Info:
        pass

    info = Info()
    info.peak_wset = peak_wset

    class Self:
        pid = 1

        def memory_info(self) -> Info:
            return info

    class Usage:
        ru_maxrss = max_rss

    monkeypatch.setattr(budget.sys, "platform", platform)
    monkeypatch.setattr(budget.psutil, "Process", lambda *arguments: Self())
    fake_resource = type("FakeResource", (), {"RUSAGE_SELF": 0, "getrusage": staticmethod(lambda who: Usage())})
    monkeypatch.setitem(sys.modules, "resource", fake_resource)
    assert budget.read_peak_resident_mb() == expected


def test_sin_resource_el_pico_es_la_memoria_residente(monkeypatch):
    class Info:
        rss = 64 << 20

    class Self:
        pid = 1

        def memory_info(self) -> Info:
            return Info()

    monkeypatch.setattr(budget.sys, "platform", "linux")
    monkeypatch.setattr(budget.psutil, "Process", lambda *arguments: Self())
    monkeypatch.setitem(sys.modules, "resource", None)
    assert budget.read_peak_resident_mb() == 64


def test_todo_paso_de_ia_de_la_cola_tiene_costo_medido():
    for stage in ("detect-mode", "separate-stems", "separate-vocals", "separate-drums", "separate-others", "lyrics",
                  "transcribe-audio", "transcribe-piano-stem", "transcribe-tracks", "transcribe-track"):
        assert budget.vram_needed_mb(stage) > 0


def test_las_partes_de_cpu_siguen_a_los_nucleos_y_a_la_ram_libre():
    base = budget.step_cost("transcribe-tracks", True, False).ram_mb
    assert budget.pick_track_parts(budget.Machine(8000, 32000, 24), base) == budget.MAX_TRACK_PARTS
    assert budget.pick_track_parts(budget.Machine(8000, 32000, 12), base) == 3
    assert budget.pick_track_parts(budget.Machine(8000, 32000, 2), base) == 1
    tight = base + budget.RAM_MARGIN_MB + 2 * budget.TRACK_PART_RAM_MB
    assert budget.pick_track_parts(budget.Machine(8000, tight, 24), base) == 2
    assert budget.pick_track_parts(budget.Machine(8000, 100, 24), base) == 1


@pytest.mark.parametrize("backend, expected", [("cuda", (6144, 8192)), ("rocm", (6144, 8192)), ("xpu", (10240, 16384))])
def test_un_proceso_con_torch_lee_la_vram_libre_y_total_de_torch_en_cada_backend(monkeypatch, backend, expected):
    monkeypatch.setitem(sys.modules, "torch", FakeTorch(backend))
    assert budget.read_vram_mb() == expected
    assert budget.read_free_vram_mb() == expected[0]


@pytest.mark.parametrize("backend", ["mps", "cpu"])
def test_con_torch_en_apple_o_en_cpu_no_hay_lectura_de_vram(monkeypatch, backend):
    monkeypatch.setitem(sys.modules, "torch", FakeTorch(backend))
    assert budget.read_vram_mb() is None


def test_la_app_sin_torch_usa_nvidia_smi_en_nvidia_y_rocm_smi_en_amd(monkeypatch):
    monkeypatch.delitem(sys.modules, "torch", raising=False)
    monkeypatch.setattr(budget, "read_nvidia_vram_mb", lambda: (7000, 8192))
    monkeypatch.setattr(budget, "read_amd_vram_mb", lambda: (20000, 24576))
    monkeypatch.setattr(budget.device, "installed_backend", lambda: "cuda")
    assert budget.read_vram_mb() == (7000, 8192)
    monkeypatch.setattr(budget.device, "installed_backend", lambda: "rocm")
    assert budget.read_vram_mb() == (20000, 24576)


def test_la_app_sin_herramienta_de_vram_en_intel_no_tiene_lectura_y_el_presupuesto_es_conservador(monkeypatch):
    monkeypatch.delitem(sys.modules, "torch", raising=False)
    monkeypatch.setattr(budget.device, "installed_backend", lambda: "xpu")
    assert budget.read_vram_mb() is None
    cost = budget.step_cost("transcribe-audio", True, False)
    assert not has_room(cost, True, [gpu_step("separate-stems")], machine(free_vram_mb=None), AUTO, False)
    assert has_room(cost, True, [], machine(free_vram_mb=None), AUTO, False)


def test_un_motor_sin_torch_cargado_lo_importa_si_la_herramienta_no_responde(monkeypatch):
    monkeypatch.setattr(budget.device, "installed_backend", lambda: "xpu")
    monkeypatch.delitem(sys.modules, "torch", raising=False)
    imported = []
    original_import = __import__

    def fake_import(name, *arguments, **keywords):
        if name == "torch":
            imported.append(name)
            return FakeTorch("xpu")
        return original_import(name, *arguments, **keywords)

    monkeypatch.setattr("builtins.__import__", fake_import)
    assert budget.read_vram_mb(can_import_torch=True) == (10240, 16384)
    assert imported == ["torch"]


def test_rocm_smi_informa_bytes_totales_y_usados(monkeypatch):
    report = {"card0": {"VRAM Total Memory (B)": str(24 << 30), "VRAM Total Used Memory (B)": str(4 << 30)}}
    result = type("Result", (), {"stdout": json.dumps(report)})
    monkeypatch.setattr(budget.subprocess, "run", lambda *arguments, **keywords: result)
    assert budget.read_amd_vram_mb() == (20480, 24576)


def test_sin_rocm_smi_la_lectura_de_vram_de_amd_es_none(monkeypatch):
    def missing(*_arguments, **_keywords):
        raise FileNotFoundError("rocm-smi")

    monkeypatch.setattr(budget.subprocess, "run", missing)
    assert budget.read_amd_vram_mb() is None


def test_an_invalid_mega_pass_size_variable_is_ignored_instead_of_failing(monkeypatch):
    monkeypatch.setenv(budget.MEGA_PASS_SIZE_ENV, "ocho")
    assert budget.pick_mega_pass_size(None) == budget.MEGA_BASE_PASS_SIZE
    monkeypatch.setenv(budget.MEGA_PASS_SIZE_ENV, "12")
    assert budget.pick_mega_pass_size(None) == 12


def test_step_cost_and_vram_needed_agree_on_the_mega_extra_and_use_given_observations():
    observed = {budget.MEGA_STAGE: budget.ObservedPeak(20_000, 9_000, 60.0, 3)}
    cost = budget.step_cost(budget.MEGA_STAGE, True, False, 10, observed)
    assert cost.vram_mb == budget.vram_needed_mb(budget.MEGA_STAGE, 10, observed)
    assert cost.vram_mb == 20_000 + 2 * budget.MEGA_SLOT_VRAM_MB
    assert cost.ram_mb == 9_000


def test_the_gpu_lock_is_the_configured_file_or_the_one_in_the_cache(tmp_path):
    configured = tmp_path / "shared.lock"
    assert budget.gpu_lock_file({budget.GPU_LOCK_VARIABLE: str(configured)}) == configured
    cache = tmp_path / "cache"
    assert budget.gpu_lock_file({"ZAPADA_CACHE_DIR": str(cache), "ZAPADA_CONFIG_DIR": str(tmp_path)}) == \
        cache / budget.GPU_LOCK_NAME
