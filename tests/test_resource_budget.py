"""Resource budget: what enters at the same time according to the VRAM, the RAM and the free cores (simulated)."""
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


def test_the_first_step_of_its_resource_always_starts_even_without_memory():
    cost = budget.step_cost("separate-vocals", True, False)
    assert has_room(cost, True, [], machine(free_vram_mb=100, free_ram_mb=100), AUTO, False)


def test_two_ai_steps_fit_if_the_free_vram_is_enough():
    cost = budget.step_cost("transcribe-piano-stem", True, False)
    assert has_room(cost, True, [gpu_step("separate-stems")], machine(), AUTO, False)


def test_it_does_not_start_if_the_free_vram_does_not_cover_the_margin():
    cost = budget.step_cost("transcribe-piano-stem", True, False)
    free = cost.vram_mb + budget.VRAM_MARGIN_MB - 1
    assert not has_room(cost, True, [gpu_step("separate-stems")], machine(free_vram_mb=free), AUTO, False)
    assert has_room(cost, True, [gpu_step("separate-stems")], machine(free_vram_mb=free + 1), AUTO, False)


def test_a_just_started_step_reserves_its_vram_and_an_old_one_is_already_in_the_reading():
    cost = budget.step_cost("transcribe-piano-stem", True, False)
    free = cost.vram_mb + budget.VRAM_MARGIN_MB + 100
    young = [gpu_step("separate-stems", age=1.0)]
    old = [gpu_step("separate-stems", age=budget.RAMP_SECONDS + 1)]
    assert not has_room(cost, True, young, machine(free_vram_mb=free), AUTO, False)
    assert has_room(cost, True, old, machine(free_vram_mb=free), AUTO, False)


def test_without_a_vram_reading_a_second_ai_step_is_not_added():
    cost = budget.step_cost("transcribe-piano-stem", True, False)
    assert not has_room(cost, True, [gpu_step("separate-stems")], machine(free_vram_mb=None), AUTO, False)


def test_the_free_ram_also_limits():
    cost = budget.step_cost("lyrics", True, False)
    free_ram = cost.ram_mb + budget.RAM_MARGIN_MB - 1
    assert not has_room(cost, True, [gpu_step("separate-stems")], machine(free_ram_mb=free_ram), AUTO, False)


def test_the_cpu_steps_are_limited_by_physical_cores():
    cost = budget.step_cost("analyze", False, False)
    running = [RunningStep(cost, False, 100.0)] * 2
    assert has_room(cost, False, running, machine(physical_cores=12), AUTO, False)
    assert not has_room(cost, False, running, machine(physical_cores=11), AUTO, False)


def test_an_ai_step_on_cpu_asks_for_threads_and_ram_not_vram():
    cost = budget.step_cost("transcribe-piano-stem", True, True)
    assert cost.vram_mb == 0
    assert cost.cores >= 1
    assert cost.ram_mb > 0


def test_manual_uses_fixed_quotas_and_does_not_even_look_at_the_machine():
    setting = ParallelSetting(MANUAL, gpu_jobs=2, cpu_jobs=3)
    cost = budget.step_cost("transcribe-piano-stem", True, False)
    nothing = machine(free_vram_mb=0, free_ram_mb=0)
    assert has_room(cost, True, [gpu_step("separate-stems")], nothing, setting, False)
    assert not has_room(cost, True, [gpu_step("separate-stems")] * 2, nothing, setting, False)
    cpu = budget.step_cost("analyze", False, False)
    assert has_room(cpu, False, [RunningStep(cpu, False, 1.0)] * 2, nothing, setting, False)
    assert not has_room(cpu, False, [RunningStep(cpu, False, 1.0)] * 3, nothing, setting, False)


def test_manual_drops_to_1_cpu_with_a_transcription_on_cpu():
    setting = ParallelSetting(MANUAL, gpu_jobs=1, cpu_jobs=3)
    cpu = budget.step_cost("analyze", False, False)
    assert not has_room(cpu, False, [RunningStep(cpu, False, 1.0)], machine(), setting, True)


def test_reads_the_available_ram_from_psutil(monkeypatch):
    class Memory:
        available = 2048 << 20

    monkeypatch.setattr(budget.psutil, "virtual_memory", lambda: Memory())
    assert read_available_ram_mb() == 2048


