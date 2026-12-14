"""Equalizer of a mixer track: high-pass, low and high shelves and a mid band with frequency, all 2nd-order
IIR filters (biquads from Robert Bristow-Johnson's formulas) without delay. Without Qt.

The mix's 3 render paths use it with the same code (`track_mix.render_block`): the live mix, the Optimize proxy and
the video and audio export, so the equalizer sounds the same in all three. Each track carries its own filter state and
a chain of settings (`EqChain`): a child or a curated unit equalizes with its mother's and then with its own. A change
of settings is ramped with a short crossfade between the old and the new filter, like gain and pan, so turning a knob
does not click."""
from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache

import numpy as np

from zapada.errors import CodedError

# Range of the knobs: the bands go up or down to 12 dB; the mids move between these frequencies.
MAX_BAND_DB = 12.0
MIN_MID_HZ = 200.0
MAX_MID_HZ = 5000.0
DEFAULT_MID_HZ = 1000.0
# The high-pass cuts between these frequencies; 0 turns it off.
MIN_HIGH_PASS_HZ = 20.0
MAX_HIGH_PASS_HZ = 500.0
# Shelf crossover frequencies and mid width.
LOW_SHELF_HZ = 150.0
HIGH_SHELF_HZ = 5000.0
MID_QUALITY = 0.9
BUTTERWORTH_QUALITY = 1.0 / math.sqrt(2.0)
# How much a setting changes below which the filter is not redone (slider noise).
GAIN_EPSILON_DB = 1e-6


