"""When repeated underflows of the mixer's output deserve a notice: STUTTER_UNDERFLOWS or more within
STUTTER_WINDOW_SECONDS, once per session. Without Qt.

The numbers come from measuring the mixer on a machine with a load average of 45 to 57 on 24 cores and its memory in
swap: before the read-ahead it had 28 to 66 underflows every 25 seconds (one to three per second, a clear stutter);
with it, 0 or 1 in 25 seconds, which is not heard as stuttering and must not raise a notice."""
from __future__ import annotations

from collections import deque

STUTTER_UNDERFLOWS = 5
STUTTER_WINDOW_SECONDS = 10.0


class StutterWatch:
    def __init__(self, threshold: int = STUTTER_UNDERFLOWS, window_seconds: float = STUTTER_WINDOW_SECONDS) -> None:
        self._threshold = threshold
        self._window_seconds = window_seconds
        self._events: deque[tuple[float, int]] = deque()
        self.has_warned = False

    def add(self, count: int, now: float) -> bool:
        """Records `count` new underflows at the monotonic instant `now`; True the first time they reach the
        threshold within the window."""
        self._events.append((now, count))
        while self._events and now - self._events[0][0] > self._window_seconds:
            self._events.popleft()
        if self.has_warned or sum(events for _at, events in self._events) < self._threshold:
            return False
        self.has_warned = True
        return True
