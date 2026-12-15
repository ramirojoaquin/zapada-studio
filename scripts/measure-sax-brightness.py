"""Measures the brightness curve of the saxophones that zapada.instruments.woodwind compares a track against.

Reads every sample of the MTG SoloSax sfz library (CC-BY-4.0, the saxophones of the sound packs; the folder that holds
"MTG Solo Saxophones"), measures its harmonic centroid with zapada.audio.note_brightness and fits, against the position
of the note in the real range of its saxophone (0 the lowest note, 1 the highest), the quadratic curve and the spread
of BRIGHTNESS_CURVE and BRIGHTNESS_SPREAD.

Usage: python scripts/measure-sax-brightness.py <mtg-solosax-folder>
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

import numpy as np
import soundfile

from zapada.audio.note_brightness import harmonic_centroid
from zapada.instruments.catalog import load_catalog

# Prefix of the samples of each saxophone in the library.
SAMPLE_PREFIXES = {"soprano-sax": "sop", "alto-sax": "alt", "tenor-sax": "ten", "baritone-sax": "bar"}
REGION = re.compile(r"key=(\d+) sample=(\S+)\.\$EXT")
STEADY_PART = (0.15, 0.7)  # the part of each sample read, away from the attack and the release


def sample_notes(library: Path, prefix: str) -> list[tuple[int, Path]]:
    """Every (key, sample) of one saxophone, from the region lists of its dynamics and round robins."""
    notes = []
    for regions in sorted((library / "Data").glob(f"{prefix}_*_rr*.txt")):
        notes.extend((int(match.group(1)), library / "Samples" / f"{match.group(2)}.flac")
                     for match in REGION.finditer(regions.read_text(encoding="utf-8")))
    return notes


def measure_sample(sample: Path, key: int) -> float:
    samples, sample_rate = soundfile.read(sample, always_2d=True)
    mono = samples.mean(axis=1)
    first, last = (int(fraction * len(mono)) for fraction in STEADY_PART)
    return harmonic_centroid(mono[first:last], sample_rate, key)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path, help="mtg-solosax folder")
    arguments = parser.parse_args()
    library = arguments.folder / "MTG Solo Saxophones"
    catalog = load_catalog()
    positions = []
    centroids = []
    for instrument_id, prefix in SAMPLE_PREFIXES.items():
        saxophone = catalog.get(instrument_id)
        notes = sample_notes(library, prefix)
        for key, sample in notes:
            centroid = measure_sample(sample, key)
            if np.isfinite(centroid):
                positions.append((key - saxophone.range_low) / (saxophone.range_high - saxophone.range_low))
                centroids.append(centroid)
        print(f"{instrument_id}: {len(notes)} samples")
    positions_array = np.asarray(positions)
    centroids_array = np.asarray(centroids)
    curve = np.polyfit(positions_array, centroids_array, 2)
    spread = float(np.std(centroids_array - np.polyval(curve, positions_array)))
    print(f"BRIGHTNESS_CURVE = ({curve[0]:.2f}, {curve[1]:.2f}, {curve[2]:.2f})")
    print(f"BRIGHTNESS_SPREAD = {spread:.2f}")
    for low, high in ((0.0, 0.2), (0.2, 0.4), (0.4, 0.6), (0.6, 0.8), (0.8, 1.01)):
        inside = (positions_array >= low) & (positions_array < high)
        mean = centroids_array[inside].mean()
        print(f"position {low:.1f} to {min(high, 1):.1f}: {inside.sum()} samples, mean {mean:.2f}")


if __name__ == "__main__":
    main()