@dataclass(frozen=True)
class EqSettings:
    """A track's 5 settings: low, mid and high in dB (0 is flat), mid frequency and the high-pass cutoff (0 turns it
    off). The default leaves the sound as it is."""

    low_db: float = 0.0
    mid_db: float = 0.0
    mid_hz: float = DEFAULT_MID_HZ
    high_db: float = 0.0
    high_pass_hz: float = 0.0

    def is_flat(self) -> bool:
        """It does not change the sound: no gain in any band and no high-pass (the mid frequency does not count)."""
        return (abs(self.low_db) < GAIN_EPSILON_DB and abs(self.mid_db) < GAIN_EPSILON_DB
                and abs(self.high_db) < GAIN_EPSILON_DB and self.high_pass_hz <= 0.0)

    def validated(self, field_name: str = "eq") -> EqSettings:
        """The same settings if they are in range; out of range is an explicit error, not silently corrected."""
        for name, value, low, high in (("low", self.low_db, -MAX_BAND_DB, MAX_BAND_DB),
                                       ("mid", self.mid_db, -MAX_BAND_DB, MAX_BAND_DB),
                                       ("high", self.high_db, -MAX_BAND_DB, MAX_BAND_DB),
                                       ("mid_hz", self.mid_hz, MIN_MID_HZ, MAX_MID_HZ),
                                       ("high_pass", self.high_pass_hz, 0.0, MAX_HIGH_PASS_HZ)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
                raise CodedError("mix-state-invalid", f"{field_name}.{name}={value!r} outside {low} to {high}")
        if 0.0 < self.high_pass_hz < MIN_HIGH_PASS_HZ:
            raise CodedError("mix-state-invalid", f"{field_name}.high_pass={self.high_pass_hz!r} outside 0 and "
                                                  f"{MIN_HIGH_PASS_HZ} a {MAX_HIGH_PASS_HZ}")
        return self


FLAT_EQ = EqSettings()
# What is applied to a track: its mothers' settings and its own, without the flat ones.
EqChain = tuple[EqSettings, ...]


def eq_payload(settings: EqSettings) -> dict[str, float]:
    """The settings as they are saved in work.json and travel through the CLI."""
    return {"low": settings.low_db, "mid": settings.mid_db, "mid_hz": settings.mid_hz, "high": settings.high_db,
            "high_pass": settings.high_pass_hz}


def read_eq_payload(raw: object, field_name: str = "eq") -> EqSettings:
    """The settings of a saved `eq`; whatever is missing is the default."""
    if not isinstance(raw, dict):
        raise CodedError("mix-state-invalid", f"{field_name} is not an object")
    return EqSettings(low_db=raw.get("low", 0.0), mid_db=raw.get("mid", 0.0), mid_hz=raw.get("mid_hz", DEFAULT_MID_HZ),
                      high_db=raw.get("high", 0.0), high_pass_hz=raw.get("high_pass", 0.0)).validated(field_name)


def chain_to_text(chain: EqChain) -> str:
    """The chain on one JSON line for the CLI's `--eq track=<json>` argument."""
    return json.dumps([eq_payload(settings) for settings in chain], separators=(",", ":"), sort_keys=True)


def chain_from_text(text: str) -> EqChain:
    """The inverse of `chain_to_text`; a text that is not a valid chain is an explicit error."""
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as error:
        raise CodedError("mix-state-invalid", f"eq ilegible: {error}") from error
    if not isinstance(parsed, list):
        raise CodedError("mix-state-invalid", "eq is not a list")
    return tuple(read_eq_payload(entry) for entry in parsed)


def non_flat(*settings: EqSettings) -> EqChain:
    """The chain with the given settings, without the flat ones."""
    return tuple(entry for entry in settings if not entry.is_flat())


# Filter design ---------------------------------------------------------------------------------------------


def _shelf(sample_rate: int, frequency: float, gain_db: float, is_high: bool) -> np.ndarray:
    """Slope-1 shelf (RBJ): low (`is_high` False) or high."""
    amplitude = 10.0 ** (gain_db / 40.0)
    omega = 2.0 * math.pi * frequency / sample_rate
    cosine, sine = math.cos(omega), math.sin(omega)
    alpha = sine / 2.0 * math.sqrt(2.0)
    root = 2.0 * math.sqrt(amplitude) * alpha
    if is_high:
        b0 = amplitude * ((amplitude + 1) + (amplitude - 1) * cosine + root)
        b1 = -2.0 * amplitude * ((amplitude - 1) + (amplitude + 1) * cosine)
        b2 = amplitude * ((amplitude + 1) + (amplitude - 1) * cosine - root)
        a0 = (amplitude + 1) - (amplitude - 1) * cosine + root
        a1 = 2.0 * ((amplitude - 1) - (amplitude + 1) * cosine)
        a2 = (amplitude + 1) - (amplitude - 1) * cosine - root
    else:
        b0 = amplitude * ((amplitude + 1) - (amplitude - 1) * cosine + root)
        b1 = 2.0 * amplitude * ((amplitude - 1) - (amplitude + 1) * cosine)
        b2 = amplitude * ((amplitude + 1) - (amplitude - 1) * cosine - root)
        a0 = (amplitude + 1) + (amplitude - 1) * cosine + root
        a1 = -2.0 * ((amplitude - 1) + (amplitude + 1) * cosine)
        a2 = (amplitude + 1) + (amplitude - 1) * cosine - root
    return np.array([b0, b1, b2, a0, a1, a2]) / a0


def _peak(sample_rate: int, frequency: float, gain_db: float) -> np.ndarray:
    """Mid bell (RBJ)."""
    amplitude = 10.0 ** (gain_db / 40.0)
    omega = 2.0 * math.pi * frequency / sample_rate
    alpha = math.sin(omega) / (2.0 * MID_QUALITY)
    cosine = math.cos(omega)
    b0, b1, b2 = 1.0 + alpha * amplitude, -2.0 * cosine, 1.0 - alpha * amplitude
    a0, a1, a2 = 1.0 + alpha / amplitude, -2.0 * cosine, 1.0 - alpha / amplitude
    return np.array([b0, b1, b2, a0, a1, a2]) / a0


def _high_pass(sample_rate: int, frequency: float) -> np.ndarray:
    """2nd-order high-pass (Butterworth, 12 dB per octave)."""
    omega = 2.0 * math.pi * frequency / sample_rate
    alpha = math.sin(omega) / (2.0 * BUTTERWORTH_QUALITY)
    cosine = math.cos(omega)
    b0, b1, b2 = (1.0 + cosine) / 2.0, -(1.0 + cosine), (1.0 + cosine) / 2.0
    a0, a1, a2 = 1.0 + alpha, -2.0 * cosine, 1.0 - alpha
    return np.array([b0, b1, b2, a0, a1, a2]) / a0


def design_sections(settings: EqSettings, sample_rate: int) -> dict[str, np.ndarray]:
    """A track's 2nd-order sections (SOS rows), per band; flat bands have no section."""
    nyquist_limit = sample_rate * 0.45
    sections: dict[str, np.ndarray] = {}
    if settings.high_pass_hz > 0.0:
        sections["high_pass"] = _high_pass(sample_rate, min(settings.high_pass_hz, nyquist_limit))
    if abs(settings.low_db) >= GAIN_EPSILON_DB:
        sections["low"] = _shelf(sample_rate, LOW_SHELF_HZ, settings.low_db, is_high=False)
    if abs(settings.mid_db) >= GAIN_EPSILON_DB:
        sections["mid"] = _peak(sample_rate, min(settings.mid_hz, nyquist_limit), settings.mid_db)
    if abs(settings.high_db) >= GAIN_EPSILON_DB:
        sections["high"] = _shelf(sample_rate, min(HIGH_SHELF_HZ, nyquist_limit), settings.high_db, is_high=True)
    return sections


# State and processing -------------------------------------------------------------------------------------------------

StageKey = tuple[int, str]


@cache
def load_sosfilt() -> Callable:
    """scipy's second order sections filter. It is imported on first use, not when the module loads: the interface and
    the export steps only need the chains' data (about 0.8 s of startup), and the mixer process gets it ready when it
    designs its first filter, before any audio block."""
    from scipy.signal import sosfilt

    return sosfilt


class _Filter:
    """A designed chain with the state (2 frames of delay per channel) of each section."""

    def __init__(self, chain: EqChain, sample_rate: int) -> None:
        self.chain = chain
        self.sections: dict[StageKey, np.ndarray] = {}
        for index, settings in enumerate(chain):
            for kind, row in design_sections(settings, sample_rate).items():
                self.sections[(index, kind)] = row
        self.state = {key: np.zeros((2, 2)) for key in self.sections}
        if self.sections:
            load_sosfilt()

    def inherit_state(self, other: _Filter) -> None:
        """Takes the state of the sections `other` also has: a settings change does not cut the signal."""
        for key in self.state.keys() & other.state.keys():
            self.state[key] = other.state[key].copy()

    def clone(self) -> _Filter:
        copy = _Filter.__new__(_Filter)
        copy.chain, copy.sections = self.chain, self.sections
        copy.state = {key: value.copy() for key, value in self.state.items()}
        return copy

    def reset(self) -> None:
        for value in self.state.values():
            value[:] = 0.0

    def run(self, block: np.ndarray) -> np.ndarray:
        """The filtered (2, n) float32 block, with the state that follows from the previous block's."""
        if not self.sections:
            return block
        keys = list(self.sections)
        rows = np.stack([self.sections[key] for key in keys])
        initial = np.stack([self.state[key] for key in keys])
        filtered, final = load_sosfilt()(rows, block.astype(np.float64), axis=-1, zi=initial)
        for position, key in enumerate(keys):
            self.state[key] = final[position]
        return filtered.astype(np.float32)


class _TrackEqualizer:
    def __init__(self, filter_: _Filter) -> None:
        self.filter = filter_
        self.previous: _Filter | None = None
        self.next_frame: int | None = None


class EqualizerBank:
    """The equalizer of each source of a mix (by the same name as its gain): settings, filter state and ramp of the
    changes. Each source is processed in consecutive blocks; if a block does not start where the previous one ended (a
    jump, the loop, a track that was silent) the filter starts from zero."""

    def __init__(self, sample_rate: int) -> None:
        self.sample_rate = sample_rate
        self._tracks: dict[str, _TrackEqualizer] = {}

    def set_chains(self, chains: dict[str, EqChain] | None, is_ramped: bool = False) -> None:
        """The settings of each source (those not there, or with an empty chain, stay flat). With `is_ramped`, the
        next block of each source that changed crosses from the old filter to the new one."""
        wanted = {name: chain for name, chain in (chains or {}).items() if chain}
        for name in list(self._tracks):
            if name not in wanted:
                if is_ramped:
                    self._retire(name)
                else:
                    del self._tracks[name]
        for name, chain in wanted.items():
            existing = self._tracks.get(name)
            if existing is not None and existing.filter.chain == chain:
                continue
            fresh = _Filter(chain, self.sample_rate)
            if existing is None:
                self._tracks[name] = _TrackEqualizer(fresh)
                continue
            fresh.inherit_state(existing.filter)
            existing.previous = existing.filter.clone() if is_ramped else None
            existing.filter = fresh

    def _retire(self, name: str) -> None:
        """The source no longer has settings: a flat filter remains that crosses from the old one and is then
        deleted."""
        existing = self._tracks[name]
        existing.previous = existing.filter.clone()
        existing.filter = _Filter((), self.sample_rate)

    def process(self, name: str, block: np.ndarray, start_frame: int, ramp_frames: int = 0) -> np.ndarray:
        """The source's equalized block; one without settings comes back unchanged."""
        track = self._tracks.get(name)
        if track is None:
            return block
        if track.next_frame != start_frame:
            track.filter.reset()
            track.previous = None
        track.next_frame = start_frame + block.shape[1]
        filtered = track.filter.run(block)
        if track.previous is not None and ramp_frames > 0 and block.shape[1] > 0:
            length = min(ramp_frames, block.shape[1])
            old = track.previous.run(block[:, :length])
            fade = np.linspace(0.0, 1.0, length, dtype=np.float32)
            filtered = np.array(filtered, copy=True)
            filtered[:, :length] = old * (1.0 - fade) + filtered[:, :length] * fade
        track.previous = None
        if not track.filter.sections:
            del self._tracks[name]
        return filtered
