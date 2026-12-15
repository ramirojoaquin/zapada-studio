"""Measures the percussion transcription (zapada.transcription.percussion_hits) where the truth is known.

- held-out: clips of every style (scripts/percussion_patterns.py) made only from the HELD_OUT sound sources of
  scripts/percussion_sources.py, never heard in training (with `--tuning`, from the one-shots of the TRAIN sources
  kept out of training for validation instead: the set the rules of the transcription are tuned on). Per instrument
  (lane), the F-measure of its named lane (hits within MATCH_SECONDS), the F-measure with each output lane given to
  the instrument it matches most (lanes without a name count too), the named-hit share (true hits a named hit covers),
  the named precision (named hits on a true hit of their lane) and the lanes per instrument.
- mdb: MDB Drums (Southall et al. 2017, CC BY-NC-SA 4.0, used only to measure), 23 real drum tracks with every
  hit annotated: F-measure of each named kit lane.
- brid: the solo tracks of the BRID_EVALUATION players of BRID (Maia et al. 2018, CC BY 4.0; the other players can
  be trained on), real Brazilian percussion with no hit annotations: per instrument the share of its onsets that
  get a name and the share of those names that suit the instrument.

Usage: python scripts/evaluate-percussion.py <cache folder> <classifier.npz> [--held-out-clips 300]
       [--sources <held-out source,...>] [--tuning [--groove <Groove MIDI Dataset folder>]]
       [--mdb <MDBDrums folder>] [--brid <BRID folder>]
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

for variable in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMBA_NUM_THREADS"):
    os.environ.setdefault(variable, "1")

import librosa
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from percussion_patterns import CLIP_SECONDS, Library, make_clip, split_banks
from percussion_sources import (
    BRID_EVALUATION,
    HELD_OUT,
    LEAKAGE,
    OTHER,
    SAMPLE_RATE,
    SOURCES,
    TRAIN,
    groove_recordings,
    load_bank,
)

from zapada.audio.sound_network import SoundClassifier
from zapada.instruments import percussion_sounds
from zapada.transcription import percussion_hits

MATCH_SECONDS = 0.03
SEED = 2026
MDB_LANES = {"KD": "kick", "SD": "snare", "SDB": "snare", "SDD": "snare", "SDF": "snare", "SDG": "snare",
             "SDNS": "snare", "SST": "side-stick", "CHH": "hihat", "PHH": "hihat", "OHH": "hihat", "RDC": "ride",
             "RDB": "ride", "CRC": "crash", "SPC": "crash", "CHC": "crash", "HIT": "toms", "MHT": "toms",
             "LFT": "toms", "HFT": "toms", "TMB": "tambourine"}
# The lanes that suit each BRID instrument (the cuica has no class: it should stay unnamed).
BRID_LANES = {"Agogo": {"agogo", "cowbell"}, "Caixa": {"snare"}, "Cuica": set(), "Pandeiro": {"tambourine",
              "hand-drum"}, "Reco-reco": {"guiro"}, "Repique": {"toms", "timbales", "hand-drum", "snare"},
              "Shaker": {"shaker", "cabasa"}, "Surdo": {"kick", "toms", "hand-drum", "timpani"},
              "Tamborim": {"hand-drum", "timbales", "snare"}, "Tanta": {"hand-drum", "congas", "toms"}}

CLASSIFIER: SoundClassifier | None = None
LIBRARY: Library | None = None
CLIP_LENGTH = CLIP_SECONDS


def lane_of_class(class_name: str) -> str:
    return percussion_sounds.lane_of_note(percussion_sounds.sound_for(class_name).gm_note).id


def family_lanes() -> dict[str, set[str]]:
    """Each family lane (percussion_sounds.toml, [[family]]) with the lanes of its classes: a family name is right for
    any of them."""
    return {family.id: {lane_of_class(name) for name in family.classes} for family in percussion_sounds.load_families()}


def output_lanes(result: percussion_hits.PercussionLanes) -> dict[str, np.ndarray]:
    lanes: dict[str, list[float]] = defaultdict(list)
    for hit in result.hits:
        lanes[percussion_sounds.lane_of_note(hit.note).id].append(hit.start)
    return {lane: np.array(sorted(starts)) for lane, starts in lanes.items()}


def matched(found: np.ndarray, truth: np.ndarray) -> int:
    """How many of `truth` have one of `found` within MATCH_SECONDS, each found hit used once."""
    used = np.zeros(len(found), dtype=bool)
    count = 0
    for time in truth:
        candidates = np.flatnonzero(~used & (np.abs(found - time) <= MATCH_SECONDS))
        if candidates.size:
            used[candidates[np.argmin(np.abs(found[candidates] - time))]] = True
            count += 1
    return count


def covered(times: np.ndarray, others: np.ndarray) -> np.ndarray:
    """Which of `times` have one of `others` within MATCH_SECONDS."""
    if not len(others):
        return np.zeros(len(times), dtype=bool)
    return np.array([np.abs(others - time).min() <= MATCH_SECONDS for time in times])


def f_measure(right: int, found: int, truth: int) -> float:
    return 2 * right / (found + truth) if found + truth else 1.0


def set_globals(classifier_path: Path, library: Library | None, clip_seconds: float = CLIP_SECONDS) -> None:
    global CLASSIFIER, LIBRARY, CLIP_LENGTH
    CLIP_LENGTH = clip_seconds
    CLASSIFIER = SoundClassifier.from_file(classifier_path, percussion_sounds.sound_classes())
    LIBRARY = library


def held_out_clip(seed: int) -> dict:
    """The counts of one held-out clip: per true lane (instrument) its hits, those its named lane gets right, those the
    output lanes given to it get right, how many named hits cover it; and per named output lane its hits and those
    right."""
    clip = make_clip(LIBRARY, np.random.default_rng([SEED, seed]), CLIP_LENGTH)
    return clip_counts(clip.events, output_lanes(percussion_hits.transcribe_percussion(clip.audio, SAMPLE_RATE,
                                                                                       CLASSIFIER)))


def clip_counts(events: list[tuple[float, str]], found: dict[str, np.ndarray]) -> dict:
    """`held_out_clip`'s counts for a clip with these true `events` (time, label) and these output lanes."""
    families = family_lanes()
    truth: dict[str, list[float]] = defaultdict(list)
    for time, label in events:
        if label == LEAKAGE:
            continue
        name = label.split("|")[0]
        lane = OTHER if name == OTHER else lane_of_class(name)
        truth[lane].append(time)
    truth_times = {lane: np.array(sorted(times)) for lane, times in truth.items()}
    alternatives = defaultdict(set)
    for _time, label in events:
        if "|" in label:
            for name in label.split("|"):
                alternatives[lane_of_class(label.split("|")[0])].add(lane_of_class(name))
    named_times = np.sort(np.concatenate([times for lane, times in found.items()
                                          if not lane.startswith(percussion_sounds.UNKNOWN_LANE_PREFIX)] or
                                         [np.zeros(0)]))
    all_times = np.sort(np.concatenate(list(found.values()) or [np.zeros(0)]))
    counts: dict = {"lanes": {}, "named": {}, "instruments": len(truth_times), "output_lanes": len(found),
                    "output_hits": len(all_times), "named_hits": len(named_times)}
    owner = {}
    for lane, times in found.items():
        scores = {true: matched(times, true_times) for true, true_times in truth_times.items()}
        owner[lane] = max(scores, key=scores.get) if scores and max(scores.values()) > 0 else None
    for true, true_times in truth_times.items():
        accepted = ({true} | alternatives.get(true, set())
                    | {family for family, members in families.items() if true in members})
        own = np.sort(np.concatenate([found[lane] for lane in found if lane in accepted] or [np.zeros(0)]))
        given = np.sort(np.concatenate([found[lane] for lane in found if owner[lane] == true] or [np.zeros(0)]))
        counts["lanes"][true] = {"truth": len(true_times), "named_found": len(own),
                                 "named_right": matched(own, true_times), "oracle_found": len(given),
                                 "oracle_right": matched(given, true_times),
                                 "named_cover": int(covered(true_times, named_times).sum()),
                                 "any_cover": int(covered(true_times, all_times).sum()),
                                 "output_lanes": sum(1 for lane in found if owner[lane] == true)}
    for lane, times in found.items():
        if lane.startswith(percussion_sounds.UNKNOWN_LANE_PREFIX):
            continue
        sources = [true for true in truth_times if lane == true or lane in alternatives.get(true, set())
                   or true in families.get(lane, set())]
        right = covered(times, np.concatenate([truth_times[true] for true in sources] or [np.zeros(0)]))
        counts["named"][lane] = {"found": len(times), "right": int(right.sum())}
    return counts


