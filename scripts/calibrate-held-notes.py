"""Calibrates the re-attack detector of zapada.transcription.held_notes on labeled junctions.

Labels (none needs a person to listen):
- URMP (each instrument recorded apart, every note annotated; used only to measure, see docs/licenses.md): a
  re-attack is 2 consecutive annotated notes of the same pitch with at most 60 ms between them; a held cut is a random
  point inside an annotated note longer than 0.6 s, at least 0.2 s from its edges (exactly what Basic Pitch does when
  it cuts a held note).
- Synthesized with the app's sound packs (sfizz with the VSCO 2 CE SFZ, CC0) and General MIDI (FluidSynth with
  GeneralUser GS): per instrument and pitch, a held note of 1.5 s (a held cut inside) and pairs of the same note
  re-attacked with 0 and 30 ms between them.
- A work (optional, `--work`): the junctions of the Basic Pitch candidates of its tracks (unlabeled, they are counted),
  random points inside its notes longer than 0.5 s (a held proxy) and the notes that start after 0.2 s of silence (a
  sure attack).

    python scripts/calibrate-held-notes.py collect --urmp <urmp folder> --out <folder> [--work <work folder>]
    python scripts/calibrate-held-notes.py evaluate --out <folder> [--search]

`collect` writes `measures.json` in the output folder; `evaluate` prints, with the thresholds of held_notes (or the
best ones found by `--search`), the share of held cuts joined and of re-attacks kept apart per set and instrument.
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import subprocess
import sys
import tempfile
import zlib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from zapada.audio.instrument_sounds import gm, resolve_sound, resolve_sound_for
from zapada.audio.part_audio import build_part_command, build_part_midi
from zapada.transcription import held_notes
from zapada.transcription.held_notes import Junction, JunctionMeasures, ReattackThresholds
from zapada.transcription.note_presence import read_mono

HELD, REATTACK, UNLABELED = "held", "reattack", "unlabeled"
URMP_HELD_SECONDS = 0.6
URMP_EDGE_SECONDS = 0.2
SURE_ATTACK_SILENCE = 0.2
WORK_HELD_SECONDS = 0.5
WORK_EDGE_SECONDS = 0.15
SYNTH_SAMPLE_RATE = 44100
# Synthesized instruments: the app's SFZ (by sheet) and General MIDI programs (counting from 1), with their range.
SFZ_INSTRUMENTS = {"violin": (55, 93), "viola": (48, 84), "cello": (36, 72), "flute": (60, 93), "oboe": (58, 89)}
GM_INSTRUMENTS = {"gm-violin": (41, 55, 93), "gm-trumpet": (57, 55, 82), "gm-alto-sax": (66, 49, 80),
                  "gm-clarinet": (72, 50, 89), "gm-accordion": (22, 48, 84), "gm-bandoneon": (24, 48, 84),
                  "gm-harmonica": (23, 60, 84)}
SYNTH_PITCHES = 12
WORKERS = 8


def midi_pitch(frequency: float) -> int:
    return round(69 + 12 * math.log2(frequency / 440.0))


def urmp_items(root: Path) -> list[tuple[Path, Path, str]]:
    items = []
    for notes in sorted(root.glob("*/Notes_*.txt")):
        audio = notes.with_name(notes.name.replace("Notes_", "AuSep_").replace(".txt", ".wav"))
        if audio.is_file():
            items.append((audio, notes, notes.stem.split("_")[2]))
    return items


def read_urmp_notes(path: Path) -> list[dict]:
    notes = []
    for line in path.read_text().splitlines():
        if line.strip():
            onset, frequency, duration = map(float, line.split())
            notes.append({"pitch": midi_pitch(frequency), "start": onset, "end": onset + duration})
    return notes


def labeled_junctions(notes: list[dict], rng: np.random.Generator, held_seconds: float,
                      edge_seconds: float) -> list[tuple[str, Junction]]:
    """Re-attacks between consecutive annotated notes of the same pitch and held cuts inside the long ones."""
    ordered = sorted(notes, key=lambda note: note["start"])
    labeled = []
    for before, after in itertools.pairwise(ordered):
        gap = after["start"] - before["end"]
        if before["pitch"] == after["pitch"] and -0.02 <= gap <= held_notes.MAX_GAP_SECONDS:
            labeled.append((REATTACK, Junction(0, 1, before["pitch"], after["start"], before["start"], after["end"])))
    for note in ordered:
        if note["end"] - note["start"] > held_seconds:
            cut = float(rng.uniform(note["start"] + edge_seconds, note["end"] - edge_seconds))
            labeled.append((HELD, Junction(0, 1, note["pitch"], cut, note["start"], note["end"])))
    return labeled


def measure(samples: np.ndarray, labeled: list[tuple[str, Junction]], source: str, instrument: str) -> list[dict]:
    measures = held_notes.measure_junctions([junction for _, junction in labeled], samples)
    return [{"source": source, "instrument": instrument, "label": label, "pitch": junction.pitch,
             "seconds": round(junction.seconds, 3), **vars(value)}
            for (label, junction), value in zip(labeled, measures, strict=True)]


def collect_urmp(item: tuple[Path, Path, str]) -> list[dict]:
    audio, notes_path, instrument = item
    rng = np.random.default_rng(zlib.crc32(audio.name.encode()))
    labeled = labeled_junctions(read_urmp_notes(notes_path), rng, URMP_HELD_SECONDS, URMP_EDGE_SECONDS)
    return measure(read_mono(audio), labeled, "urmp", instrument)


def synth_notes(low: int, high: int) -> tuple[list[dict], list[tuple[str, Junction]]]:
    """Per pitch: a held note, a pair re-attacked without a gap and one with 30 ms, each pair's second note a bit
    softer or louder."""
    notes, labeled, clock = [], [], 0.5
    rng = np.random.default_rng(low * 1000 + high)
    for pitch in np.linspace(low, high, SYNTH_PITCHES).round().astype(int):
        held = {"pitch": int(pitch), "start": clock, "end": clock + 1.5, "velocity": 90}
        notes.append(held)
        cut = float(rng.uniform(held["start"] + 0.3, held["end"] - 0.3))
        labeled.append((HELD, Junction(0, 1, int(pitch), cut, held["start"], held["end"])))
        clock += 2.0
        for gap in (0.0, 0.03):
            first = {"pitch": int(pitch), "start": clock, "end": clock + 0.45, "velocity": 90}
            second = {"pitch": int(pitch), "start": first["end"] + gap, "end": first["end"] + gap + 0.45,
                      "velocity": int(rng.integers(70, 110))}
            notes += [first, second]
            labeled.append((REATTACK, Junction(0, 1, int(pitch), second["start"], first["start"], second["end"])))
            clock = second["end"] + 0.6
    return notes, labeled


def collect_synth(name: str) -> list[dict]:
    if name in SFZ_INSTRUMENTS:
        sound, (low, high) = resolve_sound(name), SFZ_INSTRUMENTS[name]
        if not sound.is_sampled:
            return []
    else:
        program, low, high = GM_INSTRUMENTS[name]
        sound = resolve_sound_for(gm(program), has_sfizz=False)
    notes, labeled = synth_notes(low, high)
    with tempfile.TemporaryDirectory(prefix="held-notes-") as scratch:
        midi, output = Path(scratch) / "notes.mid", Path(scratch) / "notes.wav"
        build_part_midi(notes, [], sound).save(str(midi))
        subprocess.run(build_part_command(sound, midi, output, SYNTH_SAMPLE_RATE), check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        samples = read_mono(output)
    return measure(samples, labeled, "synth", name)


def collect_work(work: Path) -> list[dict]:
    """Unlabeled junctions, held proxies and sure attacks of each Basic Pitch candidates file of a work."""
    from zapada.transcription.note_choices import read_candidates

    midi = work / "Transcription" / "midi"
    rows = []
    for path in sorted(midi.glob("track-*.basic-pitch.candidates.json")):
        track = path.name.removeprefix("track-").split(".")[0]
        stems = work / "Transcription" / "stems"
        audio = stems / "heads" / f"{track.replace('-', '/', 1)}.flac" if "-" in track else stems / f"{track}.flac"
        if not audio.is_file():
            continue
        notes = read_candidates(path).notes
        rng = np.random.default_rng(7)
        labeled = [(UNLABELED, junction) for junction in held_notes.find_junctions(notes)]
        labeled += [(HELD, Junction(0, 1, note["pitch"], float(rng.uniform(note["start"] + WORK_EDGE_SECONDS,
                                                                            note["end"] - WORK_EDGE_SECONDS)),
                                    note["start"], note["end"]))
                    for note in notes if note["end"] - note["start"] > WORK_HELD_SECONDS]
        last_end = -1.0
        for note in sorted(notes, key=lambda note: note["start"]):
            if note["start"] - last_end > SURE_ATTACK_SILENCE:
                labeled.append((REATTACK, Junction(0, 1, note["pitch"], note["start"],
                                                   note["start"] - SURE_ATTACK_SILENCE, note["end"])))
            last_end = max(last_end, note["end"])
        rows += measure(read_mono(audio), labeled, "work", track)
    return rows


def collect(options: argparse.Namespace) -> None:
    options.out.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    with ProcessPoolExecutor(max_workers=WORKERS) as pool:
        if options.urmp is not None:
            for result in pool.map(collect_urmp, urmp_items(options.urmp)):
                rows += result
        for result in pool.map(collect_synth, [*SFZ_INSTRUMENTS, *GM_INSTRUMENTS]):
            rows += result
    if options.work is not None:
        rows += collect_work(options.work)
    (options.out / "measures.json").write_text(json.dumps(rows))
    print(f"{len(rows)} junctions measured", file=sys.stderr)


def thresholds_from(values: tuple[float, float, float, float]) -> ReattackThresholds:
    return ReattackThresholds(*values)


def rates(rows: list[dict], thresholds: ReattackThresholds) -> dict:
    """Held cuts joined, re-attacks kept apart and the precision of the joins."""
    def is_reattack(row: dict) -> bool:
        return thresholds.is_reattack(JunctionMeasures(row["flux_ratio"], row["pitch_rise_db"], row["pitch_dip_db"],
                                                       row["level_dip_db"]))

    held = [row for row in rows if row["label"] == HELD]
    reattacks = [row for row in rows if row["label"] == REATTACK]
    joined_held = sum(not is_reattack(row) for row in held)
    joined_reattacks = sum(not is_reattack(row) for row in reattacks)
    unlabeled = [row for row in rows if row["label"] == UNLABELED]
    return {"held": len(held), "held_joined": joined_held, "reattacks": len(reattacks),
            "reattacks_joined": joined_reattacks,
            "join_recall": round(joined_held / len(held), 3) if held else None,
            "join_precision": (round(joined_held / (joined_held + joined_reattacks), 3)
                               if joined_held + joined_reattacks else None),
            "reattacks_kept": round(1 - joined_reattacks / len(reattacks), 3) if reattacks else None,
            "unlabeled": len(unlabeled), "unlabeled_joined": sum(not is_reattack(row) for row in unlabeled)}


def search(rows: list[dict], max_lost: float) -> ReattackThresholds:
    """The thresholds that join the most held cuts of URMP and the synthesis while losing at most `max_lost` of their
    re-attacks."""
    labeled = [row for row in rows if row["source"] in ("urmp", "synth")]
    grid = itertools.product((2.0, 2.5, 3.0, 3.5, 4.0, 5.0), (3.0, 4.0, 5.0, 6.0, 8.0, 10.0),
                             (2.0, 3.0, 4.0, 5.0, 6.0), (2.0, 3.0, 4.0, 5.0, 6.0, 99.0))
    best, best_joined = None, -1
    for values in grid:
        result = rates(labeled, thresholds_from(values))
        if 1 - result["reattacks_kept"] <= max_lost and result["held_joined"] > best_joined:
            best, best_joined = thresholds_from(values), result["held_joined"]
    return best


def evaluate(options: argparse.Namespace) -> None:
    rows = json.loads((options.out / "measures.json").read_text())
    thresholds = search(rows, options.max_lost) if options.search else held_notes.REATTACK_THRESHOLDS
    print("thresholds", vars(thresholds))
    report = {"thresholds": vars(thresholds), "sets": {}}
    for source in ("urmp", "synth", "work"):
        subset = [row for row in rows if row["source"] == source]
        if not subset:
            continue
        report["sets"][source] = {"all": rates(subset, thresholds)}
        print(source, report["sets"][source]["all"])
        for instrument in sorted({row["instrument"] for row in subset}):
            result = rates([row for row in subset if row["instrument"] == instrument], thresholds)
            report["sets"][source][instrument] = result
            print("   ", instrument, {key: result[key] for key in ("held", "join_recall", "reattacks",
                                                                    "reattacks_kept", "unlabeled",
                                                                    "unlabeled_joined")})
    (options.out / "evaluation.json").write_text(json.dumps(report, indent=1))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    gather = commands.add_parser("collect")
    gather.add_argument("--urmp", type=Path)
    gather.add_argument("--work", type=Path)
    gather.add_argument("--out", type=Path, required=True)
    judge = commands.add_parser("evaluate")
    judge.add_argument("--out", type=Path, required=True)
    judge.add_argument("--search", action="store_true")
    judge.add_argument("--max-lost", type=float, default=0.02)
    options = parser.parse_args()
    (collect if options.command == "collect" else evaluate)(options)


if __name__ == "__main__":
    main()
