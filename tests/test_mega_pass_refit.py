"""The Mega re-plans its pass size before each pass from the VRAM free at that moment (a fake reader) and the ceiling
the queue allows then: it splits the heads left evenly into the fewest passes that fit, grows when another program
frees memory or the queue raises its ceiling, shrinks when memory is short, waits when not even one head fits and
repeats with half the heads a pass that still runs out of GPU memory, never growing back past that half. The engine is
loaded from its file; the model is a fake."""
import importlib.util
import io
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile

from zapada.progress import PlannedStep, ProgressReporter
from zapada.runtime import resource_budget as budget

SEPARATE_PATH = Path(__file__).resolve().parent.parent / "engines" / "separation" / "separate.py"
HEADS = [f"head-{number}" for number in range(40)]


class OutOfMemoryError(RuntimeError):
    """Named like PyTorch's, which is how the engine recognizes it."""


@pytest.fixture
def separate(monkeypatch):
    spec = importlib.util.spec_from_file_location("separate_refit_under_test", SEPARATE_PATH)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "SAMPLE_RATE", 8000)
    return module


class FakeMega:
    """Separates silence (so nothing is written) and records each pass's width; `failing_passes` passes run out of
    GPU memory the first time they are tried, and so does every pass wider than `memory_heads` (a card smaller than
    its reading says). `after_pass(count)` runs after each pass that ends well."""

    def __init__(self, pass_size: int, failing_passes: int = 0, memory_heads: int | None = None,
                 after_pass=None) -> None:
        self.pass_size = pass_size
        self.failing_passes = failing_passes
        self.memory_heads = memory_heads
        self.after_pass = after_pass
        self.failures = 0
        self.batches: list[int] = []
        self.resizes: list[int] = []
        self.upcoming: list[list[str]] = []
        self._batch: list[str] = []

    def block_count(self, _frames: int) -> int:
        return 1

    def prune(self, batch: list[str], upcoming: list[str]) -> None:
        assert len(batch) <= self.pass_size
        self._batch = batch
        self.upcoming.append(upcoming)

    def separate(self, mix: np.ndarray, on_block) -> dict[str, np.ndarray]:
        if self.failing_passes or (self.memory_heads is not None and len(self._batch) > self.memory_heads):
            self.failing_passes = max(0, self.failing_passes - 1)
            self.failures += 1
            raise OutOfMemoryError("CUDA out of memory. Tried to allocate 2.00 GiB")
        self.batches.append(len(self._batch))
        on_block(1, 1)
        if self.after_pass is not None:
            self.after_pass(len(self.batches))
        return {head: np.zeros_like(mix) for head in self._batch}

    def release_heads(self) -> None:
        self._batch = []

    def resize_slots(self, pass_size: int) -> None:
        self.resizes.append(pass_size)
        self.pass_size = pass_size


def silent_source(tmp_path: Path) -> dict[str, tuple[Path, list[str]]]:
    audio = tmp_path / "others.flac"
    soundfile.write(str(audio), np.zeros((8000, 2), dtype=np.float32), 8000)
    return {"others": (audio, list(HEADS))}


def free_for(pass_size: int) -> int:
    """The free VRAM in which exactly `pass_size` heads fit (with the margin)."""
    return budget.vram_needed_mb(budget.MEGA_STAGE, pass_size) + budget.VRAM_MARGIN_MB


def run(separate, tmp_path: Path, model: FakeMega, readings: list[int], ceiling: int | None = 8, held_mb: int = 0):
    """Runs every pass with the fake readings; `ceiling` None reads it before each pass as the engine does
    (budget.mega_pass_ceiling)."""
    free = iter(readings)
    last = [readings[-1]]

    def read_free_mb() -> int:
        last[0] = next(free, last[0])
        return last[0]

    def choose(current: int, heads_left: int) -> int:
        allowed = budget.mega_pass_ceiling() if ceiling is None else ceiling
        return separate.fit_next_pass(current, heads_left, allowed, read_free_mb, lambda: held_mb)

    reporter = ProgressReporter(io.StringIO())
    reporter.plan([PlannedStep("separate-others")])
    with reporter.step("separate-others"):
        heads, _ = separate.separate_heads(model, silent_source(tmp_path), model.pass_size, reporter,
                                           tmp_path / "stems", choose)
    return heads


def test_a_pass_size_started_small_grows_when_the_memory_frees(separate, tmp_path, capsys):
    model = FakeMega(1)
    heads = run(separate, tmp_path, model, [free_for(1), free_for(1), free_for(8)])
    assert model.batches == [1, 1, 8, 8, 8, 7, 7]
    assert len(heads) == len(HEADS)
    assert "Mega pass size 1 -> 8 heads" in capsys.readouterr().err


