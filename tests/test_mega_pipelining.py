"""The Mega keeps the GPU busy between passes: the heads of a pass are written while the next pass runs, and the masks
of the next pass are read from the checkpoint while the current one runs."""
import importlib.util
import io
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest
import soundfile
import torch

from zapada.progress import PlannedStep, ProgressReporter
from zapada.separation import curation

ENGINE_DIR = Path(__file__).resolve().parent.parent / "engines" / "separation"
sys.path.insert(0, str(ENGINE_DIR))

import mega_model

SEPARATE_PATH = ENGINE_DIR / "separate.py"
HEADS = [f"head-{number}" for number in range(6)]
WAIT_SECONDS = 5


@pytest.fixture
def separate(monkeypatch):
    spec = importlib.util.spec_from_file_location("separate_pipelining_under_test", SEPARATE_PATH)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "SAMPLE_RATE", 8000)
    return module


class FakeMega:
    """Separates a loud copy of the mix per head and records the passes and the announced next heads."""

    def __init__(self, pass_size: int) -> None:
        self.pass_size = pass_size
        self.passes_started = 0
        self.second_pass_started = threading.Event()
        self.upcoming: list[list[str]] = []
        self._batch: list[str] = []

    def block_count(self, _frames: int) -> int:
        return 1

    def prune(self, batch: list[str], upcoming: list[str]) -> None:
        self._batch = batch
        self.upcoming.append(upcoming)

    def separate(self, mix: np.ndarray, on_block) -> dict[str, np.ndarray]:
        self.passes_started += 1
        if self.passes_started == 2:
            self.second_pass_started.set()
        on_block(1, 1)
        return {head: mix.copy() for head in self._batch}

    def release_heads(self) -> None:
        self._batch = []


def loud_source(tmp_path: Path) -> dict[str, tuple[Path, list[str]]]:
    audio = tmp_path / "others.flac"
    noise = np.random.default_rng(0).uniform(-0.5, 0.5, (8000, 2)).astype(np.float32)
    soundfile.write(str(audio), noise, 8000)
    return {"others": (audio, list(HEADS))}


def run(separate, tmp_path: Path, model: FakeMega):
    reporter = ProgressReporter(io.StringIO())
    reporter.plan([PlannedStep("separate-others")])
    with reporter.step("separate-others"):
        return separate.separate_heads(model, loud_source(tmp_path), model.pass_size, reporter, tmp_path / "stems")


def test_the_heads_of_a_pass_are_written_while_the_next_pass_runs(separate, tmp_path, monkeypatch):
    model = FakeMega(3)
    overlapped = []
    write = separate.collect_head

    def collect_after_next_pass_starts(stem, head, signal, input_db, stems_dir):
        if head in HEADS[:3]:
            overlapped.append(model.second_pass_started.wait(WAIT_SECONDS))
        return write(stem, head, signal, input_db, stems_dir)

    monkeypatch.setattr(separate, "collect_head", collect_after_next_pass_starts)
    heads, _ = run(separate, tmp_path, model)
    assert overlapped == [True, True, True]
    assert sorted(head.head for head in heads.values()) == sorted(HEADS)
    assert all((tmp_path / "stems" / "heads" / "others" / f"{head}.flac").is_file() for head in HEADS)


def test_each_pass_announces_the_heads_of_the_next_one(separate, tmp_path):
    model = FakeMega(4)
    run(separate, tmp_path, model)
    assert model.upcoming == [HEADS[4:], []]


def test_a_head_that_fails_to_be_written_fails_the_step(separate, tmp_path, monkeypatch):
    def fail(*_arguments):
        raise OSError("disk full")

    monkeypatch.setattr(separate, "collect_head", fail)
    with pytest.raises(OSError, match="disk full"):
        run(separate, tmp_path, FakeMega(3))


class SlotHolder(torch.nn.Module):
    def __init__(self, slots) -> None:
        super().__init__()
        self.mask_estimators = torch.nn.ModuleList(slots)
        self.num_stems = len(slots)


def make_checkpoint(tmp_path: Path, heads: int) -> Path:
    state = {}
    for index in range(heads):
        state[f"{mega_model.MASK_PREFIX}{index}.weight"] = torch.full((2, 2), float(index))
        state[f"{mega_model.MASK_PREFIX}{index}.bias"] = torch.full((2,), float(index))
    path = tmp_path / "mega.ckpt"
    torch.save(state, path)
    return path


def test_the_next_pass_masks_come_from_the_read_ahead_without_reading_the_checkpoint_again(tmp_path, monkeypatch):
    model = mega_model.MegaModel.__new__(mega_model.MegaModel)
    model.checkpoint = make_checkpoint(tmp_path, 3)
    model.head_names = ["a", "b", "c"]
    model.slots = [torch.nn.Linear(2, 2), torch.nn.Linear(2, 2)]
    model.model = SlotHolder(model.slots)
    model.reader = ThreadPoolExecutor(max_workers=1)
    model.upcoming = None
    reads = []
    read = mega_model.read_heads_weights

    def counted_read(checkpoint, indexes):
        reads.append(sorted(indexes))
        return read(checkpoint, indexes)

    monkeypatch.setattr(mega_model, "read_heads_weights", counted_read)
    model.prune(["a", "b"], upcoming=["c"])
    assert model.slots[1].weight[0, 0].item() == 1.0
    model.prune(["c"])
    model.close()
    assert reads == [["a", "b"], ["c"]]
    assert model.slots[0].weight[0, 0].item() == 2.0 and model.active_names == ["c"]
    assert model.model.num_stems == 1


def test_a_head_below_the_floor_is_not_written(separate, tmp_path):
    head = separate.collect_head("others", "quiet", np.zeros((2, 800), dtype=np.float32), 0.0, tmp_path)
    assert isinstance(head, curation.Head) and head.band is None
    assert not (tmp_path / "heads").exists()
