"""Speed and time left of a download, from the byte counts it reports: the speed is the average of the last few
seconds, so it does not jump with every block."""
from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable

WINDOW_SECONDS = 4.0


class TransferMeter:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.done = 0
        self.total = 0
        self._samples: deque[tuple[float, int]] = deque()

    def update(self, done: int, total: int) -> None:
        now = self.clock()
        self.done, self.total = done, total
        if self._samples and done < self._samples[-1][1]:
            self._samples.clear()
        self._samples.append((now, done))
        while len(self._samples) > 2 and now - self._samples[0][0] > WINDOW_SECONDS:
            self._samples.popleft()

    @property
    def fraction(self) -> float:
        return min(1.0, self.done / self.total) if self.total > 0 else 0.0

    @property
    def rate(self) -> float | None:
        """Bytes per second over the last seconds, or None until two reports say it."""
        if len(self._samples) < 2:
            return None
        (start, first), (end, last) = self._samples[0], self._samples[-1]
        if end <= start or last <= first:
            return None
        return (last - first) / (end - start)

    @property
    def remaining(self) -> float | None:
        """Seconds left at the current speed, or None when the speed or the total is not known yet."""
        rate = self.rate
        if rate is None or self.total <= 0:
            return None
        return max(0.0, (self.total - self.done) / rate)
