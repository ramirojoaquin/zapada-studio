"""Golpes de batería (TRN-04) sobre audio sintético: tiempos, intensidad, eco entre piezas, toms y pistas vacías."""
import numpy as np
import pytest

from zapada import drum_hits

RATE = 44100
SECONDS = 4.0


def silence() -> np.ndarray:
    return np.zeros(int(SECONDS * RATE), dtype=np.float32)


def add_hit(signal: np.ndarray, start: float, sound: np.ndarray, gain: float = 1.0) -> None:
    first = int(start * RATE)
    length = min(len(sound), len(signal) - first)
    signal[first:first + length] += gain * sound[:length]


def tone_hit(frequency: float, decay: float = 0.08, seconds: float = 0.3) -> np.ndarray:
    t = np.arange(int(seconds * RATE)) / RATE
    return (np.sin(2 * np.pi * frequency * t) * np.exp(-t / decay)).astype(np.float32)


def noise_hit(decay: float = 0.03, seconds: float = 0.2, seed: int = 1) -> np.ndarray:
    """Ruido con los graves recortados (una diferencia de primer orden): suena a platillo."""
    noise = np.random.default_rng(seed).standard_normal(int(seconds * RATE) + 1)
    t = np.arange(int(seconds * RATE)) / RATE
    return (0.5 * np.diff(noise) * np.exp(-t / decay)).astype(np.float32)


def starts_of(hits: list[drum_hits.DrumHit]) -> list[float]:
    return [hit.start for hit in hits]


def assert_near(found: list[float], expected: list[float], tolerance: float = 0.02) -> None:
    assert len(found) == len(expected)
    assert all(abs(a - b) <= tolerance for a, b in zip(sorted(found), sorted(expected)))


def test_each_hit_lands_on_its_time_with_its_general_midi_note():
    kick = silence()
    times = [0.5, 1.0, 1.5, 2.25, 3.0]
    for start in times:
        add_hit(kick, start, tone_hit(60.0))
    hits, _ = drum_hits.detect_kit_hits({"kick": (kick, RATE)})["kick"]
    assert_near(starts_of(hits), times)
    assert {hit.gm_note for hit in hits} == {36}


def test_louder_hits_get_higher_velocity_and_the_reference_is_near_100():
    snare = silence()
    gains = [1.0, 1.0, 1.0, 0.5, 0.125, 1.0, 1.0]
    for index, gain in enumerate(gains):
        add_hit(snare, 0.4 + index * 0.5, noise_hit(decay=0.05) + tone_hit(200.0, 0.05, seconds=0.2), gain)
    hits, reference = drum_hits.detect_kit_hits({"snare": (snare, RATE)})["snare"]
    velocities = [drum_hits.velocity_for(hit.peak_dbfs, reference) for hit in sorted(hits, key=lambda hit: hit.start)]
    assert len(velocities) == len(gains)
    assert velocities[0] == pytest.approx(100, abs=3)
    assert velocities[0] > velocities[3] > velocities[4] >= 1
    assert velocities[3] == pytest.approx(100 - 6 * drum_hits.VELOCITY_PER_DB, abs=4)


def test_the_echo_of_a_louder_piece_is_dropped_but_a_real_hit_at_the_same_time_stays():
    kick, hi_hat = silence(), silence()
    kick_times = [0.5, 1.5, 2.5, 3.5]
    hat_times = [0.5, 1.0, 2.0, 2.5, 3.0]
    for start in kick_times:
        add_hit(kick, start, tone_hit(60.0))
        add_hit(hi_hat, start, tone_hit(60.0), 10 ** (-24 / 20))
    for start in hat_times:
        add_hit(hi_hat, start, noise_hit(), 0.6)
        add_hit(kick, start, noise_hit(), 0.6 * 10 ** (-24 / 20))
    results = drum_hits.detect_kit_hits({"kick": (kick, RATE), "hi_hat": (hi_hat, RATE)})
    assert_near(starts_of(results["kick"][0]), kick_times)
    assert_near(starts_of(results["hi_hat"][0]), hat_times)
    assert {hit.gm_note for hit in results["hi_hat"][0]} == {42}


def test_toms_are_split_by_pitch_into_low_mid_and_high():
    toms = silence()
    pitches = {0.4: 90.0, 0.9: 90.0, 1.4: 140.0, 1.9: 140.0, 2.4: 210.0, 2.9: 210.0, 3.4: 210.0}
    for start, frequency in pitches.items():
        add_hit(toms, start, tone_hit(frequency, decay=0.12, seconds=0.45))
    hits, _ = drum_hits.detect_kit_hits({"toms": (toms, RATE)})["toms"]
    notes = [hit.gm_note for hit in sorted(hits, key=lambda hit: hit.start)]
    assert notes == [45, 45, 47, 47, 50, 50, 50]


def test_group_toms_keeps_one_group_when_the_pitches_are_close():
    assert drum_hits.group_toms([100.0, 101.0, 103.0]) == [0, 0, 0]
    assert drum_hits.tom_notes(1) == [47]
    assert drum_hits.tom_notes(2) == [45, 50]


def test_a_track_without_loud_hits_has_no_piece():
    crash = silence()
    for start in (0.5, 1.5, 2.5):
        add_hit(crash, start, noise_hit(decay=0.2, seconds=0.6), 10 ** (-55 / 20))
    hits, reference = drum_hits.detect_kit_hits({"crash": (crash, RATE)})["crash"]
    assert hits == [] and reference < drum_hits.SILENT_REFERENCE_DBFS


def test_unknown_tracks_are_rejected():
    with pytest.raises(ValueError):
        drum_hits.detect_kit_hits({"cowbell": (silence(), RATE)})


def test_notes_last_until_the_next_hit_at_most_a_tenth_of_a_second():
    hits = [drum_hits.DrumHit(1.0, 42, -10.0), drum_hits.DrumHit(1.05, 42, -10.0), drum_hits.DrumHit(2.0, 42, -40.0)]
    notes = drum_hits.hits_to_notes(hits, -10.0)
    assert [(note["start"], note["end"]) for note in notes] == [(1.0, 1.05), (1.05, 1.15), (2.0, 2.1)]
    assert [note["velocity"] for note in notes] == [100, 100, 1]
    assert all(note["pitch"] == 42 and note["hand"] is None for note in notes)


def test_progress_is_reported_per_track():
    calls = []
    drum_hits.detect_kit_hits({"kick": (silence(), RATE), "snare": (silence(), RATE)},
                              lambda done, total: calls.append((done, total)))
    assert calls == [(1, 2), (2, 2)]
