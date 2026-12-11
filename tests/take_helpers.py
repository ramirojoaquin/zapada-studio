"""Recording a take in tests: a new recorded track with the take as its only version, like the first recording into
an empty work."""
from __future__ import annotations

from datetime import datetime

from zapada.audio.takes import CapturedTake, CapturedVideo, Take, create_track, save_take
from zapada.works.work import WorkPaths


def save_in_new_track(paths: WorkPaths, name: str, capture: CapturedTake, latency_ms: float, work_sample_rate: int,
                      created: datetime, video: CapturedVideo | None = None, instrument: str = "") -> Take:
    track = create_track(paths, name, instrument, created)
    return save_take(paths, track.id, "Take 1", capture, latency_ms, work_sample_rate, created, video)
