"""The bar pointer decoder of the beat activations: steady bars, syncopation, missing beats, tempo and meter changes."""
from collections import Counter

import numpy as np
import pytest

from zapada.score.beat_decoding import FRAMES_PER_SECOND, decode_beats

BACKGROUND = 0.002


def activations(beats: list[float], downbeats: list[float], seconds: float,
                strengths: dict[float, tuple[float, float]] | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Beat and downbeat logits with a peak of 1 frame on each side at every beat; `strengths` overrides the (beat,
    downbeat) probability of some times."""
    beat = np.full(int(seconds * FRAMES_PER_SECOND), BACKGROUND)
    downbeat = np.full_like(beat, BACKGROUND)
    marked = {round(value, 3) for value in downbeats}
    for time in beats:
        beat_probability, downbeat_probability = (strengths or {}).get(
            round(time, 3), (0.95, 0.9 if round(time, 3) in marked else BACKGROUND))
        frame = round(time * FRAMES_PER_SECOND)
        for offset, weight in ((-1, 0.4), (0, 1.0), (1, 0.4)):
            if 0 <= frame + offset < len(beat):
                beat[frame + offset] = max(beat[frame + offset], beat_probability * weight)
                downbeat[frame + offset] = max(downbeat[frame + offset], downbeat_probability * weight)
    return np.log(beat / (1 - beat)), np.log(downbeat / (1 - downbeat))


def grid(start: float, period: float, count: int) -> list[float]:
    return [start + period * index for index in range(count)]


def beats_per_bar(beats: list[float], downbeats: list[float]) -> Counter:
    positions = [int(np.argmin(np.abs(np.asarray(beats) - value))) for value in downbeats]
    return Counter(int(value) for value in np.diff(positions))


def test_a_steady_four_four_song_has_bars_of_four():
    beats = grid(0.5, 0.6, 64)
    decoded = decode_beats(*activations(beats, beats[::4], 40.0))
    assert decoded.beats == pytest.approx(beats, abs=0.021)
    assert decoded.downbeats == pytest.approx(beats[::4], abs=0.021)


def test_syncopated_accents_before_the_beat_are_not_beats():
    """A tumbao: a strong accent a sixteenth before some beats, which peak picking takes for a beat."""
    beats = grid(0.5, 0.6, 64)
    anticipations = [time - 0.14 for time in beats[17:40:2]]
    strengths = {round(time, 3): (0.9, 0.5) for time in anticipations}
    decoded = decode_beats(*activations(sorted(beats + anticipations), beats[::4], 40.0, strengths))
    assert decoded.beats == pytest.approx(beats, abs=0.021)
    assert beats_per_bar(decoded.beats, decoded.downbeats) == Counter({4: 15})


def test_off_beats_of_a_busy_stretch_are_not_beats():
    beats = grid(0.5, 0.6, 64)
    off_beats = [time + 0.3 for time in beats[20:36]]
    strengths = {round(time, 3): (0.7, BACKGROUND) for time in off_beats}
    decoded = decode_beats(*activations(sorted(beats + off_beats), beats[::4], 40.0, strengths))
    assert decoded.beats == pytest.approx(beats, abs=0.021)


def test_a_missing_beat_is_filled():
    beats = grid(0.5, 0.6, 64)
    decoded = decode_beats(*activations(beats[:30] + beats[31:], beats[::4], 40.0))
    assert len(decoded.beats) == len(beats)
    assert decoded.beats[:30] + decoded.beats[31:] == pytest.approx(beats[:30] + beats[31:], abs=0.021)
    assert decoded.beats[30] == pytest.approx(beats[30], abs=0.041)  # nothing sounds there: placed by the tempo alone


def test_stray_downbeats_every_two_beats_keep_the_bars_of_four():
    """The tracker marks a weaker downbeat in the middle of every bar, as it did in the intro of a son."""
    beats = grid(0.5, 0.6, 64)
    strengths = {round(time, 3): (0.95, 0.6) for time in beats[2::4]}
    decoded = decode_beats(*activations(beats, beats[::4], 40.0, strengths))
    assert decoded.downbeats == pytest.approx(beats[::4], abs=0.021)


def test_three_four_reads_as_bars_of_three():
    beats = grid(0.4, 0.5, 60)
    decoded = decode_beats(*activations(beats, beats[::3], 31.0))
    assert beats_per_bar(decoded.beats, decoded.downbeats) == Counter({3: 19})


def test_a_long_change_of_meter_is_followed():
    waltz = grid(0.5, 0.5, 36)  # 12 bars of 3
    march = grid(waltz[-1] + 0.5, 0.5, 48)  # 12 bars of 4
    downbeats = waltz[::3] + march[::4]
    decoded = decode_beats(*activations(waltz + march, downbeats, 43.0))
    assert decoded.downbeats == pytest.approx(downbeats, abs=0.021)


def test_one_stray_downbeat_does_not_change_the_meter():
    beats = grid(0.5, 0.6, 64)
    downbeats = sorted([*beats[::4], beats[33]])
    decoded = decode_beats(*activations(beats, downbeats, 40.0))
    assert decoded.downbeats == pytest.approx(beats[::4], abs=0.021)


def test_a_change_of_tempo_is_followed():
    slow = grid(0.5, 0.6, 32)
    fast = grid(slow[-1] + 0.6, 0.45, 48)
    decoded = decode_beats(*activations(slow + fast, (slow + fast)[::4], 41.0))
    assert decoded.beats == pytest.approx(slow + fast, abs=0.021)


def test_rubato_is_followed():
    beats, now = [], 0.5
    for index in range(64):
        beats.append(now)
        now += 0.6 * (1 + 0.12 * np.sin(2 * np.pi * index / 24))
    decoded = decode_beats(*activations(beats, beats[::4], now + 1))
    assert decoded.beats == pytest.approx(beats, abs=0.021)
    assert beats_per_bar(decoded.beats, decoded.downbeats) == Counter({4: 15})


def test_silence_has_no_beats():
    silence = np.full(500, -12.0)
    decoded = decode_beats(silence, silence)
    assert decoded.beats == [] and decoded.downbeats == []
