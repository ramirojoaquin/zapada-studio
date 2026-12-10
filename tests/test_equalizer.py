"""Ecualizador por pista: respuesta en frecuencia por banda, continuidad entre bloques y rampa de cambios."""
from __future__ import annotations

import math

import numpy as np
import pytest
from equalizer_response import chain_response_db

from zapada.audio.equalizer import EqSettings, EqualizerBank, chain_from_text, chain_to_text, non_flat
from zapada.errors import CodedError

SAMPLE_RATE = 48000


def make_tone(frequency: float, seconds: float = 1.0) -> np.ndarray:
    time = np.arange(int(SAMPLE_RATE * seconds)) / SAMPLE_RATE
    wave = (0.25 * np.sin(2 * math.pi * frequency * time)).astype(np.float32)
    return np.vstack([wave, wave])


def measure_gain_db(settings: EqSettings, frequency: float) -> float:
    """Ganancia medida procesando una senoidal por bloques, sin el arranque del filtro."""
    bank = EqualizerBank(SAMPLE_RATE)
    bank.set_chains({"a": non_flat(settings)})
    signal = make_tone(frequency)
    block = 512
    out = np.hstack([bank.process("a", signal[:, start:start + block], start)
                     for start in range(0, signal.shape[1], block)])
    steady = slice(SAMPLE_RATE // 2, None)
    return 20 * math.log10(np.sqrt(np.mean(out[0, steady] ** 2)) / np.sqrt(np.mean(signal[0, steady] ** 2)))


@pytest.mark.parametrize("settings,frequency,expected", [
    (EqSettings(low_db=9.0), 30.0, 9.0),
    (EqSettings(low_db=-9.0), 30.0, -9.0),
    (EqSettings(low_db=9.0), 8000.0, 0.0),
    (EqSettings(mid_db=8.0, mid_hz=1500.0), 1500.0, 8.0),
    (EqSettings(mid_db=-8.0, mid_hz=600.0), 600.0, -8.0),
    (EqSettings(mid_db=8.0, mid_hz=1500.0), 40.0, 0.0),
    (EqSettings(high_db=10.0), 15000.0, 10.0),
    (EqSettings(high_db=-10.0), 15000.0, -10.0),
    (EqSettings(high_db=10.0), 100.0, 0.0),
    (EqSettings(high_pass_hz=200.0), 2000.0, 0.0),
    (EqSettings(high_pass_hz=200.0), 200.0, -3.0),
    (EqSettings(high_pass_hz=200.0), 50.0, 20 * math.log10(1 / math.sqrt(1 + (200 / 50) ** 4))),
])
def test_band_gain_within_half_db(settings: EqSettings, frequency: float, expected: float) -> None:
    measured = measure_gain_db(settings, frequency)
    assert measured == pytest.approx(expected, abs=0.5)
    assert chain_response_db(non_flat(settings), frequency, SAMPLE_RATE) == pytest.approx(measured, abs=0.1)


def test_flat_is_identity_and_skipped() -> None:
    bank = EqualizerBank(SAMPLE_RATE)
    bank.set_chains({"a": non_flat(EqSettings(mid_hz=3000.0))})
    block = make_tone(440.0)[:, :1000]
    assert bank.process("a", block, 0) is block


def test_blocks_split_anywhere_give_same_output() -> None:
    signal = make_tone(300.0) + make_tone(5000.0)
    settings = non_flat(EqSettings(low_db=6.0, mid_db=-5.0, high_db=4.0, high_pass_hz=80.0))
    whole = EqualizerBank(SAMPLE_RATE)
    whole.set_chains({"a": settings})
    expected = whole.process("a", signal, 0)
    pieces = EqualizerBank(SAMPLE_RATE)
    pieces.set_chains({"a": settings})
    out = np.hstack([pieces.process("a", signal[:, start:start + 777], start)
                     for start in range(0, signal.shape[1], 777)])
    assert np.allclose(out, expected, atol=1e-5)


def test_seek_resets_filter_state() -> None:
    bank = EqualizerBank(SAMPLE_RATE)
    bank.set_chains({"a": non_flat(EqSettings(high_pass_hz=300.0))})
    block = make_tone(1000.0)[:, :2048]
    first = bank.process("a", block, 0)
    bank.process("a", block, 2048)
    again = bank.process("a", block, 0)
    assert np.allclose(first, again)


def test_change_is_ramped_without_jump() -> None:
    bank = EqualizerBank(SAMPLE_RATE)
    bank.set_chains({"a": non_flat(EqSettings(low_db=0.5))})
    signal = make_tone(1000.0)
    bank.process("a", signal[:, :4096], 0)
    bank.set_chains({"a": non_flat(EqSettings(mid_db=12.0, mid_hz=1000.0))}, is_ramped=True)
    out = bank.process("a", signal[:, 4096:8192], 4096, ramp_frames=480)
    assert np.abs(np.diff(out[0, :600])).max() < 0.2


def test_removing_chain_ramps_then_forgets() -> None:
    bank = EqualizerBank(SAMPLE_RATE)
    bank.set_chains({"a": non_flat(EqSettings(high_db=12.0))})
    bank.set_chains({}, is_ramped=True)
    bank.process("a", make_tone(8000.0)[:, :1024], 0, ramp_frames=240)
    block = make_tone(8000.0)[:, 1024:2048]
    assert bank.process("a", block, 1024, ramp_frames=240) is block


def test_text_round_trip_and_validation() -> None:
    chain = non_flat(EqSettings(low_db=3.0, mid_db=-2.0, mid_hz=800.0, high_db=1.0, high_pass_hz=60.0))
    assert chain_from_text(chain_to_text(chain)) == chain
    with pytest.raises(CodedError):
        chain_from_text('[{"low": 40}]')
    with pytest.raises(CodedError):
        chain_from_text("no es json")
