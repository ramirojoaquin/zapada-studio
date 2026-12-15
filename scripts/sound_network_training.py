"""The training pieces our sound classifiers share (zapada.audio.sound_network): the torch network, its prediction,
the per-class thresholds and the numpy form the app runs. Used by scripts/train-percussion-classifier.py and
scripts/train-track-classifier.py; torch loads only inside these functions.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator

import numpy as np


def build_network(class_count: int, bands: int, channels: tuple[int, ...], hidden: int):
    """3x3 convolutions with batch normalization and ReLU, a 2x2 max pooling between them, the maximum over time (the
    bands stay), a hidden layer and an output per class plus the presence."""
    import torch
    from torch import nn

    class Network(nn.Module):
        def __init__(self):
            super().__init__()
            layers, previous = [], 2
            for index, width in enumerate(channels):
                layers += [nn.Conv2d(previous, width, 3, padding=1, bias=False), nn.BatchNorm2d(width), nn.ReLU()]
                if index < len(channels) - 1:
                    layers.append(nn.MaxPool2d(2))
                previous = width
            self.features = nn.Sequential(*layers)
            self.hidden = nn.Linear(previous * (bands // 2 ** (len(channels) - 1)), hidden)
            self.dropout = nn.Dropout(0.3)
            self.output = nn.Linear(hidden, class_count + 1)

        def embed(self, patches):
            features = self.features(patches).amax(dim=3)  # max over time, the bands stay
            return torch.relu(self.hidden(features.flatten(1)))

        def forward(self, patches):
            return self.output(self.dropout(self.embed(patches)))

    return Network()


def thresholds_for(probabilities: np.ndarray, targets: np.ndarray, target_precision: float,
                   min_positives: int = 20, min_score: float = 0.3) -> np.ndarray:
    """Per class, the lowest threshold whose precision reaches `target_precision` (2.0, never, if none does or the
    class has fewer than `min_positives` examples)."""
    thresholds = np.full(probabilities.shape[1], 2.0, dtype=np.float32)
    for index in range(probabilities.shape[1]):
        scores, truth = probabilities[:, index], targets[:, index].astype(bool)
        if truth.sum() < min_positives:
            continue
        order = np.argsort(-scores)
        hits = np.cumsum(truth[order])
        precision = hits / np.arange(1, len(order) + 1)
        reaching = np.flatnonzero((precision >= target_precision) & (scores[order] >= min_score))
        if reaching.size:
            thresholds[index] = float(scores[order][reaching[-1]])
    return thresholds


def predict(network, patches: np.ndarray, device, batch_size: int = 1024) -> np.ndarray:
    """The sigmoid of every output (patches x classes + 1), in batches of `batch_size` (its activations must fit the
    GPU), with the network in evaluation mode."""
    import torch

    outputs = []
    network.eval()
    with torch.no_grad():
        for start in range(0, len(patches), batch_size):
            batch = torch.from_numpy(patches[start:start + batch_size].astype(np.float32)).to(device)
            outputs.append(torch.sigmoid(network(batch)).cpu().numpy())
    return np.concatenate(outputs)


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


def loader(stream: Callable[[], Iterator], batch: int, workers: int):
    """An endless stream of examples (`stream()` makes one per worker process) as a torch DataLoader."""
    import torch

    class TrainingStream(torch.utils.data.IterableDataset):
        def __iter__(self):
            return stream()

    return torch.utils.data.DataLoader(TrainingStream(), batch_size=batch, num_workers=workers,
                                       persistent_workers=True, prefetch_factor=8)
