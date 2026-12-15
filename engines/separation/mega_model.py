"""Mega model with 53 heads: the official BS-Roformer with the heads of each pass on the GPU.

It uses the checkpoint already verified by mega_others.verify_checkpoint, in fp16 with the shared trunk on the GPU and
only the masks of each pass, and separates the signal in overlapping blocks (generic inference of
Music-Source-Separation-Training, MIT; code in vendor_msst/).

Memory (measured in docs/app.md): the checkpoint (fp16, 1368 MB) is read memory-mapped (mmap) and never whole into
RAM. The model is built on the GPU with PASS_SIZE mask slots (all heads have the same shape); each pass copies the
weights of its heads from the mapped checkpoint into those slots and releases it. The slots change between passes
(resize_slots) when the free VRAM lets the pass grow or makes it shrink. Each pass accumulates its heads in a
single array and divides in place.

Pipelining: while the GPU runs a pass, a thread already reads the masks of the next one from the mapped checkpoint
into RAM (`prune(..., upcoming=...)`), so the next prune is only the copy to the GPU (measured in docs/app.md).
"""
from __future__ import annotations

import copy
import sys
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import yaml

from zapada.errors import CodedError
from zapada.runtime import device as zapada_device
from zapada.runtime.engine_options import limit_passes

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mega_others import FADE_RATIO, PASS_SIZE, windowing_array
from vendor_msst.bs_roformer import BSRoformer

# Devices that run the model in half precision; Apple (mps) stays in fp32 until it is measured.
HALF_PRECISION_DEVICES = (zapada_device.CUDA, zapada_device.XPU)

MASK_PREFIX = "mask_estimators."


class ModelConfigLoader(yaml.SafeLoader):
    """SafeLoader that also reads `!!python/tuple`, which the official Music-Source-Separation-Training YAMLs use
    (freqs_per_bands, multi_stft_resolutions_window_sizes). It builds a plain tuple from the sequence and accepts no
    other Python tag, so a config file still cannot instantiate arbitrary objects."""


def construct_tuple(loader: ModelConfigLoader, node: yaml.SequenceNode) -> tuple:
    return tuple(loader.construct_sequence(node, deep=True))


ModelConfigLoader.add_constructor("tag:yaml.org,2002:python/tuple", construct_tuple)


def read_config(config_path: Path) -> dict:
    return yaml.load(config_path.read_text(encoding="utf-8"), Loader=ModelConfigLoader)


def read_head_names(config_path: Path) -> list[str]:
    """The 53 heads in the checkpoint order (training.instruments of the official YAML)."""
    return list(read_config(config_path)["training"]["instruments"])


def head_weights(state: dict[str, torch.Tensor], index: int) -> dict[str, torch.Tensor]:
    """Weights of mask `index` of the checkpoint, with the keys of a standalone mask."""
    prefix = f"{MASK_PREFIX}{index}."
    return {key[len(prefix):]: value for key, value in state.items() if key.startswith(prefix)}


def read_heads_weights(checkpoint: Path, indexes: dict[str, int]) -> dict[str, dict[str, torch.Tensor]]:
    """The masks of `indexes` (head name to checkpoint index) copied out of the mapped checkpoint into RAM, so loading
    them later reads no disk."""
    state = torch.load(checkpoint, map_location="cpu", weights_only=True, mmap=True)
    try:
        return {name: {key: value.clone() for key, value in head_weights(state, index).items()}
                for name, index in indexes.items()}
    finally:
        del state


