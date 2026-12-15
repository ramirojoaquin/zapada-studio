"""Trains the track instrument classifier (zapada.separation.track_classifier).

The network our sound classifiers share (scripts/sound_network_training.py, the percussion classifier's) hears
windows of about 3 s of a separated track and says which classes sound there (an instrument and its families, a
sigmoid each) and whether an instrument it names sounds at all (the presence). It learns from an endless stream of
labeled windows (scripts/track_examples.py) made from the training banks of the TRAIN sources of
scripts/track_sources.py, and, with --separated, from real outputs of the app's own separation of mixes of those
banks (scripts/evaluate-track-classifier.py `harvest`). The HELD_OUT sources and URMP are only measured, never trained
on or tuned with.

After training, the validation tracks (VALIDATION_WINDOWS windows of a phrase of the validation banks, and the
separated validation tracks with --separated-validation) are judged as the app judges a track
(`track_classifier.aggregate`), and each class gets the lowest threshold whose precision on them reaches
`track_classifier.TARGET_PRECISION` (or none). The network is saved in numpy form with those thresholds.

Usage: python scripts/train-track-classifier.py <bank cache> <output.npz> [--steps 30000] [--workers 12]
       [--separated <bank.npz>] [--separated-validation <tracks.json>] [--resume] [--start-from <run>.pt]

Besides the .npz the app loads, the torch state is saved next to it (<output>.pt, to start another run from it with
--start-from), and every 1000 steps the whole run (<output>.checkpoint.pt, to go on with --resume if it stops).

Cost (measured on an RTX 3070 and a 24-thread CPU shared with other jobs): see docs/app.md, "Naming the tracks".
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

# One thread per process: the windows are made by many worker processes at once.
for variable in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMBA_NUM_THREADS"):
    os.environ.setdefault(variable, "1")

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from percussion_sources import Bank
from sound_network_training import build_network, fold, loader, predict, thresholds_for
from track_examples import PhraseLibrary, example_rows, example_windows, label_targets, make_example
from track_sources import NOT_NAMED, SOURCES, TRAIN, load_banks

from zapada.separation.track_classifier import (
    CLASSES,
    FFT_SIZE,
    HOP_LENGTH,
    LEVEL_RANGE_DB,
    MEL_BANDS,
    MEL_HIGH_HZ,
    MEL_LOW_HZ,
    PATCH_FRAMES,
    RISE_RANGE_DB,
    SAMPLE_RATE,
    TARGET_PRECISION,
    WINDOW_SAMPLES,
    aggregate,
    read_track,
    select_windows,
    track_patches,
)

SEED = 23
BATCH = 128
CHANNELS = (32, 64, 128, 192)
HIDDEN = 192
SHUFFLE_BUFFER = 3000
VALIDATION_WINDOWS = 6
VALIDATION_TRACKS_PER_PAIR = 4

LIBRARY: PhraseLibrary | None = None


def set_library(library: PhraseLibrary) -> None:
    global LIBRARY
    LIBRARY = library


def validation_track(task: tuple[int, str, str]) -> tuple[np.ndarray, str, str]:
    """VALIDATION_WINDOWS windows of one label and source of the validation library as one track."""
    seed, label, source = task
    rng = np.random.default_rng([SEED, 7, seed])
    rows = [example_rows(*make_example(LIBRARY, rng, label, source))[0] for _ in range(VALIDATION_WINDOWS // 2)]
    return np.concatenate(rows), label, source


def validation_tracks(library: PhraseLibrary, workers: int) -> list[tuple[np.ndarray, str, str]]:
    """VALIDATION_TRACKS_PER_PAIR tracks of each label and source of the validation library."""
    pairs = [(label, source) for label, sources in sorted(library.by_label.items()) for source in sorted(sources)
             for _ in range(VALIDATION_TRACKS_PER_PAIR)]
    tasks = [(seed, label, source) for seed, (label, source) in enumerate(pairs)]
    with ProcessPoolExecutor(workers, initializer=set_library, initargs=(library,)) as pool:
        return list(pool.map(validation_track, tasks, chunksize=4))


def separated_validation(path: Path) -> list[tuple[np.ndarray, str, str]]:
    """The separated validation tracks (scripts/evaluate-track-classifier.py `tracks`) with a clear truth."""
    tracks = []
    for row in json.loads(path.read_text(encoding="utf-8")):
        if row["share"] < 0.6:
            continue
        label = NOT_NAMED if row["truth"].startswith(NOT_NAMED) else row["truth"]
        tracks.append((track_patches(select_windows(read_track(Path(row["file"])))), label, "separated"))
    return tracks


def front_end(device):
    """`track_classifier.track_patches` in torch, on the training device: the workers send windows of audio and the
    GPU makes their patches. Checked against the numpy one before training."""
    import librosa
    import torch

    basis = torch.tensor(librosa.filters.mel(sr=SAMPLE_RATE, n_fft=FFT_SIZE, n_mels=MEL_BANDS, fmin=MEL_LOW_HZ,
                                             fmax=MEL_HIGH_HZ), device=device)
    window = torch.hann_window(FFT_SIZE, periodic=True, device=device)

    def patches(windows):
        spectrum = torch.stft(windows.float(), FFT_SIZE, HOP_LENGTH, window=window, center=True, pad_mode="constant",
                              return_complex=True)
        mel = (basis @ spectrum.abs() ** 2)[..., :PATCH_FRAMES]
        decibels = 10 * torch.log10(mel + 1e-10)
        loudest = decibels.amax(dim=(1, 2), keepdim=True)
        floored = torch.maximum(decibels, loudest - LEVEL_RANGE_DB)
        level = (floored - loudest) / LEVEL_RANGE_DB + 1.0
        rise = (torch.diff(floored, dim=2, prepend=floored[..., :1]) / RISE_RANGE_DB).clamp(0.0, 1.0)
        return torch.stack([level, rise], dim=1)

    rng = np.random.default_rng(SEED)
    sample = (rng.normal(0, 0.1, (4, WINDOW_SAMPLES)) * np.linspace(0, 1, WINDOW_SAMPLES)).astype(np.float32)
    difference = np.abs(patches(torch.tensor(sample, device=device)).cpu().numpy() - track_patches(sample)).max()
    if difference > 2e-3:
        raise RuntimeError(f"the GPU front end differs from track_patches by {difference}")
    return patches


def stream(library: PhraseLibrary):
    """An endless shuffled stream of (window of audio, targets, present) for a DataLoader worker."""
    import torch

    info = torch.utils.data.get_worker_info()
    rng = np.random.default_rng([SEED, 1_000_003, info.id if info else 0, int(time.time())])
    buffer: list = []
    while True:
        windows, targets, present = example_windows(*make_example(library, rng))
        buffer.extend(zip(windows, targets, present, strict=True))
        if len(buffer) >= SHUFFLE_BUFFER:
            order = rng.permutation(len(buffer))
            for index in order[:len(buffer) // 2]:
                yield buffer[index]
            buffer = [buffer[index] for index in order[len(buffer) // 2:]]


def judge_tracks(network, tracks: list[tuple[np.ndarray, str, str]], device) -> tuple[np.ndarray, np.ndarray,
                                                                                         np.ndarray]:
    """Each track's scores as the app aggregates them, its presence and its targets."""
    if not tracks:
        return np.zeros((0, len(CLASSES))), np.zeros(0), np.zeros((0, len(CLASSES)))
    outputs = predict(network, np.concatenate([patches for patches, _, _ in tracks]), device, BATCH)
    scores, presence, targets, start = [], [], [], 0
    for patches, label, _ in tracks:
        part = outputs[start:start + len(patches)]
        start += len(patches)
        judgement = aggregate(part[:, :-1], part[:, -1], CLASSES)
        scores.append([judgement.scores.get(name, 0.0) for name in CLASSES])
        presence.append(judgement.presence)
        targets.append(label_targets(label))
    return np.array(scores), np.array(presence), np.array(targets)