def evaluate_held_out(arguments) -> None:
    if arguments.tuning:
        _, validation = split_banks([load_bank(source, arguments.cache) for source in SOURCES if source.role == TRAIN])
        library = Library(validation,
                          groove_recordings(arguments.groove, "validation") if arguments.groove else None)
    else:
        library = Library([load_bank(source, arguments.cache) for source in SOURCES if source.role == HELD_OUT
                           and (not arguments.sources or source.name in arguments.sources.split(","))])
    with ProcessPoolExecutor(arguments.workers, initializer=set_globals,
                             initargs=(arguments.classifier, library, arguments.clip_seconds)) as pool:
        clips = list(pool.map(held_out_clip, range(arguments.held_out_clips), chunksize=4))
    totals: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    named_totals: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for clip in clips:
        for lane, values in clip["lanes"].items():
            for key, value in values.items():
                totals[lane][key] += value
            totals[lane]["clips"] += 1
        for lane, values in clip["named"].items():
            for key, value in values.items():
                named_totals[lane][key] += value
    classed = {lane: values for lane, values in totals.items() if lane != OTHER}
    truth = sum(values["truth"] for values in classed.values())
    cover = sum(values["named_cover"] for values in classed.values())
    named_found = sum(values["found"] for values in named_totals.values())
    named_right = sum(values["right"] for values in named_totals.values())
    lanes_per = sum(clip["output_lanes"] for clip in clips) / sum(clip["instruments"] for clip in clips)
    any_cover = sum(values["any_cover"] for values in classed.values())
    output_named = sum(clip["named_hits"] for clip in clips) / max(1, sum(clip["output_hits"] for clip in clips))
    print(f"held-out: {len(clips)} clips, found {any_cover / truth:.1%} of the true hits, "
          f"{output_named:.1%} of the output hits in named lanes")
    print(f"held-out: {len(clips)} clips, named-hit share {cover / truth:.1%}, named precision "
          f"{named_right / max(1, named_found):.1%}, lanes per instrument {lanes_per:.2f}, family names "
          f"{sum(named_totals[lane]['found'] for lane in family_lanes()) / max(1, named_found):.1%} of the named")
    print("lane          hits  F named  F oracle  lanes/inst  named prec")
    named_f, oracle_f = [], []
    for lane in sorted(totals):
        values = totals[lane]
        f_named = f_measure(values["named_right"], values["named_found"], values["truth"])
        f_oracle = f_measure(values["oracle_right"], values["oracle_found"], values["truth"])
        precision = named_totals[lane]["right"] / named_totals[lane]["found"] if named_totals[lane]["found"] else 0
        if lane != OTHER:
            named_f.append(f_named)
            oracle_f.append(f_oracle)
        print(f"{lane:12} {values['truth']:6} {f_named:8.3f} {f_oracle:9.3f} "
              f"{values['output_lanes'] / values['clips']:11.2f} {precision:10.1%}")
    print(f"mean F named {np.mean(named_f):.3f}, mean F oracle {np.mean(oracle_f):.3f}")


