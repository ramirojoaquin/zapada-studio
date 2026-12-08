"""Costos observados: el mayor pico real de cada paso se guarda en la caché y la cola admite con el mayor entre la
tabla y lo observado; el reintento por falta de memoria de la GPU se reconoce por código, no por texto."""
import json
from pathlib import Path

import pytest

from zapada.errors import EXIT_GPU_MEMORY, GPU_OUT_OF_MEMORY, CodedError, ErrorInfo, run_cli
from zapada.runtime import observed_costs
from zapada.runtime import resource_budget as budget
from zapada.runtime.observed_costs import ObservedPeak, read_observed_peaks, record_observed_peak
from zapada.runtime.resource_budget import AUTOMATIC, Machine, ParallelSetting, RunningStep, has_room

AUTO = ParallelSetting(AUTOMATIC)


def test_sin_archivo_no_hay_nada_observado(tmp_path: Path):
    assert read_observed_peaks(tmp_path / "nada.json") == {}


def test_se_guarda_el_mayor_pico_con_su_duracion_y_cuenta_las_observaciones(tmp_path: Path):
    path = tmp_path / "observed.json"
    record_observed_peak("separate-others", 3000, 2000, 180.0, path)
    record_observed_peak("separate-others", 4500, 1500, 300.0, path)
    record_observed_peak("separate-others", 3500, 2600, 480.0, path)
    assert read_observed_peaks(path) == {"separate-others": ObservedPeak(4500, 2600, 300.0, 3)}


def test_cada_paso_lleva_su_pico(tmp_path: Path):
    path = tmp_path / "observed.json"
    record_observed_peak("separate-drums", 1300, 1800, 180.0, path)
    record_observed_peak("lyrics", 3900, 4600, 180.0, path)
    assert set(read_observed_peaks(path)) == {"separate-drums", "lyrics"}


def test_un_archivo_ilegible_se_ignora_y_el_siguiente_registro_lo_reescribe(tmp_path: Path):
    path = tmp_path / "observed.json"
    path.write_text("{no es json", encoding="utf-8")
    assert read_observed_peaks(path) == {}
    record_observed_peak("lyrics", 3900, 4600, 180.0, path)
    assert json.loads(path.read_text(encoding="utf-8"))["steps"]["lyrics"]["vram_mb"] == 3900


def test_la_ruta_sigue_a_la_variable_de_entorno(monkeypatch, tmp_path: Path):
    monkeypatch.setenv(observed_costs.OBSERVED_COSTS_ENV, str(tmp_path / "otra.json"))
    assert observed_costs.observed_costs_path() == tmp_path / "otra.json"


def test_el_costo_es_el_mayor_entre_la_tabla_y_lo_observado():
    table = budget.GPU_STEP_COSTS["separate-drums"]
    observed = {"separate-drums": ObservedPeak(table.vram_mb + 900, table.ram_mb - 100, 300.0, 2)}
    cost = budget.gpu_step_cost("separate-drums", observed)
    assert cost.vram_mb == table.vram_mb + 900 and cost.ram_mb == table.ram_mb
    smaller = {"separate-drums": ObservedPeak(10, 10, 60.0, 1)}
    assert budget.gpu_step_cost("separate-drums", smaller) == table


def test_step_cost_y_has_room_usan_lo_observado(monkeypatch, tmp_path: Path):
    monkeypatch.setenv(observed_costs.OBSERVED_COSTS_ENV, str(tmp_path / "observed.json"))
    before = budget.step_cost("separate-drums", True, False)
    free = before.vram_mb + budget.VRAM_MARGIN_MB + 50

    def machine() -> Machine:
        return Machine(free_vram_mb=free, free_ram_mb=32000, physical_cores=12)

    running = [RunningStep(budget.step_cost("separate-stems", True, False), True, 100.0)]
    assert has_room(before, True, running, machine, AUTO, False)
    record_observed_peak("separate-drums", before.vram_mb + 1000, before.ram_mb, 300.0)
    after = budget.step_cost("separate-drums", True, False)
    assert after.vram_mb == before.vram_mb + 1000
    assert not has_room(after, True, running, machine, AUTO, False)


def test_las_cabezas_del_mega_se_eligen_con_la_vram_que_de_verdad_queda():
    base_need = budget.vram_needed_mb(budget.MEGA_STAGE)
    spare = budget.VRAM_MARGIN_MB + 4 * budget.MEGA_SLOT_VRAM_MB
    assert budget.pick_mega_pass_size(base_need + spare) == budget.MEGA_BASE_PASS_SIZE + 4
    assert budget.pick_mega_pass_size(0) == budget.MEGA_BASE_PASS_SIZE
    assert budget.pick_mega_pass_size(10**6) == budget.MEGA_MAX_PASS_SIZE
    assert budget.pick_mega_pass_size(None) == budget.MEGA_BASE_PASS_SIZE


def test_el_costo_declarado_del_mega_incluye_las_ranuras_de_las_cabezas_que_va_a_usar():
    base = budget.step_cost(budget.MEGA_STAGE, True, False)
    wide = budget.step_cost(budget.MEGA_STAGE, True, False, 16)
    assert wide.vram_mb == base.vram_mb + 8 * budget.MEGA_SLOT_VRAM_MB
    assert budget.vram_needed_mb(budget.MEGA_STAGE, 16) == wide.vram_mb


def test_la_cola_no_reparte_al_mega_la_vram_que_un_paso_recien_arrancado_va_a_ocupar():
    machine = Machine(free_vram_mb=6500, free_ram_mb=32000, physical_cores=12)
    drums = budget.step_cost("separate-drums", True, False)
    young = [RunningStep(drums, True, 1.0)]
    old = [RunningStep(drums, True, budget.RAMP_SECONDS + 1)]
    assert (budget.mega_pass_size_for_queue(machine, young) < budget.mega_pass_size_for_queue(machine, old)
            <= budget.MEGA_MAX_PASS_SIZE)


def test_la_falta_de_memoria_se_reconoce_por_codigo_y_no_por_texto():
    assert ErrorInfo(GPU_OUT_OF_MEMORY).is_gpu_memory
    assert not ErrorInfo("command-failed").is_gpu_memory
    assert not ErrorInfo(detail="CUDA out of memory").is_gpu_memory
    assert CodedError(GPU_OUT_OF_MEMORY, "crudo").info.is_gpu_memory


def test_la_excepcion_de_memoria_de_torch_pasa_a_error_con_codigo_y_su_texto_en_el_detalle():
    torch = pytest.importorskip("torch")
    error = torch.OutOfMemoryError("CUDA out of memory. Tried to allocate 566.00 MiB")
    info = ErrorInfo.from_exception(error)
    assert info.is_gpu_memory and "566.00 MiB" in info.detail


def test_un_cli_que_termina_por_falta_de_memoria_sale_con_el_codigo_de_reintento(capsys):
    def out_of_memory() -> int:
        raise CodedError(GPU_OUT_OF_MEMORY, "crudo")

    def other_failure() -> int:
        raise CodedError("command-failed", "otro")

    assert run_cli(out_of_memory) == EXIT_GPU_MEMORY
    assert run_cli(other_failure) == 1
    assert run_cli(lambda: 0) == 0
    assert "crudo" in capsys.readouterr().err
