"""Every GPU step fits the card it has: sizes for 4, 6, 8 and 12 GB cards (with the free reading each one leaves once
the desktop took its share), the ceiling of the fixed Mega pass, the wait for memory other steps hold and defaults."""
from __future__ import annotations

import pytest

from zapada.runtime import engine_options
from zapada.runtime import resource_budget as budget
from zapada.runtime.resource_budget import ObservedPeak

# Free VRAM (MB) that a card of each size usually has once the desktop and the browser took theirs.
FREE_BY_CARD = {"4 GB": 3400, "6 GB": 5100, "8 GB": 7000, "12 GB": 11000}
GPU_STAGES = ("separate-stems", "separate-vocals", "separate-drums", "separate-others", "lyrics")


@pytest.fixture(autouse=True)
def no_fixed_pass(monkeypatch):
    monkeypatch.delenv(budget.MEGA_PASS_SIZE_ENV, raising=False)
    monkeypatch.delenv(engine_options.MEMORY_PROFILE_ENV, raising=False)
    monkeypatch.delenv(engine_options.QUALITY_ENV, raising=False)


def test_the_mega_that_needed_5430_mb_with_27_heads_runs_in_the_5100_mb_of_a_6_gb_card():
    assert budget.vram_needed_mb(budget.MEGA_STAGE, 27) == 5430
    fit = budget.fit_gpu_step(budget.MEGA_STAGE, FREE_BY_CARD["6 GB"])
    assert fit.fits and 8 <= fit.pass_size < 27
    assert fit.needed_mb + budget.VRAM_MARGIN_MB <= FREE_BY_CARD["6 GB"]


@pytest.mark.parametrize("card, expected_is_reduced", [("4 GB", True), ("6 GB", False), ("8 GB", False),
                                                       ("12 GB", False)])
def test_the_mega_pass_shrinks_with_the_card_down_to_a_single_head(card, expected_is_reduced):
    fit = budget.fit_gpu_step(budget.MEGA_STAGE, FREE_BY_CARD[card])
    assert fit.fits and budget.MEGA_MIN_PASS_SIZE <= fit.pass_size <= budget.MEGA_MAX_PASS_SIZE
    assert fit.is_reduced == (fit.pass_size < budget.MEGA_BASE_PASS_SIZE)
    assert fit.is_reduced == expected_is_reduced or card == "4 GB"


def test_the_mega_pass_grows_with_the_free_memory_and_never_goes_below_one_head():
    sizes = [budget.fit_gpu_step(budget.MEGA_STAGE, free).pass_size for free in range(0, 12001, 500)]
    assert sizes == sorted(sizes)
    assert sizes[0] == budget.MEGA_MIN_PASS_SIZE and sizes[-1] == budget.MEGA_MAX_PASS_SIZE
    assert not budget.fit_gpu_step(budget.MEGA_STAGE, 0).fits


@pytest.mark.parametrize("card", FREE_BY_CARD)
@pytest.mark.parametrize("stage", GPU_STAGES)
def test_every_step_either_fits_its_lightest_way_or_says_how_much_it_needs(card, stage):
    free = FREE_BY_CARD[card]
    fit = budget.fit_gpu_step(stage, free)
    assert fit.fits == (free >= fit.needed_mb)
    if card in ("8 GB", "12 GB"):
        assert (fit.fits and not fit.is_reduced) or stage == budget.MEGA_STAGE


@pytest.mark.parametrize("stage", ["separate-stems", "separate-vocals", "separate-others", "separate-drums"])
def test_a_6_gb_card_runs_every_separation_step(stage):
    assert budget.fit_gpu_step(stage, FREE_BY_CARD["6 GB"]).fits


def test_a_step_that_has_a_lighter_way_asks_less_than_its_normal_cost_and_the_rest_ask_the_same():
    for stage, reduced in budget.REDUCED_GPU_STEP_VRAM_MB.items():
        assert reduced < budget.vram_needed_mb(stage)
        assert budget.reduced_vram_mb(stage) == reduced
        assert budget.step_cost(stage, True, False, is_reduced=True).vram_mb == reduced
    assert budget.reduced_vram_mb("separate-drums") is None
    assert budget.step_cost("separate-drums", True, False, is_reduced=True) == budget.step_cost(
        "separate-drums", True, False)