def mdb_track(path: Path, annotations: Path) -> tuple[dict[str, tuple[int, int, int]], dict[str, dict[str, int]]]:
    """Per lane, (right, found, true) hits of a MDB track; and per true lane, the output lanes its hits fall in."""
    samples, rate = librosa.load(path, sr=SAMPLE_RATE, mono=True)
    found = output_lanes(percussion_hits.transcribe_percussion(samples, rate, CLASSIFIER))
    truth: dict[str, list[float]] = defaultdict(list)
    for line in annotations.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] in MDB_LANES:
            truth[MDB_LANES[parts[1]]].append(float(parts[0]))
    families = family_lanes()
    lanes = set(truth) | {lane for lane in found if not lane.startswith(percussion_sounds.UNKNOWN_LANE_PREFIX)
                          and lane not in families}
    # A lane's hits with those of the family lanes it belongs to: a family name is right for it.
    given = {lane: np.sort(np.concatenate([found[other] for other in found
                                           if other == lane or lane in families.get(other, set())] or [np.zeros(0)]))
             for lane in lanes}
    scores = {lane: (matched(given[lane], np.array(truth.get(lane, []))), len(given[lane]), len(truth.get(lane, [])))
              for lane in lanes}
    grouped: dict[str, list[np.ndarray]] = defaultdict(list)
    for other, other_times in found.items():
        grouped["unnamed" if other.startswith(percussion_sounds.UNKNOWN_LANE_PREFIX) else other].append(other_times)
    landing = {lane: {name: int(covered(np.array(times), np.concatenate(parts)).sum())
                      for name, parts in grouped.items()} for lane, times in truth.items()}
    return scores, landing


