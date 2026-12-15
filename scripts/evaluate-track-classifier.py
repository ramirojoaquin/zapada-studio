"""Separated tracks with a known instrument, to train and measure the track instrument classifier
(zapada.separation.track_classifier) where it works: on what the app's own separation leaves.

Commands:

  mixes <cache> <output> --role R --count N   band mixes (drums, a bass, 1 or 2 accompaniments, 1 or 2 leads, maybe
                                              a voice) of the phrase banks of scripts/track_sources.py with role R
                                              (train, validation or held-out), each part kept apart for the truth
  separate <output>                           imports and separates every mix with the app's own stages (GPU stages
                                              under `flock` on --gpu-lock)
  tracks <output>                             the sounding parts of every separated mix with their truth (the
                                              instrument with most of their energy, by non-negative least squares of
                                              their mel spectrum over the parts'), into <output>/tracks.json
  urmp <baseline scores> <separated> <output> the same for the URMP pieces of scripts/measure-track-naming.py
                                              (branch feat/track-naming), into <output>/tracks.json
  harvest <output> <bank>                     the separated tracks of a train or validation set, cut in phrases, as a
                                              bank (for scripts/train-track-classifier.py --separated)
  calibrate <model> <scored.json>... --output O the model's thresholds set again on separated validation tracks
  score <tracks.json> --model M               classifies every track: our classifier (M an .npz) or EfficientAT
                                              (M `efficientat`, the zero-shot rule of zapada.separation.track_naming
                                              before this classifier), into <tracks.json>-<model>.json
  report <scores.json>...                     coverage and precision, overall, per instrument and per family

A track's name is right when it is its true instrument, or a family that holds it ("Woodwinds" for a clarinet). Only
the held-out sources and URMP measure; the train and validation sets train and tune. Nothing of URMP, of the mixes or
of the separations goes in the repository.

Usage: python scripts/evaluate-track-classifier.py mixes <bank cache> <output> --role held-out --count 40
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import soundfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

from percussion_sources import Bank
from track_sources import HELD_OUT, NOT_NAMED, SOURCES, TRAIN, load_banks

from zapada.separation.curation import TAXONOMY, ancestors
from zapada.separation.track_classifier import SAMPLE_RATE
from zapada.separation.track_naming import NameSuggestion, suggest_name

MIX_SECONDS = 30.0
BASS_LABELS = ("bass", "double-bass", "synth")
ACCOMPANIMENT_LABELS = ("piano", "digital-piano", "organ", "synth", "accordion", "acoustic-guitar", "electric-guitar",
                        "harp", "bowed_strings", "harpsichord", "keys")
LEAD_LABELS = ("violin", "viola", "cello", "flute", "clarinet", "oboe", "bassoon", "saxophone", "trumpet", "trombone",
               "french-horn", "tuba", "harmonica", "accordion", "electric-guitar", "synth", "woodwind", "brass",
               "acoustic-guitar", "piano", "organ")
# The truth of a separated track: the part with most of its energy, if it has at least this share.
MIN_TRUTH_SHARE = 0.6
TRUTH_RATE = 22050
SEPARATION = ("separate-stems", "curate-stems", "separate-vocals", "separate-drums", "separate-others")
GPU_STAGES = {"separate-stems", "separate-vocals", "separate-drums", "separate-others"}


# ---------------------------------------------------------------- mixes

def role_banks(cache: Path, role: str) -> list[Bank]:
    """The banks of a role: the training banks of the TRAIN sources (train), their validation banks (validation) or
    the HELD_OUT sources' (held-out)."""
    banks = []
    for source in SOURCES:
        if (source.role == TRAIN) != (role != HELD_OUT):
            continue
        training, validation = load_banks(source, cache)
        banks.append(validation if role == "validation" else training)
        if role == HELD_OUT:
            banks.append(validation)
    return banks


