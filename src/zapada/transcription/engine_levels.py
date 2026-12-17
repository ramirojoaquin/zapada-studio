"""The engine's own thresholds as the 4th presence test: the sensitivity reaches the engines.

Each note engine with thresholds runs one permissive pass besides its usual one (docs/app.md, "Sensitivity reaches the
engines"): Basic Pitch with lower onset and frame thresholds, SwiftF0 with lower voicing confidences. The notes of the
usual thresholds keep USUAL_LEVEL, so the default sensitivity gives exactly the engine's usual notes; the notes only a
permissive pass gives carry a negative level, the strictness from which they are seen (note_choices: a sensitivity of
+N shows the notes of level -N or higher). A permissive note that overlaps a usual note of the same pitch is the same
note and is left out.

The level travels in each event of the engine (`level`, docs/formats.md, "Notes per track") and becomes the `engine`
score of the note (zapada.transcription.note_presence). YourMT3 and Transkun have no threshold of their own: all their
notes are usual ones.

Only Python: the pitch engine (engines/pitch) imports it and the app tests it.
"""
from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Iterable

from zapada.transcription.note_choices import MAX_LEVEL, MIN_LEVEL

# A note of the engine's usual thresholds passes the engine test at every strictness.
USUAL_LEVEL = MAX_LEVEL
LEVEL_KEY = "level"


def overlaps_same_pitch(event: dict, by_pitch: dict[int, list[dict]]) -> bool:
    return any(other["start"] < event["end"] and event["start"] < other["end"] for other in by_pitch[event["pitch"]])


def add_permissive_events(usual: list[dict], permissive: Iterable[dict],
                          level_of: Callable[[dict], int]) -> list[dict]:
    """The usual events with USUAL_LEVEL plus the permissive ones (in their order: the stricter first) that no usual or
    earlier permissive event of the same pitch overlaps, each with its level (`level_of`, clipped to MIN_LEVEL..-1),
    sorted by start and pitch."""
    events = [{**event, LEVEL_KEY: USUAL_LEVEL} for event in usual]
    by_pitch: dict[int, list[dict]] = defaultdict(list)
    for event in events:
        by_pitch[event["pitch"]].append(event)
    for event in permissive:
        if overlaps_same_pitch(event, by_pitch):
            continue
        added = {**event, LEVEL_KEY: int(min(-1, max(MIN_LEVEL, level_of(event))))}
        events.append(added)
        by_pitch[added["pitch"]].append(added)
    return sorted(events, key=lambda event: (event["start"], event["pitch"]))


def level_from_value(value: float, usual: float, loosest: float) -> int:
    """The level of a permissive note from its confidence `value`: -1 just below the usual threshold, MIN_LEVEL at the
    loosest one, linear in between."""
    if usual <= loosest:
        raise ValueError("the usual threshold must be above the loosest one")
    step = (usual - loosest) / -MIN_LEVEL
    return math.floor((value - usual) / step)


def event_level(event: dict) -> int:
    """The engine level of an event (USUAL_LEVEL for engines without thresholds, which do not write it)."""
    level = event.get(LEVEL_KEY, USUAL_LEVEL)
    return int(level) if isinstance(level, int | float) and not isinstance(level, bool) else USUAL_LEVEL
