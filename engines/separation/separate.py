"""Separates the instruments of a work with audio-separator (runs with the single environment, `separation` extra).

Five commands:
  mix <audio> <stems-folder>         BS-Roformer-SW over the mix (vocals, drums, bass, guitar, piano, others).
                                     Writes the 6 FLAC tracks and stems.json (separate-stems stage).
  curate <audio> <stems-folder>      Measures the 6 tracks against the mix, classifies the drums track as a drum kit
                                     or percussion (EfficientAT, CPU) and curates them: the empty ones and the leaks go
                                     to Discarded (curate-stems stage, writes curation.json).
  vocals <stems-folder>              Karaoke over the vocals (lead and backing); adds its tracks to stems.json
                                     (separate-vocals stage). It does not run if the vocals went to Discarded.
  drums <stems-folder>               DrumSep over the drums (kick, snare, toms, hi-hat, ride, crash); adds its
                                     tracks to stems.json (separate-drums stage). Percussion keeps its tracks that are
                                     not near empty, named by their sound. It does not run if the drums went to
                                     Discarded or are still a question.
  others <stems-folder>              53-head Mega over "others" (fp16, passes of 8, GPU emptied between passes);
                                     writes the heads above -30 dB, their envelopes and the curation into
                                     curation.json (separate-others stage). --extra-source is for development only.

Each model is loaded once and released (with its GPU memory) before the next one (the GPU is shared and two do
not fit at once). Before loading anything the free GPU memory is checked and, if it is not enough, the job fails with a
clear error: a foreign process is never touched. Progress goes out through the zapada.progress protocol, in blocks of
the model.
"""
from __future__ import annotations

import argparse
import gc
import logging
import os
import shutil
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path

import numpy as np
import soundfile

from zapada.errors import CodedError, ErrorInfo, is_gpu_memory_exception, run_cli
from zapada.files import file_lock, write_json_atomically
from zapada.progress import (
    CPU_DEVICE,
    FOUND_SUBJECT,
    PHASE_DOWNLOADING_MODEL,
    PHASE_LOADING_MODEL,
    PHASE_WAITING_FOR_MEMORY,
    PlannedStep,
    ProgressReporter,
)
from zapada.runtime import resource_budget
from zapada.runtime.device import (
    CPU,
    MPS,
    empty_cache,
    progress_device,
    read_preference,
    report_device,
    resolve_backend,
    select_device,
    torch_device_name,
)
from zapada.runtime.engine_options import limit_passes, wants_reduced_memory
from zapada.runtime.model_downloads import (
    ensure_model_files,
    load_models,
    missing_model_files,
    model_files,
    models_directory,
)
from zapada.runtime.resource_budget import vram_needed_mb
from zapada.separation import curated_tracks, curation, recuration, stem_naming, track_classifier
from zapada.separation.percussion_tracks import (
    NAME_PERCUSSION_STEP,
    PERCUSSION_STEP,
    PERCUSSION_TRACKS_FILE_NAME,
    found_items,
    write_percussion_tracks,
)
from zapada.separation.recuration import (
    HEADS_DIR_NAME,
    head_features_file,
    read_previous_curation_payload,
    read_stem_features,
    recurate_payload,
    stem_features_file,
    write_features,
)
from zapada.separation.stem_curation import (
    DEFAULT_SENSITIVITY,
    Thresholds,
    read_stem_curation,
    split_skip_reason,
    stem_of_key,
    thresholds_for,
)
from zapada.separation.stems import (
    DRUMS_STEM,
    OTHERS_STEM,
    SILENCE_DBFS,
    SPLIT_MODEL_FILES,
    STEM_CHILDREN,
    STEM_FORMAT,
    STEMS_FROM_MIX,
    VOCALS_STEM,
    StemEntry,
    StemsManifest,
    read_manifest,
    write_manifest,
)
from zapada.transcription import percussion_classifier, percussion_outputs
from zapada.transcription.drum_hits import read_mono

sys.path.insert(0, str(Path(__file__).resolve().parent))
import drums_kind
import mega_others
import track_names

# Weights folder: Zapada Studio's XDG cache or ZAPADA_SEPARATOR_MODELS; they are missing until first use.
MODEL_DIR = models_directory()
MIX_MODEL = "BS-Roformer-SW.ckpt"
VOCALS_MODEL = SPLIT_MODEL_FILES[VOCALS_STEM]
DRUMS_MODEL = SPLIT_MODEL_FILES[DRUMS_STEM]
# Id of each model in the weights manifest (zapada/runtime/separation_models.json).
MODEL_IDS = {MIX_MODEL: "bs-roformer-sw", VOCALS_MODEL: "bs-roformer-karaoke", DRUMS_MODEL: "mdx23c-drumsep",
             drums_kind.EFFICIENTAT_CHECKPOINT_NAME: drums_kind.EFFICIENTAT_MODEL_ID}
