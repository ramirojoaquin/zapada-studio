"""Deleting a take from the session: the list and the mixer let go of it first and its files go after, even when
the system keeps them open for a moment (Windows does not delete a file the mixer process is still reading)."""
from __future__ import annotations

from datetime import datetime

import numpy as np
import pytest

from zapada.app.work import takes_session
from zapada.app.work.takes_session import TakesSession
from zapada.audio.latency_calibration import SAMPLE_RATE
from zapada.audio.takes import CapturedTake, TakesError, read_takes, save_take
from zapada.works.work import WorkPaths

WORK_RATE = 44_100
CREATED = datetime(2026, 12, 11, 5, 30, 0)


class ReloadingController:
    """The player as the session sees it: it records each reload of the takes."""

    def __init__(self) -> None:
        self.reloads = 0

    def current_time(self) -> float:
        return 0.0

    def reload_takes(self) -> None:
        self.reloads += 1


@pytest.fixture
def session(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(takes_session, "DELETE_RETRY_MILLISECONDS", 10)
    paths = WorkPaths(tmp_path / "work")
    session = TakesSession(ReloadingController(), object(), lambda: 0.0)
    session.open_work(paths)
    return session, paths


def save_one_take(paths: WorkPaths):
    capture = CapturedTake(np.full(4800, 0.1, dtype=np.float32), SAMPLE_RATE, 0.0)
    return save_take(paths, "Toma 1", capture, 0.0, WORK_RATE, CREATED)


def hold_files(monkeypatch, failures: int) -> list:
    """Makes the first `failures` deletions fail as an open file does on Windows; returns the attempts."""
    attempts: list = []
    delete_files = takes_session.delete_take_files

    def delete_when_released(paths, take) -> None:
        attempts.append(take.id)
        if len(attempts) <= failures:
            raise TakesError("takes-unsaveable", "the file is open in another process")
        delete_files(paths, take)

    monkeypatch.setattr(takes_session, "delete_take_files", delete_when_released)
    return attempts


def test_a_take_still_open_is_deleted_once_the_mixer_lets_go_of_it(qtbot, session, monkeypatch):
    session, paths = session
    take = save_one_take(paths)
    attempts = hold_files(monkeypatch, failures=3)
    errors: list[str] = []
    session.error_occurred.connect(errors.append)
    session.delete(take.id)
    assert read_takes(paths) == [] and session.controller.reloads == 1
    qtbot.waitUntil(lambda: not (paths.takes_dir / take.file).exists(), timeout=2000)
    assert len(attempts) == 4 and errors == []


def test_a_take_that_never_lets_go_reports_the_error_and_leaves_the_list_without_it(qtbot, session, monkeypatch):
    session, paths = session
    take = save_one_take(paths)
    attempts = hold_files(monkeypatch, failures=takes_session.DELETE_ATTEMPTS)
    errors: list[str] = []
    session.error_occurred.connect(errors.append)
    session.delete(take.id)
    qtbot.waitUntil(lambda: len(errors) == 1, timeout=2000)
    assert len(attempts) == takes_session.DELETE_ATTEMPTS and read_takes(paths) == []
