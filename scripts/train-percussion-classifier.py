"""Trains the percussion sound classifier (zapada.transcription.percussion_classifier).

A small convolutional network hears the patch of each onset (`percussion_hits.onset_patches`: 64 frames of a 96-band
mel spectrum and what is new in them) and says which classes of `percussion_sounds.toml` start there (several at once:
a sigmoid per class) and whether any percussion starts there. It learns from an endless stream of labeled clips
(scripts/percussion_patterns.py) made from the one-shots of the TRAIN sources of scripts/percussion_sources.py, minus
a share of each one's one-shots kept for validation; the HELD_OUT sources are only measured, never trained on.

After training, each class gets the lowest threshold whose precision on the validation clips reaches TARGET_PRECISION
(or no name at all if none does), and the network is saved in numpy form, with the batch normalization folded in, so
the app needs no torch to run it.

Usage: python scripts/train-percussion-classifier.py <cache folder> <output.npz> [--steps 50000] [--workers 16]
       [--groove <Groove MIDI Dataset folder>] [--brid <BRID folder>]
With --brid, the solo tracks of the BRID_TRAINING players (percussion_sources.py) join the recordings; those of the
BRID_EVALUATION players stay for scripts/evaluate-percussion.py.
The cache folder keeps the banks (built on first use, see percussion_sources.py).

Cost (measured on an RTX 3070 and a 24-thread CPU): see docs/app.md, "Percussion transcription".
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

# One thread per process: the clips are made by many worker processes at once.
for variable in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMBA_NUM_THREADS"):
    os.environ.setdefault(variable, "1")

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from percussion_patterns import Library, clip_examples, make_clip, split_banks
from percussion_sources import (
    BRID_TRAINING,
    CLASSES,
    HELD_OUT,
    SOURCES,
    TRAIN,
    brid_recordings,
    groove_recordings,
    load_bank,
)

from zapada.transcription import percussion_hits

SEED = 11
VALIDATION_CLIPS = 600
BATCH = 256
TARGET_PRECISION = 0.93
CHANNELS = (24, 48, 96, 128)
HIDDEN = 128
SHUFFLE_BUFFER = 4000

LIBRARY: Library | None = None


def set_library(library: Library) -> None:
    global LIBRARY
    LIBRARY = library


def clip_rows(seed: int):
    return clip_examples(make_clip(LIBRARY, np.random.default_rng([SEED, seed])))


def fixed_examples(library: Library, count: int, seed: int, workers: int):
    with ProcessPoolExecutor(workers, initializer=set_library, initargs=(library,)) as pool:
        rows = list(pool.map(clip_rows, range(seed, seed + count), chunksize=8))
    return (np.concatenate([row[0] for row in rows]), np.concatenate([row[1] for row in rows]),
            np.concatenate([row[2] for row in rows]))


def build_network(class_count: int):
    import torch
    from torch import nn

    class Network(nn.Module):
        def __init__(self):
            super().__init__()
            layers, previous = [], 2
            for index, channels in enumerate(CHANNELS):
                layers += [nn.Conv2d(previous, channels, 3, padding=1, bias=False), nn.BatchNorm2d(channels),
                           nn.ReLU()]
                if index < len(CHANNELS) - 1:
                    layers.append(nn.MaxPool2d(2))
                previous = channels
            self.features = nn.Sequential(*layers)
            bands = percussion_hits.MEL_BANDS // 2 ** (len(CHANNELS) - 1)
            self.hidden = nn.Linear(previous * bands, HIDDEN)
            self.dropout = nn.Dropout(0.3)
            self.output = nn.Linear(HIDDEN, class_count + 1)

        def embed(self, patches):
            features = self.features(patches).amax(dim=3)  # max over time, the bands stay
            return torch.relu(self.hidden(features.flatten(1)))

        def forward(self, patches):
            return self.output(self.dropout(self.embed(patches)))

    return Network()


def stream(library: Library):
    """An endless shuffled stream of (patch, targets, present) for a DataLoader worker."""
    import torch

    info = torch.utils.data.get_worker_info()
    rng = np.random.default_rng([SEED, 1_000_003, info.id if info else 0, int(time.time())])
    buffer: list = []
    while True:
        patches, targets, present = clip_examples(make_clip(library, rng))
        buffer.extend(zip(patches, targets, present, strict=True))
        if len(buffer) >= SHUFFLE_BUFFER:
            order = rng.permutation(len(buffer))
            for index in order[:len(buffer) // 2]:
                yield buffer[index]
            buffer = [buffer[index] for index in order[len(buffer) // 2:]]


def thresholds_for(probabilities: np.ndarray, targets: np.ndarray) -> np.ndarray:
    """Per class, the lowest threshold whose precision reaches TARGET_PRECISION (2.0, never, if none does)."""
    thresholds = np.full(probabilities.shape[1], 2.0, dtype=np.float32)
    for index in range(probabilities.shape[1]):
        scores, truth = probabilities[:, index], targets[:, index].astype(bool)
        if truth.sum() < 20:
            continue
        order = np.argsort(-scores)
        hits = np.cumsum(truth[order])
        precision = hits / np.arange(1, len(order) + 1)
        reaching = np.flatnonzero((precision >= TARGET_PRECISION) & (scores[order] >= 0.3))
        if reaching.size:
            thresholds[index] = float(scores[order][reaching[-1]])
    return thresholds


def predict(network, patches: np.ndarray, device) -> np.ndarray:
    import torch

    outputs = []
    network.eval()
    with torch.no_grad():
        for start in range(0, len(patches), 1024):
            batch = torch.from_numpy(patches[start:start + 1024].astype(np.float32)).to(device)
            outputs.append(torch.sigmoid(network(batch)).cpu().numpy())
    return np.concatenate(outputs)


def report(name: str, probabilities: np.ndarray, targets: np.ndarray, present: np.ndarray, thresholds: np.ndarray):
    named = probabilities[:, :-1] >= thresholds
    has_class = targets.any(axis=1)
    named_rows = named.any(axis=1)
    right = (named & targets.astype(bool)).sum()
    print(f"{name}: {len(targets)} onsets, named {named_rows[has_class].mean():.1%} of those with a class, "
          f"precision {right / max(1, named.sum()):.1%}, present accuracy "
          f"{((probabilities[:, -1] >= 0.5) == present.astype(bool)).mean():.1%}", flush=True)


def fold(network) -> dict[str, np.ndarray]:
    """The weights in numpy, with each batch normalization folded into its convolution."""
    from torch import nn

    weights, index = {}, 0
    modules = list(network.features)
    for position, module in enumerate(modules):
        if isinstance(module, nn.Conv2d):
            norm = modules[position + 1]
            scale = (norm.weight / (norm.running_var + norm.eps).sqrt()).detach().cpu().numpy()
            weights[f"conv{index}_weight"] = (module.weight.detach().cpu().numpy() * scale[:, None, None, None])
            weights[f"conv{index}_bias"] = (norm.bias.detach().cpu().numpy()
                                            - norm.running_mean.detach().cpu().numpy() * scale)
            index += 1
    weights["hidden_weight"] = network.hidden.weight.detach().cpu().numpy().T
    weights["hidden_bias"] = network.hidden.bias.detach().cpu().numpy()
    weights["output_weight"] = network.output.weight.detach().cpu().numpy().T
    weights["output_bias"] = network.output.bias.detach().cpu().numpy()
    return {name: value.astype(np.float32) for name, value in weights.items()}


def loader(library: Library, workers: int):
    """The training stream as a torch DataLoader (torch loads only when training)."""
    import torch

    class TrainingStream(torch.utils.data.IterableDataset):
        def __iter__(self):
            return stream(library)

    return torch.utils.data.DataLoader(TrainingStream(), batch_size=BATCH, num_workers=workers,
                                       persistent_workers=True, prefetch_factor=8)


def main() -> None:
    import torch

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("cache", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--steps", type=int, default=50000)
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--groove", type=Path, help="the Groove MIDI Dataset folder (the one with info.csv)")
    parser.add_argument("--brid", type=Path, help="the BRID folder (the one with Data/)")
    arguments = parser.parse_args()
    started = time.time()
    banks = [load_bank(source, arguments.cache) for source in SOURCES if source.role == TRAIN]
    training, validation = split_banks(banks)
    held_out = Library([load_bank(source, arguments.cache) for source in SOURCES if source.role == HELD_OUT])
    recordings = groove_recordings(arguments.groove, "train") if arguments.groove else []
    if arguments.brid:
        recordings += brid_recordings(arguments.brid, BRID_TRAINING)
    library = Library(training, recordings)
    validation_library = Library(validation,
                                 groove_recordings(arguments.groove, "validation") if arguments.groove else None)
    validation_set = fixed_examples(validation_library, VALIDATION_CLIPS, 0, arguments.workers)
    held_out_set = fixed_examples(held_out, VALIDATION_CLIPS, 0, arguments.workers)
    print(f"banks and fixed sets in {time.time() - started:.0f} s: {len(validation_set[0])} validation and "
          f"{len(held_out_set[0])} held-out onsets", flush=True)

    torch.manual_seed(SEED)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    network = build_network(len(CLASSES)).to(device)
    optimizer = torch.optim.AdamW(network.parameters(), lr=2e-3, weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.OneCycleLR(optimizer, max_lr=3e-3, total_steps=arguments.steps,
                                                    pct_start=0.05)
    loss_function = torch.nn.BCEWithLogitsLoss()
    training_started = time.time()
    network.train()
    for step, (patches, targets, present) in enumerate(loader(library, arguments.workers), start=1):
        inputs = patches.to(device, non_blocking=True).float()
        labels = torch.cat([targets.float(), present.float()[:, None]], dim=1).to(device)
        with torch.autocast(device.type, dtype=torch.bfloat16, enabled=device.type == "cuda"):
            loss = loss_function(network(inputs).float(), labels)
        optimizer.zero_grad(set_to_none=True)
        loss.backward()
        optimizer.step()
        scheduler.step()
        if step % 2000 == 0 or step == arguments.steps:
            seconds = time.time() - training_started
            print(f"step {step}: loss {loss.item():.4f}, {step * BATCH / seconds:.0f} patches/s, "
                  f"{torch.cuda.max_memory_allocated() / 2**20:.0f} MB GPU", flush=True)
            if step % 10000 == 0 or step == arguments.steps:
                probabilities = predict(network, validation_set[0], device)
                report("validation at 0.5", probabilities, *validation_set[1:], np.full(len(CLASSES), 0.5))
                network.train()
        if step >= arguments.steps:
            break
    probabilities = predict(network, validation_set[0], device)
    thresholds = thresholds_for(probabilities[:, :-1], validation_set[1])
    report("validation", probabilities, *validation_set[1:], thresholds)
    report("held-out", predict(network, held_out_set[0], device), *held_out_set[1:], thresholds)
    arguments.output.parent.mkdir(parents=True, exist_ok=True)
    np.savez(arguments.output, classes=np.array(CLASSES), thresholds=thresholds,
             patch=np.array([percussion_hits.MEL_BANDS, percussion_hits.PATCH_FRAMES]), **fold(network.cpu().eval()))
    print(f"saved {arguments.output} after {time.time() - started:.0f} s; thresholds "
          + ", ".join(f"{name} {value:.2f}" for name, value in zip(CLASSES, thresholds, strict=True)), flush=True)


if __name__ == "__main__":
    main()