MEGA_MODEL_ID = mega_others.MEGA_MODEL_ID
SAMPLE_RATE = 44100
# Passes (overlap) of the karaoke model: set here and not inherited from the model's YAML.
VOCALS_PASSES = 4
MDXC_DEFAULT_PARAMS = {"segment_size": 256, "override_model_segment_size": False, "batch_size": None, "overlap": None,
                       "pitch_shift": 0}
# Name each model gives its tracks (lowercase) and the name it is stored under in the work.
MIX_STEM_NAMES = {name: name for name in STEMS_FROM_MIX}
VOCALS_STEM_NAMES = {"vocals": "lead_vocals", "instrumental": "backing_vocals"}
DRUMS_STEM_NAMES = {"kick": "kick", "snare": "snare", "toms": "toms", "hh": "hi_hat", "ride": "ride", "crash": "crash"}
VRAM_SAMPLE_SECONDS = 0.3
# Threads that write and measure the heads of a pass while the GPU runs the next one: 8 heads of 3 minutes take
# about 1.3 s on 4 threads against about 20 s of GPU per pass (docs/app.md).
HEAD_WRITER_THREADS = 4
MIX_GROUP = "separate-stems"
MIX_PLAN = (PlannedStep("download-model", 2, MIX_GROUP), PlannedStep("check-memory", 1, MIX_GROUP),
            PlannedStep("separate-mix", 8, MIX_GROUP), PlannedStep("write-stems", 1, MIX_GROUP))


CURATE_GROUP = "curate-stems"
CURATE_PLAN = (PlannedStep("download-model", 1, CURATE_GROUP), PlannedStep("measure-stems", 3, CURATE_GROUP),
               PlannedStep("classify-drums", 2, CURATE_GROUP), PlannedStep("name-stems", 2, CURATE_GROUP),
               PlannedStep("write-curation", 1, CURATE_GROUP))


@dataclass(frozen=True)
class SplitModel:
    """A separation of a parent track into its children: its stage (which is also the id of the group and of its model
    step), the model, the track it separates and the name of its tracks."""

    stage: str
    model: str
    source: str
    names: dict[str, str]
    weight: float

    @property
    def plan(self) -> tuple[PlannedStep, ...]:
        return (PlannedStep("download-model", 2, self.stage), PlannedStep("check-memory", 1, self.stage),
                PlannedStep(self.stage, self.weight, self.stage), PlannedStep("write-stems", 1, self.stage))


SPLIT_MODELS = {
    "vocals": SplitModel("separate-vocals", VOCALS_MODEL, "vocals", VOCALS_STEM_NAMES, 10),
    "drums": SplitModel("separate-drums", DRUMS_MODEL, "drums", DRUMS_STEM_NAMES, 5),
}
# Percussion drums: DrumSep under its own step, then the vote that names its tracks (CPU, about 2 s per minute of each
# kept track, docs/app.md "Percussion split into tracks").
PERCUSSION_PLAN = (PlannedStep("download-model", 2, "separate-drums"), PlannedStep("check-memory", 1, "separate-drums"),
                   PlannedStep(PERCUSSION_STEP, 5, "separate-drums"), PlannedStep(NAME_PERCUSSION_STEP, 2,
                                                                                  "separate-drums"),
                   PlannedStep("write-stems", 1, "separate-drums"))


OTHERS_GROUP = "separate-others"
OTHERS_PLAN = (PlannedStep("download-model", 2, OTHERS_GROUP), PlannedStep("check-memory", 1, OTHERS_GROUP),
               PlannedStep("separate-others", 20, OTHERS_GROUP), PlannedStep("write-curation", 1, OTHERS_GROUP))
MEGA_DIR = Path(os.environ.get("ZAPADA_MEGA_MODELS", str(MODEL_DIR)))
# Heads requested from the development tracks (extra sources, only to reproduce the curated.json of a sample work).
DEV_SOURCE_HEADS = ("accordion", "bowed_strings", "double-bass", "keys", "organ", "piano", "strings", "violin")
VRAM_WAIT_SECONDS = 15
VRAM_MAX_WAIT_SECONDS = 900


def pass_count(model_name: str) -> int | None:
    """Passes of a model: the karaoke sets them (4) and the others use their default (None), both capped by the
    separation quality of Settings (`engine_options`; maximum leaves them as they are)."""
    return limit_passes(VOCALS_PASSES if model_name == VOCALS_MODEL else None)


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


def prepare_device() -> None:
    """On the CPU it hides the GPU from torch (before audio-separator loads it; `CUDA_VISIBLE_DEVICES` applies to NVIDIA
    and `HIP_VISIBLE_DEVICES` to AMD), sets the threads and lowers the priority."""
    if uses_gpu():
        return
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
    os.environ["HIP_VISIBLE_DEVICES"] = ""
    import torch
    select_device(torch)


def announce_memory_wait(reporter: ProgressReporter, step: str) -> Callable[[int, int], None]:
    """What a step tells the app when it has to wait for graphics memory another program holds."""
    return lambda free_mb, needed_mb: reporter.phase(step, PHASE_WAITING_FOR_MEMORY, free_mb=free_mb,
                                                     needed_mb=needed_mb)