def test_a_step_goes_reduced_only_when_it_does_not_fit_the_normal_way_or_it_was_asked_to():
    normal = budget.vram_needed_mb("separate-stems")
    assert not budget.fit_gpu_step("separate-stems", normal).is_reduced
    squeezed = budget.fit_gpu_step("separate-stems", normal - 1)
    assert squeezed.is_reduced and squeezed.fits
    assert budget.fit_gpu_step("separate-stems", normal + 5000, is_reduced_requested=True).is_reduced


def test_a_peak_observed_with_8_heads_does_not_inflate_the_need_of_a_single_head():
    observed = {budget.MEGA_STAGE: ObservedPeak(3000, 3000, 60.0, 2)}
    eight = budget.vram_needed_mb(budget.MEGA_STAGE, 8, observed)
    one = budget.vram_needed_mb(budget.MEGA_STAGE, 1, observed)
    assert one < eight and one >= budget.MEGA_FLOOR_VRAM_MB
    assert budget.fit_gpu_step(budget.MEGA_STAGE, one + budget.VRAM_MARGIN_MB, observed=observed).fits


def test_the_fixed_pass_size_is_a_ceiling_and_the_engine_still_scales_down(monkeypatch):
    monkeypatch.setenv(budget.MEGA_PASS_SIZE_ENV, "27")
    assert budget.pick_mega_pass_size(FREE_BY_CARD["6 GB"]) < 27
    assert budget.pick_mega_pass_size(FREE_BY_CARD["12 GB"]) == 27
    assert budget.pick_mega_pass_size(0) == budget.MEGA_MIN_PASS_SIZE
    assert budget.pick_mega_pass_size(None) == 27
    monkeypatch.setenv(budget.MEGA_PASS_SIZE_ENV, "4")
    assert budget.pick_mega_pass_size(FREE_BY_CARD["12 GB"]) == 4


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def test_it_waits_for_the_memory_another_step_of_the_app_holds_and_then_runs_the_normal_way():
    clock = FakeClock()
    readings = iter([1000, 1000, 9000])
    fit, free = budget.wait_for_gpu_fit("separate-stems", lambda: next(readings), sleep=clock.sleep,
                                        now=lambda: clock.now, wait_seconds=60.0)
    assert fit.fits and not fit.is_reduced and free == 9000
    assert clock.sleeps == [budget.FIT_POLL_SECONDS] * 2


def test_it_gives_up_after_the_wait_and_reports_the_lightest_need():
    clock = FakeClock()
    fit, free = budget.wait_for_gpu_fit("separate-stems", lambda: 1000, sleep=clock.sleep, now=lambda: clock.now,
                                        wait_seconds=12.0)
    assert not fit.fits and free == 1000 and fit.needed_mb == budget.reduced_vram_mb("separate-stems")
    assert sum(clock.sleeps) >= 12.0


def test_without_a_gpu_reading_there_is_nothing_to_wait_for():
    fit, free = budget.wait_for_gpu_fit("separate-others", lambda: None, wait_seconds=60.0,
                                        sleep=lambda seconds: pytest.fail("it must not sleep"))
    assert fit.fits and free is None


def test_the_fast_quality_and_the_reduced_profile_ask_for_the_memory_saving_way(monkeypatch):
    assert not engine_options.wants_reduced_memory({})
    assert engine_options.wants_reduced_memory({engine_options.MEMORY_PROFILE_ENV: engine_options.REDUCED})
    monkeypatch.setenv(engine_options.MEMORY_PROFILE_ENV, engine_options.REDUCED)
    assert engine_options.wants_reduced_memory()


@pytest.mark.parametrize("total_mb, expected", [(4096, engine_options.FAST), (6144, engine_options.FAST),
                                                (8192, engine_options.MAXIMUM), (12288, engine_options.MAXIMUM),
                                                (None, engine_options.MAXIMUM)])
def test_the_first_start_picks_fast_quality_below_8_gb_of_total_vram(total_mb, expected):
    assert engine_options.default_quality(False, total_mb) == expected
    assert engine_options.default_quality(True, total_mb) == engine_options.FAST


def test_it_announces_the_wait_once_with_the_free_memory_and_what_the_step_needs():
    clock = FakeClock()
    waits = []
    readings = iter([1000, 1000, 9000])
    budget.wait_for_gpu_fit("separate-stems", lambda: next(readings), sleep=clock.sleep, now=lambda: clock.now,
                            wait_seconds=60.0, on_wait=lambda free, needed: waits.append((free, needed)))
    assert waits == [(1000, budget.reduced_vram_mb("separate-stems"))]
