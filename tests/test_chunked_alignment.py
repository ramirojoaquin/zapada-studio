"""El envoltorio que alinea una voz larga por ventanas (zapada.lyrics.chunked_alignment)."""
from __future__ import annotations

import pytest
import torch

from zapada.lyrics.chunked_alignment import ChunkedEmissionModel

CHUNK = 1000
FRAME = 100  # muestras por cuadro de emisión del modelo falso


class FakeModel:
    """Un cuadro de emisión cada FRAME muestras, con 3 clases; guarda el largo de cada llamada."""

    def __init__(self) -> None:
        self.calls: list[int] = []

    def emissions(self, waveform: torch.Tensor) -> torch.Tensor:
        self.calls.append(waveform.shape[-1])
        frames = waveform.shape[-1] // FRAME
        return waveform[..., : frames * FRAME].reshape(1, frames, FRAME).mean(dim=-1, keepdim=True).expand(1, frames, 3)


class FakeTorchaudio(FakeModel):
    def __call__(self, waveform, lengths=None):
        return self.emissions(waveform), lengths


class FakeHuggingface(FakeModel):
    def __call__(self, waveform):
        class Output:
            logits = self.emissions(waveform)
        return Output


def test_torchaudio_long_audio_is_split_and_joined():
    model = FakeTorchaudio()
    waveform = torch.arange(3500, dtype=torch.float32).reshape(1, -1)
    emissions, lengths = ChunkedEmissionModel(model, "torchaudio", CHUNK)(waveform)
    assert model.calls == [1000, 1000, 1000, 500]
    assert emissions.shape == (1, 35, 3)
    assert lengths is None


def test_tail_shorter_than_the_minimum_joins_the_previous_window():
    model = FakeTorchaudio()
    waveform = torch.zeros(1, 2100)
    ChunkedEmissionModel(model, "torchaudio", CHUNK)(waveform)
    assert model.calls == [1000, 1100]


def test_short_audio_goes_straight_to_the_model_with_its_lengths():
    model = FakeTorchaudio()
    waveform = torch.zeros(1, 800)
    lengths = torch.tensor([800])
    emissions, passed_lengths = ChunkedEmissionModel(model, "torchaudio", CHUNK)(waveform, lengths)
    assert model.calls == [800]
    assert emissions.shape == (1, 8, 3)
    assert passed_lengths is lengths


def test_huggingface_output_exposes_the_joined_logits():
    model = FakeHuggingface()
    waveform = torch.zeros(1, 4000)
    output = ChunkedEmissionModel(model, "huggingface", CHUNK)(waveform)
    assert model.calls == [1000, 1000, 1000, 1000]
    assert output.logits.shape == (1, 40, 3)


def test_unknown_model_type_is_refused():
    with pytest.raises(ValueError):
        ChunkedEmissionModel(FakeModel(), "onnx")