def fit_gpu_memory(stage: str, on_wait: Callable[[int, int], None] | None = None) -> resource_budget.GpuFit:
    """How `stage` runs with the VRAM it has: the normal way, the memory-saving one (half precision) or, for the Mega,
    a narrower pass. It waits a little for the memory other steps of the app hold; if not even the lightest way fits it
    fails with the least it needs. On the CPU it asks for no VRAM."""
    fit, free = resource_budget.wait_for_gpu_fit(stage, read_free_vram_if_gpu, wants_reduced_memory(),
                                                 on_wait=on_wait)
    if free is not None and not fit.fits:
        raise CodedError("separation-low-memory", f"{free} MB free", free_mb=free, needed_mb=fit.needed_mb)
    return fit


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


def build_separator(output_dir: Path, passes: int | None = None, is_half: bool = False):
    """audio-separator's separator. `passes` sets the passes (overlap) of the MDXC model; None leaves the model default
    (inference.num_overlap of its YAML), which is what must be avoided for the karaoke. `is_half` runs the model in half
    precision on the GPU (the memory-saving way: less VRAM and as good, measured in resource_budget)."""
    import torch
    from audio_separator.separator import Separator
    mdxc_params = dict(MDXC_DEFAULT_PARAMS, **({"overlap": passes} if passes is not None else {}))
    separator = Separator(model_file_dir=str(MODEL_DIR), output_dir=str(output_dir), output_format=STEM_FORMAT.upper(),
                          sample_rate=SAMPLE_RATE, normalization_threshold=1.0, log_level=logging.WARNING,
                          mdxc_params=mdxc_params, use_native_fp16=is_half and uses_gpu() and gpu_backend() != MPS)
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
                  passes: int | None = None, is_half: bool = False) -> dict[str, Path]:
    """Runs a model and returns {name in the work: file}; fails if the model did not deliver an expected track.
    It releases the separator and the GPU memory when done, also on failure."""
    separator = build_separator(output_dir, passes, is_half)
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


def announce_model_load(reporter: ProgressReporter, step: str, model_name: str) -> None:
    """The model is read into memory before the first block: tell which one, how big and on which processor."""
    model = load_models()[MODEL_IDS[model_name]]
    reporter.phase(step, PHASE_LOADING_MODEL, model=f"model:{model.id}", size_mb=round(model.weights.size / 1_000_000),
                   device=progress_device(gpu_backend()))


def run_model(reporter: ProgressReporter, step: str, model_name: str, audio: Path, output_dir: Path,
              names: dict[str, str], timings: dict[str, float], passes: int | None = None,
              is_half: bool = False) -> dict[str, Path]:
    with reporter.step(step):
        route_block_progress(lambda done, total: reporter.update(step, done, total, "blocks"))
        announce_model_load(reporter, step, model_name)
        started = time.perf_counter()
        produced = separate_with(model_name, audio, output_dir, names, passes, is_half)
        timings[step] = round(time.perf_counter() - started, 1)
    return produced


