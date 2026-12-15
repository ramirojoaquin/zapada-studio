"""The Mega on the CPU: progress per block, heads per pass chosen from the free RAM and the queue not capping it."""
import sys
from pathlib import Path

import numpy as np
import pytest
import torch
from job_queue_double import enqueue_stage, idle_queue

from zapada.runtime import resource_budget as budget

ENGINE_DIR = Path(__file__).resolve().parent.parent / "engines" / "separation"
sys.path.insert(0, str(ENGINE_DIR))

import mega_model


class IdentityTrunk(torch.nn.Module):
    """Stands in for the BS-Roformer: one output channel set per head, no weights."""

    def __init__(self, heads: int) -> None:
        super().__init__()
        self.heads = heads

    def forward(self, part):
        return part.expand(self.heads, *part.shape[1:])[None]


def make_model(heads: int, chunk_size: int, overlaps: int):
    model = mega_model.MegaModel.__new__(mega_model.MegaModel)
    model.inference = {"chunk_size": chunk_size, "num_overlap": overlaps}
    model.active_names = [f"head-{number}" for number in range(heads)]
    model.model = IdentityTrunk(heads)
    model.device = "cpu"
    model.is_half = False
    return model


@pytest.mark.parametrize("length", [100, 399, 400, 1000, 2500])
def test_the_announced_block_count_is_the_number_of_blocks_the_loop_runs(length):
    model = make_model(2, 100, 2)
    events = []
    model.separate(np.random.default_rng(1).random((2, length), dtype=np.float32), lambda *event: events.append(event))
    assert events[0] == (0, model.block_count(length))
    assert [done for done, _ in events] == list(range(model.block_count(length) + 1))
    assert {total for _, total in events} == {model.block_count(length)}


def test_separating_without_a_progress_callback_gives_the_same_signals():
    model = make_model(2, 100, 2)
    mix = np.random.default_rng(2).random((2, 1000), dtype=np.float32)
    assert np.allclose(model.separate(mix)["head-0"], model.separate(mix, lambda *_: None)["head-0"])


FOUR_MINUTES = 4 * 60 * 44100


def test_a_cpu_with_plenty_of_ram_runs_every_head_in_one_pass(monkeypatch):
    monkeypatch.delenv(budget.MEGA_PASS_SIZE_ENV, raising=False)
    assert budget.pick_cpu_mega_pass_size(24000, FOUR_MINUTES) == budget.MEGA_HEAD_COUNT


def test_a_cpu_with_little_ram_takes_fewer_heads_but_never_fewer_than_one_pass_of_the_minimum(monkeypatch):
    monkeypatch.delenv(budget.MEGA_PASS_SIZE_ENV, raising=False)
    medium = budget.pick_cpu_mega_pass_size(8000, FOUR_MINUTES)
    assert budget.MEGA_MIN_PASS_SIZE < medium < budget.MEGA_HEAD_COUNT
    assert budget.pick_cpu_mega_pass_size(2000, FOUR_MINUTES) == budget.MEGA_MIN_PASS_SIZE
    assert budget.pick_cpu_mega_pass_size(4500, FOUR_MINUTES) < budget.pick_cpu_mega_pass_size(9000, FOUR_MINUTES)


def test_the_pass_size_variable_is_a_ceiling_on_the_cpu_too(monkeypatch):
    monkeypatch.setenv(budget.MEGA_PASS_SIZE_ENV, "4")
    assert budget.pick_cpu_mega_pass_size(24000, FOUR_MINUTES) == 4
    monkeypatch.setenv(budget.MEGA_PASS_SIZE_ENV, "99")
    assert budget.pick_cpu_mega_pass_size(24000, FOUR_MINUTES) == budget.MEGA_HEAD_COUNT


def test_the_queue_leaves_the_pass_size_to_the_engine_on_the_cpu(qapp, tmp_path):
    queue = idle_queue(has_gpu=lambda: False, parallel_setting=lambda: budget.ParallelSetting(budget.AUTOMATIC))
    job = enqueue_stage(queue, tmp_path / "a", "separate-others")
    assert budget.MEGA_PASS_SIZE_ENV not in queue._base_launch_sizes(job, [], None).environment


def test_after_a_memory_failure_the_cpu_pass_gets_a_ceiling(qapp, tmp_path):
    queue = idle_queue(has_gpu=lambda: False, parallel_setting=lambda: budget.ParallelSetting(budget.AUTOMATIC))
    job = enqueue_stage(queue, tmp_path / "a", "separate-others")
    job.mega_pass_limit = 4
    sizes = queue._base_launch_sizes(job, [], None)
    assert sizes.environment[budget.MEGA_PASS_SIZE_ENV] == "4" and sizes.mega_pass_size == 4
