"""Prioridad de la obra abierta en la cola de trabajos (COMP-22): sus trabajos pasan primero entre los que esperan."""
from pathlib import Path

import pytest

from zapada.app.tasks.jobs import JobQueue


@pytest.fixture
def queue(monkeypatch):
    queue = JobQueue()
    monkeypatch.setattr(queue, "_schedule", lambda: None)
    return queue


def labels(queue: JobQueue) -> list[str]:
    return [job.label for job in queue._queue_order()]


def test_without_an_open_work_the_order_is_the_arrival_order(queue):
    for name in ("a", "b", "c"):
        queue.enqueue(name, ["x"], Path("/obra") / name, "fetch")
    assert labels(queue) == ["a", "b", "c"]


def test_the_open_work_goes_first_and_the_rest_keep_their_order(queue):
    for name in ("a", "b", "c", "d"):
        queue.enqueue(name, ["x"], Path("/obra") / name, "fetch")
    queue.set_priority_root(Path("/obra/c"))
    assert labels(queue) == ["c", "a", "b", "d"]


def test_closing_the_work_restores_the_arrival_order(queue):
    for name in ("a", "b"):
        queue.enqueue(name, ["x"], Path("/obra") / name, "fetch")
    queue.set_priority_root(Path("/obra/b"))
    queue.set_priority_root(None)
    assert labels(queue) == ["a", "b"]


def test_changing_the_priority_reschedules_the_queue(monkeypatch):
    queue = JobQueue()
    calls = []
    monkeypatch.setattr(queue, "_schedule", lambda: calls.append(1))
    queue.set_priority_root(Path("/obra/a"))
    queue.set_priority_root(Path("/obra/a"))
    assert len(calls) == 1
