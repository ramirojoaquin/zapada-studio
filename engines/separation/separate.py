"""Separates the instruments of a work with audio-separator (runs with the single environment, `separation` extra).

Five commands:
  mix <audio> <stems-folder>         BS-Roformer-SW over the mix (vocals, drums, bass, guitar, piano, others).
                                     Writes the 6 FLAC tracks and stems.json (separate-stems stage).
  vocals <stems-folder>              Karaoke over the vocals (lead and backing); adds its tracks to stems.json
                                     (separate-vocals stage). It does not run if the vocals are silent.
  drums <stems-folder>               DrumSep over the drums (kick, snare, toms, hi-hat, ride, crash); adds its
                                     tracks to stems.json (separate-drums stage). It does not run if the drums are silent.
  excerpt <audio> <start> <seconds> <output.json>
                                     Only BS-Roformer-SW over a short stretch and the energy of each track (the
                                     solo-piano check of the mode detection).
  others <stems-folder>              53-head Mega over "others" (fp16, passes of 8, GPU emptied between passes);
                                     writes the heads above -30 dB, the curation and curation.json (separate-others
                                     stage). --extra-source is for development only.

Each model is loaded once and released (with its GPU memory) before the next one (the GPU is shared, two do
not fit at once). Before loading anything the free GPU memory is checked and, if it is not enough, the job fails with a
clear error: a foreign process is never touched. Progress goes out through the zapada.progress protocol, in blocks of
the model.
"""
from __future__ import annotations

import argparse
import gc
import json
import logging
import os
import shutil
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path

import numpy as np
import soundfile

from zapada.errors import CodedError, run_cli
from zapada.progress import PlannedStep, ProgressReporter
from zapada.runtime import resource_budget
from zapada.runtime.device import (
    CPU,
    MPS,
    empty_cache,
    read_preference,
    resolve_backend,
    select_device,
    torch_device_name,
)
from zapada.runtime.model_downloads import ensure_model_files, missing_model_files, model_files, models_directory
from zapada.runtime.resource_budget import vram_needed_mb
from zapada.separation import curation
from zapada.separation.stems import (
    SILENCE_DBFS,
    SKIP_SILENT_DRUMS,
    SKIP_SILENT_VOCALS,
    STEM_CHILDREN,
    STEM_FORMAT,
    STEMS_FROM_MIX,
    StemEntry,
    StemsManifest,
    is_stem_audible,
    read_manifest,
    write_manifest,
)
from zapada.transcription.notes_io import write_text_atomically

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mega_others

# Weights folder: Zapada Studio's XDG cache or ZAPADA_SEPARATOR_MODELS; they are missing until first use (OSS-06).
MODEL_DIR = models_directory()
MIX_MODEL = "BS-Roformer-SW.ckpt"
VOCALS_MODEL = "bs_roformer_karaoke_frazer_becruily.ckpt"
DRUMS_MODEL = "MDX23C-DrumSep-aufr33-jarredou.ckpt"
# Id of each model in the weights manifest (zapada/runtime/separation_models.json).
MODEL_IDS = {MIX_MODEL: "bs-roformer-sw", VOCALS_MODEL: "bs-roformer-karaoke", DRUMS_MODEL: "mdx23c-drumsep"}
MEGA_MODEL_ID = mega_others.MEGA_MODEL_ID
SAMPLE_RATE = 44100
# Passes (overlap) of the karaoke model: set here and not inherited from the model's YAML (SEP-03, decision 16).
VOCALS_PASSES = 4
MDXC_DEFAULT_PARAMS = {"segment_size": 256, "override_model_segment_size": False, "batch_size": None, "overlap": None,
                       "pitch_shift": 0}
