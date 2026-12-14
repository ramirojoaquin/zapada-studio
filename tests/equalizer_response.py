"""The analytic gain of an equalizer chain, computed from its biquad coefficients: what the tests measure the real
render paths against."""
from __future__ import annotations

import math

from zapada.audio.equalizer import EqChain, design_sections


def chain_response_db(chain: EqChain, frequency: float, sample_rate: int) -> float:
    """Gain in dB of the chain at `frequency`."""
    omega = 2.0 * math.pi * frequency / sample_rate
    point = complex(math.cos(omega), -math.sin(omega))
    response = 1.0 + 0.0j
    for settings in chain:
        for row in design_sections(settings, sample_rate).values():
            numerator = row[0] + row[1] * point + row[2] * point ** 2
            denominator = row[3] + row[4] * point + row[5] * point ** 2
            response *= numerator / denominator
    return 20.0 * math.log10(max(abs(response), 1e-12))