def report(name: str, scores: np.ndarray, presence: np.ndarray, targets: np.ndarray, thresholds: np.ndarray) -> None:
    """Coverage and precision of the name rule (track_classifier.name_track) on judged tracks."""
    from zapada.separation.track_classifier import TrackJudgement, name_track

    by_class = dict(zip(CLASSES, thresholds, strict=True))
    named = right = 0
    for row, value, truth in zip(scores, presence, targets, strict=True):
        given = name_track(TrackJudgement(dict(zip(CLASSES, row, strict=True)), float(value), 1), by_class)
        if given is not None and truth.any():
            named += 1
            right += bool(truth[CLASSES.index(given.head)])
    instruments = int(targets.any(axis=1).sum())
    print(f"{name}: {len(targets)} tracks ({instruments} of a named class), named {named / max(1, instruments):.1%}, "
          f"precision {right / max(1, named):.1%}", flush=True)


def main() -> None:
    import torch

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("cache", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--steps", type=int, default=30000)
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--separated", type=Path, help="a bank of separated training tracks")
    parser.add_argument("--separated-validation", type=Path, help="tracks.json of separated validation mixes")
    parser.add_argument("--resume", action="store_true",
                        help="go on with an interrupted run from its last checkpoint (<output>.checkpoint.pt)")
    parser.add_argument("--start-from", type=Path, help="the weights of an earlier run (<its output>.pt) to start from")
    parser.add_argument("--max-lr", type=float, default=3e-3, help="peak learning rate (lower with --start-from)")
    arguments = parser.parse_args()
    arguments.output.parent.mkdir(parents=True, exist_ok=True)
    started = time.time()
    pairs = [load_banks(source, arguments.cache) for source in SOURCES if source.role == TRAIN]
    separated = [Bank.load("separated", arguments.separated)] if arguments.separated else []
    library = PhraseLibrary([training for training, _ in pairs], separated)
    validation_library = PhraseLibrary([validation for _, validation in pairs])
    tracks = validation_tracks(validation_library, arguments.workers)
    if arguments.separated_validation:
        tracks += separated_validation(arguments.separated_validation)
    print(f"banks and {len(tracks)} validation tracks in {time.time() - started:.0f} s", flush=True)

    torch.manual_seed(SEED)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    network = build_network(len(CLASSES), MEL_BANDS, CHANNELS, HIDDEN).to(device)
    if arguments.start_from:
        network.load_state_dict(torch.load(arguments.start_from, map_location=device))
    patches_of = front_end(device)
    optimizer = torch.optim.AdamW(network.parameters(), lr=2e-3, weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.OneCycleLR(optimizer, max_lr=arguments.max_lr, total_steps=arguments.steps,
                                                    pct_start=0.05)
    checkpoint_path = arguments.output.with_suffix(".checkpoint.pt")
    first_step = 1
    if arguments.resume:
        checkpoint = torch.load(checkpoint_path, map_location=device)
        network.load_state_dict(checkpoint["network"])
        optimizer.load_state_dict(checkpoint["optimizer"])
        scheduler.load_state_dict(checkpoint["scheduler"])
        first_step = checkpoint["step"] + 1
        print(f"resumed at step {first_step}", flush=True)
    loss_function = torch.nn.BCEWithLogitsLoss()
    training_started = time.time()
    network.train()
    for step, (windows, targets, present) in enumerate(loader(lambda: stream(library), BATCH, arguments.workers),
                                                       start=first_step):
        inputs = patches_of(windows.to(device, non_blocking=True))
        labels = torch.cat([targets.float(), present.float()[:, None]], dim=1).to(device)
        with torch.autocast(device.type, dtype=torch.bfloat16, enabled=device.type == "cuda"):
            loss = loss_function(network(inputs).float(), labels)
        optimizer.zero_grad(set_to_none=True)
        loss.backward()
        optimizer.step()
        scheduler.step()
        if step % 1000 == 0 or step == arguments.steps:
            seconds = time.time() - training_started
            print(f"step {step}: loss {loss.item():.4f}, {(step - first_step + 1) * BATCH / seconds:.0f} windows/s, "
                  f"{torch.cuda.max_memory_allocated() / 2**20:.0f} MB GPU", flush=True)
            partial = checkpoint_path.with_suffix(".partial")
            torch.save({"network": network.state_dict(), "optimizer": optimizer.state_dict(),
                        "scheduler": scheduler.state_dict(), "step": step}, partial)
            partial.replace(checkpoint_path)
            if step % 4000 == 0 or step == arguments.steps:
                report("validation at 0.5", *judge_tracks(network, tracks, device), np.full(len(CLASSES), 0.5))
                network.train()
        if step >= arguments.steps:
            break
    scores, presence, targets = judge_tracks(network, tracks, device)
    named = presence >= 0.5
    thresholds = thresholds_for(scores[named], targets[named], TARGET_PRECISION, min_positives=8)
    report("validation", scores, presence, targets, thresholds)
    arguments.output.parent.mkdir(parents=True, exist_ok=True)
    torch.save(network.state_dict(), arguments.output.with_suffix(".pt"))
    np.savez(arguments.output, classes=np.array(CLASSES), thresholds=thresholds,
             patch=np.array([MEL_BANDS, PATCH_FRAMES]), **fold(network.cpu().eval()))
    print(f"saved {arguments.output} after {time.time() - started:.0f} s; thresholds "
          + ", ".join(f"{name} {value:.2f}" for name, value in zip(CLASSES, thresholds, strict=True)), flush=True)


if __name__ == "__main__":
    main()