def run_mix(audio: Path, stems_dir: Path) -> int:
    """BS-Roformer-SW over the mix: writes the 6 tracks and stems.json (vocals and drums not split yet)."""
    reporter = ProgressReporter()
    reporter.plan(MIX_PLAN)
    download_models(reporter, [MODEL_IDS[MIX_MODEL]])
    report_device(reporter, "separate-mix", gpu_backend())
    reporter.subject("separate-mix", "tracks", STEMS_FROM_MIX)
    with reporter.step("check-memory"):
        fit = fit_gpu_memory("separate-stems", announce_memory_wait(reporter, "check-memory"))
    stems_dir.mkdir(parents=True, exist_ok=True)
    work_dir = Path(tempfile.mkdtemp(prefix=".separating-", dir=stems_dir))
    timings: dict[str, float] = {}
    started = time.perf_counter()
    try:
        with VramPeak() as vram:
            mix = run_model(reporter, "separate-mix", MIX_MODEL, audio, work_dir, MIX_STEM_NAMES, timings,
                            is_half=fit.is_reduced)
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
    stems.json. If the curation sent the parent track to Discarded, or the drums are still the question "drum kit or
    percussion?", the model does not run: it is recorded in `skipped_models` with the reason. Percussion goes through
    DrumSep too: its near-empty tracks go and the others are named by their sound (`split_percussion`). In every case
    the parent ends up in `split` (the step is done)."""
    split = SPLIT_MODELS[source]
    manifest_path = stems_dir / "stems.json"
    verdict = read_stem_curation(stems_dir / curation.CURATION_FILE_NAME)
    skip_reason = split_skip_reason(verdict, source)
    is_percussion = not skip_reason and source == DRUMS_STEM and verdict is not None and verdict.is_percussion
    plan = PERCUSSION_PLAN if is_percussion else split.plan
    model_step = PERCUSSION_STEP if is_percussion else split.stage
    reporter = ProgressReporter()
    reporter.plan(plan)
    if source != DRUMS_STEM:
        # The drums name no tracks while they run: DrumSep always lists its 6 pieces and percussion keeps only some of
        # them, so what the step found goes in its `found` subject once it ends.
        reporter.subject(model_step, "tracks", STEM_CHILDREN[source])
    produced: dict[str, Path] = {}
    percussion_lanes: dict[str, tuple[str, ...]] | None = None
    timings: dict[str, float] = {}
    peak = 0.0
    started = time.perf_counter()
    work_dir = Path(tempfile.mkdtemp(prefix=f".{split.stage}-", dir=stems_dir))
    try:
        if not skip_reason:
            download_models(reporter, [MODEL_IDS[split.model], *([percussion_classifier.MODEL_ID] if is_percussion
                                                                   else [])])
            report_device(reporter, model_step, gpu_backend())
            with reporter.step("check-memory"):
                fit = fit_gpu_memory(split.stage, announce_memory_wait(reporter, "check-memory"))
            with VramPeak() as vram:
                produced = run_model(reporter, model_step, split.model, stems_dir / f"{source}.{STEM_FORMAT}",
                                     work_dir, split.names, timings, pass_count(split.model), fit.is_reduced)
                peak = float(vram.peak)
            if is_percussion:
                produced, percussion_lanes = split_percussion(reporter, stems_dir / f"{source}.{STEM_FORMAT}",
                                                              produced, timings)
            if source == DRUMS_STEM:
                # What it kept, for the row of the step once it ends: the pieces of a kit, the named tracks of
                # percussion.
                reporter.subject(model_step, FOUND_SUBJECT,
                                 found_items(percussion_lanes) if percussion_lanes is not None else list(produced))
        else:
            for planned in plan[:-1]:
                reporter.skip(planned.id, ErrorInfo(skip_reason))
        with reporter.step("write-stems"):
            # Read again: the other separation (vocals or drums) may have written the manifest while this model ran.
            manifest = read_manifest(manifest_path)
            replaced = set(STEM_CHILDREN[source])
            manifest.stems = [stem for stem in manifest.stems if stem.name not in replaced]
            for stale in replaced - set(produced):
                (stems_dir / f"{stale}.{STEM_FORMAT}").unlink(missing_ok=True)
            if source == DRUMS_STEM and percussion_lanes is not None:
                write_percussion_tracks(stems_dir / PERCUSSION_TRACKS_FILE_NAME, percussion_lanes)
            elif source == DRUMS_STEM:
                (stems_dir / PERCUSSION_TRACKS_FILE_NAME).unlink(missing_ok=True)
            if not skip_reason:
                manifest.skipped_models.pop(split.model, None)
                manifest.timings_seconds.update(timings)
                manifest.peak_vram_mb = max(manifest.peak_vram_mb, peak)
                add_stems(manifest, stems_dir, [(produced, split.model)])
            else:
                manifest.skipped_models[split.model] = skip_reason
            manifest.mark_split(source)
            write_manifest(manifest_path, manifest)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
    print(f"{split.stage}: {time.perf_counter() - started:.1f} s, skipped {manifest.skipped_models}, "
          f"percussion {percussion_lanes}, GPU peak {peak} MB, RAM peak {resource_budget.read_peak_resident_mb()} MB",
          file=sys.stderr)
    return 0


def split_percussion(reporter: ProgressReporter, parent: Path, produced: dict[str, Path],
                     timings: dict[str, float]) -> tuple[dict[str, Path], dict[str, tuple[str, ...]]]:
    """The DrumSep tracks of percussion that stay (not near empty against the whole drums) and the lanes each one is
    named after, by the vote of the percussion classifier (zapada.transcription.percussion_outputs). On the CPU."""
    reporter.device(NAME_PERCUSSION_STEP, CPU_DEVICE)
    with reporter.step(NAME_PERCUSSION_STEP):
        started = time.perf_counter()
        levels = {track: rms_dbfs(path) for track, path in produced.items()}
        kept = percussion_outputs.kept_outputs(levels, rms_dbfs(parent))
        outputs = {track: read_mono(produced[track]) for track in kept}
        lanes = percussion_outputs.name_outputs(
            outputs, read_mono(parent), percussion_classifier.load_classifier(),
            lambda done, total: reporter.update(NAME_PERCUSSION_STEP, done, total, "tracks"))
        timings[NAME_PERCUSSION_STEP] = round(time.perf_counter() - started, 1)
    print(f"Percussion tracks: levels {levels}, kept {kept}, lanes {lanes}", file=sys.stderr)
    return {track: produced[track] for track in kept}, lanes


def run_curate(audio: Path, stems_dir: Path) -> int:
    """curate-stems: measures the 6 SW tracks against the mix, tells a drum kit from orchestral percussion in the
    drums track (EfficientAT on the CPU) and curates them (recuration.write_stem_curation)."""
    reporter = ProgressReporter()
    reporter.plan(CURATE_PLAN)
    started = time.perf_counter()
    manifest = read_manifest(stems_dir / "stems.json")
    reporter.device("measure-stems", CPU_DEVICE)
    with reporter.step("measure-stems"):
        mix_part, stem_features = recuration.measure_mix_stems(audio, stems_dir, manifest)
        write_features(stem_features_file(stems_dir), stem_features)
    drums = recuration.drums_to_classify(mix_part)
    classification = None
    download_models(reporter, [track_classifier.MODEL_ID, *([drums_kind.EFFICIENTAT_MODEL_ID] if drums else [])])
    if drums is not None:
        reporter.device("classify-drums", CPU_DEVICE)
        with reporter.step("classify-drums"):
            scores = drums_kind.score_drums(stems_dir / drums["file"],
                                            MODEL_DIR / drums_kind.EFFICIENTAT_CHECKPOINT_NAME)
        classification = {"level_db": drums["level_db"], "model": drums_kind.EFFICIENTAT_CHECKPOINT_NAME, **scores}
    else:
        reporter.skip("classify-drums")
    reporter.device("name-stems", CPU_DEVICE)
    with reporter.step("name-stems"):
        mix_part["naming"] = stem_naming.judge_stems(
            track_names.name_tracks({stem["key"]: stems_dir / stem["file"] for stem in mix_part["stems"]}))
    with reporter.step("write-curation"):
        updated = recuration.write_stem_curation(stems_dir, manifest, mix_part, stem_features, classification)
    print(f"Curate stems: {time.perf_counter() - started:.1f} s, drums {classification}, "
          f"discarded {[entry['key'] for entry in updated['mix']['discarded']]}", file=sys.stderr)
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


def collect_head(stem: str, head: str, signal: np.ndarray, input_db: float, stems_dir: Path) -> curation.Head:
    """Measures a head. Only above -30 dB relative to the input is it written to disk and its envelope measured
   ; the rest stays as a head without content, which every sensitivity discards as empty (its most
    permissive level starts at -28 dB). The active time is measured by the curation, with each level's floor."""
    level = round(curation.signal_level_db(signal) - input_db, 2)
    key = f"{stem}/{head}"
    if level <= mega_others.HEAD_LEVEL_FLOOR_DB:
        return curation.Head(key, head, stem, level, input_db)
    target = stems_dir / HEADS_DIR_NAME / stem / f"{head}.{STEM_FORMAT}"
    target.parent.mkdir(parents=True, exist_ok=True)
    soundfile.write(str(target), signal.T, SAMPLE_RATE, subtype="PCM_24")
    written, _ = soundfile.read(str(target), dtype="float32", always_2d=True)
    rms, band = curation.frame_features(written.mean(1), SAMPLE_RATE)
    return curation.Head(key, head, stem, level, input_db, band, rms)


