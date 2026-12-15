"""The speed and time left of a download."""
from __future__ import annotations

import pytest

from zapada.runtime.transfer_meter import WINDOW_SECONDS, TransferMeter


def make_meter() -> tuple[TransferMeter, list[float]]:
    now = [0.0]
    return TransferMeter(lambda: now[0]), now


def test_the_speed_and_the_time_left_follow_the_bytes_reported():
    meter, now = make_meter()
    meter.update(0, 1000)
    assert meter.rate is None and meter.remaining is None
    now[0] = 2.0
    meter.update(200, 1000)
    assert meter.rate == pytest.approx(100.0)
    assert meter.remaining == pytest.approx(8.0)
    assert meter.fraction == pytest.approx(0.2)


def test_only_the_last_seconds_count_for_the_speed():
    meter, now = make_meter()
    for second in range(0, 11):
        now[0] = float(second)
        meter.update(second * 10 if second < 5 else 50 + (second - 5) * 100, 10_000)
    assert meter.rate > 90.0
    assert WINDOW_SECONDS < 10


def test_a_restart_from_zero_forgets_the_old_speed():
    meter, now = make_meter()
    meter.update(500, 1000)
    now[0] = 1.0
    meter.update(900, 1000)
    now[0] = 2.0
    meter.update(0, 1000)
    assert meter.rate is None