def test_the_process_tree_includes_the_descendants(monkeypatch):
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


def test_a_process_that_no_longer_exists_adds_no_memory_or_children(monkeypatch):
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
def test_the_ram_peak_is_read_according_to_the_platform(monkeypatch, platform, peak_wset, max_rss, expected):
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


def test_without_resource_the_peak_is_the_resident_memory(monkeypatch):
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


def test_every_ai_step_in_the_queue_has_a_measured_cost():
    for stage in ("separate-stems", "separate-vocals", "separate-drums", "separate-others", "lyrics",
                  "transcribe-piano-stem", "transcribe-tracks", "transcribe-track"):
        assert budget.vram_needed_mb(stage) > 0


def test_the_cpu_parts_follow_the_cores_and_the_free_ram():
    base = budget.step_cost("transcribe-tracks", True, False).ram_mb
    assert budget.pick_track_parts(budget.Machine(8000, 32000, 24), base) == budget.MAX_TRACK_PARTS
    assert budget.pick_track_parts(budget.Machine(8000, 32000, 12), base) == 3
    assert budget.pick_track_parts(budget.Machine(8000, 32000, 2), base) == 1
    tight = base + budget.RAM_MARGIN_MB + 2 * budget.TRACK_PART_RAM_MB
    assert budget.pick_track_parts(budget.Machine(8000, tight, 24), base) == 2
    assert budget.pick_track_parts(budget.Machine(8000, 100, 24), base) == 1


@pytest.mark.parametrize("backend, expected", [("cuda", (6144, 8192)), ("rocm", (6144, 8192)), ("xpu", (10240, 16384))])
def test_a_process_with_torch_reads_the_free_and_total_vram_from_torch_on_each_backend(monkeypatch, backend, expected):
    monkeypatch.setitem(sys.modules, "torch", FakeTorch(backend))
    assert budget.read_vram_mb() == expected
    assert budget.read_free_vram_mb() == expected[0]


@pytest.mark.parametrize("backend", ["mps", "cpu"])
def test_with_torch_on_apple_or_cpu_there_is_no_vram_reading(monkeypatch, backend):
    monkeypatch.setitem(sys.modules, "torch", FakeTorch(backend))
    assert budget.read_vram_mb() is None


def fail_to_read(message: str):
    def mem_get_info():
        raise RuntimeError(message)
    return mem_get_info


def test_an_engine_on_a_gpu_too_full_for_torch_to_ask_reads_the_vram_from_nvidia_smi(monkeypatch):
    torch = FakeTorch("cuda")
    torch.cuda.mem_get_info = fail_to_read("CUDA error: out of memory")
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setattr(budget.device, "installed_backend", lambda: "cuda")
    monkeypatch.setattr(budget, "read_nvidia_vram_mb", lambda: (300, 8192))
    assert budget.read_free_vram_mb() == 300


def test_any_other_failure_of_torch_reading_the_vram_is_not_hidden(monkeypatch):
    torch = FakeTorch("cuda")
    torch.cuda.mem_get_info = fail_to_read("CUDA error: device-side assert triggered")
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setattr(budget.device, "installed_backend", lambda: "cuda")
    with pytest.raises(RuntimeError, match="device-side assert"):
        budget.read_vram_mb()


def test_the_app_without_torch_uses_nvidia_smi_on_nvidia_and_rocm_smi_on_amd(monkeypatch):
    monkeypatch.delitem(sys.modules, "torch", raising=False)
    monkeypatch.setattr(budget, "read_nvidia_vram_mb", lambda: (7000, 8192))
    monkeypatch.setattr(budget, "read_amd_vram_mb", lambda: (20000, 24576))
    monkeypatch.setattr(budget.device, "installed_backend", lambda: "cuda")
    assert budget.read_vram_mb() == (7000, 8192)
    monkeypatch.setattr(budget.device, "installed_backend", lambda: "rocm")
    assert budget.read_vram_mb() == (20000, 24576)


def test_the_app_without_a_vram_tool_on_intel_has_no_reading_and_the_budget_is_conservative(monkeypatch):
    monkeypatch.delitem(sys.modules, "torch", raising=False)
    monkeypatch.setattr(budget.device, "installed_backend", lambda: "xpu")
    assert budget.read_vram_mb() is None
    cost = budget.step_cost("transcribe-piano-stem", True, False)
    assert not has_room(cost, True, [gpu_step("separate-stems")], machine(free_vram_mb=None), AUTO, False)
    assert has_room(cost, True, [], machine(free_vram_mb=None), AUTO, False)


