"""Generates the synthetic score fixture: 8 measures in G minor in 4/4 with strong rubato and a triplet.

Usage: python tests/fixtures/score_make_fixture.py  (rewrites score_work/Transcription)
"""
import json
import math
from pathlib import Path

BEAT_SECONDS = 0.8
BARS = 8


def warp(beat_position: float) -> float:
    """Beat-to-seconds map with rubato: it breathes at the end of each 4-measure phrase."""
    ritard = 0.12 * math.sin(math.pi * (beat_position % 16) / 16) ** 2 * (beat_position % 16)
    return 0.5 + beat_position * BEAT_SECONDS + ritard


def build_notes() -> list[dict]:
    notes = []
    chord_degrees = [(43, 50, 58, 62), (39, 46, 55, 58), (38, 45, 54, 57), (43, 50, 58, 62)]
    melody = [74, 72, 70, 69, 67, 69, 70, 72, 74, 77, 76, 74, 72, 70, 69, 67]
    for bar in range(BARS):
        bass = chord_degrees[(bar // 2) % 4]
        for step in range(8):
            start = bar * 4 + step * 0.5
            notes.append({"pitch": bass[step % 4] - (12 if step % 4 == 3 else 0),
                          "start": warp(start) + 0.004 * ((step * 7) % 3),
                          "end": warp(start + 0.5) - 0.02, "velocity": 60, "hand": None})
        for beat in range(4):
            start = bar * 4 + beat
            pitch = melody[(bar * 4 + beat) % len(melody)]
            if bar == 3 and beat == 2:
                for third in range(3):
                    triplet_start = start + third / 3
                    notes.append({"pitch": pitch + third, "start": warp(triplet_start) + 0.01,
                                  "end": warp(triplet_start + 1 / 3) - 0.02, "velocity": 80, "hand": None})
            else:
                notes.append({"pitch": pitch, "start": warp(start) + 0.012 * ((beat * 5) % 3 - 1),
                              "end": warp(start + 1) - 0.03, "velocity": 85, "hand": None})
    return sorted(notes, key=lambda note: (note["start"], note["pitch"]))


def main() -> None:
    root = Path(__file__).parent / "score_work" / "Transcription"
    (root / "midi").mkdir(parents=True, exist_ok=True)
    (root / "score").mkdir(parents=True, exist_ok=True)
    (root / "analysis").mkdir(parents=True, exist_ok=True)
    notes = build_notes()
    (root / "midi" / "piano-stem.notes.json").write_text(
        json.dumps({"version": 1, "source": "piano-stem", "notes": notes, "pedal": []}, indent=1), encoding="utf-8")
    beats = [warp(beat) for beat in range(BARS * 4 + 1)]
    (root / "analysis" / "beats.json").write_text(
        json.dumps({"version": 1, "beats": beats, "downbeats": beats[::4][:BARS]}), encoding="utf-8")


if __name__ == "__main__":
    main()
