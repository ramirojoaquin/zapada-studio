"""Modelo Mega de 53 cabezas: BS-Roformer oficial con las cabezas de cada pasada en GPU (MEGA-01, PERF-04).

Usa el checkpoint ya verificado por mega_others.verify_checkpoint, en fp16 con el tronco compartido en GPU y solo las
máscaras de cada pasada, y separa la señal en bloques con solapamiento (inferencia genérica de
Music-Source-Separation-Training, MIT; código en vendor_msst/).

Memoria (medida en docs/app.md): el checkpoint (fp16, 1368 MB) se lee mapeado (mmap) y nunca entero a la RAM. El
modelo se arma en la GPU con PASS_SIZE ranuras de máscara (todas las cabezas tienen la misma forma); cada pasada copia
a esas ranuras los pesos de sus cabezas desde el checkpoint mapeado y lo suelta. Cada pasada acumula sus cabezas en un
único arreglo y divide en el lugar.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import yaml

from zapada.runtime import device as zapada_device

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mega_others import FADE_RATIO, PASS_SIZE, windowing_array
from vendor_msst.bs_roformer import BSRoformer

# Dispositivos que corren el modelo en media precisión; Apple (mps) queda en fp32 hasta medirlo.
HALF_PRECISION_DEVICES = (zapada_device.CUDA, zapada_device.XPU)

MASK_PREFIX = "mask_estimators."


def read_head_names(config_path: Path) -> list[str]:
    """Las 53 cabezas en el orden del checkpoint (training.instruments del YAML oficial)."""
    config = yaml.load(config_path.read_text(encoding="utf-8"), Loader=yaml.FullLoader)
    return list(config["training"]["instruments"])


def head_weights(state: dict[str, torch.Tensor], index: int) -> dict[str, torch.Tensor]:
    """Pesos de la máscara `index` del checkpoint, con las claves de una máscara suelta."""
    prefix = f"{MASK_PREFIX}{index}."
    return {key[len(prefix):]: value for key, value in state.items() if key.startswith(prefix)}


class MegaModel:
    """Tronco BS-Roformer con las máscaras de las cabezas de la pasada actual; la pasada cambia con prune. En GPU va
    en fp16 (NVIDIA, AMD e Intel); en Apple (mps) y sin GPU (o con ZAPADA_DEVICE=cpu) en fp32, en CPU con los hilos de
    zapada.runtime.device. `pass_size` son las
    ranuras de máscara (cabezas por pasada); los bloques entran de a uno (de a varios no acelera: medido en docs/app.md)."""

    def __init__(self, checkpoint: Path, config_path: Path, pass_size: int = PASS_SIZE) -> None:
        config = yaml.load(config_path.read_text(encoding="utf-8"), Loader=yaml.FullLoader)
        self.checkpoint = checkpoint
        self.head_names = read_head_names(config_path)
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
            raise ValueError(f"el checkpoint no coincide con el modelo: faltan {missing}, sobran {unexpected}")
        self.active_names: list[str] = []

    def prune(self, head_names: list[str]) -> None:
        """Carga en las ranuras las máscaras de `head_names` (hasta el tamaño de pasada) desde el checkpoint mapeado."""
        if len(head_names) > len(self.slots):
            raise ValueError(f"una pasada tiene hasta {len(self.slots)} cabezas, no {len(head_names)}")
        state = torch.load(self.checkpoint, map_location="cpu", weights_only=True, mmap=True)
        for slot, name in zip(self.slots, head_names, strict=False):
            slot.load_state_dict(head_weights(state, self.head_names.index(name)))
        del state
        self.model.mask_estimators = nn.ModuleList(self.slots[:len(head_names)])
        self.model.num_stems = len(head_names)
        self.active_names = list(head_names)

    def release_heads(self) -> None:
        """Termina la pasada y libera la caché de la GPU (las ranuras quedan para la próxima)."""
        self.model.mask_estimators = nn.ModuleList(self.slots)
        self.active_names = []
        zapada_device.empty_cache(torch, self.device)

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
        result = torch.zeros((len(self.active_names), *padded.shape), dtype=torch.float32)
        # El peso de la ventana es el mismo para todas las cabezas y canales: alcanza un vector por muestra.
        counter = torch.zeros(padded.shape[-1], dtype=torch.float32)
        starts = list(range(0, padded.shape[-1], step))
        autocast = torch.autocast(self.device, dtype=torch.float16, enabled=self.is_half)
        with torch.inference_mode(), autocast:
            for position in starts:
                part = torch.from_numpy(padded[:, position:position + chunk_size]).float()
                chunk_len = part.shape[-1]
                part = nn.functional.pad(part, (0, chunk_size - chunk_len))
                output = self.model(part[None].to(self.device))[0].float().cpu()
                current = window.clone()
                if position == 0:
                    current[:fade_size] = 1
                elif position + step >= padded.shape[-1]:
                    current[-fade_size:] = 1
                result[..., position:position + chunk_len] += output[..., :chunk_len] * current[..., :chunk_len]
                counter[position:position + chunk_len] += current[:chunk_len]
        result /= counter.clamp_min_(1e-8)
        result.nan_to_num_(nan=0.0)
        sources = result.numpy()
        if length > 2 * border:
            sources = sources[..., border:-border]
        return dict(zip(self.active_names, sources, strict=False))