def test_an_engine_without_torch_loaded_imports_it_if_the_tool_does_not_respond(monkeypatch):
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


def test_rocm_smi_reports_total_and_used_bytes(monkeypatch):
    report = {"card0": {"VRAM Total Memory (B)": str(24 << 30), "VRAM Total Used Memory (B)": str(4 << 30)}}
    result = type("Result", (), {"stdout": json.dumps(report)})
    monkeypatch.setattr(budget.subprocess, "run", lambda *arguments, **keywords: result)
    assert budget.read_amd_vram_mb() == (20480, 24576)


def test_without_rocm_smi_the_amd_vram_reading_is_none(monkeypatch):
    def missing(*_arguments, **_keywords):
        raise FileNotFoundError("rocm-smi")

    monkeypatch.setattr(budget.subprocess, "run", missing)
    assert budget.read_amd_vram_mb() is None


def test_an_invalid_mega_pass_size_variable_is_ignored_instead_of_failing(monkeypatch):
    monkeypatch.setenv(budget.MEGA_PASS_SIZE_ENV, "eight")
    assert budget.pick_mega_pass_size(None) == budget.MEGA_BASE_PASS_SIZE
    monkeypatch.setenv(budget.MEGA_PASS_SIZE_ENV, "12")
    assert budget.pick_mega_pass_size(None) == 12


def test_step_cost_and_vram_needed_agree_on_the_mega_extra_and_use_given_observations():
    observed = {budget.MEGA_STAGE: budget.ObservedPeak(20_000, 9_000, 60.0, 3)}
    cost = budget.step_cost(budget.MEGA_STAGE, True, False, 10, observed)
    assert cost.vram_mb == budget.vram_needed_mb(budget.MEGA_STAGE, 10, observed)
    assert cost.vram_mb == 20_000 + budget.mega_extra_vram_mb(10) == 20_000 + 2 * budget.MEGA_HEAD_VRAM_MB
    assert cost.ram_mb == 9_000


def test_the_gpu_lock_is_the_configured_file_or_the_one_in_the_cache(tmp_path):
    configured = tmp_path / "shared.lock"
    assert budget.gpu_lock_file({budget.GPU_LOCK_VARIABLE: str(configured)}) == configured
    cache = tmp_path / "cache"
    assert budget.gpu_lock_file({"ZAPADA_CACHE_DIR": str(cache), "ZAPADA_CONFIG_DIR": str(tmp_path)}) == \
        cache / budget.GPU_LOCK_NAME


def lyrics_step(age: float, used_vram_mb: int | None, used_ram_mb: int | None = None) -> RunningStep:
    return RunningStep(budget.step_cost("lyrics", True, False), True, age, used_vram_mb, used_ram_mb)


def test_a_running_step_keeps_the_rest_of_its_peak_reserved_for_its_whole_run():
    """The lyrics use little now (between Whisper and the alignment): what is free now is not all for a new step."""
    lyrics = budget.step_cost("lyrics", True, False)
    others = budget.step_cost("separate-others", True, False)
    free = others.vram_mb + budget.VRAM_MARGIN_MB + 100
    reading = Machine(free, 32000, 12)
    assert budget.fits_free_memory(others, [lyrics_step(600.0, lyrics.vram_mb)], reading)
    assert not budget.fits_free_memory(others, [lyrics_step(600.0, 200)], reading)


def test_a_step_without_a_sample_keeps_its_whole_peak_only_while_it_starts():
    others = budget.step_cost("separate-others", True, False)
    reading = Machine(others.vram_mb + budget.VRAM_MARGIN_MB + 100, 32000, 12)
    assert not budget.fits_free_memory(others, [lyrics_step(1.0, None)], reading)
    assert budget.fits_free_memory(others, [lyrics_step(budget.RAMP_SECONDS + 1, None)], reading)


