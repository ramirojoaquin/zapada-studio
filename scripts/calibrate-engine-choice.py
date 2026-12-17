"""Calibrates the weights of the automatic engine choice (zapada.transcription.engine_choice) on annotated sets.

The chooser scores each engine's notes against the track's own audio, without reference notes. Here the same scores
are computed on tracks that do have hand-annotated notes, and the weights are tuned so the engine with the best score
is the one with the best note F1 (mir_eval, onsets within 50 ms, pitch within 50 cents, offsets ignored).

The set (docs/app.md, "Automatic engine choice"), all of it with a license that allows it:
- URMP (CC0 1.0): each instrument recorded apart, with its notes. Used 3 ways: the clean track (`clean`), the track
  with the other instruments of its piece 15 dB below (`bleed`, what a separation leaves) and the separated tracks of
  the app's own separation of the piece's mix that hold one part almost alone (`separated`). The weights are fit on
  `clean` and `bleed`, each family weighing the same; `separated` (few: the separation keeps a family together) only
  checks them. 2 folds by piece measure the fit on pieces it did not see.
- vocadito (CC-BY-4.0): solo voices, clean.

Commands (each one resumes where it stopped; everything goes under <folder>):
  mixes <urmp> <folder>                      the mix of each URMP piece (sum of its tracks, peak at -1 dBFS)
  separate <folder> [--gpu-lock file]        fetch, separate-stems, curate-stems and separate-others over each mix
                                             of 2 or more different instruments
  items <urmp> <vocadito> <folder>           the tracks to measure, with their sheet, family and reference notes
  transcribe <folder> [--jobs N] [--gpu-lock file]
                                             each item through the transcribe-track stage (every candidate engine
                                             of its sheet) and the note F1 of each engine at sensitivity 0
  fit <folder> [--output file]               scores, note F1, the tuned weights and the table before and after

Usage: uv run python scripts/calibrate-engine-choice.py <command> ...
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from functools import partial
from pathlib import Path

import numpy as np
import soundfile

# URMP instrument code: family and catalog sheet (the sheet the person would give the track).
URMP_SHEETS = {"vn": ("bowed", "violin"), "va": ("bowed", "viola"), "vc": ("bowed", "cello"),
               "db": ("bowed", "double-bass"), "fl": ("woodwind", "flute"), "ob": ("woodwind", "oboe"),
               "cl": ("woodwind", "clarinet-bb"), "bn": ("woodwind", "bassoon"), "sax": ("woodwind", "alto-sax"),
               "tpt": ("brass", "trumpet-bb"), "hn": ("brass", "french-horn"), "tbn": ("brass", "trombone-tenor"),
               "tba": ("brass", "tuba")}
MIX_PEAK = 10 ** (-1 / 20)
MIX_RATE = 44100
SEPARATION = ("separate-stems", "curate-stems", "separate-others")
GPU_STAGES = {"separate-stems", "separate-others"}


def urmp_parts(piece: Path) -> list[dict]:
    parts = []
    for audio in sorted(piece.glob("AuSep_*.wav")):
        match = re.fullmatch(r"AuSep_(\d+)_([a-z]+)_(.+)\.wav", audio.name)
        if match is None or match.group(2) not in URMP_SHEETS:
            continue
        notes = audio.with_name(f"Notes_{match.group(1)}_{match.group(2)}_{match.group(3)}.txt")
        parts.append({"index": int(match.group(1)), "code": match.group(2), "audio": str(audio),
                      "notes": str(notes)})
    return parts


def read_mono(path: Path, rate: int | None = None) -> tuple[np.ndarray, int]:
    import soxr

    audio, source_rate = soundfile.read(str(path), always_2d=True, dtype="float32")
    mono = audio.mean(axis=1)
    if rate is not None and source_rate != rate:
        return soxr.resample(mono, source_rate, rate).astype(np.float32), rate
    return mono, source_rate


def command_mixes(parsed: argparse.Namespace) -> int:
    for piece in sorted(path for path in parsed.urmp.iterdir() if path.is_dir()):
        parts = urmp_parts(piece)
        folder = parsed.folder / "urmp" / piece.name
        if len(parts) < 2 or (folder / "parts.json").is_file():
            continue
        folder.mkdir(parents=True, exist_ok=True)
        tracks = [read_mono(Path(part["audio"]), MIX_RATE)[0] for part in parts]
        length = max(len(track) for track in tracks)
        mix = np.zeros(length, np.float32)
        for track in tracks:
            mix[:len(track)] += track
        mix *= MIX_PEAK / max(float(np.abs(mix).max()), 1e-9)
        soundfile.write(str(folder / "mix.wav"), mix, MIX_RATE, subtype="PCM_16")
        (folder / "parts.json").write_text(json.dumps({"piece": piece.name, "parts": parts}, indent=1) + "\n",
                                           encoding="utf-8")
        print(piece.name, len(parts), "parts", flush=True)
    return 0


def run_stage(arguments: list[str], gpu_lock: Path | None, log: Path) -> float:
    """Runs `zapada-studio <arguments>` and returns its seconds; GPU stages wait for the lock."""
    command = [sys.executable, "-m", "zapada", *arguments]
    if arguments[0] in GPU_STAGES and gpu_lock is not None:
        command = ["flock", str(gpu_lock), *command]
    started = time.monotonic()
    with log.open("a", encoding="utf-8") as output:
        output.write(f"$ {' '.join(command)}\n")
        output.flush()
        result = subprocess.run(command, stdout=output, stderr=subprocess.STDOUT, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"{arguments[0]} failed ({result.returncode}), see {log}")
    return time.monotonic() - started


def distinct_codes(folder: Path) -> int:
    parts = json.loads((folder / "parts.json").read_text(encoding="utf-8"))["parts"]
    return len({part["code"] for part in parts})


def command_separate(parsed: argparse.Namespace) -> int:
    """Separates the pieces with 2 or more different instruments, those with the most first (a piece of one instrument
    gives heads that hold all its parts, which match none)."""
    folders = sorted((path.parent for path in (parsed.folder / "urmp").glob("*/parts.json")),
                     key=lambda folder: (-distinct_codes(folder), folder.name))
    for folder in folders:
        if (folder / "times.json").is_file() or distinct_codes(folder) < 2:
            continue
        work = folder / "work"
        shutil.rmtree(work, ignore_errors=True)
        log = folder / "stages.log"
        try:
            times = {"fetch": round(run_stage(["fetch", str(folder / "mix.wav"), str(work), "--title", folder.name,
                                               "--audio-only", "--no-lyrics"], parsed.gpu_lock, log), 1)}
            for stage in SEPARATION:
                times[stage] = round(run_stage([stage, str(work)], parsed.gpu_lock, log), 1)
        except (RuntimeError, OSError) as error:
            print(json.dumps({"piece": folder.name, "error": str(error)}), flush=True)
            continue
        (folder / "times.json").write_text(json.dumps(times) + "\n", encoding="utf-8")
        print(json.dumps({"piece": folder.name, "times": times}), flush=True)
    return 0


# --- Items: the tracks to measure ------------------------------------------------------------------------------------

BLEED_DB = -15.0
# A separated head is matched to the part that explains most of its magnitude (min of both spectrograms over the
# head's), and kept only when it holds that part almost alone.
MATCH_SHARE = 0.8
OTHER_SHARE = 0.3
# ...and holds a fair part of it (the overlap over the part's own magnitude; the separation loses some).
MATCH_RECALL = 0.3
MATCH_RATE = 22050
MATCH_HOP = 512
CLEAN_TRACK = "other"
REST_TRACK = "guitar"


def rms_dbfs(samples: np.ndarray) -> float:
    return float(20 * np.log10(max(float(np.sqrt(np.mean(np.square(samples)))), 1e-9)))


def write_mini_work(root: Path, track: np.ndarray, rest: np.ndarray | None, mix: np.ndarray | None,
                    title: str) -> None:
    """A work with the track as `other` and, when there is one, the rest of its piece as `guitar` and the piece's mix
    as audio.wav: two sounding tracks, so `other` is not read from the mix as a solo instrument."""
    from zapada.files import write_json_atomically
    from zapada.separation.stems import StemEntry, StemsManifest, write_manifest
    from zapada.works.fetch import build_work_document
    from zapada.works.media import MediaKind
    from zapada.works.work import WorkPaths

    shutil.rmtree(root, ignore_errors=True)
    paths = WorkPaths(root)
    paths.stems_dir.mkdir(parents=True, exist_ok=True)
    probe = {"duration": len(track) / MIX_RATE, "fps": 0.0, "width": 0, "height": 0}
    write_json_atomically(paths.work_file, build_work_document(title, title, "", "", probe, None,
                                                               kind=MediaKind.AUDIO, original="Video/original.flac"))
    entries = []
    for name, samples in ((CLEAN_TRACK, track), (REST_TRACK, rest)):
        if samples is None:
            continue
        soundfile.write(str(paths.stems_dir / f"{name}.flac"), samples, MIX_RATE)
        entries.append(StemEntry(name, f"{name}.flac", "calibration", rms_dbfs(samples)))
    write_manifest(paths.stems_manifest_file, StemsManifest(sample_rate=MIX_RATE, stems=entries))
    if mix is not None:
        paths.audio_file.parent.mkdir(parents=True, exist_ok=True)
        soundfile.write(str(paths.audio_file), mix, MIX_RATE, subtype="PCM_16")


def padded(tracks: list[np.ndarray]) -> list[np.ndarray]:
    length = max(len(track) for track in tracks)
    return [np.pad(track, (0, length - len(track))) for track in tracks]


def magnitude(samples: np.ndarray) -> np.ndarray:
    import librosa

    return np.abs(librosa.stft(samples, n_fft=2048, hop_length=MATCH_HOP))


def match_heads(folder: Path, parts: list[dict]) -> list[dict]:
    """The separated tracks of the piece's work (stems.json tracks and curated units) that hold one part almost alone,
    with that part."""
    from zapada.separation import stems
    from zapada.separation.curated_tracks import read_current_curated_tracks
    from zapada.works.work import WorkPaths

    paths = WorkPaths(folder / "work")
    manifest = stems.read_manifest_or_none(paths.stems_manifest_file)
    if manifest is None:
        return []
    files = {entry.name: paths.stems_dir / entry.file for entry in manifest.stems}
    curated = read_current_curated_tracks(paths.curation_file)
    if curated is not None:
        files |= {unit.key: paths.stems_dir / unit.file for unit in curated.units if unit.file}
    references = padded([read_mono(Path(part["audio"]), MATCH_RATE)[0] for part in parts])
    # The parts as they sit in the mix the separation heard (`mixes` scaled their sum to MIX_PEAK).
    gain = MIX_PEAK / max(float(np.abs(sum(references)).max()), 1e-9)
    part_magnitudes = [magnitude(samples * gain) for samples in references]
    matches = []
    for key, path in sorted(files.items()):
        if not path.is_file():
            continue
        head = read_mono(path, MATCH_RATE)[0]
        head = np.pad(head, (0, max(0, len(references[0]) - len(head))))[:len(references[0])]
        head_magnitude = magnitude(head)
        total = float(head_magnitude.sum())
        if total <= 0:
            continue
        overlaps = [float(np.minimum(head_magnitude, part).sum()) for part in part_magnitudes]
        shares = [overlap / total for overlap in overlaps]
        order = np.argsort(shares)[::-1]
        best, second = shares[order[0]], (shares[order[1]] if len(shares) > 1 else 0.0)
        recall = overlaps[order[0]] / max(float(part_magnitudes[order[0]].sum()), 1e-9)
        if best >= MATCH_SHARE and second <= OTHER_SHARE and recall >= MATCH_RECALL:
            matches.append({"track": key, "part": int(order[0]), "share": round(best, 3),
                            "other_share": round(second, 3), "recall": round(recall, 3)})
    return matches


def has_work(root: Path) -> bool:
    from zapada.works.work import WorkPaths

    return WorkPaths(root).work_file.is_file()


def command_items(parsed: argparse.Namespace) -> int:
    folder = parsed.folder.resolve()
    items = []
    for parts_file in sorted((folder / "urmp").glob("*/parts.json")):
        piece = json.loads(parts_file.read_text(encoding="utf-8"))
        parts = piece["parts"]
        tracks = padded([read_mono(Path(part["audio"]), MIX_RATE)[0] for part in parts])
        mix, _ = read_mono(parts_file.parent / "mix.wav", MIX_RATE)
        mix = np.pad(mix, (0, max(0, len(tracks[0]) - len(mix))))[:len(tracks[0])]
        for index, part in enumerate(parts):
            family, sheet = URMP_SHEETS[part["code"]]
            rest = sum(track for other, track in enumerate(tracks) if other != index)
            base = {"set": "urmp", "piece": piece["piece"], "sheet": sheet, "family": family,
                    "reference": part["notes"], "reference_format": "tabs"}
            for condition, track in (("clean", tracks[index]),
                                     ("bleed", tracks[index] + rest * 10 ** (BLEED_DB / 20))):
                item_id = f"urmp-{piece['piece']}-{part['index']}-{condition}"
                work = folder / "items" / item_id
                if not has_work(work) or parsed.rebuild:
                    write_mini_work(work, track.astype(np.float32), rest.astype(np.float32), mix, item_id)
                items.append({**base, "id": item_id, "condition": condition, "work": str(work),
                              "track": CLEAN_TRACK})
        if (parts_file.parent / "times.json").is_file():
            for match in match_heads(parts_file.parent, parts):
                part = parts[match["part"]]
                family, sheet = URMP_SHEETS[part["code"]]
                items.append({"set": "urmp", "piece": piece["piece"], "sheet": sheet, "family": family,
                              "reference": part["notes"], "reference_format": "tabs",
                              "id": f"urmp-{piece['piece']}-{part['index']}-separated-"
                                    f"{match['track'].replace('/', '_')}",
                              "condition": "separated", "work": str(parts_file.parent / "work"),
                              "track": match["track"], "share": match["share"]})
        print(piece["piece"], len(items), flush=True)
    for notes in sorted((parsed.vocadito.resolve() / "Annotations" / "Notes").glob("vocadito_*_notesA1.csv")):
        number = notes.name.split("_")[1]
        audio = parsed.vocadito.resolve() / "Audio" / f"vocadito_{number}.wav"
        item_id = f"vocadito-{number}"
        work = folder / "items" / item_id
        if not has_work(work) or parsed.rebuild:
            write_mini_work(work, read_mono(audio, MIX_RATE)[0], None, None, item_id)
        items.append({"set": "vocadito", "piece": item_id, "sheet": "tenor", "family": "voice",
                      "reference": str(notes), "reference_format": "commas", "id": item_id, "condition": "clean",
                      "work": str(work), "track": CLEAN_TRACK})
    (folder / "items.json").write_text(json.dumps(items, indent=1) + "\n", encoding="utf-8")
    counts: dict[str, int] = {}
    for item in items:
        counts[item["condition"]] = counts.get(item["condition"], 0) + 1
    print(json.dumps(counts), flush=True)
    return 0


# --- Transcribe: each item through the stage, and the note F1 of every engine it ran ---------------------------------

GPU_LOCK: Path | None = None


def locked_note_engine(request, reporter):
    """The app's note engine; YourMT3 waits for the shared GPU lock (the separations of other works hold it too)."""
    import fcntl

    from zapada.transcription.track_notes import ENGINE_RESOURCES
    from zapada.transcription.track_transcription import run_note_engine
    from zapada.works.stages import Resource

    if GPU_LOCK is None or ENGINE_RESOURCES.get(request.engine) != Resource.GPU:
        return run_note_engine(request, reporter)
    with GPU_LOCK.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            return run_note_engine(request, reporter)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def read_reference(item: dict) -> tuple[np.ndarray, np.ndarray]:
    """Intervals (s) and pitches (Hz) of the annotated notes: rows of onset, Hz and duration."""
    separator = "," if item["reference_format"] == "commas" else None
    rows = []
    for line in Path(item["reference"]).read_text(encoding="utf-8").splitlines():
        values = line.split(separator)
        if len(values) == 3:
            onset, hz, duration = map(float, values)
            rows.append((onset, onset + duration, hz))
    table = np.array(rows, dtype=float).reshape(-1, 3)
    return table[:, :2], table[:, 2]


