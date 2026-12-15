"""The Mega re-plans its pass size before each pass from the VRAM free at that moment (a fake reader): it grows when
another program frees memory, shrinks when memory is short, waits when not even one head fits and repeats with half
the heads a pass that still runs out of GPU memory. The engine is loaded from its file; the model is a fake."""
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
    GPU memory the first time they are tried."""

    def __init__(self, pass_size: int, failing_passes: int = 0) -> None:
        self.pass_size = pass_size
        self.failing_passes = failing_passes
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
        if self.failing_passes:
            self.failing_passes -= 1
            raise OutOfMemoryError("CUDA out of memory. Tried to allocate 2.00 GiB")
        self.batches.append(len(self._batch))
        on_block(1, 1)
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


def run(separate, tmp_path: Path, model: FakeMega, readings: list[int], ceiling: int = 8, held_mb: int = 0):
    free = iter(readings)
    last = [readings[-1]]

    def read_free_mb() -> int:
        last[0] = next(free, last[0])
        return last[0]

    def choose(current: int) -> int:
        return separate.fit_next_pass(current, ceiling, read_free_mb, lambda: held_mb)

    reporter = ProgressReporter(io.StringIO())
    reporter.plan([PlannedStep("separate-others")])
    with reporter.step("separate-others"):
        heads, _ = separate.separate_heads(model, silent_source(tmp_path), model.pass_size, reporter,
                                           tmp_path / "stems", choose)
    return heads


def test_a_pass_size_started_small_grows_when_the_memory_frees(separate, tmp_path, capsys):
    model = FakeMega(1)
    heads = run(separate, tmp_path, model, [free_for(1), free_for(1), free_for(8)])
    assert model.batches[:3] == [1, 1, 8] and set(model.batches[2:-1]) == {8}
    assert len(heads) == len(HEADS) and len(model.batches) == 2 + 5
    assert "Mega pass size 1 -> 8 heads" in capsys.readouterr().err


def test_it_never_grows_above_the_ceiling(separate, tmp_path):
    model = FakeMega(4)
    run(separate, tmp_path, model, [free_for(budget.MEGA_MAX_PASS_SIZE)], ceiling=6)
    assert max(model.batches) == 6 and model.resizes == [6]


def test_it_shrinks_when_another_program_takes_memory(separate, tmp_path):
    model = FakeMega(8)
    run(separate, tmp_path, model, [free_for(8), free_for(3)])
    assert model.batches[:2] == [8, 3] and model.resizes == [3]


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


def test_a_single_head_out_of_gpu_memory_is_not_repeated(separate, tmp_path):
    model = FakeMega(1, failing_passes=1)
    with pytest.raises(OutOfMemoryError):
        run(separate, tmp_path, model, [free_for(1)])


def test_without_a_reading_it_keeps_its_size(separate):
    assert separate.fit_next_pass(5, 8, lambda: None, lambda: 0) == 5