class HeadWriter:
    """Writes and measures the heads of a pass (collect_head) on HEAD_WRITER_THREADS threads while the GPU runs the
    next pass. At most one earlier pass is still being written, so RAM holds two passes at most."""

    def __init__(self, stems_dir: Path) -> None:
        self.stems_dir = stems_dir
        self.pool = ThreadPoolExecutor(max_workers=HEAD_WRITER_THREADS, thread_name_prefix="mega-heads")
        self.writing: dict[str, Future] = {}
        self.heads: dict[str, curation.Head] = {}

    def __enter__(self) -> HeadWriter:
        return self

    def __exit__(self, *exception) -> None:
        self.pool.shutdown(wait=True, cancel_futures=True)

    def collect_written(self) -> None:
        """Waits for the heads being written (an error of one is raised here)."""
        for key, future in self.writing.items():
            self.heads[key] = future.result()
        self.writing = {}

    def write_pass(self, stem: str, outputs: dict[str, np.ndarray], input_db: float,
                   on_measured: Callable[[list[curation.Head]], None] | None = None) -> None:
        """Starts writing and measuring the heads of a pass; `on_measured`, if given, receives them all once the last
        one is measured (on the writer thread that measured it; not called if one of them failed)."""
        self.collect_written()
        self.writing = {f"{stem}/{head}": self.pool.submit(collect_head, stem, head, signal, input_db, self.stems_dir)
                        for head, signal in outputs.items()}
        if on_measured is not None:
            futures = list(self.writing.values())
            pending = [len(futures)]
            lock = threading.Lock()

            def count_measured(_future: Future) -> None:
                with lock:
                    pending[0] -= 1
                    is_last = pending[0] == 0
                if is_last and all(not future.cancelled() and future.exception() is None for future in futures):
                    on_measured([future.result() for future in futures])

            for future in futures:
                future.add_done_callback(count_measured)

    def finish(self) -> dict[str, curation.Head]:
        self.collect_written()
        return self.heads


def run_pass(model, batch: list[str], upcoming: list[str], mix: np.ndarray,
             on_block: Callable[[int, int], None] | None = None) -> dict[str, np.ndarray]:
    """A Mega pass: separates the heads of `batch` and returns their signals (HeadWriter writes them). `upcoming` are
    the heads of the likely next pass, whose masks the model reads while this one runs. `on_block` reports each block
    of audio the model finishes."""
    model.prune(batch, upcoming)
    try:
        return model.separate(mix, on_block)
    finally:
        model.release_heads()