def note_f1(reference: tuple[np.ndarray, np.ndarray], notes: list[dict]) -> dict:
    import mir_eval

    intervals = np.array([[note["start"], max(note["end"], note["start"] + 0.01)] for note in notes]).reshape(-1, 2)
    pitches = np.array([440.0 * 2 ** ((note["pitch"] - 69) / 12) for note in notes])
    if len(notes) == 0:
        return {"f1": 0.0, "precision": 0.0, "recall": 0.0, "notes": 0}
    precision, recall, f1, _ = mir_eval.transcription.precision_recall_f1_overlap(
        reference[0], reference[1], intervals, pitches, offset_ratio=None)
    return {"f1": round(f1, 4), "precision": round(precision, 4), "recall": round(recall, 4), "notes": len(notes)}


def transcribe_item(item: dict, results: Path, gpu_lock: Path | None) -> dict:
    global GPU_LOCK
    import io

    from zapada.progress import ProgressReporter
    from zapada.transcription.note_choices import apply_note_choice
    from zapada.transcription.track_notes import read_tracks_manifest, track_source
    from zapada.transcription.track_transcription import transcribe_track
    from zapada.works.work import WorkPaths

    GPU_LOCK = gpu_lock
    started = time.monotonic()
    paths = WorkPaths(Path(item["work"]))
    entry = transcribe_track(paths.root, item["track"], item["sheet"], ProgressReporter(io.StringIO()),
                             locked_note_engine)
    reference = read_reference(item)
    measures = {}
    for engine in entry.get("candidates", {}):
        apply_note_choice(paths, item["track"], engine, 0)
        notes = json.loads(paths.notes_file(track_source(item["track"])).read_text(encoding="utf-8"))["notes"]
        measures[engine] = note_f1(reference, notes)
    apply_note_choice(paths, item["track"], entry["engine"], 0)
    record = {"id": item["id"], "recommended": entry.get("recommended_engine"), "scores": entry.get("engine_scores"),
              "measures": measures, "seconds": round(time.monotonic() - started, 1),
              "engine_seconds": {engine: candidate.get("seconds") for engine, candidate
                                 in read_tracks_manifest(paths)["tracks"][item["track"]].get("candidates", {}).items()}}
    (results / f"{item['id']}.json").write_text(json.dumps(record) + "\n", encoding="utf-8")
    return record


