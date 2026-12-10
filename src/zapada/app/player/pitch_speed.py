"""Pitch and tempo: the independent mode (each on its own) and the coupled mode (like a turntable).

Only the logic of the modes and what is asked of the audio engine lives here; the engine (today mpv with Rubber Band
R3 for the independent stretching and soxr resampling for the coupled mode) is applied in `apply_audio_settings`, the
only place to change if the stretching moves to another engine.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

# High quality resampling for the coupled mode: soxr at maximum precision (33 bits), without stretching the sound.
HIGH_QUALITY_RESAMPLER = "resampler=soxr,precision=33"
SEMITONES_PER_OCTAVE = 12.0
CENTS_PER_SEMITONE = 100.0
# Fine tuning (COMP-03): up to half a semitone either way and the reference A between 415 Hz (baroque) and 466 Hz. Works
# are assumed recorded with A = 440 Hz: choosing another A takes them to that tuning.
MIN_FINE_CENTS = -50
MAX_FINE_CENTS = 50
DEFAULT_FINE_CENTS = 0
STANDARD_REFERENCE_HZ = 440
MIN_REFERENCE_HZ = 415
MAX_REFERENCE_HZ = 466
DEFAULT_REFERENCE_HZ = STANDARD_REFERENCE_HZ
# Stretching of the independent mode: Rubber Band R3 ("finer"), the engine that won the author's blind test against
# scaletempo2. With `audio-pitch-correction=yes` mpv passes the speed and pitch to this filter; mpv does not insert
# scaletempo2 while the filter is in the chain.
STRETCH_FILTER = ("rubberband=engine=finer:pitch=quality:formant=shifted:transients=mixed:detector=compound"
                  ":phase=laminar:window=standard")
STRETCH_FILTER_NAME = "rubberband"


@dataclass(frozen=True, slots=True)
class AudioSettings:
    """What is asked of the engine: playback speed, pitch ratio and whether the pitch is corrected when the speed
    changes (stretching) or the speed is let drag the pitch (resampling)."""

    speed: float
    pitch_ratio: float
    is_pitch_corrected: bool


def transpose_to_pitch_ratio(semitones: float) -> float:
    return 2.0 ** (semitones / SEMITONES_PER_OCTAVE)


def reference_to_cents(reference_hz: float) -> float:
    """Cents between the reference A and the A = 440 Hz of the works (432 Hz is about -31.8 cents)."""
    return CENTS_PER_SEMITONE * SEMITONES_PER_OCTAVE * math.log2(reference_hz / STANDARD_REFERENCE_HZ)


def fine_tuning_semitones(fine_cents: float, reference_hz: float = DEFAULT_REFERENCE_HZ) -> float:
    """What the fine tuning adds to the transposition, in fractional semitones: the cents plus those of the A."""
    return (fine_cents + reference_to_cents(reference_hz)) / CENTS_PER_SEMITONE


def clamp_fine_cents(cents: float) -> int:
    return round(max(MIN_FINE_CENTS, min(MAX_FINE_CENTS, cents)))


def clamp_reference_hz(reference_hz: float) -> int:
    return round(max(MIN_REFERENCE_HZ, min(MAX_REFERENCE_HZ, reference_hz)))


def coupled_rate(semitones: float) -> float:
    """Speed of the coupled mode: going up one semitone speeds up as much as the pitch goes up."""
    return transpose_to_pitch_ratio(semitones)


def coupled_speed_percent(semitones: float) -> int:
    """Speed the interface shows in the coupled mode (rounded; the engine uses the exact ratio)."""
    return round(coupled_rate(semitones) * 100)


def plan_audio(is_coupled: bool, speed_percent: int, semitones: float) -> AudioSettings:
    """Coupled: the speed comes from the transposition, the engine pitch stays at 1 and is not corrected. Independent:
    the speed is the user's and the transposition is applied as pitch, with correction. `semitones` already carries
    the fine tuning (`fine_tuning_semitones`) added to the whole semitones."""
    if is_coupled:
        return AudioSettings(speed=coupled_rate(semitones), pitch_ratio=1.0, is_pitch_corrected=False)
    return AudioSettings(speed=speed_percent / 100, pitch_ratio=transpose_to_pitch_ratio(semitones),
                         is_pitch_corrected=True)


def apply_audio_settings(player, settings: AudioSettings) -> None:
    """Passes the settings to mpv: the filter chain (with the stretching only if the pitch is corrected; the coupled
    mode is pure resampling), then the correction, the pitch and the speed. The chain is only touched when the mode
    changes: doing it with a stretching filter that starts or stops mid-signal gives a click (measured), while
    changing speed or pitch with the filter in place sounds like nothing."""
    is_filter_active = any(entry.get("name") == STRETCH_FILTER_NAME for entry in player.af)
    if settings.is_pitch_corrected and not is_filter_active:
        player.command("af", "set", STRETCH_FILTER)
    elif not settings.is_pitch_corrected and is_filter_active:
        player.command("af", "set", "")
    player.audio_pitch_correction = settings.is_pitch_corrected
    player.pitch = settings.pitch_ratio
    player.speed = settings.speed
