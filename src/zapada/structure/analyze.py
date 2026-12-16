"""Song structure: sections by novelty over the per-bar self-similarity, written to analysis/structure.json.

Runs as a queue job (zapada-studio structure <work-folder> [--replace-edited]). It uses audio.wav and, if they
exist, the chords of analysis/chords.json, the lyrics and the score's tempo map. Contract in docs/formats.md.
"""
from __future__ import annotations

import argparse
import itertools
import json
import sys
import time
from pathlib import Path

import numpy as np

from zapada.chords.document import chord_spans_on_moments, read_chords_file
from zapada.errors import CodedError, run_cli
from zapada.progress import CPU_DEVICE, PlannedStep, ProgressReporter
from zapada.structure.document import (
    REPLACE_EDITED_ARGUMENT,
    Section,
    StructureDocument,
    ensure_edited_structure_can_be_replaced,
    group_letter,
    number_sections,
    write_structure_file,
)
from zapada.structure.features import compute_bar_features, read_audio
from zapada.structure.labeling import SectionBars, group_sections, label_sections, music_distances, normalize_words
from zapada.structure.segmentation import find_boundaries
from zapada.works.stages import STRUCTURE_STAGE
from zapada.works.work import WorkPaths

GROUP = STRUCTURE_STAGE
PLAN = (PlannedStep("read-audio", 1, GROUP), PlannedStep("features", 6, GROUP), PlannedStep("boundaries", 1, GROUP),
        PlannedStep("labels", 1, GROUP))
MIN_MEASURES = 4


def read_measure_times(score_dir: Path) -> np.ndarray:
    """Bar starts from the first readable `<source>.tempo.json` of the score; empty if there is none."""
    for path in sorted(score_dir.glob("*.tempo.json")):
        try:
            times = [float(measure["time"]) for measure in json.loads(path.read_text(encoding="utf-8"))["measures"]]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if len(times) >= MIN_MEASURES:
            return np.array(sorted(times))
    return np.zeros(0)


def read_lyric_words(lyrics_file: Path) -> list[tuple[float, str]]:
    """Each lyrics word with its start time; empty if the work has no lyrics or they cannot be read."""
    if not lyrics_file.is_file():
        return []
    try:
        verses = json.loads(lyrics_file.read_text(encoding="utf-8"))["verses"]
        return [(float(word["start"]), str(word["text"])) for verse in verses for word in verse["words"]]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def chord_of_each_bar(chords_file: Path, bar_times: np.ndarray) -> list[str]:
    """The chord that dominates each bar ("" without a chord); all empty if the work does not have
    analysis/chords.json yet."""
    bar_count = len(bar_times) - 1
    symbols = [""] * bar_count
    if not chords_file.is_file():
        return symbols
    for span in chord_spans_on_moments(read_chords_file(chords_file).general, bar_times.tolist()):
        for bar in range(bar_count):
            if bar_times[bar] >= span.start - 1e-6 and bar_times[bar + 1] <= span.end + 1e-6:
                symbols[bar] = span.symbol
    return symbols


def analyze_structure(paths: WorkPaths, reporter: ProgressReporter) -> StructureDocument:
    reporter.plan(PLAN)
    with reporter.step("read-audio"):
        try:
            samples, duration = read_audio(paths.audio_file)
        except (OSError, RuntimeError, ValueError) as error:
            raise CodedError("structure-failed", f"could not read {paths.audio_file.name}: {error}") from error
    reporter.device("features", CPU_DEVICE)
    with reporter.step("features"):
        bars = compute_bar_features(samples, duration, read_measure_times(paths.score_dir))
    if bars.bar_count < 2:
        raise CodedError("structure-failed", "the audio is too short to have sections")
    with reporter.step("boundaries"):
        edges = find_boundaries(bars.features)
    with reporter.step("labels"):
        sections = [SectionBars(first, last) for first, last in itertools.pairwise(edges)]
        groups = group_sections(music_distances(bars.features, sections,
                                                chord_of_each_bar(paths.chords_file, bars.bar_times)))
        lyric_words = read_lyric_words(paths.lyrics_file)
        words = []
        for section in sections:
            first, last = bars.bar_times[section.first_bar], bars.bar_times[section.end_bar]
            words.append(normalize_words(" ".join(text for start, text in lyric_words if first <= start < last)))
        energy = [float(bars.energy[section.first_bar:section.end_bar].mean()) for section in sections]
        labeled = label_sections(sections, groups, words, energy)
        letters = {group: group_letter(index) for index, group in enumerate(dict.fromkeys(groups))}
        found = [Section(float(bars.bar_times[item.first_bar]), float(bars.bar_times[item.end_bar]), item.label,
                         letters[item.group], 0) for item in labeled]
    return StructureDocument(False, number_sections(found))


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="structure", description="Sections of a work from its audio")
    parser.add_argument("work_dir", type=Path, help="work folder")
    parser.add_argument(REPLACE_EDITED_ARGUMENT, action="store_true", help="pisar secciones corregidas a mano")
    options = parser.parse_args(arguments)
    paths = WorkPaths(options.work_dir.expanduser().resolve())
    ensure_edited_structure_can_be_replaced(paths.structure_file, options.replace_edited)
    started = time.perf_counter()
    document = analyze_structure(paths, ProgressReporter())
    write_structure_file(paths.structure_file, document)
    print(f"Estructura: {len(document.sections)} secciones, {time.perf_counter() - started:.1f} s", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