def command_transcribe(parsed: argparse.Namespace) -> int:
    from concurrent.futures import ProcessPoolExecutor, as_completed

    items = json.loads((parsed.folder / "items.json").read_text(encoding="utf-8"))
    results = parsed.folder / "results"
    results.mkdir(exist_ok=True)
    pending = [item for item in items if not (results / f"{item['id']}.json").is_file()
               and (parsed.only is None or parsed.only in item["id"])]
    print(f"{len(pending)} items to transcribe", flush=True)
    started = time.monotonic()
    with ProcessPoolExecutor(parsed.jobs) as pool:
        futures = {pool.submit(transcribe_item, item, results, parsed.gpu_lock): item for item in pending}
        for done, future in enumerate(as_completed(futures), 1):
            item = futures[future]
            try:
                record = future.result()
                summary = {engine: measure["f1"] for engine, measure in record["measures"].items()}
                print(json.dumps({"n": done, "id": item["id"], "f1": summary, "chosen": record["recommended"],
                                  "seconds": record["seconds"]}), flush=True)
            except Exception as error:  # one item failing is reported and the rest go on
                print(json.dumps({"n": done, "id": item["id"], "error": repr(error)}), flush=True)
    print(f"done in {time.monotonic() - started:.0f} s", flush=True)
    return 0