def test_the_ram_reserve_follows_the_same_rule():
    lyrics = budget.step_cost("lyrics", True, False)
    cost = budget.StepCost(0, 1000, 1)
    reading = Machine(None, cost.ram_mb + budget.RAM_MARGIN_MB + 100, 12)
    assert budget.fits_free_memory(cost, [lyrics_step(600.0, lyrics.vram_mb, lyrics.ram_mb)], reading)
    assert not budget.fits_free_memory(cost, [lyrics_step(600.0, lyrics.vram_mb, 10)], reading)


def test_a_step_waiting_for_memory_starts_only_when_its_peak_is_free_even_as_the_first_one():
    cost = budget.step_cost("separate-vocals", True, False)
    short = machine(free_vram_mb=100)
    assert has_room(cost, True, [], short, AUTO, False)
    assert not has_room(cost, True, [], short, AUTO, False, is_waiting_for_memory=True)
    assert not has_room(cost, True, [], short, ParallelSetting(MANUAL, 4, 4), False, is_waiting_for_memory=True)
    assert has_room(cost, True, [], machine(), AUTO, False, is_waiting_for_memory=True)


def test_the_mega_ceiling_is_the_retry_limit_or_the_start_size_or_eight(monkeypatch):
    monkeypatch.delenv(budget.MEGA_PASS_LIMIT_ENV, raising=False)
    monkeypatch.delenv(budget.MEGA_PASS_SIZE_ENV, raising=False)
    monkeypatch.delenv(budget.MEGA_PASS_CEILING_FILE_ENV, raising=False)
    assert budget.mega_pass_ceiling() == budget.MEGA_BASE_PASS_SIZE
    monkeypatch.setenv(budget.MEGA_PASS_SIZE_ENV, "1")
    assert budget.mega_pass_ceiling() == budget.MEGA_BASE_PASS_SIZE
    monkeypatch.setenv(budget.MEGA_PASS_SIZE_ENV, "20")
    assert budget.mega_pass_ceiling() == 20
    monkeypatch.setenv(budget.MEGA_PASS_LIMIT_ENV, "4")
    assert budget.mega_pass_ceiling() == 4
    assert budget.pick_mega_pass_size(None) == 4


def test_the_mega_ceiling_follows_the_file_the_queue_raises_and_the_retry_limit_still_caps_it(monkeypatch,
                                                                                            tmp_path):
    allowance = tmp_path / "ceiling.txt"
    monkeypatch.delenv(budget.MEGA_PASS_LIMIT_ENV, raising=False)
    monkeypatch.setenv(budget.MEGA_PASS_SIZE_ENV, "14")
    monkeypatch.setenv(budget.MEGA_PASS_CEILING_FILE_ENV, str(allowance))
    budget.write_mega_pass_allowance(allowance, 14)
    assert budget.mega_pass_ceiling() == 14
    budget.write_mega_pass_allowance(allowance, 35)
    assert budget.mega_pass_ceiling() == 35 and not allowance.with_suffix(".tmp").exists()
    allowance.write_text("half written", encoding="utf-8")
    assert budget.mega_pass_ceiling() == 14
    allowance.unlink()
    assert budget.mega_pass_ceiling() == 14
    budget.write_mega_pass_allowance(allowance, 35)
    monkeypatch.setenv(budget.MEGA_PASS_LIMIT_ENV, "7")
    assert budget.mega_pass_ceiling() == 7


def fitting(pass_size: int) -> int:
    """The VRAM in which a pass of `pass_size` heads fits with the margin."""
    return budget.vram_needed_mb(budget.MEGA_STAGE, pass_size, {}) + budget.VRAM_MARGIN_MB


def test_the_mega_refit_grows_and_shrinks_with_the_available_vram_up_to_the_ceiling():
    assert budget.refit_mega_pass_size(fitting(3), 8, {}, heads=40) == 3
    assert budget.refit_mega_pass_size(fitting(8), 8, {}, heads=40) == 8
    assert budget.refit_mega_pass_size(fitting(budget.MEGA_MAX_PASS_SIZE), 8, {}, heads=40) == 8
    assert budget.refit_mega_pass_size(100, 8, {}, heads=40) == budget.MEGA_MIN_PASS_SIZE
    assert budget.refit_mega_pass_size(fitting(30), 53, {}, heads=26) == 26


# The measured peak of a Mega pass on an RTX 3070 (per process, nvidia-smi): the shape stays at or above every one.
MEASURED_PASS_PEAKS_MB = {1: 1354, 2: 1378, 4: 1466, 6: 1572, 7: 1694, 8: 1878, 9: 2062, 11: 2408, 14: 2956,
                          18: 3670, 27: 5278}