# Name each model gives its tracks (lowercase) and the name it is stored under in the work.
MIX_STEM_NAMES = {name: name for name in STEMS_FROM_MIX}
VOCALS_STEM_NAMES = {"vocals": "lead_vocals", "instrumental": "backing_vocals"}
DRUMS_STEM_NAMES = {"kick": "kick", "snare": "snare", "toms": "toms", "hh": "hi_hat", "ride": "ride", "crash": "crash"}
VRAM_SAMPLE_SECONDS = 0.3
MIX_GROUP = "separate-stems"
MIX_PLAN = (PlannedStep("download-model", 2, MIX_GROUP), PlannedStep("check-memory", 1, MIX_GROUP),
            PlannedStep("separate-mix", 8, MIX_GROUP), PlannedStep("write-stems", 1, MIX_GROUP))


@dataclass(frozen=True)
class SplitModel:
    """A separation of a parent track into its children: its stage (which is also the id of the group and of its model
    step), the model, the track it separates, the name of its tracks and the reason it is skipped if it is silent."""

    stage: str
    model: str
    source: str
    names: dict[str, str]
    skip_reason: str
    weight: float

    @property
    def plan(self) -> tuple[PlannedStep, ...]:
        return (PlannedStep("download-model", 2, self.stage), PlannedStep("check-memory", 1, self.stage),
                PlannedStep(self.stage, self.weight, self.stage), PlannedStep("write-stems", 1, self.stage))


SPLIT_MODELS = {
    "vocals": SplitModel("separate-vocals", VOCALS_MODEL, "vocals", VOCALS_STEM_NAMES, SKIP_SILENT_VOCALS, 10),
    "drums": SplitModel("separate-drums", DRUMS_MODEL, "drums", DRUMS_STEM_NAMES, SKIP_SILENT_DRUMS, 5),
}


OTHERS_GROUP = "separate-others"
OTHERS_PLAN = (PlannedStep("download-model", 2, OTHERS_GROUP), PlannedStep("check-memory", 1, OTHERS_GROUP),
               PlannedStep("separate-others", 20, OTHERS_GROUP), PlannedStep("write-curation", 1, OTHERS_GROUP))
OTHERS_STEM = "other"
MEGA_DIR = Path(os.environ.get("ZAPADA_MEGA_MODELS", str(MODEL_DIR)))
# Heads requested from the development tracks (extra sources, only to reproduce the curated.json of a sample work).
DEV_SOURCE_HEADS = ("accordion", "bowed_strings", "double-bass", "keys", "organ", "piano", "strings", "violin")
HEADS_DIR_NAME = "heads"
FOLDED_DIR_NAME = "folded"
VRAM_WAIT_SECONDS = 15
VRAM_MAX_WAIT_SECONDS = 900


def pass_count(model_name: str) -> int | None:
    """Explicit passes of a model: only the karaoke sets them; the others use their default."""
    return VOCALS_PASSES if model_name == VOCALS_MODEL else None


class VramPeak:
    """Samples this process's VRAM while a block runs and keeps the peak.

    It measures what this process uses according to nvidia-smi per pid (NVIDIA only; on AMD and Intel it stays at 0 and
    the table decides): subtracting the baseline of the whole card mixed in what the desktop and the other running
    steps do."""

    def __init__(self) -> None:
        self.peak = 0
        self._is_running = False
        self._thread = None

    def __enter__(self) -> VramPeak:
        self._is_running = True
        self._thread = threading.Thread(target=self._sample, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exception) -> None:
        self._is_running = False
        if self._thread is not None:
            self._thread.join()

    def _sample(self) -> None:
        while self._is_running:
            self.peak = max(self.peak, resource_budget.read_step_usage(os.getpid())[0])
            time.sleep(VRAM_SAMPLE_SECONDS)


def gpu_backend() -> str:
    """The separation backend: the one torch sees according to the preference (cuda, rocm, xpu or mps), or `cpu` with
    "CPU only" and without a GPU that torch sees. The engine already uses torch, so it is imported here."""
    if read_preference() == CPU:
        return CPU
    import torch
    return resolve_backend(read_preference(), torch)


def uses_gpu() -> bool:
    return gpu_backend() != CPU