# --- Fit: the weights whose best score picks the engine with the best note F1 -----------------------------------------

COMPONENTS = ("coverage", "pitch_precision", "onset_f1", "spectral_support")
GRID_STEPS = np.arange(0.0, 1.0001, 0.05)
SILENCE_WEIGHTS = (0.0, 0.5, 1.0, 1.5, 2.0)
# A tie-break, not a second rule: the margin stays small (the score must decide, not the prior).
TIE_MARGINS = (0.0, 0.01, 0.02, 0.03)


def load_cases(folder: Path) -> list[dict]:
    """The items with 2 or more scored engines: their sheet's prior, each engine's components and note F1."""
    from zapada.transcription.track_notes import engine_candidates
    from zapada.transcription.track_transcription import transcription_profile

    items = {item["id"]: item for item in json.loads((folder / "items.json").read_text(encoding="utf-8"))}
    cases = []
    for path in sorted((folder / "results").glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        item = items.get(record["id"])
        scores = record.get("scores") or {}
        engines = [engine for engine in scores if engine in record["measures"]]
        if item is None or len(engines) < 2:
            continue
        components = {}
        for engine in engines:
            score = scores[engine]
            onset_f1 = (2 * score["onset_precision"] * score["onset_recall"]
                        / max(score["onset_precision"] + score["onset_recall"], 1e-9))
            components[engine] = [score["coverage"], score["pitch_precision"], onset_f1, score["spectral_support"],
                                  score["silence"]]
        cases.append({"id": item["id"], "piece": item["piece"], "condition": item["condition"],
                      "family": item["family"], "sheet": item["sheet"],
                      "prior": engine_candidates(transcription_profile(item["sheet"])), "engines": engines,
                      "components": components, "f1": {engine: record["measures"][engine]["f1"] for engine in engines},
                      "stored": {engine: scores[engine]["score"] for engine in engines}})
    return cases


def choose(case: dict, weights: np.ndarray, silence: float, margin: float) -> str:
    from zapada.transcription.engine_choice import choose_engine

    scores = {engine: float(np.dot(weights, values[:4]) - silence * values[4])
              for engine, values in case["components"].items()}
    return choose_engine(scores, case["prior"], margin)


def mean_f1(cases: list[dict], pick) -> float:
    """The mean note F1 of the picked engine, each condition of each family weighing the same."""
    groups: dict[tuple[str, str], list[float]] = {}
    for case in cases:
        groups.setdefault((case["family"], case["condition"]), []).append(case["f1"][pick(case)])
    return float(np.mean([np.mean(values) for values in groups.values()])) if groups else 0.0


def weight_grid():
    for coverage in GRID_STEPS:
        for pitch in GRID_STEPS:
            for onset in GRID_STEPS:
                spectral = 1.0 - coverage - pitch - onset
                if spectral < -1e-9:
                    continue
                yield np.array([coverage, pitch, onset, max(0.0, spectral)])


# The conditions the weights are fit on. The separated heads that hold one URMP part alone are few (the separation
# keeps a family together), so they only check the result: each would weigh as much as a whole family.
FIT_CONDITIONS = ("clean", "bleed")


def fit_weights(cases: list[dict]) -> tuple[np.ndarray, float, float, float]:
    cases = [case for case in cases if case["condition"] in FIT_CONDITIONS]
    best = (None, 0.0, 0.0, -1.0)
    for weights in weight_grid():
        for silence in SILENCE_WEIGHTS:
            for margin in TIE_MARGINS:
                value = mean_f1(cases, partial(choose, weights=weights, silence=silence, margin=margin))
                if value > best[3] + 1e-9:
                    best = (weights, silence, margin, value)
    return best


def prior_engine(case: dict) -> str:
    """What the old per-family table ran: the first of the sheet's candidates."""
    return case["prior"][0] if case["prior"][0] in case["engines"] else case["engines"][0]


def command_fit(parsed: argparse.Namespace) -> int:
    from zapada.transcription.engine_choice import TIE_MARGIN, WEIGHTS

    cases = load_cases(parsed.folder)
    current = np.array([WEIGHTS.coverage, WEIGHTS.pitch_precision, WEIGHTS.onset_f1, WEIGHTS.spectral_support])
    pieces = sorted({case["piece"] for case in cases})
    # 2 folds by piece: weights fit on one half are measured on the other, so the gain is not the fit's own.
    folds = [set(pieces[0::2]), set(pieces[1::2])]
    held_out = []
    for fold in folds:
        train = [case for case in cases if case["piece"] not in fold]
        test = [case for case in cases if case["piece"] in fold]
        weights, silence, margin, _ = fit_weights(train)
        held_out.extend((case, choose(case, weights, silence, margin)) for case in test)
    weights, silence, margin, value = fit_weights(cases)
    picks = {
        "prior (old table)": prior_engine,
        "current weights": lambda case: choose(case, current, WEIGHTS.silence, TIE_MARGIN),
        "tuned weights (2-fold, held out)": lambda case: dict((c["id"], pick) for c, pick in held_out)[case["id"]],
        "tuned weights (all)": lambda case: choose(case, weights, silence, margin),
        "best engine (oracle)": lambda case: max(case["engines"], key=lambda engine: case["f1"][engine]),
    }
    rows = []
    groups = sorted({(case["family"], case["condition"]) for case in cases})
    fitted = [case for case in cases if case["condition"] in FIT_CONDITIONS]
    separated = [case for case in cases if case["condition"] not in FIT_CONDITIONS]
    for name, pick in picks.items():
        row = {"method": name, "clean and bleed": round(mean_f1(fitted, pick), 3),
               "separated": round(float(np.mean([case["f1"][pick(case)] for case in separated])), 3)
               if separated else None}
        for family, condition in groups:
            subset = [case for case in cases if case["family"] == family and case["condition"] == condition]
            row[f"{family}/{condition}"] = round(float(np.mean([case["f1"][pick(case)] for case in subset])), 3)
        rows.append(row)
    engines = sorted({engine for case in cases for engine in case["engines"]})
    per_engine = {}
    for engine in engines:
        per_engine[engine] = {}
        for family, condition in groups:
            values = [case["f1"][engine] for case in cases if engine in case["f1"] and case["family"] == family
                      and case["condition"] == condition]
            if values:
                per_engine[engine][f"{family}/{condition}"] = [round(float(np.mean(values)), 3), len(values)]
    report = {"cases": len(cases), "groups": {f"{family}/{condition}": sum(
                  1 for case in cases if case["family"] == family and case["condition"] == condition)
                  for family, condition in groups},
              "tuned": {"coverage": round(float(weights[0]), 2), "pitch_precision": round(float(weights[1]), 2),
                        "onset_f1": round(float(weights[2]), 2), "spectral_support": round(float(weights[3]), 2),
                        "silence": silence, "tie_margin": margin, "mean_f1": round(value, 3)},
              "methods": rows, "per_engine": per_engine}
    text = json.dumps(report, indent=1)
    print(text)
    if parsed.output is not None:
        parsed.output.write_text(text + "\n", encoding="utf-8")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    mixes = commands.add_parser("mixes")
    mixes.add_argument("urmp", type=Path)
    mixes.add_argument("folder", type=Path)
    separate = commands.add_parser("separate")
    separate.add_argument("folder", type=Path)
    separate.add_argument("--gpu-lock", type=Path)
    items = commands.add_parser("items")
    items.add_argument("urmp", type=Path)
    items.add_argument("vocadito", type=Path)
    items.add_argument("folder", type=Path)
    items.add_argument("--rebuild", action="store_true")
    transcribe = commands.add_parser("transcribe")
    transcribe.add_argument("folder", type=Path)
    transcribe.add_argument("--jobs", type=int, default=4)
    transcribe.add_argument("--gpu-lock", type=Path)
    transcribe.add_argument("--only")
    fit = commands.add_parser("fit")
    fit.add_argument("folder", type=Path)
    fit.add_argument("--output", type=Path)
    parsed = parser.parse_args()
    handlers = {"mixes": command_mixes, "separate": command_separate, "items": command_items,
                "transcribe": command_transcribe, "fit": command_fit}
    return handlers[parsed.command](parsed)


if __name__ == "__main__":
    raise SystemExit(main())