def fit_next_pass(current: int, heads: int, ceiling: int, read_free_mb: Callable[[], int | None],
                  read_held_mb: Callable[[], int], on_wait: Callable[[int, int], None] | None = None) -> int:
    """Heads for the next Mega pass on the GPU, decided again before each pass for the `heads` still to separate: the
    even split into the fewest passes that fit in the VRAM free now plus what the Mega already holds, up to
    `ceiling`, so it grows when another program frees memory and shrinks when it is short. When not even a single
    head fits it waits for the memory (wait_for_free_vram). Without a reading (Apple) it keeps `current`."""
    free = read_free_mb()
    if free is None:
        return current
    held = read_held_mb()
    pass_size = resource_budget.refit_mega_pass_size(free + held, ceiling, heads=heads)
    needed = vram_needed_mb(resource_budget.MEGA_STAGE, pass_size) + resource_budget.VRAM_MARGIN_MB - held
    if free < needed:
        if on_wait is not None:
            on_wait(free, needed)
        wait_for_free_vram(needed)
    return pass_size


class FoundHeads:
    """The instruments the Mega found so far, reported as each pass is measured: the heads of "other" that pass the
    curation's first filter at the work's sensitivity (`recuration.found_heads`), sent as a `found` subject of
    `separate-others` that grows pass by pass, with the number of the pass just measured. `report_kept` sends at the
    end the heads the curation kept, which replace that list. Called from the writer's threads."""

    def __init__(self, reporter: ProgressReporter, thresholds: Thresholds, covered: dict[str, dict]) -> None:
        self.reporter = reporter
        self.thresholds = thresholds
        self.covered = covered
        self.heads: list[str] = []
        self._lock = threading.Lock()

    def add_pass(self, pass_number: int, passes: int, heads: list[curation.Head]) -> None:
        found = recuration.found_heads(heads, self.thresholds, self.covered)
        with self._lock:
            self.heads.extend(head for head in found if head not in self.heads)
            self.reporter.subject("separate-others", FOUND_SUBJECT, self.heads, pass_number, passes)

    def report_kept(self, payload: dict) -> None:
        self.reporter.subject("separate-others", FOUND_SUBJECT, curated_tracks.kept_heads(payload))


def separate_heads(model, sources: dict[str, tuple[Path, list[str]]], pass_size: int, reporter: ProgressReporter,
                   stems_dir: Path, choose_pass_size: Callable[[int, int], int] | None = None,
                   on_pass_measured: Callable[[int, int, list[curation.Head]], None] | None = None
                   ) -> tuple[dict[str, curation.Head], float]:
    """Runs every pass of the Mega over each source and returns the measured heads and the input level of "others".
    Before each pass `choose_pass_size(current, heads_left)` decides its heads again (on the GPU, from the VRAM free at
    that moment, for the heads of the source still to separate) and the model's slots follow it; a pass that still
    runs out of GPU memory is repeated with half the heads, down to one, and no later pass of the run is wider than
    that half (the reading that chose the failed width would choose it again). The pass count and the blocks of the
    progress are recomputed with each new size. The GPU never waits
    for the disk: the heads of a pass are written while the next one runs (HeadWriter) and the masks of the next pass
    are read while this one runs (`upcoming`). `on_pass_measured(pass_number, passes, heads)` receives the heads of
    each pass once they are measured (FoundHeads)."""
    other_input_db = SILENCE_DBFS
    block_totals = {stem: model.block_count(soundfile.info(str(audio)).frames) for stem, (audio, _) in sources.items()}
    remaining = {stem: list(names) for stem, (_, names) in sources.items()}
    done = 0
    blocks_done = 0
    widest_after_failure = None
    with HeadWriter(stems_dir) as writer:
        for stem, (audio, _) in sources.items():
            signal, _ = soundfile.read(str(audio), dtype="float32", always_2d=True)
            mix = signal.T
            input_db = curation.signal_level_db(mix)
            if stem == OTHERS_STEM:
                other_input_db = input_db
            while remaining[stem]:
                if choose_pass_size is not None:
                    chosen = choose_pass_size(pass_size, len(remaining[stem]))
                    if widest_after_failure is not None and chosen > widest_after_failure:
                        chosen = resource_budget.even_mega_pass_size(len(remaining[stem]), widest_after_failure)
                    pass_size = resize_pass(model, pass_size, chosen)
                batch = remaining[stem][:pass_size]
                upcoming = remaining[stem][len(batch):len(batch) + pass_size]
                passes_left = {name: len(chunked(names, pass_size)) for name, names in remaining.items()}
                passes_total = done + sum(passes_left.values())
                blocks_total = blocks_done + sum(block_totals[name] * count for name, count in passes_left.items())
                reporter.subject("separate-others", "heads", batch, done + 1, passes_total)
                before = blocks_done

                def report_block(block: int, _blocks: int, before: int = before,
                                 blocks_total: int = blocks_total) -> None:
                    reporter.update("separate-others", before + block, blocks_total, "blocks")

                try:
                    outputs = run_pass(model, batch, upcoming, mix, report_block)
                except Exception as error:
                    if not is_gpu_memory_exception(error) or pass_size <= resource_budget.MEGA_MIN_PASS_SIZE:
                        raise
                    print(f"A Mega pass of {pass_size} heads ran out of GPU memory ({error}): it is repeated with "
                          f"{pass_size // 2}", file=sys.stderr)
                    widest_after_failure = pass_size // 2
                    pass_size = resize_pass(model, pass_size, widest_after_failure)
                    continue
                measured = None
                if on_pass_measured is not None:
                    def measured(heads: list[curation.Head], pass_number: int = done + 1,
                                 passes: int = passes_total) -> None:
                        on_pass_measured(pass_number, passes, heads)
                writer.write_pass(stem, outputs, input_db, measured)
                del outputs
                remaining[stem] = remaining[stem][len(batch):]
                done += 1
                blocks_done += block_totals[stem]
            del signal, mix
        return writer.finish(), other_input_db