def read_free_vram_if_gpu() -> int | None:
    """Free VRAM in MB if the separation runs on a GPU that reports it; None on the CPU and on Apple (mps), which
    shares memory with the system and does not report it."""
    return resource_budget.read_free_vram_mb(can_import_torch=True) if uses_gpu() else None


def device_label() -> str:
    return "gpu" if uses_gpu() else "cpu"


def prepare_device() -> None:
    """On the CPU it hides the GPU from torch (before audio-separator loads it; `CUDA_VISIBLE_DEVICES` applies to NVIDIA
    and `HIP_VISIBLE_DEVICES` to AMD), sets the threads and lowers the priority."""
    if uses_gpu():
        return
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
    os.environ["HIP_VISIBLE_DEVICES"] = ""
    import torch
    select_device(torch)


def require_gpu_memory(needed_mb: int) -> None:
    """On a GPU it fails with a clear error if the free memory is not enough; on the CPU it asks for no VRAM."""
    free = read_free_vram_if_gpu()
    if free is None:
        return
    if free < needed_mb:
        raise CodedError("separation-low-memory", f"{free} MB free", free_mb=free, needed_mb=needed_mb)


class CountedIterable:
    """Wraps the iterable of a loop over the model blocks to report each finished block."""

    def __init__(self, iterable: Iterable, report: Callable[[int, int], None]) -> None:
        self.items = list(iterable)
        self.report = report

    def __iter__(self) -> Iterator:
        total = len(self.items)
        self.report(0, total)
        for position, item in enumerate(self.items, start=1):
            yield item
            self.report(position, total)

    def __len__(self) -> int:
        return len(self.items)


def route_block_progress(on_block: Callable[[int, int], None]) -> None:
    """Redirects the tqdm of the MDXC separator (one step per model block) to the progress protocol."""
    from audio_separator.separator.architectures import mdxc_separator
    mdxc_separator.tqdm = lambda iterable: CountedIterable(iterable, on_block)


def build_separator(output_dir: Path, passes: int | None = None):
    """audio-separator's separator. `passes` sets the passes (overlap) of the MDXC model; None leaves the model default
    (inference.num_overlap of its YAML), which is what must be avoided for the karaoke."""
    import torch
    from audio_separator.separator import Separator
    mdxc_params = dict(MDXC_DEFAULT_PARAMS, **({"overlap": passes} if passes is not None else {}))
    separator = Separator(model_file_dir=str(MODEL_DIR), output_dir=str(output_dir), output_format=STEM_FORMAT.upper(),
                          sample_rate=SAMPLE_RATE, normalization_threshold=1.0, log_level=logging.WARNING,
                          mdxc_params=mdxc_params)
    # audio-separator only chooses between CUDA (NVIDIA and AMD with ROCm), Apple and CPU: it does not know xpu (Intel)
    # and on Apple it would ignore "CPU only". The device zapada.runtime.device decides wins; on NVIDIA and CPU it
    # matches its own.
    wanted = torch.device(torch_device_name(gpu_backend()))
    if separator.torch_device is None or separator.torch_device.type != wanted.type:
        separator.torch_device = wanted
    return separator


def release_gpu_memory() -> None:
    """Returns the GPU memory the already released model held: the next model starts from a free GPU."""
    import torch
    gc.collect()
    empty_cache(torch, torch_device_name(gpu_backend()))


def separate_with(model_name: str, audio: Path, output_dir: Path, names: dict[str, str],
                  passes: int | None = None) -> dict[str, Path]:
    """Runs a model and returns {name in the work: file}; fails if the model did not deliver an expected track.
    It releases the separator and the GPU memory when done, also on failure."""
    separator = build_separator(output_dir, passes)
    try:
        separator.load_model(model_filename=model_name)
        separator.separate(str(audio), custom_output_names=dict(names))
    finally:
        del separator
        release_gpu_memory()
    produced = {target: output_dir / f"{target}.{STEM_FORMAT}" for target in names.values()}
    missing = [target for target, path in produced.items() if not path.is_file()]
    if missing:
        raise CodedError("separation-failed", f"{model_name} did not deliver {', '.join(missing)}")
    return produced


