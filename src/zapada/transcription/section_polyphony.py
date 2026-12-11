"""How many voices at once a track has (TRN-06): whether a curated bowed strings head is a soloist or a section.

It is measured on Basic Pitch's "note" output (probability per frame and semitone, 88 semitones from A0). In each
frame where the track sounds (within ACTIVE_BELOW_PEAK_DB of its strongest frame and with some pitch above
PEAK_THRESHOLD) the pitches that are a local maximum above that threshold are counted, from the strongest to the
weakest, not counting those within 1 semitone of one already counted nor a harmonic above a stronger one (the semitones
of zapada.transcription.basic_pitch_notes). Polyphony is the share of those frames with 2 voices or more.

Measured on URMP's separate tracks (docs/app.md, "Secciones de cuerdas"): the 62 solo instruments give 0.00 to 0.30
(K515's second violin, with double stops) and the 13 sums of 2 to 5 instruments give 0.56 to 0.91. With
SECTION_POLYPHONY halfway, the track is a section and goes to Basic Pitch with several voices; otherwise it is a
single line and stays on SwiftF0.

In a bowed strings section Basic Pitch also writes, softer, the notes' high harmonics (the 12th, the 2 octaves, the
17th and the 19th: an F6 and a C7 over an F4), which the violin viewer took as the melody. From a section's notes those
that fall one of those intervals above another stronger one sounding at the same time are removed
(`drop_high_overtones`); the octave stays, because in a section it is a real doubling (measured in docs/app.md).

It only uses numpy: the pitch engine (extra `pitch`) imports it and the app tests it.
"""
from __future__ import annotations

from bisect import bisect_left

import numpy as np

from zapada.transcription.basic_pitch_notes import OVERTONE_SEMITONES

PEAK_THRESHOLD = 0.3
ACTIVE_BELOW_PEAK_DB = 35.0
SECTION_POLYPHONY = 0.45
# Fewer active frames than this (0.6 s at 86 frames per second) are not enough to measure: the track counts as a
# soloist.
MIN_ACTIVE_FRAMES = 50
# The harmonics removed from a section: all those of zapada.transcription.basic_pitch_notes except the octave.
HIGH_OVERTONE_SEMITONES = OVERTONE_SEMITONES - {12}


def frame_voices(frame: np.ndarray) -> int:
    """A frame's voices: local maxima above PEAK_THRESHOLD that are neither neighbors nor harmonics of a stronger
    one."""
    padded = np.concatenate(([-1.0], frame, [-1.0]))
    is_peak = (frame >= PEAK_THRESHOLD) & (frame >= padded[:-2]) & (frame >= padded[2:])
    kept: list[int] = []
    for pitch in sorted(np.flatnonzero(is_peak), key=lambda index: -frame[index]):
        if any(abs(pitch - other) <= 1 or pitch - other in OVERTONE_SEMITONES for other in kept):
            continue
        kept.append(int(pitch))
    return len(kept)


def measure_polyphony(note: np.ndarray, frame_db: np.ndarray) -> float:
    """The share of active frames with 2 voices or more (0 if there are fewer than MIN_ACTIVE_FRAMES active).

    `note` is Basic Pitch's "note" output (frames by 88 semitones) and `frame_db` each frame's level in dB."""
    frames = min(len(note), len(frame_db))
    if frames == 0:
        return 0.0
    note, frame_db = note[:frames], frame_db[:frames]
    active = (frame_db > frame_db.max() - ACTIVE_BELOW_PEAK_DB) & (note.max(axis=1) >= PEAK_THRESHOLD)
    if active.sum() < MIN_ACTIVE_FRAMES:
        return 0.0
    voices = np.array([frame_voices(frame) for frame in note[active]])
    return round(float((voices >= 2).mean()), 3)


def frame_levels(audio: np.ndarray, hop: float, frames: int) -> np.ndarray:
    """The RMS level in dB of each model frame (2 audio hops from its start)."""
    width = round(2 * hop)
    levels = np.empty(frames, dtype=np.float64)
    for index in range(frames):
        start = int(index * hop)
        chunk = audio[start:start + width]
        levels[index] = np.sqrt(np.mean(np.square(chunk))) if len(chunk) else 0.0
    return 20 * np.log10(levels + 1e-6)


def is_section(polyphony: float) -> bool:
    return polyphony >= SECTION_POLYPHONY


def drop_high_overtones(events: list[dict]) -> list[dict]:
    """The events (`pitch`, `start`, `end`, `amplitude`) without those that fall a high harmonic
    (HIGH_OVERTONE_SEMITONES) above another stronger one sounding at the same time. It keeps the order."""
    ordered = sorted(events, key=lambda event: event["start"])
    starts = [event["start"] for event in ordered]

    def is_overtone(event: dict) -> bool:
        return any(event["pitch"] - other["pitch"] in HIGH_OVERTONE_SEMITONES and other["amplitude"]
                   > event["amplitude"]
                   and other["end"] > event["start"] for other in ordered[:bisect_left(starts, event["end"])])

    return [event for event in events if not is_overtone(event)]
