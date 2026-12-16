"""Observed costs: the largest real peak of each step is saved in the cache and the queue admits with the larger of the
table and the observed one; the retry for GPU out-of-memory is recognized by code, not by text."""
import json
from pathlib import Path

import pytest

from zapada.errors import EXIT_OUT_OF_MEMORY, GPU_OUT_OF_MEMORY, CodedError, ErrorInfo, run_cli
from zapada.runtime import locations, observed_costs
from zapada.runtime import resource_budget as budget
from zapada.runtime.observed_costs import ObservedPeak, read_observed_peaks, record_observed_peak
from zapada.runtime.resource_budget import AUTOMATIC, Machine, ParallelSetting, RunningStep, has_room

AUTO = ParallelSetting(AUTOMATIC)

OBSERVED_COSTS_ENV = locations.LOCATIONS_BY_KEY[locations.OBSERVED_COSTS].variable


def test_without_a_file_nothing_is_observed(tmp_path: Path):
    assert read_observed_peaks(tmp_path / "nothing.json") == {}


def test_the_highest_peak_is_saved_with_its_duration_and_counts_the_observations(tmp_path: Path):
    path = tmp_path / "observed.json"
    record_observed_peak("separate-others", 3000, 2000, 180.0, path)
    record_observed_peak("separate-others", 4500, 1500, 300.0, path)
    record_observed_peak("separate-others", 3500, 2600, 480.0, path)
    assert read_observed_peaks(path) == {"separate-others": ObservedPeak(4500, 2600, 300.0, 3)}


def test_each_step_carries_its_peak(tmp_path: Path):
    path = tmp_path / "observed.json"
    record_observed_peak("separate-drums", 1300, 1800, 180.0, path)
    record_observed_peak("lyrics", 3900, 4600, 180.0, path)
    assert set(read_observed_peaks(path)) == {"separate-drums", "lyrics"}


def test_an_unreadable_file_is_ignored_and_the_next_record_rewrites_it(tmp_path: Path):
    path = tmp_path / "observed.json"
    path.write_text("{not json", encoding="utf-8")
    assert read_observed_peaks(path) == {}
    record_observed_peak("lyrics", 3900, 4600, 180.0, path)
    assert json.loads(path.read_text(encoding="utf-8"))["steps"]["lyrics"]["vram_mb"] == 3900


def test_the_path_follows_the_environment_variable(monkeypatch, tmp_path: Path):
    monkeypatch.setenv(OBSERVED_COSTS_ENV, str(tmp_path / "other.json"))
    assert observed_costs.observed_costs_path() == tmp_path / "other.json"


def test_the_cost_is_the_larger_of_the_table_and_the_observed():
    table = budget.GPU_STEP_COSTS["separate-drums"]
    observed = {"separate-drums": ObservedPeak(table.vram_mb + 900, table.ram_mb - 100, 300.0, 2)}
    cost = budget.gpu_step_cost("separate-drums", observed)
    assert cost.vram_mb == table.vram_mb + 900 and cost.ram_mb == table.ram_mb
    smaller = {"separate-drums": ObservedPeak(10, 10, 60.0, 1)}
    assert budget.gpu_step_cost("separate-drums", smaller) == table


def test_step_cost_and_has_room_use_the_observed(monkeypatch, tmp_path: Path):
    monkeypatch.setenv(OBSERVED_COSTS_ENV, str(tmp_path / "observed.json"))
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


def test_the_mega_heads_are_chosen_with_the_vram_that_really_remains():
    def fitting(pass_size: int) -> int:
        return budget.vram_needed_mb(budget.MEGA_STAGE, pass_size) + budget.VRAM_MARGIN_MB

    assert budget.pick_mega_pass_size(fitting(27)) == 27
    assert budget.pick_mega_pass_size(fitting(26)) == 18
    assert budget.pick_mega_pass_size(fitting(18)) == 18
    assert budget.pick_mega_pass_size(0) == budget.MEGA_MIN_PASS_SIZE
    assert budget.pick_mega_pass_size(10**6) == budget.MEGA_MAX_PASS_SIZE
    assert budget.pick_mega_pass_size(None) == budget.MEGA_BASE_PASS_SIZE


def test_the_declared_cost_of_the_mega_includes_the_slots_of_the_heads_it_will_use():
    base = budget.step_cost(budget.MEGA_STAGE, True, False)
    wide = budget.step_cost(budget.MEGA_STAGE, True, False, 16)
    assert wide.vram_mb == base.vram_mb + budget.mega_extra_vram_mb(16) == base.vram_mb + 8 * budget.MEGA_HEAD_VRAM_MB
    assert budget.vram_needed_mb(budget.MEGA_STAGE, 16) == wide.vram_mb


def test_the_queue_does_not_give_the_mega_the_vram_a_just_started_step_will_occupy():
    machine = Machine(free_vram_mb=6500, free_ram_mb=32000, physical_cores=12)
    drums = budget.step_cost("separate-drums", True, False)
    young = [RunningStep(drums, True, 1.0)]
    old = [RunningStep(drums, True, budget.RAMP_SECONDS + 1)]
    assert (budget.mega_pass_size_for_queue(machine, young) < budget.mega_pass_size_for_queue(machine, old)
            <= budget.MEGA_MAX_PASS_SIZE)


def test_running_out_of_memory_is_recognized_by_code_and_not_by_text():
    assert ErrorInfo(GPU_OUT_OF_MEMORY).is_gpu_memory
    assert not ErrorInfo("command-failed").is_gpu_memory
    assert not ErrorInfo(detail="CUDA out of memory").is_gpu_memory
    assert CodedError(GPU_OUT_OF_MEMORY, "raw").info.is_gpu_memory


def test_the_torch_memory_exception_becomes_a_coded_error_with_its_text_in_the_detail():
    torch = pytest.importorskip("torch")
    error = torch.OutOfMemoryError("CUDA out of memory. Tried to allocate 566.00 MiB")
    info = ErrorInfo.from_exception(error)
    assert info.is_gpu_memory and "566.00 MiB" in info.detail


def test_a_cli_that_ends_for_lack_of_memory_exits_with_the_retry_code(capsys):
    def out_of_memory() -> int:
        raise CodedError(GPU_OUT_OF_MEMORY, "raw")

    def other_failure() -> int:
        raise CodedError("command-failed", "other")

    assert run_cli(out_of_memory) == EXIT_OUT_OF_MEMORY
    assert run_cli(other_failure) == 1
    assert run_cli(lambda: 0) == 0
    assert "raw" in capsys.readouterr().err