def rms_dbfs(path: Path) -> float:
    """RMS level of the track (all channels) in dBFS; SILENCE_DBFS if it is complete silence."""
    samples, _ = soundfile.read(str(path), dtype="float32", always_2d=True)
    return curation.signal_level_db(samples)


def package_version(name: str) -> str:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return ""


def run_model(reporter: ProgressReporter, step: str, model_name: str, audio: Path, output_dir: Path,
              names: dict[str, str], timings: dict[str, float], passes: int | None = None) -> dict[str, Path]:
    with reporter.step(step):
        route_block_progress(lambda done, total: reporter.update(step, done, total, "blocks"))
        started = time.perf_counter()
        produced = separate_with(model_name, audio, output_dir, names, passes)
        timings[step] = round(time.perf_counter() - started, 1)
    return produced


def run_mix(audio: Path, stems_dir: Path) -> int:
    """BS-Roformer-SW over the mix: writes the 6 tracks and stems.json (not refined yet)."""
    reporter = ProgressReporter()
    reporter.plan(MIX_PLAN)
    download_models(reporter, [MODEL_IDS[MIX_MODEL]])
    reporter.device("separate-mix", device_label())
    reporter.subject("separate-mix", "tracks", STEMS_FROM_MIX)
    with reporter.step("check-memory"):
        require_gpu_memory(vram_needed_mb("separate-stems"))
    stems_dir.mkdir(parents=True, exist_ok=True)
    work_dir = Path(tempfile.mkdtemp(prefix=".separating-", dir=stems_dir))
    timings: dict[str, float] = {}
    started = time.perf_counter()
    try:
        with VramPeak() as vram:
            mix = run_model(reporter, "separate-mix", MIX_MODEL, audio, work_dir, MIX_STEM_NAMES, timings)
        with reporter.step("write-stems"):
            manifest = StemsManifest(SAMPLE_RATE, timings_seconds=timings, peak_vram_mb=float(vram.peak),
                                     versions={"audio-separator": package_version("audio-separator")})
            add_stems(manifest, stems_dir, [(mix, MIX_MODEL)])
            write_manifest(stems_dir / "stems.json", manifest)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
    print(f"Separation: {time.perf_counter() - started:.1f} s, timings {timings}, GPU peak {vram.peak} MB",
          file=sys.stderr)
    return 0


def run_split(stems_dir: Path, source: str) -> int:
    """Karaoke over the vocals or DrumSep over the drums of an already separated work, and adds their tracks to
    stems.json. If the parent track is silent the model does not run: it is recorded in `skipped_models` with the
    reason. In both cases the parent ends up in `split` (the step is done)."""
    split = SPLIT_MODELS[source]
    manifest_path = stems_dir / "stems.json"
    manifest = read_manifest(manifest_path)
    reporter = ProgressReporter()
    reporter.plan(split.plan)
    reporter.subject(split.stage, "tracks", STEM_CHILDREN[source])
    is_audible = is_stem_audible(manifest, source)
    produced: list[tuple[dict[str, Path], str]] = []
    timings: dict[str, float] = {}
    peak = 0.0
    started = time.perf_counter()
    work_dir = Path(tempfile.mkdtemp(prefix=f".{split.stage}-", dir=stems_dir))
    try:
        if is_audible:
            download_models(reporter, [MODEL_IDS[split.model]])
            reporter.device(split.stage, device_label())
            with reporter.step("check-memory"):
                require_gpu_memory(vram_needed_mb(split.stage))
            with VramPeak() as vram:
                produced.append((run_model(reporter, split.stage, split.model, stems_dir / f"{source}.{STEM_FORMAT}",
                                           work_dir, split.names, timings, pass_count(split.model)), split.model))
                peak = float(vram.peak)
        else:
            for planned in split.plan[:-1]:
                reporter.skip(planned.id)
        with reporter.step("write-stems"):
            # Read again: the other separation (vocals or drums) may have written the manifest while this model ran.
            manifest = read_manifest(manifest_path)
            replaced = set(STEM_CHILDREN[source])
            manifest.stems = [stem for stem in manifest.stems if stem.name not in replaced]
            if is_audible:
                manifest.skipped_models.pop(split.model, None)
                manifest.timings_seconds.update(timings)
                manifest.peak_vram_mb = max(manifest.peak_vram_mb, peak)
                add_stems(manifest, stems_dir, produced)
            else:
                manifest.skipped_models[split.model] = split.skip_reason
            manifest.mark_split(source)
            write_manifest(manifest_path, manifest)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
    print(f"{split.stage}: {time.perf_counter() - started:.1f} s, skipped {manifest.skipped_models}, "
          f"GPU peak {peak} MB, RAM peak {resource_budget.read_peak_resident_mb()} MB", file=sys.stderr)
    return 0


