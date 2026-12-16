"""Measures the chords of the audio (ported Chordino) against the chords of the notes (app transcription) over the
accompaniment ("comp") takes of GuitarSet (Xi et al., ISMIR 2018, CC BY 4.0, https://zenodo.org/records/3371780).

GuitarSet is an evaluation dataset: it is not distributed with the app. `annotation.zip` and `audio_mono-mic.zip` are
needed, unzipped (JAMS and WAV). The true chords are the first `chord` annotation of the JAMS (the instructed one, in
Harte) and the measures come from the beat positions (`beat_position`), as the score of the piece would give them.

Usage: uv run python scripts/evaluate-chords-guitarset.py <guitarset-folder> <work-folder> [--limit N] [--step K]
Each take leaves its result in <work-folder>/results.jsonl, so it can be interrupted and resumed. The transcription
uses the GPU and runs under `flock` (the path of ZAPADA_GPU_LOCK). Metric: mir_eval, with root, triads and mirex,
weighted by duration. Writes in the work folder (never inside the repository).
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import mir_eval
import numpy as np
import soundfile

from zapada.chords.analyze import analyze_chords
from zapada.chords.document import chord_spans_on_moments
from zapada.progress import ProgressReporter
from zapada.runtime.resource_budget import gpu_lock_file
from zapada.score.harmony import parse_chord_symbol, simplified_symbol
from zapada.works.multitrack import chord_moments, read_work_chords
from zapada.works.work import WorkPaths

PITCH_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
METRICS = {"root": mir_eval.chord.root, "triads": mir_eval.chord.triads, "mirex": mir_eval.chord.mirex}


def read_annotation(path: Path) -> tuple[np.ndarray, list[str], list[float]]:
    """Intervals and Harte labels of the instructed chords, and the measure starts (beat position 1)."""
    annotations = json.loads(path.read_text(encoding="utf-8"))["annotations"]
    chords = next(item for item in annotations if item["namespace"] == "chord")["data"]
    beats = next(item for item in annotations if item["namespace"] == "beat_position")["data"]
    intervals = np.array([[row["time"], row["time"] + row["duration"]] for row in chords])
    labels = [row["value"] for row in chords]
    downbeats = [row["time"] for row in beats if row["value"]["position"] == 1]
    return intervals, labels, downbeats


def to_harte(symbol: str, is_triad_only: bool = True) -> str:
    """An app symbol as a Harte label reduced to a major or minor triad ("N" if there is no chord)."""
    parts = parse_chord_symbol(symbol)
    if parts is None:
        return "N"
    is_minor = simplified_symbol(symbol).endswith("m")
    return f"{PITCH_NAMES[parts.root]}:{'min' if is_minor else 'maj'}"


def spans_to_harte(spans, duration: float) -> tuple[np.ndarray, list[str]]:
    intervals = np.array([[span.start, min(span.end, duration)] for span in spans if span.start < duration])
    return intervals, [to_harte(span.symbol) for span in spans if span.start < duration]


def score_estimate(reference: tuple[np.ndarray, list[str]], estimate: tuple[np.ndarray, list[str]],
                   duration: float) -> dict[str, float]:
    reference_intervals, reference_labels = mir_eval.util.adjust_intervals(
        reference[0], reference[1], 0.0, duration, mir_eval.chord.NO_CHORD, mir_eval.chord.NO_CHORD)
    estimate_intervals, estimate_labels = mir_eval.util.adjust_intervals(
        estimate[0], estimate[1], 0.0, duration, mir_eval.chord.NO_CHORD, mir_eval.chord.NO_CHORD)
    intervals, reference_labels, estimate_labels = mir_eval.util.merge_labeled_intervals(
        reference_intervals, reference_labels, estimate_intervals, estimate_labels)
    durations = mir_eval.util.intervals_to_durations(intervals)
    return {name: float(mir_eval.chord.weighted_accuracy(metric(reference_labels, estimate_labels), durations))
            for name, metric in METRICS.items()}


def transcribe_notes(paths: WorkPaths) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    result = subprocess.run(["flock", str(gpu_lock_file()), sys.executable, "-m", "zapada", "transcribe-piano-stem",
                             str(paths.root), "--audio", "mix"],
                            capture_output=True, text=True, check=False)
    if result.returncode != 0:
        print(f"  transcribe-piano-stem failed: {result.stderr.strip().splitlines()[-1:]}", file=sys.stderr)
        return None
    notes = json.loads(paths.notes_file("piano-stem").read_text(encoding="utf-8"))["notes"]
    return (np.array([note["start"] for note in notes]), np.array([note["end"] for note in notes]),
            np.array([note["pitch"] for note in notes]))


def evaluate_take(name: str, audio_path: Path, annotation_path: Path, work_folder: Path) -> dict:
    reference_intervals, reference_labels, downbeats = read_annotation(annotation_path)
    paths = WorkPaths(work_folder / name)
    paths.audio_file.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(audio_path, paths.audio_file)
    duration = soundfile.info(str(paths.audio_file)).duration
    moments = chord_moments(downbeats, duration)
    reference = (reference_intervals, reference_labels)
    row: dict = {"take": name, "duration": duration}
    started = time.perf_counter()
    document = analyze_chords(paths.audio_file, ProgressReporter())
    row["audio_seconds"] = time.perf_counter() - started
    row["audio"] = score_estimate(reference,
                                  spans_to_harte(chord_spans_on_moments(document.general, moments), duration),
                                  duration)
    started = time.perf_counter()
    notes = transcribe_notes(paths)
    row["notes_seconds"] = time.perf_counter() - started
    if notes is not None:
        note_spans, _ = read_work_chords([notes], downbeats, duration)
        row["notes"] = score_estimate(reference, spans_to_harte(note_spans, duration), duration)
    return row


def summarize(rows: list[dict]) -> None:
    complete = [row for row in rows if "notes" in row]
    total = sum(row["duration"] for row in complete)
    print(f"takes: {len(complete)} of {len(rows)} ({total / 60:.1f} min of audio)")
    print("source".ljust(8) + "".join(metric.rjust(10) for metric in METRICS)
          + "  (weighted by duration | mean per take)")
    for source in ("audio", "notes"):
        weighted = [sum(row[source][metric] * row["duration"] for row in complete) / total for metric in METRICS]
        mean = [float(np.mean([row[source][metric] for row in complete])) for metric in METRICS]
        print(source.ljust(8) + "".join(f"{value:10.1%}" for value in weighted)
              + "   |   " + " ".join(f"{value:.1%}" for value in mean))
    wins = sum(row["audio"]["triads"] > row["notes"]["triads"] for row in complete)
    print(f"the audio wins on triads in {wins} of {len(complete)} takes")
    print(f"audio: {sum(row['audio_seconds'] for row in complete) / total * 60:.2f} s of compute per minute of audio; "
          f"notes: {sum(row['notes_seconds'] for row in complete) / total * 60:.1f} s per minute (with model loading)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("guitarset", type=Path, help="folder with ann/ (JAMS) and mic/ (WAV)")
    parser.add_argument("work_folder", type=Path)
    parser.add_argument("--step", type=int, default=1, help="one take out of every K (sorted by name)")
    parser.add_argument("--limit", type=int, default=0, help="maximum takes (0: all)")
    options = parser.parse_args()
    work_folder = options.work_folder.expanduser().resolve()
    work_folder.mkdir(parents=True, exist_ok=True)
    results_file = work_folder / "results.jsonl"
    done = {json.loads(line)["take"]: json.loads(line) for line in results_file.read_text().splitlines()
            } if results_file.is_file() else {}
    takes = sorted((options.guitarset / "ann").glob("*_comp.jams"))[::options.step]
    takes = takes[:options.limit] if options.limit else takes
    for annotation_path in takes:
        name = annotation_path.stem
        if name in done:
            continue
        row = evaluate_take(name, options.guitarset / "mic" / f"{name}_mic.wav", annotation_path, work_folder)
        done[name] = row
        with results_file.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")
        print(f"{len(done)}/{len(takes)} {name}: audio {row['audio']['triads']:.1%}, "
              f"notes {row.get('notes', {}).get('triads', float('nan')):.1%}", file=sys.stderr)
    summarize([done[path.stem] for path in takes])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
