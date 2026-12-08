"""Alinear un texto sobre una voz larga sin agotar la memoria de la GPU.

Un texto sin tiempos se alinea como un solo segmento con toda la voz, y el modelo de alineación (wav2vec2) calcula sus
emisiones de una vez: con una canción de 5 minutos la atención pide más de 1,8 GiB extra y una placa de 8 GB se queda sin
memoria. Este envoltorio parte el audio en ventanas de la longitud con la que se entrenó el modelo y une las emisiones
(la misma longitud de ventana que usa Whisper), de modo que el pico de memoria no depende de la duración."""
from __future__ import annotations

from itertools import pairwise
from types import SimpleNamespace

import torch

MODEL_TYPE_TORCHAUDIO = "torchaudio"
MODEL_TYPE_HUGGINGFACE = "huggingface"
SAMPLE_RATE = 16000
CHUNK_SECONDS = 30
MIN_CHUNK_SAMPLES = 400  # menos que esto wav2vec2 no calcula nada: la cola se suma a la ventana anterior


class ChunkedEmissionModel:
    """Se usa donde `whisperx.align` espera el modelo: llamado con el audio devuelve las emisiones de todo el audio,
    calculadas por ventanas."""

    def __init__(self, model, model_type: str, chunk_samples: int = CHUNK_SECONDS * SAMPLE_RATE) -> None:
        if model_type not in (MODEL_TYPE_TORCHAUDIO, MODEL_TYPE_HUGGINGFACE):
            raise ValueError(f"tipo de modelo de alineación desconocido: {model_type}")
        self.model = model
        self.model_type = model_type
        self.chunk_samples = chunk_samples

    def __call__(self, waveform: torch.Tensor, lengths: torch.Tensor | None = None):
        if self.model_type == MODEL_TYPE_TORCHAUDIO:
            return self._call_torchaudio(waveform, lengths)
        return SimpleNamespace(logits=self._join(waveform, lambda part: self.model(part).logits))

    def _call_torchaudio(self, waveform: torch.Tensor, lengths: torch.Tensor | None):
        if waveform.shape[-1] <= self.chunk_samples:
            return self.model(waveform, lengths=lengths)
        return self._join(waveform, lambda part: self.model(part, lengths=None)[0]), None

    def _join(self, waveform: torch.Tensor, emissions_of) -> torch.Tensor:
        total = waveform.shape[-1]
        starts = list(range(0, total, self.chunk_samples))
        if len(starts) > 1 and total - starts[-1] < MIN_CHUNK_SAMPLES:
            starts.pop()
        bounds = [*starts, total]
        parts = [emissions_of(waveform[..., begin:end]).cpu() for begin, end in pairwise(bounds)]
        return parts[0] if len(parts) == 1 else torch.cat(parts, dim=1)