def wait_for_free_vram(needed_mb: int) -> None:
    """Waits (up to VRAM_MAX_WAIT_SECONDS) for the GPU to have `needed_mb` free; otherwise fails with a code."""
    if not uses_gpu():
        return
    waited = 0
    while True:
        free = resource_budget.read_free_vram_mb(can_import_torch=True)
        if free is None:
            if gpu_backend() == MPS:
                return
            raise CodedError("separation-no-gpu", "the GPU does not report its free memory")
        if free >= needed_mb:
            return
        if waited >= VRAM_MAX_WAIT_SECONDS:
            raise CodedError("separation-low-memory", f"{free} MB free", free_mb=free, needed_mb=needed_mb)
        time.sleep(VRAM_WAIT_SECONDS)
        waited += VRAM_WAIT_SECONDS


def chunked(items: list[str], size: int) -> list[list[str]]:
    return [items[start:start + size] for start in range(0, len(items), size)]


def collect_head(stem: str, head: str, signal: np.ndarray, input_db: float, stems_dir: Path,
                 thresholds: curation.Thresholds) -> curation.Head:
    """Measures a head. Only above -30 dB relative to the input is it written to disk and its envelope measured
    (MEGA-03); the rest stays as a head without content, which the curation discards with its reason."""
    level = round(curation.signal_level_db(signal) - input_db, 2)
    key = f"{stem}/{head}"
    if level <= mega_others.HEAD_LEVEL_FLOOR_DB:
        return curation.Head(key, head, stem, level, input_db)
    target = stems_dir / HEADS_DIR_NAME / stem / f"{head}.{STEM_FORMAT}"
    target.parent.mkdir(parents=True, exist_ok=True)
    soundfile.write(str(target), signal.T, SAMPLE_RATE, subtype="PCM_24")
    written, _ = soundfile.read(str(target), dtype="float32", always_2d=True)
    rms, band = curation.frame_features(written.mean(1), SAMPLE_RATE)
    active_seconds, active_pct = curation.active_stats(rms, input_db - thresholds.active_floor_db)
    return curation.Head(key, head, stem, level, input_db, band, rms, active_seconds, active_pct)


def run_pass(model, batch: list[str], stem: str, mix: np.ndarray, input_db: float, stems_dir: Path,
             thresholds: curation.Thresholds) -> dict[str, curation.Head]:
    """A Mega pass: waits for the GPU, separates the heads of `batch` and writes and measures each one. The signals of
    the pass are released on return, before the next one (so RAM holds a single pass at a time)."""
    wait_for_free_vram(vram_needed_mb("separate-others"))
    model.prune(batch)
    outputs = model.separate(mix)
    model.release_heads()
    return {f"{stem}/{head}": collect_head(stem, head, signal, input_db, stems_dir, thresholds)
            for head, signal in outputs.items()}


