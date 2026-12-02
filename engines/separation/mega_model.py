"""Modelo Mega de 53 cabezas: BS-Roformer oficial con las cabezas de cada pasada en GPU (MEGA-01, PERF-04).

Carga el checkpoint ya verificado por mega_others.verify_checkpoint, lo deja en fp16 con el tronco compartido en GPU
y solo las máscaras de cada pasada, y separa la señal en bloques con solapamiento (inferencia genérica de
Music-Source-Separation-Training, MIT; código en vendor_msst/).
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from vendor_msst.bs_roformer import BSRoformer  # noqa: E402
from mega_others import FADE_RATIO, windowing_array  # noqa: E402


def read_head_names(config_path: Path) -> list[str]:
    """Las 53 cabezas en el orden del checkpoint (training.instruments del YAML oficial)."""
    config = yaml.load(config_path.read_text(encoding="utf-8"), Loader=yaml.FullLoader)
    return list(config["training"]["instruments"])


class MegaModel:
    """Tronco BS-Roformer en GPU con las máscaras de las cabezas de la pasada actual; la pasada cambia con prune."""

    def __init__(self, checkpoint: Path, config_path: Path) -> None:
        config = yaml.load(config_path.read_text(encoding="utf-8"), Loader=yaml.FullLoader)
        self.head_names = read_head_names(config_path)
        self.inference = config["inference"]
        self.model = BSRoformer(**dict(config["model"]))
        state = torch.load(checkpoint, map_location="cpu", weights_only=True)
        self.model.load_state_dict(state)
        self.all_estimators = list(self.model.mask_estimators)
        self.model.half().cuda().eval()
        self.active_names: list[str] = []

    def prune(self, head_names: list[str]) -> None:
        """Deja en GPU solo las máscaras de `head_names`; el resto se libera antes de la próxima pasada."""
        self.model.mask_estimators = nn.ModuleList([self.all_estimators[self.head_names.index(name)].cuda().half()
                                                    for name in head_names])
        self.model.num_stems = len(head_names)
        self.active_names = list(head_names)

    def release_heads(self) -> None:
        """Quita las máscaras de la GPU y libera la caché de CUDA (entre pasadas)."""
        self.model.mask_estimators = nn.ModuleList([])
        for estimator in self.all_estimators:
            estimator.cpu()
        self.active_names = []
        torch.cuda.empty_cache()

    def separate(self, mix: np.ndarray) -> dict[str, np.ndarray]:
        """Separa `mix` (canales, muestras) en las cabezas activas, con bloques solapados y fundido (inferencia genérica)."""
        chunk_size = int(self.inference["chunk_size"])
        overlaps = int(self.inference["num_overlap"])
        fade_size = chunk_size // FADE_RATIO
        step = chunk_size // overlaps
        border = chunk_size - step
        length = mix.shape[-1]
        padded = np.pad(mix, ((0, 0), (border, border)), mode="reflect") if length > 2 * border else mix
        window = torch.from_numpy(windowing_array(chunk_size, fade_size))
        result = torch.zeros((len(self.active_names),) + padded.shape, dtype=torch.float32)
        counter = torch.zeros_like(result)
        position = 0
        with torch.inference_mode(), torch.autocast("cuda", dtype=torch.float16):
            while position < padded.shape[-1]:
                part = torch.from_numpy(padded[:, position:position + chunk_size]).float().cuda()
                chunk_len = part.shape[-1]
                part = nn.functional.pad(part, (0, chunk_size - chunk_len))
                output = self.model(part[None])[0].float().cpu()
                current = window.clone()
                if position == 0:
                    current[:fade_size] = 1
                elif position + step >= padded.shape[-1]:
                    current[-fade_size:] = 1
                result[..., position:position + chunk_len] += output[..., :chunk_len] * current[..., :chunk_len]
                counter[..., position:position + chunk_len] += current[..., :chunk_len]
                position += step
        sources = (result / counter.clamp_min(1e-8)).numpy()
        np.nan_to_num(sources, copy=False, nan=0.0)
        if length > 2 * border:
            sources = sources[..., border:-border]
        return dict(zip(self.active_names, sources))
