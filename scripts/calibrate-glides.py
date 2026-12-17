"""Counts the glides that zapada.transcription.glides finds on separated tracks, to calibrate its thresholds.

Runs SwiftF0 on each track (CPU, its model as the app runs it), builds the curve the way `transcribe-track` keeps it
and prints every glide found (start, length, from and to) and the count per track. A track whose instrument cannot
glide (a bandoneon, an accordion, a piano) is the check that note changes do not count: it must give 0. Run it in the
engines/pitch environment with src/ and engines/pitch on the PYTHONPATH:

    python scripts/calibrate-glides.py <track.flac>=<instrument id> [...] [--confidence 0.5] [--out glides.json]

`--confidence` is the voicing threshold of the curve (that of the app by default); `--out` also writes the curves
and the glides found, to look at them against a constant-Q spectrum.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import swift_f0_notes

from zapada.instruments.catalog import load_catalog
from zapada.transcription.glides import find_glides
from zapada.transcription.pitch_tracking import VOICED_CONFIDENCE, build_frame_curve


class SilentReporter:
    """Takes the progress of the tracker without writing it."""

    def update(self, step: str, done: int, total: int, unit: str) -> None:
        del step, done, total, unit


def parse_track(text: str) -> tuple[Path, str]:
    path, _, instrument = text.rpartition("=")
    if not path:
        raise argparse.ArgumentTypeError(f"{text}: expected <track.flac>=<instrument id>")
    return Path(path), instrument


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("tracks", nargs="+", type=parse_track, help="<track.flac>=<instrument id>")
    parser.add_argument("--confidence", type=float, default=VOICED_CONFIDENCE)
    parser.add_argument("--out", type=Path)
    options = parser.parse_args()
    catalog = load_catalog()
    detector = swift_f0_notes.load_detector()
    found: dict[str, dict] = {}
    for path, instrument_id in options.tracks:
        instrument = catalog.get(instrument_id)
        frames = swift_f0_notes.track_pitch(detector, swift_f0_notes.read_audio(path), instrument.range_low,
                                            instrument.range_high, SilentReporter())
        curve = build_frame_curve(frames.timestamps, frames.pitch_hz, frames.confidence, swift_f0_notes.FRAME_PERIOD,
                                  options.confidence)
        glides = find_glides(curve)
        print(f"{path.name} ({instrument_id}, can glide: {instrument.can_glide}): {len(glides)} glides")
        for glide in glides:
            print(f"  {glide.start:8.2f} s  {round((glide.end - glide.start) * 1000):4d} ms  "
                  f"{glide.source} -> {glide.target}")
        found[str(path)] = {"instrument": instrument_id, "curve": curve,
                            "glides": [glide.to_dict() for glide in glides]}
    if options.out is not None:
        options.out.write_text(json.dumps(found), encoding="utf-8")


if __name__ == "__main__":
    main()