def sum_folds(manifest: StemsManifest, stems_dir: Path, folds: list[dict]) -> list[dict]:
    """Adds each fold to its SW track and writes the summed track (folded/<track>.flac) with its levels (MEGA-07)."""
    sums = []
    by_target: dict[str, list[dict]] = {}
    for fold in folds:
        by_target.setdefault(fold["target"], []).append(fold)
    for target, items in by_target.items():
        entry = manifest.entry(target)
        if entry is None:
            raise CodedError("stems-unreadable", f"there is no {target} track to fold into", path=str(stems_dir))
        base, _ = soundfile.read(str(stems_dir / entry.file), dtype="float32", always_2d=True)
        added = []
        for fold in items:
            stem, head = fold["key"].split("/")
            signal, _ = soundfile.read(str(stems_dir / HEADS_DIR_NAME / stem / f"{head}.{STEM_FORMAT}"),
                                       dtype="float32", always_2d=True)
            added.append(signal)
        summed, levels = curation.fold_into(base, added)
        target_file = stems_dir / FOLDED_DIR_NAME / f"{target}.{STEM_FORMAT}"
        target_file.parent.mkdir(parents=True, exist_ok=True)
        soundfile.write(str(target_file), summed, SAMPLE_RATE, subtype="PCM_24")
        sums.append({"target": target, "file": f"{FOLDED_DIR_NAME}/{target_file.name}",
                     "heads": [fold["key"] for fold in items], **levels})
    return sums


def curation_payload(manifest: StemsManifest, heads: dict[str, curation.Head], result: dict, thresholds: curation.Thresholds,
                     other_input_db: float, sums: list[dict], sources: dict[str, Path]) -> dict:
    """Content of curation.json: stored heads, units, folds, doubtful, discarded and reference heads (MEGA-13)."""
    written = [{"key": head.key, "head": head.head, "stem": head.stem, "level_db": head.level_db,
                "input_db": head.input_level_db, "file": f"{HEADS_DIR_NAME}/{head.stem}/{head.head}.{STEM_FORMAT}"}
               for head in heads.values() if head.band is not None]
    discarded_keys = {entry["key"] for entry in result["discarded"]}
    discarded = list(result["discarded"]) + [
        {"key": head.key, "head": head.head, "stem": head.stem, "kind": "empty", "level_db": head.level_db,
         "reason": curation.empty_reason(head, thresholds)}
        for head in heads.values() if head.band is None and head.key not in discarded_keys]
    references = [{"key": head.key, "head": head.head, "level_db": head.level_db}
                  for head in heads.values() if head.stem == OTHERS_STEM and head.head in mega_others.GUITAR_HEADS]
    questions = [track for track in curation.iterate_tracks(result["units"]) if track["doubtful"]]
    return {
        "source": {"stem": OTHERS_STEM, "file": manifest.entry(OTHERS_STEM).file, "input_db": other_input_db,
                   "extra_stems": sorted(sources)},
        "checkpoint": {"model": mega_others.MEGA_CHECKPOINT_NAME, "sha256": mega_others.MEGA_CHECKPOINT_SHA256},
        "heads": written,
        "units": result["units"],
        "questions": questions,
        "discarded": discarded,
        "folds": sums,
        "reference_heads": references,
        "user_decisions": [],
        "thresholds": result["thresholds"],
    }


def download_models(reporter: ProgressReporter | None, model_ids: list[str], directory: Path = MODEL_DIR) -> None:
    """First use (OSS-06): downloads the weights missing in `directory` from their origin and verifies the others by
    sha256. With `reporter`, the `download-model` step shows progress in bytes and is skipped if there was nothing to
    download."""
    files = model_files(*model_ids)
    if reporter is None:
        ensure_model_files(files, directory)
        return
    if not missing_model_files(directory, files):
        ensure_model_files(files, directory)
        reporter.skip("download-model")
        return
    with reporter.step("download-model"):
        ensure_model_files(files, directory,
                           lambda done, total: reporter.update("download-model", done, total or None, "bytes"))