def test_the_mega_vram_shape_covers_every_measured_pass_and_stays_close():
    for pass_size, measured in MEASURED_PASS_PEAKS_MB.items():
        assert 0 <= budget.mega_pass_vram_mb(pass_size) - measured <= 120, pass_size
    assert budget.GPU_STEP_COSTS[budget.MEGA_STAGE].vram_mb == budget.mega_pass_vram_mb(budget.MEGA_BASE_PASS_SIZE)
    shape = [budget.mega_pass_vram_mb(pass_size) for pass_size in range(1, budget.MEGA_HEAD_COUNT + 1)]
    assert shape == sorted(shape)


def test_an_observation_above_the_shape_raises_every_pass_size_by_the_same_and_one_below_lowers_none():
    above = {budget.MEGA_STAGE: budget.ObservedPeak(budget.mega_pass_vram_mb(8) + 300, 4000, 200.0, 2)}
    below = {budget.MEGA_STAGE: budget.ObservedPeak(budget.mega_pass_vram_mb(8) - 300, 4000, 200.0, 2)}
    for pass_size in (1, 8, 27, 53):
        assert budget.vram_needed_mb(budget.MEGA_STAGE, pass_size, above) == budget.mega_pass_vram_mb(pass_size) + 300
        assert budget.vram_needed_mb(budget.MEGA_STAGE, pass_size, below) == budget.mega_pass_vram_mb(pass_size)


# Free VRAM (MB) of each card size once the desktop and a browser took theirs, and the pass the 53 heads take there.
PLAN_BY_CARD = {"4 GB": (3400, 14), "6 GB": (5100, 18), "8 GB": (7000, 27), "12 GB": (11000, 53),
                "16 GB": (15000, 53), "24 GB": (23000, 53)}


@pytest.mark.parametrize("card", PLAN_BY_CARD)
def test_the_mega_takes_the_even_split_into_the_fewest_passes_that_fit_each_card(card):
    free, expected = PLAN_BY_CARD[card]
    pass_size = budget.fit_mega_pass_size(free, {})
    passes = -(-budget.MEGA_HEAD_COUNT // pass_size)
    assert pass_size == expected == -(-budget.MEGA_HEAD_COUNT // passes)
    assert fitting(pass_size) <= free
    if passes > 1:
        one_pass_less = -(-budget.MEGA_HEAD_COUNT // (passes - 1))
        assert fitting(one_pass_less) > free


def test_the_even_split_uses_the_same_passes_with_less_memory_than_the_widest_pass():
    assert budget.even_mega_pass_size(53, 25) == 18
    assert budget.even_mega_pass_size(53, 27) == 27
    assert budget.even_mega_pass_size(53, 8) == 8
    assert budget.even_mega_pass_size(53, 100) == 53
    assert budget.even_mega_pass_size(26, 27) == 26
    assert budget.fit_mega_pass_size(fitting(25), {}) == 18


def test_the_widest_pass_a_running_mega_may_take_counts_its_own_use_and_the_others_reserve():
    machine = Machine(free_vram_mb=3000, free_ram_mb=32000, physical_cores=12)
    vocals = RunningStep(budget.step_cost("separate-vocals", True, False, observed={}), True, 1.0)
    alone = budget.running_mega_allowance(machine, [], 4000, {})
    assert alone == budget.widest_mega_pass_size(7000, {}) == 34
    assert budget.running_mega_allowance(machine, [vocals], 4000, {}) < alone
    assert budget.running_mega_allowance(Machine(None, 32000, 12), [], 4000, {}) is None


def test_a_long_song_caps_the_pass_by_the_ram_its_heads_hold():
    eight_minutes = 8 * 60 * 44100
    assert budget.mega_ram_pass_limit(64000, eight_minutes) == budget.MEGA_HEAD_COUNT
    narrow = budget.mega_ram_pass_limit(12000, eight_minutes)
    assert budget.MEGA_MIN_PASS_SIZE < narrow < 27
    assert budget.mega_ram_pass_limit(2000, eight_minutes) == budget.MEGA_MIN_PASS_SIZE
    assert budget.mega_ram_pass_limit(12000, 30 * 44100) == budget.MEGA_HEAD_COUNT