def resize_pass(model, current: int, pass_size: int) -> int:
    """Moves the model to `pass_size` heads per pass when it changes, logging (stderr, the job's log) the change and
    the free memory."""
    if pass_size != current:
        print(f"Mega pass size {current} -> {pass_size} heads ({resource_budget.describe_free_memory()})",
              file=sys.stderr)
        model.resize_slots(pass_size)
    return pass_size


def mega_payload(previous: dict, manifest: StemsManifest, heads: dict[str, curation.Head], other_input_db: float,
                 sources: dict[str, Path]) -> dict:
    """curation.json with what the Mega measured: the saved heads with their file, every measured head and
    the reference heads. The SW part and the user's decisions about the SW tracks ("mix/<track>", and the lines of an SW
    section, keyed by its bare track) stay; those about the heads of a previous Mega are dropped (its heads were
    replaced)."""
    measured = [{"key": head.key, "head": head.head, "stem": head.stem, "level_db": head.level_db,
                 "input_db": head.input_level_db} for head in heads.values()]
    written = [{**entry, "file": f"{HEADS_DIR_NAME}/{head.stem}/{head.head}.{STEM_FORMAT}"}
               for entry, head in zip(measured, heads.values(), strict=True) if head.band is not None]
    references = [{"key": head.key, "head": head.head, "level_db": head.level_db}
                  for head in heads.values() if head.stem == OTHERS_STEM and head.head in mega_others.GUITAR_HEADS]
    kept = {name: previous[name] for name in ("mix", "drums", "sensitivity") if name in previous}
    return {
        **kept,
        "source": {"stem": OTHERS_STEM, "file": manifest.entry(OTHERS_STEM).file, "input_db": other_input_db,
                   "extra_stems": sorted(sources)},
        "checkpoint": {"model": mega_others.MEGA_CHECKPOINT_NAME, "sha256": mega_others.MEGA_CHECKPOINT_SHA256},
        "heads": written,
        "measured": measured,
        "reference_heads": references,
        "user_decisions": [decision for decision in previous.get("user_decisions", [])
                           if stem_of_key(str(decision.get("key", ""))) is not None
                           or "/" not in str(decision.get("key", ""))],
    }


def name_saved_heads(saved_heads: list[dict], stems_dir: Path) -> dict:
    """What our track instrument classifier hears in each saved head of the Mega: the `naming` part of
    curation.json. Every saved head is judged, not only the units of this sensitivity, so changing the sensitivity
    picks the suggestions again without listening."""
    return track_names.name_tracks({entry["key"]: stems_dir / entry["file"] for entry in saved_heads})