def separate_heads(model, sources: dict[str, tuple[Path, list[str]]], pass_size: int, reporter: ProgressReporter,
                   stems_dir: Path, thresholds: curation.Thresholds) -> tuple[dict[str, curation.Head], float]:
    """Runs every pass of the Mega over each source and returns the measured heads and the input level of "others"."""
    heads: dict[str, curation.Head] = {}
    other_input_db = SILENCE_DBFS
    passes_total = sum(len(chunked(names, pass_size)) for _, names in sources.values())
    done = 0
    for stem, (audio, names) in sources.items():
        signal, _ = soundfile.read(str(audio), dtype="float32", always_2d=True)
        mix = signal.T
        input_db = curation.signal_level_db(mix)
        if stem == OTHERS_STEM:
            other_input_db = input_db
        for batch in chunked(names, pass_size):
            reporter.subject("separate-others", "heads", batch, done + 1, passes_total)
            heads.update(run_pass(model, batch, stem, mix, input_db, stems_dir, thresholds))
            done += 1
            reporter.update("separate-others", done, passes_total, "blocks")
        del signal, mix
    return heads, other_input_db


def drop_extra_source_units(result: dict, extra_stems: list[str]) -> None:
    """The extra sources only serve as a reference (they cover heads, receive folds and their discards are measured
    the same way): they do not show up as tracks of their own."""
    extra_prefixes = tuple(f"{stem}/" for stem in extra_stems)
    result["units"] = [unit for unit in result["units"]
                       if not str((unit.get("track") or unit).get("key", "")).startswith(extra_prefixes)]


def run_others(stems_dir: Path, extra_sources: dict[str, Path] | None = None) -> int:
    """53-head Mega over "others" (and, in development only, over extra sources), curation and curation.json.
    If "others" is silent the stage does not apply: it writes nothing and stays with its reason in the manifest."""
    manifest = read_manifest(stems_dir / "stems.json")
    reporter = ProgressReporter()
    reporter.plan(OTHERS_PLAN)
    if not is_stem_audible(manifest, OTHERS_STEM):
        for planned in OTHERS_PLAN:
            reporter.skip(planned.id)
        return 0
    checkpoint = MEGA_DIR / mega_others.MEGA_CHECKPOINT_NAME
    config_path = MEGA_DIR / mega_others.MEGA_CONFIG_NAME
    download_models(reporter, [MEGA_MODEL_ID], MEGA_DIR)
    # The pass size is read once: the memory check and the model must use the same one.
    pass_size = resource_budget.pick_mega_pass_size(read_free_vram_if_gpu())
    with reporter.step("check-memory"):
        require_gpu_memory(vram_needed_mb("separate-others", pass_size))
    from mega_model import MegaModel, read_head_names
    head_names = read_head_names(config_path)
    reporter.device("separate-others", device_label())
    sources = {OTHERS_STEM: (stems_dir / f"{OTHERS_STEM}.{STEM_FORMAT}", head_names)}
    for stem, path in (extra_sources or {}).items():
        sources[stem] = (path, list(DEV_SOURCE_HEADS))
    thresholds = curation.Thresholds()
    started = time.perf_counter()
    with VramPeak() as vram, reporter.step("separate-others"):
        model = MegaModel(checkpoint, config_path, pass_size)
        heads, other_input_db = separate_heads(model, sources, pass_size, reporter, stems_dir, thresholds)
    separated = {entry.name: entry.rms_dbfs for entry in manifest.stems if entry.name != OTHERS_STEM}
    covered = curation.covered_heads(separated, thresholds.separated_floor_db)
    result = curation.curate(heads, thresholds, covered)
    extra_sources_used = {name: path for name, (path, _) in sources.items() if name != OTHERS_STEM}
    drop_extra_source_units(result, list(extra_sources_used))
    with reporter.step("write-curation"):
        sums = sum_folds(manifest, stems_dir, result["folds"])
        payload = curation_payload(manifest, heads, result, thresholds, other_input_db, sums, extra_sources_used)
        curation.write_curation_manifest(stems_dir / curation.CURATION_FILE_NAME, payload)
    print(f"Others: {time.perf_counter() - started:.1f} s, heads {len(heads)}, GPU peak {vram.peak} MB, "
          f"RAM peak {resource_budget.read_peak_resident_mb()} MB", file=sys.stderr)
    return 0