def part_audio(phrases: list[np.ndarray], rng: np.random.Generator) -> np.ndarray:
    """MIX_SECONDS of one instrument: its phrases one after another with short fades, from a random one."""
    length = int(MIX_SECONDS * SAMPLE_RATE)
    audio = np.zeros(length, np.float32)
    time_index, fade = 0, int(0.02 * SAMPLE_RATE)
    while time_index < length:
        phrase = phrases[int(rng.integers(len(phrases)))].astype(np.float32).copy()
        phrase[:fade] *= np.linspace(0, 1, fade, dtype=np.float32)
        phrase[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
        end = min(length, time_index + phrase.size)
        audio[time_index:end] += phrase[:end - time_index]
        if end == length:
            break
        time_index = end - fade
    return audio


def compose_mix(by_label: dict[str, dict[str, list[np.ndarray]]], rng: np.random.Generator) -> list[dict]:
    """The parts of a band mix: drums (70 %), a bass (85 %), 1 or 2 accompaniments, 1 or 2 leads and maybe another
    unnamed sound (a voice, mallets), each a different label from one source."""
    chosen: list[str] = []

    def take(pool: tuple[str, ...]) -> None:
        options = [label for label in pool if label in by_label and label not in chosen]
        if options:
            chosen.append(options[int(rng.integers(len(options)))])

    if rng.random() < 0.85:
        take(BASS_LABELS)
    for _ in range(int(rng.integers(1, 3))):
        take(ACCOMPANIMENT_LABELS)
    for _ in range(int(rng.integers(1, 3))):
        take(LEAD_LABELS)
    parts = []
    for index, label in enumerate(chosen):
        sources = sorted(by_label[label])
        source = sources[int(rng.integers(len(sources)))]
        parts.append({"label": label, "source": source, "gain_db": float(rng.uniform(-9, -3) if index else
                                                                           rng.uniform(-6, -2))})
    others = by_label.get(NOT_NAMED, {})
    for wanted, share in (("drums", 0.7), ("", 0.35)):
        names = [name for name in sorted(others) if (name.startswith("drums") if wanted else
                                                     not name.startswith("drums"))]
        if names and rng.random() < share:
            parts.append({"label": NOT_NAMED, "source": names[int(rng.integers(len(names)))],
                          "gain_db": float(rng.uniform(-8, -2))})
    return parts


def command_mixes(parsed: argparse.Namespace) -> int:
    by_label: dict[str, dict[str, list[np.ndarray]]] = {}
    for bank in role_banks(parsed.cache, parsed.role):
        for clip, label in zip(bank.clips, bank.labels, strict=True):
            by_label.setdefault(label, {}).setdefault(bank.source, []).append(clip)
    rng = np.random.default_rng([parsed.seed, sum(map(ord, parsed.role))])
    for number in range(parsed.count):
        folder = parsed.output / f"{parsed.role}-{number:03d}"
        if (folder / "parts.json").is_file():
            continue
        folder.mkdir(parents=True, exist_ok=True)
        parts = compose_mix(by_label, rng)
        mix = np.zeros(int(MIX_SECONDS * SAMPLE_RATE), np.float32)
        for index, part in enumerate(parts):
            audio = part_audio(by_label[part["label"]][part["source"]], rng)
            audio = audio / (np.sqrt(np.mean(audio ** 2)) + 1e-9) * 0.1 * 10 ** (part["gain_db"] / 20)
            part["file"] = f"part-{index}.flac"
            soundfile.write(str(folder / part["file"]), audio, SAMPLE_RATE)
            mix += audio
        mix *= 10 ** (-1 / 20) / max(float(np.abs(mix).max()), 1e-9)
        soundfile.write(str(folder / "mix.wav"), mix, SAMPLE_RATE, subtype="PCM_16")
        (folder / "parts.json").write_text(json.dumps({"role": parsed.role, "parts": parts}, indent=1) + "\n",
                                           encoding="utf-8")
        print(folder.name, ", ".join(f"{part['label']} ({part['source']})" for part in parts), flush=True)
    return 0


# ---------------------------------------------------------------- separation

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


def separate_mix(folder: Path, gpu_lock: Path | None) -> dict:
    work = folder / "work"
    if (folder / "times.json").is_file():
        return json.loads((folder / "times.json").read_text(encoding="utf-8"))
    shutil.rmtree(work, ignore_errors=True)
    log = folder / "stages.log"
    times = {"fetch": round(run_stage(["fetch", str(folder / "mix.wav"), str(work), "--title", folder.name,
                                       "--audio-only", "--no-lyrics"], gpu_lock, log), 1)}
    for stage in SEPARATION:
        times[stage] = round(run_stage([stage, str(work)], gpu_lock, log), 1)
    report = {"mix": folder.name, "times": times}
    (folder / "times.json").write_text(json.dumps(report) + "\n", encoding="utf-8")
    return report


def command_separate(parsed: argparse.Namespace) -> int:
    """Separates the mixes of the shard (`index/count`: every count-th mix from the index-th), so several processes can
    share the work: the GPU stages wait for each other on the lock and the CPU stages overlap."""
    index, count = (int(value) for value in parsed.shard.split("/"))
    for folder in sorted(path.parent for path in parsed.output.glob("*/parts.json"))[index::count]:
        try:
            report = separate_mix(folder, parsed.gpu_lock)
        except (RuntimeError, OSError) as error:
            report = {"mix": folder.name, "error": str(error)}
        print(json.dumps(report), flush=True)
    return 0


# ---------------------------------------------------------------- truth

def mel_power(audio: np.ndarray, rate: int) -> np.ndarray:
    import librosa

    return librosa.feature.melspectrogram(y=librosa.resample(audio, orig_sr=rate, target_sr=TRUTH_RATE),
                                          sr=TRUTH_RATE)


def read_mono(path: Path, seconds: float | None = None) -> tuple[np.ndarray, int]:
    audio, rate = soundfile.read(str(path), always_2d=True, dtype="float32")
    if seconds is not None:
        audio = audio[: int(seconds * rate)]
    return audio.mean(axis=1), rate


def truth_shares(track: Path, parts: list[tuple[str, Path]], seconds: float | None) -> tuple[dict[str, float], float]:
    """The share of the track's energy that each label explains (non-negative least squares of the track's mel power
    over the parts'), and how much of the track the parts explain at all."""
    from scipy.optimize import nnls

    audio, rate = read_mono(track, seconds)
    target = mel_power(audio, rate)
    sources = []
    for label, path in parts:
        clip, clip_rate = read_mono(path, seconds)
        sources.append((label, mel_power(clip, clip_rate)))
    frames = min(target.shape[1], *(mel.shape[1] for _, mel in sources))
    matrix = np.stack([mel[:, :frames].ravel() for _, mel in sources], axis=1)
    vector = target[:, :frames].ravel()
    scale = max(float(vector.max()), 1e-12)
    weights, _ = nnls(matrix / scale, vector / scale)
    energy = weights * matrix.sum(axis=0) / scale
    shares: dict[str, float] = {}
    for (label, _), value in zip(sources, energy, strict=True):
        shares[label] = shares.get(label, 0.0) + float(value)
    total = sum(shares.values())
    explained = min(total / max(float(vector.sum()) / scale, 1e-12), 9.99)
    return ({label: value / total for label, value in shares.items()} if total else {}), explained


def separated_tracks(work: Path) -> list[dict]:
    """The sounding parts of a separated work: track key, audio file, the head the app names it with and its name."""
    from zapada.works.parts import available_parts, sounding_parts
    from zapada.works.work import WorkPaths

    paths = WorkPaths(work)
    rows = []
    for part in sounding_parts(available_parts(work)):
        if part.is_solo:
            continue
        audio = paths.stems_dir / part.unit.file if part.unit is not None else paths.stem_file(part.track)
        if audio.is_file():
            rows.append({"part": part.track, "file": str(audio), "head": part.unit.head if part.unit else part.track,
                         "name": part.name or part.track, "instrument": part.instrument})
    return rows


def command_tracks(parsed: argparse.Namespace) -> int:
    rows = []
    for folder in sorted(path.parent for path in parsed.output.glob("*/times.json")):
        description = json.loads((folder / "parts.json").read_text(encoding="utf-8"))
        parts = [(part["label"] if part["label"] != NOT_NAMED else f"{NOT_NAMED}:{part['source']}",
                  folder / part["file"]) for part in description["parts"]]
        sources = {part["label"]: part["source"] for part in description["parts"]}
        for row in separated_tracks(folder / "work"):
            shares, explained = truth_shares(Path(row["file"]), parts, None)
            if not shares:
                continue
            truth = max(shares, key=lambda label: shares[label])
            rows.append({"set": description["role"], "mix": folder.name, **row, "truth": truth,
                         "source": sources.get(truth, truth.partition(":")[2]), "share": round(shares[truth], 3),
                         "explained": round(explained, 3)})
        print(folder.name, flush=True)
    (parsed.output / "tracks.json").write_text(json.dumps(rows, indent=1) + "\n", encoding="utf-8")
    print(f"{len(rows)} tracks", flush=True)
    return 0


def command_urmp(parsed: argparse.Namespace) -> int:
    """The URMP tracks of the zero-shot measurement (scripts/measure-track-naming.py, branch feat/track-naming): the
    same separated parts with the same truth, so both are scored on exactly the same tracks. Those works were curated
    by a build whose curation.json the app no longer reads, so the file of each part comes from its key."""
    measured = json.loads(parsed.baseline.read_text(encoding="utf-8"))
    rows = []
    for row in measured["tracks"]:
        if row["condition"] != "separated":
            continue
        stems = parsed.separated / row["piece"] / "work" / "Transcription" / "stems"
        stem, _, head = row["part"].partition("/")
        audio = stems / "heads" / stem / f"{head}.flac" if head else stems / f"{stem}.flac"
        if not audio.is_file():
            continue
        rows.append({"set": "urmp", "mix": row["piece"], "part": row["part"], "file": str(audio),
                     "head": head or stem, "name": row["name"], "instrument": row["instrument"],
                     "truth": row["truth"], "source": "urmp", "share": row["share"], "explained": row["explained"]})
    parsed.output.mkdir(parents=True, exist_ok=True)
    (parsed.output / "tracks.json").write_text(json.dumps(rows, indent=1) + "\n", encoding="utf-8")
    print(f"{len(rows)} tracks", flush=True)
    return 0


def command_harvest(parsed: argparse.Namespace) -> int:
    """The tracks whose truth has at least MIN_TRUTH_SHARE, cut in pieces of 6.5 s that sound (a voice or drums as
    NOT_NAMED)."""
    import librosa
    from track_sources import chunks

    rows = json.loads((parsed.output / "tracks.json").read_text(encoding="utf-8"))
    bank = Bank(parsed.bank.stem.removeprefix("bank-"))
    rng = np.random.default_rng(17)
    for row in rows:
        if row["share"] < MIN_TRUTH_SHARE:
            continue
        audio, rate = read_mono(Path(row["file"]))
        audio = librosa.resample(audio, orig_sr=rate, target_sr=SAMPLE_RATE)
        for piece in chunks(audio, 4, rng):
            bank.clips.append((piece / (np.abs(piece).max() + 1e-9) * 0.5).astype(np.float32))
            bank.labels.append(NOT_NAMED if row["truth"].startswith(NOT_NAMED) else row["truth"])
    bank.save(parsed.bank)
    print(f"{parsed.bank}: {len(bank.clips)} pieces of {len(set(bank.labels))} labels", flush=True)
    return 0


def command_calibrate(parsed: argparse.Namespace) -> int:
    """Sets the thresholds of a trained model again from separated validation tracks scored with it (`score`): the
    lowest floor (in steps of 0.05) under which no threshold may stay for the names of the app's rule
    (`track_classifier.name_track`) to reach TARGET_PRECISION on those tracks. The per-class thresholds set on few
    separated tracks overfit; one floor for all classes does not."""
    from zapada.separation.track_classifier import CLASSES, TARGET_PRECISION, TrackJudgement, name_track

    rows = [row for path in parsed.scored for row in json.loads(path.read_text(encoding="utf-8"))
            if row["share"] >= parsed.min_share and row["scores"] and not row["truth"].startswith(NOT_NAMED)]
    weights = dict(np.load(parsed.model))
    own = dict(zip(CLASSES, weights["thresholds"].tolist(), strict=True))
    for floor in np.arange(0.0, 1.0001, 0.05):
        thresholds = {name: max(value, float(floor)) for name, value in own.items()}
        names = [(name_track(TrackJudgement(row["scores"], row["presence"], 1), thresholds), row)
                 for row in rows]
        named = [(name, row) for name, row in names if name is not None]
        right = sum(is_right(name.head, row["truth"]) for name, row in named)
        if named and right / len(named) >= TARGET_PRECISION:
            break
    weights["thresholds"] = np.array([thresholds[name] for name in CLASSES], dtype=np.float32)
    np.savez(parsed.output, **weights)
    print(f"{len(rows)} tracks: floor {floor:.2f}, named {len(named) / len(rows):.1%}, "
          f"precision {right / max(1, len(named)):.1%}", flush=True)
    return 0


# ---------------------------------------------------------------- scores

def efficientat_names(rows: list[dict]) -> list[dict]:
    """The zero-shot rule this classifier replaces: EfficientAT's normalized AudioSet scores and the label with the
    highest one, if it reaches 0.79 (zapada.separation.track_naming before this classifier)."""
    sys.path.insert(0, str(ROOT / "engines" / "separation"))
    import drums_kind
    import librosa

    from zapada.runtime.locations import models_dir

    labels = {"piano": ("piano", (153, 154)), "organ": ("organ", (155, 156, 157)), "synthesizer": ("synth", (158,)),
              "harpsichord": ("harpsichord", (160,)), "accordion": ("accordion", (209,)), "harp": ("harp", (199,)),
              "guitar": ("guitar", (140, 141, 143, 144)), "bass-guitar": ("bass", (142,)), "ukulele": (None, (151,)),
              "mandolin": (None, (149,)), "banjo": (None, (147,)), "violin": ("violin", (191,)),
              "viola": ("viola", ()), "cello": ("cello", (193,)), "double-bass": ("double-bass", (194,)),
              "flute": ("flute", (196,)), "oboe": ("oboe", ()), "clarinet": ("clarinet", (198,)),
              "bassoon": ("bassoon", ()), "saxophone": ("saxophone", (197,)), "trumpet": ("trumpet", (187,)),
              "french-horn": ("french-horn", (186,)), "trombone": ("trombone", (188,)), "tuba": ("tuba", ()),
              "harmonica": ("harmonica", (208,)), "mallets": (None, (180, 181, 182)), "drum-kit": (None, (162,)),
              "voice": (None, (27, 32, 33)), "choir": (None, (28,))}
    model, mel = drums_kind.load_classifier(models_dir() / drums_kind.EFFICIENTAT_CHECKPOINT_NAME)
    scored = []
    for row in rows:
        signal, _ = librosa.load(row["file"], sr=32000, mono=True, duration=60.0)
        window = 32000 * 10
        signal = np.pad(signal, (0, max(0, window - len(signal))))
        windows = signal[: len(signal) // window * window].reshape(-1, window)
        levels = 10 * np.log10(np.mean(windows.astype(np.float64) ** 2, axis=1) + 1e-12)
        windows = windows[(levels >= levels.max() - 20) & (levels >= -60)][:12]
        if not len(windows):
            scored.append({**row, "predicted": None, "confidence": 0.0})
            continue
        probabilities = drums_kind.classify_windows(model, mel, windows)
        per_label = np.stack([probabilities[:, list(classes)].max(axis=1) if classes else np.zeros(len(windows))
                              for _, classes in labels.values()], axis=1)
        mean = (per_label / np.maximum(per_label.sum(axis=1, keepdims=True), 1e-9)).mean(axis=0)
        best = int(np.argmax(mean))
        head = list(labels.values())[best][0]
        scored.append({**row, "predicted": head if mean[best] >= 0.79 else None, "top": head,
                       "confidence": round(float(mean[best]), 4)})
    return scored


def classifier_names(rows: list[dict], model: Path) -> list[dict]:
    from zapada.audio.sound_network import SoundClassifier
    from zapada.separation.track_classifier import CLASSES, class_thresholds, judge_track, name_track, read_track

    classifier = SoundClassifier.from_file(model, CLASSES)
    thresholds = class_thresholds(classifier)
    scored = []
    for row in rows:
        started = time.monotonic()
        judgement = judge_track(classifier, read_track(Path(row["file"])))
        name = name_track(judgement, thresholds)
        best = max(judgement.scores, key=lambda key: judgement.scores[key]) if judgement.scores else None
        scored.append({**row, "predicted": name.head if name else None, "top": best,
                       "confidence": round(name.confidence, 4) if name else 0.0,
                       "presence": round(judgement.presence, 3),
                       "scores": {key: round(value, 4) for key, value in judgement.scores.items()},
                       "seconds": round(time.monotonic() - started, 3)})
    return scored


def command_score(parsed: argparse.Namespace) -> int:
    rows = json.loads(parsed.tracks.read_text(encoding="utf-8"))
    rows = [row for row in rows if row["share"] >= parsed.min_share]
    scored = efficientat_names(rows) if parsed.model == "efficientat" else classifier_names(rows, Path(parsed.model))
    name = "efficientat" if parsed.model == "efficientat" else Path(parsed.model).stem
    target = parsed.tracks.with_name(f"{parsed.tracks.stem}-{name}.json")
    target.write_text(json.dumps(scored, indent=1) + "\n", encoding="utf-8")
    print(target)
    return 0


# ---------------------------------------------------------------- report

def is_right(predicted: str | None, truth: str) -> bool:
    """The name is the true instrument or a family that holds it."""
    if predicted is None or truth.startswith(NOT_NAMED):
        return False
    return predicted == truth or predicted in ancestors(truth)


def family_of(truth: str) -> str:
    if truth.startswith(NOT_NAMED):
        return "not named"
    chain = [head for head in (truth, *ancestors(truth)) if TAXONOMY[head].is_family]
    return chain[0] if chain else truth


def summary(rows: list[dict]) -> str:
    named = [row for row in rows if row["predicted"]]
    right = sum(is_right(row["predicted"], row["truth"]) for row in named)
    specific = sum(row["predicted"] == row["truth"] for row in named)
    head_right = sum(is_right(row["head"] if row["head"] in TAXONOMY else None, row["truth"]) for row in rows)
    asked = [row for row in rows if row["head"] in TAXONOMY and row["predicted"]
             and suggest_name(row["head"], NameSuggestion(row["predicted"], 1.0)) is not None]
    asked_right = sum(is_right(row["predicted"], row["truth"]) for row in asked)
    clear_winds = [row for row in rows if not row["truth"].startswith(NOT_NAMED)
                   and {"woodwind", "brass"} & {row["truth"], *ancestors(row["truth"])}]
    only_wind = sum(row["predicted"] == "wind" for row in clear_winds)
    return (f"{len(rows)} tracks, named {len(named)} ({len(named) / max(1, len(rows)):.1%}), right {right} "
            f"(precision {right / max(1, len(named)):.1%}), exact instrument {specific}; "
            f"the separation's own head right in {head_right}; suggestions asked {len(asked)}, right {asked_right}; "
            f"woodwind or brass tracks named only Winds: {only_wind} of {len(clear_winds)}")


def command_report(parsed: argparse.Namespace) -> int:
    for path in parsed.scores:
        rows = [row for row in json.loads(path.read_text(encoding="utf-8")) if row["share"] >= parsed.min_share]
        if not parsed.include_unnamed:
            rows = [row for row in rows if not row["truth"].startswith(NOT_NAMED)]
        print(f"== {path.name}: {summary(rows)}")
        for title, key in (("instrument", lambda row: row["truth"]), ("family", lambda row: family_of(row["truth"]))):
            groups: dict[str, list[dict]] = {}
            for row in rows:
                groups.setdefault(key(row), []).append(row)
            print(f"  per {title}:")
            for name, group in sorted(groups.items()):
                named = [row for row in group if row["predicted"]]
                right = sum(is_right(row["predicted"], row["truth"]) for row in named)
                wrong = sorted({row["predicted"] for row in named if not is_right(row["predicted"], row["truth"])})
                print(f"    {name}: {len(group)}, named {len(named)}, right {right}"
                      + (f" (wrong: {', '.join(wrong)})" if wrong else ""))
    return 0


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    mixes = commands.add_parser("mixes")
    mixes.add_argument("cache", type=Path)
    mixes.add_argument("output", type=Path)
    mixes.add_argument("--role", choices=(TRAIN, "validation", HELD_OUT), required=True)
    mixes.add_argument("--count", type=int, default=40)
    mixes.add_argument("--seed", type=int, default=29)
    separate = commands.add_parser("separate")
    separate.add_argument("output", type=Path)
    separate.add_argument("--gpu-lock", type=Path, default=os.environ.get("ZAPADA_GPU_LOCK") or None)
    separate.add_argument("--shard", default="0/1")
    commands.add_parser("tracks").add_argument("output", type=Path)
    urmp = commands.add_parser("urmp")
    urmp.add_argument("baseline", type=Path, help="scores-efficientat-cpu.json of the zero-shot measurement")
    urmp.add_argument("separated", type=Path)
    urmp.add_argument("output", type=Path)
    harvest = commands.add_parser("harvest")
    harvest.add_argument("output", type=Path)
    harvest.add_argument("bank", type=Path)
    calibrate = commands.add_parser("calibrate")
    calibrate.add_argument("model", type=Path)
    calibrate.add_argument("scored", type=Path, nargs="+")
    calibrate.add_argument("--output", type=Path, required=True)
    calibrate.add_argument("--min-share", type=float, default=0.5)
    score = commands.add_parser("score")
    score.add_argument("tracks", type=Path)
    score.add_argument("--model", required=True)
    score.add_argument("--min-share", type=float, default=0.5)
    report = commands.add_parser("report")
    report.add_argument("scores", type=Path, nargs="+")
    report.add_argument("--min-share", type=float, default=0.5)
    report.add_argument("--include-unnamed", action="store_true")
    parsed = parser.parse_args(arguments)
    handlers = {"mixes": command_mixes, "separate": command_separate, "tracks": command_tracks, "urmp": command_urmp,
                "harvest": command_harvest, "calibrate": command_calibrate, "score": command_score,
                "report": command_report}
    return handlers[parsed.command](parsed)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
