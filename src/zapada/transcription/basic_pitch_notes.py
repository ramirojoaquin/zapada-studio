"""How Basic Pitch's outputs become notes: thresholds, the 2 passes and the merging of their events.

Basic Pitch gives per frame the probability of a note onset and of a note sounding; its function
`model_output_to_notes` opens a note where the onset passes `ONSET_THRESHOLD` and follows it while the note passes the
frame threshold; with `melodia_trick` it also builds notes without an attack from the frames that pass that threshold.
Here there are 2 passes over the same model output (see docs/app.md, "Note coverage of Basic Pitch"):

1. The usual one: frame threshold 0.3 with melodia (sustained notes that have no clear attack).
2. The attacks one: the notes an attack opens continue while the frame passes 0.15, without melodia. In a separated
   track short hits (the off-beat organ of a band work, the choir voices) have a clear attack but the note split among
   the chord's sounds, from 0.2 to 0.4, and with 0.3 they would be cut before lasting 80 ms. Melodia with 0.15
   built notes in silence: that is why this pass goes without melodia.

From the attacks pass, the notes the first one does not have (none of the same pitch overlaps them) and that fall a
harmonic above (octave, 12th, 2 octaves, 17th or 19th) of another stronger note sounding at the same time are
discarded: in a clean guitar each note's attack lights up its harmonics, and with 0.15 those harmonics came to last 80
ms and lowered precision from 0.78 to 0.55 on the Guitar-TECHS scales.

The 2 give events of the same note, which are merged by pitch: those that overlap become one, from the first onset to
the last end, with the greater intensity.

It only uses Python: the pitch engine (extra `pitch`) imports it and the app tests it.
"""
from __future__ import annotations

from bisect import bisect_left

# Thresholds and minimum note length (Basic Pitch's defaults except the length: 80 ms instead of 128 ms, so as not to
# lose the bass's fast eighth notes).
ONSET_THRESHOLD = 0.5
FRAME_THRESHOLD = 0.3
ATTACK_FRAME_THRESHOLD = 0.15
MIN_NOTE_SECONDS = 0.08
# The passes: (frame threshold, with melodia).
NOTE_PASSES = ((FRAME_THRESHOLD, True), (ATTACK_FRAME_THRESHOLD, False))
# The permissive pass, which lets the sensitivity reach the engine (zapada.transcription.engine_levels): the same 2
# passes with every threshold lower. A note only it gives is seen from the sensitivity its onset reaches: -1 just below
# ONSET_THRESHOLD, the maximum at PERMISSIVE_ONSET_THRESHOLD or below.
PERMISSIVE_ONSET_THRESHOLD = 0.3
PERMISSIVE_NOTE_PASSES = ((0.2, True), (0.1, False))
# Semitones of harmonics 2 to 6 above the fundamental: octave, 12th, 2 octaves, 17th and 19th.
OVERTONE_SEMITONES = frozenset((12, 19, 24, 28, 31))


def merge_note_passes(sustained: list[dict], attack: list[dict]) -> list[dict]:
    """Merges the events of the usual pass and those of the attacks one (see the module docstring): attack notes that
    no note of the same pitch from the first pass overlaps and that are a harmonic of a stronger one sounding at the
    same time do not enter."""
    candidates = sorted(sustained + attack, key=lambda event: event["start"])
    starts = [event["start"] for event in candidates]
    sustained_ids = {id(event) for event in sustained}

    def sounding_with(event: dict) -> list[dict]:
        return [other for other in candidates[:bisect_left(starts, event["end"])] if other["end"] > event["start"]]

    def is_new_overtone(event: dict) -> bool:
        sounding = sounding_with(event)
        if any(other["pitch"] == event["pitch"] and id(other) in sustained_ids for other in sounding):
            return False
        return any(event["pitch"] - other["pitch"] in OVERTONE_SEMITONES and other["amplitude"] > event["amplitude"]
                   for other in sounding)

    return join_overlapping_events(sustained + [event for event in attack if not is_new_overtone(event)])


def join_overlapping_events(events: list[dict]) -> list[dict]:
    """Merges the events of the same pitch that overlap (`pitch`, `start`, `end`, `amplitude`): a single one, from the
    first onset to the last end, with the greater intensity. Those that only touch at an edge stay separate. Sorted by
    onset and pitch."""
    joined: list[dict] = []
    for event in sorted(events, key=lambda event: (event["pitch"], event["start"])):
        previous = joined[-1] if joined else None
        if previous is not None and previous["pitch"] == event["pitch"] and event["start"] < previous["end"]:
            previous["end"] = max(previous["end"], event["end"])
            previous["amplitude"] = max(previous["amplitude"], event["amplitude"])
        else:
            joined.append(dict(event))
    return sorted(joined, key=lambda event: (event["start"], event["pitch"]))