def add_stems(manifest: StemsManifest, stems_dir: Path, produced: list[tuple[dict[str, Path], str]]) -> None:
    """Moves the tracks from the work folder to the final one and adds them to the manifest with their level."""
    for stems, model_name in produced:
        manifest.models[model_name] = ",".join(stems)
        for name, path in stems.items():
            target = stems_dir / path.name
            path.replace(target)
            manifest.stems.append(StemEntry(name, target.name, model_name, rms_dbfs(target)))


def run_excerpt(audio: Path, start: float, seconds: float, output: Path) -> int:
    """BS-Roformer-SW over a stretch and the energy (sum of squares) of each track, to decide solo piano.
    If the GPU or memory is missing it reports the error through the protocol: the caller (detect_mode) keeps it."""
    try:
        require_gpu_memory(vram_needed_mb("separate-stems"))
        download_models(None, [MODEL_IDS[MIX_MODEL]])
    except CodedError as error:
        ProgressReporter().fail("check-stems", error.info)
        raise
    with tempfile.TemporaryDirectory(prefix="zapada-excerpt-") as scratch:
        scratch_dir = Path(scratch)
        info = soundfile.info(str(audio))
        first = int(start * info.samplerate)
        samples, rate = soundfile.read(str(audio), start=first, frames=int(seconds * info.samplerate),
                                       dtype="float32", always_2d=True)
        excerpt = scratch_dir / "excerpt.wav"
        soundfile.write(str(excerpt), samples, rate)
        started = time.perf_counter()
        produced = separate_with(MIX_MODEL, excerpt, scratch_dir / "stems", MIX_STEM_NAMES)
        energy = {}
        for name, path in produced.items():
            stem, _ = soundfile.read(str(path), dtype="float32", always_2d=True)
            energy[name] = float(np.sum(np.square(stem, dtype=np.float64)))
        write_text_atomically(output, json.dumps({"energy": energy, "seconds": round(time.perf_counter() - started, 1)}))
    return 0


def parse_extra_sources(assignments: list[str]) -> dict[str, Path]:
    """`STEM=FILE` of --extra-source; a value without "=" is a usage error."""
    sources = {}
    for assignment in assignments:
        stem, separator, path = assignment.partition("=")
        if not separator or not stem or not path:
            raise CodedError("separation-bad-source", assignment)
        sources[stem] = Path(path)
    return sources


def main() -> int:
    parser = argparse.ArgumentParser(description="Instrument separation")
    commands = parser.add_subparsers(dest="command", required=True)
    mix = commands.add_parser("mix")
    mix.add_argument("audio", type=Path)
    mix.add_argument("stems_dir", type=Path)
    for source in SPLIT_MODELS:
        commands.add_parser(source).add_argument("stems_dir", type=Path)
    others = commands.add_parser("others")
    others.add_argument("stems_dir", type=Path)
    # Development only: extra sources (STEM=FILE) to reproduce the curated.json of a sample work; the app does not pass them.
    others.add_argument("--extra-source", action="append", default=[], help=argparse.SUPPRESS)
    excerpt = commands.add_parser("excerpt")
    excerpt.add_argument("audio", type=Path)
    excerpt.add_argument("start", type=float)
    excerpt.add_argument("seconds", type=float)
    excerpt.add_argument("output", type=Path)
    args = parser.parse_args()
    prepare_device()
    if args.command == "mix":
        return run_mix(args.audio, args.stems_dir)
    if args.command in SPLIT_MODELS:
        return run_split(args.stems_dir, args.command)
    if args.command == "others":
        return run_others(args.stems_dir, parse_extra_sources(args.extra_source))
    return run_excerpt(args.audio, args.start, args.seconds, args.output)


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
