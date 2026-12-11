"""Align a text over a long vocal without exhausting the GPU memory.

A text without timings is aligned as a single segment with the whole vocal, and the alignment model (wav2vec2)
computes its emissions at once: with a 5 minute song the attention asks for more than 1.8 GiB extra and an 8 GB card
runs out of memory. This wrapper splits the audio into windows of the length the model was trained with and joins
the emissions (the same window length Whisper uses), so the memory peak does not depend on the duration."""
from __future__ import annotations

from itertools import pairwise
from types import SimpleNamespace

import torch

MODEL_TYPE_TORCHAUDIO = "torchaudio"
MODEL_TYPE_HUGGINGFACE = "huggingface"
SAMPLE_RATE = 16000
CHUNK_SECONDS = 30
MIN_CHUNK_SAMPLES = 400  # shorter than this wav2vec2 computes nothing: the tail is added to the previous window


class ChunkedEmissionModel:
    """Used where `whisperx.align` expects the model: called with the audio it returns the emissions of the whole audio,
    computed by windows."""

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