class MegaModel:
    """BS-Roformer trunk with the masks of the heads of the current pass; the pass changes with prune. On a GPU it runs
    in fp16 (NVIDIA, AMD and Intel); on Apple (mps) and without a GPU (or with ZAPADA_DEVICE=cpu) in fp32, on the CPU
    with the threads of zapada.runtime.device. `pass_size` is the number of mask slots (heads per pass); blocks go in
    one at a time (several at once do not speed it up: measured in docs/app.md)."""

    def __init__(self, checkpoint: Path, config_path: Path, pass_size: int = PASS_SIZE) -> None:
        config = read_config(config_path)
        self.checkpoint = checkpoint
        self.head_names = list(config["training"]["instruments"])
        self.inference = config["inference"]
        self.device = zapada_device.select_device(torch)
        self.is_half = self.device in HALF_PRECISION_DEVICES
        with torch.device(self.device):
            self.model = BSRoformer(**dict(config["model"], num_stems=pass_size))
        if self.is_half:
            self.model.half()
        self.model.eval()
        self.slots = list(self.model.mask_estimators)
        state = torch.load(checkpoint, map_location="cpu", weights_only=True, mmap=True)
        trunk = {key: value for key, value in state.items() if not key.startswith(MASK_PREFIX)}
        missing, unexpected = self.model.load_state_dict(trunk, strict=False)
        del state, trunk
        if unexpected or any(not key.startswith(MASK_PREFIX) for key in missing):
            raise CodedError("separation-failed", f"the checkpoint does not match the model: missing {missing}, "
                                                  f"unexpected {unexpected}")
        self.active_names: list[str] = []
        # A single reader thread: it reads the next pass's masks while the GPU runs the current one.
        self.reader = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mega-masks")
        self.upcoming: Future | None = None

    def prune(self, head_names: list[str], upcoming: list[str] | None = None) -> None:
        """Loads the masks of `head_names` (up to the pass size) into the slots: those the reader thread already
        brought to RAM, the rest from the mapped checkpoint. Then it starts reading the masks of `upcoming` (the
        likely next pass) in the background."""
        if len(head_names) > len(self.slots):
            raise ValueError(f"a pass has at most {len(self.slots)} heads, not {len(head_names)}")
        prefetched = self.upcoming.result() if self.upcoming is not None else {}
        self.upcoming = None
        missing = {name: self.head_names.index(name) for name in head_names if name not in prefetched}
        weights = {**prefetched, **(read_heads_weights(self.checkpoint, missing) if missing else {})}
        for slot, name in zip(self.slots, head_names, strict=False):
            slot.load_state_dict(weights[name])
        del weights, prefetched
        self.model.mask_estimators = nn.ModuleList(self.slots[:len(head_names)])
        self.model.num_stems = len(head_names)
        self.active_names = list(head_names)
        if upcoming:
            self.upcoming = self.reader.submit(read_heads_weights, self.checkpoint,
                                               {name: self.head_names.index(name) for name in upcoming})

    def close(self) -> None:
        """Stops the reader thread (a pending read is waited for and dropped)."""
        self.upcoming = None
        self.reader.shutdown(wait=True)

    @property
    def slot_count(self) -> int:
        return len(self.slots)

    def resize_slots(self, pass_size: int) -> None:
        """Changes the mask slots to `pass_size` between passes: new slots are copies of the first (their weights come
        with the next prune) and dropped ones give their memory back to the GPU."""
        if pass_size > len(self.slots):
            self.slots.extend(copy.deepcopy(self.slots[0]) for _ in range(pass_size - len(self.slots)))
        else:
            del self.slots[pass_size:]
        self.model.mask_estimators = nn.ModuleList(self.slots)
        self.model.num_stems = len(self.slots)
        zapada_device.empty_cache(torch, self.device)

    def held_vram_mb(self) -> int:
        """GPU memory the model holds now (trunk and slots between passes), in MB; 0 on the CPU and on Apple."""
        return zapada_device.reserved_memory_mb(torch, self.device)

    def release_heads(self) -> None:
        """Ends the pass and frees the GPU cache (the slots stay for the next one)."""
        self.model.mask_estimators = nn.ModuleList(self.slots)
        self.active_names = []
        zapada_device.empty_cache(torch, self.device)

    @staticmethod
    def count_blocks(length: int, chunk_size: int, overlaps: int) -> int:
        """How many blocks `separate` runs for `length` samples (the same arithmetic as the loop in `separate`)."""
        step = chunk_size // overlaps
        border = chunk_size - step
        padded_length = length + 2 * border if length > 2 * border else length
        return len(range(0, padded_length, step))

    def block_count(self, length: int) -> int:
        return self.count_blocks(length, int(self.inference["chunk_size"]),
                                 limit_passes(int(self.inference["num_overlap"])))

    def separate(self, mix: np.ndarray, on_block: Callable[[int, int], None] | None = None) -> dict[str, np.ndarray]:
        """Separates `mix` (channels, samples) into the active heads, with overlapping blocks and fades (generic
        inference). `on_block(done, total)` is called after each block: on the CPU one block takes a minute."""
        chunk_size = int(self.inference["chunk_size"])
        overlaps = limit_passes(int(self.inference["num_overlap"]))
        fade_size = chunk_size // FADE_RATIO
        step = chunk_size // overlaps
        border = chunk_size - step
        length = mix.shape[-1]
        padded = np.pad(mix, ((0, 0), (border, border)), mode="reflect") if length > 2 * border else mix
        window = torch.from_numpy(windowing_array(chunk_size, fade_size))
        result = torch.zeros((len(self.active_names), *padded.shape), dtype=torch.float32)
        # The window weight is the same for all heads and channels: one vector per sample is enough.
        counter = torch.zeros(padded.shape[-1], dtype=torch.float32)
        starts = list(range(0, padded.shape[-1], step))
        if on_block is not None:
            on_block(0, len(starts))
        autocast = torch.autocast(self.device, dtype=torch.float16, enabled=self.is_half)
        with torch.inference_mode(), autocast:
            for index, position in enumerate(starts, start=1):
                part = torch.from_numpy(padded[:, position:position + chunk_size]).float()
                chunk_length = part.shape[-1]
                part = nn.functional.pad(part, (0, chunk_size - chunk_length))
                output = self.model(part[None].to(self.device))[0].float().cpu()
                current = window.clone()
                if position == 0:
                    current[:fade_size] = 1
                elif position + step >= padded.shape[-1]:
                    current[-fade_size:] = 1
                faded = output[..., :chunk_length] * current[..., :chunk_length]
                result[..., position:position + chunk_length] += faded
                counter[position:position + chunk_length] += current[:chunk_length]
                if on_block is not None:
                    on_block(index, len(starts))
        result /= counter.clamp_min_(1e-8)
        result.nan_to_num_(nan=0.0)
        sources = result.numpy()
        if length > 2 * border:
            sources = sources[..., border:-border]
        return dict(zip(self.active_names, sources, strict=False))
