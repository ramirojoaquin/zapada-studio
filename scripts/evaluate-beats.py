"""Measures the beats and bars of the beats step against annotated music: the peak picking of Beat This (what the step
wrote until beats version 1) against our bar pointer decoder (zapada.score.beat_decoding), each alone and through the
beat map the app reads them with (zapada.score.beat_map).

Sources, none of them distributed with the app (everything is written outside the repository):

- `synthetic`: pieces with a known tempo curve and meter rendered with the soundfont of the app (the 4 pieces of
  `scripts/measure-beat-map.py` plus a 4/4 and a 3/4 piece that open with 2 rubato bars of chords alone and change
  tempo halfway);
- `aam`: AAM, Artificial Audio Multitracks Dataset (Fabian Ostermann and Igor Vatolkin; CC BY 4.0; Zenodo
  5794629): `mixes/<song>_mix.flac` with `ann/<song>_beatinfo.arff` (a row per beat, its bar and its beat in the bar);
- `guitarset`: GuitarSet (Xi et al., ISMIR 2018; CC BY 4.0; Zenodo 3371780), real recordings of one guitar,
  `audio_mono-mic/<take>_mic.wav` (or `mic/`) with the `beat_position` of `annotation/<take>.jams` (or `ann/`);
- `audio`: any audio file without annotations, for the beats per bar alone.

`track` runs the beat model once per audio (GPU; wrap it in the GPU lock) and caches its frame activations with the
reference in `<out>/<source>/<name>.npz`; `score` decodes the cache on the CPU and prints, per source and variant, the
beat and downbeat F-measure (mir_eval, 70 ms window), the share of bars that have the most common number of beats of
their piece and the histogram of beats per bar.

Usage:
  python scripts/evaluate-beats.py track <out> [--synthetic] [--aam <aam-folder>] [--guitarset <guitarset-folder>]
                                               [--audio <file> ...]
  python scripts/evaluate-beats.py score <out> [--json <results.json>]
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engines" / "omr"))

from zapada.score.beat_decoding import decode_beats
from zapada.score.beat_map import build_beat_map

VARIANTS = ("peaks", "peaks+map", "decoded", "decoded+map")
SOURCES = ("synthetic", "aam", "guitarset", "audio")


def load_beat_map_measures():
    """The synthetic pieces and their rendering live in scripts/measure-beat-map.py."""
    path = Path(__file__).resolve().parent / "measure-beat-map.py"
    spec = importlib.util.spec_from_file_location("measure_beat_map", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def intro_and_tempo_change_piece(measures, meter: int, first_bpm: float, second_bpm: float):
    """2 rubato bars of chords alone (slowing down to 80 % of the first tempo and back), then 8 bars at `first_bpm`
    and 8 at `second_bpm`."""
    intro = [60 / (first_bpm * (1 - 0.2 * np.sin(np.pi * index / (2 * meter)))) for index in range(2 * meter)]
    durations = [float(value) for value in intro] + [60 / first_bpm] * (8 * meter) + [60 / second_bpm] * (8 * meter)
    return measures.Piece(f"{meter}-4 intro and tempo change", durations, [meter] * 18, [], (
        f"{meter}/4, 2 rubato bars of chords, 8 bars at {first_bpm:g} bpm and 8 at {second_bpm:g} bpm"), 2)


def synthetic_pieces(measures) -> list:
    return [measures.steady_piece(), measures.rubato_piece(), measures.section_jump_piece(),
            measures.meter_change_piece(), intro_and_tempo_change_piece(measures, 4, 96, 120),
            intro_and_tempo_change_piece(measures, 3, 104, 84)]


def read_aam_reference(path: Path) -> tuple[np.ndarray, np.ndarray]:
    beats, downbeats = [], []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not re.match(r"^\d", line):
            continue
        fields = line.split(",")
        beats.append(float(fields[0]))
        if int(float(fields[2])) == 1:
            downbeats.append(float(fields[0]))
    return np.asarray(beats), np.asarray(downbeats)


def read_guitarset_reference(path: Path) -> tuple[np.ndarray, np.ndarray]:
    annotations = json.loads(path.read_text(encoding="utf-8"))["annotations"]
    rows = next(item for item in annotations if item["namespace"] == "beat_position")["data"]
    beats = np.asarray([row["time"] for row in rows])
    downbeats = np.asarray([row["time"] for row in rows if row["value"]["position"] == 1])
    return beats, downbeats


def first_existing(folder: Path, names: tuple[str, ...]) -> Path:
    for name in names:
        if (folder / name).is_dir():
            return folder / name
    raise FileNotFoundError(f"none of {names} in {folder}")


def tracking_jobs(options, scratch: Path) -> list[tuple[str, str, Path, np.ndarray | None, np.ndarray | None]]:
    """(source, name, audio, reference beats, reference downbeats) of every audio to track."""
    jobs = []
    if options.synthetic:
        measures = load_beat_map_measures()
        from zapada.audio.soundfont import render_midi_to_wav

        scratch.mkdir(parents=True, exist_ok=True)
        for piece in synthetic_pieces(measures):
            name = piece.name.replace("/", "-").replace(" ", "-")
            midi_path, wav_path = scratch / f"{name}.mid", scratch / f"{name}.wav"
            measures.write_midi(piece, midi_path)
            render_midi_to_wav(midi_path, wav_path)
            truth = measures.beat_times(piece)
            jobs.append(("synthetic", name, wav_path, truth[:-1], truth[measures.bar_starts(piece)]))
    if options.aam:
        for mix in sorted((options.aam / "mixes").glob("*_mix.flac")):
            song = mix.name.split("_")[0]
            beats, downbeats = read_aam_reference(options.aam / "ann" / f"{song}_beatinfo.arff")
            jobs.append(("aam", song, mix, beats, downbeats))
    if options.guitarset:
        audio_folder = first_existing(options.guitarset, ("audio_mono-mic", "mic"))
        annotation_folder = first_existing(options.guitarset, ("annotation", "ann"))
        for audio in sorted(audio_folder.glob("*_mic.wav")):
            take = audio.name.removesuffix("_mic.wav")
            beats, downbeats = read_guitarset_reference(annotation_folder / f"{take}.jams")
            jobs.append(("guitarset", take, audio, beats, downbeats))
    for index, audio in enumerate(options.audio, start=1):
        jobs.append(("audio", f"audio-{index}", audio, None, None))
    return jobs


def track(options) -> int:
    from omr_tools.beats import beat_activations, load_frame_tracker

    tracker = load_frame_tracker()
    for source, name, audio, beats, downbeats in tracking_jobs(options, options.out / "rendered"):
        target = options.out / source / f"{name}.npz"
        if target.is_file():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        beat, downbeat = beat_activations(tracker, audio)
        reference = {} if beats is None else {"reference_beats": beats, "reference_downbeats": downbeats}
        np.savez(target, beat=beat, downbeat=downbeat, **reference)
        print(f"{source}/{name}: {len(beat)} frames", file=sys.stderr)
    return 0


def peak_picking(beat: np.ndarray, downbeat: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """What the beats step wrote until version 1: the minimal post-processing of Beat This."""
    import torch
    from beat_this.model.postprocessor import Postprocessor

    beats, downbeats = Postprocessor(type="minimal")(torch.from_numpy(beat), torch.from_numpy(downbeat))
    return np.asarray(beats, dtype=np.float64), np.asarray(downbeats, dtype=np.float64)


def through_map(beats: np.ndarray, downbeats: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    beat_map = build_beat_map(list(beats), list(downbeats))
    if beat_map is None:
        return beats, downbeats
    return np.asarray(beat_map.beats), np.asarray(beat_map.downbeats)


def beats_per_bar(beats: np.ndarray, downbeats: np.ndarray) -> list[int]:
    if len(beats) == 0:
        return []
    positions = sorted({int(np.argmin(np.abs(beats - value))) for value in downbeats})
    return [int(value) for value in np.diff(positions)]


def measure(beats: np.ndarray, downbeats: np.ndarray, reference_beats, reference_downbeats) -> dict:
    import mir_eval

    bars = beats_per_bar(beats, downbeats)
    counts = Counter(bars)
    row = {"bars": dict(sorted(counts.items())),
           "regular_bars": counts.most_common(1)[0][1] / len(bars) if bars else 0.0}
    if reference_beats is not None:
        # mir_eval wants strictly increasing times; an annotation can repeat a time
        row["beat_f"] = float(mir_eval.beat.f_measure(np.unique(reference_beats), np.unique(beats)))
        row["downbeat_f"] = float(mir_eval.beat.f_measure(np.unique(reference_downbeats), np.unique(downbeats)))
    return row


def score_file(path: Path) -> dict:
    cached = np.load(path)
    reference_beats = cached.get("reference_beats")
    reference_downbeats = cached.get("reference_downbeats")
    peaks = peak_picking(cached["beat"], cached["downbeat"])
    decoded = decode_beats(cached["beat"], cached["downbeat"])
    decoded_times = (np.asarray(decoded.beats), np.asarray(decoded.downbeats))
    variants = {"peaks": peaks, "peaks+map": through_map(*peaks), "decoded": decoded_times,
                "decoded+map": through_map(*decoded_times)}
    result = {name: measure(*variants[name], reference_beats, reference_downbeats) for name in VARIANTS}
    if reference_beats is not None:
        result["truth"] = measure(reference_beats, reference_downbeats, None, None)
    return result


def summarize(results: dict[str, dict[str, dict]]) -> list[str]:
    lines = ["| source (pieces) | variant | beat F | downbeat F | bars of the usual length | beats per bar |",
             "|---|---|---|---|---|---|"]
    for source in SOURCES:
        rows = {name: result for name, result in results.items() if name.startswith(f"{source}/")}
        if not rows:
            continue
        for variant in VARIANTS:
            values = [row[variant] for row in rows.values()]
            bars = Counter()
            for value in values:
                bars.update({int(length): count for length, count in value["bars"].items()})
            beat_f = (f"{np.mean([value['beat_f'] for value in values]):.3f}" if "beat_f" in values[0] else "")
            downbeat_f = (f"{np.mean([value['downbeat_f'] for value in values]):.3f}"
                          if "downbeat_f" in values[0] else "")
            regular = np.mean([value["regular_bars"] for value in values])
            histogram = ", ".join(f"{length}: {count}" for length, count in sorted(bars.items()))
            lines.append(f"| {source} ({len(rows)}) | {variant} | {beat_f} | {downbeat_f} | {regular:.1%} "
                         f"| {histogram} |")
    return lines


def score(options) -> int:
    results = {f"{path.parent.name}/{path.stem}": score_file(path)
               for path in sorted(options.out.glob("*/*.npz"))}
    print("\n".join(summarize(results)))
    if options.json:
        options.json.write_text(json.dumps(results, indent=1), encoding="utf-8")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Beats and bars of the beats step against annotated music")
    commands = parser.add_subparsers(dest="command", required=True)
    tracking = commands.add_parser("track", help="cache the frame activations of the beat model")
    tracking.add_argument("out", type=Path)
    tracking.add_argument("--synthetic", action="store_true", help="render and track the synthetic pieces")
    tracking.add_argument("--aam", type=Path, help="AAM folder with mixes/ and ann/")
    tracking.add_argument("--guitarset", type=Path, help="GuitarSet folder with its mono mic audio and annotations")
    tracking.add_argument("--audio", type=Path, action="append", default=[], help="an audio file without reference")
    scoring = commands.add_parser("score", help="decode the cache and compare with the references")
    scoring.add_argument("out", type=Path)
    scoring.add_argument("--json", type=Path, help="write every piece's numbers here")
    options = parser.parse_args()
    return track(options) if options.command == "track" else score(options)


if __name__ == "__main__":
    raise SystemExit(main())