def download_models(reporter: ProgressReporter | None, model_ids: list[str], directory: Path = MODEL_DIR) -> None:
    """First use: downloads the weights missing in `directory` from their origin and verifies the others by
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
        missing = missing_model_files(directory, files)
        reporter.phase("download-model", PHASE_DOWNLOADING_MODEL, model=f"model:{model_ids[0]}",
                       size_mb=round(sum(model_file.size for model_file in missing) / 1_000_000))
        ensure_model_files(files, directory,
                           lambda done, total: reporter.update("download-model", done, total or None, "bytes"))


def pick_pass_size(others_audio: Path, ram_limit: int) -> int:
    """Heads per Mega pass: on a GPU the even split into the fewest passes that fit the free VRAM and `ram_limit`; on
    the CPU the widest the free RAM holds for this audio (every pass repeats the whole trunk, so fewer passes is the
    biggest saving without VRAM limit)."""
    if uses_gpu():
        pass_size = resource_budget.pick_mega_pass_size(read_free_vram_if_gpu())
        return min(pass_size, resource_budget.even_mega_pass_size(resource_budget.MEGA_HEAD_COUNT, ram_limit))
    info = soundfile.info(str(others_audio))
    return resource_budget.pick_cpu_mega_pass_size(resource_budget.read_available_ram_mb(), info.frames,
                                                   info.channels)


def read_ram_pass_limit(others_audio: Path) -> int:
    """The widest Mega pass on a GPU the RAM available now holds for this audio (`mega_ram_pass_limit`)."""
    info = soundfile.info(str(others_audio))
    return resource_budget.mega_ram_pass_limit(resource_budget.read_available_ram_mb(), info.frames, info.channels)


def run_others(stems_dir: Path, extra_sources: dict[str, Path] | None = None) -> int:
    """53-head Mega over "others" (and, in development only, over extra sources), the envelopes of the saved heads
    and the curation, into curation.json at the work's sensitivity. If the curation sent "others" to Discarded the
    stage does not apply: it writes nothing."""
    manifest = read_manifest(stems_dir / "stems.json")
    curation_path = stems_dir / curation.CURATION_FILE_NAME
    reporter = ProgressReporter()
    reporter.plan(OTHERS_PLAN)
    stem_curation = read_stem_curation(curation_path)
    if stem_curation is not None and not stem_curation.is_kept(OTHERS_STEM):
        for planned in OTHERS_PLAN:
            reporter.skip(planned.id)
        return 0
    checkpoint = MEGA_DIR / mega_others.MEGA_CHECKPOINT_NAME
    config_path = MEGA_DIR / mega_others.MEGA_CONFIG_NAME
    download_models(reporter, [MEGA_MODEL_ID], MEGA_DIR)
    # The first pass takes the queue's size, narrowed to one head if the memory is less than the queue saw (the
    # desktop or another program took it) and to what the RAM holds; on the GPU each later pass is decided again from
    # the VRAM free then and the ceiling the queue allows then.
    others_audio = stems_dir / f"{OTHERS_STEM}.{STEM_FORMAT}"
    with reporter.step("check-memory"):
        fit_gpu_memory("separate-others")
        ram_limit = read_ram_pass_limit(others_audio)
        pass_size = pick_pass_size(others_audio, ram_limit)
    from mega_model import MegaModel, read_head_names
    head_names = read_head_names(config_path)
    report_device(reporter, "separate-others", gpu_backend())
    sources = {OTHERS_STEM: (stems_dir / f"{OTHERS_STEM}.{STEM_FORMAT}", head_names)}
    for stem, path in (extra_sources or {}).items():
        sources[stem] = (path, list(DEV_SOURCE_HEADS))
    started = time.perf_counter()
    choose_pass_size = None
    if uses_gpu():
        def choose_pass_size(current: int, heads_left: int) -> int:
            ceiling = min(resource_budget.mega_pass_ceiling(), ram_limit)
            return fit_next_pass(current, heads_left, ceiling, read_free_vram_if_gpu, model.held_vram_mb,
                                 announce_memory_wait(reporter, "separate-others"))

    sensitivity = read_previous_curation_payload(curation_path, {}).get("sensitivity", DEFAULT_SENSITIVITY)
    found = FoundHeads(reporter, thresholds_for(sensitivity), recuration.covered_by_kept_stems(stem_curation))
    with VramPeak() as vram, reporter.step("separate-others"):
        model = MegaModel(checkpoint, config_path, pass_size)
        try:
            heads, other_input_db = separate_heads(model, sources, pass_size, reporter, stems_dir, choose_pass_size,
                                                   found.add_pass)
        finally:
            model.close()
    extra_sources_used = {name: path for name, (path, _) in sources.items() if name != OTHERS_STEM}
    with reporter.step("write-curation"):
        head_features = {key: (head.rms_db, head.band) for key, head in heads.items() if head.band is not None}
        write_features(head_features_file(stems_dir), head_features)
        with file_lock(curation_path):
            previous = read_previous_curation_payload(curation_path, {})
            payload = mega_payload(previous, manifest, heads, other_input_db, extra_sources_used)
            payload["naming"] = name_saved_heads(payload["heads"], stems_dir)
            updated = recurate_payload(payload, stems_dir, manifest, payload.get("sensitivity", DEFAULT_SENSITIVITY),
                                       read_stem_features(stems_dir, payload), head_features)
            write_json_atomically(curation_path, updated, default=float)
        found.report_kept(updated)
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
    curate = commands.add_parser("curate")
    curate.add_argument("audio", type=Path)
    curate.add_argument("stems_dir", type=Path)
    for source in SPLIT_MODELS:
        commands.add_parser(source).add_argument("stems_dir", type=Path)
    others = commands.add_parser("others")
    others.add_argument("stems_dir", type=Path)
    # Development only: extra sources (STEM=FILE) to reproduce the curated.json of a sample work; the app does not pass
    # them.
    others.add_argument("--extra-source", action="append", default=[], help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.command == "curate":
        return run_curate(args.audio, args.stems_dir)
    prepare_device()
    if args.command == "mix":
        return run_mix(args.audio, args.stems_dir)
    if args.command in SPLIT_MODELS:
        return run_split(args.stems_dir, args.command)
    return run_others(args.stems_dir, parse_extra_sources(args.extra_source))


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