def evaluate_mdb(arguments) -> None:
    tracks = sorted((arguments.mdb / "audio" / "drum_only").glob("*.wav"))
    annotation_of = {re.sub(r"_subclass$", "", path.stem): path for path in
                     (arguments.mdb / "annotations" / "subclass").glob("*_subclass.txt")}
    pairs = [(track, annotation_of[re.sub(r"_Drum$", "", track.stem)]) for track in tracks]
    with ProcessPoolExecutor(arguments.workers, initializer=set_globals, initargs=(arguments.classifier, None)) as pool:
        results = list(pool.map(mdb_track, *zip(*pairs, strict=True)))
    totals: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    landings: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for scores, landing in results:
        for lane, values in scores.items():
            totals[lane] = [total + value for total, value in zip(totals[lane], values, strict=True)]
        for lane, counts in landing.items():
            for other, count in counts.items():
                landings[lane][other] += count
    print(f"mdb: {len(results)} tracks")
    print("lane          hits  found  F      where its hits land")
    for lane, (right, found, truth) in sorted(totals.items(), key=lambda item: -item[1][2]):
        top = sorted(((count, other) for other, count in landings[lane].items()), reverse=True)[:3]
        print(f"{lane:12} {truth:6} {found:6} {f_measure(right, found, truth):.3f}  "
              + ", ".join(f"{other} {count / max(1, truth):.0%}" for count, other in top))


def brid_track(path: Path) -> tuple[str, dict[str, int]]:
    """The instrument of a BRID solo track and the hits of each of its output lanes."""
    samples, rate = librosa.load(path, sr=SAMPLE_RATE, mono=True)
    found = output_lanes(percussion_hits.transcribe_percussion(samples, rate, CLASSIFIER))
    return path.parent.name, {lane: len(times) for lane, times in found.items()}


def evaluate_brid(arguments) -> None:
    tracks = sorted(path for number in BRID_EVALUATION
                    for path in (arguments.brid / "Data" / "Solo Tracks" / f"Instrumentalist #{number}").glob("*/*.wav")
                    if not path.name.startswith("."))
    with ProcessPoolExecutor(arguments.workers, initializer=set_globals, initargs=(arguments.classifier, None)) as pool:
        results = list(pool.map(brid_track, tracks))
    by_instrument: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for instrument, lanes in results:
        for lane, count in lanes.items():
            lane_name = "unnamed" if lane.startswith(percussion_sounds.UNKNOWN_LANE_PREFIX) else lane
            by_instrument[instrument][lane_name] += count
    print(f"brid: {len(results)} solo tracks")
    print("instrument   hits  named  suiting  most named as")
    for instrument, lanes in sorted(by_instrument.items()):
        total = sum(lanes.values())
        named = total - lanes.get("unnamed", 0)
        families = family_lanes()
        suiting = sum(count for lane, count in lanes.items() if lane in BRID_LANES[instrument]
                      or families.get(lane, set()) & set(BRID_LANES[instrument]))
        names = sorted(((count, lane) for lane, count in lanes.items() if lane != "unnamed"), reverse=True)[:3]
        print(f"{instrument:11} {total:6} {named / max(1, total):6.1%} {suiting / max(1, named):8.1%}  "
              + ", ".join(f"{lane} {count / max(1, named):.0%}" for count, lane in names))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("cache", type=Path)
    parser.add_argument("classifier", type=Path)
    parser.add_argument("--held-out-clips", type=int, default=300)
    parser.add_argument("--clip-seconds", type=float, default=CLIP_SECONDS)
    parser.add_argument("--tuning", action="store_true")
    parser.add_argument("--sources", help="only these held-out sources (comma separated)")
    parser.add_argument("--groove", type=Path, help="with --tuning, the Groove MIDI Dataset folder")
    parser.add_argument("--mdb", type=Path)
    parser.add_argument("--brid", type=Path)
    parser.add_argument("--workers", type=int, default=16)
    arguments = parser.parse_args()
    if arguments.held_out_clips:
        evaluate_held_out(arguments)
    if arguments.mdb:
        evaluate_mdb(arguments)
    if arguments.brid:
        evaluate_brid(arguments)


if __name__ == "__main__":
    main()
