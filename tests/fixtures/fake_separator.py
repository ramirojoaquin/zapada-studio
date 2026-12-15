"""Fake separator to test the separation stage without models or GPU: it speaks the same protocol as
engines/separation/separate.py and leaves the same tracks and the same manifest, with tones instead of music.

It is invoked by zapada.runtime.engines through ZAPADA_ENGINE_PYTHON (a wrapper that discards the first
argument, the path of separate.py). Variables: FAKE_SEPARATOR_<TRACK>_DBFS, the level of that track;
FAKE_SEPARATOR_DRUMS_KIND (drum-kit, programmed, percussion or doubtful), what EfficientAT "hears" in the drums;
FAKE_SEPARATOR_FAIL, an error code that is reported instead of separating.

The curation of the 6 tracks (curate) is the real one (zapada.separation.recuration) with the mix fixed at MIX_DBFS (the
audio.wav of the tests is not audio) and each track at its own frequency, so that none looks like leakage from
another."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
import soundfile

from zapada.errors import CodedError, run_cli
from zapada.files import file_lock, write_json_atomically
from zapada.formats import CURATION_VERSION
from zapada.progress import PlannedStep, ProgressReporter
from zapada.separation import curation, recuration
from zapada.separation.stem_curation import read_stem_curation, split_skip_reason, stem_key
from zapada.separation.stems import (
    OTHERS_STEM,
    SPLIT_MODEL_FILES,
    STEMS_FROM_DRUMS,
    STEMS_FROM_MIX,
    STEMS_FROM_VOCALS,
    StemEntry,
    StemsManifest,
    read_manifest,
    write_manifest,
)

SAMPLE_RATE = 44100
SECONDS = 1.0
BLOCKS = 3
MIX_GROUP = "separate-stems"
MIX_PLAN = (PlannedStep("download-model", 2, MIX_GROUP), PlannedStep("check-memory", 1, MIX_GROUP),
            PlannedStep("separate-mix", 8, MIX_GROUP), PlannedStep("write-stems", 1, MIX_GROUP))
OTHERS_GROUP = "separate-others"
OTHERS_PLAN = (PlannedStep("download-model", 2, OTHERS_GROUP), PlannedStep("check-memory", 1, OTHERS_GROUP),
               PlannedStep("separate-others", 20, OTHERS_GROUP), PlannedStep("write-curation", 1, OTHERS_GROUP))
CURATE_GROUP = "curate-stems"
CURATE_PLAN = (PlannedStep("download-model", 1, CURATE_GROUP), PlannedStep("measure-stems", 3, CURATE_GROUP),
               PlannedStep("classify-drums", 2, CURATE_GROUP), PlannedStep("write-curation", 1, CURATE_GROUP))
# Separations of a parent track (vocals and drums commands): stage, model and tracks it gives.
# It uses the names of the real models: the stage state reads them in `skipped_models`.
SPLIT_MODELS = {"vocals": ("separate-vocals", SPLIT_MODEL_FILES["vocals"], STEMS_FROM_VOCALS),
                "drums": ("separate-drums", SPLIT_MODEL_FILES["drums"], STEMS_FROM_DRUMS)}
# Level of the mix against which the tracks are measured: -30 dBFS ends up 10 dB below, a track at -80 is empty.
MIX_DBFS = -20.0
# Frequency of each track (Hz), far from one another.
STEM_FREQUENCIES = {"vocals": 440.0, "drums": 3000.0, "bass": 60.0, "guitar": 1200.0, "piano": 220.0,
                    "other": 7000.0}
# What EfficientAT "hears" in the drums, per verdict (means of the classes the rule reads).
DRUMS_SCORES = {
    "drum-kit": {"Drum kit": 0.6, "Snare drum": 0.4, "Bass drum": 0.3, "Hi-hat": 0.2, "Cymbal": 0.1, "Timpani": 0.01,
                 "Silence": 0.01},
    "percussion": {"Drum kit": 0.05, "Snare drum": 0.04, "Bass drum": 0.03, "Hi-hat": 0.01, "Cymbal": 0.01,
                   "Timpani": 0.6, "Silence": 0.01},
    # Programmed drums (808s, drum machine): the acoustic classes stay low, the electronic ones are heard.
    "programmed": {"Drum kit": 0.006, "Snare drum": 0.002, "Bass drum": 0.005, "Hi-hat": 0.003, "Cymbal": 0.002,
                   "Drum machine": 0.018, "Electronic music": 0.076, "Timpani": 0.003, "Silence": 0.18},
    # Latin percussion (congas, cowbell, shaker): AudioSet has no conga, its wood block and cowbell are heard.
    "latin": {"Drum kit": 0.01, "Snare drum": 0.01, "Bass drum": 0.01, "Hi-hat": 0.005, "Cymbal": 0.005,
              "Wood block": 0.3, "Cowbell": 0.08, "Maraca": 0.05, "Timpani": 0.01, "Silence": 0.01},
    "doubtful": {"Drum kit": 0.2, "Snare drum": 0.1, "Bass drum": 0.1, "Hi-hat": 0.05, "Cymbal": 0.05,
                 "Timpani": 0.25, "Silence": 0.01},
}


def split_plan(stage: str) -> tuple[PlannedStep, ...]:
    return (PlannedStep("download-model", 2, stage), PlannedStep("check-memory", 1, stage),
            PlannedStep(stage, 10, stage), PlannedStep("write-stems", 1, stage))


def write_tone(path: Path, level_dbfs: float, frequency: float = 440.0) -> None:
    amplitude = 10 ** (level_dbfs / 20) * 2 ** 0.5
    time_axis = np.arange(int(SAMPLE_RATE * SECONDS)) / SAMPLE_RATE
    soundfile.write(str(path), amplitude * np.sin(2 * np.pi * frequency * time_axis), SAMPLE_RATE, format="FLAC")


def check_memory(reporter: ProgressReporter) -> None:
    with reporter.step("check-memory"):
        failure = os.environ.get("FAKE_SEPARATOR_FAIL")
        if failure:
            raise CodedError(failure, "simulated out of memory", free_mb=1000, needed_mb=5000)


def level_of(name: str) -> float:
    """Level of each track: the one in the FAKE_SEPARATOR_<TRACK>_DBFS variable (piano, vocals, drums) or -30."""
    return float(os.environ.get(f"FAKE_SEPARATOR_{name.upper()}_DBFS", "-28" if name == "piano" else "-30"))


def run_mix(stems_dir: Path) -> int:
    reporter = ProgressReporter()
    reporter.plan(MIX_PLAN)
    reporter.skip("download-model")
    check_memory(reporter)
    stems_dir.mkdir(parents=True, exist_ok=True)
    with reporter.step("separate-mix"):
        for block in range(1, BLOCKS + 1):
            reporter.update("separate-mix", block, BLOCKS, "blocks")
    with reporter.step("write-stems"):
        manifest = StemsManifest(SAMPLE_RATE, models={"fake.ckpt": ",".join(STEMS_FROM_MIX)})
        for name in STEMS_FROM_MIX:
            write_tone(stems_dir / f"{name}.flac", level_of(name), STEM_FREQUENCIES[name])
            manifest.stems.append(StemEntry(name, f"{name}.flac", "fake.ckpt", level_of(name)))
        write_manifest(stems_dir / "stems.json", manifest)
    return 0


def run_curate(stems_dir: Path) -> int:
    """The real curation of the 6 tracks, with the mix at MIX_DBFS and a fake EfficientAT."""
    reporter = ProgressReporter()
    reporter.plan(CURATE_PLAN)
    manifest = read_manifest(stems_dir / "stems.json")
    with reporter.step("measure-stems"):
        stems, features = [], {}
        for entry in manifest.stems:
            if entry.name in STEMS_FROM_MIX:
                level, rms_db, band = recuration.measure_file(stems_dir / entry.file)
                stems.append({"key": stem_key(entry.name), "stem": entry.name, "level_db": round(level - MIX_DBFS, 2),
                              "file": entry.file})
                features[stem_key(entry.name)] = (rms_db, band)
        mix_part = {"input_db": MIX_DBFS, "stems": stems, "discarded": []}
        recuration.write_features(recuration.stem_features_file(stems_dir), features)
    reporter.skip("download-model")
    drums = recuration.drums_to_classify(mix_part)
    classification = None
    if drums is None:
        reporter.skip("classify-drums")
    else:
        with reporter.step("classify-drums"):
            kind = os.environ.get("FAKE_SEPARATOR_DRUMS_KIND", "drum-kit")
            classification = {"level_db": drums["level_db"], "model": "fake-efficientat.pt",
                              "scores": DRUMS_SCORES[kind], "windows": 1}
    with reporter.step("write-curation"):
        recuration.write_stem_curation(stems_dir, manifest, mix_part, features, classification)
    return 0


def run_split(stems_dir: Path, source: str) -> int:
    stage, model, names = SPLIT_MODELS[source]
    reporter = ProgressReporter()
    reporter.plan(split_plan(stage))
    reporter.subject(stage, "tracks", names)
    reporter.skip("download-model")
    check_memory(reporter)
    manifest = read_manifest(stems_dir / "stems.json")
    manifest.stems = [stem for stem in manifest.stems if stem.name not in names]
    reason = split_skip_reason(read_stem_curation(stems_dir / curation.CURATION_FILE_NAME), source)
    if not reason:
        with reporter.step(stage):
            manifest.skipped_models.pop(model, None)
            manifest.models[model] = ",".join(names)
            for name in names:
                write_tone(stems_dir / f"{name}.flac", -35.0)
                manifest.stems.append(StemEntry(name, f"{name}.flac", model, -35.0))
    else:
        manifest.skipped_models[model] = reason
        reporter.skip(stage)
    with reporter.step("write-stems"):
        manifest.mark_split(source)
        write_manifest(stems_dir / "stems.json", manifest)
    return 0


def run_others(stems_dir: Path) -> int:
    """Fake Mega: if the curation sent "others" to Discarded it writes nothing (the stage does not apply); otherwise it
    adds
    to curation.json a Mega part without heads or units."""
    reporter = ProgressReporter()
    reporter.plan(OTHERS_PLAN)
    path = stems_dir / curation.CURATION_FILE_NAME
    stem_curation = read_stem_curation(path)
    if stem_curation is not None and not stem_curation.is_kept(OTHERS_STEM):
        for planned in OTHERS_PLAN:
            reporter.skip(planned.id)
        return 0
    reporter.skip("download-model")
    check_memory(reporter)
    with reporter.step("separate-others"):
        reporter.update("separate-others", 1, 1, "blocks")
    with reporter.step("write-curation"), file_lock(path):
        payload = recuration.read_previous_curation_payload(path, {"user_decisions": []})
        payload.update(version=CURATION_VERSION, source={"stem": OTHERS_STEM, "file": "other.flac",
                                                                  "input_db": -30.0, "extra_stems": []},
                       heads=[], measured=[], units=[], discarded=[], folds=[], questions=[], reference_heads=[])
        write_json_atomically(path, payload, default=float)
    return 0


def main() -> int:
    # It stands in for the engine's interpreter, so its first argument is the engine script it replaces.
    _engine_script, command, *arguments = sys.argv[1:]
    if command == "mix":
        return run_mix(Path(arguments[1]))
    if command == "curate":
        return run_curate(Path(arguments[1]))
    if command == "others":
        return run_others(Path(arguments[0]))
    return run_split(Path(arguments[0]), command)


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
