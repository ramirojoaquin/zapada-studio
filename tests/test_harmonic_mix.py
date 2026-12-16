"""The harmonic mix: the sum of the bass, guitar, piano and other tracks, without drums and vocals."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import soundfile

from zapada.chords.harmonic_mix import (
    HarmonicSource,
    build_harmonic_mix,
    is_harmonic_head,
    read_stem_samples,
    select_harmonic_sources,
)
from zapada.separation.stems import StemEntry, StemsManifest, write_manifest
from zapada.works.work import WorkPaths

SAMPLE_RATE = 22050


def write_stem(folder: Path, name: str, samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> Path:
    path = folder / f"{name}.flac"
    soundfile.write(str(path), samples, sample_rate)
    return path


def tone(frequency: float, seconds: float, sample_rate: int = SAMPLE_RATE, amplitude: float = 0.2) -> np.ndarray:
    return (amplitude * np.sin(2 * np.pi * frequency * np.arange(int(seconds * sample_rate)) / sample_rate)
            ).astype(np.float32)


def sources(*files: Path) -> list[HarmonicSource]:
    return [HarmonicSource(file) for file in files]


def test_percussion_and_voice_heads_are_not_harmonic_whatever_their_name() -> None:
    assert not any(is_harmonic_head(head) for head in ("kick", "congas", "marimba", "lead-vocal", "back-vocal"))
    assert all(is_harmonic_head(head) for head in ("piano", "bass", "electric-guitar", "saxophone", "unknown-head"))


def test_mix_is_the_sum_of_the_tracks_at_their_own_level(tmp_path: Path) -> None:
    bass, piano = tone(110, 1.0), tone(440, 1.0)
    files = [write_stem(tmp_path, "bass", bass), write_stem(tmp_path, "piano", piano)]
    mix = build_harmonic_mix(sources(*files), SAMPLE_RATE, SAMPLE_RATE)
    assert mix is not None
    assert np.allclose(mix, bass + piano, atol=1e-3)


def test_missing_tracks_are_skipped_and_none_falls_back(tmp_path: Path) -> None:
    piano = tone(440, 1.0)
    existing = write_stem(tmp_path, "piano", piano)
    mix = build_harmonic_mix(sources(tmp_path / "bass.flac", existing), SAMPLE_RATE, SAMPLE_RATE)
    assert mix is not None and np.allclose(mix, piano, atol=1e-3)
    unreadable = sources(tmp_path / "bass.flac", tmp_path / "guitar.flac")
    assert build_harmonic_mix(unreadable, SAMPLE_RATE, SAMPLE_RATE) is None
    assert build_harmonic_mix([], SAMPLE_RATE, SAMPLE_RATE) is None


def test_length_follows_the_mix(tmp_path: Path) -> None:
    short = write_stem(tmp_path, "bass", tone(110, 0.5))
    long = write_stem(tmp_path, "other", tone(220, 2.0))
    mix = build_harmonic_mix(sources(short, long), SAMPLE_RATE, SAMPLE_RATE)
    assert mix is not None and len(mix) == SAMPLE_RATE
    padded = build_harmonic_mix(sources(short), SAMPLE_RATE, 2 * SAMPLE_RATE)
    assert padded is not None and len(padded) == 2 * SAMPLE_RATE and not padded[SAMPLE_RATE:].any()


def test_tracks_at_another_sample_rate_are_resampled(tmp_path: Path) -> None:
    path = write_stem(tmp_path, "guitar", tone(440, 1.0, 44100), 44100)
    samples = read_stem_samples(path, SAMPLE_RATE)
    assert samples is not None and len(samples) == SAMPLE_RATE
    assert abs(float(np.sqrt(np.mean(samples[1000:-1000] ** 2))) - 0.2 / np.sqrt(2)) < 0.01


def test_unreadable_track_is_skipped(tmp_path: Path) -> None:
    broken = tmp_path / "bass.flac"
    broken.write_bytes(b"not audio")
    assert read_stem_samples(broken, SAMPLE_RATE) is None


def test_chords_read_the_harmonic_mix_when_there_are_stems_and_the_whole_mix_when_not(tmp_path: Path) -> None:
    from zapada.chords.analyze import analyze_chords
    from zapada.progress import ProgressReporter

    rate = SAMPLE_RATE
    time = np.arange(3 * rate) / rate
    c_major = sum(0.1 * np.sin(2 * np.pi * 440.0 * 2 ** ((pitch - 69) / 12) * time) for pitch in (48, 52, 55, 60))
    audio_file = tmp_path / "audio.wav"
    soundfile.write(str(audio_file), c_major.astype(np.float32), rate)
    stem = write_stem(tmp_path, "piano", c_major.astype(np.float32))
    with_stems = analyze_chords(audio_file, ProgressReporter(), sources(stem))
    without = analyze_chords(audio_file, ProgressReporter(), sources(tmp_path / "bass.flac"))
    assert with_stems.audio == "harmonic" and without.audio == "mix"
    assert [segment.symbol for segment in with_stems.general] == [segment.symbol for segment in without.general]


def separated_work(root: Path, discarded: tuple[str, ...] = (), heads: tuple[tuple[str, str], ...] = ()) -> WorkPaths:
    """A work with the 6 tracks and a curation that discards `discarded` tracks and saved the heads of "other"."""
    paths = WorkPaths(root)
    paths.stems_dir.mkdir(parents=True)
    for index, name in enumerate(("vocals", "drums", "bass", "guitar", "piano", "other"), start=1):
        soundfile.write(str(paths.stem_file(name)), tone(100.0 * index, 1.0), SAMPLE_RATE)
    write_manifest(paths.stems_manifest_file, StemsManifest(
        SAMPLE_RATE, [StemEntry(name, f"{name}.flac", "model", -20.0)
                      for name in ("vocals", "drums", "bass", "guitar", "piano", "other")]))
    for _, file in heads:
        (paths.stems_dir / file).parent.mkdir(parents=True, exist_ok=True)
        soundfile.write(str(paths.stems_dir / file), tone(900.0, 1.0), SAMPLE_RATE)
    paths.curation_file.write_text(json.dumps({
        "version": 1, "sensitivity": "normal", "user_decisions": [],
        "mix": {"input_db": -14.0, "stems": [],
                "discarded": [{"key": f"mix/{name}", "kind": "empty", "reason": "empty", "level_db": -60.0}
                              for name in discarded]},
        "heads": [{"key": f"other/{head}", "head": head, "stem": "other", "level_db": -12.0, "file": file}
                  for head, file in heads]}), encoding="utf-8")
    return paths


def names_of(paths: WorkPaths, selected: list[HarmonicSource]) -> list[tuple[str, float]]:
    return [(source.file.name, source.gain) for source in selected]


def test_selection_leaves_out_drums_and_vocals_and_the_tracks_the_curation_discarded(tmp_path: Path) -> None:
    paths = separated_work(tmp_path, discarded=("guitar",))
    selected = select_harmonic_sources(paths)
    assert names_of(paths, selected) == [("bass.flac", 1.0), ("piano.flac", 1.0), ("other.flac", 1.0)]


def test_a_track_the_user_recovered_counts(tmp_path: Path) -> None:
    paths = separated_work(tmp_path, discarded=("guitar",))
    document = json.loads(paths.curation_file.read_text(encoding="utf-8"))
    document["user_decisions"] = [{"key": "mix/guitar", "action": "recover"}]
    paths.curation_file.write_text(json.dumps(document), encoding="utf-8")
    assert "guitar.flac" in [name for name, _ in names_of(paths, select_harmonic_sources(paths))]


def test_percussion_and_voice_heads_are_taken_out_of_other(tmp_path: Path) -> None:
    paths = separated_work(tmp_path, heads=(("marimba", "heads/other/marimba.flac"),
                                            ("back-vocal", "heads/other/back-vocal.flac"),
                                            ("saxophone", "heads/other/saxophone.flac")))
    selected = select_harmonic_sources(paths)
    assert names_of(paths, selected)[-2:] == [("marimba.flac", -1.0), ("back-vocal.flac", -1.0)]
    assert ("saxophone.flac", -1.0) not in names_of(paths, selected)
    mix = build_harmonic_mix(selected, SAMPLE_RATE, SAMPLE_RATE)
    assert mix is not None
    expected = sum(tone(100.0 * index, 1.0) for index in (3, 4, 5, 6)) - 2 * tone(900.0, 1.0)
    assert np.allclose(mix, expected, atol=2e-3)


def test_nothing_is_selected_without_separated_tracks(tmp_path: Path) -> None:
    assert select_harmonic_sources(WorkPaths(tmp_path)) == []