def test_it_never_grows_above_the_ceiling_and_splits_the_heads_evenly_within_it(separate, tmp_path):
    model = FakeMega(4)
    run(separate, tmp_path, model, [free_for(budget.MEGA_MAX_PASS_SIZE)], ceiling=6)
    assert max(model.batches) == 6 and model.resizes[0] == 6
    assert model.batches == [6, 6, 6, 6, 6, 5, 5] and sum(model.batches) == len(HEADS)


def test_with_the_whole_card_free_the_heads_go_in_one_pass(separate, tmp_path):
    model = FakeMega(8)
    run(separate, tmp_path, model, [free_for(len(HEADS))], ceiling=budget.MEGA_MAX_PASS_SIZE)
    assert model.batches == [len(HEADS)]


def test_it_widens_when_the_queue_raises_its_ceiling_between_passes(separate, tmp_path, monkeypatch):
    allowance = tmp_path / "ceiling.txt"
    budget.write_mega_pass_allowance(allowance, 8)
    monkeypatch.setenv(budget.MEGA_PASS_CEILING_FILE_ENV, str(allowance))
    monkeypatch.delenv(budget.MEGA_PASS_SIZE_ENV, raising=False)
    monkeypatch.delenv(budget.MEGA_PASS_LIMIT_ENV, raising=False)

    def raise_after_the_second(count: int) -> None:
        if count == 2:
            budget.write_mega_pass_allowance(allowance, budget.MEGA_MAX_PASS_SIZE)

    model = FakeMega(8, after_pass=raise_after_the_second)
    run(separate, tmp_path, model, [free_for(budget.MEGA_MAX_PASS_SIZE)], ceiling=None)
    assert model.batches == [8, 8, 24] and model.resizes == [24]


def test_it_shrinks_when_another_program_takes_memory(separate, tmp_path):
    model = FakeMega(8)
    run(separate, tmp_path, model, [free_for(8), free_for(3)])
    assert model.batches[:2] == [8, 3] and model.resizes[0] == 3 and max(model.batches[1:]) == 3


def test_what_the_mega_holds_counts_as_its_own(separate, tmp_path):
    held = free_for(8) - free_for(2)
    model = FakeMega(8)
    run(separate, tmp_path, model, [free_for(2)], held_mb=held)
    assert model.resizes == [] and set(model.batches[:-1]) == {8}


def test_when_not_even_one_head_fits_it_waits_for_the_memory(separate, tmp_path, monkeypatch):
    waits = []
    monkeypatch.setattr(separate, "wait_for_free_vram", waits.append)
    model = FakeMega(1)
    run(separate, tmp_path, model, [100, free_for(8)])
    assert waits == [free_for(1)] and model.batches[:2] == [1, 8]


def test_a_pass_out_of_gpu_memory_is_repeated_with_half_the_heads(separate, tmp_path, capsys):
    model = FakeMega(8, failing_passes=1)
    heads = run(separate, tmp_path, model, [free_for(8), free_for(4)])
    assert model.batches[0] == 4 and len(heads) == len(HEADS)
    assert "ran out of GPU memory" in capsys.readouterr().err


def test_with_a_budget_smaller_than_the_reading_it_halves_until_it_fits_and_never_grows_back(separate, tmp_path,
                                                                                            capsys):
    """The reading says 24 heads fit, but the card only holds 5 (a forced small budget): the even 20 and then 10 run
    out of memory, 5 works and every later pass stays within 5, so the run ends with every head and no endless
    retry."""
    model = FakeMega(8, memory_heads=5)
    heads = run(separate, tmp_path, model, [free_for(budget.MEGA_MAX_PASS_SIZE)], ceiling=24)
    assert len(heads) == len(HEADS) and sum(model.batches) == len(HEADS)
    assert model.batches == [5] * 8 and model.failures == 2
    assert capsys.readouterr().err.count("ran out of GPU memory") == 2


def test_a_single_head_out_of_gpu_memory_is_not_repeated(separate, tmp_path):
    model = FakeMega(1, failing_passes=1)
    with pytest.raises(OutOfMemoryError):
        run(separate, tmp_path, model, [free_for(1)])


def test_without_a_reading_it_keeps_its_size(separate):
    assert separate.fit_next_pass(5, len(HEADS), 8, lambda: None, lambda: 0) == 5
